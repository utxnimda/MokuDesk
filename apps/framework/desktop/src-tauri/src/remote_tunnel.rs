//! Opt-in Cloudflare Quick Tunnel (`cloudflared`) installer & Job-owned process manager.
//! Uses the exact same outbound HTTPS/HTTP2 tunnel mechanism as T3 Connect: no VPN driver,
//! no virtual NIC, no admin privileges, no inbound firewall ports.
use crate::{atomic_file, diagnostics::Diagnostics, process_job::OwnedJob};
use futures_util::StreamExt;
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{Read, Write},
    net::UdpSocket,
    path::{Path, PathBuf},
    process::Stdio,
    time::Duration,
};
use tokio::{
    io::{AsyncBufReadExt, BufReader},
    process::{Child, Command},
    sync::oneshot,
    task::JoinHandle,
};

pub const CLOUDFLARED_VERSION: &str = "2026.12.2";
pub const CLOUDFLARED_URL: &str =
    "https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-windows-amd64.exe";
pub const CLOUDFLARED_SHA256: &str =
    "6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264";
const MAX_BINARY_BYTES: u64 = 128 * 1024 * 1024;

pub fn managed_binary_path(data_root: &Path) -> PathBuf {
    data_root
        .join("tools")
        .join("cloudflared")
        .join(CLOUDFLARED_VERSION)
        .join("cloudflared.exe")
}

fn sha256_file(path: &Path) -> Result<String, String> {
    let mut file = File::open(path).map_err(|e| format!("无法打开 cloudflared: {e}"))?;
    let mut hash = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file
            .read(&mut buf)
            .map_err(|e| format!("读取 cloudflared 失败: {e}"))?;
        if n == 0 {
            break;
        }
        hash.update(&buf[..n]);
    }
    Ok(format!("{:x}", hash.finalize()))
}

/// Locate a verified managed cloudflared binary, or fall back to an explicit PATH binary.
pub fn resolve_cloudflared(data_root: &Path) -> Option<PathBuf> {
    let managed = managed_binary_path(data_root);
    if let Ok(meta) = fs::symlink_metadata(&managed) {
        if meta.is_file() && !meta.file_type().is_symlink() {
            if sha256_file(&managed)
                .ok()
                .is_some_and(|digest| digest == CLOUDFLARED_SHA256)
            {
                return Some(managed);
            }
        }
    }
    // Check PATH fallback without executing anything.
    if let Some(paths) = std::env::var_os("PATH") {
        for dir in std::env::split_paths(&paths) {
            let candidate = dir.join(if cfg!(windows) {
                "cloudflared.exe"
            } else {
                "cloudflared"
            });
            if let Ok(meta) = fs::symlink_metadata(&candidate) {
                if meta.is_file() && !meta.file_type().is_symlink() {
                    return Some(candidate);
                }
            }
        }
    }
    None
}

