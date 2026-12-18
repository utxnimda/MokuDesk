//! Independently versioned module packages with local scanning and opt-out static catalog updates.
mod activation;
pub mod catalog;
mod companion;
mod remote;
mod rollback;
mod runtime;
mod scanner;
mod standalone;
mod static_server;
mod store;
mod tools;
#[cfg(test)]
mod tests;

pub use store::{valid_id, MobileMode};
pub use tools::{PreparedModuleOpen, PreparedToolCall, ToolIdentity};

#[derive(Clone, Debug, serde::Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct SwitchTarget {
    pub id: String,
    pub version: String,
    pub digest: String,
    #[serde(default)]
    pub enable: bool,
}

use crate::diagnostics::Diagnostics;
use runtime::Session;
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering},
        Arc, Mutex,
    },
};
use store::{Installed, Selection, Store};

#[derive(Default)]
struct Slot {
    session: Option<Session>,
    // Failed, uncommitted candidates still own live HTTP work. Never drop them
    // until their control channel confirms a safe shutdown.
    retained: Vec<Session>,
    error: Option<String>,
    last_error: Option<String>,
    awaiting_ui: bool,
    // A background provider borrows the same worker, but is not a ready UI.
    companion_lease: bool,
    remote_leases: BTreeMap<String, std::time::Instant>,
    background_only: bool,
}
impl Slot {
    fn prune_remote_leases(&mut self) {
        let now = std::time::Instant::now();
        self.remote_leases
            .retain(|_, seen| now.saturating_duration_since(*seen) < remote::REMOTE_LEASE_TTL);
    }
    fn has_live_remote_lease(&mut self) -> bool {
        self.prune_remote_leases();
        !self.remote_leases.is_empty()
    }
    async fn finish_retained(&mut self) -> Result<(), String> {
        while let Some(session) = self.retained.last_mut() {
            if let Err(error) = session.stop_worker().await {
                self.error = Some(error.clone());
                return Err(error);
            }
            self.retained.pop();
        }
        Ok(())
    }
    async fn discard_candidate(&mut self, candidate: Session) -> Result<(), String> {
        self.retained.push(candidate);
        self.finish_retained().await
    }
    async fn initialize_candidate(&mut self, candidate: Session) -> Result<Session, String> {
        self.retained.push(candidate);
        if let Err(error) = self
            .retained
            .last_mut()
            .ok_or("MODULE_SESSION_STALE")?
            .initialize_web_app()
            .await
        {
            self.error = Some(error.clone());
            return Err(error);
        }
        self.retained.pop().ok_or("MODULE_SESSION_STALE".into())
    }
    async fn stop_candidate(&mut self, candidate: Session) -> Result<Session, String> {
        self.retained.push(candidate);
        if let Err(error) = self
            .retained
            .last_mut()
            .ok_or("MODULE_SESSION_STALE")?
            .stop_worker()
            .await
        {
            self.error = Some(error.clone());
            return Err(error);
        }
        self.retained.pop().ok_or("MODULE_SESSION_STALE".into())
    }
}
#[derive(Default)]
struct Cell {
    slot: tokio::sync::Mutex<Slot>,
    transition: AtomicBool,
    active_tool_reads: AtomicUsize,
    tool_dispatch: tokio::sync::RwLock<()>,
    ui_revision: AtomicU64,
}
struct Transition(Arc<Cell>);
impl Transition {
    fn begin(cell: &Arc<Cell>) -> Result<Self, String> {
        if cell.transition.swap(true, Ordering::SeqCst) {
            return Err("MODULE_BUSY: another lifecycle operation is in progress".into());
        }
        if cell.active_tool_reads.load(Ordering::SeqCst) != 0 {
            cell.transition.store(false, Ordering::SeqCst);
            return Err(
                "MODULE_BUSY: an admitted plugin tool read is still finishing; retry shortly"
                    .into(),
            );
        }
        Ok(Self(cell.clone()))
    }
}
impl Drop for Transition {
    fn drop(&mut self) {
        self.0.transition.store(false, Ordering::SeqCst);
    }
}

