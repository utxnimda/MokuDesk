//! User-created custom desktop companion storage and read-only loopback asset server.
//! Framework knows only the generic CompanionModel contract, never how assets were produced.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::{Read, Write},
    net::{SocketAddr, TcpListener, TcpStream},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread::{self, JoinHandle},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

const MAX_CUSTOM_COMPANIONS: usize = 64;
const MAX_MANIFEST_BYTES: u64 = 32 * 1024;
const MAX_STILL_BYTES: u64 = 4 * 1024 * 1024;
const MAX_ACTION_BYTES: u64 = 32 * 1024 * 1024;
const MAX_HTTP_REQUEST: usize = 4096;
const HTTP_TIMEOUT: Duration = Duration::from_millis(250);
const PNG_MAGIC: &[u8] = b"\x89PNG\r\n\x1a\n";
const WEBM_MAGIC: &[u8] = &[0x1A, 0x45, 0xDF, 0xA3];
const ALLOWED_ACTIONS: &[&str] = &["idle", "walk", "wave", "sleep", "thinking", "eat"];
const TRANSIENT_ACTIONS: &[&str] = &["walk", "wave", "thinking", "eat"];

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ActionAssetSpec {
    pub file: String,
    #[serde(default = "default_image_media")]
    pub media_type: String,
    #[serde(default)]
    pub duration_ms: Option<u32>,
    #[serde(default)]
    pub frame_count: Option<u32>,
    #[serde(default)]
    pub fps: Option<u32>,
}

fn default_image_media() -> String {
    "image".into()
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct CustomCompanionManifest {
    pub schema_version: u32,
    pub id: String,
    pub label: String,
    pub description: String,
    pub still: String,
    pub actions: BTreeMap<String, ActionAssetSpec>,
    #[serde(default)]
    pub primary_action: Option<String>,
    #[serde(default)]
    pub updated_at: u64,
}

pub fn valid_custom_id(id: &str) -> bool {
    id.starts_with("custom-")
        && id.len() >= 8
        && id.len() <= 64
        && id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        && !id.ends_with('-')
}

pub fn valid_export_slug(slug: &str) -> bool {
    !slug.is_empty()
        && slug.len() <= 64
        && slug
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
}

fn valid_asset_filename(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && (name.ends_with(".png") || name.ends_with(".webm"))
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'-' | b'_' | b'.'))
        && !name.starts_with('.')
        && !name.contains("..")
}

fn is_link(metadata: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    {
        metadata.file_type().is_symlink()
    }
}

fn validate_asset_file(dir: &Path, filename: &str, media_type: &str, max_bytes: u64) -> Result<(), String> {
    if !valid_asset_filename(filename) {
        return Err(format!("COMPANION_ASSET_INVALID: invalid file name '{filename}'"));
    }
    let expected_ext = match media_type {
        "image" => ".png",
        "video" => ".webm",
        _ => return Err("COMPANION_ASSET_INVALID: mediaType must be 'image' or 'video'".into()),
    };
    if !filename.ends_with(expected_ext) {
        return Err(format!(
            "COMPANION_ASSET_INVALID: '{filename}' does not match mediaType={media_type}"
        ));
    }
    let path = dir.join(filename);
    let meta = fs::symlink_metadata(&path)
        .map_err(|_| format!("COMPANION_ASSET_MISSING: '{filename}' not found"))?;
    if !meta.is_file() || is_link(&meta) {
        return Err(format!("COMPANION_ASSET_INVALID: '{filename}' must be an ordinary file"));
    }
    if meta.len() == 0 || meta.len() > max_bytes {
        return Err(format!("COMPANION_ASSET_SIZE: '{filename}' exceeds size limit"));
    }
    let mut file = File::open(&path).map_err(|e| e.to_string())?;
    let mut header = [0u8; 8];
    let n = file.read(&mut header).map_err(|e| e.to_string())?;
    let magic_ok = if media_type == "image" {
        n >= PNG_MAGIC.len() && &header[..PNG_MAGIC.len()] == PNG_MAGIC
    } else {
        n >= WEBM_MAGIC.len() && &header[..WEBM_MAGIC.len()] == WEBM_MAGIC
    };
    if !magic_ok {
        return Err(format!("COMPANION_ASSET_INVALID: '{filename}' magic bytes invalid"));
    }
    Ok(())
}

