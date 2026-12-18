use crate::{
    diagnostics::Diagnostics,
    managed_io::{self, FrameError, ManagedIo, WorkerKind, RESPONSE_LIMIT as MAX_FRAME},
    process_job::OwnedJob,
};
use serde_json::{json, Value};
use std::{path::PathBuf, sync::Arc, time::Duration};
use tokio::{
    io::{AsyncWriteExt, BufReader},
    process::{Child, ChildStdin, ChildStdout, Command},
    sync::Mutex,
    time::timeout,
};

const PUBLIC_METHODS: &str = include_str!("../../../../../config/worker-methods.json");
const REQUEST_TIMEOUT: Duration = Duration::from_secs(8);
const NETWORK_PROBE_TIMEOUT: Duration = Duration::from_secs(15);
pub(crate) fn ai_config_dir(data_root: &std::path::Path) -> PathBuf {
    data_root.join("config").join("ai")
}

pub struct WorkerManager {
    process: Mutex<Option<Worker>>,
    ai_config: PathBuf,
    diagnostics: Arc<Diagnostics>,
}
struct Worker {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
    _job: OwnedJob,
    diagnostics: Arc<Diagnostics>,
}

#[derive(Debug)]
enum RequestError {
    Transport(String),
    Remote { code: String, message: String },
}
impl From<String> for RequestError {
    fn from(value: String) -> Self {
        Self::Transport(value)
    }
}
impl From<&str> for RequestError {
    fn from(value: &str) -> Self {
        Self::Transport(value.into())
    }
}
impl std::fmt::Display for RequestError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Transport(message) => write!(f, "{message}"),
            Self::Remote { code, message } => write!(f, "{code}: {message}"),
        }
    }
}

impl WorkerManager {
    pub fn new(diagnostics: Arc<Diagnostics>, ai_config: PathBuf) -> Self {
        Self {
            ai_config,
            process: Mutex::new(None),
            diagnostics,
        }
    }
    pub async fn state(&self) -> &'static str {
        let mut slot = self.process.lock().await;
        if let Some(worker) = slot.as_mut() {
            if matches!(worker.child.try_wait(), Ok(None)) {
                return "running";
            }
            slot.take();
        }
        "stopped"
    }
    pub async fn call(&self, method: &str, params: Value) -> Result<Value, String> {
        // Application composition owns the fixed public capability list.
        // The worker separately validates each registered method's parameters.
        let public_methods: Vec<String> = serde_json::from_str(PUBLIC_METHODS)
            .map_err(|_| "WORKER_POLICY_INVALID: public methods configuration is invalid")?;
        if !public_methods.iter().any(|entry| entry == method) {
            return Err("METHOD_NOT_ALLOWED: unregistered worker command".into());
        }
        if !params.is_object() {
            return Err("INVALID_PARAMS: expected object".into());
        }
        let mut slot = self.process.lock().await;
        if let Some(worker) = slot.as_mut() {
            if !matches!(worker.child.try_wait(), Ok(None)) {
                slot.take();
            }
        }
        if slot.is_none() {
            let mut worker = Worker::spawn(self.diagnostics.clone(), &self.ai_config).await?;
            let hello =
                match timeout(REQUEST_TIMEOUT, worker.request("runtime.hello", json!({}))).await {
                    Ok(Ok(value)) if value["protocolVersion"] == 1 => value,
                    result => {
                        let _ = worker.child.kill().await;
                        return Err(format!("WORKER_HANDSHAKE_FAILED: {result:?}"));
                    }
                };
            if hello["worker"] != "opendesk-python" {
                let _ = worker.child.kill().await;
                return Err("Unexpected worker identity".into());
            }
            self.diagnostics
                .record("info", "worker.started", "protocol=1");
            *slot = Some(worker);
        }
        let call_timeout = if method == "ai.settings.test" {
            NETWORK_PROBE_TIMEOUT
        } else {
            REQUEST_TIMEOUT
        };
        let result = timeout(
            call_timeout,
            slot.as_mut()
                .expect("worker initialized")
                .request(method, params),
        )
        .await;
        match result {
            Ok(Ok(value)) => Ok(value),
            Ok(Err(error @ RequestError::Remote { .. })) => Err(error.to_string()),
            other => {
                if let Some(mut worker) = slot.take() {
                    let _ = worker.child.kill().await;
                }
                self.diagnostics
                    .record("error", "worker.request_failed", method);
                match other {
                    Ok(Err(error)) => Err(error.to_string()),
                    _ => Err("WORKER_TIMEOUT: worker stopped; request was not replayed".into()),
                }
            }
        }
    }
    pub async fn stop(&self) -> Result<(), String> {
        let mut slot = self.process.lock().await;
        if let Some(mut worker) = slot.take() {
            let graceful = timeout(Duration::from_secs(2), async {
                worker.request("runtime.shutdown", json!({})).await?;
                worker
                    .child
                    .wait()
                    .await
                    .map_err(|e| RequestError::Transport(e.to_string()))
            })
            .await;
            if !matches!(graceful, Ok(Ok(status)) if status.success()) {
                if let Err(error) = worker.child.kill().await {
                    if !matches!(worker.child.try_wait(), Ok(Some(_))) {
                        self.diagnostics.record(
                            "error",
                            "worker.stop_failed",
                            "termination unconfirmed; job cleanup requested",
                        );
                        return Err(format!("WORKER_STOP_FAILED: {error}"));
                    }
                }
            }
            self.diagnostics
                .record("info", "worker.stopped", "owned worker released");
        }
        Ok(())
    }
}

