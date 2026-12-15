//! Independently versioned module packages with local scanning and opt-out static catalog updates.
pub mod catalog;
mod tools;
mod companion;
pub use tools::{PreparedModuleOpen, PreparedToolCall, ToolIdentity};
mod runtime;
mod scanner;
mod standalone;
mod static_server;
mod store;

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
    background_only: bool,
    ui_fallback: Option<Selection>,
}
impl Slot {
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
    tool_grants: Mutex<HashMap<String, Vec<tools::ToolGrant>>>,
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
                json!({"version":item.manifest.version,"digest":item.digest,"webApp":item.manifest.web_app,"source":item.source,"originSourceId":item.origin_source_id,"sourceCommit":item.manifest.source.commit,"sourceDirty":item.manifest.source.dirty,"sourceRepository":item.manifest.source.repository,"compatible":schema_error.is_none(),"error":schema_error})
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
        settings: &crate::settings::PackageUpdateSettings,
        host_version: &str,
        force: bool,
    ) -> Result<Value, String> {
        self.ensure_running()?;
        let report = self
            .catalog_mgr
            .check_updates(&self.store, settings, host_version, force)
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
    pub fn catalog_remove_source_cache(&self, source_id: &str) {
        self.catalog_mgr.remove_source_cache(source_id);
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
    pub async fn open(&self, id: &str) -> Result<Value, String> {
        self.ensure_running()?;
        let cell = self.cell(id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let mut slot = cell.slot.lock().await;
        slot.finish_retained().await?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let selection = self
            .store
            .lock()
            .map_err(|_| "MODULE_STORE_UNAVAILABLE")?
            .state
            .selections
            .get(id)
            .cloned()
            .ok_or("MODULE_NOT_SELECTED")?;
        if !selection.enabled {
            return Err("MODULE_DISABLED".into());
        }
        if let Some(session) = slot.session.as_mut() {
            session.restore_worker(self.diagnostics.clone()).await?;
            session.initialize_web_app().await?;
            self.insert_token(session)?;
            let description = session.describe();
            slot.error = None;
            if slot.background_only {
                slot.background_only = false;
                slot.awaiting_ui = true;
            }
            return Ok(description);
        }
        let (installed, root, data, _) = self.prepare(id, &selection.version, &selection.digest)?;
        match Session::start(installed, root, data, &self.ai_config, self.diagnostics.clone()).await {
            Ok(mut session) => {
                session.ui_revision = cell.ui_revision.load(Ordering::SeqCst);
                self.insert_token(&session)?;
                slot.session = Some(session);
                let session = slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?;
                session.initialize_web_app().await?;
                let description = session.describe();
                slot.error = None;
                slot.awaiting_ui = true;
                slot.background_only = false;
                slot.companion_lease = false;
                Ok(description)
            }
            Err(error) => {
                slot.error = Some(error.clone());
                Err(error)
            }
        }
    }
    pub async fn select(&self, id: &str, version: &str, digest: &str) -> Result<Value, String> {
        self.ensure_running()?;
        let cell = self.cell(id)?;
        let transition = Transition::begin(&cell)?;
        let mut slot = cell.slot.lock().await;
        slot.finish_retained().await?;
        let (installed, root, data, previous) = self.prepare(id, version, digest)?;
        if previous
            .as_ref()
            .is_some_and(|old| old.version == version && old.digest == digest)
        {
            drop(slot);
            drop(transition);
            return self.catalog().await;
        }
        // A package lock drains its admitted short request; other packages keep running.
        if let Some(old) = slot.session.as_mut() {
            if let Err(error) = old.stop_worker().await {
                let _ = old.restore_worker(self.diagnostics.clone()).await;
                return Err(error);
            }
        }
        let mut candidate =
            match Session::start(installed.clone(), root, data, &self.ai_config, self.diagnostics.clone()).await {
                Ok(mut candidate) => {
                    candidate.ui_revision = cell.ui_revision.load(Ordering::SeqCst);
                    candidate
                }
                Err(error) => {
                    if let Some(old) = slot.session.as_mut() {
                        if let Err(restore) = old.restore_worker(self.diagnostics.clone()).await {
                            slot.error =
                                Some(format!("{error}; old worker restoration failed: {restore}"));
                        }
                    }
                    return Err(error);
                }
            };
        candidate = match slot.initialize_candidate(candidate).await {
            Ok(candidate) => candidate,
            Err(error) => {
                if let Err(stop) = slot.finish_retained().await {
                    return Err(format!("{error}; {stop}"));
                }
                if let Some(old) = slot.session.as_mut() {
                    let _ = old.restore_worker(self.diagnostics.clone()).await;
                }
                return Err(error);
            }
        };
        let enabled = previous.as_ref().is_some_and(|selection| selection.enabled);
        let keep_open = enabled && slot.session.is_some() && !slot.background_only;
        if !keep_open {
            candidate = slot.stop_candidate(candidate).await?;
        }
        let committed = (|| {
            let mut store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
            store.check_schema(&installed)?;
            let mut next = store.state.clone();
            next.data_schemas
                .insert(id.into(), installed.manifest.data_schema);
            next.selections.insert(
                id.into(),
                Selection {
                    version: version.into(),
                    digest: digest.into(),
                    enabled,
                },
            );
            store.commit(next)
        })();
        if let Err(error) = committed {
            if let Err(stop) = slot.discard_candidate(candidate).await {
                return Err(format!("{error}; {stop}"));
            }
            if let Some(old) = slot.session.as_mut() {
                let _ = old.restore_worker(self.diagnostics.clone()).await;
            }
            return Err(error);
        }
        if let Some(old) = slot.session.take() {
            self.revoke(&old);
        }
        if keep_open {
            if let Err(error) = self.insert_token(&candidate) {
                slot.retained.push(candidate);
                return Err(error);
            }
            slot.session = Some(candidate);
        }
        slot.error = None;
        slot.awaiting_ui = true;
        slot.companion_lease = false;
        slot.background_only = false;
        // Several quick selections may happen before any new iframe is ready.
        // Preserve the last fallback instead of replacing it with an unconfirmed
        // intermediate version. Never roll a version back to itself.
        slot.ui_fallback = slot
            .ui_fallback
            .clone()
            .or(previous)
            .filter(|fallback| fallback.version != version || fallback.digest != digest);
        self.diagnostics.record(
            "info",
            "module.selected",
            &format!("moduleId={id} version={version} digest={digest}"),
        );
        drop(slot);
        drop(transition);
        self.catalog().await
    }
    pub async fn set_enabled(&self, id: &str, enabled: bool) -> Result<Value, String> {
        self.ensure_running()?;
        let cell = self.cell(id)?;
        let transition = Transition::begin(&cell)?;
        let mut slot = cell.slot.lock().await;
        slot.finish_retained().await?;
        let previous = self
            .store
            .lock()
            .map_err(|_| "MODULE_STORE_UNAVAILABLE")?
            .state
            .selections
            .get(id)
            .cloned()
            .ok_or("MODULE_NOT_SELECTED")?;
        if previous.enabled != enabled {
            if !enabled {
                if let Some(session) = slot.session.as_mut() {
                    if let Err(error) = session.stop_worker().await {
                        let _ = session.restore_worker(self.diagnostics.clone()).await;
                        return Err(error);
                    }
                }
            }
            let committed = (|| {
                let mut store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
                let mut next = store.state.clone();
                next.selections
                    .get_mut(id)
                    .ok_or("MODULE_NOT_SELECTED")?
                    .enabled = enabled;
                store.commit(next)
            })();
            if let Err(error) = committed {
                if let Some(session) = slot.session.as_mut() {
                    let _ = session.restore_worker(self.diagnostics.clone()).await;
                }
                return Err(error);
            }
            if !enabled {
                if let Some(session) = slot.session.take() {
                    self.revoke(&session);
                }
                slot.awaiting_ui = false;
                slot.companion_lease = false;
                slot.background_only = false;
            }
            slot.error = None;
        }
        drop(slot);
        drop(transition);
        self.catalog().await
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
    pub async fn validate_session(
        &self,
        token: &str,
        id: &str,
        version: &str,
        digest: &str,
    ) -> Result<(), String> {
        self.ensure_running()?;
        let (owner, generation) = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned()
            .ok_or("MODULE_SESSION_STALE")?;
        if owner != id {
            return Err("MODULE_SESSION_IDENTITY_MISMATCH".into());
        }
        let cell = self.cell(id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let mut slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let session = slot.session.as_ref().ok_or("MODULE_SESSION_STALE")?;
        if session.token != token
            || session.generation != generation
            || session.installed.manifest.version != version
            || session.installed.digest != digest
        {
            return Err("MODULE_SESSION_IDENTITY_MISMATCH".into());
        }
        // Only the matching iframe's successful identity handshake commits UI readiness.
        slot.awaiting_ui = false;
        slot.ui_fallback = None;
        slot.error = None;
        Ok(())
    }
    pub async fn report_load_failed(&self, token: &str, reason: &str) -> Result<Value, String> {
        self.ensure_running()?;
        let identity = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned();
        let Some((id, generation)) = identity else {
            return self.catalog().await;
        };
        let cell = self.cell(&id)?;
        // A late failure from a previous lifecycle must not interfere with a new switch.
        let transition = match Transition::begin(&cell) {
            Ok(transition) => transition,
            Err(_) => return self.catalog().await,
        };
        let mut slot = cell.slot.lock().await;
        if !slot.awaiting_ui
            || !slot
                .session
                .as_ref()
                .is_some_and(|session| session.token == token && session.generation == generation)
        {
            drop(slot);
            drop(transition);
            return self.catalog().await;
        }
        let reason: String = reason
            .chars()
            .filter(|character| !character.is_control())
            .take(512)
            .collect();
        let reason = if reason.trim().is_empty() {
            "Module UI failed before readiness confirmation".to_owned()
        } else {
            reason
        };
        slot.last_error = Some(reason.clone());
        self.diagnostics.record(
            "error",
            "module.ui_load_failed",
            &format!("moduleId={id} generation={generation} reason={reason}"),
        );
        let previous = slot.ui_fallback.clone();
        if let Err(error) = slot
            .session
            .as_mut()
            .ok_or("MODULE_SESSION_STALE")?
            .stop_worker()
            .await
        {
            slot.error = Some(format!("{reason}; candidate stop failed: {error}"));
            return Err(error);
        }
        let mut candidate = slot.session.take().ok_or("MODULE_SESSION_STALE")?;
        if let Some(previous) = previous {
            let previous_package = self.prepare(&id, &previous.version, &previous.digest);
            let (installed, root, data, _) = match previous_package {
                Ok(value) => value,
                Err(error) => {
                    let _ = candidate.restore_worker(self.diagnostics.clone()).await;
                    slot.error = Some(format!("{reason}; rollback preparation failed: {error}"));
                    slot.session = Some(candidate);
                    return Err(error);
                }
            };
            let mut restored = if previous.enabled {
                match Session::start(installed, root, data, &self.ai_config, self.diagnostics.clone()).await {
                    Ok(mut session) => {
                        session.ui_revision = cell.ui_revision.load(Ordering::SeqCst);
                        Some(session)
                    }
                    Err(error) => {
                        let _ = candidate.restore_worker(self.diagnostics.clone()).await;
                        slot.error = Some(format!(
                            "{reason}; previous worker restoration failed: {error}"
                        ));
                        slot.session = Some(candidate);
                        return Err(error);
                    }
                }
            } else {
                None
            };
            if let Some(session) = restored.take() {
                match slot.initialize_candidate(session).await {
                    Ok(session) => restored = Some(session),
                    Err(error) => {
                        if let Err(stop) = slot.finish_retained().await {
                            slot.session = Some(candidate);
                            return Err(format!("{error}; {stop}"));
                        }
                        let _ = candidate.restore_worker(self.diagnostics.clone()).await;
                        slot.session = Some(candidate);
                        return Err(error);
                    }
                }
            }
            let committed = (|| {
                let mut store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
                let mut next = store.state.clone();
                next.selections.insert(id.clone(), previous.clone());
                store.commit(next)
            })();
            if let Err(error) = committed {
                if let Some(session) = restored.take() {
                    if let Err(stop) = slot.discard_candidate(session).await {
                        slot.session = Some(candidate);
                        return Err(format!("{error}; {stop}"));
                    }
                }
                let _ = candidate.restore_worker(self.diagnostics.clone()).await;
                slot.error = Some(format!("{reason}; rollback persistence failed: {error}"));
                slot.session = Some(candidate);
                return Err(error);
            }
            // Persist the rollback first. Only now revoke the failed generation and
            // publish the independently prepared previous version's new session.
            self.revoke(&candidate);
            slot.session = restored;
            slot.companion_lease = false;
            slot.background_only = false;
            if let Some(session) = slot.session.as_ref() {
                self.insert_token(session)?;
            }
            slot.error = None;
            slot.awaiting_ui = slot.session.is_some();
            slot.ui_fallback = None;
            self.diagnostics.record(
                "warn",
                "module.ui_rollback",
                &format!(
                    "moduleId={id} restoredVersion={} failedGeneration={generation}",
                    previous.version
                ),
            );
        } else {
            self.revoke(&candidate);
            slot.error = Some(reason);
            slot.awaiting_ui = false;
            slot.ui_fallback = None;
        }
        drop(slot);
        drop(transition);
        self.catalog().await
    }
    pub async fn close(&self, token: &str) -> Result<(), String> {
        let identity = self
            .tokens
            .lock()
            .map_err(|_| "MODULE_LOCK_UNAVAILABLE")?
            .get(token)
            .cloned();
        let Some((id, generation)) = identity else {
            return Ok(());
        };
        let cell = self.cell(&id)?;
        let _transition = Transition::begin(&cell)?;
        let mut slot = cell.slot.lock().await;
        slot.finish_retained().await?;
        if slot
            .session
            .as_ref()
            .is_some_and(|session| session.token == token && session.generation == generation)
        {
            if slot.companion_lease {
                // Detach the frame and revoke its permissions without interrupting a reply.
                if let Some(session) = slot.session.as_mut() {
                    self.revoke(session);
                    session.token = uuid::Uuid::new_v4().to_string();
                }
                slot.background_only = true;
                slot.awaiting_ui = false;
                return Ok(());
            }
            if let Some(session) = slot.session.as_mut() {
                session.stop_worker().await?;
            }
            if let Some(session) = slot.session.take() {
                self.revoke(&session);
                cell.ui_revision.fetch_add(1, Ordering::SeqCst);
            }
        }
        Ok(())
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, io::Write};

    pub(super) fn test_manager() -> (PathBuf, ModuleManager) {
        let root = std::env::temp_dir().join(format!(
            "opendesk-module-lifecycle-{}",
            uuid::Uuid::new_v4()
        ));
        fs::create_dir_all(&root).unwrap();
        let manager = ModuleManager::new(
            root.join("data"),
            root.join("no-bundles"),
            Arc::new(Diagnostics::new(&root)),
        )
        .unwrap();
        (root, manager)
    }
    pub(super) fn install(manager: &ModuleManager, root: &Path, id: &str, version: &str) -> String {
        let path = root.join(format!("{id}-{version}.ndpkg"));
        let mut archive = zip::ZipWriter::new(fs::File::create(&path).unwrap());
        let options = zip::write::SimpleFileOptions::default();
        archive.start_file("manifest.json", options).unwrap();
        let manifest = json!({"schemaVersion":1,"id":id,"label":id,"version":version,"hostApi":1,"target":"windows-x64","frontend":"frontend/index.html","worker":null,"methods":[],"dataSchema":1,"source":{"commit":null,"dirty":true}});
        archive
            .write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
            .unwrap();
        archive.start_file("frontend/index.html", options).unwrap();
        archive.write_all(b"<p>UI lifecycle fixture</p>").unwrap();
        archive.finish().unwrap();
        manager
            .store
            .lock()
            .unwrap()
            .import_package(&path, "imported", None)
            .unwrap()
            .digest
            .unwrap()
    }
    fn module(catalog: &Value, id: &str) -> Value {
        catalog["modules"]
            .as_array()
            .unwrap()
            .iter()
            .find(|item| item["id"] == id)
            .unwrap()
            .clone()
    }
    pub(super) async fn ready(manager: &ModuleManager, session: &Value) {
        manager
            .validate_session(
                session["token"].as_str().unwrap(),
                session["moduleId"].as_str().unwrap(),
                session["version"].as_str().unwrap(),
                session["digest"].as_str().unwrap(),
            )
            .await
            .unwrap();
    }

    #[test]
    fn completed_shutdown_is_idempotent_for_outer_cleanup() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let digest = install(&manager, &root, "shutdown-fixture", "1.0.0");
            manager
                .select("shutdown-fixture", "1.0.0", &digest)
                .await
                .unwrap();
            manager.set_enabled("shutdown-fixture", true).await.unwrap();
            let session = manager.open("shutdown-fixture").await.unwrap();
            ready(&manager, &session).await;
            manager.shutdown().await.unwrap();
            assert!(manager.shutdown_complete.load(Ordering::SeqCst));
            assert!(manager.tokens.lock().unwrap().is_empty());
            // Mirrors module smoke's exercise shutdown followed by outer cleanup.
            manager.shutdown().await.unwrap();
            manager.shutdown().await.unwrap();
            assert!(manager.open("shutdown-fixture").await.is_err());
            std::fs::remove_dir_all(root).unwrap();
        });
    }

    #[test]
    fn in_progress_shutdown_is_not_success_and_cancelled_attempt_can_retry() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let manager = Arc::new(manager);
            let digest = install(&manager, &root, "shutdown-fixture", "1.0.0");
            manager
                .select("shutdown-fixture", "1.0.0", &digest)
                .await
                .unwrap();
            manager.set_enabled("shutdown-fixture", true).await.unwrap();
            let session = manager.open("shutdown-fixture").await.unwrap();
            ready(&manager, &session).await;
            let cell = manager.cell("shutdown-fixture").unwrap();
            let held = cell.slot.lock().await;
            let attempt = {
                let manager = manager.clone();
                tokio::spawn(async move { manager.shutdown().await })
            };
            tokio::time::timeout(std::time::Duration::from_secs(2), async {
                while !manager.stopping.load(Ordering::SeqCst) {
                    tokio::task::yield_now().await;
                }
            })
            .await
            .unwrap();
            assert_eq!(
                manager.shutdown().await.unwrap_err(),
                "MODULE_HOST_STOPPING"
            );
            assert!(!manager.shutdown_complete.load(Ordering::SeqCst));
            assert!(held.session.is_some());
            attempt.abort();
            assert!(attempt.await.unwrap_err().is_cancelled());
            assert!(!manager.stopping.load(Ordering::SeqCst));
            assert!(!manager.shutdown_complete.load(Ordering::SeqCst));
            assert!(!cell.transition.load(Ordering::SeqCst));
            drop(held);
            assert!(manager
                .describe_existing(session["token"].as_str().unwrap())
                .await
                .is_ok());
            manager.shutdown().await.unwrap();
            manager.shutdown().await.unwrap();
            std::fs::remove_dir_all(root).unwrap();
        });
    }

    #[test]
    fn borrowed_view_preserves_session_and_requires_existing_confirmed_generation() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let first = install(&manager, &root, "demo", "1.0.0");
            let second = install(&manager, &root, "demo", "1.1.0");
            manager.select("demo", "1.0.0", &first).await.unwrap();
            manager.set_enabled("demo", true).await.unwrap();
            let opened = manager.open("demo").await.unwrap();
            let token = opened["token"].as_str().unwrap();
            assert_eq!(
                manager.describe_existing(token).await.unwrap_err(),
                "MODULE_NOT_READY"
            );
            ready(&manager, &opened).await;
            assert_eq!(manager.describe_existing(token).await.unwrap(), opened);
            assert_eq!(manager.describe_existing(token).await.unwrap(), opened);
            assert!(manager.describe_existing("unknown").await.is_err());
            // No token rotation, server replacement or worker restoration is
            // performed by repeated borrowing. Switching revokes the old view.
            manager.select("demo", "1.1.0", &second).await.unwrap();
            assert_eq!(
                manager.describe_existing(token).await.unwrap_err(),
                "MODULE_SESSION_STALE"
            );
            let replacement = manager.open("demo").await.unwrap();
            ready(&manager, &replacement).await;
            let token = replacement["token"].as_str().unwrap();
            assert_eq!(manager.describe_existing(token).await.unwrap(), replacement);
            manager.close(token).await.unwrap();
            assert_eq!(
                manager.describe_existing(token).await.unwrap_err(),
                "MODULE_SESSION_STALE"
            );
            manager.shutdown().await.unwrap();
            drop(manager);
            fs::remove_dir_all(root).unwrap();
        });
    }
    #[test]
    fn ui_failure_restores_confirmed_version_and_ignores_stale_or_ready_reports() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let first = install(&manager, &root, "demo", "1.0.0");
            let second = install(&manager, &root, "demo", "1.1.0");
            let third = install(&manager, &root, "demo", "1.2.0");
            manager.select("demo", "1.0.0", &first).await.unwrap();
            manager.set_enabled("demo", true).await.unwrap();
            let initial = manager.open("demo").await.unwrap();
            assert_eq!(
                module(&manager.catalog().await.unwrap(), "demo")["state"],
                "loading"
            );
            ready(&manager, &initial).await;
            let ignored = manager
                .report_load_failed(initial["token"].as_str().unwrap(), "late component error")
                .await
                .unwrap();
            assert_eq!(module(&ignored, "demo")["state"], "running");
            assert!(module(&ignored, "demo")["lastError"].is_null());

            manager.select("demo", "1.1.0", &second).await.unwrap();
            let intermediate = manager.open("demo").await.unwrap();
            manager.select("demo", "1.2.0", &third).await.unwrap();
            let candidate = manager.open("demo").await.unwrap();
            let stale = manager
                .report_load_failed(intermediate["token"].as_str().unwrap(), "stale error")
                .await
                .unwrap();
            assert_eq!(module(&stale, "demo")["selectedVersion"], "1.2.0");
            manager
                .close(initial["token"].as_str().unwrap())
                .await
                .unwrap();
            assert_eq!(
                manager.open("demo").await.unwrap()["token"],
                candidate["token"]
            );

            let rollback = manager
                .report_load_failed(
                    candidate["token"].as_str().unwrap(),
                    "UI handshake timed out",
                )
                .await
                .unwrap();
            assert_eq!(module(&rollback, "demo")["selectedVersion"], "1.0.0");
            assert_eq!(module(&rollback, "demo")["state"], "loading");
            assert_eq!(
                module(&rollback, "demo")["lastError"],
                "UI handshake timed out"
            );
            assert!(module(&rollback, "demo")["error"].is_null());
            let restored = manager.open("demo").await.unwrap();
            ready(&manager, &restored).await;
            let duplicate = manager
                .report_load_failed(candidate["token"].as_str().unwrap(), "duplicate error")
                .await
                .unwrap();
            assert_eq!(module(&duplicate, "demo")["state"], "running");
            assert_eq!(
                manager.open("demo").await.unwrap()["token"],
                restored["token"]
            );
            let reloaded = Store::new(root.join("data"), &root.join("no-bundles")).unwrap();
            assert_eq!(reloaded.state.selections["demo"].version, "1.0.0");
            manager.shutdown().await.unwrap();
            fs::remove_dir_all(root).unwrap();
        });
    }

    #[test]
    fn first_ui_failure_only_fails_its_module_and_keeps_other_session() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let a = install(&manager, &root, "module-a", "1.0.0");
            let b = install(&manager, &root, "module-b", "1.0.0");
            manager.select("module-a", "1.0.0", &a).await.unwrap();
            manager.set_enabled("module-a", true).await.unwrap();
            manager.select("module-b", "1.0.0", &b).await.unwrap();
            manager.set_enabled("module-b", true).await.unwrap();
            let active_a = manager.open("module-a").await.unwrap();
            ready(&manager, &active_a).await;
            let failed_b = manager.open("module-b").await.unwrap();
            let catalog = manager
                .report_load_failed(failed_b["token"].as_str().unwrap(), "first load failed")
                .await
                .unwrap();
            assert_eq!(module(&catalog, "module-b")["state"], "failed");
            assert_eq!(module(&catalog, "module-b")["selectedVersion"], "1.0.0");
            assert_eq!(module(&catalog, "module-a")["state"], "running");
            assert_eq!(
                manager.open("module-a").await.unwrap()["token"],
                active_a["token"]
            );
            manager
                .close(failed_b["token"].as_str().unwrap())
                .await
                .unwrap();
            assert!(manager
                .validate_session(failed_b["token"].as_str().unwrap(), "module-b", "1.0.0", &b)
                .await
                .is_err());
            manager.shutdown().await.unwrap();
            fs::remove_dir_all(root).unwrap();
        });
    }

    #[test]
    fn scan_install_and_switch_enforces_digest_and_preserves_unselected_modules() {
        tauri::async_runtime::block_on(async {
            let (root, manager) = test_manager();
            let a1 = install(&manager, &root, "module-a", "1.0.0");
            manager.select("module-a", "1.0.0", &a1).await.unwrap();
            manager.set_enabled("module-a", true).await.unwrap();

            let scan_dir = root.join("drop-in");
            fs::create_dir_all(&scan_dir).unwrap();
            let write_ndpkg = |name: &str, id: &str, version: &str, html: &[u8]| -> PathBuf {
                let path = scan_dir.join(name);
                let mut archive = zip::ZipWriter::new(fs::File::create(&path).unwrap());
                let options = zip::write::SimpleFileOptions::default();
                archive.start_file("manifest.json", options).unwrap();
                let manifest = json!({"schemaVersion":1,"id":id,"label":id,"version":version,"hostApi":1,"target":"windows-x64","frontend":"frontend/index.html","worker":null,"methods":[],"dataSchema":1,"source":{"commit":null,"dirty":true}});
                archive
                    .write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
                    .unwrap();
                archive.start_file("frontend/index.html", options).unwrap();
                archive.write_all(html).unwrap();
                archive.finish().unwrap();
                path
            };
            write_ndpkg("module-a-1.1.0.ndpkg", "module-a", "1.1.0", b"<p>v1.1.0</p>");
            let tampered_path = write_ndpkg("module-b-1.0.0.ndpkg", "module-b", "1.0.0", b"<p>original</p>");

            let report = manager
                .scan_updates(None, vec![scan_dir.to_string_lossy().into_owned()])
                .await
                .unwrap();
            let candidates = report["installCandidates"].as_array().unwrap();
            assert_eq!(candidates.len(), 2);
            let cid_a = candidates.iter().find(|c| c["moduleId"] == "module-a").unwrap()["candidateId"].as_str().unwrap().to_owned();
            let cid_b = candidates.iter().find(|c| c["moduleId"] == "module-b").unwrap()["candidateId"].as_str().unwrap().to_owned();

            // Simulate TOCTOU tampering of module-b between scan and install
            fs::write(&tampered_path, b"tampered-bytes").unwrap();

            let installed = manager
                .install_candidates(vec![cid_a, cid_b])
                .await
                .unwrap();
            let results = installed["results"].as_array().unwrap();
            let res_a = results.iter().find(|r| r["moduleId"] == "module-a").unwrap();
            assert_eq!(res_a["status"], "installed");
            let digest_a11 = res_a["digest"].as_str().unwrap().to_owned();

            let res_b = results.iter().find(|r| r["moduleId"] == "module-b").unwrap();
            assert_eq!(res_b["status"], "rejected");
            assert!(res_b["error"].as_str().unwrap().contains("DIGEST_MISMATCH"));

            // Selection of module-a must still be 1.0.0 until explicitly switched
            assert_eq!(module(&installed["catalog"], "module-a")["selectedVersion"], "1.0.0");

            // Explicit switch to 1.1.0
            let switched = manager
                .switch_versions(vec![SwitchTarget {
                    id: "module-a".into(),
                    version: "1.1.0".into(),
                    digest: digest_a11,
                    enable: false,
                }])
                .await
                .unwrap();
            assert_eq!(switched["results"][0]["ok"], true);
            assert_eq!(module(&switched["catalog"], "module-a")["selectedVersion"], "1.1.0");
            assert_eq!(module(&switched["catalog"], "module-a")["enabled"], true);

            manager.shutdown().await.unwrap();
            fs::remove_dir_all(root).unwrap();
        });
    }
}
