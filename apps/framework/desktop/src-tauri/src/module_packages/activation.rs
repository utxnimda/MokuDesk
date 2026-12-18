//! Version changes, session ownership and UI confirmation share ModuleManager's per-module slot.
use super::{Cell, ModuleManager, Selection, Session, Slot, Transition};
use serde_json::Value;
use std::sync::atomic::Ordering;

impl ModuleManager {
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
        let result = self.open_selected(id, &cell, &mut slot, &selection).await;
        let Err(error) = result else { return result; };
        self.rollback_failed_open(id, &mut slot, error).await
    }

    async fn open_selected(&self, id: &str, cell: &Cell, slot: &mut Slot, selection: &Selection) -> Result<Value, String> {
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
        slot.remote_leases.clear();
        slot.background_only = false;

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
                slot.remote_leases.clear();
                slot.background_only = false;
            }
            slot.error = None;
        }
        drop(slot);
        drop(transition);
        self.catalog().await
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
        // The token, generation and current selection must all match. Never promote an
        // unconfirmed candidate just because the app restarted or another version was selected.
        {
            let mut store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
            let selected = store.state.selections.get(id)
                .filter(|v| v.enabled && v.version == version && v.digest == digest)
                .ok_or("MODULE_SESSION_STALE")?;
            if !store.state.confirmed.get(id).is_some_and(|v| v.digest == digest && v.version == version) {
                let mut next = store.state.clone();
                next.confirmed.insert(id.to_owned(), selected.clone());
                store.commit(next)?;
            }
        }
        slot.awaiting_ui = false;
        slot.error = None;
        Ok(())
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
            if slot.companion_lease || slot.has_live_remote_lease() {
                // Detach the desktop frame and revoke its permissions without interrupting companion or remote sessions.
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
}
