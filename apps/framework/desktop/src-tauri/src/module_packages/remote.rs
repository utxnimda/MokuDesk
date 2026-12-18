//! Host-mediated mobile remote access to opt-in module packages.
//! Reuses the same per-module Session and Python worker as the desktop UI.
use super::{
    store::{safe_relative, MobileMode},
    ModuleManager, Session,
};
use serde::Serialize;
use serde_json::Value;
use std::{
    collections::BTreeMap,
    path::PathBuf,
    sync::atomic::Ordering,
    time::{Duration, Instant},
};

pub(super) const REMOTE_LEASE_TTL: Duration = Duration::from_secs(15 * 60);

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MobileModuleSummary {
    pub id: String,
    pub label: String,
    pub version: String,
    pub digest: String,
    pub mode: MobileMode,
    pub entry: String,
    pub web_app: bool,
    pub methods: Vec<String>,
    pub allowed: bool,
    pub running: bool,
}

impl ModuleManager {
    pub(crate) fn mobile_catalog(
        &self,
        allowed_map: &BTreeMap<String, bool>,
    ) -> Result<Vec<MobileModuleSummary>, String> {
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let mut items = Vec::new();
        for (id, selection) in &store.state.selections {
            if !selection.enabled {
                continue;
            }
            let Some(installed) = store.state.versions.iter().find(|item| {
                item.manifest.id == *id
                    && item.manifest.version == selection.version
                    && item.digest == selection.digest
            }) else {
                continue;
            };
            let Some(mobile) = &installed.manifest.mobile else {
                continue;
            };
            if !mobile.supported {
                continue;
            }
            let entry = match mobile.mode {
                MobileMode::Dedicated => mobile
                    .entry
                    .clone()
                    .unwrap_or_else(|| installed.manifest.frontend.clone()),
                MobileMode::Responsive => installed.manifest.frontend.clone(),
                MobileMode::WebappProxy => String::new(),
            };
            let running = self
                .cells
                .lock()
                .ok()
                .and_then(|cells| cells.get(id).cloned())
                .and_then(|cell| cell.slot.try_lock().ok().map(|slot| slot.session.is_some()))
                .unwrap_or(false);
            items.push(MobileModuleSummary {
                id: id.clone(),
                label: installed.manifest.label.clone(),
                version: installed.manifest.version.clone(),
                digest: installed.digest.clone(),
                mode: mobile.mode,
                entry,
                web_app: installed.manifest.web_app,
                methods: mobile.methods.clone(),
                allowed: allowed_map.get(id).copied().unwrap_or(false),
                running,
            });
        }
        items.sort_by(|a, b| a.id.cmp(&b.id));
        Ok(items)
    }

    pub(crate) fn mobile_frontend_file(
        &self,
        id: &str,
        relative_path: &str,
    ) -> Result<PathBuf, String> {
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let selection = store
            .state
            .selections
            .get(id)
            .filter(|sel| sel.enabled)
            .ok_or("REMOTE_MODULE_DISABLED")?;
        let installed = store
            .state
            .versions
            .iter()
            .find(|item| {
                item.manifest.id == id
                    && item.manifest.version == selection.version
                    && item.digest == selection.digest
            })
            .ok_or("REMOTE_MODULE_NOT_FOUND")?;
        let mobile = installed
            .manifest
            .mobile
            .as_ref()
            .filter(|m| m.supported && m.mode != MobileMode::WebappProxy)
            .ok_or("REMOTE_MODULE_NOT_SUPPORTED")?;
        let clean = relative_path.trim_start_matches('/');
        let target = if clean.is_empty() {
            match mobile.mode {
                MobileMode::Dedicated => mobile
                    .entry
                    .as_deref()
                    .unwrap_or(&installed.manifest.frontend),
                MobileMode::Responsive => &installed.manifest.frontend,
                MobileMode::WebappProxy => return Err("REMOTE_MODULE_NOT_SUPPORTED".into()),
            }
            .to_owned()
        } else if clean.starts_with("frontend/") {
            clean.to_owned()
        } else {
            format!("frontend/{clean}")
        };
        safe_relative(&target)?;
        if !target.starts_with("frontend/") {
            return Err("REMOTE_PATH_FORBIDDEN".into());
        }
        let package_root = store.version_dir(id, &selection.version, &selection.digest);
        let frontend_root = package_root
            .join("frontend")
            .canonicalize()
            .map_err(|_| "REMOTE_ASSET_NOT_FOUND")?;
        let full = package_root
            .join(&target)
            .canonicalize()
            .map_err(|_| "REMOTE_ASSET_NOT_FOUND")?;
        if !full.starts_with(&frontend_root) || !full.is_file() {
            return Err("REMOTE_PATH_FORBIDDEN".into());
        }
        Ok(full)
    }