impl Worker {
    async fn spawn(
        diagnostics: Arc<Diagnostics>,
        ai_config: &std::path::Path,
    ) -> Result<Self, String> {
        let mut command;
        if cfg!(debug_assertions) {
            let python = std::env::var_os("OPENDESK_PYTHON")
                .ok_or("Set OPENDESK_PYTHON or launch using npm run dev")?;
            let source = std::env::var_os("OPENDESK_WORKER_SOURCE")
                .map(PathBuf::from)
                .unwrap_or_else(|| {
                    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                        .join("../../../../apps/composition/worker")
                });
            command = Command::new(python);
            command.arg("-u").arg(source.join("freeze_entry.py"));
        } else {
            let executable = std::env::current_exe().map_err(|e| e.to_string())?;
            let name = if cfg!(windows) {
                "opendesk-worker.exe"
            } else {
                "opendesk-worker"
            };
            command = Command::new(
                executable
                    .parent()
                    .ok_or("Invalid executable directory")?
                    .join(name),
            );
        }
        command.env("OPENDESK_AI_CONFIG_DIR", ai_config);
        let ManagedIo {
            child,
            stdin,
            stdout,
            job,
        } = managed_io::spawn(&mut command, WorkerKind::Framework, diagnostics.clone()).await?;
        Ok(Self {
            child,
            stdin,
            stdout,
            _job: job,
            diagnostics,
        })
    }
    async fn request(&mut self, method: &str, params: Value) -> Result<Value, RequestError> {
        let id = uuid::Uuid::new_v4().to_string();
        let started = std::time::Instant::now();
        let result = self.exchange(&id, method, params).await;
        self.diagnostics.record(
            if result.is_ok() { "info" } else { "error" },
            "worker.response",
            &format!(
                "requestId={id} method={method} elapsedMs={} outcome={}",
                started.elapsed().as_millis(),
                if result.is_ok() { "success" } else { "failure" }
            ),
        );
        result
    }
    async fn exchange(
        &mut self,
        id: &str,
        method: &str,
        params: Value,
    ) -> Result<Value, RequestError> {
        let frame = managed_io::request_frame(id, method, params)?.ok_or("REQUEST_TOO_LARGE")?;
        self.stdin
            .write_all(&frame)
            .await
            .map_err(|e| e.to_string())?;
        self.stdin.flush().await.map_err(|e| e.to_string())?;
        let line = bounded_line(&mut self.stdout).await?;
        if line.is_empty() {
            return Err("WORKER_DISCONNECTED: outcome unknown; no automatic replay".into());
        }
        let response: Value =
            serde_json::from_slice(&line).map_err(|e| format!("INVALID_WORKER_RESPONSE: {e}"))?;
        if response["protocolVersion"] != 1 || response["id"] != id {
            return Err("WORKER_PROTOCOL_MISMATCH".into());
        }
        if let Some(error) = response.get("error") {
            return Err(RequestError::Remote {
                code: error["code"]
                    .as_str()
                    .ok_or("INVALID_ERROR_ENVELOPE")?
                    .into(),
                message: error["message"]
                    .as_str()
                    .ok_or("INVALID_ERROR_ENVELOPE")?
                    .into(),
            });
        }
        response
            .get("result")
            .cloned()
            .ok_or("WORKER_RESPONSE_MISSING_RESULT".into())
    }
}

