//! Launch an explicit package desktop entry outside the managed worker's Job Object.
use super::store::{self, Installed, StandaloneEntry};
use std::{fs, path::{Path, PathBuf}, process::Stdio};
use tokio::process::{Child, Command};

/// Keep desktop code on the standard local application volume, independently of user data.
/// Some native runtimes reject assemblies on mapped/workspace volumes or long package paths.
pub(super) fn prepare_code(installed: &Installed, source: &Path) -> Result<PathBuf, String> {
    let local = PathBuf::from(std::env::var_os("LOCALAPPDATA").ok_or("MODULE_LOCAL_APP_DATA_UNAVAILABLE")?);
    prepare_code_at(installed, source, &local.join("net.nimda.opendesk/standalone"))
}

fn prepare_code_at(installed: &Installed, source: &Path, base: &Path) -> Result<PathBuf, String> {
    if !base.is_absolute() || installed.digest.len() != 64
        || !installed.digest.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err("MODULE_STANDALONE_CACHE_INVALID".into());
    }
    #[cfg(windows)]
    {
        use std::path::{Component, Prefix};
        if !matches!(base.components().next(), Some(Component::Prefix(prefix))
            if matches!(prefix.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_))) {
            return Err("MODULE_STANDALONE_CACHE_INVALID: local application directory required".into());
        }
    }
    // Refuse redirection at every existing component before creating or writing the cache.
    let mut component = PathBuf::new();
    for part in base.components() {
        component.push(part);
        if let Ok(metadata) = fs::symlink_metadata(&component) {
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                if metadata.file_attributes() & 0x400 != 0 {
                    return Err("MODULE_STANDALONE_CACHE_REDIRECTED".into());
                }
            }
            if metadata.file_type().is_symlink() {
                return Err("MODULE_STANDALONE_CACHE_REDIRECTED".into());
            }
        }
    }
    fs::create_dir_all(base).map_err(|error| error.to_string())?;
    let destination = base.join(&installed.digest);
    if destination.exists() {
        store::verify_root_files(installed, &destination)?;
        return Ok(destination);
    }
    let staging = base.join(format!("staging-{}", uuid::Uuid::new_v4()));
    fs::create_dir(&staging).map_err(|error| error.to_string())?;
    // Cleanup is scoped to the unique directory we just created, never other staging folders.
    let publish = (|| {
        for relative in installed.files.keys() {
            let relative = store::safe_relative(relative)?;
            let target = staging.join(&relative);
            fs::create_dir_all(target.parent().ok_or("MODULE_STANDALONE_CACHE_INVALID")?)
                .map_err(|error| format!("MODULE_STANDALONE_CACHE_CREATE: {error}"))?;
            fs::copy(source.join(&relative), target)
                .map_err(|error| format!("MODULE_STANDALONE_CACHE_COPY: {error}"))?;
        }
        store::verify_root_files(installed, &staging)?;
        store::publish_directory(&staging, &destination)
    })();
    if !matches!(publish, Ok(store::Publication::Published)) {
        if let Err(cleanup) = fs::remove_dir_all(&staging) {
            let reason = publish.err().unwrap_or_else(|| "MODULE_STANDALONE_CACHE_EXISTS".into());
            return Err(format!("{reason}; cache staging cleanup failed: {cleanup}"));
        }
        // A concurrent host may have published the same digest. Check every file before reuse.
        publish?;
    }
    store::verify_root_files(installed, &destination)?;
    Ok(destination)
}