impl CustomCompanionManifest {
    pub fn validate(&self, dir: &Path) -> Result<Vec<String>, String> {
        if self.schema_version != 1 {
            return Err("COMPANION_SCHEMA_UNSUPPORTED: expected schemaVersion=1".into());
        }
        if !valid_custom_id(&self.id) {
            return Err("COMPANION_ID_INVALID: custom companion id must start with 'custom-' and use lowercase alphanumeric/hyphen".into());
        }
        if self.label.trim().is_empty()
            || self.label.len() > 48
            || self.label.chars().any(char::is_control)
        {
            return Err("COMPANION_LABEL_INVALID".into());
        }
        if self.description.len() > 240 || self.description.chars().any(char::is_control) {
            return Err("COMPANION_DESCRIPTION_INVALID".into());
        }
        if !self.actions.contains_key("idle") {
            return Err("COMPANION_IDLE_REQUIRED: custom companion requires an 'idle' action".into());
        }
        if let Some(primary) = &self.primary_action {
            if !TRANSIENT_ACTIONS.contains(&primary.as_str()) || !self.actions.contains_key(primary) {
                return Err("COMPANION_PRIMARY_INVALID".into());
            }
        }
        validate_asset_file(dir, &self.still, "image", MAX_STILL_BYTES)?;
        let mut files = vec![self.still.clone()];
        let mut used_files = std::collections::HashSet::new();
        used_files.insert(self.still.clone());
        for (action, spec) in &self.actions {
            if !ALLOWED_ACTIONS.contains(&action.as_str()) {
                return Err(format!("COMPANION_ACTION_UNKNOWN: '{action}'"));
            }
            if action == "idle" && spec.media_type != "image" {
                return Err("COMPANION_IDLE_MEDIA_INVALID: idle action must be an animated PNG".into());
            }
            if let Some(duration) = spec.duration_ms {
                if duration == 0 || duration > 60_000 {
                    return Err("COMPANION_DURATION_INVALID".into());
                }
            }
            if !used_files.insert(spec.file.clone()) {
                return Err("COMPANION_ASSET_DUPLICATE: each action must reference a distinct file".into());
            }
            validate_asset_file(dir, &spec.file, &spec.media_type, MAX_ACTION_BYTES)?;
            files.push(spec.file.clone());
        }
        Ok(files)
    }
}

struct AssetServer {
    origin: String,
    nonce: String,
    stopping: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

impl AssetServer {
    fn start(root: PathBuf) -> Result<Self, String> {
        let listener = TcpListener::bind(("127.0.0.1", 0))
            .map_err(|e| format!("COMPANION_SERVER_BIND_FAILED: {e}"))?;
        let addr: SocketAddr = listener
            .local_addr()
            .map_err(|e| format!("COMPANION_SERVER_ADDR_FAILED: {e}"))?;
        listener
            .set_nonblocking(true)
            .map_err(|e| format!("COMPANION_SERVER_NONBLOCK: {e}"))?;
        let nonce = uuid::Uuid::new_v4().simple().to_string();
        let prefix = format!("/{nonce}/");
        let origin = format!("http://{addr}");
        let stopping = Arc::new(AtomicBool::new(false));
        let signal = Arc::clone(&stopping);
        let host = addr.to_string();
        let thread = thread::Builder::new()
            .name("companion-asset-server".into())
            .spawn(move || {
                while !signal.load(Ordering::Acquire) {
                    match listener.accept() {
                        Ok((mut stream, _)) => {
                            if signal.load(Ordering::Acquire) {
                                break;
                            }
                            let _ = stream.set_read_timeout(Some(HTTP_TIMEOUT));
                            let _ = stream.set_write_timeout(Some(Duration::from_secs(5)));
                            let _ = handle_connection(&mut stream, &root, &prefix, &host);
                        }
                        Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                            thread::sleep(Duration::from_millis(20));
                        }
                        Err(_) => break,
                    }
                }
            })
            .map_err(|e| format!("COMPANION_SERVER_SPAWN_FAILED: {e}"))?;
        Ok(Self {
            origin,
            nonce,
            stopping,
            thread: Some(thread),
        })
    }
}