/// Download the pinned official cloudflared release after explicit user request, verify SHA-256,
/// and atomically publish into `<data_root>/tools/cloudflared/<version>/cloudflared.exe`.
pub async fn install_cloudflared(
    data_root: &Path,
    diagnostics: &Diagnostics,
) -> Result<PathBuf, String> {
    let dest = managed_binary_path(data_root);
    if let Ok(meta) = fs::symlink_metadata(&dest) {
        if meta.is_file()
            && !meta.file_type().is_symlink()
            && sha256_file(&dest).ok().as_deref() == Some(CLOUDFLARED_SHA256)
        {
            return Ok(dest);
        }
    }
    let parent = dest.parent().ok_or("无效的 cloudflared 存储目录。")?;
    fs::create_dir_all(parent).map_err(|e| format!("创建 cloudflared 目录失败: {e}"))?;

    diagnostics.record(
        "info",
        "remote.cloudflared.download_start",
        &format!("version={CLOUDFLARED_VERSION}"),
    );

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(180))
        .user_agent(concat!("MokuDesk/", env!("CARGO_PKG_VERSION")))
        .build()
        .map_err(|e| format!("初始化下载客户端失败: {e}"))?;

    let response = client
        .get(CLOUDFLARED_URL)
        .send()
        .await
        .map_err(|e| format!("下载官方 cloudflared 失败，请检查网络连通性: {e}"))?;
    if !response.status().is_success() {
        return Err(format!(
            "下载官方 cloudflared 返回 HTTP {}",
            response.status().as_u16()
        ));
    }
    if let Some(len) = response.content_length() {
        if len > MAX_BINARY_BYTES {
            return Err("cloudflared 下载体积超过安全上限。".into());
        }
    }

    let temp_path = parent.join(format!("cloudflared-{}.part", uuid::Uuid::new_v4()));
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp_path)
        .map_err(|e| format!("创建临时下载文件失败: {e}"))?;

    let mut hasher = Sha256::new();
    let mut total: u64 = 0;
    let mut stream = response.bytes_stream();
    let write_res: Result<(), String> = async {
        while let Some(chunk) = stream.next().await {
            let bytes = chunk.map_err(|e| format!("下载流中断: {e}"))?;
            total = total.saturating_add(bytes.len() as u64);
            if total > MAX_BINARY_BYTES {
                return Err("cloudflared 下载体积超过安全上限。".into());
            }
            hasher.update(&bytes);
            file.write_all(&bytes)
                .map_err(|e| format!("写入临时文件失败: {e}"))?;
        }
        file.sync_all()
            .map_err(|e| format!("刷盘临时文件失败: {e}"))?;
        Ok(())
    }
    .await;
    drop(file);

    if let Err(error) = write_res {
        let _ = fs::remove_file(&temp_path);
        return Err(error);
    }

    let actual_digest = format!("{:x}", hasher.finalize());
    if actual_digest != CLOUDFLARED_SHA256 {
        let _ = fs::remove_file(&temp_path);
        return Err(format!(
            "cloudflared SHA-256 校验不匹配（期望 {CLOUDFLARED_SHA256}，实际 {actual_digest}），已拒绝使用。"
        ));
    }

    atomic_file::replace_file(&temp_path, &dest).map_err(|e| {
        let _ = fs::remove_file(&temp_path);
        format!("发布 cloudflared 文件失败: {e}")
    })?;

    diagnostics.record(
        "info",
        "remote.cloudflared.installed",
        &format!("version={CLOUDFLARED_VERSION} bytes={total}"),
    );
    Ok(dest)
}

/// Parse a strict `https://<slug>.trycloudflare.com` URL from a cloudflared log line.
pub fn extract_trycloudflare_url(line: &str) -> Option<String> {
    let start = line.find("https://")?;
    let rest = &line[start..];
    let end = rest
        .find(|c: char| c.is_whitespace() || matches!(c, '|' | '"' | '\'' | ')' | ']' | '>'))
        .unwrap_or(rest.len());
    let candidate = rest[..end].trim_end_matches('/');
    let host = candidate.strip_prefix("https://")?;
    let slug = host.strip_suffix(".trycloudflare.com")?;
    if !slug.is_empty()
        && slug.len() <= 80
        && !slug.starts_with('-')
        && !slug.ends_with('-')
        && slug
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    {
        Some(candidate.to_owned())
    } else {
        None
    }
}

/// Non-intrusive kernel route lookup for the preferred local LAN IPv4 address (no packets sent).
pub fn detect_lan_ipv4() -> Option<String> {
    for target in ["192.168.1.1:80", "10.0.0.1:80", "8.8.8.8:80"] {
        if let Ok(socket) = UdpSocket::bind("0.0.0.0:0") {
            if socket.connect(target).is_ok() {
                if let Ok(addr) = socket.local_addr() {
                    if let std::net::IpAddr::V4(ip) = addr.ip() {
                        if !ip.is_loopback() && !ip.is_unspecified() && !ip.is_link_local() {
                            return Some(ip.to_string());
                        }
                    }
                }
            }
        }
    }
    None
}

pub struct ManagedTunnel {
    pub public_url: String,
    child: Child,
    _job: OwnedJob,
    _drain: JoinHandle<()>,
}

