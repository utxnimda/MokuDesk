//! HTTP/1.1 + SSE + WebSocket-capable remote gateway.
//! Supports three opt-in transports:
//!   1. Cloudflared (default): binds strictly to 127.0.0.1 and manages Job-owned `cloudflared` Quick Tunnels (T3 Connect principle).
//!   2. Lan: binds explicitly to 0.0.0.0 for same-Wi-Fi / hotspot direct access.
//!   3. Tailscale: binds strictly to 127.0.0.1 for Tailscale Serve HTTPS forwarding.
use crate::{
    diagnostics::Diagnostics,
    module_packages::{MobileMode, ModuleManager},
    remote_access::{RemoteAccessStore, RemoteConfig, RemoteTransportMode},
    remote_tunnel::{detect_lan_ipv4, resolve_cloudflared, ManagedTunnel},
    settings::SettingsStore,
    smart,
};
use futures_util::future::{select, Either};
use serde::Serialize;
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    net::SocketAddr,
    path::PathBuf,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::{broadcast, watch},
    task::JoinHandle,
};

const COOKIE_NAME: &str = "moku_remote";
const CSRF_HEADER: &str = "x-moku-client";
const CSRF_VALUE: &str = "mobile-v1";
const MAX_HEADER_BYTES: usize = 32 * 1024;
const MAX_RPC_BODY_BYTES: usize = 64 * 1024;
const MAX_ASSET_BYTES: u64 = 16 * 1024 * 1024;

pub type AssetResolver = Arc<dyn Fn(&str) -> Option<(Vec<u8>, String)> + Send + Sync>;

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BoundWebAppPort {
    pub module_id: String,
    pub local_port: u16,
    pub public_port: u16,
    pub public_url: Option<String>,
}

#[derive(Clone, Debug, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct GatewayRuntimeStatus {
    pub running: bool,
    pub transport_mode: RemoteTransportMode,
    pub main_port: Option<u16>,
    pub public_url: Option<String>,
    pub bound_webapps: Vec<BoundWebAppPort>,
    pub last_error: Option<String>,
}

#[derive(Clone, Debug)]
pub enum GatewayEvent {
    Revoked(String),
    CatalogChanged,
    SettingsChanged,
}

pub struct GatewayContext {
    pub data_root: PathBuf,
    pub store: Arc<RemoteAccessStore>,
    pub settings: SettingsStore,
    pub modules: Option<Arc<ModuleManager>>,
    pub smart: Arc<smart::Runtime>,
    pub diagnostics: Arc<Diagnostics>,
    pub assets: AssetResolver,
    pub events: broadcast::Sender<GatewayEvent>,
    pub status_cache: Arc<Mutex<GatewayRuntimeStatus>>,
}

struct RunningState {
    shutdown: watch::Sender<bool>,
    handles: Vec<JoinHandle<()>>,
    tunnels: Vec<ManagedTunnel>,
}

pub struct RemoteGateway {
    inner: tokio::sync::Mutex<Option<RunningState>>,
    status_cache: Arc<Mutex<GatewayRuntimeStatus>>,
    events: broadcast::Sender<GatewayEvent>,
}

impl Default for RemoteGateway {
    fn default() -> Self {
        Self::new()
    }
}

impl RemoteGateway {
    pub fn new() -> Self {
        let (events, _) = broadcast::channel(64);
        Self {
            inner: tokio::sync::Mutex::new(None),
            status_cache: Arc::new(Mutex::new(GatewayRuntimeStatus::default())),
            events,
        }
    }

    pub fn event_sender(&self) -> broadcast::Sender<GatewayEvent> {
        self.events.clone()
    }

    pub fn status_handle(&self) -> Arc<Mutex<GatewayRuntimeStatus>> {
        self.status_cache.clone()
    }

    pub fn notify_revoked(&self, device_id: &str) {
        let _ = self.events.send(GatewayEvent::Revoked(device_id.to_owned()));
    }

    pub fn notify_catalog_changed(&self) {
        let _ = self.events.send(GatewayEvent::CatalogChanged);
    }

    pub fn notify_settings_changed(&self) {
        let _ = self.events.send(GatewayEvent::SettingsChanged);
    }

    pub fn status(&self) -> GatewayRuntimeStatus {
        self.status_cache
            .lock()
            .map(|guard| guard.clone())
            .unwrap_or_default()
    }

    pub async fn stop(&self) {
        let existing = { self.inner.lock().await.take() };
        if let Some(running) = existing {
            let _ = running.shutdown.send(true);
            for tunnel in running.tunnels {
                tunnel.stop().await;
            }
            for handle in running.handles {
                let _ = tokio::time::timeout(Duration::from_secs(2), handle).await;
            }
        }
        if let Ok(mut cache) = self.status_cache.lock() {
            *cache = GatewayRuntimeStatus::default();
        }
    }

