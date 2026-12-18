//! Bounded transport for host-owned JSONL workers. Callers own protocol and timeout policy.
use crate::{diagnostics::Diagnostics, process_job::OwnedJob};
use serde_json::{json, Value};
use std::{process::Stdio, sync::Arc};
use tokio::{
    io::{AsyncBufRead, AsyncBufReadExt, BufReader},
    process::{Child, ChildStdin, ChildStdout, Command},
};

pub const REQUEST_LIMIT: usize = 65_536;
pub const RESPONSE_LIMIT: usize = 2 * 1024 * 1024;
const STDERR_LIMIT: usize = 65_536;

pub struct ManagedIo {
    pub child: Child,
    pub stdin: ChildStdin,
    pub stdout: BufReader<ChildStdout>,
    pub job: OwnedJob,
}

pub enum WorkerKind {
    Framework,
    Module(String),
}

pub async fn spawn(
    command: &mut Command,
    kind: WorkerKind,
    diagnostics: Arc<Diagnostics>,
) -> Result<ManagedIo, String> {
    let (prefix, exited, no_input, no_output) = match &kind {
        WorkerKind::Framework => (
            "WORKER",
            "Worker exited before ownership established",
            "Worker stdin unavailable",
            "Worker stdout unavailable",
        ),
        WorkerKind::Module(_) => (
            "MODULE",
            "MODULE_PROCESS_EXITED",
            "MODULE_STDIN_UNAVAILABLE",
            "MODULE_STDOUT_UNAVAILABLE",
        ),
    };
    command
        .env_remove("PYTHONPATH")
        .env_remove("PYTHONHOME")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    // Attach before even a Python redirector can spawn descendants. OwnedJob resumes the process.
    #[cfg(windows)]
    command.creation_flags(0x08000000 | 0x00000004);
    let mut child = command
        .spawn()
        .map_err(|e| format!("{prefix}_START_FAILED: {e}"))?;
    let job = match OwnedJob::attach(child.id().ok_or(exited)?) {
        Ok(job) => job,
        Err(error) => {
            let _ = child.kill().await;
            return Err(format!("{prefix}_OWNERSHIP_FAILED: {error}"));
        }
    };
    let stdin = child.stdin.take().ok_or(no_input)?;
    let stdout = BufReader::new(child.stdout.take().ok_or(no_output)?);
    if let Some(stderr) = child.stderr.take() {
        tauri::async_runtime::spawn(async move {
            let result = drain_stderr(BufReader::new(stderr), |line, oversized| {
                match &kind {
                    WorkerKind::Framework if !oversized => {
                        diagnostics.record("info", "worker.stderr", &String::from_utf8_lossy(line));
                    }
                    WorkerKind::Framework => {
                        diagnostics.record("warn", "worker.stderr", "oversized line omitted")
                    }
                    WorkerKind::Module(id) => {
                        // Never put private package output in framework logs.
                        let size = if oversized {
                            "over-limit".into()
                        } else {
                            line.len().to_string()
                        };
                        diagnostics.record(
                            "info",
                            "module.stderr",
                            &format!("moduleId={id} bytes={size}"),
                        );
                    }
                }
            })
            .await;
            if let Err(error) = result {
                diagnostics.record(
                    "warn",
                    "worker.stderr_read_failed",
                    &format!("{prefix}: {error}"),
                );
            }
        });
    }
    Ok(ManagedIo {
        child,
        stdin,
        stdout,
        job,
    })
}

// Empty or excessive log lines must not close the pipe or stop later diagnostics.
async fn drain_stderr(
    mut stream: impl AsyncBufRead + Unpin,
    mut record: impl FnMut(&[u8], bool),
) -> std::io::Result<()> {
    let mut line = Vec::new();
    let mut oversized = false;
    loop {
        let chunk = stream.fill_buf().await?;
        let eof = chunk.is_empty();
        let end = chunk.iter().position(|&b| b == b'\n');
        let count = end.unwrap_or(chunk.len());
        oversized |= line.len() + count > STDERR_LIMIT + 1;
        if !oversized {
            line.extend_from_slice(&chunk[..count]);
        }
        stream.consume(count + usize::from(end.is_some()));
        if end.is_some() || eof {
            if line.last() == Some(&b'\r') {
                line.pop();
            }
            if !line.is_empty() || oversized {
                record(&line, oversized || line.len() > STDERR_LIMIT);
            }
            if eof {
                return Ok(());
            }
            line.clear();
            oversized = false;
        }
    }
}

pub fn request_frame(id: &str, method: &str, params: Value) -> Result<Option<Vec<u8>>, String> {
    let mut frame =
        serde_json::to_vec(&json!({"protocolVersion":1,"id":id,"method":method,"params":params}))
            .map_err(|e| e.to_string())?;
    if frame.len() > REQUEST_LIMIT {
        return Ok(None);
    }
    frame.push(b'\n');
    Ok(Some(frame))
}

#[derive(Debug)]
pub enum FrameError {
    Io(String),
    Disconnected,
    Truncated,
    TooLarge,
}

// The caller can keep partial bytes across a cancelled read. Consume exactly one LF or CRLF.
pub async fn read_frame(
    reader: &mut (impl AsyncBufRead + Unpin),
    output: &mut Vec<u8>,
    maximum: usize,
) -> Result<Vec<u8>, FrameError> {
    loop {
        let chunk = reader
            .fill_buf()
            .await
            .map_err(|e| FrameError::Io(e.to_string()))?;
        if chunk.is_empty() {
            return Err(if output.is_empty() {
                FrameError::Disconnected
            } else {
                FrameError::Truncated
            });
        }
        let end = chunk.iter().position(|&b| b == b'\n').map(|n| n + 1);
        let count = end.unwrap_or(chunk.len());
        if output.len() + count > maximum + 2 {
            return Err(FrameError::TooLarge);
        }
        output.extend_from_slice(&chunk[..count]);
        reader.consume(count);
        if end.is_some() {
            output.pop();
            if output.last() == Some(&b'\r') {
                output.pop();
            }
            if output.len() > maximum {
                return Err(FrameError::TooLarge);
            }
            return Ok(std::mem::take(output));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn drain_resumes_after_blank_and_oversized_lines() {
        tauri::async_runtime::block_on(async {
            let mut bytes = vec![b'\n'];
            bytes.extend(vec![b'x'; STDERR_LIMIT + 10]);
            bytes.extend_from_slice(b"\nnext\r\nend");
            let mut records = Vec::new();
            drain_stderr(BufReader::with_capacity(31, &bytes[..]), |line, omitted| {
                records.push(if omitted { None } else { Some(line.to_vec()) });
            })
            .await
            .unwrap();
            assert_eq!(
                records,
                [None, Some(b"next".to_vec()), Some(b"end".to_vec())]
            );
        });
    }
}
