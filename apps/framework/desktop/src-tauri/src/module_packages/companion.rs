//! Opt-in host companion v1. Only these exact manifest methods are reserved.
use super::*;

const METHODS: [&str; 4] = [
    "companion.control",
    "companion.snapshot",
    "companion.send",
    "companion.source",
];

pub(super) fn reserved(name: &str) -> bool {
    // Media is optional. Older providers remain eligible for text feedback.
    METHODS.contains(&name) || name == "companion.media"
}

impl ModuleManager {
    // A provider must be explicitly selected and enabled. Never inherit another module's consent.
    pub(crate) fn companion_provider(
        &self,
        preferred: Option<&str>,
    ) -> Result<Option<String>, String> {
        let store = self.store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
        let mut available = store
            .state
            .selections
            .iter()
            .filter(|(id, selection)| {
                selection.enabled
                    && store.state.versions.iter().any(|installed| {
                        let manifest = &installed.manifest;
                        &manifest.id == *id
                            && installed.digest == selection.digest
                            && manifest.version == selection.version
                            && !manifest.web_app
                            && manifest.worker.is_some()
                            && METHODS
                                .iter()
                                .all(|name| manifest.methods.iter().any(|entry| entry == name))
                    })
            })
            .map(|(id, _)| id.clone());
        let first = available.next();
        if first.as_deref() == preferred || preferred.is_none() {
            return Ok(first);
        }
        Ok(available
            .find(|id| Some(id.as_str()) == preferred)
            .or(first))
    }

    pub(crate) async fn companion_request(
        &self,
        id: &str,
        enabled: bool,
        paused: bool,
        method: &str,
        params: Value,
    ) -> Result<Value, String> {
        self.ensure_running()?;
        let cell = self.cell(id)?;
        let mut slot = cell.slot.lock().await;
        if cell.transition.load(Ordering::SeqCst)
            || self.companion_provider(Some(id))?.as_deref() != Some(id)
        {
            return Err("COMPANION_PROVIDER_CHANGED".into());
        }
        if !reserved(method)
            || (!enabled && method != "companion.control" && method != "companion.snapshot")
        {
            return Err("COMPANION_ACTION_NOT_ALLOWED".into());
        }
        slot.finish_retained().await?;
        if slot.session.is_none() {
            if !enabled && method == "companion.control" {
                return Ok(Value::Null);
            }
            let sel = self
                .store
                .lock()
                .map_err(|_| "MODULE_STORE_UNAVAILABLE")?
                .state
                .selections
                .get(id)
                .cloned()
                .ok_or("MODULE_NOT_SELECTED")?;
            let (installed, root, data, _) = self.prepare(id, &sel.version, &sel.digest)?;
            let candidate = Session::start(
                installed,
                root,
                data,
                &self.ai_config,
                self.diagnostics.clone(),
            )
            .await?;
            slot.session = Some(candidate);
            slot.background_only = true;
        }
        let session = slot.session.as_mut().ok_or("MODULE_SESSION_STALE")?;
        let result = async {
            session.restore_worker(self.diagnostics.clone()).await?;
            if enabled || method == "companion.control" {
                session
                    .call(
                        "companion.control",
                        json!({"enabled":enabled,"paused":paused}),
                    )
                    .await?;
            }
            if method == "companion.control" {
                return Ok(Value::Null);
            }
            session.call(method, params).await
        }
        .await;
        slot.companion_lease = enabled;
        // A preview never leaves an unowned background worker running.
        if !enabled && slot.background_only {
            if let Some(mut session) = slot.session.take() {
                self.revoke(&session);
                slot.background_only = false;
                if let Err(error) = session.stop_worker().await {
                    slot.retained.push(session);
                    return Err(error);
                }
            }
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn provider_must_be_enabled_selected_and_complete() {
        let (root, manager) = super::super::tests::test_manager();
        let digest = super::super::tests::install(&manager, &root, "companion-test", "1.0.0");
        let id = "companion-test".to_owned();
        let select = |enabled| Selection {
            enabled,
            digest: digest.clone(),
            version: "1.0.0".into(),
        };
        manager
            .store
            .lock()
            .unwrap()
            .state
            .selections
            .insert(id.clone(), select(true));
        assert!(manager.companion_provider(None).unwrap().is_none());
        {
            let mut store = manager.store.lock().unwrap();
            let item = &mut store.state.versions[0].manifest;
            item.worker = Some("worker/module-worker.exe".into());
            item.methods = METHODS.iter().map(|s| s.to_string()).collect();
        }
        assert_eq!(manager.companion_provider(None).unwrap(), Some(id.clone()));
        manager
            .store
            .lock()
            .unwrap()
            .state
            .selections
            .insert(id, select(false));
        assert!(manager.companion_provider(None).unwrap().is_none());
        std::fs::remove_dir_all(root).unwrap();
    }

    // Explicit opt-in only. The supplied package must be a trusted local test build.
    #[test]
    fn companion_package_lifecycle() {
        let Some(path) = std::env::var_os("OPENDESK_TEST_COMPANION_PACKAGE") else {
            return;
        };
        tauri::async_runtime::block_on(async {
            let (root, manager) = super::super::tests::test_manager();
            manager.import_package(Path::new(&path)).await.unwrap();
            let installed = manager.store.lock().unwrap().state.versions[0].clone();
            let id = &installed.manifest.id;
            manager
                .select(id, &installed.manifest.version, &installed.digest)
                .await
                .unwrap();
            manager.set_enabled(id, true).await.unwrap();
            let cell = manager.cell(id).unwrap();
            let preview = manager
                .companion_request(
                    id,
                    false,
                    false,
                    "companion.snapshot",
                    json!({"tick":false}),
                )
                .await
                .unwrap();
            assert_eq!(preview["v"], 1);
            assert!(preview["summary"].is_string());
            assert!(cell.slot.lock().await.session.is_none());
            let data = manager
                .companion_request(id, true, true, "companion.snapshot", json!({"tick":true}))
                .await
                .unwrap();
            assert!(data["topics"].is_array());
            assert!(data["events"].is_array());
            let first = cell.slot.lock().await.session.as_ref().unwrap().describe();
            assert!(first["workerPid"].is_number());
            let page = manager.open(id).await.unwrap();
            assert_eq!(page["workerPid"], first["workerPid"]);
            super::super::tests::ready(&manager, &page).await;
            let token = page["token"].as_str().unwrap();
            assert!(manager
                .call(token, "companion.control", json!({}))
                .await
                .is_err());
            manager.close(token).await.unwrap();
            assert!(manager.describe_existing(token).await.is_err());
            assert_eq!(
                cell.slot.lock().await.session.as_ref().unwrap().describe()["workerPid"],
                first["workerPid"]
            );
            manager
                .companion_request(id, false, false, "companion.control", json!({}))
                .await
                .unwrap();
            assert!(cell.slot.lock().await.session.is_none());
            manager.set_enabled(id, false).await.unwrap();
            assert!(manager.companion_provider(None).unwrap().is_none());
            manager.shutdown().await.unwrap();
            std::fs::remove_dir_all(root).unwrap();
        })
    }
    #[test]
    fn only_named_provider_operations_are_reserved() {
        assert!(reserved("companion.control"));
        assert!(reserved("companion.snapshot"));
        assert!(reserved("companion.media"));
        assert!(!reserved("companion.anything"));
        assert!(!reserved("partner.bootstrap"));
    }
}
