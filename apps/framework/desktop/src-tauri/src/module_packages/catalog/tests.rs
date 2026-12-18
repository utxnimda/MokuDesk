use super::*;
use crate::settings::RemotePluginSource;
use std::io::Write;
use sha2::{Digest, Sha256};
use std::sync::atomic::{AtomicUsize, Ordering as AtomicOrdering};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

pub(super) mod rounds;

fn make_ndpkg_bytes(id: &str, label: &str, version: &str, schema: u32) -> (Vec<u8>, String) {
    let mut cursor = std::io::Cursor::new(Vec::new());
    {
        let mut zip = zip::ZipWriter::new(&mut cursor);
        let manifest = serde_json::json!({
            "schemaVersion": 1,
            "id": id,
            "label": label,
            "version": version,
            "hostApi": 1,
            "target": "windows-x64",
            "frontend": "frontend/index.html",
            "worker": null,
            "methods": [],
            "dataSchema": schema,
            "source": { "commit": null, "dirty": false }
        });
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("manifest.json", options).unwrap();
        zip.write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
            .unwrap();
        zip.start_file("frontend/index.html", options).unwrap();
        zip.write_all(b"<html>ok</html>").unwrap();
        zip.finish().unwrap();
    }
    let bytes = cursor.into_inner();
    let mut hasher = Sha256::new();
    hasher.update(&bytes);
    let sha = format!("{:x}", hasher.finalize());
    (bytes, sha)
}