pub(super) fn spawn(entry: &StandaloneEntry, root: &Path, data: &Path) -> Result<Child, String> {
    entry.validate()?;
    let mut command = Command::new(root.join(&entry.entry));
    command.args(&entry.args).current_dir(data)
        .env("OPENDESK_MODULE_DATA_DIR", data)
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env_remove("PYTHONPATH").env_remove("PYTHONHOME")
        .env_remove("OPENDESK_MCP_TOKEN")
        .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
        .kill_on_drop(false);
    // This command originates in the desktop host, not its job-owned worker.
    // The independent application owns its window, data lock and child cleanup.
    #[cfg(windows)]
    command.creation_flags(0x00000008 | 0x00000200); // DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    command.spawn().map_err(|error| format!("MODULE_STANDALONE_START_FAILED: {error}"))
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use crate::process_job::OwnedJob;
    use std::{fs, time::{Duration, Instant}};

    #[test]
    #[ignore = "invoked as a bounded child by the ownership regression"]
    fn independent_fixture() {
        let data = std::path::PathBuf::from(std::env::var_os("OPENDESK_MODULE_DATA_DIR").unwrap());
        let deadline = Instant::now() + Duration::from_secs(20);
        let mut counter = 0;
        while Instant::now() < deadline && !data.join("stop").exists() {
            counter += 1;
            fs::write(data.join("heartbeat"), counter.to_string()).unwrap();
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    #[test]
    fn independent_application_survives_managed_worker_job_cleanup() {
        tauri::async_runtime::block_on(async {
            let root = std::env::temp_dir().join(format!("opendesk-independent-{}", uuid::Uuid::new_v4()));
            let package = root.join("package");
            let managed_data = root.join("managed");
            let independent_data = root.join("independent");
            for directory in [package.join("worker"), managed_data.clone(), independent_data.clone()] {
                fs::create_dir_all(directory).unwrap();
            }
            let executable = package.join("worker/fixture.exe");
            fs::copy(std::env::current_exe().unwrap(), &executable).unwrap();
            let entry = StandaloneEntry { entry: "worker/fixture.exe".into(), args: vec![
                "--ignored".into(), "--exact".into(),
                "module_packages::standalone::tests::independent_fixture".into(), "--nocapture".into()] };
            let mut managed = Command::new(&executable);
            managed.args(&entry.args).env("OPENDESK_MODULE_DATA_DIR", &managed_data)
                .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
                .kill_on_drop(true).creation_flags(0x08000000 | 0x00000004);
            let mut managed = managed.spawn().unwrap();
            let job = OwnedJob::attach(managed.id().unwrap()).unwrap();
            let mut independent = spawn(&entry, &package, &independent_data).unwrap();
            let deadline = Instant::now() + Duration::from_secs(5);
            while !managed_data.join("heartbeat").exists() || !independent_data.join("heartbeat").exists() {
                assert!(Instant::now() < deadline, "fixture did not become ready");
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            drop(job);
            tokio::time::timeout(Duration::from_secs(5), managed.wait()).await.unwrap().unwrap();
            assert!(independent.try_wait().unwrap().is_none());
            let before = fs::read_to_string(independent_data.join("heartbeat")).unwrap();
            tokio::time::sleep(Duration::from_millis(200)).await;
            assert_ne!(fs::read_to_string(independent_data.join("heartbeat")).unwrap(), before);
            fs::write(independent_data.join("stop"), "stop").unwrap();
            assert!(tokio::time::timeout(Duration::from_secs(5), independent.wait()).await.unwrap().unwrap().success());
            drop(independent);
            drop(managed);
            assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
            fs::remove_dir_all(root).unwrap();
        });
    }

    #[test]
    fn independent_code_cache_checks_exact_files_and_rejects_tampering() {
        let root = std::env::temp_dir().join(format!("opendesk-code-cache-{}", uuid::Uuid::new_v4()));
        let source = root.join("source");
        let cache = root.join("cache");
        fs::create_dir_all(source.join("worker")).unwrap();
        fs::write(source.join("worker/entry.exe"), b"synthetic executable").unwrap();
        let mut files = std::collections::BTreeMap::new();
        use sha2::{Digest, Sha256};
        files.insert("worker/entry.exe".into(), format!("{:x}", Sha256::digest(b"synthetic executable")));
        let manifest = serde_json::from_value(serde_json::json!({"schemaVersion":1,"id":"cache-fixture","label":"Fixture","version":"1.0.0","hostApi":2,"webApp":true,"target":"windows-x64","frontend":"frontend/index.html","worker":"worker/entry.exe","methods":[],"dataSchema":1,"source":{"commit":null,"dirty":true}})).unwrap();
        let installed = Installed { manifest, digest: "a".repeat(64), source:"imported".into(), origin_source_id: None, files };
        fs::write(source.join("worker/entry.exe"), b"broken").unwrap();
        fs::create_dir_all(cache.join("staging-unrelated")).unwrap();
        assert!(prepare_code_at(&installed, &source, &cache).is_err());
        assert!(cache.join("staging-unrelated").is_dir());
        assert_eq!(fs::read_dir(&cache).unwrap().count(), 1, "orphaned staging directory");
        fs::write(source.join("worker/entry.exe"), b"synthetic executable").unwrap();
        let path = prepare_code_at(&installed, &source, &cache).unwrap();
        assert_eq!(prepare_code_at(&installed, &source, &cache).unwrap(), path);
        fs::write(path.join("worker/entry.exe"), b"tampered").unwrap();
        assert!(prepare_code_at(&installed, &source, &cache).is_err());
        assert_eq!(fs::read(path.join("worker/entry.exe")).unwrap(), b"tampered");
        assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
        fs::remove_dir_all(root).unwrap();
    }

    // Both smoke tests use an empty temporary store. Surface a rejected receipt before looking up its version.
    async fn import_frozen(manager: &super::super::ModuleManager, package: &Path) {
        manager.import_package(package).await.unwrap();
        let store = manager.store.lock().unwrap();
        let receipt = store.state.imports.last().expect("missing package receipt");
        assert_eq!(receipt.status, "installed", "import failed: {:?}", receipt.error);
    }

    #[test]
    #[ignore = "requires two explicitly supplied trusted frozen Web App packages"]
    fn frozen_web_app_upgrade_preserves_data_and_session_ownership() {
        use serde_json::Value;
        let spec_path = PathBuf::from(
            std::env::var_os("OPENDESK_WEBAPP_UPGRADE_SMOKE").expect("specification required"),
        );
        assert!(spec_path.is_absolute());
        let spec: Value = serde_json::from_slice(&fs::read(spec_path).unwrap()).unwrap();
        let id = spec["moduleId"].as_str().unwrap();
        assert!(store::valid_id(id));
        tauri::async_runtime::block_on(async {
            let (root, manager) = super::super::tests::test_manager();
            let data = manager.store.lock().unwrap().module_data(id);
            fs::create_dir_all(&data).unwrap();
            for (path, value) in spec["dataFiles"].as_object().unwrap() {
                let dest = data.join(store::safe_relative(path).unwrap());
                fs::create_dir_all(dest.parent().unwrap()).unwrap();
                fs::write(dest, serde_json::to_vec(value).unwrap()).unwrap();
            }
            let marker = data.join("upgrade-test.marker");
            fs::write(&marker, b"before").unwrap();
            let mut previous: Option<Value> = None;
            for key in ["previous", "current"] {
                let path = PathBuf::from(spec[key]["package"].as_str().unwrap());
                assert!(path.is_absolute());
                let version = spec[key]["version"].as_str().unwrap();
                let digest = spec[key]["sha256"].as_str().unwrap();
                import_frozen(&manager, &path).await;
                {
                    let store = manager.store.lock().unwrap();
                    assert!(store.state.versions.iter().any(|item| {
                        item.manifest.id == id && item.manifest.version == version
                            && item.manifest.web_app && item.digest == digest
                    }));
                    if let Some(old) = &previous {
                        assert_eq!(store.state.versions.len(), 2);
                        assert_eq!(store.state.selections[id].digest, old["digest"]);
                    } else {
                        assert!(!store.state.selections.contains_key(id));
                    }
                }
                manager.select(id, version, digest).await.unwrap();
                if previous.is_none() {
                    manager.set_enabled(id, true).await.unwrap();
                }
                let session = manager.open(id).await.unwrap();
                assert_eq!(session["version"], version);
                assert_eq!(session["digest"], digest);
                assert!(session["workerPid"].is_number());
                if let Some(old) = &previous {
                    assert_ne!(old["token"], session["token"]);
                    assert!(manager.validate_session(
                        old["token"].as_str().unwrap(), id, old["version"].as_str().unwrap(),
                        old["digest"].as_str().unwrap(),
                    ).await.is_err());
                }
                super::super::tests::ready(&manager, &session).await;
                assert_eq!(manager.store.lock().unwrap().state.confirmed[id].digest, digest);
                assert_eq!(fs::read(&marker).unwrap(), b"before");
                previous = Some(session);
            }
            manager.shutdown().await.unwrap();
            drop(manager);
            let reloaded = store::Store::new(root.join("data"), &root.join("no-bundles")).unwrap();
            assert_eq!(reloaded.state.selections[id].digest, spec["current"]["sha256"]);
            assert!(reloaded.state.selections[id].enabled);
            assert_eq!(fs::read(&marker).unwrap(), b"before");
            fs::remove_dir_all(root).unwrap();
        });
    }

    /// Explicit opt-in native smoke with synthetic test data.
    #[test]
    #[ignore = "requires an explicitly built package and a manually inspected native window"]
    fn frozen_application_survives_host_shutdown() {
        use serde_json::{json, Value};
        use std::path::PathBuf;
        use windows_sys::Win32::{Foundation::CloseHandle, System::Threading::{
            OpenProcess, GetExitCodeProcess, TerminateProcess, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_TERMINATE}};
        struct TestApplication(windows_sys::Win32::Foundation::HANDLE);
        impl TestApplication {
            fn active(&self) -> bool {
                let mut exit = 0;
                unsafe { GetExitCodeProcess(self.0, &mut exit) != 0 && exit == 259 }
            }
        }
        impl Drop for TestApplication {
            fn drop(&mut self) {
                unsafe {
                    if self.active() { TerminateProcess(self.0, 1); }
                    CloseHandle(self.0);
                }
            }
        }
        tauri::async_runtime::block_on(async {
            let specification = PathBuf::from(std::env::var_os("OPENDESK_STANDALONE_SMOKE").expect("explicit smoke specification required"));
            assert!(specification.is_absolute());
            let spec: Value = serde_json::from_slice(&fs::read(specification).unwrap()).unwrap();
            let package = PathBuf::from(spec["package"].as_str().unwrap());
            assert!(package.is_absolute());
            let id = spec["moduleId"].as_str().unwrap();
            assert!(super::super::store::valid_id(id));
            let (root, manager) = super::super::tests::test_manager();
            import_frozen(&manager, &package).await;
            let (version, digest, data) = {
                let store = manager.store.lock().unwrap();
                let installed = store.state.versions.iter().find(|entry| entry.manifest.id == id).unwrap();
                (installed.manifest.version.clone(), installed.digest.clone(), store.module_data(id))
            };
            fs::create_dir_all(&data).unwrap();
            for (path, value) in spec["dataFiles"].as_object().unwrap() {
                let relative = super::super::store::safe_relative(path).unwrap();
                let destination = data.join(relative);
                fs::create_dir_all(destination.parent().unwrap()).unwrap();
                fs::write(destination, serde_json::to_vec(value).unwrap()).unwrap();
            }
            manager.select(id, &version, &digest).await.unwrap();
            manager.set_enabled(id, true).await.unwrap();
            let session = manager.open(id).await.unwrap();
            super::super::tests::ready(&manager, &session).await;
            let opened = manager.call(session["token"].as_str().unwrap(), "module.standalone.open", json!({})).await.unwrap();
            let pid = opened["pid"].as_u64().unwrap() as u32;
            let handle = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE, 0, pid) };
            assert!(!handle.is_null());
            let application = TestApplication(handle);
            manager.shutdown().await.unwrap();
            drop(manager);
            tokio::time::sleep(Duration::from_millis(500)).await;
            assert!(application.active(), "independent application was stopped by host shutdown");
            let progress = PathBuf::from(spec["progress"].as_str().unwrap());
            assert!(progress.is_absolute());
            fs::write(&progress, serde_json::to_vec(&json!({"stage":"host-shutdown-window-alive", "pid":pid, "dataDir":data, "testRoot":root})).unwrap()).unwrap();
            let deadline = Instant::now() + Duration::from_secs(180);
            while application.active() {
                assert!(Instant::now() < deadline, "close the inspected test window to complete native smoke");
                tokio::time::sleep(Duration::from_millis(200)).await;
            }
            fs::write(&progress, serde_json::to_vec(&json!({"stage":"window-closed", "pid":pid, "dataDir":data, "testRoot":root})).unwrap()).unwrap();
            drop(application);
            assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
            fs::remove_dir_all(root).unwrap();
        });
    }
}