    pub(crate) async fn call_remote(
        &self,
        device_id: &str,
        id: &str,
        method: &str,
        params: Value,
    ) -> Result<Value, String> {
        self.ensure_running()?;
        if method.starts_with("runtime.")
            || method.starts_with("module.")
            || super::companion::reserved(method)
        {
            return Err("REMOTE_METHOD_FORBIDDEN".into());
        }
        let cell = self.cell(id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let mut slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let (version, digest, allowed_method) = {
            let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
            let selection = store
                .state
                .selections
                .get(id)
                .filter(|sel| sel.enabled)
                .ok_or("REMOTE_MODULE_DISABLED")?;
            let installed = store
                .state
                .versions
                .iter()
                .find(|item| {
                    item.manifest.id == id
                        && item.manifest.version == selection.version
                        && item.digest == selection.digest
                })
                .ok_or("REMOTE_MODULE_NOT_FOUND")?;
            let mobile = installed
                .manifest
                .mobile
                .as_ref()
                .filter(|m| m.supported)
                .ok_or("REMOTE_MODULE_NOT_SUPPORTED")?;
            let ok = mobile.methods.iter().any(|entry| entry == method);
            (selection.version.clone(), selection.digest.clone(), ok)
        };
        if !allowed_method {
            return Err("REMOTE_METHOD_NOT_ALLOWED".into());
        }
        slot.finish_retained().await?;
        if slot.session.is_none() {
            let (installed, root, data, _) = self.prepare(id, &version, &digest)?;
            let mut candidate = Session::start(
                installed,
                root,
                data,
                &self.ai_config,
                self.diagnostics.clone(),
            )
            .await?;
            if candidate.installed.manifest.web_app {
                candidate.initialize_web_app().await?;
            }
            slot.session = Some(candidate);
            slot.background_only = true;
            slot.awaiting_ui = false;
        }
        slot.prune_remote_leases();
        slot.remote_leases
            .insert(device_id.to_owned(), Instant::now());
        let session = slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?;
        session.restore_worker(self.diagnostics.clone()).await?;
        if session.installed.manifest.web_app {
            session.initialize_web_app().await?;
        }
        session.call(method, params).await
    }

    pub(crate) async fn remote_webapp_upstream(
        &self,
        device_id: &str,
        id: &str,
    ) -> Result<String, String> {
        self.ensure_running()?;
        let cell = self.cell(id)?;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let mut slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst) {
            return Err("MODULE_SWITCHING".into());
        }
        let (version, digest) = {
            let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
            let selection = store
                .state
                .selections
                .get(id)
                .filter(|sel| sel.enabled)
                .ok_or("REMOTE_MODULE_DISABLED")?;
            let installed = store
                .state
                .versions
                .iter()
                .find(|item| {
                    item.manifest.id == id
                        && item.manifest.version == selection.version
                        && item.digest == selection.digest
                })
                .ok_or("REMOTE_MODULE_NOT_FOUND")?;
            let mobile = installed
                .manifest
                .mobile
                .as_ref()
                .filter(|m| m.supported && m.mode == MobileMode::WebappProxy)
                .ok_or("REMOTE_WEBAPP_NOT_SUPPORTED")?;
            let _ = mobile;
            if !installed.manifest.web_app {
                return Err("REMOTE_WEBAPP_NOT_SUPPORTED".into());
            }
            (selection.version.clone(), selection.digest.clone())
        };
        slot.finish_retained().await?;
        if slot.session.is_none() {
            let (installed, root, data, _) = self.prepare(id, &version, &digest)?;
            let mut candidate = Session::start(
                installed,
                root,
                data,
                &self.ai_config,
                self.diagnostics.clone(),
            )
            .await?;
            candidate.initialize_web_app().await?;
            slot.session = Some(candidate);
            slot.background_only = true;
            slot.awaiting_ui = false;
        }
        slot.prune_remote_leases();
        slot.remote_leases
            .insert(device_id.to_owned(), Instant::now());
        let session = slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?;
        session.restore_worker(self.diagnostics.clone()).await?;
        session.initialize_web_app().await?;
        let origin = session
            .web_app_origin()
            .ok_or("REMOTE_WEBAPP_UNAVAILABLE")?;
        origin
            .strip_prefix("http://")
            .map(str::to_owned)
            .ok_or_else(|| "REMOTE_WEBAPP_UNAVAILABLE".into())
    }

    pub(crate) async fn release_remote_device(&self, device_id: &str) {
        let cells: Vec<_> = self
            .cells
            .lock()
            .map(|guard| guard.values().cloned().collect())
            .unwrap_or_default();
        for cell in cells {
            let mut slot = cell.slot.lock().await;
            slot.remote_leases.remove(device_id);
            slot.prune_remote_leases();
            if slot.background_only && !slot.companion_lease && slot.remote_leases.is_empty() {
                if let Some(mut session) = slot.session.take() {
                    self.revoke(&session);
                    slot.background_only = false;
                    if session.stop_worker().await.is_err() {
                        slot.retained.push(session);
                    }
                }
            }
        }
    }
}