/// A short caller-side admission, not a general headless-runtime lease. The
/// paired SeqCst checks ensure lifecycle and read admission cannot both win.
struct ToolReadAdmission(Arc<Cell>);
impl ToolReadAdmission {
    fn begin(cell: &Arc<Cell>, stopping: &AtomicBool) -> Result<Self, String> {
        if stopping.load(Ordering::SeqCst) || cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        cell.active_tool_reads.fetch_add(1, Ordering::SeqCst);
        let admission = Self(cell.clone());
        if stopping.load(Ordering::SeqCst) || cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        Ok(admission)
    }
}
impl Drop for ToolReadAdmission {
    fn drop(&mut self) {
        self.0.active_tool_reads.fetch_sub(1, Ordering::SeqCst);
    }
}

/// A dropped/failed shutdown attempt remains retryable. Only the owner that
/// acquired `stopping` creates this guard, so a concurrent rejected request
/// cannot clear another attempt's state.
struct ShutdownAttempt<'a> {
    stopping: &'a AtomicBool,
    complete: &'a AtomicBool,
}
impl Drop for ShutdownAttempt<'_> {
    fn drop(&mut self) {
        if !self.complete.load(Ordering::SeqCst) {
            self.stopping.store(false, Ordering::SeqCst);
        }
    }
}

pub struct ModuleManager {
    ai_config: PathBuf,
    store: Arc<Mutex<Store>>,
    catalog_mgr: catalog::CatalogManager,
    scan_cache: Mutex<HashMap<String, scanner::ScannedCandidate>>,
    cells: Mutex<HashMap<String, Arc<Cell>>>,
    tokens: Mutex<HashMap<String, (String, String)>>,
    tool_grants: Mutex<HashMap<String, tools::ToolGrantSet>>,
    diagnostics: Arc<Diagnostics>,
    stopping: AtomicBool,
    shutdown_complete: AtomicBool,
}