    pub async fn reconcile(
        &self,
        cfg: &RemoteConfig,
        ctx: Arc<GatewayContext>,
    ) -> GatewayRuntimeStatus {
        self.stop().await;
        if !cfg.enabled {
            return self.status();
        }

        let bind_ip = match cfg.transport_mode {
            RemoteTransportMode::Lan => [0, 0, 0, 0],
            RemoteTransportMode::Cloudflared | RemoteTransportMode::Tailscale => [127, 0, 0, 1],
        };

        let cloudflared_bin = if cfg.transport_mode == RemoteTransportMode::Cloudflared {
            match resolve_cloudflared(&ctx.data_root) {
                Some(path) => Some(path),
                None => {
                    let message = "尚未安装 cloudflared。请先点击下方「一键下载官方 cloudflared」，或切换至「局域网直连」模式。".to_owned();
                    let status = GatewayRuntimeStatus {
                        running: false,
                        transport_mode: cfg.transport_mode,
                        last_error: Some(message),
                        ..GatewayRuntimeStatus::default()
                    };
                    if let Ok(mut cache) = self.status_cache.lock() {
                        *cache = status.clone();
                    }
                    return status;
                }
            }
        } else {
            None
        };

        let (shutdown_tx, shutdown_rx) = watch::channel(false);
        let mut handles = Vec::new();
        let mut tunnels = Vec::new();
        let mut status = GatewayRuntimeStatus {
            running: false,
            transport_mode: cfg.transport_mode,
            main_port: None,
            public_url: None,
            bound_webapps: Vec::new(),
            last_error: None,
        };

        let main_addr: SocketAddr = (bind_ip, cfg.main_port).into();
        let actual_main_port = match TcpListener::bind(main_addr).await {
            Ok(listener) => {
                let port = listener
                    .local_addr()
                    .map(|a| a.port())
                    .unwrap_or(cfg.main_port);
                status.running = true;
                status.main_port = Some(port);
                let main_ctx = ctx.clone();
                let mut rx = shutdown_rx.clone();
                handles.push(tokio::spawn(async move {
                    loop {
                        if *rx.borrow() {
                            break;
                        }
                        let accepted = {
                            let stop = Box::pin(rx.changed());
                            let accept = Box::pin(listener.accept());
                            match select(stop, accept).await {
                                Either::Left(_) => None,
                                Either::Right((res, _)) => Some(res),
                            }
                        };
                        let Some(accepted) = accepted else {
                            if *rx.borrow() {
                                break;
                            }
                            continue;
                        };
                        match accepted {
                            Ok((stream, _)) => {
                                let conn_ctx = main_ctx.clone();
                                let conn_rx = rx.clone();
                                tokio::spawn(async move {
                                    handle_main_connection(stream, conn_ctx, conn_rx).await;
                                });
                            }
                            Err(_) => {
                                tokio::time::sleep(Duration::from_millis(20)).await;
                            }
                        }
                    }
                }));
                port
            }
            Err(error) => {
                let message = format!("远程主网关端口 {} 绑定失败: {error}", cfg.main_port);
                ctx.diagnostics
                    .record("error", "remote.gateway.bind", &message);
                status.last_error = Some(message);
                if let Ok(mut cache) = self.status_cache.lock() {
                    *cache = status.clone();
                }
                return status;
            }
        };

        let lan_ip = if cfg.transport_mode == RemoteTransportMode::Lan {
            if !cfg.lan_host.is_empty() {
                Some(cfg.lan_host.clone())
            } else {
                detect_lan_ipv4()
            }
        } else {
            None
        };

        status.public_url = match cfg.transport_mode {
            RemoteTransportMode::Cloudflared => {
                let bin = cloudflared_bin.as_ref().unwrap();
                match ManagedTunnel::start(bin, actual_main_port, "main", ctx.diagnostics.clone()).await {
                    Ok(tunnel) => {
                        let url = tunnel.public_url.clone();
                        tunnels.push(tunnel);
                        Some(url)
                    }
                    Err(error) => {
                        status.last_error = Some(error);
                        None
                    }
                }
            }
            RemoteTransportMode::Lan => lan_ip
                .as_ref()
                .map(|ip| format!("http://{ip}:{actual_main_port}"))
                .or_else(|| Some(format!("http://127.0.0.1:{actual_main_port}"))),
            RemoteTransportMode::Tailscale => {
                if cfg.tailscale_host.is_empty() {
                    Some(format!("http://127.0.0.1:{actual_main_port}"))
                } else {
                    Some(format!("https://{}", cfg.tailscale_host))
                }
            }
        };

        // Bind one proxy listener per allowed webapp-proxy module with a port mapping.
        for (module_id, mapping) in &cfg.webapp_ports {
            if !cfg.allowed_modules.get(module_id).copied().unwrap_or(false) {
                continue;
            }
            let addr: SocketAddr = (bind_ip, mapping.local_port).into();
            match TcpListener::bind(addr).await {
                Ok(listener) => {
                    let actual_port = listener
                        .local_addr()
                        .map(|a| a.port())
                        .unwrap_or(mapping.local_port);
                    let proxy_ctx = ctx.clone();
                    let target_id = module_id.clone();
                    let mut rx = shutdown_rx.clone();
                    handles.push(tokio::spawn(async move {
                        loop {
                            if *rx.borrow() {
                                break;
                            }
                            let accepted = {
                                let stop = Box::pin(rx.changed());
                                let accept = Box::pin(listener.accept());
                                match select(stop, accept).await {
                                    Either::Left(_) => None,
                                    Either::Right((res, _)) => Some(res),
                                }
                            };
                            let Some(accepted) = accepted else {
                                if *rx.borrow() {
                                    break;
                                }
                                continue;
                            };
                            match accepted {
                                Ok((stream, _)) => {
                                    let conn_ctx = proxy_ctx.clone();
                                    let mid = target_id.clone();
                                    let conn_rx = rx.clone();
                                    tokio::spawn(async move {
                                        handle_webapp_proxy_connection(
                                            stream, conn_ctx, mid, conn_rx,
                                        )
                                        .await;
                                    });
                                }
                                Err(_) => {
                                    tokio::time::sleep(Duration::from_millis(20)).await;
                                }
                            }
                        }
                    }));

                    let public_url = match cfg.transport_mode {
                        RemoteTransportMode::Cloudflared => {
                            let bin = cloudflared_bin.as_ref().unwrap();
                            match ManagedTunnel::start(
                                bin,
                                actual_port,
                                module_id,
                                ctx.diagnostics.clone(),
                            )
                            .await
                            {
                                Ok(tunnel) => {
                                    let url = tunnel.public_url.clone();
                                    tunnels.push(tunnel);
                                    Some(url)
                                }
                                Err(error) => {
                                    status.last_error = Some(error);
                                    None
                                }
                            }
                        }
                        RemoteTransportMode::Lan => lan_ip
                            .as_ref()
                            .map(|ip| format!("http://{ip}:{actual_port}"))
                            .or_else(|| Some(format!("http://127.0.0.1:{actual_port}"))),
                        RemoteTransportMode::Tailscale => {
                            if cfg.tailscale_host.is_empty() {
                                Some(format!("http://127.0.0.1:{actual_port}"))
                            } else {
                                Some(format!(
                                    "https://{}:{}",
                                    cfg.tailscale_host, mapping.public_port
                                ))
                            }
                        }
                    };

                    status.bound_webapps.push(BoundWebAppPort {
                        module_id: module_id.clone(),
                        local_port: actual_port,
                        public_port: mapping.public_port,
                        public_url,
                    });
                }
                Err(error) => {
                    let message = format!(
                        "远程插件端口 {} ({module_id}) 绑定失败: {error}",
                        mapping.local_port
                    );
                    ctx.diagnostics
                        .record("warn", "remote.gateway.webapp_bind", &message);
                    status.last_error = Some(message);
                }
            }
        }

        ctx.diagnostics.record(
            "info",
            "remote.gateway.started",
            &format!(
                "mode={:?} mainPort={} webapps={}",
                cfg.transport_mode,
                actual_main_port,
                status.bound_webapps.len()
            ),
        );
        if let Ok(mut cache) = self.status_cache.lock() {
            *cache = status.clone();
        }
        *self.inner.lock().await = Some(RunningState {
            shutdown: shutdown_tx,
            handles,
            tunnels,
        });
        status
    }
}