impl ManagedTunnel {
    /// Start a Job-owned `cloudflared` Quick Tunnel pointing strictly at `http://127.0.0.1:<local_port>`.
    pub async fn start(
        binary: &Path,
        local_port: u16,
        label: &str,
        diagnostics: std::sync::Arc<Diagnostics>,
    ) -> Result<Self, String> {
        let mut cmd = Command::new(binary);
        cmd.args([
            "tunnel",
            "--no-autoupdate",
            "--protocol",
            "http2",
            "--url",
            &format!("http://127.0.0.1:{local_port}"),
        ])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .kill_on_drop(true);

        #[cfg(windows)]
        {
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            const CREATE_SUSPENDED: u32 = 0x0000_0004;
            cmd.creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED);
        }

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("启动 cloudflared 隧道({label})失败: {e}"))?;
        let pid = child
            .id()
            .ok_or_else(|| format!("无法获取 cloudflared({label}) 进程标识。"))?;
        let job = match OwnedJob::attach(pid) {
            Ok(job) => job,
            Err(error) => {
                let _ = child.kill().await;
                return Err(format!("绑定 cloudflared({label}) 进程所有权失败: {error}"));
            }
        };

        let stderr = child
            .stderr
            .take()
            .ok_or_else(|| format!("无法读取 cloudflared({label}) 日志输出。"))?;

        let (url_tx, url_rx) = oneshot::channel::<Result<String, String>>();
        let diag = diagnostics.clone();
        let tag = label.to_owned();
        let drain = tokio::spawn(async move {
            let mut reader = BufReader::new(stderr).lines();
            let mut sender = Some(url_tx);
            let mut last_err = String::new();
            while let Ok(Some(line)) = reader.next_line().await {
                if let Some(found) = extract_trycloudflare_url(&line) {
                    if let Some(tx) = sender.take() {
                        let _ = tx.send(Ok(found));
                    }
                } else if line.contains("ERR") || line.contains("failed") {
                    last_err = line.chars().take(200).collect();
                }
            }
            if let Some(tx) = sender.take() {
                let msg = if last_err.is_empty() {
                    format!("cloudflared({tag}) 未输出隧道地址即退出。")
                } else {
                    format!("cloudflared({tag}) 启动失败: {last_err}")
                };
                diag.record("warn", "remote.cloudflared.exited", &msg);
                let _ = tx.send(Err(msg));
            }
        });

        let public_url = match tokio::time::timeout(Duration::from_secs(22), url_rx).await {
            Ok(Ok(Ok(url))) => url,
            Ok(Ok(Err(error))) => {
                let _ = child.kill().await;
                drain.abort();
                return Err(error);
            }
            Ok(Err(_)) => {
                let _ = child.kill().await;
                drain.abort();
                return Err(format!("cloudflared({label}) 日志通道异常关闭。"));
            }
            Err(_) => {
                let _ = child.kill().await;
                drain.abort();
                return Err(format!(
                    "等待 cloudflared({label}) 分配 HTTPS 隧道地址超时（22 秒），请检查网络是否可访问 Cloudflare。"
                ));
            }
        };

        diagnostics.record(
            "info",
            "remote.cloudflared.ready",
            &format!("label={label} port={local_port} url={public_url}"),
        );
        Ok(Self {
            public_url,
            child,
            _job: job,
            _drain: drain,
        })
    }

    pub async fn stop(mut self) {
        let _ = self.child.kill().await;
        let _ = tokio::time::timeout(Duration::from_secs(2), self.child.wait()).await;
        self._drain.abort();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extracts_only_valid_trycloudflare_https_urls() {
        let sample = "2026-12-18T09:00:00Z INF |  https://solar-pine-demo-123.trycloudflare.com  |";
        assert_eq!(
            extract_trycloudflare_url(sample).as_deref(),
            Some("https://solar-pine-demo-123.trycloudflare.com")
        );
        assert_eq!(extract_trycloudflare_url("http://insecure.trycloudflare.com"), None);
        assert_eq!(extract_trycloudflare_url("https://evil.example.com"), None);
        assert_eq!(extract_trycloudflare_url("https://-bad.trycloudflare.com"), None);
    }
}
