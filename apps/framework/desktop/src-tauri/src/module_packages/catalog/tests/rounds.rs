use super::*;
use std::{cell::Cell, time::Instant};

// Measure when the first complete catalog has decoded and passed validation.
// The IPC returns only after the entire ordered report is assembled.
tokio::task_local! {
    static FIRST_DOCUMENT: Cell<Option<Instant>>;
}

pub(in super::super) fn note_valid_document() {
    let _ = FIRST_DOCUMENT.try_with(|first| {
        if first.get().is_none() {
            first.set(Some(Instant::now()));
        }
    });
}

fn setup() -> (PathBuf, Arc<Mutex<Store>>, Arc<CatalogManager>) {
    let root = std::env::temp_dir().join(format!("catalog-round-{}", uuid::Uuid::new_v4()));
    let store = Arc::new(Mutex::new(Store::new(root.clone(), &root.join("none")).unwrap()));
    let mgr = Arc::new(CatalogManager::new(root.clone()));
    (root, store, mgr)
}

fn personal(base: &str, id: &str) -> RemotePluginSource {
    RemotePluginSource {
        id: id.into(),
        name: id.into(),
        kind: RemoteSourceKind::Catalog,
        url: format!("{base}/{id}"),
        enabled: true,
    }
}

const BODY: &[u8] = br#"{"schemaVersion":1,"catalogId":"demo","title":"Demo","modules":[]}"#;

#[test]
fn mixed_sources_keep_priority_and_limit_concurrency() {
    tauri::async_runtime::block_on(async {
        let (root, store, mgr) = setup();
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let settings = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/slow")),
            sources: ["a", "b", "c", "bad"].map(|id| personal(&base, id)).into(),
            ..Default::default()
        };
        let parallel = Arc::new(AtomicUsize::new(0));
        let peak = Arc::new(AtomicUsize::new(0));
        let max = peak.clone();
        let server = tokio::spawn(async move {
            while let Ok((mut socket, _)) = listener.accept().await {
                let parallel = parallel.clone();
                let peak = max.clone();
                tokio::spawn(async move {
                    let mut buf = [0; 2048];
                    let n = socket.read(&mut buf).await.unwrap();
                    let req = String::from_utf8_lossy(&buf[..n]);
                    let url = req.split_whitespace().nth(1).unwrap();
                    let concurrent = parallel.fetch_add(1, AtomicOrdering::SeqCst) + 1;
                    peak.fetch_max(concurrent, AtomicOrdering::SeqCst);
                    let (ms, code) = match url {
                        "/slow" => (240, "200 OK"),
                        "/bad" => (80, "503 Unavailable"),
                        _ => (40, "200 OK"),
                    };
                    tokio::time::sleep(Duration::from_millis(ms)).await;
                    parallel.fetch_sub(1, AtomicOrdering::SeqCst);
                    let response = format!("HTTP/1.1 {code}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", BODY.len());
                    socket.write_all(response.as_bytes()).await.unwrap();
                    socket.write_all(BODY).await.unwrap();
                });
            }
        });
        for _ in 0..3 {
            FIRST_DOCUMENT.scope(Cell::new(None), async {
                let start = Instant::now();
                let report = mgr.check_updates(&store, || Ok(settings.clone()), "1.8.0", true).await.unwrap();
                let elapsed = start.elapsed();
                let first = FIRST_DOCUMENT.with(|v| v.get().unwrap().duration_since(start));
                eprintln!("E02 first_valid={first:?} report={elapsed:?} peak={}", peak.load(AtomicOrdering::SeqCst));
                assert_eq!(report.sources.iter().map(|s| s.id.as_str()).collect::<Vec<_>>(),
                    ["official", "a", "b", "c", "bad"]);
                assert!(report.sources[..4].iter().all(|s| s.title.as_deref() == Some("Demo")));
                assert!(report.sources[4].last_error.as_ref().unwrap().contains("503"));
            }).await;
        }
        server.abort();
        fs::remove_dir_all(root).unwrap();
        assert!((2..=3).contains(&peak.load(AtomicOrdering::SeqCst)));
    });
}

