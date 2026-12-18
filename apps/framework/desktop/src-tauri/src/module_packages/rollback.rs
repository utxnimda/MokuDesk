//! Restore only the last confirmed selection. A failed open has no UI token,
//! while a failed handshake must still own the current unconfirmed generation.
use super::{ModuleManager, Selection, Session, Slot, Transition};
use serde_json::Value;
use std::sync::atomic::Ordering;

impl ModuleManager {
    fn confirmed_fallback(&self, id: &str) -> Result<Option<Selection>, String> {
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let selected = store.state.selections.get(id).ok_or("MODULE_NOT_SELECTED")?;
        Ok(store.state.confirmed.get(id)
            .filter(|old| old.digest != selected.digest || old.version != selected.version)
            .map(|old| Selection { enabled: selected.enabled, ..old.clone() }))
    }

    // The caller retains the slot lock until the fallback is prepared and committed.
    // Even successful recovery rejects this open so the caller can refresh its view.
    pub(super) async fn rollback_failed_open(
        &self,
        id: &str,
        slot: &mut Slot,
        error: String,
    ) -> Result<Value, String> {
        slot.last_error = Some(error.clone());
        slot.error = Some(error.clone());
        let Some(previous) = self.confirmed_fallback(id)? else { return Err(error); };
        let (installed, root, data, _) = self.prepare(id, &previous.version, &previous.digest)
            .map_err(|cause| format!("{error}; rollback preparation failed: {cause}"))?;
        if let Some(session) = slot.session.as_mut() {
            session.stop_worker().await?;
        }
        if let Some(session) = slot.session.take() { self.revoke(&session); }
        slot.awaiting_ui = false;
        slot.companion_lease = false;
        slot.background_only = false;
        let restored = Session::start(installed, root, data, &self.ai_config, self.diagnostics.clone()).await?;
        let restored = slot.initialize_candidate(restored).await?;
        slot.stop_candidate(restored).await?;
        let mut store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let mut next = store.state.clone();
        next.selections.insert(id.to_owned(), previous.clone());
        store.commit(next)?;
        let message = format!("MODULE_OPEN_ROLLED_BACK: {error}；已恢复至最近确认的版本 {}。", previous.version);
        slot.last_error = Some(message.clone());
        slot.error = None;
        Err(message)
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
        let previous = self.confirmed_fallback(&id)?;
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
            slot.error = Some(format!("{reason}；没有可回退的已确认版本，请在功能管理中选择可用版本。"));
            slot.awaiting_ui = false;
        }
        drop(slot);
        drop(transition);
        self.catalog().await
    }
}