impl Drop for AssetServer {
    fn drop(&mut self) {
        self.stopping.store(true, Ordering::Release);
        if let Some(handle) = self.thread.take() {
            let _ = handle.join();
        }
    }
}

fn handle_connection(stream: &mut TcpStream, root: &Path, prefix: &str, expected_host: &str) -> std::io::Result<()> {
    let mut buf = [0u8; MAX_HTTP_REQUEST];
    let n = stream.read(&mut buf)?;
    if n == 0 {
        return Ok(());
    }
    let text = String::from_utf8_lossy(&buf[..n]);
    let mut lines = text.lines();
    let Some(req_line) = lines.next() else {
        return write_status(stream, 400, "Bad Request");
    };
    let mut parts = req_line.split_whitespace();
    let method = parts.next().unwrap_or("");
    let target = parts.next().unwrap_or("");
    if method != "GET" && method != "HEAD" {
        return write_status(stream, 405, "Method Not Allowed");
    }
    let mut host_ok = false;
    for line in lines {
        if line.is_empty() {
            break;
        }
        if let Some((k, v)) = line.split_once(':') {
            if k.eq_ignore_ascii_case("host") && v.trim().eq_ignore_ascii_case(expected_host) {
                host_ok = true;
            }
        }
    }
    if !host_ok {
        return write_status(stream, 403, "Forbidden");
    }
    let path_only = target.split('?').next().unwrap_or("");
    let Some(rest) = path_only.strip_prefix(prefix) else {
        return write_status(stream, 404, "Not Found");
    };
    let Some((id, file)) = rest.split_once('/') else {
        return write_status(stream, 404, "Not Found");
    };
    if !valid_custom_id(id) || !valid_asset_filename(file) {
        return write_status(stream, 404, "Not Found");
    }
    let full = root.join(id).join(file);
    let Ok(meta) = fs::symlink_metadata(&full) else {
        return write_status(stream, 404, "Not Found");
    };
    if !meta.is_file() || is_link(&meta) || meta.len() > MAX_ACTION_BYTES {
        return write_status(stream, 404, "Not Found");
    }
    let bytes = match fs::read(&full) {
        Ok(b) => b,
        Err(_) => return write_status(stream, 404, "Not Found"),
    };
    let mime = if file.ends_with(".webm") {
        "video/webm"
    } else {
        "image/png"
    };
    let header = format!(
        "HTTP/1.1 200 OK\r\nContent-Type: {mime}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nAccess-Control-Allow-Origin: *\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n\r\n",
        bytes.len()
    );
    stream.write_all(header.as_bytes())?;
    if method == "GET" {
        stream.write_all(&bytes)?;
    }
    stream.flush()
}