struct ParsedHttp {
    method: String,
    target: String,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl ParsedHttp {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    fn path(&self) -> &str {
        self.target.split('?').next().unwrap_or("/")
    }

    fn query_param(&self, key: &str) -> Option<String> {
        let (_, query) = self.target.split_once('?')?;
        for pair in query.split('&') {
            if let Some((k, v)) = pair.split_once('=') {
                if k == key {
                    return Some(v.to_owned());
                }
            }
        }
        None
    }

    fn cookie(&self, name: &str) -> Option<String> {
        for (k, v) in &self.headers {
            if !k.eq_ignore_ascii_case("cookie") {
                continue;
            }
            for part in v.split(';') {
                let trimmed = part.trim();
                if let Some((ck, cv)) = trimmed.split_once('=') {
                    if ck.trim() == name {
                        return Some(cv.trim().to_owned());
                    }
                }
            }
        }
        None
    }
}

async fn read_http_head(
    stream: &mut TcpStream,
) -> Result<(String, String, Vec<(String, String)>, Vec<u8>), &'static str> {
    let mut buf = Vec::with_capacity(2048);
    let mut chunk = [0u8; 2048];
    let header_end = loop {
        if buf.len() > MAX_HEADER_BYTES {
            return Err("HEADER_TOO_LARGE");
        }
        let n = tokio::time::timeout(Duration::from_secs(10), stream.read(&mut chunk))
            .await
            .map_err(|_| "TIMEOUT")?
            .map_err(|_| "IO")?;
        if n == 0 {
            return Err("EOF");
        }
        buf.extend_from_slice(&chunk[..n]);
        if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break pos;
        }
    };
    let head_bytes = &buf[..header_end];
    let rest = buf[header_end + 4..].to_vec();
    let head_str = std::str::from_utf8(head_bytes).map_err(|_| "BAD_UTF8")?;
    let mut lines = head_str.split("\r\n");
    let first = lines.next().ok_or("EMPTY")?;
    let mut parts = first.split_whitespace();
    let method = parts.next().ok_or("BAD_LINE")?.to_owned();
    let target = parts.next().ok_or("BAD_LINE")?.to_owned();
    let _version = parts.next().ok_or("BAD_LINE")?;
    let mut headers = Vec::new();
    for line in lines {
        if line.is_empty() {
            continue;
        }
        let (k, v) = line.split_once(':').ok_or("BAD_HEADER")?;
        headers.push((k.trim().to_owned(), v.trim().to_owned()));
    }
    Ok((method, target, headers, rest))
}

async fn read_http_request(stream: &mut TcpStream) -> Result<ParsedHttp, &'static str> {
    let (method, target, headers, mut body) = read_http_head(stream).await?;
    let content_length = headers
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-length"))
        .and_then(|(_, v)| v.parse::<usize>().ok())
        .unwrap_or(0);
    if content_length > MAX_RPC_BODY_BYTES {
        return Err("BODY_TOO_LARGE");
    }
    let mut chunk = [0u8; 4096];
    while body.len() < content_length {
        let n = tokio::time::timeout(Duration::from_secs(10), stream.read(&mut chunk))
            .await
            .map_err(|_| "TIMEOUT")?
            .map_err(|_| "IO")?;
        if n == 0 {
            return Err("EOF");
        }
        let need = content_length - body.len();
        body.extend_from_slice(&chunk[..n.min(need)]);
    }
    body.truncate(content_length);
    Ok(ParsedHttp {
        method,
        target,
        headers,
        body,
    })
}

async fn write_response(
    stream: &mut TcpStream,
    status: &str,
    content_type: &str,
    extra_headers: &[(&str, String)],
    body: &[u8],
) {
    let mut head = format!(
        "HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\nX-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nConnection: close\r\n",
        body.len()
    );
    for (k, v) in extra_headers {
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    head.push_str("\r\n");
    let _ = stream.write_all(head.as_bytes()).await;
    let _ = stream.write_all(body).await;
    let _ = stream.flush().await;
}

async fn write_json(stream: &mut TcpStream, status: &str, extra: &[(&str, String)], value: &Value) {
    let bytes = serde_json::to_vec(value).unwrap_or_else(|_| b"{}".to_vec());
    let mut headers = vec![("Cache-Control", "no-store".to_owned())];
    headers.extend_from_slice(extra);
    write_response(
        stream,
        status,
        "application/json; charset=utf-8",
        &headers,
        &bytes,
    )
    .await;
}

fn content_type_for(path: &str) -> &'static str {
    let lower = path.to_ascii_lowercase();
    if lower.ends_with(".html") {
        "text/html; charset=utf-8"
    } else if lower.ends_with(".js") || lower.ends_with(".mjs") {
        "application/javascript; charset=utf-8"
    } else if lower.ends_with(".css") {
        "text/css; charset=utf-8"
    } else if lower.ends_with(".json") || lower.ends_with(".webmanifest") {
        "application/manifest+json; charset=utf-8"
    } else if lower.ends_with(".svg") {
        "image/svg+xml"
    } else if lower.ends_with(".png") {
        "image/png"
    } else if lower.ends_with(".webp") {
        "image/webp"
    } else if lower.ends_with(".jpg") || lower.ends_with(".jpeg") {
        "image/jpeg"
    } else if lower.ends_with(".woff2") {
        "font/woff2"
    } else {
        "application/octet-stream"
    }
}