impl ModuleManager {
    pub fn new(
        data_root: PathBuf,
        bundled_root: PathBuf,
        diagnostics: Arc<Diagnostics>,
    ) -> Result<Self, String> {
        let ai_config = crate::worker::ai_config_dir(&data_root);
        let catalog_mgr = catalog::CatalogManager::new(data_root.clone());
        let store = Store::new(data_root, &bundled_root)?;
        Ok(Self {
            ai_config,
            store: Arc::new(Mutex::new(store)),
            catalog_mgr,
            scan_cache: Mutex::new(HashMap::new()),
            cells: Mutex::new(HashMap::new()),
            tokens: Mutex::new(HashMap::new()),
            tool_grants: Mutex::new(HashMap::new()),
            diagnostics,
            stopping: AtomicBool::new(false),
            shutdown_complete: AtomicBool::new(false),
        })
    }
    fn cell(&self, id: &str) -> Result<Arc<Cell>, String> {
        if !store::valid_id(id) {
            return Err("MODULE_ID_INVALID".into());
        }
        let mut cells = self.cells.lock().map_err(|_| "MODULE_LOCK_UNAVAILABLE")?;
        Ok(cells.entry(id.into()).or_default().clone())
    }
    fn ensure_running(&self) -> Result<(), String> {
        if self.stopping.load(Ordering::SeqCst) {
            Err("MODULE_HOST_STOPPING".into())
        } else {
            Ok(())
        }
    }
    fn insert_token(&self, session: &Session) -> Result<(), String> {
        let mut tokens = self.tokens.lock().map_err(|_| "MODULE_LOCK_UNAVAILABLE")?;
        tokens.retain(|_, (id, _)| id != &session.installed.manifest.id);
        tokens.insert(
            session.token.clone(),
            (
                session.installed.manifest.id.clone(),
                session.generation.clone(),
            ),
        );
        Ok(())
    }
    fn revoke(&self, session: &Session) {
        if let Ok(mut grants) = self.tool_grants.lock() {
            grants.remove(&session.token);
        }
        if let Ok(mut tokens) = self.tokens.lock() {
            tokens.remove(&session.token);
        }
    }
    fn prepare(
        &self,
        id: &str,
        version: &str,
        digest: &str,
    ) -> Result<(Installed, PathBuf, PathBuf, Option<Selection>), String> {
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let installed = store.lookup(id, version, digest)?;
        store.check_schema(&installed)?;
        store.verify_files(&installed)?;
        Ok((
            installed.clone(),
            store.path(&installed),
            store.module_data(id),
            store.state.selections.get(id).cloned(),
        ))
    }
    pub async fn catalog(&self) -> Result<Value, String> {
        let state = self
            .store
            .lock()
            .map_err(|_| "MODULE_STORE_UNAVAILABLE")?
            .state
            .clone();
        let cells = self
            .cells
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .clone();
        let mut grouped: BTreeMap<String, Vec<Installed>> = BTreeMap::new();
        for version in state.versions {
            grouped
                .entry(version.manifest.id.clone())
                .or_default()
                .push(version);
        }
        let mut modules = Vec::new();
        for (id, versions) in grouped {
            let selection = state.selections.get(&id);
            let enabled = selection.is_some_and(|selected| selected.enabled);
            let label = selection
                .and_then(|selected| versions.iter().find(|item| item.digest == selected.digest))
                .unwrap_or(&versions[0])
                .manifest
                .label
                .clone();
            let mut runtime_state = if selection.is_none() {
                "unselected"
            } else if enabled {
                "stopped"
            } else {
                "disabled"
            };
            let mut error = None;
            let mut last_error = None;
            let mut ui_revision = 0;
            if let Some(cell) = cells.get(&id) {
                ui_revision = cell.ui_revision.load(Ordering::SeqCst);
                if cell.transition.load(Ordering::SeqCst) {
                    runtime_state = "switching";
                } else if let Ok(mut slot) = cell.slot.try_lock() {
                    last_error = slot.last_error.clone();
                    if let Some(session) = slot.session.as_mut() {
                        session.check_health();
                        ui_revision = session.ui_revision;
                        cell.ui_revision.store(ui_revision, Ordering::SeqCst);
                        self.insert_token(session)?;
                    }
                    error = slot.error.clone().or_else(|| {
                        slot.session
                            .as_ref()
                            .and_then(|session| session.error.clone())
                    });
                    if error.is_some() {
                        runtime_state = "failed";
                    } else if slot.session.is_some() {
                        runtime_state = if slot.awaiting_ui && !slot.background_only {
                            "loading"
                        } else {
                            "running"
                        };
                    }
                } else if enabled {
                    runtime_state = "busy";
                }
            }
            let version_entries = versions.iter().map(|item| {
                let schema_error = state.data_schemas.get(&id)
                    .filter(|schema| **schema != item.manifest.data_schema)
                    .map(|schema| format!("MODULE_DATA_SCHEMA_INCOMPATIBLE: package requires dataSchema={}; existing module data uses dataSchema={schema}. This host requires identical schemas and does not migrate data.", item.manifest.data_schema));
                json!({"version":item.manifest.version,"digest":item.digest,"webApp":item.manifest.web_app,"mobile":item.manifest.mobile,"source":item.source,"originSourceId":item.origin_source_id,"sourceCommit":item.manifest.source.commit,"sourceDirty":item.manifest.source.dirty,"sourceRepository":item.manifest.source.repository,"compatible":schema_error.is_none(),"error":schema_error})
            }).collect::<Vec<_>>();
            modules.push(json!({"id":id,"label":label,"enabled":enabled,"selectedVersion":selection.map(|s| &s.version),"selectedDigest":selection.map(|s| &s.digest),"uiRevision":ui_revision,"state":runtime_state,"error":error,"lastError":last_error,"versions":version_entries}));
        }
        Ok(json!({"hostApi":store::HOST_API,"modules":modules,"imports":state.imports}))
    }
    pub async fn import_package(&self, path: &Path) -> Result<Value, String> {
        self.ensure_running()?;
        let path = path.to_owned();
        let store = self.store.clone();
        let receipt = tauri::async_runtime::spawn_blocking(move || {
            store
                .lock()
                .map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())?
                .import_package(&path, "imported", None)
        })
        .await
        .map_err(|e| e.to_string())??;
        self.diagnostics.record(
            if receipt.status == "rejected" {
                "warn"
            } else {
                "info"
            },
            "module.import",
            &format!("receiptId={} status={}", receipt.id, receipt.status),
        );
        self.catalog().await
    }
    pub async fn scan_updates(
        &self,
        exe_dir: Option<PathBuf>,
        custom_dirs: Vec<String>,
    ) -> Result<Value, String> {
        self.ensure_running()?;
        let store = self.store.clone();
        let (report, cache) = tauri::async_runtime::spawn_blocking(move || {
            let guard = store
                .lock()
                .map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())?;
            Ok::<_, String>(scanner::scan_updates(
                &guard,
                exe_dir.as_deref(),
                &custom_dirs,
            ))
        })
        .await
        .map_err(|e| e.to_string())??;
        {
            let mut slot = self
                .scan_cache
                .lock()
                .map_err(|_| "MODULE_SCAN_LOCK_UNAVAILABLE")?;
            *slot = cache;
        }
        self.diagnostics.record(
            "info",
            "module.scan_updates",
            &format!(
                "dirs={} installCandidates={} switchCandidates={}",
                report.directories.len(),
                report.install_candidates.len(),
                report.switch_candidates.len()
            ),
        );
        serde_json::to_value(report).map_err(|e| e.to_string())
    }
    pub async fn catalog_check_updates(
        &self,
        load: impl FnOnce() -> Result<crate::settings::PackageUpdateSettings, String>,
        host_version: &str,
        force: bool,
    ) -> Result<Value, String> {
        self.ensure_running()?;
        let report = self
            .catalog_mgr
            .check_updates(&self.store, load, host_version, force)
            .await?;
        self.diagnostics.record(
            "info",
            "catalog.check_updates",
            &format!(
                "force={force} fromCache={} sources={} moduleUpdates={} appUpdate={}",
                report.from_cache,
                report.sources.len(),
                report.available_updates.len(),
                report.app_update.as_ref().is_some_and(|a| a.has_update)
            ),
        );
        serde_json::to_value(report).map_err(|e| e.to_string())
    }
    pub async fn catalog_probe_source(&self, raw_url: &str) -> Result<Value, String> {
        self.ensure_running()?;
        let res = self.catalog_mgr.probe_source(raw_url).await?;
        serde_json::to_value(res).map_err(|e| e.to_string())
    }
    pub fn edit_catalog_settings(
        &self,
        save: impl FnOnce() -> Result<crate::settings::Settings, String>,
    ) -> Result<crate::settings::Settings, String> {
        self.catalog_mgr.edit_settings(save)
    }
    pub fn catalog_cancel_download(&self, download_id: &str) -> bool {
        self.catalog_mgr.cancel_download(download_id)
    }
    pub async fn catalog_download_module<F>(
        &self,
        download_id: String,
        source_id: &str,
        module_id: &str,
        version: &str,
        allow_source_override: bool,
        on_progress: F,
    ) -> Result<Value, String>
    where
        F: FnMut(catalog::DownloadProgressEvent),
    {
        self.ensure_running()?;
        let receipt = self
            .catalog_mgr
            .download_module(
                download_id,
                source_id,
                module_id,
                version,
                allow_source_override,
                &self.store,
                on_progress,
            )
            .await?;
        self.diagnostics.record(
            "info",
            "catalog.download_module",
            &format!(
                "sourceId={source_id} moduleId={module_id} version={version} status={}",
                receipt.status
            ),
        );
        let catalog = self.catalog().await?;
        Ok(json!({ "catalog": catalog, "receipt": receipt }))
    }
    pub async fn catalog_download_app_asset<F>(
        &self,
        download_id: String,
        version: &str,
        asset_kind: &str,
        on_progress: F,
    ) -> Result<Value, String>
    where
        F: FnMut(catalog::DownloadProgressEvent),
    {
        self.ensure_running()?;
        let res = self
            .catalog_mgr
            .download_app_asset(download_id, version, asset_kind, on_progress)
            .await?;
        self.diagnostics.record(
            "info",
            "catalog.download_app_asset",
            &format!("version={version} kind={asset_kind} bytes={}", res.bytes),
        );
        serde_json::to_value(res).map_err(|e| e.to_string())
    }
    pub fn catalog_verify_revealable_app_asset(&self, path: &str) -> Result<PathBuf, String> {
        self.catalog_mgr.verify_revealable_app_asset(path)
    }
    pub async fn install_candidates(&self, candidate_ids: Vec<String>) -> Result<Value, String> {
        self.ensure_running()?;
        if candidate_ids.is_empty() || candidate_ids.len() > 64 {
            return Err("PACKAGE_INSTALL_LIST_INVALID: expected 1 to 64 candidate IDs".into());
        }
        let mut unique_ids = Vec::new();
        let mut seen = std::collections::HashSet::new();
        for id in candidate_ids {
            if seen.insert(id.clone()) {
                unique_ids.push(id);
            }
        }
        let selected: Vec<(String, Option<scanner::ScannedCandidate>)> = {
            let mut cache = self
                .scan_cache
                .lock()
                .map_err(|_| "MODULE_SCAN_LOCK_UNAVAILABLE")?;
            unique_ids
                .into_iter()
                .map(|id| {
                    let item = cache.remove(&id);
                    (id, item)
                })
                .collect()
        };
        let store = self.store.clone();
        let results = tauri::async_runtime::spawn_blocking(move || {
            let mut outcomes = Vec::new();
            for (candidate_id, item) in selected {
                let Some(candidate) = item else {
                    outcomes.push(json!({
                        "candidateId": candidate_id,
                        "moduleId": null,
                        "label": null,
                        "version": null,
                        "digest": null,
                        "status": "rejected",
                        "error": "扫描项已过期，请重新扫描目录。"
                    }));
                    continue;
                };
                if !candidate.compatible {
                    outcomes.push(json!({
                        "candidateId": candidate_id,
                        "moduleId": candidate.module_id,
                        "label": candidate.label,
                        "version": candidate.version,
                        "digest": candidate.digest,
                        "status": "rejected",
                        "error": candidate.error.unwrap_or_else(|| "包体与当前环境不兼容。".into())
                    }));
                    continue;
                }
                let import_res = store
                    .lock()
                    .map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())
                    .and_then(|mut guard| {
                        guard.import_package(
                            &candidate.path,
                            "imported",
                            Some(&candidate.digest),
                        )
                    });
                match import_res {
                    Ok(receipt) => outcomes.push(json!({
                        "candidateId": candidate_id,
                        "moduleId": receipt.module_id.unwrap_or(candidate.module_id),
                        "label": candidate.label,
                        "version": receipt.version.unwrap_or(candidate.version),
                        "digest": receipt.digest.unwrap_or(candidate.digest),
                        "status": receipt.status,
                        "error": receipt.error
                    })),
                    Err(error) => outcomes.push(json!({
                        "candidateId": candidate_id,
                        "moduleId": candidate.module_id,
                        "label": candidate.label,
                        "version": candidate.version,
                        "digest": candidate.digest,
                        "status": "rejected",
                        "error": error
                    })),
                }
            }
            outcomes
        })
        .await
        .map_err(|e| e.to_string())?;
        self.diagnostics.record(
            "info",
            "module.install_candidates",
            &format!("count={}", results.len()),
        );
        let catalog = self.catalog().await?;
        Ok(json!({ "catalog": catalog, "results": results }))
    }
    pub async fn switch_versions(&self, targets: Vec<SwitchTarget>) -> Result<Value, String> {
        self.ensure_running()?;
        if targets.is_empty() || targets.len() > 64 {
            return Err("MODULE_SWITCH_LIST_INVALID: expected 1 to 64 switch targets".into());
        }
        let mut results = Vec::new();
        for target in targets {
            let outcome = match self
                .select(&target.id, &target.version, &target.digest)
                .await
            {
                Ok(_) => {
                    if target.enable {
                        self.set_enabled(&target.id, true).await.map(|_| ())
                    } else {
                        Ok(())
                    }
                }
                Err(error) => Err(error),
            };
            match outcome {
                Ok(()) => results.push(json!({
                    "id": target.id,
                    "version": target.version,
                    "digest": target.digest,
                    "ok": true,
                    "error": null
                })),
                Err(error) => results.push(json!({
                    "id": target.id,
                    "version": target.version,
                    "digest": target.digest,
                    "ok": false,
                    "error": error
                })),
            }
        }
        let catalog = self.catalog().await?;
        Ok(json!({ "catalog": catalog, "results": results }))
    }

    /// Borrow an already active instance without opening it, restoring a worker,
    /// or changing UI readiness/rollback state. Auxiliary views use this path.
    pub async fn describe_existing(&self, token: &str) -> Result<Value, String> {
        self.ensure_running()?;
        let (id, generation) = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned()
            .ok_or("MODULE_SESSION_STALE")?;
        let cell = self.cell(&id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let session = slot.session.as_ref().ok_or("MODULE_SESSION_STALE")?;
        if session.token != token || session.generation != generation {
            return Err("MODULE_SESSION_STALE".into());
        }
        if slot.awaiting_ui {
            return Err("MODULE_NOT_READY".into());
        }
        Ok(session.describe())
    }
    pub async fn call(&self, token: &str, method: &str, params: Value) -> Result<Value, String> {
        if companion::reserved(method) {
            return Err("MODULE_METHOD_NOT_ALLOWED".into());
        }
        self.ensure_running()?;
        let (id, generation) = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned()
            .ok_or("MODULE_SESSION_STALE")?;
        let cell = self.cell(&id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let mut slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let session = slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?;
        if session.token != token || session.generation != generation {
            return Err("MODULE_SESSION_STALE".into());
        }
        if method == "module.standalone.open" {
            if slot.awaiting_ui {
                return Err("MODULE_NOT_READY".into());
            }
            let session = slot.session.as_ref().ok_or("MODULE_SESSION_STALE")?;
            self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?
                .verify_files(&session.installed)?;
        }
        slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?.call(method, params).await
    }

    /// Resolve the isolated data directory owned by an active, verified module session token.
    pub fn module_data_dir_for_token(&self, token: &str) -> Result<PathBuf, String> {
        self.ensure_running()?;
        let (id, _) = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned()
            .ok_or("MODULE_SESSION_STALE")?;
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        Ok(store.module_data(&id))
    }
    pub async fn shutdown(&self) -> Result<(), String> {
        if self.shutdown_complete.load(Ordering::SeqCst) {
            return Ok(());
        }
        if self.stopping.swap(true, Ordering::SeqCst) {
            // The previous attempt may have finished between the first read and
            // swap. A genuinely active attempt is not a successful shutdown.
            if self.shutdown_complete.load(Ordering::SeqCst) {
                return Ok(());
            }
            return Err("MODULE_HOST_STOPPING".into());
        }
        let _attempt = ShutdownAttempt {
            stopping: &self.stopping,
            complete: &self.shutdown_complete,
        };
        let cells = match self.cells.lock() {
            Ok(cells) => cells.values().cloned().collect::<Vec<_>>(),
            Err(_) => {
                return Err("MODULE_LOCK_UNAVAILABLE".into());
            }
        };
        // Preflight every cell before stopping any worker. A short tool read or
        // an existing lifecycle operation must not cause a partial shutdown.
        let mut transitions = Vec::new();
        for cell in &cells {
            match Transition::begin(cell) {
                Ok(transition) => transitions.push(transition),
                Err(error) => {
                    drop(transitions);
                    return Err(error);
                }
            }
        }
        let result = async {
            for cell in &cells {
                let mut slot = cell.slot.lock().await;
                slot.finish_retained().await?;
                if let Some(session) = slot.session.as_mut() {
                    if let Err(error) = session.stop_worker().await {
                        self.diagnostics
                            .record("error", "module.shutdown_failed", &error);
                        slot.error = Some(error.clone());
                        return Err(error);
                    }
                }
                if let Some(session) = slot.session.take() {
                    self.revoke(&session);
                    cell.ui_revision.fetch_add(1, Ordering::SeqCst);
                }
                slot.remote_leases.clear();
            }
            Ok(())
        }
        .await;
        drop(transitions);
        if result.is_ok() {
            self.shutdown_complete.store(true, Ordering::SeqCst);
        }
        result
    }
}