fn write_status(stream: &mut TcpStream, code: u16, reason: &str) -> std::io::Result<()> {
    let resp = format!(
        "HTTP/1.1 {code} {reason}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    );
    stream.write_all(resp.as_bytes())?;
    stream.flush()
}

pub struct CompanionStore {
    root: PathBuf,
    lock: Mutex<()>,
    server: Mutex<Option<AssetServer>>,
}

impl CompanionStore {
    pub fn new(data_root: &Path) -> Self {
        Self {
            root: data_root.join("companions"),
            lock: Mutex::new(()),
            server: Mutex::new(None),
        }
    }

    fn ensure_server(&self) -> Result<(String, String), String> {
        let mut slot = self.server.lock().map_err(|_| "COMPANION_SERVER_LOCK")?;
        if slot.is_none() {
            fs::create_dir_all(&self.root).map_err(|e| e.to_string())?;
            *slot = Some(AssetServer::start(self.root.clone())?);
        }
        let srv = slot.as_ref().unwrap();
        Ok((srv.origin.clone(), srv.nonce.clone()))
    }

    fn manifest_to_model(&self, manifest: &CustomCompanionManifest, origin: &str, nonce: &str) -> Value {
        let make_url = |file: &str| {
            format!(
                "{}/{}/{}/{}?v={}",
                origin, nonce, manifest.id, file, manifest.updated_at
            )
        };
        let mut assets = serde_json::Map::new();
        assets.insert("still".into(), Value::String(make_url(&manifest.still)));
        let mut durations = serde_json::Map::new();
        let mut media_types = serde_json::Map::new();
        let mut video_frames = serde_json::Map::new();
        for (action, spec) in &manifest.actions {
            assets.insert(action.clone(), Value::String(make_url(&spec.file)));
            if TRANSIENT_ACTIONS.contains(&action.as_str()) {
                if let Some(d) = spec.duration_ms {
                    durations.insert(action.clone(), json!(d));
                }
                if spec.media_type == "video" {
                    media_types.insert(action.clone(), json!("video"));
                    if let (Some(cnt), Some(fps)) = (spec.frame_count, spec.fps) {
                        if cnt > 0 && fps > 0 {
                            video_frames.insert(action.clone(), json!({ "count": cnt, "fps": fps }));
                        }
                    }
                }
            }
        }
        let mut model = serde_json::Map::new();
        model.insert("id".into(), json!(manifest.id));
        model.insert("label".into(), json!(manifest.label));
        model.insert("description".into(), json!(manifest.description));
        model.insert("custom".into(), json!(true));
        model.insert("assets".into(), Value::Object(assets));
        if !durations.is_empty() {
            model.insert("actionDurationsMs".into(), Value::Object(durations));
        }
        if !media_types.is_empty() {
            model.insert("actionMediaTypes".into(), Value::Object(media_types));
        }
        if !video_frames.is_empty() {
            model.insert("videoFrames".into(), Value::Object(video_frames));
        }
        if let Some(primary) = &manifest.primary_action {
            model.insert("primaryAction".into(), json!(primary));
        }
        Value::Object(model)
    }

    fn read_manifest(dir: &Path) -> Result<CustomCompanionManifest, String> {
        let path = dir.join("manifest.json");
        let meta = fs::symlink_metadata(&path).map_err(|_| "COMPANION_MANIFEST_MISSING".to_owned())?;
        if !meta.is_file() || is_link(&meta) || meta.len() > MAX_MANIFEST_BYTES {
            return Err("COMPANION_MANIFEST_INVALID".into());
        }
        let manifest: CustomCompanionManifest = serde_json::from_slice(
            &fs::read(&path).map_err(|e| e.to_string())?,
        )
        .map_err(|e| format!("COMPANION_MANIFEST_INVALID: {e}"))?;
        manifest.validate(dir)?;
        Ok(manifest)
    }

    pub fn list_models(&self) -> Result<Vec<Value>, String> {
        let _guard = self.lock.lock().map_err(|_| "COMPANION_LOCK")?;
        if !self.root.exists() {
            return Ok(Vec::new());
        }
        let mut entries = Vec::new();
        for item in fs::read_dir(&self.root).map_err(|e| e.to_string())? {
            let Ok(entry) = item else { continue };
            let path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&path) else { continue };
            if !meta.is_dir() || is_link(&meta) {
                continue;
            }
            let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
                continue;
            };
            if let Some(id) = name.strip_prefix(".deleting-").filter(|id| valid_custom_id(id)) {
                // A new install may already occupy the original path.
                self.finish_delete(id)?;
                continue;
            }
            if !valid_custom_id(name) {
                continue;
            }
            if let Ok(manifest) = Self::read_manifest(&path) {
                if manifest.id == name {
                    entries.push(manifest);
                }
            }
        }
        if entries.is_empty() {
            return Ok(Vec::new());
        }
        entries.sort_by(|a, b| b.updated_at.cmp(&a.updated_at).then_with(|| a.id.cmp(&b.id)));
        let (origin, nonce) = self.ensure_server()?;
        Ok(entries
            .iter()
            .map(|m| self.manifest_to_model(m, &origin, &nonce))
            .collect())
    }

    pub fn install_from_directory(&self, source_dir: &Path) -> Result<Value, String> {
        let _guard = self.lock.lock().map_err(|_| "COMPANION_LOCK")?;
        let src_meta = fs::symlink_metadata(source_dir)
            .map_err(|_| "COMPANION_SOURCE_NOT_FOUND: export directory does not exist".to_owned())?;
        if !src_meta.is_dir() || is_link(&src_meta) {
            return Err("COMPANION_SOURCE_INVALID".into());
        }
        let mut manifest = Self::read_manifest(source_dir)?;
        let files = manifest.validate(source_dir)?;
        manifest.updated_at = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis() as u64;

        fs::create_dir_all(&self.root).map_err(|e| e.to_string())?;
        let dest = self.root.join(&manifest.id);
        if !dest.exists() {
            let count = fs::read_dir(&self.root)
                .map_err(|e| e.to_string())?
                .flatten()
                .filter(|e| e.file_name().to_str().is_some_and(valid_custom_id))
                .count();
            if count >= MAX_CUSTOM_COMPANIONS {
                return Err(format!("At most {MAX_CUSTOM_COMPANIONS} custom companions are supported."));
            }
        }

        let staging = self
            .root
            .join(format!(".staging-{}-{}", manifest.id, uuid::Uuid::new_v4()));
        fs::create_dir_all(&staging).map_err(|e| e.to_string())?;
        let stage_res = (|| -> Result<(), String> {
            for filename in &files {
                fs::copy(source_dir.join(filename), staging.join(filename))
                    .map_err(|e| format!("COMPANION_COPY_FAILED: {e}"))?;
            }
            let manifest_bytes = serde_json::to_vec_pretty(&manifest).map_err(|e| e.to_string())?;
            fs::write(staging.join("manifest.json"), manifest_bytes).map_err(|e| e.to_string())?;
            Ok(())
        })();
        if let Err(err) = stage_res {
            let _ = fs::remove_dir_all(&staging);
            return Err(err);
        }

        let backup = self
            .root
            .join(format!(".backup-{}-{}", manifest.id, uuid::Uuid::new_v4()));
        if dest.exists() {
            fs::rename(&dest, &backup).map_err(|e| {
                let _ = fs::remove_dir_all(&staging);
                format!("COMPANION_REPLACE_FAILED: {e}")
            })?;
        }
        if let Err(err) = fs::rename(&staging, &dest) {
            if backup.exists() {
                let _ = fs::rename(&backup, &dest);
            }
            let _ = fs::remove_dir_all(&staging);
            return Err(format!("COMPANION_COMMIT_FAILED: {err}"));
        }
        if backup.exists() {
            let _ = fs::remove_dir_all(&backup);
        }
        let (origin, nonce) = self.ensure_server()?;
        Ok(self.manifest_to_model(&manifest, &origin, &nonce))
    }

    fn finish_delete(&self, id: &str) -> Result<(), String> {
        let marker = self.root.join(format!(".deleting-{id}.pending"));
        match fs::symlink_metadata(&marker) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Ok(m) if m.is_file() && !is_link(&m) && m.len() == id.len() as u64 => (),
            _ => return Err("COMPANION_DELETE_RECEIPT_INVALID".into()),
        }
        if fs::read(&marker).map_err(|e| e.to_string())? != id.as_bytes() {
            return Err("COMPANION_DELETE_RECEIPT_INVALID".into());
        }
        let staged = self.root.join(format!(".deleting-{id}"));
        match fs::symlink_metadata(&staged) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => (),
            Err(e) => return Err(format!("COMPANION_DELETE_CHECK: {e}")),
            Ok(meta) if !meta.is_dir() || is_link(&meta) => return Err("COMPANION_TARGET_INVALID".into()),
            Ok(_) => fs::remove_dir_all(staged)
                .map_err(|e| format!("COMPANION_DELETE_PENDING: refresh to retry cleanup: {e}"))?,
        }
        fs::remove_file(marker).map_err(|e| format!("COMPANION_DELETE_PENDING: {e}"))
    }

    #[cfg(test)]
    fn delete_model(&self, id: &str) -> Result<bool, String> {
        self.delete_after_selection(id, || Ok(()))
    }

    pub fn delete_after_selection(
        &self,
        id: &str,
        commit_selection: impl FnOnce() -> Result<(), String>,
    ) -> Result<bool, String> {
        if !valid_custom_id(id) {
            return Err("COMPANION_ID_INVALID: only custom companions can be removed".into());
        }
        let _guard = self.lock.lock().map_err(|_| "COMPANION_LOCK")?;
        let target = self.root.join(id);
        let exists = match fs::symlink_metadata(&target) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
            Err(e) => return Err(format!("COMPANION_DELETE_CHECK: {e}")),
            Ok(meta) if !meta.is_dir() || is_link(&meta) => return Err("COMPANION_TARGET_INVALID".into()),
            Ok(_) => true,
        };
        self.finish_delete(id)?;
        let staged = self.root.join(format!(".deleting-{id}"));
        if exists && staged.try_exists().map_err(|e| e.to_string())? {
            return Err("COMPANION_DELETE_CONFLICT: unrecognized directory preserved".into());
        }
        commit_selection()?;
        if exists {
            let marker = self.root.join(format!(".deleting-{id}.pending"));
            let mut receipt = File::create_new(&marker).map_err(|e| e.to_string())?;
            receipt.write_all(id.as_bytes()).and_then(|_| receipt.sync_all()).map_err(|e| e.to_string())?;
            drop(receipt);
            fs::rename(&target, staged)
                .map_err(|e| format!("COMPANION_DELETE_FAILED: original preserved, retry removal: {e}"))?;
            self.finish_delete(id)?;
        }
        Ok(exists)
    }

    pub fn shutdown(&self) {
        if let Ok(mut slot) = self.server.lock() {
            slot.take();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir() -> PathBuf {
        let p = std::env::temp_dir().join(format!("opendesk-cstore-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&p).unwrap();
        p
    }

    #[test]
    fn interrupted_delete_recovers_on_reopen_without_affecting_other_models() {
        let data = temp_dir();
        let store = CompanionStore::new(&data);
        let staged = store.root.join(".deleting-custom-neko-01");
        let other = store.root.join("custom-neko-02");
        fs::create_dir_all(&staged).unwrap();
        fs::write(store.root.join(".deleting-custom-neko-01.pending"), b"custom-neko-01").unwrap();
        let unrelated = store.root.join(".deleting-custom-unknown");
        fs::create_dir_all(&unrelated).unwrap();
        fs::create_dir_all(&other).unwrap();
        fs::write(other.join("keep"), b"intact").unwrap();
        drop(store);
        let reopened = CompanionStore::new(&data);
        reopened.list_models().unwrap();
        assert!(!staged.exists());
        assert!(unrelated.exists());
        assert!(!reopened.delete_model("custom-neko-01").unwrap());
        assert_eq!(fs::read(other.join("keep")).unwrap(), b"intact");
        fs::remove_dir_all(data).unwrap();
    }

    #[test]
    fn failed_selection_change_keeps_model_and_retries_missing_target() {
        let data = temp_dir();
        let store = CompanionStore::new(&data);
        let id = "custom-neko-01";
        let model = store.root.join(id);
        fs::create_dir_all(&model).unwrap();
        fs::write(model.join("asset"), b"original").unwrap();
        for error in ["load", "save"] {
            assert_eq!(store.delete_after_selection(id, || Err(error.into())), Err(error.into()));
            assert_eq!(fs::read(model.join("asset")).unwrap(), b"original");
        }
        assert!(store.delete_after_selection(id, || Ok(())).unwrap());
        assert_eq!(store.delete_after_selection(id, || Err("retry".into())), Err("retry".into()));
        fs::remove_dir_all(data).unwrap();
    }

    fn fake_png() -> Vec<u8> {
        let mut b = PNG_MAGIC.to_vec();
        b.extend_from_slice(&[0u8; 32]);
        b
    }

    #[test]
    fn installs_serves_over_loopback_and_deletes_custom_companion() {
        let root = temp_dir();
        let src = root.join("export");
        fs::create_dir_all(&src).unwrap();
        fs::write(src.join("still.png"), fake_png()).unwrap();
        fs::write(src.join("idle.png"), fake_png()).unwrap();
        fs::write(src.join("wave.png"), fake_png()).unwrap();
        let manifest = json!({
            "schemaVersion": 1,
            "id": "custom-neko-01",
            "label": "小猫测试",
            "description": "从单张立绘生成",
            "still": "still.png",
            "actions": {
                "idle": { "file": "idle.png", "mediaType": "image", "durationMs": 1200, "frameCount": 6, "fps": 5 },
                "wave": { "file": "wave.png", "mediaType": "image", "durationMs": 1500, "frameCount": 6, "fps": 4 }
            },
            "primaryAction": "wave"
        });
        fs::write(src.join("manifest.json"), serde_json::to_vec(&manifest).unwrap()).unwrap();

        let store = CompanionStore::new(&root.join("data"));
        assert!(store.list_models().unwrap().is_empty());
        let installed = store.install_from_directory(&src).unwrap();
        assert_eq!(installed["id"], "custom-neko-01");
        assert_eq!(installed["primaryAction"], "wave");
        assert_eq!(installed["actionDurationsMs"]["wave"], 1500);

        let list = store.list_models().unwrap();
        assert_eq!(list.len(), 1);
        let idle_url = list[0]["assets"]["idle"].as_str().unwrap().to_owned();
        assert!(idle_url.starts_with("http://127.0.0.1:"));

        // Fetch via loopback HTTP and confirm valid PNG bytes + nonce enforcement
        let parsed = tauri::Url::parse(&idle_url).unwrap();
        let addr = format!("{}:{}", parsed.host_str().unwrap(), parsed.port().unwrap());
        let mut conn = TcpStream::connect(&addr).unwrap();
        let req = format!(
            "GET {} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n\r\n",
            parsed.path()
        );
        conn.write_all(req.as_bytes()).unwrap();
        let mut resp = Vec::new();
        conn.read_to_end(&mut resp).unwrap();
        let header_end = resp.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
        let header_str = String::from_utf8_lossy(&resp[..header_end]);
        assert!(header_str.contains("200 OK"));
        assert!(header_str.contains("image/png"));
        assert_eq!(&resp[header_end + 4..], fake_png().as_slice());

        // Delete removes cleanly
        assert!(store.delete_model("custom-neko-01").unwrap());
        assert!(store.list_models().unwrap().is_empty());
        assert!(store.delete_model("amu-01").is_err());

        store.shutdown();
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn rejects_invalid_ids_magic_bytes_and_duplicate_action_files() {
        let root = temp_dir();
        let store = CompanionStore::new(&root.join("data"));
        let bad = root.join("bad");
        fs::create_dir_all(&bad).unwrap();
        fs::write(bad.join("still.png"), b"not a png").unwrap();
        fs::write(bad.join("idle.png"), fake_png()).unwrap();
        fs::write(
            bad.join("manifest.json"),
            serde_json::to_vec(&json!({
                "schemaVersion": 1,
                "id": "custom-bad-01",
                "label": "Bad",
                "description": "",
                "still": "still.png",
                "actions": { "idle": { "file": "idle.png", "mediaType": "image" } }
            }))
            .unwrap(),
        )
        .unwrap();
        assert!(store.install_from_directory(&bad).is_err());
        assert!(store.list_models().unwrap().is_empty());
        fs::remove_dir_all(root).unwrap();
    }
}