fn auth_device(req: &ParsedHttp, store: &RemoteAccessStore) -> Option<String> {
    let secret = req.cookie(COOKIE_NAME)?;
    store.authenticate_session(&secret).ok().flatten()
}

fn valid_csrf(req: &ParsedHttp) -> bool {
    req.header(CSRF_HEADER)
        .is_some_and(|v| v.eq_ignore_ascii_case(CSRF_VALUE))
}

fn is_secure_transport(req: &ParsedHttp, runtime_public_url: Option<&str>) -> bool {
    req.header("x-forwarded-proto")
        .is_some_and(|v| v.eq_ignore_ascii_case("https"))
        || req
            .header("cf-visitor")
            .is_some_and(|v| v.contains("https"))
        || runtime_public_url.is_some_and(|u| u.starts_with("https://"))
}

async fn handle_main_connection(
    mut stream: TcpStream,
    ctx: Arc<GatewayContext>,
    mut shutdown_rx: watch::Receiver<bool>,
) {
    let req = match read_http_request(&mut stream).await {
        Ok(req) => req,
        Err("BODY_TOO_LARGE" | "HEADER_TOO_LARGE") => {
            write_json(
                &mut stream,
                "413 Payload Too Large",
                &[],
                &json!({"error":"REQUEST_TOO_LARGE"}),
            )
            .await;
            return;
        }
        Err(_) => return,
    };

    let path = req.path().to_owned();
    let method = req.method.to_ascii_uppercase();

    // 1. Public mobile shell assets
    if method == "GET" && (path == "/" || path == "/pair" || path == "/mobile.html") {
        if let Some((bytes, mime)) = (ctx.assets)("mobile.html") {
            let csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-src 'self'; frame-ancestors 'none'";
            write_response(
                &mut stream,
                "200 OK",
                &mime,
                &[
                    ("Content-Security-Policy", csp.into()),
                    ("Cache-Control", "no-store".into()),
                ],
                &bytes,
            )
            .await;
        } else {
            let fallback = b"<!doctype html><meta charset='utf-8'><title>MokuDesk Mobile</title><body style='font-family:sans-serif;padding:24px;background:#0f172a;color:#e2e8f0'><h2>MokuDesk Mobile</h2><p>Mobile frontend assets are not built yet.</p></body>";
            write_response(
                &mut stream,
                "503 Service Unavailable",
                "text/html; charset=utf-8",
                &[],
                fallback,
            )
            .await;
        }
        return;
    }
    if method == "GET" && path == "/manifest.webmanifest" {
        if let Some((bytes, mime)) = (ctx.assets)("mobile-manifest.webmanifest") {
            write_response(
                &mut stream,
                "200 OK",
                &mime,
                &[("Cache-Control", "no-cache".into())],
                &bytes,
            )
            .await;
            return;
        }
    }
    if method == "GET" && path.starts_with("/assets/") {
        let rel = path.trim_start_matches('/');
        if !rel.contains("..") && !rel.contains('\\') {
            if let Some((bytes, mime)) = (ctx.assets)(rel) {
                write_response(
                    &mut stream,
                    "200 OK",
                    &mime,
                    &[("Cache-Control", "public, max-age=31536000, immutable".into())],
                    &bytes,
                )
                .await;
                return;
            }
        }
        write_response(
            &mut stream,
            "404 Not Found",
            "text/plain; charset=utf-8",
            &[],
            b"Not found",
        )
        .await;
        return;
    }

    // 2. Pairing exchange
    if method == "POST" && path == "/api/remote/pair" {
        if !valid_csrf(&req) {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"error":"CSRF_REQUIRED"}),
            )
            .await;
            return;
        }
        let Ok(payload) = serde_json::from_slice::<Value>(&req.body) else {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"error":"INVALID_JSON"}),
            )
            .await;
            return;
        };
        let token = payload["token"].as_str().unwrap_or("");
        let name = payload["deviceName"].as_str().unwrap_or("iPhone Safari");
        match ctx.store.consume_pair_token(token, name) {
            Ok((device, secret)) => {
                let pub_url = ctx
                    .status_cache
                    .lock()
                    .ok()
                    .and_then(|s| s.public_url.clone());
                let secure_flag = if is_secure_transport(&req, pub_url.as_deref()) {
                    "; Secure"
                } else {
                    ""
                };
                let cookie = format!(
                    "{COOKIE_NAME}={secret}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure_flag}"
                );
                ctx.diagnostics
                    .record("info", "remote.device.paired", &format!("deviceId={}", device.id));
                write_json(
                    &mut stream,
                    "200 OK",
                    &[("Set-Cookie", cookie)],
                    &json!({"ok": true, "device": {"id": device.id, "name": device.name}}),
                )
                .await;
            }
            Err(error) => {
                ctx.diagnostics
                    .record("warn", "remote.pair.rejected", &error);
                let code = if error.starts_with("PAIR_RATE_LIMITED") {
                    "429 Too Many Requests"
                } else {
                    "401 Unauthorized"
                };
                write_json(&mut stream, code, &[], &json!({"ok": false, "error": error})).await;
            }
        }
        return;
    }

    // 3. Authenticated endpoints
    let Some(device_id) = auth_device(&req, &ctx.store) else {
        write_json(
            &mut stream,
            "401 Unauthorized",
            &[],
            &json!({"ok": false, "error": "REMOTE_UNAUTHORIZED"}),
        )
        .await;
        return;
    };

    if method == "POST" && path == "/api/remote/logout" {
        if !valid_csrf(&req) {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"error":"CSRF_REQUIRED"}),
            )
            .await;
            return;
        }
        let _ = ctx.store.revoke_device(&device_id);
        let _ = ctx.events.send(GatewayEvent::Revoked(device_id.clone()));
        if let Some(manager) = &ctx.modules {
            manager.release_remote_device(&device_id).await;
        }
        let clear = format!("{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0");
        write_json(
            &mut stream,
            "200 OK",
            &[("Set-Cookie", clear)],
            &json!({"ok": true}),
        )
        .await;
        return;
    }

    if method == "GET" && path == "/api/remote/bootstrap" {
        let cfg = match ctx.store.load() {
            Ok(c) => c,
            Err(e) => {
                write_json(
                    &mut stream,
                    "500 Internal Server Error",
                    &[],
                    &json!({"ok": false, "error": e}),
                )
                .await;
                return;
            }
        };
        let rt_snapshot = ctx
            .status_cache
            .lock()
            .map(|g| g.clone())
            .unwrap_or_default();
        let webapp_urls: BTreeMap<String, String> = rt_snapshot
            .bound_webapps
            .iter()
            .filter_map(|w| w.public_url.as_ref().map(|u| (w.module_id.clone(), u.clone())))
            .collect();
        let settings = ctx.settings.load().unwrap_or_default();
        let mut modules_out = Vec::new();
        if let Some(manager) = &ctx.modules {
            if let Ok(list) = manager.mobile_catalog(&cfg.allowed_modules) {
                for item in list {
                    if !item.allowed {
                        continue;
                    }
                    let (ui_url, webapp_url) = match item.mode {
                        MobileMode::WebappProxy => (None, webapp_urls.get(&item.id).cloned()),
                        MobileMode::Dedicated | MobileMode::Responsive => {
                            let rel = item.entry.strip_prefix("frontend/").unwrap_or(&item.entry);
                            (Some(format!("/m/{}/ui/{rel}", item.id)), None)
                        }
                    };
                    modules_out.push(json!({
                        "id": item.id,
                        "label": item.label,
                        "version": item.version,
                        "digest": item.digest,
                        "mode": item.mode,
                        "webApp": item.web_app,
                        "running": item.running,
                        "methods": item.methods,
                        "uiUrl": ui_url,
                        "webappUrl": webapp_url,
                    }));
                }
            }
        }
        let smart_pet = ctx.smart.remote_pet_summary();
        let device_name = cfg
            .devices
            .iter()
            .find(|d| d.id == device_id)
            .map(|d| d.name.clone())
            .unwrap_or_default();
        write_json(
            &mut stream,
            "200 OK",
            &[],
            &json!({
                "ok": true,
                "hostVersion": env!("CARGO_PKG_VERSION"),
                "deviceId": device_id,
                "deviceName": device_name,
                "appearance": {
                    "theme": settings.theme,
                    "uiStyle": settings.ui_style,
                    "frosted": settings.frosted_glass,
                },
                "smart": smart_pet,
                "modules": modules_out,
            }),
        )
        .await;
        return;
    }

    if method == "GET" && path == "/api/smart/snapshot" {
        let pet = ctx.smart.remote_pet_summary();
        write_json(&mut stream, "200 OK", &[], &json!({"ok": true, "pet": pet})).await;
        return;
    }

    if method == "GET" && path == "/api/remote/events" {
        let header = "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\nCache-Control: no-store\r\nConnection: keep-alive\r\nX-Content-Type-Options: nosniff\r\n\r\n: connected\n\n";
        if stream.write_all(header.as_bytes()).await.is_err() {
            return;
        }
        let mut rx = ctx.events.subscribe();
        loop {
            if *shutdown_rx.borrow() {
                break;
            }
            let outcome = {
                let stop = Box::pin(shutdown_rx.changed());
                let next_evt = Box::pin(tokio::time::timeout(Duration::from_secs(20), rx.recv()));
                match select(stop, next_evt).await {
                    Either::Left(_) => None,
                    Either::Right((res, _)) => Some(res),
                }
            };
            let Some(outcome) = outcome else {
                if *shutdown_rx.borrow() {
                    break;
                }
                continue;
            };
            match outcome {
                Err(_) => {
                    if stream.write_all(b": ping\n\n").await.is_err() {
                        break;
                    }
                }
                Ok(evt) => match evt {
                    Ok(GatewayEvent::Revoked(revoked_id)) if revoked_id == device_id => {
                        let _ = stream
                            .write_all(b"event: revoked\ndata: {\"reason\":\"revoked\"}\n\n")
                            .await;
                        break;
                    }
                    Ok(GatewayEvent::CatalogChanged) => {
                        if stream.write_all(b"event: catalog\ndata: {}\n\n").await.is_err() {
                            break;
                        }
                    }
                    Ok(GatewayEvent::SettingsChanged) => {
                        if stream.write_all(b"event: settings\ndata: {}\n\n").await.is_err() {
                            break;
                        }
                    }
                    Ok(_) => {}
                    Err(broadcast::error::RecvError::Lagged(_)) => {}
                    Err(broadcast::error::RecvError::Closed) => break,
                },
            }
        }
        return;
    }

    // 4. Cross-subdomain one-time handoff ticket for WebApp tunnels: POST /api/m/<id>/handoff
    if method == "POST" && path.starts_with("/api/m/") && path.ends_with("/handoff") {
        if !valid_csrf(&req) {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"ok": false, "error": "CSRF_REQUIRED"}),
            )
            .await;
            return;
        }
        let module_id = &path["/api/m/".len()..path.len() - "/handoff".len()];
        if !crate::module_packages::valid_id(module_id) {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"ok": false, "error": "INVALID_MODULE_ID"}),
            )
            .await;
            return;
        }
        let allowed = ctx
            .store
            .load()
            .ok()
            .is_some_and(|cfg| cfg.allowed_modules.get(module_id).copied().unwrap_or(false));
        if !allowed {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"ok": false, "error": "REMOTE_MODULE_FORBIDDEN"}),
            )
            .await;
            return;
        }
        let target_base = ctx.status_cache.lock().ok().and_then(|s| {
            s.bound_webapps
                .iter()
                .find(|w| w.module_id == module_id)
                .and_then(|w| w.public_url.clone())
        });
        let Some(base) = target_base else {
            write_json(
                &mut stream,
                "503 Service Unavailable",
                &[],
                &json!({"ok": false, "error": "REMOTE_WEBAPP_TUNNEL_NOT_READY"}),
            )
            .await;
            return;
        };
        match ctx.store.issue_webapp_handoff(&device_id, module_id) {
            Ok(ticket) => {
                let url = format!("{}/__moku_auth?ticket={ticket}", base.trim_end_matches('/'));
                write_json(&mut stream, "200 OK", &[], &json!({"ok": true, "url": url})).await;
            }
            Err(error) => {
                write_json(
                    &mut stream,
                    "500 Internal Server Error",
                    &[],
                    &json!({"ok": false, "error": error}),
                )
                .await;
            }
        }
        return;
    }

    // 5. Module static mobile frontend: GET /m/<id>/ui/<relative>
    if method == "GET" && path.starts_with("/m/") {
        if let Some((module_id, rel)) = parse_module_ui_path(&path) {
            let allowed = ctx
                .store
                .load()
                .ok()
                .is_some_and(|cfg| cfg.allowed_modules.get(module_id).copied().unwrap_or(false));
            if !allowed {
                write_json(
                    &mut stream,
                    "403 Forbidden",
                    &[],
                    &json!({"ok": false, "error": "REMOTE_MODULE_FORBIDDEN"}),
                )
                .await;
                return;
            }
            let Some(manager) = &ctx.modules else {
                write_json(
                    &mut stream,
                    "503 Service Unavailable",
                    &[],
                    &json!({"ok": false, "error": "MODULES_UNAVAILABLE"}),
                )
                .await;
                return;
            };
            match manager.mobile_frontend_file(module_id, rel) {
                Ok(file_path) => {
                    match fs::symlink_metadata(&file_path) {
                        Ok(m)
                            if m.is_file()
                                && !m.file_type().is_symlink()
                                && m.len() <= MAX_ASSET_BYTES => {}
                        _ => {
                            write_response(
                                &mut stream,
                                "404 Not Found",
                                "text/plain; charset=utf-8",
                                &[],
                                b"Not found",
                            )
                            .await;
                            return;
                        }
                    }
                    match fs::read(&file_path) {
                        Ok(bytes) => {
                            let mime = content_type_for(file_path.to_str().unwrap_or(""));
                            let csp = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'none'; frame-ancestors 'self'";
                            write_response(
                                &mut stream,
                                "200 OK",
                                mime,
                                &[
                                    ("Content-Security-Policy", csp.into()),
                                    ("Cache-Control", "no-store".into()),
                                ],
                                &bytes,
                            )
                            .await;
                        }
                        Err(_) => {
                            write_response(
                                &mut stream,
                                "500 Internal Server Error",
                                "text/plain; charset=utf-8",
                                &[],
                                b"Read error",
                            )
                            .await;
                        }
                    }
                }
                Err(error) => {
                    let code = if error == "REMOTE_ASSET_NOT_FOUND" {
                        "404 Not Found"
                    } else {
                        "403 Forbidden"
                    };
                    write_json(&mut stream, code, &[], &json!({"ok": false, "error": error})).await;
                }
            }
            return;
        }
    }

    // 6. Module allowlisted RPC: POST /api/m/<id>/rpc
    if method == "POST" && path.starts_with("/api/m/") && path.ends_with("/rpc") {
        if !valid_csrf(&req) {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"ok": false, "error": "CSRF_REQUIRED"}),
            )
            .await;
            return;
        }
        let module_id = &path["/api/m/".len()..path.len() - "/rpc".len()];
        if !crate::module_packages::valid_id(module_id) {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"ok": false, "error": "INVALID_MODULE_ID"}),
            )
            .await;
            return;
        }
        let allowed = ctx
            .store
            .load()
            .ok()
            .is_some_and(|cfg| cfg.allowed_modules.get(module_id).copied().unwrap_or(false));
        if !allowed {
            write_json(
                &mut stream,
                "403 Forbidden",
                &[],
                &json!({"ok": false, "error": "REMOTE_MODULE_FORBIDDEN"}),
            )
            .await;
            return;
        }
        let Ok(payload) = serde_json::from_slice::<Value>(&req.body) else {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"ok": false, "error": "INVALID_JSON"}),
            )
            .await;
            return;
        };
        let Some(rpc_method) = payload.get("method").and_then(Value::as_str) else {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"ok": false, "error": "MISSING_METHOD"}),
            )
            .await;
            return;
        };
        let params = payload.get("params").cloned().unwrap_or_else(|| json!({}));
        if !params.is_object() {
            write_json(
                &mut stream,
                "400 Bad Request",
                &[],
                &json!({"ok": false, "error": "INVALID_PARAMS"}),
            )
            .await;
            return;
        }
        let Some(manager) = &ctx.modules else {
            write_json(
                &mut stream,
                "503 Service Unavailable",
                &[],
                &json!({"ok": false, "error": "MODULES_UNAVAILABLE"}),
            )
            .await;
            return;
        };
        match manager
            .call_remote(&device_id, module_id, rpc_method, params)
            .await
        {
            Ok(result) => {
                write_json(
                    &mut stream,
                    "200 OK",
                    &[],
                    &json!({"ok": true, "result": result}),
                )
                .await;
            }
            Err(error) => {
                let code =
                    if error.starts_with("REMOTE_METHOD_") || error.starts_with("REMOTE_MODULE_") {
                        "403 Forbidden"
                    } else {
                        "502 Bad Gateway"
                    };
                write_json(&mut stream, code, &[], &json!({"ok": false, "error": error})).await;
            }
        }
        return;
    }

    write_json(
        &mut stream,
        "404 Not Found",
        &[],
        &json!({"ok": false, "error": "NOT_FOUND"}),
    )
    .await;
}

