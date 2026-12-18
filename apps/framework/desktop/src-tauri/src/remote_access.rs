//! Persistent authority for opt-in mobile remote access (default disabled).
//! Supports Cloudflare Quick Tunnel (T3 Connect principle), LAN direct, and Tailscale HTTPS.
use crate::atomic_file;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashSet},
    fs,
    net::Ipv4Addr,
    path::{Path, PathBuf},
    process::Command,
    sync::Mutex,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

pub const CONFIG_SCHEMA_VERSION: u32 = 1;
pub const DEFAULT_MAIN_PORT: u16 = 17443;
pub const PAIR_TTL_SECONDS: u64 = 120;
const HANDOFF_TTL_SECONDS: u64 = 30;
const MAX_PAIR_FAILURES: u32 = 5;
const PAIR_LOCKOUT_SECONDS: u64 = 300;
const MAX_DEVICES: usize = 16;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "kebab-case")]
pub enum RemoteTransportMode {
    #[default]
    Cloudflared,
    Lan,
    Tailscale,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct WebAppPortMapping {
    pub local_port: u16,
    pub public_port: u16,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PairedDevice {
    pub id: String,
    pub name: String,
    pub created_at: u64,
    pub last_seen_at: u64,
    pub token_hash: String,
    #[serde(default)]
    pub revoked: bool,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PublicDevice {
    pub id: String,
    pub name: String,
    pub created_at: u64,
    pub last_seen_at: u64,
    pub revoked: bool,
}

impl From<&PairedDevice> for PublicDevice {
    fn from(device: &PairedDevice) -> Self {
        Self {
            id: device.id.clone(),
            name: device.name.clone(),
            created_at: device.created_at,
            last_seen_at: device.last_seen_at,
            revoked: device.revoked,
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RemoteConfig {
    pub schema_version: u32,
    pub enabled: bool,
    #[serde(default)]
    pub transport_mode: RemoteTransportMode,
    #[serde(default)]
    pub lan_host: String,
    #[serde(default)]
    pub tailscale_host: String,
    pub main_port: u16,
    #[serde(default)]
    pub allowed_modules: BTreeMap<String, bool>,
    #[serde(default)]
    pub webapp_ports: BTreeMap<String, WebAppPortMapping>,
    #[serde(default)]
    pub devices: Vec<PairedDevice>,
}

impl Default for RemoteConfig {
    fn default() -> Self {
        Self {
            schema_version: CONFIG_SCHEMA_VERSION,
            enabled: false,
            transport_mode: RemoteTransportMode::Cloudflared,
            lan_host: String::new(),
            tailscale_host: String::new(),
            main_port: DEFAULT_MAIN_PORT,
            allowed_modules: BTreeMap::new(),
            webapp_ports: BTreeMap::new(),
            devices: Vec::new(),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PublicRemoteConfig {
    pub schema_version: u32,
    pub enabled: bool,
    pub transport_mode: RemoteTransportMode,
    pub lan_host: String,
    pub tailscale_host: String,
    pub main_port: u16,
    pub allowed_modules: BTreeMap<String, bool>,
    pub webapp_ports: BTreeMap<String, WebAppPortMapping>,
    pub devices: Vec<PublicDevice>,
}

impl From<&RemoteConfig> for PublicRemoteConfig {
    fn from(cfg: &RemoteConfig) -> Self {
        Self {
            schema_version: cfg.schema_version,
            enabled: cfg.enabled,
            transport_mode: cfg.transport_mode,
            lan_host: cfg.lan_host.clone(),
            tailscale_host: cfg.tailscale_host.clone(),
            main_port: cfg.main_port,
            allowed_modules: cfg.allowed_modules.clone(),
            webapp_ports: cfg.webapp_ports.clone(),
            devices: cfg.devices.iter().map(PublicDevice::from).collect(),
        }
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RemoteConfigUpdate {
    pub enabled: bool,
    #[serde(default)]
    pub transport_mode: RemoteTransportMode,
    #[serde(default)]
    pub lan_host: String,
    #[serde(default)]
    pub tailscale_host: String,
    pub main_port: u16,
    pub allowed_modules: BTreeMap<String, bool>,
    pub webapp_ports: BTreeMap<String, WebAppPortMapping>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PairingTicket {
    pub url: String,
    pub token: String,
    pub expires_in_seconds: u64,
}

struct PendingPair {
    token_hash: String,
    expires_at: Instant,
}

struct HandoffTicket {
    token_hash: String,
    device_id: String,
    module_id: String,
    expires_at: Instant,
}

struct ScopedWebAppToken {
    token_hash: String,
    device_id: String,
    module_id: String,
    expires_at: Instant,
}

#[derive(Default)]
struct PairRuntime {
    pending: Option<PendingPair>,
    failed_attempts: u32,
    locked_until: Option<Instant>,
    handoffs: Vec<HandoffTicket>,
    webapp_tokens: Vec<ScopedWebAppToken>,
}

pub struct RemoteAccessStore {
    path: PathBuf,
    io_lock: Mutex<()>,
    pair: Mutex<PairRuntime>,
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

pub fn sha256_hex(input: &str) -> String {
    let mut hash = Sha256::new();
    hash.update(input.as_bytes());
    format!("{:x}", hash.finalize())
}

pub fn constant_time_eq(a: &str, b: &str) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let mut diff = 0u8;
    for (x, y) in a.bytes().zip(b.bytes()) {
        diff |= x ^ y;
    }
    diff == 0
}

pub fn valid_tailscale_host(raw: &str) -> bool {
    let host = raw.trim();
    if host.is_empty() {
        return true;
    }
    if host.len() > 253 || host.contains("://") || host.contains('/') || host.contains(':') {
        return false;
    }
    host.split('.').all(|label| {
        !label.is_empty()
            && label.len() <= 63
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-')
    })
}

pub fn valid_lan_host(raw: &str) -> bool {
    let host = raw.trim();
    if host.is_empty() {
        return true;
    }
    host.parse::<Ipv4Addr>()
        .is_ok_and(|ip| !ip.is_unspecified() && !ip.is_multicast())
}

fn validate_config(cfg: &RemoteConfig) -> Result<(), String> {
    if cfg.schema_version != CONFIG_SCHEMA_VERSION {
        return Err(format!(
            "Unsupported remote-access config schemaVersion={}, file preserved.",
            cfg.schema_version
        ));
    }
    if !valid_tailscale_host(&cfg.tailscale_host) {
        return Err(
            "Invalid Tailscale hostname. Enter a plain DNS hostname without https:// or path."
                .into(),
        );
    }
    if !valid_lan_host(&cfg.lan_host) {
        return Err("Invalid LAN IPv4 address. Example: 192.168.1.100".into());
    }
    if cfg.main_port < 1024 {
        return Err("Remote gateway mainPort must be between 1024 and 65535.".into());
    }
    let mut used_local = HashSet::new();
    let mut used_public = HashSet::new();
    used_local.insert(cfg.main_port);
    used_public.insert(443u16);
    for (module_id, mapping) in &cfg.webapp_ports {
        if !crate::module_packages::valid_id(module_id) {
            return Err(format!("Invalid module ID in webappPorts: {module_id}"));
        }
        if mapping.local_port < 1024 || mapping.public_port < 1024 {
            return Err(
                "WebApp proxy localPort and publicPort must be between 1024 and 65535.".into(),
            );
        }
        if !used_local.insert(mapping.local_port) {
            return Err(format!(
                "Duplicate localPort {} in remote-access config.",
                mapping.local_port
            ));
        }
        if !used_public.insert(mapping.public_port) {
            return Err(format!(
                "Duplicate publicPort {} in remote-access config.",
                mapping.public_port
            ));
        }
    }
    for module_id in cfg.allowed_modules.keys() {
        if !crate::module_packages::valid_id(module_id) {
            return Err(format!("Invalid module ID in allowedModules: {module_id}"));
        }
    }
    Ok(())
}

fn sanitize_device_name(raw: &str) -> String {
    let cleaned: String = raw
        .trim()
        .chars()
        .filter(|c| !c.is_control())
        .take(64)
        .collect();
    if cleaned.is_empty() {
        "Mobile Device".to_owned()
    } else {
        cleaned
    }
}

fn random_secret() -> String {
    format!(
        "{}{}",
        uuid::Uuid::new_v4().simple(),
        uuid::Uuid::new_v4().simple()
    )
}

impl RemoteAccessStore {
    pub fn new(data_root: &Path) -> Self {
        Self {
            path: data_root.join("config/framework/remote-access.json"),
            io_lock: Mutex::new(()),
            pair: Mutex::new(PairRuntime::default()),
        }
    }

    pub fn load(&self) -> Result<RemoteConfig, String> {
        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        self.load_unlocked()
    }

    fn load_unlocked(&self) -> Result<RemoteConfig, String> {
        let raw = match fs::read_to_string(&self.path) {
            Ok(text) => text,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                return Ok(RemoteConfig::default());
            }
            Err(error) => return Err(format!("Failed to read remote-access config: {error}")),
        };
        let cfg: RemoteConfig = serde_json::from_str(&raw)
            .map_err(|error| format!("Invalid remote-access config, original preserved: {error}"))?;
        validate_config(&cfg)?;
        Ok(cfg)
    }

    fn save_unlocked(&self, cfg: &RemoteConfig) -> Result<(), String> {
        validate_config(cfg)?;
        atomic_file::write_json(&self.path, cfg, "remote-access")
            .map_err(|error| format!("Failed to write remote-access config: {error}"))
    }

    pub fn save_update(&self, update: RemoteConfigUpdate) -> Result<RemoteConfig, String> {
        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        let current = self.load_unlocked()?;
        let mut next = RemoteConfig {
            schema_version: CONFIG_SCHEMA_VERSION,
            enabled: update.enabled,
            transport_mode: update.transport_mode,
            lan_host: update.lan_host.trim().to_owned(),
            tailscale_host: update.tailscale_host.trim().trim_end_matches('.').to_owned(),
            main_port: update.main_port,
            allowed_modules: update.allowed_modules,
            webapp_ports: update.webapp_ports,
            devices: current.devices,
        };
        next.devices.truncate(MAX_DEVICES * 2);
        self.save_unlocked(&next)?;
        Ok(next)
    }

    pub fn create_pair_ticket(&self, active_public_base: Option<&str>) -> Result<PairingTicket, String> {
        let cfg = self.load()?;
        if !cfg.enabled {
            return Err("请先开启「手机远程访问」并保存设置，再生成配对二维码。".into());
        }
        let token = random_secret();
        let token_hash = sha256_hex(&token);
        {
            let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
            pair.pending = Some(PendingPair {
                token_hash,
                expires_at: Instant::now() + Duration::from_secs(PAIR_TTL_SECONDS),
            });
            pair.failed_attempts = 0;
            pair.locked_until = None;
        }
        let base = if let Some(url) = active_public_base.filter(|u| !u.is_empty()) {
            url.trim_end_matches('/').to_owned()
        } else {
            match cfg.transport_mode {
                RemoteTransportMode::Tailscale if !cfg.tailscale_host.is_empty() => {
                    format!("https://{}", cfg.tailscale_host)
                }
                RemoteTransportMode::Lan if !cfg.lan_host.is_empty() => {
                    format!("http://{}:{}", cfg.lan_host, cfg.main_port)
                }
                _ => format!("http://127.0.0.1:{}", cfg.main_port),
            }
        };
        Ok(PairingTicket {
            url: format!("{base}/pair#token={token}"),
            token,
            expires_in_seconds: PAIR_TTL_SECONDS,
        })
    }

    pub fn consume_pair_token(
        &self,
        raw_token: &str,
        device_name: &str,
    ) -> Result<(PairedDevice, String), String> {
        let now = Instant::now();
        {
            let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
            if let Some(until) = pair.locked_until {
                if now < until {
                    return Err("PAIR_RATE_LIMITED: 配对失败次数过多，请稍后重试。".into());
                }
                pair.locked_until = None;
                pair.failed_attempts = 0;
            }
            let candidate_hash = sha256_hex(raw_token.trim());
            let matched = pair.pending.as_ref().is_some_and(|pending| {
                now <= pending.expires_at && constant_time_eq(&pending.token_hash, &candidate_hash)
            });
            if !matched {
                pair.failed_attempts += 1;
                if pair.failed_attempts >= MAX_PAIR_FAILURES {
                    pair.locked_until = Some(now + Duration::from_secs(PAIR_LOCKOUT_SECONDS));
                    pair.pending = None;
                }
                return Err("PAIR_TOKEN_INVALID: 配对码无效或已过期，请在电脑端重新生成二维码。".into());
            }
            pair.pending = None;
            pair.failed_attempts = 0;
        }

        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        let mut cfg = self.load_unlocked()?;
        if !cfg.enabled {
            return Err("REMOTE_DISABLED: 桌面端未开启远程访问。".into());
        }
        let active_count = cfg.devices.iter().filter(|d| !d.revoked).count();
        if active_count >= MAX_DEVICES {
            return Err("REMOTE_DEVICE_LIMIT: 已配对设备数量达到上限，请先在电脑端撤销旧设备。".into());
        }
        let secret = random_secret();
        let ts = now_ms();
        let device = PairedDevice {
            id: uuid::Uuid::new_v4().to_string(),
            name: sanitize_device_name(device_name),
            created_at: ts,
            last_seen_at: ts,
            token_hash: sha256_hex(&secret),
            revoked: false,
        };
        cfg.devices.push(device.clone());
        self.save_unlocked(&cfg)?;
        Ok((device, secret))
    }

    /// Issue a 30-second single-use ticket allowing an authenticated device to open a module's
    /// separate tunnel origin (e.g. a second `*.trycloudflare.com` subdomain) without re-scanning.
    pub fn issue_webapp_handoff(&self, device_id: &str, module_id: &str) -> Result<String, String> {
        let ticket = random_secret();
        let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
        let now = Instant::now();
        pair.handoffs.retain(|h| h.expires_at > now);
        pair.handoffs.push(HandoffTicket {
            token_hash: sha256_hex(&ticket),
            device_id: device_id.to_owned(),
            module_id: module_id.to_owned(),
            expires_at: now + Duration::from_secs(HANDOFF_TTL_SECONDS),
        });
        Ok(ticket)
    }

    /// Consume a single-use handoff ticket on the target WebApp proxy and issue a scoped cookie token
    /// tied to the parent device (revoking the device immediately invalidates this token too).
    pub fn consume_webapp_handoff(
        &self,
        raw_ticket: &str,
        expected_module_id: &str,
    ) -> Result<Option<(String, String)>, String> {
        let candidate_hash = sha256_hex(raw_ticket.trim());
        let now = Instant::now();
        let device_id = {
            let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
            pair.handoffs.retain(|h| h.expires_at > now);
            let Some(pos) = pair.handoffs.iter().position(|h| {
                h.module_id == expected_module_id && constant_time_eq(&h.token_hash, &candidate_hash)
            }) else {
                return Ok(None);
            };
            pair.handoffs.remove(pos).device_id
        };

        // Verify parent device is still active and not revoked.
        {
            let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
            let cfg = self.load_unlocked()?;
            if !cfg.enabled || !cfg.devices.iter().any(|d| d.id == device_id && !d.revoked) {
                return Ok(None);
            }
        }

        let scoped_secret = random_secret();
        let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
        pair.webapp_tokens.retain(|t| t.expires_at > now);
        pair.webapp_tokens.push(ScopedWebAppToken {
            token_hash: sha256_hex(&scoped_secret),
            device_id: device_id.clone(),
            module_id: expected_module_id.to_owned(),
            expires_at: now + Duration::from_secs(24 * 3600),
        });
        Ok(Some((device_id, scoped_secret)))
    }

    pub fn authenticate_session(&self, raw_secret: &str) -> Result<Option<String>, String> {
        if raw_secret.len() < 32 || raw_secret.len() > 128 {
            return Ok(None);
        }
        let candidate_hash = sha256_hex(raw_secret);
        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        let mut cfg = self.load_unlocked()?;
        if !cfg.enabled {
            return Ok(None);
        }
        let Some(index) = cfg
            .devices
            .iter()
            .position(|d| !d.revoked && constant_time_eq(&d.token_hash, &candidate_hash))
        else {
            return Ok(None);
        };
        let device_id = cfg.devices[index].id.clone();
        let ts = now_ms();
        if ts.saturating_sub(cfg.devices[index].last_seen_at) >= 60_000 {
            cfg.devices[index].last_seen_at = ts;
            let _ = self.save_unlocked(&cfg);
        }
        Ok(Some(device_id))
    }

    /// Authenticate either the primary device cookie or a module-scoped handoff cookie.
    pub fn authenticate_webapp_session(
        &self,
        raw_secret: &str,
        module_id: &str,
    ) -> Result<Option<String>, String> {
        if let Some(id) = self.authenticate_session(raw_secret)? {
            return Ok(Some(id));
        }
        if raw_secret.len() < 32 || raw_secret.len() > 128 {
            return Ok(None);
        }
        let candidate_hash = sha256_hex(raw_secret);
        let now = Instant::now();
        let matched_device = {
            let mut pair = self.pair.lock().map_err(|_| "REMOTE_PAIR_LOCK")?;
            pair.webapp_tokens.retain(|t| t.expires_at > now);
            pair.webapp_tokens
                .iter()
                .find(|t| t.module_id == module_id && constant_time_eq(&t.token_hash, &candidate_hash))
                .map(|t| t.device_id.clone())
        };
        let Some(device_id) = matched_device else {
            return Ok(None);
        };
        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        let cfg = self.load_unlocked()?;
        if cfg.enabled && cfg.devices.iter().any(|d| d.id == device_id && !d.revoked) {
            Ok(Some(device_id))
        } else {
            Ok(None)
        }
    }

    pub fn revoke_device(&self, device_id: &str) -> Result<RemoteConfig, String> {
        {
            if let Ok(mut pair) = self.pair.lock() {
                pair.handoffs.retain(|h| h.device_id != device_id);
                pair.webapp_tokens.retain(|t| t.device_id != device_id);
            }
        }
        let _guard = self.io_lock.lock().map_err(|_| "REMOTE_CONFIG_LOCK")?;
        let mut cfg = self.load_unlocked()?;
        let Some(device) = cfg.devices.iter_mut().find(|d| d.id == device_id) else {
            return Err("REMOTE_DEVICE_NOT_FOUND".into());
        };
        device.revoked = true;
        self.save_unlocked(&cfg)?;
        Ok(cfg)
    }
}

pub fn detect_tailscale_host() -> Option<String> {
    let mut cmd = Command::new("tailscale");
    cmd.args(["status", "--json"]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let output = cmd.output().ok()?;
    if !output.status.success() {
        return None;
    }
    let parsed: serde_json::Value = serde_json::from_slice(&output.stdout).ok()?;
    let dns = parsed.get("Self")?.get("DNSName")?.as_str()?;
    let host = dns.trim().trim_end_matches('.');
    if !host.is_empty() && valid_tailscale_host(host) {
        Some(host.to_owned())
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_store() -> (PathBuf, RemoteAccessStore) {
        let root = std::env::temp_dir().join(format!("moku-remote-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&root).unwrap();
        let store = RemoteAccessStore::new(&root);
        (root, store)
    }

    #[test]
    fn defaults_disabled_and_rejects_future_schema_preserving_original_bytes() {
        let (root, store) = temp_store();
        let initial = store.load().unwrap();
        assert!(!initial.enabled);
        assert_eq!(initial.transport_mode, RemoteTransportMode::Cloudflared);
        assert_eq!(initial.main_port, DEFAULT_MAIN_PORT);

        let path = root.join("config/framework/remote-access.json");
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        let future = r#"{"schemaVersion":99,"enabled":true,"tailscaleHost":"a.ts.net","mainPort":17443}"#;
        fs::write(&path, future).unwrap();
        assert!(store.load().is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), future);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn one_time_pairing_handoff_revocation_and_rate_limiting_work() {
        let (root, store) = temp_store();
        assert!(store.create_pair_ticket(None).is_err());

        store
            .save_update(RemoteConfigUpdate {
                enabled: true,
                transport_mode: RemoteTransportMode::Cloudflared,
                lan_host: String::new(),
                tailscale_host: String::new(),
                main_port: 17443,
                allowed_modules: BTreeMap::from([("t3-code".into(), true)]),
                webapp_ports: BTreeMap::from([(
                    "t3-code".into(),
                    WebAppPortMapping {
                        local_port: 17444,
                        public_port: 8443,
                    },
                )]),
            })
            .unwrap();

        let ticket = store
            .create_pair_ticket(Some("https://demo-abc.trycloudflare.com"))
            .unwrap();
        assert!(ticket
            .url
            .starts_with("https://demo-abc.trycloudflare.com/pair#token="));

        let (device, secret) = store.consume_pair_token(&ticket.token, "My iPhone").unwrap();
        assert!(store.consume_pair_token(&ticket.token, "Replay").is_err());
        assert_eq!(
            store.authenticate_session(&secret).unwrap().as_deref(),
            Some(device.id.as_str())
        );

        // Cross-subdomain one-time handoff ticket works once and binds to target module & parent device.
        let handoff = store.issue_webapp_handoff(&device.id, "t3-code").unwrap();
        assert_eq!(
            store.consume_webapp_handoff(&handoff, "other-module").unwrap(),
            None
        );
        let (hid, scoped) = store
            .consume_webapp_handoff(&handoff, "t3-code")
            .unwrap()
            .unwrap();
        assert_eq!(hid, device.id);
        assert_eq!(store.consume_webapp_handoff(&handoff, "t3-code").unwrap(), None);
        assert_eq!(
            store
                .authenticate_webapp_session(&scoped, "t3-code")
                .unwrap()
                .as_deref(),
            Some(device.id.as_str())
        );
        assert_eq!(
            store.authenticate_webapp_session(&scoped, "other").unwrap(),
            None
        );

        // Revoking the parent device invalidates both primary cookie and scoped webapp token.
        store.revoke_device(&device.id).unwrap();
        assert_eq!(store.authenticate_session(&secret).unwrap(), None);
        assert_eq!(
            store.authenticate_webapp_session(&scoped, "t3-code").unwrap(),
            None
        );

        // Rate limit locks out after 5 consecutive bad attempts.
        let ticket2 = store.create_pair_ticket(None).unwrap();
        for _ in 0..MAX_PAIR_FAILURES {
            assert!(store.consume_pair_token("wrong-token", "Attacker").is_err());
        }
        assert!(store
            .consume_pair_token(&ticket2.token, "Late Legit")
            .unwrap_err()
            .contains("PAIR_RATE_LIMITED"));

        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn validates_hostname_lan_ip_and_prevents_port_collisions() {
        let (root, store) = temp_store();
        assert!(store
            .save_update(RemoteConfigUpdate {
                enabled: true,
                transport_mode: RemoteTransportMode::Tailscale,
                lan_host: String::new(),
                tailscale_host: "https://bad.ts.net/path".into(),
                main_port: 17443,
                allowed_modules: BTreeMap::new(),
                webapp_ports: BTreeMap::new(),
            })
            .is_err());
        assert!(store
            .save_update(RemoteConfigUpdate {
                enabled: true,
                transport_mode: RemoteTransportMode::Lan,
                lan_host: "not-an-ip".into(),
                tailscale_host: String::new(),
                main_port: 17443,
                allowed_modules: BTreeMap::new(),
                webapp_ports: BTreeMap::new(),
            })
            .is_err());
        fs::remove_dir_all(root).unwrap();
    }
}
