use super::*;
use std::{fs, io::Write};

#[cfg(windows)]
mod crash_recovery;

#[test]
fn legacy_shell_names_remain_installable_and_reopen_as_modules() {
    tauri::async_runtime::block_on(async {
        let (root, manager) = test_manager();
        let ids = ["workspace", "settings", "packages", "version", "diagnostics"];
        for id in ids {
            let digest = install(&manager, &root, id, "1.0.0");
            manager.select(id, "1.0.0", &digest).await.unwrap();
            manager.set_enabled(id, true).await.unwrap();
        }
        manager.shutdown().await.unwrap();
        let reopened = ModuleManager::new(root.join("data"), root.join("no-bundles"),
            Arc::new(Diagnostics::new(&root))).unwrap();
        for id in ids {
            let session = reopened.open(id).await.unwrap();
            assert_eq!(session["moduleId"], id);
            ready(&reopened, &session).await;
            reopened.close(session["token"].as_str().unwrap()).await.unwrap();
        }
        reopened.shutdown().await.unwrap();
        fs::remove_dir_all(root).unwrap();
    });
}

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
fn write_package(root: &Path, id: &str, version: &str) -> PathBuf {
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
    path
}
pub(super) fn install(manager: &ModuleManager, root: &Path, id: &str, version: &str) -> String {
    let path = write_package(root, id, version);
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
fn activation_respects_admission_and_only_the_current_generation_can_roll_back() {
    tauri::async_runtime::block_on(async {
        let (root, manager) = test_manager();
        let first = install(&manager, &root, "demo", "1.0.0");
        let second = install(&manager, &root, "demo", "1.1.0");
        manager.select("demo", "1.0.0", &first).await.unwrap();
        manager.set_enabled("demo", true).await.unwrap();
        let initial = manager.open("demo").await.unwrap();
        ready(&manager, &initial).await;
        let cell = manager.cell("demo").unwrap();

        // An admitted read must fail a switch before it waits on the slot.
        let admission = ToolReadAdmission::begin(&cell, &manager.stopping).unwrap();
        let held = cell.slot.lock().await;
        let timeout = std::time::Duration::from_secs(2);
        let error = tokio::time::timeout(timeout, manager.select("demo", "1.1.0", &second))
            .await.unwrap().unwrap_err();
        assert!(error.starts_with("MODULE_BUSY:"), "{error}");
        drop(held);
        drop(admission);

        manager.select("demo", "1.1.0", &second).await.unwrap();
        let candidate = manager.open("demo").await.unwrap();
        let token = candidate["token"].as_str().unwrap();
        let transition = Transition::begin(&cell).unwrap();
        let held = cell.slot.lock().await;
        tokio::time::timeout(timeout, async {
            assert_eq!(manager.open("demo").await.unwrap_err(), "MODULE_SWITCHING");
            assert_eq!(
                manager.validate_session(token, "demo", "1.1.0", &second).await.unwrap_err(),
                "MODULE_SWITCHING"
            );
            let unchanged = manager.report_load_failed(token, "concurrent").await.unwrap();
            assert_eq!(module(&unchanged, "demo")["state"], "switching");
            assert_eq!(module(&unchanged, "demo")["selectedDigest"], second);
        }).await.expect("lifecycle rejection must not wait for an occupied slot");
        drop(held);
        drop(transition);

        let rollback = manager.report_load_failed(token, "timeout").await.unwrap();
        assert_eq!(module(&rollback, "demo")["selectedDigest"], first);
        assert_eq!(
            manager.validate_session(token, "demo", "1.1.0", &second).await.unwrap_err(),
            "MODULE_SESSION_STALE"
        );
        let restored = manager.open("demo").await.unwrap();
        assert_ne!(restored["token"], initial["token"]);
        assert_ne!(restored["token"], candidate["token"]);
        ready(&manager, &restored).await;
        manager.shutdown().await.unwrap();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn stage_b_only_confirmed_versions_survive_restart_as_fallback() {
    tauri::async_runtime::block_on(async {
        for scenario in ["handshake", "open", "legacy", "tampered", "schema"] {
            let (root, manager) = test_manager();
            let first = install(&manager, &root, "demo", "1.0.0");
            let second = install(&manager, &root, "demo", "1.1.0");
            let third = install(&manager, &root, "demo", "1.2.0");
            manager.select("demo", "1.0.0", &first).await.unwrap();
            manager.set_enabled("demo", true).await.unwrap();
            if scenario != "legacy" {
                let session = manager.open("demo").await.unwrap();
                ready(&manager, &session).await;
                manager.close(session["token"].as_str().unwrap()).await.unwrap();
            }
            manager.select("demo", "1.1.0", &second).await.unwrap();
            manager.shutdown().await.unwrap();
            if scenario == "schema" {
                let mut store = manager.store.lock().unwrap();
                let mut state = store.state.clone();
                state.versions.iter_mut().find(|entry| entry.digest == first).unwrap().manifest.data_schema = 2;
                store.commit(state).unwrap();
            }
            let reopened = ModuleManager::new(root.join("data"), root.join("no-bundles"),
                Arc::new(Diagnostics::new(&root))).unwrap();
            assert_eq!(module(&reopened.catalog().await.unwrap(), "demo")["selectedVersion"], "1.1.0");
            if scenario == "open" {
                let file = root.join("data/module-packages/store/demo/1.1.0").join(&second).join("frontend/index.html");
                fs::write(file, "invalid").unwrap();
                assert!(reopened.open("demo").await.unwrap_err().contains("MODULE_OPEN_ROLLED_BACK"));
            } else {
                reopened.select("demo", "1.2.0", &third).await.unwrap();
                let candidate = reopened.open("demo").await.unwrap();
                if scenario == "tampered" {
                    let file = root.join("data/module-packages/store/demo/1.0.0").join(&first).join("frontend/index.html");
                    fs::write(file, "invalid").unwrap();
                }
                let failed = reopened.report_load_failed(candidate["token"].as_str().unwrap(), "timeout").await;
                assert_eq!(failed.is_err(), matches!(scenario, "tampered" | "schema"), "{scenario}");
            }
            let selected = module(&reopened.catalog().await.unwrap(), "demo");
            let expected = if matches!(scenario, "legacy" | "tampered" | "schema") { "1.2.0" } else { "1.0.0" };
            assert_eq!(selected["selectedVersion"], expected, "{scenario}");
            assert!(selected["lastError"].is_string());
            reopened.shutdown().await.unwrap();
            fs::remove_dir_all(root).unwrap();
        }
    });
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