async fn bounded_line<R: tokio::io::AsyncBufRead + Unpin>(
    reader: &mut R,
) -> Result<Vec<u8>, String> {
    match managed_io::read_frame(reader, &mut Vec::new(), MAX_FRAME).await {
        Ok(line) => Ok(line),
        Err(FrameError::Disconnected) => Ok(Vec::new()),
        Err(FrameError::Truncated) => Err("TRUNCATED_WORKER_FRAME".into()),
        Err(FrameError::TooLarge) => Err("WORKER_FRAME_TOO_LARGE".into()),
        Err(FrameError::Io(error)) => Err(error),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn framework_frame_limit_handles_split_crlf_and_retains_the_next_line() {
        tauri::async_runtime::block_on(async {
            let mut bytes = vec![b'a'; MAX_FRAME];
            bytes.extend_from_slice(b"\r\nnext\n");
            let mut input = BufReader::with_capacity(257, &bytes[..]);
            assert_eq!(bounded_line(&mut input).await.unwrap().len(), MAX_FRAME);
            assert_eq!(bounded_line(&mut input).await.unwrap(), b"next");
            assert!(bounded_line(&mut input).await.unwrap().is_empty());
            let mut over = vec![b'a'; MAX_FRAME + 1];
            over.push(b'\n');
            let error = bounded_line(&mut BufReader::new(&over[..]))
                .await
                .unwrap_err();
            assert_eq!(error, "WORKER_FRAME_TOO_LARGE");
        });
    }

    #[cfg(debug_assertions)]
    #[test]
    fn framework_process_drains_stderr_and_never_replays_a_timed_out_write() {
        // Isolate the debug worker override from parallel tests and real application data.
        if let Some(path) = std::env::var_os("OPENDESK_TEST_WORKER_ROOT") {
            let root = PathBuf::from(path);
            tauri::async_runtime::block_on(async {
                let manager = WorkerManager::new(Arc::new(Diagnostics::new(&root)), root.clone());
                manager.call("runtime.ping", json!({})).await.unwrap();
                let error = manager
                    .call("ai.settings.save", json!({}))
                    .await
                    .unwrap_err();
                assert!(error.starts_with("WORKER_TIMEOUT"), "{error}");
                assert_eq!(manager.state().await, "stopped");
                assert_eq!(std::fs::read(root.join("calls")).unwrap(), b"x");
            });
            return;
        }
        let root = std::env::temp_dir().join(format!("worker-noise-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir(&root).unwrap();
        std::fs::write(
            root.join("freeze_entry.py"),
            r#"
import json, os, pathlib, sys, time
for line in sys.stdin:
    request = json.loads(line)
    if request['method'] == 'runtime.ping':
        sys.stderr.buffer.write(b'\n' + b'x' * 2200000 + b'\nend\n')
        sys.stderr.flush()
    if request['method'] == 'ai.settings.save':
        with (pathlib.Path(os.environ['OPENDESK_AI_CONFIG_DIR']) / 'calls').open('ab') as f:
            f.write(b'x')
        time.sleep(60)
    print(json.dumps(dict(protocolVersion=1, id=request['id'],
                          result=dict(protocolVersion=1, worker='opendesk-python'))), flush=True)
"#,
        )
        .unwrap();
        let result = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "worker::tests::framework_process_drains_stderr_and_never_replays_a_timed_out_write"])
            .env("OPENDESK_TEST_WORKER_ROOT", &root)
            .env("OPENDESK_WORKER_SOURCE", &root)
            .env("OPENDESK_PYTHON", std::env::var_os("OPENDESK_PYTHON").unwrap_or_else(|| "python".into()))
            .output().unwrap();
        std::fs::remove_dir_all(root).unwrap();
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stdout)
        );
    }

    #[test]
    fn frame_reader_rejects_truncation_and_oversize() {
        tauri::async_runtime::block_on(async {
            let mut valid = BufReader::new(&b"{\"ok\":true}\n"[..]);
            assert_eq!(bounded_line(&mut valid).await.unwrap(), br#"{"ok":true}"#);
            let mut truncated = BufReader::new(&b"unfinished"[..]);
            assert!(bounded_line(&mut truncated).await.is_err());
            let oversized = vec![b'x'; MAX_FRAME + 3];
            assert!(bounded_line(&mut BufReader::new(oversized.as_slice()))
                .await
                .is_err());
        });
    }
}