fn parse_module_ui_path(path: &str) -> Option<(&str, &str)> {
    let rest = path.strip_prefix("/m/")?;
    let (id, tail) = rest.split_once("/ui/")?;
    if crate::module_packages::valid_id(id) && !tail.contains("..") && !tail.contains('\\') {
        Some((id, tail))
    } else {
        None
    }
}

fn strip_remote_cookie(raw_cookie: &str) -> Option<String> {
    let kept: Vec<&str> = raw_cookie
        .split(';')
        .map(str::trim)
        .filter(|part| {
            !part.is_empty()
                && part
                    .split_once('=')
                    .is_none_or(|(k, _)| k.trim() != COOKIE_NAME)
        })
        .collect();
    if kept.is_empty() {
        None
    } else {
        Some(kept.join("; "))
    }
}

async fn handle_webapp_proxy_connection(
    mut client: TcpStream,
    ctx: Arc<GatewayContext>,
    module_id: String,
    mut shutdown_rx: watch::Receiver<bool>,
) {
    let Ok((method, target, headers, initial_body)) = read_http_head(&mut client).await else {
        return;
    };
    let parsed = ParsedHttp {
        method: method.clone(),
        target: target.clone(),
        headers: headers.clone(),
        body: Vec::new(),
    };

    // One-time cross-subdomain handoff endpoint: GET /__moku_auth?ticket=<secret>
    if method.eq_ignore_ascii_case("GET") && parsed.path() == "/__moku_auth" {
        if let Some(ticket) = parsed.query_param("ticket") {
            if let Ok(Some((_device_id, scoped_secret))) =
                ctx.store.consume_webapp_handoff(&ticket, &module_id)
            {
                let pub_url = ctx.status_cache.lock().ok().and_then(|s| {
                    s.bound_webapps
                        .iter()
                        .find(|w| w.module_id == module_id)
                        .and_then(|w| w.public_url.clone())
                });
                let secure_flag = if is_secure_transport(&parsed, pub_url.as_deref()) {
                    "; Secure"
                } else {
                    ""
                };
                let cookie = format!(
                    "{COOKIE_NAME}={scoped_secret}; Path=/; HttpOnly; SameSite=Lax; Max-Age=86400{secure_flag}"
                );
                write_response(
                    &mut client,
                    "302 Found",
                    "text/plain; charset=utf-8",
                    &[
                        ("Set-Cookie", cookie),
                        ("Location", "/".to_owned()),
                        ("Cache-Control", "no-store".to_owned()),
                    ],
                    b"Redirecting...",
                )
                .await;
                return;
            }
        }
        write_response(
            &mut client,
            "401 Unauthorized",
            "text/plain; charset=utf-8",
            &[],
            b"Invalid or expired handoff ticket.",
        )
        .await;
        return;
    }

    let device_id = parsed
        .cookie(COOKIE_NAME)
        .and_then(|secret| ctx.store.authenticate_webapp_session(&secret, &module_id).ok().flatten());
    let Some(device_id) = device_id else {
        let home = ctx
            .status_cache
            .lock()
            .ok()
            .and_then(|s| s.public_url.clone())
            .unwrap_or_else(|| "/".to_owned());
        let html = format!(
            "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>需要配对</title><body style='font-family:-apple-system,sans-serif;padding:28px;background:#0f172a;color:#f8fafc'><h3>此设备尚未配对或已被撤销</h3><p><a style='color:#38bdf8' href='{home}'>返回 MokuDesk 手机主页重新配对</a></p></body>"
        );
        write_response(
            &mut client,
            "401 Unauthorized",
            "text/html; charset=utf-8",
            &[],
            html.as_bytes(),
        )
        .await;
        return;
    };

    let allowed = ctx
        .store
        .load()
        .ok()
        .is_some_and(|cfg| cfg.allowed_modules.get(&module_id).copied().unwrap_or(false));
    if !allowed {
        write_response(
            &mut client,
            "403 Forbidden",
            "text/plain; charset=utf-8",
            &[],
            b"Module remote access is disabled.",
        )
        .await;
        return;
    }
    let Some(manager) = &ctx.modules else {
        write_response(
            &mut client,
            "503 Service Unavailable",
            "text/plain; charset=utf-8",
            &[],
            b"Module manager unavailable.",
        )
        .await;
        return;
    };
    let upstream_addr = match manager.remote_webapp_upstream(&device_id, &module_id).await {
        Ok(addr) => addr,
        Err(error) => {
            let body = format!("Upstream web app unavailable: {error}");
            write_response(
                &mut client,
                "502 Bad Gateway",
                "text/plain; charset=utf-8",
                &[],
                body.as_bytes(),
            )
            .await;
            return;
        }
    };
    let mut upstream = match TcpStream::connect(&upstream_addr).await {
        Ok(s) => s,
        Err(error) => {
            let body = format!("Cannot connect to local web app proxy: {error}");
            write_response(
                &mut client,
                "502 Bad Gateway",
                "text/plain; charset=utf-8",
                &[],
                body.as_bytes(),
            )
            .await;
            return;
        }
    };

    let mut out = format!("{method} {target} HTTP/1.1\r\n");
    let mut has_host = false;
    for (k, v) in &headers {
        if k.eq_ignore_ascii_case("host") {
            out.push_str(&format!("Host: {upstream_addr}\r\n"));
            has_host = true;
        } else if k.eq_ignore_ascii_case("origin") {
            out.push_str(&format!("Origin: http://{upstream_addr}\r\n"));
        } else if k.eq_ignore_ascii_case("referer") {
            out.push_str(&format!("Referer: http://{upstream_addr}/\r\n"));
        } else if k.eq_ignore_ascii_case("cookie") {
            if let Some(filtered) = strip_remote_cookie(v) {
                out.push_str(&format!("Cookie: {filtered}\r\n"));
            }
        } else {
            out.push_str(&format!("{k}: {v}\r\n"));
        }
    }
    if !has_host {
        out.push_str(&format!("Host: {upstream_addr}\r\n"));
    }
    out.push_str("\r\n");
    if upstream.write_all(out.as_bytes()).await.is_err() {
        return;
    }
    if !initial_body.is_empty() && upstream.write_all(&initial_body).await.is_err() {
        return;
    }

    let mut events = ctx.events.subscribe();
    let revoke_wait = Box::pin(async {
        loop {
            match events.recv().await {
                Ok(GatewayEvent::Revoked(id)) if id == device_id => break,
                Err(broadcast::error::RecvError::Closed) => break,
                _ => {}
            }
        }
    });
    let stop_wait = Box::pin(async {
        while !*shutdown_rx.borrow() {
            if shutdown_rx.changed().await.is_err() {
                break;
            }
        }
    });
    let cancel = Box::pin(select(stop_wait, revoke_wait));
    let pump = Box::pin(tokio::io::copy_bidirectional(&mut client, &mut upstream));
    let _ = select(pump, cancel).await;
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::remote_access::{RemoteConfigUpdate, WebAppPortMapping};

    fn test_context(
        root: &std::path::Path,
        gw: &RemoteGateway,
    ) -> Arc<GatewayContext> {
        let store = Arc::new(RemoteAccessStore::new(root));
        let assets: AssetResolver = Arc::new(|name| {
            if name == "mobile.html" {
                Some((
                    b"<html>mobile-shell</html>".to_vec(),
                    "text/html; charset=utf-8".into(),
                ))
            } else {
                None
            }
        });
        Arc::new(GatewayContext {
            data_root: root.to_path_buf(),
            store,
            settings: SettingsStore::new(root),
            modules: None,
            smart: Arc::new(smart::Runtime::default()),
            diagnostics: Arc::new(Diagnostics::new(root)),
            assets,
            events: gw.event_sender(),
            status_cache: gw.status_handle(),
        })
    }

    async fn http_raw(port: u16, raw: &str) -> String {
        let mut s = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        s.write_all(raw.as_bytes()).await.unwrap();
        let mut resp = Vec::new();
        s.read_to_end(&mut resp).await.unwrap();
        String::from_utf8_lossy(&resp).to_string()
    }

    #[test]
    fn gateway_stays_disabled_by_default_and_enforces_pair_cookie_csrf_handoff_and_revocation() {
        tauri::async_runtime::block_on(async {
            let root = std::env::temp_dir().join(format!("moku-gw-{}", uuid::Uuid::new_v4()));
            fs::create_dir_all(&root).unwrap();
            let gw = RemoteGateway::new();
            let ctx = test_context(&root, &gw);

            let disabled = gw.reconcile(&ctx.store.load().unwrap(), ctx.clone()).await;
            assert!(!disabled.running);
            assert!(disabled.main_port.is_none());

            let probe1 = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
            let port = probe1.local_addr().unwrap().port();
            let probe2 = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
            let wa_port = probe2.local_addr().unwrap().port();
            drop(probe1);
            drop(probe2);

            let cfg = ctx
                .store
                .save_update(RemoteConfigUpdate {
                    enabled: true,
                    transport_mode: RemoteTransportMode::Tailscale,
                    lan_host: String::new(),
                    tailscale_host: String::new(),
                    main_port: port,
                    allowed_modules: BTreeMap::from([("t3-code".into(), true)]),
                    webapp_ports: BTreeMap::from([(
                        "t3-code".into(),
                        WebAppPortMapping {
                            local_port: wa_port,
                            public_port: 8443,
                        },
                    )]),
                })
                .unwrap();
            let status = gw.reconcile(&cfg, ctx.clone()).await;
            assert!(status.running);
            assert_eq!(status.main_port, Some(port));

            let shell = http_raw(port, &format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n")).await;
            assert!(shell.starts_with("HTTP/1.1 200 OK"));
            assert!(shell.contains("mobile-shell"));

            let unauth = http_raw(port, &format!("GET /api/remote/bootstrap HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n")).await;
            assert!(unauth.starts_with("HTTP/1.1 401 Unauthorized"));

            let ticket = ctx.store.create_pair_ticket(status.public_url.as_deref()).unwrap();
            let body = json!({"token": ticket.token, "deviceName": "iPhone Test"}).to_string();
            let no_csrf = http_raw(
                port,
                &format!(
                    "POST /api/remote/pair HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                ),
            )
            .await;
            assert!(no_csrf.starts_with("HTTP/1.1 403 Forbidden"));

            let paired = http_raw(
                port,
                &format!(
                    "POST /api/remote/pair HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Moku-Client: mobile-v1\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                ),
            )
            .await;
            assert!(paired.starts_with("HTTP/1.1 200 OK"));
            let cookie_line = paired
                .lines()
                .find(|l| l.to_ascii_lowercase().starts_with("set-cookie:"))
                .unwrap();
            assert!(cookie_line.contains("HttpOnly"));
            let cookie_pair = cookie_line
                .split_once(':')
                .unwrap()
                .1
                .trim()
                .split(';')
                .next()
                .unwrap()
                .to_owned();

            // Request cross-subdomain handoff ticket and redeem it on the webapp port.
            let handoff_resp = http_raw(
                port,
                &format!(
                    "POST /api/m/t3-code/handoff HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie_pair}\r\nX-Moku-Client: mobile-v1\r\nContent-Length: 2\r\n\r\n{{}}"
                ),
            )
            .await;
            assert!(handoff_resp.starts_with("HTTP/1.1 200 OK"));
            let (_, json_body) = handoff_resp.split_once("\r\n\r\n").unwrap();
            let handoff_json: Value = serde_json::from_str(json_body).unwrap();
            let handoff_url = handoff_json["url"].as_str().unwrap();
            let ticket_query = handoff_url.split_once("/__moku_auth").unwrap().1;
            let redeem = http_raw(
                wa_port,
                &format!("GET /__moku_auth{ticket_query} HTTP/1.1\r\nHost: 127.0.0.1:{wa_port}\r\n\r\n"),
            )
            .await;
            assert!(redeem.starts_with("HTTP/1.1 302 Found"));
            assert!(redeem.contains("Set-Cookie: moku_remote="));

            // Replaying the same one-time ticket fails with 401.
            let replay = http_raw(
                wa_port,
                &format!("GET /__moku_auth{ticket_query} HTTP/1.1\r\nHost: 127.0.0.1:{wa_port}\r\n\r\n"),
            )
            .await;
            assert!(replay.starts_with("HTTP/1.1 401 Unauthorized"));

            // Revoking device invalidates primary cookie immediately.
            let device_id = ctx.store.load().unwrap().devices[0].id.clone();
            ctx.store.revoke_device(&device_id).unwrap();
            gw.notify_revoked(&device_id);
            let after_revoke = http_raw(
                port,
                &format!("GET /api/remote/bootstrap HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie_pair}\r\n\r\n"),
            )
            .await;
            assert!(after_revoke.starts_with("HTTP/1.1 401 Unauthorized"));

            gw.stop().await;
            let _ = fs::remove_dir_all(root);
        });
    }

    #[test]
    fn strip_remote_cookie_removes_only_gateway_cookie_and_preserves_upstream_cookies() {
        assert_eq!(strip_remote_cookie("moku_remote=secret123"), None);
        assert_eq!(
            strip_remote_cookie("t3_session=abc; moku_remote=secret123; theme=dark").as_deref(),
            Some("t3_session=abc; theme=dark")
        );
    }
}
