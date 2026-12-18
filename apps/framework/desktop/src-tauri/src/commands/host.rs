use super::validate_host_request;
use crate::{companion_smoke, module_smoke, AppState};
use serde_json::{json, Value};
use std::sync::atomic::Ordering;
use tauri::State;

#[tauri::command]
pub(crate) async fn host_info(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("host_info", window.label(), request.body())?;
    Ok(json!({
        "appVersion": env!("CARGO_PKG_VERSION"), "platform": std::env::consts::OS,
        "architecture": std::env::consts::ARCH, "dataDir": state.data_root,
        "workerState": state.worker.state().await, "packaged": !cfg!(debug_assertions),
        "moduleSmoke": state.module_smoke
    }))
}

#[tauri::command]
pub(crate) fn window_start_drag(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may drag itself.".into());
    }
    window.start_dragging().map_err(|e| e.to_string())
}
#[tauri::command]
pub(crate) fn window_minimize(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may minimize itself.".into());
    }
    window.minimize().map_err(|e| e.to_string())
}
#[tauri::command]
pub(crate) fn window_toggle_maximize(window: tauri::WebviewWindow) -> Result<bool, String> {
    if window.label() != "main" {
        return Err("Only the main window may toggle maximize.".into());
    }
    let maximized = window.is_maximized().map_err(|e| e.to_string())?;
    if maximized {
        window.unmaximize().map_err(|e| e.to_string())?;
        Ok(false)
    } else {
        window.maximize().map_err(|e| e.to_string())?;
        Ok(true)
    }
}
#[tauri::command]
pub(crate) fn window_is_maximized(window: tauri::WebviewWindow) -> Result<bool, String> {
    if window.label() != "main" {
        return Err("Only the main window may query maximize state.".into());
    }
    window.is_maximized().map_err(|e| e.to_string())
}
#[tauri::command]
pub(crate) fn window_close(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may close itself.".into());
    }
    window.close().map_err(|e| e.to_string())
}

#[tauri::command]
pub(crate) async fn worker_call(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    method: String,
    params: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("worker_call", window.label(), request.body())?;
    state.worker.call(&method, params).await
}
#[tauri::command]
pub(crate) async fn worker_stop(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("worker_stop", window.label(), request.body())?;
    state.worker.stop().await
}

// A real WebView must call this after Vue mounts. No worker is started in normal mode.
#[tauri::command]
pub(crate) async fn frontend_ready(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("frontend_ready", window.label(), request.body())?;
    state
        .diagnostics
        .record("info", "frontend.ready", "Vue mounted and IPC connected");
    if state.companion_smoke && !state.companion_smoke_started.swap(true, Ordering::SeqCst) {
        tauri::async_runtime::spawn(companion_smoke::run(app.clone()));
        return Ok(());
    }
    if state.module_smoke && !state.module_smoke_started.swap(true, Ordering::SeqCst) {
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            module_smoke::run(app).await;
        });
    }
    if state.smoke_test {
        let result = async {
            let settings = state.settings.load()?;
            state.settings.save(settings.clone())?;
            if state.settings.load()? != settings { return Err("Settings round trip failed".into()); }
            let first = state.worker.call("runtime.ping", json!({})).await?;
            let ai = state.worker.call("ai.settings.get", json!({})).await?;
            if !ai["configured"].is_boolean() || !ai["provider"].is_string() {
                return Err("Shared AI settings response is invalid".into());
            }
            let rejected = state.worker.call("runtime.ping", json!({"invalid":true})).await;
            if rejected.is_ok() || state.worker.state().await != "running" { return Err("Remote validation error did not preserve healthy worker".into()); }
            state.worker.stop().await?;
            let second = state.worker.call("runtime.ping", json!({})).await?;
            state.worker.stop().await?;
            Ok::<Value, String>(json!({"status":"passed","frontendMounted":true,"ipc":true,"settingsRoundTrip":true,"sharedAiSettings":true,"workerFirst":first,"workerRestart":second,"workerStopped":state.worker.state().await}))
        }.await;
        let report = match &result {
            Ok(value) => value.clone(),
            Err(error) => json!({"status":"failed","error":error}),
        };
        let report_path = state.data_root.join("smoke-result.json");
        std::fs::write(
            &report_path,
            serde_json::to_vec_pretty(&report).map_err(|e| e.to_string())?,
        )
        .map_err(|e| e.to_string())?;
        state.exiting.store(true, Ordering::SeqCst);
        app.exit(if result.is_ok() { 0 } else { 1 });
    }
    Ok(())
}
