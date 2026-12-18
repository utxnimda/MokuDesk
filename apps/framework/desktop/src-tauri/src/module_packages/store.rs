use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashSet},
    fs::{self, File},
    io::Read,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

mod bundled;

pub const HOST_API: u32 = 2;
pub(super) const MAX_ZIP: u64 = 128 * 1024 * 1024;
const MAX_FILE: u64 = 128 * 1024 * 1024;
const MAX_TOTAL: u64 = 512 * 1024 * 1024;
const MAX_FILES: usize = 4096;

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Source {
    pub commit: Option<String>,
    pub dirty: bool,
    #[serde(default)]
    pub repository: Option<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Manifest {
    pub schema_version: u32,
    pub id: String,
    pub label: String,
    pub version: String,
    pub host_api: u32,
    #[serde(default, skip_serializing_if = "is_false")]
    pub web_app: bool,
    pub target: String,
    pub frontend: String,
    pub worker: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub standalone: Option<StandaloneEntry>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mobile: Option<MobileManifest>,
    pub methods: Vec<String>,
    pub data_schema: u32,
    pub source: Source,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum MobileMode {
    Dedicated,
    Responsive,
    WebappProxy,
}

/// Optional mobile remote-access contract. Omitted means desktop-only (fail-closed).
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct MobileManifest {
    pub supported: bool,
    pub mode: MobileMode,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub entry: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub methods: Vec<String>,
}

impl MobileManifest {
    pub fn validate(&self, web_app: bool, declared_methods: &HashSet<&String>) -> Result<(), String> {
        let mut seen = HashSet::new();
        for method in &self.methods {
            if !declared_methods.contains(method) || !seen.insert(method) {
                return Err(
                    "PACKAGE_MOBILE_INVALID: mobile methods must be a unique subset of manifest.methods"
                        .into(),
                );
            }
        }
        if let Some(entry) = &self.entry {
            safe_relative(entry)?;
            if !entry.starts_with("frontend/") || !entry.ends_with(".html") {
                return Err(
                    "PACKAGE_MOBILE_INVALID: mobile entry must be an HTML file under frontend/"
                        .into(),
                );
            }
        }
        if self.supported {
            match self.mode {
                MobileMode::Dedicated => {
                    if self.entry.is_none() {
                        return Err("PACKAGE_MOBILE_INVALID: dedicated mode requires mobile.entry".into());
                    }
                    if web_app {
                        return Err("PACKAGE_MOBILE_INVALID: webApp modules must use webapp-proxy mode".into());
                    }
                }
                MobileMode::Responsive => {
                    if self.entry.is_some() {
                        return Err("PACKAGE_MOBILE_INVALID: only dedicated mode may declare mobile.entry".into());
                    }
                    if web_app {
                        return Err("PACKAGE_MOBILE_INVALID: webApp modules must use webapp-proxy mode".into());
                    }
                }
                MobileMode::WebappProxy => {
                    if !web_app {
                        return Err("PACKAGE_MOBILE_INVALID: webapp-proxy mode requires hostApi=2 and webApp=true".into());
                    }
                    if self.entry.is_some() {
                        return Err("PACKAGE_MOBILE_INVALID: webapp-proxy mode must not declare mobile.entry".into());
                    }
                }
            }
        }
        Ok(())
    }
}

/// A package-owned desktop entry. Callers cannot supply executable paths or arguments.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct StandaloneEntry {
    pub entry: String,
    pub args: Vec<String>,
}

impl StandaloneEntry {
    pub fn validate(&self) -> Result<(), String> {
        safe_relative(&self.entry)?;
        if !self.entry.starts_with("worker/") || !self.entry.ends_with(".exe")
            || self.args.len() > 16
            || self.args.iter().any(|arg| arg.len() > 2048 || arg.chars().any(|c| c < ' '))
        {
            return Err("PACKAGE_STANDALONE_INVALID: expected a package exe and bounded literal arguments".into());
        }
        Ok(())
    }
}

fn is_false(value: &bool) -> bool {
    !*value
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Installed {
    pub manifest: Manifest,
    pub digest: String,
    pub source: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub origin_source_id: Option<String>,
    pub files: BTreeMap<String, String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Selection {
    pub version: String,
    pub digest: String,
    pub enabled: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Receipt {
    pub id: String,
    pub file_name: String,
    pub stored_path: String,
    pub status: String,
    pub error: Option<String>,
    pub module_id: Option<String>,
    pub version: Option<String>,
    pub digest: Option<String>,
    pub created_at: u64,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct InstallIntent {
    receipt: Receipt,
    target: String,
    source: String,
    origin_source_id: Option<String>,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct State {
    pub schema_version: u32,
    pub versions: Vec<Installed>,
    pub selections: BTreeMap<String, Selection>,
    // Older registries record user selections, but contain no proof of a successful UI handshake.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub confirmed: BTreeMap<String, Selection>,
    pub data_schemas: BTreeMap<String, u32>,
    pub imports: Vec<Receipt>,
}
impl Default for State {
    fn default() -> Self {
        Self {
            schema_version: 1,
            versions: Vec::new(),
            selections: BTreeMap::new(),
            confirmed: BTreeMap::new(),
            data_schemas: BTreeMap::new(),
            imports: Vec::new(),
        }
    }
}

pub struct Store {
    pub root: PathBuf,
    pub data_root: PathBuf,
    pub state: State,
}

pub fn valid_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 80
        && value.bytes().next().is_some_and(|b| b.is_ascii_lowercase())
        && value
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'.')
        && !value.ends_with('.')
        && safe_relative(value).is_ok()
}
pub(super) fn valid_version(value: &str) -> bool {
    let parts: Vec<_> = value.split('.').collect();
    parts.len() == 3
        && parts.iter().all(|part| {
            !part.is_empty()
                && part.len() <= 9
                && (part.len() == 1 || !part.starts_with('0'))
                && part.bytes().all(|b| b.is_ascii_digit())
        })
}
pub(super) fn valid_digest(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn local_absolute_file(path: &Path) -> bool {
    if !path.is_absolute() {
        return false;
    }
    #[cfg(windows)]
    {
        use std::path::{Component, Prefix};
        matches!(path.components().next(), Some(Component::Prefix(prefix)) if matches!(prefix.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_)))
    }
    #[cfg(not(windows))]
    {
        true
    }
}

pub fn safe_relative(value: &str) -> Result<PathBuf, String> {
    if value.is_empty()
        || value.len() > 240
        || value.starts_with('/')
        || value.contains('\\')
        || value.contains(':')
    {
        return Err("PACKAGE_PATH_INVALID: expected a bounded relative slash path".into());
    }
    for part in value.split('/') {
        if part.is_empty()
            || part == "."
            || part == ".."
            || part.ends_with(['.', ' '])
            || part.chars().any(|c| c < ' ' || "<>\"|?*".contains(c))
        {
            return Err("PACKAGE_PATH_INVALID: unsafe path component".into());
        }
        let stem = part
            .split('.')
            .next()
            .unwrap_or_default()
            .to_ascii_uppercase();
        let numbered = stem
            .strip_prefix("COM")
            .or_else(|| stem.strip_prefix("LPT"));
        if matches!(
            stem.as_str(),
            "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$"
        ) || numbered.is_some_and(|n| {
            matches!(
                n,
                "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"
            )
        }) {
            return Err("PACKAGE_PATH_INVALID: Windows reserved name".into());
        }
    }
    Ok(PathBuf::from(value))
}

impl Manifest {
    pub fn validate(&self) -> Result<(), String> {
        if self.schema_version != 1
            || !valid_id(&self.id)
            || !valid_version(&self.version)
            || self.label.trim().is_empty()
            || self.label.len() > 160
            || self.data_schema == 0
        {
            return Err(
                "PACKAGE_MANIFEST_INVALID: identity, label, schema or version is invalid".into(),
            );
        }
        if !matches!(self.host_api, 1 | 2) || self.target != "windows-x64" {
            return Err(format!(
                "PACKAGE_INCOMPATIBLE: package requires hostApi={} target={}; this host supports hostApi={} target=windows-x64",
                self.host_api, self.target, HOST_API
            ));
        }
        if self.web_app != (self.host_api == 2) || (self.web_app && self.worker.is_none()) {
            return Err("PACKAGE_WEB_APP_INVALID: webApp requires hostApi=2 and a worker; hostApi=1 retains the static module contract".into());
        }
        if let Some(standalone) = &self.standalone {
            if !self.web_app {
                return Err("PACKAGE_STANDALONE_INVALID: standalone handoff requires a webApp worker".into());
            }
            standalone.validate()?;
        }
        safe_relative(&self.frontend)?;
        if !self.frontend.starts_with("frontend/") || !self.frontend.ends_with(".html") {
            return Err(
                "PACKAGE_ENTRY_INVALID: frontend must be an HTML file under frontend/".into(),
            );
        }
        if let Some(worker) = &self.worker {
            safe_relative(worker)?;
            if !worker.starts_with("worker/") || !worker.ends_with(".exe") {
                return Err("PACKAGE_ENTRY_INVALID: worker must be an exe under worker/".into());
            }
        } else if !self.methods.is_empty() {
            return Err("PACKAGE_METHODS_INVALID: methods require a worker".into());
        }
        let mut names = HashSet::new();
        for method in &self.methods {
            if method.is_empty()
                || method.len() > 128
                || !method
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
                || method.starts_with("runtime.")
                || method.starts_with("module.")
                || !names.insert(method)
            {
                return Err(
                    "PACKAGE_METHODS_INVALID: duplicate, invalid or reserved method".into(),
                );
            }
        }
        if let Some(mobile) = &self.mobile {
            mobile.validate(self.web_app, &names)?;
        }
        if let Some(commit) = &self.source.commit {
            if !matches!(commit.len(), 40 | 64) || !commit.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err("PACKAGE_SOURCE_INVALID: commit must be a full Git hash".into());
            }
        }
        if let Some(repository) = &self.source.repository {
            let parsed = tauri::Url::parse(repository)
                .map_err(|_| "PACKAGE_SOURCE_INVALID: malformed repository URL")?;
            if repository.len() > 2048
                || parsed.scheme() != "https"
                || parsed.host_str().is_none()
                || !parsed.username().is_empty()
                || parsed.password().is_some()
                || repository.contains('\\')
                || repository
                    .chars()
                    .any(|c| c.is_control() || c.is_whitespace())
            {
                return Err(
                    "PACKAGE_SOURCE_INVALID: repository must be an HTTPS URL without credentials"
                        .into(),
                );
            }
        }
        Ok(())
    }
}

pub(super) fn sha256_file(path: &Path) -> Result<String, String> {
    let mut file = File::open(path).map_err(|e| package_io("hash.open", path, &e))?;
    let mut hash = Sha256::new();
    let mut buffer = [0u8; 65536];
    loop {
        let length = file
            .read(&mut buffer)
            .map_err(|e| package_io("hash.read", path, &e))?;
        if length == 0 {
            break;
        }
        hash.update(&buffer[..length]);
    }
    Ok(format!("{:x}", hash.finalize()))
}

fn package_io(stage: &str, path: &Path, error: &std::io::Error) -> String {
    format!(
        "PACKAGE_IO_FAILED: stage={stage} path='{}' osError={:?}: {error}",
        path.display(),
        error.raw_os_error()
    )
}

fn publish_staging(store_root: &Path, staging: &Path, destination: &Path) -> Result<(), String> {
    let root = store_root
        .canonicalize()
        .map_err(|e| package_io("publish.resolve_store", store_root, &e))?;
    let source = staging
        .canonicalize()
        .map_err(|e| package_io("publish.resolve_staging", staging, &e))?;
    let parent_path = destination.parent().ok_or("PACKAGE_PUBLISH_PATH_INVALID")?;
    let parent = parent_path
        .canonicalize()
        .map_err(|e| package_io("publish.resolve_parent", parent_path, &e))?;
    if source.parent() != Some(root.join("staging").as_path())
        || !parent.starts_with(root.join("store"))
        || !source.is_dir()
    {
        return Err(
            "PACKAGE_PUBLISH_PATH_INVALID: resolved paths must remain in this store".into(),
        );
    }
    let target = parent.join(
        destination
            .file_name()
            .ok_or("PACKAGE_PUBLISH_PATH_INVALID")?,
    );
    match publish_directory(&source, &target)? {
        Publication::Published => Ok(()),
        Publication::Existing => Err(format!(
            "PACKAGE_STORE_CONFLICT: refusing to overwrite existing destination '{}'",
            target.display()
        )),
    }
}

pub(super) enum Publication {
    Published,
    Existing,
}

// Callers validate both paths and own the staging directory. Retry only this rename
// while Windows holds a transient lock. Never change permissions or overwrite a target.
pub(super) fn publish_directory(source: &Path, target: &Path) -> Result<Publication, String> {
    publish_directory_using(source, target, |from, to| fs::rename(from, to))
}

fn publish_directory_using(
    source: &Path,
    target: &Path,
    rename: impl Fn(&Path, &Path) -> std::io::Result<()>,
) -> Result<Publication, String> {
    let started = std::time::Instant::now();
    let budget = std::time::Duration::from_secs(5);
    let mut attempts = 0u32;
    loop {
        match fs::symlink_metadata(target) {
            Ok(_) => return Ok(Publication::Existing),
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(package_io("publish.check_destination", target, &error)),
        }
        attempts += 1;
        match rename(source, target) {
            Ok(()) => return Ok(Publication::Published),
            // A competing publisher may win after the preflight. The caller must
            // reject an installation conflict or verify the entire existing cache.
            Err(_) if fs::symlink_metadata(target).is_ok() => return Ok(Publication::Existing),
            Err(error) => {
                let elapsed = started.elapsed();
                let transient = cfg!(windows) && matches!(error.raw_os_error(), Some(5 | 32 | 33));
                if !transient || elapsed >= budget || !source.is_dir() {
                    return Err(format!("PACKAGE_PUBLISH_FAILED: stage=publish.rename source='{}' destination='{}' attempts={attempts} elapsedMs={} osError={:?}: {error}", source.display(), target.display(), elapsed.as_millis(), error.raw_os_error()));
                }
                let delay = std::time::Duration::from_millis((u64::from(attempts) * 50).min(250));
                std::thread::sleep(delay.min(budget.saturating_sub(elapsed)));
            }
        }
    }
}

pub fn atomic_json<T: Serialize>(path: &Path, value: &T) -> Result<(), String> {
    crate::atomic_file::write_json(path, value, ".state")
}

impl Store {
    pub fn version_dir(&self, id: &str, version: &str, digest: &str) -> PathBuf {
        self.root.join("store").join(id).join(version).join(digest)
    }

    fn load_registry(data_root: PathBuf) -> Result<Self, String> {
        let root = data_root.join("module-packages");
        let state_path = root.join("registry.json");
        let state: State = if state_path.exists() {
            serde_json::from_slice(&fs::read(&state_path).map_err(|e| e.to_string())?).map_err(
                |e| format!("MODULE_CONFIG_INVALID: existing configuration preserved: {e}"),
            )?
        } else {
            State::default()
        };
        let mut store = Self {
            root,
            data_root,
            state,
        };
        store.validate_state()?;
        fs::create_dir_all(store.root.join("imports")).map_err(|e| e.to_string())?;
        store.recover_imports()?;
        Ok(store)
    }
    fn validate_state(&self) -> Result<(), String> {
        if self.state.schema_version != 1 {
            return Err("MODULE_CONFIG_UNSUPPORTED: configuration preserved".into());
        }
        let mut identities = HashSet::new();
        for version in &self.state.versions {
            version.manifest.validate()?;
            if !valid_digest(&version.digest)
                || !matches!(version.source.as_str(), "bundled" | "imported")
                || !identities.insert((&version.manifest.id, &version.manifest.version))
            {
                return Err(
                    "MODULE_CONFIG_INVALID: duplicate or invalid installed identity".into(),
                );
            }
            for (name, digest) in &version.files {
                safe_relative(name)?;
                if !valid_digest(digest) {
                    return Err("MODULE_CONFIG_INVALID: invalid content digest".into());
                }
            }
        }
        for (id, selected) in &self.state.selections {
            let installed = self.lookup(id, &selected.version, &selected.digest)?;
            if self.state.data_schemas.get(id) != Some(&installed.manifest.data_schema) {
                return Err(
                    "MODULE_CONFIG_INVALID: selected version and data schema differ".into(),
                );
            }
        }
        for (id, entry) in &self.state.confirmed {
            if !valid_id(id) || !valid_version(&entry.version) || !valid_digest(&entry.digest) {
                return Err("MODULE_CONFIG_INVALID: invalid confirmed identity".into());
            }
        }
        for (id, schema) in &self.state.data_schemas {
            if !valid_id(id) || *schema == 0 {
                return Err("MODULE_CONFIG_INVALID: invalid data namespace".into());
            }
        }
        Ok(())
    }
    pub fn commit(&mut self, next: State) -> Result<(), String> {
        atomic_json(&self.root.join("registry.json"), &next)?;
        self.state = next;
        Ok(())
    }
    pub fn lookup(&self, id: &str, version: &str, digest: &str) -> Result<Installed, String> {
        self.state
            .versions
            .iter()
            .find(|item| {
                item.manifest.id == id && item.manifest.version == version && item.digest == digest
            })
            .cloned()
            .ok_or("MODULE_VERSION_NOT_INSTALLED".into())
    }
    pub fn path(&self, installed: &Installed) -> PathBuf {
        self.root
            .join("store")
            .join(&installed.manifest.id)
            .join(&installed.manifest.version)
            .join(&installed.digest)
    }
    pub fn module_data(&self, id: &str) -> PathBuf {
        self.data_root.join("modules").join(id).join("data")
    }
    pub fn check_schema(&self, installed: &Installed) -> Result<(), String> {
        if self
            .state
            .data_schemas
            .get(&installed.manifest.id)
            .is_some_and(|schema| *schema != installed.manifest.data_schema)
        {
            return Err("MODULE_DATA_SCHEMA_INCOMPATIBLE: this release only supports identical schemas; existing version and data preserved".into());
        }
        Ok(())
    }
    pub fn verify_files(&self, installed: &Installed) -> Result<(), String> {
        let package_path = self.path(installed);
        let mut component = self.root.join("store");
        for part in [
            &installed.manifest.id,
            &installed.manifest.version,
            &installed.digest,
        ] {
            component.push(part);
            if is_link(
                &fs::symlink_metadata(&component)
                    .map_err(|e| format!("MODULE_FILES_MISSING: {e}"))?,
            ) {
                return Err("MODULE_INTEGRITY_FAILED: redirected package directory".into());
            }
        }
        let root = package_path
            .canonicalize()
            .map_err(|e| format!("MODULE_FILES_MISSING: {e}"))?;
        verify_root_files(installed, &root)
    }
    /// Only a durable intent can authorize completion of an interrupted publication.
    /// An unrecognized directory never becomes installed just because its name looks valid.
    fn recover_imports(&mut self) -> Result<(), String> {
        let pending = self.root.join("pending");
        if !pending.try_exists().map_err(|e| e.to_string())? {
            return Ok(());
        }
        if is_link(&fs::symlink_metadata(&pending).map_err(|e| e.to_string())?) {
            return Err("PACKAGE_RECOVERY_CONFLICT: redirected intent directory".into());
        }
        for item in fs::read_dir(&pending).map_err(|e| e.to_string())? {
            let path = item.map_err(|e| e.to_string())?.path();
            if path.extension().is_some_and(|ext| ext == "json") {
                if let Err(error) = self.recover_import(&path) {
                    // Keep ambiguous evidence for inspection. One damaged import must not
                    // prevent the rest of the workbench from starting.
                    eprintln!("PACKAGE_RECOVERY_CONFLICT: {}: {error}", path.display());
                }
            }
        }
        Ok(())
    }

    fn recover_import(&mut self, path: &Path) -> Result<(), String> {
        let ordinary = |path: &Path| -> Result<(), String> {
            let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
            if is_link(&meta) { return Err("redirected recovery path".into()); }
            Ok(())
        };
        ordinary(path)?;
        let intent: InstallIntent = serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
            .map_err(|e| e.to_string())?;
        let receipt = intent.receipt;
        let id = &receipt.id;
        if uuid::Uuid::parse_str(id).is_err() || path.file_stem() != Some(id.as_ref())
            || receipt.status != "installed" || receipt.error.is_some()
            || !matches!(intent.source.as_str(), "imported" | "bundled")
        {
            return Err("invalid install intent".into());
        }
        let imports = self.root.join("imports");
        let receipt_dir = imports.join(id);
        let original = receipt_dir.join("original.ndpkg");
        let receipt_path = receipt_dir.join("receipt.json");
        for file in [&imports, &receipt_dir, &original] { ordinary(file)?; }
        if original != Path::new(&receipt.stored_path) || fs::metadata(&original).map_err(|e| e.to_string())?.len() > MAX_ZIP {
            return Err("invalid retained package".into());
        }
        let digest = sha256_file(&original)?;
        if receipt.digest.as_ref() != Some(&digest) { return Err("retained digest mismatch".into()); }
        let (manifest, files) = inspect_archive(&original)?;
        manifest.validate()?;
        let target = format!("store/{}/{}/{}", manifest.id, manifest.version, digest);
        if receipt.module_id.as_ref() != Some(&manifest.id) || receipt.version.as_ref() != Some(&manifest.version)
            || intent.target != target
        {
            return Err("retained identity mismatch".into());
        }
        let installed = Installed { manifest, digest, source: intent.source, origin_source_id: intent.origin_source_id, files };
        let staging = self.root.join("staging").join(id);
        let published = self.path(&installed).try_exists().map_err(|e| e.to_string())?;
        let has_receipt = receipt_path.try_exists().map_err(|e| e.to_string())?;
        if has_receipt {
            ordinary(&receipt_path)?;
            let saved: Receipt = serde_json::from_slice(&fs::read(&receipt_path).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
            if saved != receipt { return Err("receipt mismatch".into()); }
        }
        if !published && !has_receipt {
            // Interrupted extraction. Do not publish or activate a partially extracted package.
            if staging.try_exists().map_err(|e| e.to_string())? {
                ordinary(&self.root.join("staging"))?;
                ordinary(&staging)?;
                fs::remove_dir_all(&staging).map_err(|e| e.to_string())?;
            }
        } else {
            if staging.try_exists().map_err(|e| e.to_string())? {
                return Err("ambiguous publication".into());
            }
            ordinary(&self.root.join("store"))?;
            self.verify_files(&installed)?;
            let target_path = self.path(&installed);
            let parent = target_path.parent().ok_or("missing install parent")?;
            for item in fs::read_dir(parent).map_err(|e| e.to_string())? {
                if item.map_err(|e| e.to_string())?.path() != target_path {
                    return Err("conflicting version content preserved".into());
                }
            }
            let mut next = self.state.clone();
            if let Some(old) = next.versions.iter().find(|v| v.manifest.id == installed.manifest.id
                && v.manifest.version == installed.manifest.version)
            {
                if old.digest != installed.digest || old.files != installed.files {
                    return Err("registered content mismatch".into());
                }
            } else {
                next.versions.push(installed);
            }
            if let Some(old) = next.imports.iter().find(|r| r.id == *id) {
                if old != &receipt { return Err("registered receipt mismatch".into()); }
            } else {
                if !has_receipt { atomic_json(&receipt_path, &receipt)?; }
                next.imports.push(receipt);
                self.commit(next)?;
            }
        }
        fs::remove_file(path).map_err(|e| e.to_string())
    }

    pub fn import_package(
        &mut self,
        path: &Path,
        origin: &str,
        expected: Option<&str>,
    ) -> Result<Receipt, String> {
        self.import_package_with_origin(path, origin, expected, None, None)
    }

    pub fn import_package_with_origin(
        &mut self,
        path: &Path,
        origin: &str,
        expected: Option<&str>,
        expected_identity: Option<(&str, &str)>,
        origin_source_id: Option<String>,
    ) -> Result<Receipt, String> {
        if !local_absolute_file(path) || !fs::metadata(path).map_err(|e| e.to_string())?.is_file() {
            return Err("PACKAGE_SOURCE_INVALID: select a local package file".into());
        }
        self.recover_imports()?;
        let id = uuid::Uuid::new_v4().to_string();
        let receipt_root = self.root.join("imports").join(&id);
        fs::create_dir_all(&receipt_root)
            .map_err(|e| package_io("import.create_receipt_directory", &receipt_root, &e))?;
        let original = receipt_root.join("original.ndpkg");
        // Retain the selected original before compatibility or archive validation.
        fs::copy(path, &original).map_err(|e| {
            format!(
                "PACKAGE_ARCHIVE_FAILED: source='{}' {}",
                path.display(),
                package_io("import.retain_original", &original, &e)
            )
        })?;
        let mut receipt = Receipt {
            id,
            file_name: path
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned(),
            stored_path: original.to_string_lossy().into_owned(),
            status: "rejected".into(),
            error: None,
            module_id: None,
            version: None,
            digest: None,
            created_at: SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_millis() as u64,
        };
        let intent_path = self.root.join("pending").join(format!("{}.json", receipt.id));
        let mut intent_saved = false;
        let result = (|| {
            let digest = sha256_file(&original)?;
            receipt.digest = Some(digest.clone());
            if expected.is_some_and(|value| value != digest) {
                return Err("PACKAGE_DIGEST_MISMATCH".into());
            }
            if fs::metadata(&original)
                .map_err(|e| package_io("import.original_metadata", &original, &e))?
                .len()
                > MAX_ZIP
            {
                return Err("PACKAGE_TOO_LARGE: archive exceeds 128 MiB".into());
            }
            let (manifest, files) = inspect_archive(&original)?;
            receipt.module_id = Some(manifest.id.clone());
            receipt.version = Some(manifest.version.clone());
            manifest.validate()?;
            if let Some((exp_id, exp_ver)) = expected_identity {
                if manifest.id != exp_id || manifest.version != exp_ver {
                    return Err(format!(
                        "PACKAGE_IDENTITY_MISMATCH: expected {exp_id}@{exp_ver}, archive declared {}@{}",
                        manifest.id, manifest.version
                    ));
                }
            }
            if let Some(existing) = self.state.versions.iter().find(|item| {
                item.manifest.id == manifest.id && item.manifest.version == manifest.version
            }) {
                if existing.digest != digest {
                    return Err(
                        "PACKAGE_VERSION_CONFLICT: this id/version already has different content"
                            .into(),
                    );
                }
                receipt.status = "duplicate".into();
                return Ok(None);
            }
            let installed = Installed {
                manifest,
                digest,
                source: origin.into(),
                origin_source_id,
                files,
            };
            let destination = self.path(&installed);
            let staging = self.root.join("staging").join(&receipt.id);
            if destination.try_exists().map_err(|e| e.to_string())? {
                return Err("PACKAGE_STORE_CONFLICT: unindexed directory preserved".into());
            }
            let parent = destination.parent().ok_or("Invalid package store path")?;
            fs::create_dir_all(parent)
                .map_err(|e| package_io("publish.create_parent", parent, &e))?;
            // A retained directory with a different digest still occupies this ID/version.
            if fs::read_dir(parent).map_err(|e| e.to_string())?.next().is_some() {
                return Err("PACKAGE_STORE_CONFLICT: unindexed version content preserved".into());
            }
            fs::create_dir_all(self.root.join("staging")).map_err(|e| e.to_string())?;
            fs::create_dir(&staging)
                .map_err(|e| package_io("extract.create_staging", &staging, &e))?;
            let intent = InstallIntent {
                receipt: Receipt { status: "installed".into(), ..receipt.clone() },
                target: format!("store/{}/{}/{}", installed.manifest.id, installed.manifest.version, installed.digest),
                source: installed.source.clone(),
                origin_source_id: installed.origin_source_id.clone(),
            };
            let publication = (|| {
                atomic_json(&intent_path, &intent)?;
                intent_saved = true;
                extract_archive(&original, &staging)?;
                publish_staging(&self.root, &staging, &destination)
            })();
            if let Err(error) = publication {
                if intent_saved {
                    fs::remove_file(&intent_path).map_err(|e| format!("{error}; intent cleanup failed: {e}"))?;
                    intent_saved = false;
                }
                fs::remove_dir_all(&staging).map_err(|e| format!("{error}; staging cleanup failed: {e}"))?;
                return Err(error);
            }
            receipt.status = "installed".into();
            Ok(Some(installed))
        })();
        let mut next = self.state.clone();
        match result {
            Ok(Some(installed)) => next.versions.push(installed),
            Ok(None) => {}
            Err(error) => receipt.error = Some(error),
        }
        atomic_json(&receipt_root.join("receipt.json"), &receipt)?;
        next.imports.push(receipt.clone());
        self.commit(next)?;
        if intent_saved {
            if let Err(error) = fs::remove_file(intent_path) {
                eprintln!("PACKAGE_INTENT_CLEANUP_FAILED: {error}");
            }
        }
        Ok(receipt)
    }
}

pub(super) fn verify_root_files(installed: &Installed, root: &Path) -> Result<(), String> {
    let metadata = fs::symlink_metadata(root).map_err(|error| error.to_string())?;
    if !metadata.is_dir() || is_link(&metadata) {
        return Err("MODULE_INTEGRITY_FAILED: redirected package root".into());
    }
    let mut actual = HashSet::new();
    collect_installed_files(root, root, &mut actual)?;
    if actual.len() != installed.files.len() || actual.iter().any(|name| !installed.files.contains_key(name)) {
        return Err("MODULE_INTEGRITY_FAILED: unexpected or missing installed files".into());
    }
    for (relative, digest) in &installed.files {
        if sha256_file(&root.join(safe_relative(relative)?))? != *digest {
            return Err("MODULE_INTEGRITY_FAILED: installed files changed".into());
        }
    }
    Ok(())
}

pub(super) fn is_link(metadata: &fs::Metadata) -> bool {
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
fn collect_installed_files(
    root: &Path,
    directory: &Path,
    files: &mut HashSet<String>,
) -> Result<(), String> {
    for item in fs::read_dir(directory).map_err(|e| e.to_string())? {
        let path = item.map_err(|e| e.to_string())?.path();
        let metadata = fs::symlink_metadata(&path).map_err(|e| e.to_string())?;
        if is_link(&metadata) {
            return Err("MODULE_INTEGRITY_FAILED: redirected installed entry".into());
        }
        if metadata.is_dir() {
            collect_installed_files(root, &path, files)?;
        } else if metadata.is_file() {
            let relative = path
                .strip_prefix(root)
                .map_err(|e| e.to_string())?
                .to_string_lossy()
                .replace('\\', "/");
            if files.len() >= MAX_FILES {
                return Err("MODULE_INTEGRITY_FAILED: too many installed files".into());
            }
            files.insert(relative);
        } else {
            return Err("MODULE_INTEGRITY_FAILED: unsupported installed entry".into());
        }
    }
    Ok(())
}

fn inspect_archive(path: &Path) -> Result<(Manifest, BTreeMap<String, String>), String> {
    let mut archive = zip::ZipArchive::new(File::open(path).map_err(|e| e.to_string())?)
        .map_err(|e| format!("PACKAGE_ZIP_INVALID: {e}"))?;
    if archive.is_empty() || archive.len() > MAX_FILES {
        return Err("PACKAGE_FILE_LIMIT: expected 1 to 4096 entries".into());
    }
    let mut seen = HashSet::new();
    let mut paths: BTreeMap<String, ()> = BTreeMap::new();
    let mut files = BTreeMap::new();
    let mut total = 0u64;
    let mut manifest = None;
    for index in 0..archive.len() {
        let mut file = archive.by_index(index).map_err(|e| e.to_string())?;
        let name = file.name().to_owned();
        safe_relative(&name)?;
        // Directory records, symlinks and device entries are unnecessary: only regular files are accepted.
        if file.is_dir()
            || file
                .unix_mode()
                .is_some_and(|mode| !matches!(mode & 0o170000, 0 | 0o100000))
        {
            return Err("PACKAGE_FILE_TYPE_INVALID: only regular files are allowed".into());
        }
        let key = name.to_lowercase();
        if !seen.insert(key.clone()) {
            return Err("PACKAGE_PATH_COLLISION: duplicate case-insensitive file".into());
        }
        for previous in paths.keys() {
            let previous: &String = previous;
            if key.starts_with(&(previous.clone() + "/"))
                || previous.starts_with(&(key.clone() + "/"))
            {
                return Err("PACKAGE_PATH_COLLISION: file/directory overlap".into());
            }
        }
        paths.insert(key, ());
        if file.size() > MAX_FILE {
            return Err("PACKAGE_FILE_TOO_LARGE: single file exceeds 128 MiB".into());
        }
        total = total
            .checked_add(file.size())
            .ok_or("PACKAGE_SIZE_OVERFLOW")?;
        if total > MAX_TOTAL {
            return Err("PACKAGE_EXPANDED_TOO_LARGE: total exceeds 512 MiB".into());
        }
        let mut hasher = Sha256::new();
        let mut data = Vec::new();
        let mut read = 0u64;
        let mut buffer = [0u8; 65536];
        loop {
            let count = file.read(&mut buffer).map_err(|e| e.to_string())?;
            if count == 0 {
                break;
            }
            read += count as u64;
            if read > MAX_FILE || read > file.size() {
                return Err("PACKAGE_ENTRY_SIZE_MISMATCH".into());
            }
            hasher.update(&buffer[..count]);
            if name == "manifest.json" {
                if read > 65536 {
                    return Err("PACKAGE_MANIFEST_TOO_LARGE".into());
                }
                data.extend_from_slice(&buffer[..count]);
            }
        }
        if read != file.size() {
            return Err("PACKAGE_ENTRY_SIZE_MISMATCH".into());
        }
        if name == "manifest.json" {
            manifest = Some(
                serde_json::from_slice::<Manifest>(&data)
                    .map_err(|e| format!("PACKAGE_MANIFEST_INVALID: {e}"))?,
            );
        }
        files.insert(name, format!("{:x}", hasher.finalize()));
    }
    let manifest = manifest.ok_or("PACKAGE_MANIFEST_MISSING")?;
    if !files.contains_key(&manifest.frontend)
        || manifest
            .worker
            .as_ref()
            .is_some_and(|entry| !files.contains_key(entry))
        || manifest
            .standalone
            .as_ref()
            .is_some_and(|entry| !files.contains_key(&entry.entry))
        || manifest.mobile.as_ref().is_some_and(|mobile| {
            mobile.supported
                && mobile.mode == MobileMode::Dedicated
                && mobile
                    .entry
                    .as_ref()
                    .is_some_and(|entry| !files.contains_key(entry))
        })
    {
        return Err("PACKAGE_ENTRY_MISSING".into());
    }
    Ok((manifest, files))
}

fn extract_archive(path: &Path, staging: &Path) -> Result<(), String> {
    let mut archive = zip::ZipArchive::new(
        File::open(path).map_err(|e| package_io("extract.open_archive", path, &e))?,
    )
    .map_err(|e| {
        format!(
            "PACKAGE_ZIP_INVALID: stage=extract.read_directory path='{}': {e}",
            path.display()
        )
    })?;
    for index in 0..archive.len() {
        let mut input = archive.by_index(index).map_err(|e| {
            format!(
                "PACKAGE_ZIP_INVALID: stage=extract.open_entry index={index} archive='{}': {e}",
                path.display()
            )
        })?;
        let output = staging.join(safe_relative(input.name())?);
        let parent = output.parent().ok_or("Invalid extraction path")?;
        fs::create_dir_all(parent).map_err(|e| package_io("extract.create_parent", parent, &e))?;
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&output)
            .map_err(|e| package_io("extract.create_file", &output, &e))?;
        let expected = input.size();
        let copied = std::io::copy(&mut input.by_ref().take(MAX_FILE + 1), &mut file)
            .map_err(|e| package_io("extract.write_file", &output, &e))?;
        if copied != expected || copied > MAX_FILE {
            return Err("PACKAGE_ENTRY_SIZE_MISMATCH".into());
        }
    }
    Ok(())
}

#[cfg(test)]
mod bundled_tests;

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn settings_and_registry_replace_preserve_existing_content_and_clean_up_on_error() {
        let root = std::env::temp_dir().join(format!("atomic-{}", uuid::Uuid::new_v4()));
        let dest = root.join("state.json");
        let value = serde_json::json!({"label": "中文", "version": 1});
        let writers: [fn(&Path, &serde_json::Value) -> Result<(), String>; 2] =
            [crate::settings::write_config, atomic_json];
        for write in writers {
            write(&dest, &serde_json::json!({})).unwrap();
            write(&dest, &value).unwrap();
            assert_eq!(fs::read(&dest).unwrap(), serde_json::to_vec_pretty(&value).unwrap());
            fs::remove_file(&dest).unwrap();
            fs::create_dir(&dest).unwrap();
            fs::write(dest.join("keep"), b"before").unwrap();
            assert!(write(&dest, &value).is_err());
            assert_eq!(fs::read(dest.join("keep")).unwrap(), b"before");
            assert_eq!(fs::read_dir(&root).unwrap().count(), 1);
            fs::remove_dir_all(&dest).unwrap();
        }
        fs::remove_dir(root).unwrap();
    }

    #[test]
    fn stage_b_shared_module_contract() {
        let fixture: serde_json::Value = serde_json::from_str(include_str!(
            "../../../../../../tests/fixtures/package-contract.json"
        )).unwrap();
        for case in fixture["cases"].as_array().unwrap() {
            let mut raw = fixture["manifest"].clone();
            raw.as_object_mut().unwrap().extend(case["patch"].as_object().unwrap().clone());
            let accepted = serde_json::from_value::<Manifest>(raw).is_ok_and(|m| m.validate().is_ok());
            assert_eq!(case["importable"], accepted, "{case}");
        }
        for case in fixture["versions"].as_array().unwrap() {
            let version = case["version"].as_str().unwrap();
            assert_eq!(case["accepted"], valid_version(version));
            assert_eq!(case["accepted"], super::super::scanner::semver_key(version).is_some(), "{case}");
        }
        let settings = crate::settings::Settings::default();
        let mut defaults = serde_json::to_value(settings).unwrap();
        for (field, cases) in [("theme", "themes"), ("uiStyle", "styles"), ("stageVisual", "visuals")] {
            assert!(fixture[cases].as_array().unwrap().contains(&defaults[field]));
            for value in fixture[cases].as_array().unwrap() {
                defaults[field] = value.clone();
                let parsed: crate::settings::Settings = serde_json::from_value(defaults.clone()).unwrap();
                assert_eq!(serde_json::to_value(parsed).unwrap()[field], *value);
            }
        }
    }

    #[test]
    fn stage_b_uncommitted_publication_recovers_once_and_refuses_tampering() {
        for failure in ["no-receipt", "no-registry", "modified", "invalid-receipt", "bad-original"] {
            let root = temporary();
            let data = root.join("data");
            let mut store = Store::new(data.clone(), &root).unwrap();
            let pkg = package(&root, "demo.ndpkg", "1.1.0", 1, "updated");
            let digest = sha256_file(&pkg).unwrap();
            let target = store.root.join("store/demo/1.1.0").join(&digest);
            let registry = store.root.join("registry.json");
            // Force the final registry replace to fail after the verified directory is visible.
            fs::create_dir(&registry).unwrap();
            assert!(store.import_package(&pkg, "imported", None).is_err());
            assert!(target.is_dir());
            fs::remove_dir(registry).unwrap();
            let receipt = fs::read_dir(store.root.join("imports")).unwrap().next().unwrap().unwrap().path();
            match failure {
                "no-receipt" => fs::remove_file(receipt.join("receipt.json")).unwrap(),
                "modified" => fs::write(target.join("frontend/index.html"), "edited").unwrap(),
                "invalid-receipt" => fs::write(receipt.join("receipt.json"), "{}").unwrap(),
                "bad-original" => fs::write(receipt.join("original.ndpkg"), "bad").unwrap(),
                _ => {}
            }
            let mut reopened = Store::new(data.clone(), &root).unwrap();
            if matches!(failure, "no-receipt" | "no-registry") {
                assert_eq!(reopened.state.versions.len(), 1, "{failure}");
                assert_eq!(reopened.state.imports.len(), 1);
                assert_eq!(reopened.import_package(&pkg, "imported", None).unwrap().status, "duplicate");
                assert_eq!(Store::new(data, &root).unwrap().state.versions.len(), 1);
            } else {
                assert!(reopened.state.versions.is_empty());
                assert_eq!(reopened.import_package(&pkg, "imported", None).unwrap().status, "rejected");
                assert!(target.is_dir());
            }
            assert!(reopened.state.selections.is_empty());
            fs::remove_dir_all(root).unwrap();
        }
    }

    #[test]
    fn stage_b_partial_extraction_cleanup_and_retry_preserve_the_selected_version() {
        let root = temporary();
        let data = root.join("data");
        let mut store = Store::new(data.clone(), &root).unwrap();
        let good = package(&root, "a.ndpkg", "1.0.0", 1, "good");
        let existing = store.import_package(&good, "imported", None).unwrap();
        let mut next = store.state.clone();
        next.selections.insert("demo".into(), Selection {
            version: "1.0.0".into(), digest: existing.digest.unwrap(), enabled: false,
        });
        next.data_schemas.insert("demo".into(), 1);
        store.commit(next).unwrap();
        let registry = store.root.join("registry.json");
        let original = fs::read(&registry).unwrap();
        fs::remove_file(&registry).unwrap();
        fs::create_dir(&registry).unwrap();
        let update = package(&root, "b.ndpkg", "1.1.0", 1, "updated");
        assert!(store.import_package(&update, "imported", None).is_err());
        fs::remove_dir(&registry).unwrap();
        fs::write(&registry, original).unwrap();
        // Restore the on-disk state just before the atomic publish, with partial extraction.
        let intent_path = fs::read_dir(store.root.join("pending")).unwrap().next().unwrap().unwrap().path();
        let intent: InstallIntent = serde_json::from_slice(&fs::read(&intent_path).unwrap()).unwrap();
        let partial = store.root.join("staging").join(&intent.receipt.id);
        let unrelated = store.root.join("staging/keep.tmp");
        fs::write(&unrelated, "unrelated").unwrap();
        fs::remove_file(store.root.join("imports").join(&intent.receipt.id).join("receipt.json")).unwrap();
        fs::rename(store.root.join(intent.target), &partial).unwrap();
        fs::write(partial.join("frontend/index.html"), "partial").unwrap();
        let mut recovered = Store::new(data, &root).unwrap();
        assert!(!partial.exists());
        assert!(!intent_path.exists());
        assert!(unrelated.exists());
        assert_eq!(recovered.state.versions.len(), 1);
        assert_eq!(recovered.import_package(&update, "imported", None).unwrap().status, "installed");
        assert_eq!(recovered.state.versions.len(), 2);
        assert_eq!(recovered.state.selections["demo"].version, "1.0.0");
        assert!(!recovered.state.selections["demo"].enabled);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn stage_b_unknown_directory_preserved_without_staging_leaks() {
        let root = temporary();
        let mut store = Store::new(root.join("data"), &root).unwrap();
        let pkg = package(&root, "demo.ndpkg", "1.0.0", 1, "ok");
        let target = store.root.join("store/demo/1.0.0").join(sha256_file(&pkg).unwrap());
        fs::create_dir_all(&target).unwrap();
        let marker = target.join("keep");
        fs::write(&marker, "user file").unwrap();
        let receipt = store.import_package(&pkg, "imported", None).unwrap();
        assert_eq!(receipt.status, "rejected");
        assert!(!store.root.join("staging").join(receipt.id).exists());
        let changed = package(&root, "changed.ndpkg", "1.0.0", 1, "different digest");
        assert_eq!(store.import_package(&changed, "imported", None).unwrap().status, "rejected");
        assert!(store.state.versions.is_empty());
        assert_eq!(fs::read_to_string(marker).unwrap(), "user file");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn standalone_entry_is_a_bounded_package_executable() {
        let valid = StandaloneEntry { entry: "worker/module-worker.exe".into(), args: vec!["--standalone".into()] };
        valid.validate().unwrap();
        for entry in ["../outside.exe", "worker/../outside.exe", "C:/outside.exe", "worker/start.cmd", "worker/start.exe:stream"] {
            assert!(StandaloneEntry { entry: entry.into(), args: vec![] }.validate().is_err());
        }
        for args in [vec!["bad\0argument".into()], vec!["bad\nargument".into()], vec!["x".repeat(2049)], vec!["x".into(); 17]] {
            assert!(StandaloneEntry { entry: valid.entry.clone(), args }.validate().is_err());
        }
    }
    #[test]
    fn web_apps_require_explicit_api_two_and_worker_without_changing_legacy_manifests() {
        let base = serde_json::json!({"schemaVersion":1,"id":"demo","label":"Demo","version":"1.0.0","hostApi":1,"target":"windows-x64","frontend":"frontend/index.html","worker":null,"methods":[],"dataSchema":1,"source":{"commit":null,"dirty":true}});
        let legacy: Manifest = serde_json::from_value(base.clone()).unwrap();
        legacy.validate().unwrap();
        assert!(!legacy.web_app);
        assert!(serde_json::to_value(legacy)
            .unwrap()
            .get("webApp")
            .is_none());
        let mut web = base.clone();
        web["webApp"] = serde_json::json!(true);
        assert!(serde_json::from_value::<Manifest>(web.clone())
            .unwrap()
            .validate()
            .is_err());
        web["hostApi"] = serde_json::json!(2);
        assert!(serde_json::from_value::<Manifest>(web.clone())
            .unwrap()
            .validate()
            .is_err());
        web["worker"] = serde_json::json!("worker/module-worker.exe");
        serde_json::from_value::<Manifest>(web.clone())
            .unwrap()
            .validate()
            .unwrap();
        web["webApp"] = serde_json::json!(false);
        assert!(serde_json::from_value::<Manifest>(web.clone())
            .unwrap()
            .validate()
            .is_err());
        web["webApp"] = serde_json::json!(true);
        web["methods"] = serde_json::json!(["module.webapp"]);
        assert!(serde_json::from_value::<Manifest>(web)
            .unwrap()
            .validate()
            .is_err());
    }
    fn temporary() -> PathBuf {
        let root =
            std::env::temp_dir().join(format!("opendesk-module-test-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&root).unwrap();
        root
    }
    fn package(root: &Path, filename: &str, version: &str, schema: u32, content: &str) -> PathBuf {
        let path = root.join(filename);
        let mut zip = zip::ZipWriter::new(File::create(&path).unwrap());
        let manifest = serde_json::json!({"schemaVersion":1,"id":"demo","label":"Demo","version":version,"hostApi":1,"target":"windows-x64","frontend":"frontend/index.html","worker":null,"methods":[],"dataSchema":schema,"source":{"commit":null,"dirty":true}});
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("manifest.json", options).unwrap();
        zip.write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
            .unwrap();
        zip.start_file("frontend/index.html", options).unwrap();
        zip.write_all(content.as_bytes()).unwrap();
        zip.finish().unwrap();
        path
    }
    #[test]
    fn invalid_import_retains_original_and_conflicts_do_not_change_selection() {
        let root = temporary();
        let mut store = Store::new(root.join("data"), &root.join("none")).unwrap();
        let bad = root.join("bad.ndpkg");
        fs::write(&bad, b"not a zip").unwrap();
        let rejected = store.import_package(&bad, "imported", None).unwrap();
        assert_eq!(rejected.status, "rejected");
        assert_eq!(fs::read(rejected.stored_path).unwrap(), b"not a zip");
        let first = package(&root, "first.ndpkg", "1.0.3", 1, "first");
        let imported = store.import_package(&first, "imported", None).unwrap();
        assert_eq!(imported.status, "installed");
        assert_eq!(
            store
                .import_package(&first, "imported", None)
                .unwrap()
                .status,
            "duplicate"
        );
        let conflicting = package(&root, "conflict.ndpkg", "1.0.3", 1, "changed");
        let rejected = store
            .import_package(&conflicting, "imported", None)
            .unwrap();
        assert!(rejected.error.unwrap().contains("VERSION_CONFLICT"));
        assert_eq!(store.state.versions.len(), 1);
        let mut state = store.state.clone();
        state.selections.insert(
            "demo".into(),
            Selection {
                version: "1.0.3".into(),
                digest: imported.digest.unwrap(),
                enabled: false,
            },
        );
        state.data_schemas.insert("demo".into(), 1);
        store.commit(state).unwrap();
        let reopened = Store::new(root.join("data"), &root.join("none")).unwrap();
        assert!(!reopened.state.selections["demo"].enabled);
        let incompatible = package(&root, "schema.ndpkg", "1.0.4", 2, "new");
        let imported = store
            .import_package(&incompatible, "imported", None)
            .unwrap();
        let item = store
            .lookup("demo", "1.0.4", &imported.digest.unwrap())
            .unwrap();
        assert!(store.check_schema(&item).is_err());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn unsafe_paths_and_bad_config_are_rejected() {
        for path in [
            "../x", "/x", "a\\b", "a:b", "a/../b", "a//b", "CON.txt", "a/LPT1", "tail.", "tail ",
            "a?b",
        ] {
            assert!(safe_relative(path).is_err(), "{path}");
        }
        let root = temporary();
        fs::create_dir_all(root.join("data/module-packages")).unwrap();
        let path = root.join("data/module-packages/registry.json");
        fs::write(&path, b"bad config").unwrap();
        assert!(Store::new(root.join("data"), &root.join("none")).is_err());
        assert_eq!(fs::read(path).unwrap(), b"bad config");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn hostile_archives_are_rejected_before_extraction() {
        let root = temporary();
        let mut store = Store::new(root.join("data"), &root.join("none")).unwrap();
        for (label, names) in [
            ("traversal", vec!["../escape"]),
            ("collision", vec!["frontend/a.js", "frontend/A.js"]),
            ("reserved", vec!["frontend/CON.txt"]),
            ("overlap", vec!["frontend", "frontend/a.js"]),
        ] {
            let path = root.join(format!("{label}.ndpkg"));
            let mut archive = zip::ZipWriter::new(File::create(&path).unwrap());
            for name in names {
                archive
                    .start_file(name, zip::write::SimpleFileOptions::default())
                    .unwrap();
                archive.write_all(b"payload").unwrap();
            }
            archive.finish().unwrap();
            let receipt = store.import_package(&path, "imported", None).unwrap();
            assert_eq!(receipt.status, "rejected", "{label}");
            assert!(Path::new(&receipt.stored_path).is_file());
        }
        let oversized = package(&root, "oversized-entry.ndpkg", "1.0.3", 1, "hello");
        let mut bytes = fs::read(&oversized).unwrap();
        let position = bytes
            .windows(4)
            .position(|value| value == b"PK\x01\x02")
            .unwrap();
        bytes[position + 24..position + 28].copy_from_slice(&((MAX_FILE + 1) as u32).to_le_bytes());
        fs::write(&oversized, bytes).unwrap();
        let rejected = store.import_package(&oversized, "imported", None).unwrap();
        assert_eq!(rejected.status, "rejected");
        assert!(rejected.error.unwrap().contains("TOO_LARGE"));
        assert!(store.state.versions.is_empty());
        assert!(!root.join("escape").exists());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn bundled_updates_preserve_user_pin_and_disabled_state() {
        let root = temporary();
        let bundled = root.join("bundled");
        fs::create_dir_all(&bundled).unwrap();
        let initial = package(&bundled, "demo-1.0.3.ndpkg", "1.0.3", 1, "first");
        let write_catalog = |version: &str, path: &Path| {
            atomic_json(&bundled.join("app-manifest.json"), &serde_json::json!({"schemaVersion":1,"hostVersion":env!("CARGO_PKG_VERSION"),"modules":[{"id":"demo","version":version,"file":format!("demo-{version}.ndpkg"),"sha256":sha256_file(path).unwrap(),"defaultEnabled":true}]})).unwrap();
        };
        write_catalog("1.0.3", &initial);
        let mut store = Store::with_bundles(root.join("data"), &bundled, &["demo".into()], None).unwrap();
        assert!(store.state.selections["demo"].enabled);
        let custom = package(&root, "custom.ndpkg", "1.0.4", 1, "custom");
        let receipt = store.import_package(&custom, "imported", None).unwrap();
        let mut next = store.state.clone();
        next.selections.insert(
            "demo".into(),
            Selection {
                version: "1.0.4".into(),
                digest: receipt.digest.unwrap(),
                enabled: false,
            },
        );
        store.commit(next).unwrap();
        let updated = package(&bundled, "demo-1.0.5.ndpkg", "1.0.5", 1, "updated");
        write_catalog("1.0.5", &updated);
        let reopened = Store::with_bundles(root.join("data"), &bundled, &["demo".into()], None).unwrap();
        assert_eq!(reopened.state.selections["demo"].version, "1.0.4");
        assert!(!reopened.state.selections["demo"].enabled);
        assert_eq!(reopened.state.versions.len(), 3);
        fs::remove_dir_all(root).unwrap();
    }
    #[cfg(windows)]
    #[test]
    fn publishing_survives_a_transient_directory_lock_without_reextraction() {
        use std::os::windows::fs::OpenOptionsExt;
        use windows_sys::Win32::Storage::FileSystem::{
            FILE_FLAG_BACKUP_SEMANTICS, FILE_SHARE_READ, FILE_SHARE_WRITE,
        };
        let root = temporary();
        let staging = root.join("staging/import");
        let target = root.join("store/demo/test");
        fs::create_dir_all(&staging).unwrap();
        fs::create_dir_all(target.parent().unwrap()).unwrap();
        fs::write(staging.join("entry"), b"original").unwrap();
        let guard = fs::OpenOptions::new()
            .read(true)
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
            .custom_flags(FILE_FLAG_BACKUP_SEMANTICS)
            .open(&staging).unwrap();
        assert!(fs::rename(&staging, &target).is_err());
        let locker = std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(2300));
            drop(guard);
        });
        let result = publish_staging(&root, &staging, &target);
        locker.join().unwrap();
        result.unwrap();
        assert_eq!(fs::read(target.join("entry")).unwrap(), b"original");
        assert!(!staging.exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn concurrent_publication_between_check_and_rename_keeps_both_directories() {
        let root = temporary();
        let staging = root.join("ours");
        let target = root.join("destination");
        fs::create_dir_all(&staging).unwrap();
        fs::write(staging.join("entry"), b"ours").unwrap();
        let result = publish_directory_using(&staging, &target, |_, to| {
            // Another host wins after the preflight check and before the rename.
            fs::create_dir(to).unwrap();
            fs::write(to.join("entry"), b"theirs").unwrap();
            Err(std::io::ErrorKind::AlreadyExists.into())
        });
        assert!(matches!(result, Ok(Publication::Existing)));
        assert_eq!(fs::read(staging.join("entry")).unwrap(), b"ours");
        assert_eq!(fs::read(target.join("entry")).unwrap(), b"theirs");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn publishing_never_overwrites_existing_destination() {
        let root = temporary();
        let staging = root.join("staging/owned-import");
        let destination = root.join("store/demo/1.0.0/existing-digest");
        fs::create_dir_all(&staging).unwrap();
        fs::create_dir_all(&destination).unwrap();
        fs::write(staging.join("candidate.txt"), b"candidate").unwrap();
        fs::write(destination.join("existing.txt"), b"preserve").unwrap();
        let error = publish_staging(&root, &staging, &destination).unwrap_err();
        assert!(error.contains("PACKAGE_STORE_CONFLICT"));
        assert_eq!(
            fs::read(staging.join("candidate.txt")).unwrap(),
            b"candidate"
        );
        assert_eq!(
            fs::read(destination.join("existing.txt")).unwrap(),
            b"preserve"
        );
        let available = root.join("store/demo/1.0.0/new-digest");
        publish_staging(&root, &staging, &available).unwrap();
        assert!(!staging.exists());
        assert_eq!(
            fs::read(available.join("candidate.txt")).unwrap(),
            b"candidate"
        );
        fs::remove_dir_all(root).unwrap();
    }
}