#[test]
fn removed_sources_are_pruned_on_disk_before_return_even_when_offline() {
    tauri::async_runtime::block_on(async {
        let (root, store, mgr) = setup();
        let (base, hits, server) = test_server(BODY).await;
        let mut settings = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/one")),
            sources: vec![personal(&base, "deleted")],
            ..Default::default()
        };
        mgr.check_updates(&store, || Ok(settings.clone()), "1.8.0", true).await.unwrap();
        settings.sources.clear();
        settings.official_catalog_url = Some(format!("{base}/two"));
        settings.remote_check_enabled = false;
        mgr.check_updates(&store, || Ok(settings.clone()), "1.8.0", true).await.unwrap();
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 2);
        let reopened = CatalogManager::new(root.clone());
        let entries = reopened.cache.lock().unwrap().entries.clone();
        server.abort();
        fs::remove_dir_all(root).unwrap();
        assert!(entries.is_empty(), "stale sources survived a restart: {:?}", entries.keys());
    });
}

#[test]
fn delayed_response_cannot_undo_newer_source_settings() {
    tauri::async_runtime::block_on(async {
        let (root, store, mgr) = setup();
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let old = PackageUpdateSettings {
            official_catalog_url: Some(format!("http://{}/old", listener.local_addr().unwrap())),
            ..Default::default()
        };
        let old_manager = mgr.clone();
        let old_store = store.clone();
        let pending = tokio::spawn(async move {
            old_manager.check_updates(&old_store, || Ok(old), "1.8.0", true).await
        });
        let (mut delayed, _) = tokio::time::timeout(Duration::from_secs(5), listener.accept()).await.unwrap().unwrap();
        delayed.read(&mut [0; 2048]).await.unwrap();
        let (base, _, server) = test_server(BODY).await;
        let current = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/new")),
            sources: vec![personal(&base, "keep")],
            ..Default::default()
        };
        mgr.check_updates(&store, || Ok(current.clone()), "1.8.0", true).await.unwrap();
        // Superseding a check may have already closed its connection.
        let response = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", BODY.len());
        let _ = delayed.write_all(response.as_bytes()).await;
        let _ = delayed.write_all(BODY).await;
        let result = pending.await.unwrap();
        server.abort();
        let reopened = CatalogManager::new(root.clone());
        let entries = reopened.cache.lock().unwrap().entries.clone();
        fs::remove_dir_all(root).unwrap();
        assert_eq!(entries["official"].resolved_url, current.official_catalog_url.unwrap());
        assert!(entries.contains_key("keep"));
        assert_eq!(result.unwrap_err(), CHECK_SUPERSEDED);
    });
}

#[test]
fn switching_offline_stops_a_pending_check_without_starting_queued_sources() {
    tauri::async_runtime::block_on(async {
        let (root, store, mgr) = setup();
        let gate = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", gate.local_addr().unwrap());
        let (tail, hits, server) = test_server(BODY).await;
        let settings = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/first")),
            sources: vec![personal(&base, "second"), personal(&base, "third"), personal(&tail, "last")],
            ..Default::default()
        };
        let pending_manager = mgr.clone();
        let pending = tokio::spawn(async move {
            pending_manager.check_updates(&store, || Ok(settings), "1.8.0", true).await
        });
        let mut held = vec![];
        for _ in 0..3 {
            let (socket, _) = tokio::time::timeout(Duration::from_secs(5), gate.accept()).await.unwrap().unwrap();
            held.push(socket);
        }
        let preferences = crate::settings::SettingsStore::new(&root);
        mgr.edit_settings(|| preferences.save_remote_updates(false, 6, false, None)).unwrap();
        let result = tokio::time::timeout(Duration::from_secs(3), pending).await.unwrap().unwrap();
        assert_eq!(result.unwrap_err(), CHECK_SUPERSEDED);
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 0);
        assert!(!mgr.cache_path.exists());
        server.abort();
        fs::remove_dir_all(root).unwrap();
    });
}

