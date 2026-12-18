//! Exercise a real, abrupt process exit. No production process or installed package participates.
use super::*;
use crate::managed_io::{self, WorkerKind};
use std::{
    os::windows::{fs::OpenOptionsExt, process::CommandExt},
    process::Command,
    time::{Duration, Instant},
};
use tokio::io::AsyncWriteExt;

fn child(root: &Path, role: &str) -> Command {
    let mut command = Command::new(std::env::current_exe().unwrap());
    command
        .creation_flags(0x08000000)
        .current_dir(root)
        .env("OPENDESK_TEST_CRASH_ROLE", role)
        .args([
            "--ignored",
            "--exact",
            "module_packages::tests::crash_recovery::fixture",
            "--nocapture",
        ]);
    command
}

fn reopen(root: &Path) -> ModuleManager {
    ModuleManager::new(
        root.join("data"),
        root.join("no-bundles"),
        Arc::new(Diagnostics::new(root)),
    )
    .unwrap()
}

async fn host(root: &Path) {
    let manager = reopen(root);
    let first = install(&manager, root, "demo", "1.0.0");
    manager.select("demo", "1.0.0", &first).await.unwrap();
    manager.set_enabled("demo", true).await.unwrap();
    ready(&manager, &manager.open("demo").await.unwrap()).await;
    let data = manager.store.lock().unwrap().module_data("demo");
    fs::write(data.join("user-data"), b"kept").unwrap();

    let next = install(&manager, root, "demo", "1.1.0");
    manager.select("demo", "1.1.0", &next).await.unwrap();
    // Leave the candidate open without confirming UI readiness.
    assert_eq!(manager.open("demo").await.unwrap()["version"], "1.1.0");

    // Deny registry replacement during a separate import. The package directory
    // and receipt have been published, but the durable intent is still pending.
    let registry = manager.store.lock().unwrap().root.join("registry.json");
    let _lock = fs::File::options()
        .read(true)
        .share_mode(1)
        .open(registry)
        .unwrap();
    let package = write_package(root, "demo", "1.2.0");
    {
        let mut store = manager.store.lock().unwrap();
        assert!(store.import_package(&package, "imported", None).is_err());
        assert_eq!(store.state.versions.len(), 2);
        assert_eq!(fs::read_dir(store.root.join("pending")).unwrap().count(), 1);
    }

    // The synthetic Worker accepts a real JSONL request and launches a child.
    // Both keep working even on stdin EOF so only closing the job reaps them.
    let mut worker = managed_io::spawn(
        &mut child(root, "worker").into(),
        WorkerKind::Module("demo".into()),
        Arc::new(Diagnostics::new(root)),
    )
    .await
    .unwrap();
    let request = managed_io::request_frame("1", "demo.work", json!({}))
        .unwrap()
        .unwrap();
    worker.stdin.write_all(&request).await.unwrap();
    tokio::time::sleep(Duration::from_secs(45)).await;
    panic!("test host was not interrupted");
}

#[test]
#[ignore = "bounded child roles invoked by abrupt_host_exit_recovers_publication_and_reaps_workers"]
fn fixture() {
    let root = std::env::current_dir().unwrap();
    assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
    assert!(root
        .file_name()
        .unwrap()
        .to_str()
        .unwrap()
        .starts_with("opendesk-module-lifecycle-"));
    let role = std::env::var("OPENDESK_TEST_CRASH_ROLE").unwrap();
    if role == "host" {
        return tauri::async_runtime::block_on(host(&root));
    }
    assert!(matches!(role.as_str(), "worker" | "descendant"));
    let _held = fs::File::options()
        .write(true)
        .create_new(true)
        .share_mode(0)
        .open(root.join(&role))
        .unwrap();
    if role == "worker" {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line).unwrap();
        assert_eq!(
            serde_json::from_str::<Value>(&line).unwrap()["method"],
            "demo.work"
        );
        child(&root, "descendant").status().unwrap();
    } else {
        std::thread::sleep(Duration::from_secs(45));
    }
}

fn locked(path: &Path) -> bool {
    match fs::File::open(path) {
        Ok(_) => false,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
        Err(e) if e.raw_os_error() == Some(32) => true, // ERROR_SHARING_VIOLATION
        Err(e) => panic!("unexpected fixture access error: {e}"),
    }
}

#[test]
fn abrupt_host_exit_recovers_publication_and_reaps_workers() {
    tauri::async_runtime::block_on(async {
        let (root, initial) = test_manager();
        drop(initial);
        let mut host = tokio::process::Command::from(child(&root, "host"))
            .kill_on_drop(true)
            .spawn()
            .unwrap();
        let files = ["worker", "descendant"].map(|name| root.join(name));
        let deadline = Instant::now() + Duration::from_secs(20);
        while !files.iter().all(|file| locked(file)) {
            assert!(
                host.try_wait().unwrap().is_none(),
                "fixture host exited early"
            );
            assert!(Instant::now() < deadline, "worker tree not ready");
            tokio::time::sleep(Duration::from_millis(25)).await;
        }
        host.kill().await.unwrap();
        assert!(!host.wait().await.unwrap().success());
        let deadline = Instant::now() + Duration::from_secs(5);
        while files.iter().any(|file| locked(file)) {
            assert!(
                Instant::now() < deadline,
                "a managed process survived host termination"
            );
            tokio::time::sleep(Duration::from_millis(25)).await;
        }

        let manager = reopen(&root);
        {
            let store = manager.store.lock().unwrap();
            assert_eq!(fs::read_dir(store.root.join("pending")).unwrap().count(), 0);
            assert_eq!(store.state.versions.len(), 3);
            assert_eq!(store.state.imports.len(), 3);
            assert_eq!(store.state.selections["demo"].version, "1.1.0");
            assert_eq!(store.state.confirmed["demo"].version, "1.0.0");
        }
        let retry = manager.open("demo").await.unwrap();
        manager
            .report_load_failed(retry["token"].as_str().unwrap(), "UI failed after restart")
            .await
            .unwrap();
        manager.shutdown().await.unwrap();
        drop(manager);

        let restored = reopen(&root);
        let session = restored.open("demo").await.unwrap();
        assert_eq!(session["version"], "1.0.0");
        ready(&restored, &session).await;
        let data = restored.store.lock().unwrap().module_data("demo");
        assert_eq!(fs::read(data.join("user-data")).unwrap(), b"kept");
        assert_eq!(restored.store.lock().unwrap().state.imports.len(), 3);
        restored.shutdown().await.unwrap();
        assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
        fs::remove_dir_all(root).unwrap();
    });
}