#[test]
fn stage_b_numeric_beta_is_downloaded_only_on_request_and_selected_separately() {
    tauri::async_runtime::block_on(async {
        let (root, manager) = super::super::tests::test_manager();
        let (bytes, digest) = make_ndpkg_bytes("alpha", "Beta 示例", "2.1.0", 1);
        let (pkg, downloads, files) = test_server(&bytes).await;
        let catalog = serde_json::to_vec(&serde_json::json!({
            "schemaVersion":1, "catalogId":"example", "title":"Example",
            "modules":[{"id":"alpha", "label":"Beta 示例", "versions":[{
                "version":"2.1.0","channel":"beta","bytes":bytes.len(),"sha256":digest,
                "fileName":"alpha-2.1.0.ndpkg","downloadUrl":format!("{pkg}/alpha.ndpkg")
            }]}]
        })).unwrap();
        let (index, requests, server) = test_server(&catalog).await;
        let mut settings = PackageUpdateSettings::default();
        settings.official_catalog_url = Some(format!("{index}/catalog.json"));
        settings.check_interval_hours = 0;
        settings.include_prerelease = true;
        let report = manager.catalog_check_updates(|| Ok(settings.clone()), "1.8.0", true).await.unwrap();
        assert_eq!(report["sources"][0]["modules"][0]["recommendedVersion"], "2.1.0");
        assert_eq!(requests.load(AtomicOrdering::SeqCst), 1);
        assert_eq!(downloads.load(AtomicOrdering::SeqCst), 0);
        let mut phases = Vec::new();
        let result = manager.catalog_download_module("beta".into(), OFFICIAL_SOURCE_ID, "alpha", "2.1.0",
            false, |event| {
                if event.phase == "installing" {
                    assert!(!manager.catalog_cancel_download("beta"));
                    assert!(manager.catalog_mgr.downloads.lock().unwrap().contains_key("beta"));
                }
                phases.push(event.phase);
            }).await.unwrap();
        assert_eq!(phases.last().unwrap(), "done");
        assert_eq!(downloads.load(AtomicOrdering::SeqCst), 1);
        assert_eq!(result["receipt"]["status"], "installed");
        assert_eq!(result["receipt"]["digest"], digest);
        assert!(manager.store.lock().unwrap().state.selections.is_empty());
        manager.select("alpha", "2.1.0", &digest).await.unwrap();
        let selected = manager.store.lock().unwrap().state.selections["alpha"].clone();
        assert_eq!(selected.digest, digest);
        assert!(!selected.enabled);
        manager.shutdown().await.unwrap();
        server.abort();
        files.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn stage_b_beta_opt_in_and_same_version_digest_conflict() {
    let root = std::env::temp_dir().join(format!("catalog-beta-{}", uuid::Uuid::new_v4()));
    let mut store = Store::new(root.clone(), &root.join("none")).unwrap();
    let (bytes, _) = make_ndpkg_bytes("alpha", "Alpha", "1.0.0", 1);
    fs::write(root.join("demo.ndpkg"), bytes).unwrap();
    store.import_package(&root.join("demo.ndpkg"), "imported", None).unwrap();
    let mut settings = PackageUpdateSettings::default();
    let mut cache = CatalogCacheFile::default();
    let entry = cache.entries.entry(OFFICIAL_SOURCE_ID.into()).or_default();
    entry.resolved_url = DEFAULT_OFFICIAL_CATALOG_URL.into();
    let versions: Vec<_> = [("1.0.0","stable"), ("2.0.2","beta"), ("2.0.10","beta")].into_iter()
        .map(|(version, channel)| serde_json::json!({
            "version":version, "channel":channel, "bytes":500, "sha256":"a".repeat(64),
            "fileName":"alpha.ndpkg", "downloadUrl":"https://example.invalid/alpha.ndpkg"
        })).collect();
    entry.document = Some(serde_json::from_value(serde_json::json!({
        "schemaVersion":1,"catalogId":"test","title":"Test",
        "modules":[{"id":"alpha","label":"Alpha","versions":versions}]
    })).unwrap());
    let sources = [(OFFICIAL_SOURCE_ID.into(), "Test".into(), true, RemoteSourceKind::Catalog,
        vec![DEFAULT_OFFICIAL_CATALOG_URL.into()], true)];
    let check = |prefs: &PackageUpdateSettings| evaluate_catalog_report(
        &sources, &cache, &store.state, prefs, "1.8.0", 1, true
    );
    settings.include_prerelease = false;
    let stable = check(&settings);
    let alpha = &stable.sources[0].modules[0];
    assert_eq!(alpha.versions.len(), 1);
    assert!(!alpha.versions[0].compatible && !alpha.versions[0].installed);
    assert!(alpha.versions[0].incompatible_reason.as_ref().unwrap().contains("SHA-256"));
    assert!(stable.available_updates.is_empty());
    settings.include_prerelease = true;
    let beta = check(&settings);
    assert_eq!(beta.available_updates[0].latest_version, "2.0.10");
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn stage_b_manual_mode_is_cache_only_until_explicit_check() {
    tauri::async_runtime::block_on(async {
        let root = std::env::temp_dir().join(format!("catalog-manual-{}", uuid::Uuid::new_v4()));
        let store = Arc::new(Mutex::new(Store::new(root.clone(), &root.join("none")).unwrap()));
        let mgr = CatalogManager::new(root.clone());
        let (base, hits, server) = test_server(br#"{"schemaVersion":1,"catalogId":"demo","title":"Demo","modules":[]}"#).await;
        let mut settings = PackageUpdateSettings::default();
        settings.official_catalog_url = Some(format!("{base}/a"));
        settings.check_interval_hours = 0;
        let cached = mgr.check_updates(&store, || Ok(settings.clone()), "1.0.0", false).await.unwrap();
        assert!(cached.from_cache);
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 0);
        mgr.check_updates(&store, || Ok(settings.clone()), "1.0.0", true).await.unwrap();
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 1);
        settings.official_catalog_url = Some(format!("{base}/b"));
        mgr.check_updates(&store, || Ok(settings.clone()), "1.0.0", false).await.unwrap();
        settings.remote_check_enabled = false;
        mgr.check_updates(&store, || Ok(settings.clone()), "1.0.0", true).await.unwrap();
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 1);
        settings.remote_check_enabled = true;
        settings.check_interval_hours = 6;
        mgr.check_updates(&store, || Ok(settings.clone()), "1.0.0", false).await.unwrap();
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 2);
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

async fn test_server(body: &[u8]) -> (String, Arc<AtomicUsize>, tokio::task::JoinHandle<()>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    let hits = Arc::new(AtomicUsize::new(0));
    let body = body.to_vec();
    let count = hits.clone();
    let task = tokio::spawn(async move {
        while let Ok((mut socket, _)) = listener.accept().await {
            let _ = socket.read(&mut [0; 2048]).await;
            count.fetch_add(1, AtomicOrdering::SeqCst);
            let header = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
            let _ = socket.write_all(header.as_bytes()).await;
            let _ = socket.write_all(&body).await;
        }
    });
    (base, hits, task)
}

#[test]
fn stage_b_cancel_responds_before_a_busy_install_releases_the_store() {
    tauri::async_runtime::block_on(async {
        let (root, manager) = super::super::tests::test_manager();
        let (base, hits, server) = test_server(b"hello").await;
        let doc = serde_json::from_value(serde_json::json!({
            "schemaVersion":1,"catalogId":"test","title":"Test",
            "modules":[{"id":"demo","label":"Demo","versions":[{
                "version":"1.0.0","bytes":5,"sha256":format!("{:x}", Sha256::digest(b"hello")),
                "fileName":"demo.ndpkg","downloadUrl":format!("{base}/demo.ndpkg")
            }]}]
        })).unwrap();
        manager.catalog_mgr.cache.lock().unwrap().entries
            .entry(OFFICIAL_SOURCE_ID.into()).or_default().document = Some(doc);

        // A separate installer owns the lock. The timeout only guards against a deadlock.
        let store = manager.store.clone();
        let (acquired, ready) = tokio::sync::oneshot::channel();
        let (release, wait) = std::sync::mpsc::channel();
        let installer = std::thread::spawn(move || {
            let _guard = store.lock().unwrap();
            acquired.send(()).unwrap();
            wait.recv_timeout(std::time::Duration::from_secs(5)).is_ok()
        });
        ready.await.unwrap();
        let mut phases = Vec::new();
        {
            let request = manager.catalog_download_module(
                "waiting".into(), OFFICIAL_SOURCE_ID, "demo", "1.0.0", false,
                |event| phases.push(event.phase),
            );
            futures_util::pin_mut!(request);
            assert!(futures_util::poll!(request.as_mut()).is_pending());
            let body = tauri::ipc::InvokeBody::Json(serde_json::json!({"downloadId":"waiting"}));
            let started = std::time::Instant::now();
            crate::validate_command_request("main", &["main"], &body, &["downloadId"]).unwrap();
            assert!(manager.catalog_cancel_download("waiting"));
            let accepted = started.elapsed();
            assert!(request.await.is_err());
            eprintln!("cancel backend accepted in {accepted:?}, finished in {:?}", started.elapsed());
        }
        release.send(()).expect("cancel must not wait for the store lock");
        assert!(installer.join().unwrap());
        assert_eq!(phases, ["cancelled"]);
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 0);
        assert!(!manager.catalog_cancel_download("waiting"));
        manager.shutdown().await.unwrap();
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn step5_download_cache_isolates_version_digest_and_legacy_files() {
    tauri::async_runtime::block_on(async {
        let (mgr, root, server) = step2_download_fixture().await;
        let updates = mgr.app_updates_dir();
        fs::create_dir_all(&updates).unwrap();
        let legacy = updates.join("example.exe");
        fs::write(&legacy, b"prior").unwrap();
        let hello = format!("{:x}", Sha256::digest(b"hello"));
        let first = mgr.download_app_asset("first".into(), "1.1.0", "setup", |_| {}).await.unwrap();
        let first_path = updates.join("1.1.0").join(&hello).join("example.exe");
        assert_eq!(PathBuf::from(first.file_path), first_path);
        assert_eq!(fs::read(&legacy).unwrap(), b"prior");
        assert_eq!(fs::read(&first_path).unwrap(), b"hello");
        assert!(mgr.verify_revealable_app_asset(&legacy.to_string_lossy()).is_ok());
        let (new_url, _, second_server) = test_server(b"other").await;
        let other = format!("{:x}", Sha256::digest(b"other"));
        for version in ["1.1.0", "1.2.0"] {
            {
                let mut cache = mgr.cache.lock().unwrap();
                let app = cache.entries.get_mut(OFFICIAL_SOURCE_ID).unwrap().document.as_mut().unwrap().app.as_mut().unwrap();
                app.latest = version.into();
                app.assets[0].sha256 = other.clone();
                app.assets[0].url = format!("{new_url}/new");
            }
            let result = mgr.download_app_asset("next".into(), version, "setup", |_| {}).await.unwrap();
            assert_eq!(PathBuf::from(&result.file_path), updates.join(version).join(&other).join("example.exe"));
            assert_eq!(fs::read(&result.file_path).unwrap(), b"other");
            assert!(mgr.verify_revealable_app_asset(&result.file_path).is_ok());
        }
        assert_eq!(fs::read(&first_path).unwrap(), b"hello");
        assert_eq!(fs::read(&legacy).unwrap(), b"prior");
        server.abort();
        second_server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn step5_download_rejects_untrusted_cache_components() {
    tauri::async_runtime::block_on(async {
        let (mgr, root, server) = step2_download_fixture().await;
        for (version, digest) in [("../escape", format!("{:x}", Sha256::digest(b"hello"))), ("1.1.0", "../escape".into())] {
            {
                let mut cache = mgr.cache.lock().unwrap();
                let app = cache.entries.get_mut(OFFICIAL_SOURCE_ID).unwrap().document.as_mut().unwrap().app.as_mut().unwrap();
                app.latest = version.into();
                app.assets[0].sha256 = digest;
            }
            let mut phases = Vec::new();
            assert!(mgr.download_app_asset("id".into(), version, "setup", |e| phases.push(e.phase)).await.is_err());
            assert!(phases.is_empty());
        }
        assert!(!root.join("escape").exists());
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn step5_download_reveal_does_not_expose_temporary_or_private_entries() {
    let root = std::env::temp_dir().join(format!("catalog-reveal-{}", uuid::Uuid::new_v4()));
    let mgr = CatalogManager::new(root.clone());
    for name in ["old.part", "private/file.exe", ".receive-123/file.part"] {
        let path = mgr.app_updates_dir().join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(&path, b"private").unwrap();
        assert!(mgr.verify_revealable_app_asset(&path.to_string_lossy()).is_err());
        assert_eq!(fs::read(&path).unwrap(), b"private");
    }
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn step5_download_never_reuses_a_hard_link_to_unrelated_bytes() {
    tauri::async_runtime::block_on(async {
        let (mgr, root, server) = step2_download_fixture().await;
        let user_file = root.join("personal");
        fs::write(&user_file, b"hello").unwrap();
        let cached = step5_asset_dir(&mgr).join("example.exe");
        fs::create_dir_all(cached.parent().unwrap()).unwrap();
        fs::hard_link(&user_file, &cached).unwrap();
        let result = mgr.download_app_asset("id".into(), "1.1.0", "setup", |e| {
            assert_ne!(e.phase, "downloading", "a known hard-link alias must stop before the request");
        }).await;
        assert!(result.is_err());
        assert!(mgr.verify_revealable_app_asset(&cached.to_string_lossy()).is_err());
        assert_eq!(fs::read(&user_file).unwrap(), b"hello");
        assert_eq!(fs::read(&cached).unwrap(), b"hello");
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

fn step5_asset_dir(mgr: &CatalogManager) -> PathBuf {
    mgr.app_updates_dir().join("1.1.0").join(format!("{:x}", Sha256::digest(b"hello")))
}

fn active_part(parent: &std::path::Path) -> PathBuf {
    let directory = fs::read_dir(parent).unwrap().flatten().map(|entry| entry.path())
        .find(|p| p.is_dir() && p.file_name().unwrap().to_string_lossy().starts_with(".receive-")).unwrap();
    let file = fs::read_dir(directory).unwrap().next().unwrap().unwrap().path();
    assert_eq!(file.extension().unwrap(), "part");
    file
}

#[test]
fn step2_asset_conflicts_never_replace_existing_or_racing_files() {
    tauri::async_runtime::block_on(async {
        let (mgr, root, server) = step2_download_fixture().await;
        let target = step5_asset_dir(&mgr).join("example.exe");
        fs::create_dir_all(target.parent().unwrap()).unwrap();
        for existing in [true, false] {
            if existing { fs::write(&target, b"prior").unwrap(); }
            let result = mgr.download_app_asset("conflict".into(), "1.1.0", "setup", |ev| {
                if !existing && ev.phase == "installing" { fs::write(&target, b"prior").unwrap(); }
            }).await;
            assert_eq!(fs::read(&target).unwrap(), b"prior");
            assert!(result.unwrap_err().contains("CONFLICT"));
            fs::remove_file(&target).unwrap();
        }
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

async fn step2_download_fixture() -> (CatalogManager, PathBuf, tokio::task::JoinHandle<()>) {
    let root = std::env::temp_dir().join(format!("catalog-step2-{}", uuid::Uuid::new_v4()));
    fs::create_dir_all(&root).unwrap();
    let mgr = CatalogManager::new(root.clone());
    let (base, _, server) = test_server(b"hello").await;
    let doc = serde_json::from_value(serde_json::json!({
        "schemaVersion":1,"catalogId":"test","title":"Test",
        "app":{"latest":"1.1.0","publishedAt":1,"assets":[{"kind":"setup","fileName":"example.exe",
            "target":"windows-x64","url":format!("{base}/a"),"sha256":format!("{:x}", Sha256::digest(b"hello")),"bytes":5}]},
        "modules":[]
    })).unwrap();
    mgr.cache.lock().unwrap().entries.entry(OFFICIAL_SOURCE_ID.into()).or_default().document = Some(doc);
    (mgr, root, server)
}

#[test]
fn step2_cancel_never_removes_a_recreated_part_file() {
    tauri::async_runtime::block_on(async {
        let (mgr, root, server) = step2_download_fixture().await;
        let dir = step5_asset_dir(&mgr);
        let mut replacement = None;
        let result = mgr.download_app_asset("cancel".into(), "1.1.0", "setup", |ev| {
            if ev.phase == "verifying" {
                let temp = active_part(&dir);
                if fs::rename(&temp, dir.join("moved")).is_ok() {
                    fs::write(&temp, b"replacement").unwrap();
                    replacement = Some(temp);
                }
                assert!(mgr.cancel_download("cancel"));
            }
        }).await;
        assert!(result.is_err());
        if let Some(file) = replacement {
            assert_eq!(fs::read(file).unwrap(), b"replacement");
        } else {
            assert_eq!(fs::read_dir(dir).unwrap().count(), 0);
        }
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
#[cfg(windows)]
fn step2_redirected_updates_directory_stays_untouched() {
    tauri::async_runtime::block_on(async {
        use std::os::windows::process::CommandExt;
        let (mgr, root, server) = step2_download_fixture().await;
        let outside = root.join("outside");
        fs::create_dir(&outside).unwrap();
        let dir = mgr.app_updates_dir();
        let status = std::process::Command::new("powershell.exe")
            .args(["-NoProfile", "-NonInteractive", "-Command",
                "New-Item -ItemType Junction -Path $env:TEST_LINK -Target $env:TEST_OUTSIDE -ErrorAction Stop | Out-Null"])
            .env("TEST_LINK", &dir).env("TEST_OUTSIDE", &outside).creation_flags(0x08000000).status().unwrap();
        assert!(status.success());
        let result = mgr.download_app_asset("redirect".into(), "1.1.0", "setup", |_| {}).await;
        let count = fs::read_dir(&outside).unwrap().count();
        fs::remove_dir(&dir).unwrap();
        server.abort();
        fs::remove_dir_all(root).unwrap();
        assert_eq!(count, 0);
        assert!(result.is_err());
    });
}

#[test]
fn stage_b_download_id_lifetime_and_commit_boundaries() {
    tauri::async_runtime::block_on(async {
        let root = std::env::temp_dir().join(format!("catalog-download-{}", uuid::Uuid::new_v4()));
        let store = Arc::new(Mutex::new(Store::new(root.clone(), &root.join("none")).unwrap()));
        let mgr = CatalogManager::new(root.clone());
        let (base, hits, server) = test_server(b"hello").await;
        let sha = format!("{:x}", Sha256::digest(b"hello"));
        let doc = serde_json::from_value(serde_json::json!({
            "schemaVersion":1,"catalogId":"test","title":"Test",
            "app":{"latest":"1.1.0","publishedAt":1,"assets":[{"kind":"setup","fileName":"example.exe",
                "target":"windows-x64","url":format!("{base}/a"),"sha256":sha,"bytes":5}]},
            "modules":[{"id":"demo","label":"Demo","versions":[{
                "version":"1.0.0","bytes":5,"sha256":sha,
                "fileName":"demo.ndpkg","downloadUrl":format!("{base}/m")
            }]}]
        })).unwrap();
        mgr.cache.lock().unwrap().entries.entry(OFFICIAL_SOURCE_ID.into()).or_default().document = Some(doc);
        let staging = root.join("module-packages/staging");
        fs::write(&staging, "block").unwrap();
        let mut phases = Vec::new();
        assert!(mgr.download_module("fail".into(), OFFICIAL_SOURCE_ID, "demo", "1.0.0", false,
            &store, |ev| phases.push(ev.phase)).await.is_err());
        assert!(!mgr.cancel_download("fail"));
        assert_eq!(phases, ["failed"]);
        for id in ["", "bad/id", &"x".repeat(129)] {
            assert!(mgr.download_app_asset(id.into(), "1.1.0", "setup", |_| {}).await.is_err());
        }
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 0);
        let updates = step5_asset_dir(&mgr);
        fs::create_dir_all(&updates).unwrap();
        let old = updates.join("example.exe");
        fs::write(&old, b"prior").unwrap();
        let mut progress = Vec::new();
        let first = mgr.download_app_asset("job".into(), "1.1.0", "setup", |ev| {
            if ev.phase == "verifying" { assert!(mgr.cancel_download("job")); }
            progress.push(ev.phase);
        });
        let duplicate = mgr.download_app_asset("job".into(), "1.1.0", "setup", |_| {});
        let (a,b) = futures_util::future::join(first, duplicate).await;
        assert!(b.unwrap_err().contains("DUPLICATE"));
        assert!(a.is_err());
        assert_eq!(progress.first().unwrap(), "downloading");
        assert!(progress.ends_with(&["verifying".into(), "cancelled".into()]));
        assert_eq!(fs::read(&old).unwrap(), b"prior");
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 1);

        let mut phases = Vec::new();
        let broken = mgr.download_app_asset("broken".into(), "1.1.0", "setup", |ev| {
            if ev.phase == "verifying" {
                let part = active_part(&updates);
                // Windows denies mutation while the verified handle is held.
                #[cfg(windows)]
                assert_eq!(fs::remove_file(&part).unwrap_err().raw_os_error(), Some(32));
                #[cfg(not(windows))]
                fs::remove_file(&part).unwrap();
            }
            phases.push(ev.phase);
        }).await;
        assert!(broken.is_err());
        assert_eq!(phases.last().unwrap(), "failed");
        assert_eq!(fs::read(&old).unwrap(), b"prior");
        assert_eq!(fs::read_dir(&updates).unwrap().count(), 1);
        // A wrong SHA must not clobber the old installer or retain a temporary file.
        let set_digest = |value: String| {
            let mut cache = mgr.cache.lock().unwrap();
            let doc = cache.entries.get_mut(OFFICIAL_SOURCE_ID).unwrap().document.as_mut().unwrap();
            doc.app.as_mut().unwrap().assets[0].sha256 = value;
        };
        set_digest("f".repeat(64));
        let mut failed = Vec::new();
        let bad = mgr.download_app_asset("sha".into(), "1.1.0", "setup", |ev| failed.push(ev.phase)).await;
        assert!(bad.unwrap_err().contains("DIGEST_MISMATCH"));
        assert_eq!(failed.last().unwrap(), "failed");
        assert!(!mgr.cancel_download("sha"));
        assert_eq!(fs::read(&old).unwrap(), b"prior");
        assert_eq!(fs::read_dir(&updates).unwrap().count(), 1);
        set_digest(sha.clone());
        let replaced = mgr.download_app_asset("replace".into(), "1.1.0", "setup", |ev| {
            if ev.phase == "verifying" {
                let part = active_part(&updates);
                #[cfg(windows)]
                assert_eq!(fs::write(&part, b"other").unwrap_err().raw_os_error(), Some(32));
                #[cfg(not(windows))]
                fs::write(&part, b"other").unwrap();
            }
        }).await;
        #[cfg(windows)]
        assert!(replaced.unwrap_err().contains("APP_ASSET_CONFLICT"));
        #[cfg(not(windows))]
        assert!(replaced.unwrap_err().contains("DIGEST_MISMATCH"));
        assert_eq!(fs::read(&old).unwrap(), b"prior");
        // An unrelated older file is a conflict. Successful delivery requires a free name.
        fs::rename(&old, updates.join("prior.exe")).unwrap();
        let result = mgr.download_app_asset("job".into(), "1.1.0", "setup", |ev| {
            if ev.phase == "installing" { assert!(!mgr.cancel_download("job")); }
        }).await.unwrap();
        assert_eq!(result.sha256, sha);
        assert_eq!(fs::read(&old).unwrap(), b"hello");
        assert!(!mgr.cancel_download("job"));
        let before = hits.load(AtomicOrdering::SeqCst);
        let mut events = Vec::new();
        mgr.download_app_asset("job".into(), "1.1.0", "setup", |e| events.push(e.phase)).await.unwrap();
        assert_eq!(events, ["done"]);
        assert_eq!(hits.load(AtomicOrdering::SeqCst), before);
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn catalog_fetch_etag_download_verify_and_source_pinning_work_end_to_end() {
    tauri::async_runtime::block_on(async {
    let root = std::env::temp_dir().join(format!("opendesk-catalog-{}", uuid::Uuid::new_v4()));
    fs::create_dir_all(&root).unwrap();
    let store = Arc::new(Mutex::new(
        Store::new(root.clone(), &root.join("no-bundled")).unwrap(),
    ));
    let (pkg_100, sha_100) = make_ndpkg_bytes("alpha", "Alpha", "1.0.0", 1);
    let (pkg_110, sha_110) = make_ndpkg_bytes("alpha", "Alpha", "1.1.0", 1);
    let (pkg_spoof, sha_spoof) = make_ndpkg_bytes("evil", "Evil", "9.9.9", 1);
    let (pkg_personal, sha_personal) = make_ndpkg_bytes("alpha", "Alpha Fork", "2.0.0", 1);

    let hits = Arc::new(AtomicUsize::new(0));
    let mut routes: HashMap<String, (Vec<u8>, &'static str, Option<String>)> = HashMap::new();
    // Placeholder first, we'll fill base URL after bind? We bind first by constructing listener directly.
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    // Spawn via helper with known routes after bind using two-step route swap:
    let (base_url, server_handle) = {
        // Use Arc<Mutex<routes>> so we can populate exact URLs with actual bound port
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let base = format!("http://127.0.0.1:{}", addr.port());
        let official_doc = serde_json::json!({
            "schemaVersion": 1,
            "catalogId": "mokudesk-official",
            "title": "Official Test",
            "generatedAt": 1797312000,
            "app": {
                "latest": "9.9.0",
                "publishedAt": 1797312000,
                "releaseUrl": format!("{base}/releases/v9.9.0"),
                "changelog": "Big release",
                "assets": [
                    {
                        "kind": "setup",
                        "target": "windows-x64",
                        "fileName": "MokuDesk_9.9.0_x64-setup.exe",
                        "url": format!("{base}/setup.exe"),
                        "bytes": 5,
                        "sha256": format!("{:x}", Sha256::digest(b"hello"))
                    }
                ]
            },
            "modules": [
                {
                    "id": "alpha",
                    "label": "Alpha",
                    "versions": [
                        {
                            "version": "1.1.0",
                            "channel": "stable",
                            "publishedAt": 1797312000,
                            "hostApi": 1,
                            "dataSchema": 1,
                            "target": "windows-x64",
                            "fileName": "alpha-1.1.0.ndpkg",
                            "downloadUrl": format!("{base}/alpha-1.1.0.ndpkg"),
                            "bytes": pkg_110.len(),
                            "sha256": sha_110
                        },
                        {
                            "version": "1.0.0",
                            "channel": "stable",
                            "publishedAt": 1797311000,
                            "hostApi": 1,
                            "dataSchema": 1,
                            "target": "windows-x64",
                            "fileName": "alpha-1.0.0.ndpkg",
                            "downloadUrl": format!("{base}/alpha-1.0.0.ndpkg"),
                            "bytes": pkg_100.len(),
                            "sha256": sha_100
                        }
                    ]
                },
                {
                    "id": "spoofed",
                    "label": "Spoofed",
                    "versions": [
                        {
                            "version": "1.0.0",
                            "channel": "stable",
                            "publishedAt": 1797312000,
                            "hostApi": 1,
                            "dataSchema": 1,
                            "target": "windows-x64",
                            "fileName": "spoofed-1.0.0.ndpkg",
                            "downloadUrl": format!("{base}/spoof.ndpkg"),
                            "bytes": pkg_spoof.len(),
                            "sha256": sha_spoof
                        }
                    ]
                }
            ]
        });
        let personal_doc = serde_json::json!({
            "schemaVersion": 1,
            "catalogId": "alice-personal",
            "title": "Alice Personal",
            "generatedAt": 1797312000,
            "modules": [
                {
                    "id": "alpha",
                    "label": "Alpha Fork",
                    "versions": [
                        {
                            "version": "2.0.0",
                            "channel": "stable",
                            "publishedAt": 1797313000,
                            "hostApi": 1,
                            "dataSchema": 1,
                            "target": "windows-x64",
                            "fileName": "alpha-2.0.0.ndpkg",
                            "downloadUrl": format!("{base}/alpha-2.0.0.ndpkg"),
                            "bytes": pkg_personal.len(),
                            "sha256": sha_personal
                        }
                    ]
                }
            ]
        });
        routes.insert("/official.json".into(), (serde_json::to_vec(&official_doc).unwrap(), "application/json", Some("\"etag-v1\"".into())));
        routes.insert("/personal.json".into(), (serde_json::to_vec(&personal_doc).unwrap(), "application/json", Some("\"etag-p1\"".into())));
        routes.insert("/alpha-1.0.0.ndpkg".into(), (pkg_100.clone(), "application/octet-stream", None));
        routes.insert("/alpha-1.1.0.ndpkg".into(), (pkg_110.clone(), "application/octet-stream", None));
        routes.insert("/alpha-2.0.0.ndpkg".into(), (pkg_personal.clone(), "application/octet-stream", None));
        routes.insert("/spoof.ndpkg".into(), (pkg_spoof.clone(), "application/octet-stream", None));
        routes.insert("/setup.exe".into(), (b"hello".to_vec(), "application/octet-stream", None));
        let _ = port;
        let routes = Arc::new(routes);
        let hits = hits.clone();
        let handle = tokio::spawn(async move {
            loop {
                let Ok((mut sock, _)) = listener.accept().await else { break };
                let routes = routes.clone();
                let hits = hits.clone();
                tokio::spawn(async move {
                    let mut buf = vec![0u8; 8192];
                    let n = sock.read(&mut buf).await.unwrap_or(0);
                    let req = String::from_utf8_lossy(&buf[..n]);
                    let path = req.lines().next().and_then(|l| l.split_whitespace().nth(1)).unwrap_or("/");
                    let inm = req.lines().find_map(|l| {
                        let (k, v) = l.split_once(':')?;
                        k.eq_ignore_ascii_case("if-none-match").then(|| v.trim().to_owned())
                    });
                    hits.fetch_add(1, AtomicOrdering::SeqCst);
                    if let Some((body, ct, etag)) = routes.get(path) {
                        if let (Some(r), Some(s)) = (inm, etag) {
                            if r == *s {
                                let _ = sock.write_all(format!("HTTP/1.1 304 Not Modified\r\nETag: {s}\r\nConnection: close\r\n\r\n").as_bytes()).await;
                                return;
                            }
                        }
                        let etag_h = etag.as_ref().map(|t| format!("ETag: {t}\r\n")).unwrap_or_default();
                        let _ = sock.write_all(format!("HTTP/1.1 200 OK\r\nContent-Type: {ct}\r\nContent-Length: {}\r\n{etag_h}Connection: close\r\n\r\n", body.len()).as_bytes()).await;
                        let _ = sock.write_all(body).await;
                    } else {
                        let _ = sock.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await;
                    }
                });
            }
        });
        (base, handle)
    };

    let mgr = CatalogManager::new(root.clone());
    let mut settings = PackageUpdateSettings::default();
    settings.official_catalog_url = Some(format!("{base_url}/official.json"));
    settings.sources.push(RemotePluginSource {
        id: "alice".into(),
        name: "Alice".into(),
        kind: RemoteSourceKind::Catalog,
        url: format!("{base_url}/personal.json"),
        enabled: true,
    });

    // 1. Initial check fetches both catalogs & reports app update 1.6.0 -> 9.9.0
    let rep1 = mgr.check_updates(&store, || Ok(settings.clone()), "1.6.0", false).await.unwrap();
    assert!(!rep1.from_cache);
    assert!(rep1.app_update.as_ref().unwrap().has_update);
    assert_eq!(rep1.sources.len(), 2);
    let hits_after_first = hits.load(AtomicOrdering::SeqCst);
    assert_eq!(hits_after_first, 2);

    // 2. Non-forced check within TTL serves purely from cache (0 HTTP requests)
    let rep_cached = mgr.check_updates(&store, || Ok(settings.clone()), "1.6.0", false).await.unwrap();
    assert!(rep_cached.from_cache);
    assert_eq!(hits.load(AtomicOrdering::SeqCst), hits_after_first);

    // 3. Forced check sends ETag and receives 304 Not Modified while keeping full catalog
    let rep_forced = mgr.check_updates(&store, || Ok(settings.clone()), "1.6.0", true).await.unwrap();
    assert_eq!(rep_forced.sources[0].modules.len(), 2);

    // 4. Download & install official alpha 1.0.0 -> verifies SHA-256 + binds origin_source_id="official"
    let receipt = mgr
        .download_module("dl-1".into(), OFFICIAL_SOURCE_ID, "alpha", "1.0.0", false, &store, |_| {})
        .await
        .unwrap();
    assert_eq!(receipt.status, "installed");

    // 5. Re-evaluate: official alpha 1.1.0 is an update; personal alpha 2.0.0 is flagged as source_conflict!
    let rep2 = mgr.check_updates(&store, || Ok(settings.clone()), "1.6.0", false).await.unwrap();
    assert_eq!(rep2.available_updates.len(), 1);
    assert_eq!(rep2.available_updates[0].source_id, OFFICIAL_SOURCE_ID);
    assert_eq!(rep2.available_updates[0].latest_version, "1.1.0");
    let personal_alpha = &rep2.sources[1].modules[0];
    assert!(personal_alpha.source_conflict);
    assert_eq!(personal_alpha.status, "source_conflict");

    // 6. Attempting to download personal alpha without explicit override is rejected!
    assert!(mgr
        .download_module("dl-conflict".into(), "alice", "alpha", "2.0.0", false, &store, |_| {})
        .await
        .unwrap_err()
        .contains("SOURCE_PINNING_CONFLICT"));

    // 7. Spoofed archive (catalog claims spoofed@1.0.0, zip manifest says evil@9.9.9) is rejected!
    let spoof_err = mgr
        .download_module("dl-spoof".into(), OFFICIAL_SOURCE_ID, "spoofed", "1.0.0", false, &store, |_| {})
        .await
        .unwrap_err();
    assert!(spoof_err.contains("PACKAGE_IDENTITY_MISMATCH"));

    // 8. Official app setup installer downloads & verifies SHA-256 cleanly
    let app_dl = mgr
        .download_app_asset("dl-app".into(), "9.9.0", "setup", |_| {})
        .await
        .unwrap();
    assert_eq!(app_dl.bytes, 5);
    assert!(mgr.verify_revealable_app_asset(&app_dl.file_path).is_ok());
    assert!(mgr.verify_revealable_app_asset(&root.join("outside.txt").to_string_lossy()).is_err());

    server_handle.abort();
    let _ = fs::remove_dir_all(root);
    });
}