#[test]
fn settings_change_during_store_wait_invalidates_an_already_cached_report() {
    let (root, store, mgr) = setup();
    let (base, _, server) = tauri::async_runtime::block_on(test_server(BODY));
    let held = store.lock().unwrap();
    let pending_manager = mgr.clone();
    let pending_store = store.clone();
    let pending = std::thread::spawn(move || {
        let settings = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/old")),
            ..Default::default()
        };
        tauri::async_runtime::block_on(pending_manager.check_updates(
            &pending_store, || Ok(settings), "1.8.0", true,
        ))
    });
    let deadline = Instant::now() + Duration::from_secs(5);
    while !mgr.cache.lock().unwrap().entries.contains_key(OFFICIAL_SOURCE_ID) {
        assert!(Instant::now() < deadline, "report did not reach the store");
        std::thread::sleep(Duration::from_millis(5));
    }
    let preferences = crate::settings::SettingsStore::new(&root);
    mgr.edit_settings(|| preferences.save_remote_updates(false, 6, false, None)).unwrap();
    drop(held);
    let result = pending.join().unwrap();
    server.abort();
    fs::remove_dir_all(root).unwrap();
    assert_eq!(result.unwrap_err(), CHECK_SUPERSEDED);
}

#[test]
fn failed_mirror_errors_do_not_follow_an_offline_url_change() {
    tauri::async_runtime::block_on(async {
        let (root, store, mgr) = setup();
        let (base, hits, server) = test_server(b"malformed").await;
        let mut settings = PackageUpdateSettings {
            official_catalog_url: Some(format!("{base}/old")),
            ..Default::default()
        };
        let failed = mgr.check_updates(&store, || Ok(settings.clone()), "1.8.0", true).await.unwrap();
        assert!(failed.sources[0].last_error.is_some());
        settings.official_catalog_url = Some(format!("{base}/new"));
        settings.remote_check_enabled = false;
        let offline = mgr.check_updates(&store, || Ok(settings), "1.8.0", true).await.unwrap();
        assert_eq!(hits.load(AtomicOrdering::SeqCst), 1);
        server.abort();
        fs::remove_dir_all(root).unwrap();
        assert!(offline.sources[0].last_error.is_none());
    });
}

#[test]
fn etag_is_sent_only_to_the_matching_mirror() {
    tauri::async_runtime::block_on(async {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let mirrors = vec![format!("{base}/primary"), format!("{base}/fallback")];
        let initial = CachedSourceEntry {
            etag: Some("\"saved\"".into()),
            resolved_url: mirrors[1].clone(),
            document: Some(serde_json::from_slice(BODY).unwrap()),
            ..Default::default()
        };
        let server = tokio::spawn(async move {
            let mut tags = Vec::new();
            for _ in 0..2 {
                let (mut socket, _) = listener.accept().await.unwrap();
                let mut buf = [0; 2048];
                let n = socket.read(&mut buf).await.unwrap();
                tags.push(String::from_utf8_lossy(&buf[..n]).to_ascii_lowercase().contains("if-none-match: \"saved\""));
                socket.write_all(b"HTTP/1.1 304 Not Modified\r\nConnection: close\r\n\r\n").await.unwrap();
            }
            tags
        });
        let (_, entry) = refresh_source(build_http_client(5).unwrap(), OFFICIAL_SOURCE_ID.to_owned(),
            true, RemoteSourceKind::Catalog, mirrors, initial, 111).await;
        assert_eq!(tokio::time::timeout(Duration::from_secs(3), server).await.unwrap().unwrap(), [false, true]);
        assert_eq!(entry.fetched_at, 111);
        assert!(entry.last_error.is_none());
        assert_eq!(entry.document.unwrap().title, "Demo");
    });
}
