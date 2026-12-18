use super::{
    complete_settings_change, record_settings_write, validate_command_request, validate_host_request,
};
use crate::{module_packages, module_surface, settings::Settings, AppState};
use serde_json::{json, Value};
use tauri::{Emitter, State};

#[tauri::command]
pub(crate) async fn modules_list(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_list", window.label(), request.body())?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog()
        .await
}

#[tauri::command]
pub(crate) async fn modules_import(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_import", window.label(), request.body())?;
    let selected = tauri::async_runtime::spawn_blocking(|| {
        rfd::FileDialog::new()
            .set_title("导入 MokuDesk 页签包")
            .add_filter("MokuDesk 页签包", &["ndpkg"])
            .pick_file()
    })
    .await
    .map_err(|e| e.to_string())?;
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    if let Some(path) = selected {
        manager.import_package(&path).await?;
    }
    let _ = app.emit("modules-changed", ());
    manager.catalog().await
}

#[tauri::command]
pub(crate) async fn modules_scan_updates(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    let custom_dirs = state.settings.load()?.package_updates.scan_directories;
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|path| path.parent().map(std::path::Path::to_path_buf));
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .scan_updates(exe_dir, custom_dirs)
        .await
}

#[tauri::command]
pub(crate) async fn modules_install_candidates(
    candidate_ids: Vec<String>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["candidateIds"],
    )?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .install_candidates(candidate_ids)
        .await;
    let _ = app.emit("modules-changed", ());
    result
}

#[tauri::command]
pub(crate) async fn modules_switch_versions(
    targets: Vec<module_packages::SwitchTarget>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["targets"])?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .switch_versions(targets)
        .await;
    let surface_result = reconcile_module_surface(&app, &state).await;
    let _ = app.emit("modules-changed", ());
    result.and_then(|value| surface_result.map(|()| value))
}

#[tauri::command]
pub(crate) async fn modules_add_scan_dir(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    let selected = tauri::async_runtime::spawn_blocking(|| {
        rfd::FileDialog::new()
            .set_title("添加 MokuDesk 本地功能包扫描目录")
            .pick_folder()
    })
    .await
    .map_err(|e| e.to_string())?;
    if let Some(dir) = selected {
        let saved = record_settings_write(
            &state,
            "modules.add_scan_dir",
            state
                .settings
                .add_package_scan_dir(dir.to_string_lossy().into_owned()),
        )?;
        return complete_settings_change(&app, &state, saved, Ok(()));
    }
    state.settings.load()
}

#[tauri::command]
pub(crate) fn modules_remove_scan_dir(
    path: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["path"])?;
    let saved = record_settings_write(
        &state,
        "modules.remove_scan_dir",
        state.settings.remove_package_scan_dir(path),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) async fn modules_select(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    id: String,
    version: String,
    digest: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_select", window.label(), request.body())?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .select(&id, &version, &digest)
        .await;
    let surface_result = reconcile_module_surface(&app, &state).await;
    let _ = app.emit("modules-changed", ());
    result.and_then(|value| surface_result.map(|()| value))
}

#[tauri::command]
pub(crate) async fn modules_enable(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    id: String,
    enabled: bool,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_enable", window.label(), request.body())?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .set_enabled(&id, enabled)
        .await;
    let surface_result = reconcile_module_surface(&app, &state).await;
    let _ = app.emit("modules-changed", ());
    result.and_then(|value| surface_result.map(|()| value))
}

#[tauri::command]
pub(crate) async fn modules_open(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    id: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_open", window.label(), request.body())?;
    let result = state.modules.as_ref().map_err(Clone::clone)?.open(&id).await;
    if let Err(error) = &result {
        if error.contains("MODULE_OPEN_ROLLED_BACK") {
            if let Err(notify) = app.emit("modules-changed", ()) {
                state.diagnostics.record("warn", "modules.rollback_notify", &notify.to_string());
            }
        }
    }
    result
}

#[tauri::command]
pub(crate) async fn modules_tools_list(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
    token: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_tools_list", window.label(), request.body())?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .list_tools(&token)
        .await
}

#[tauri::command]
pub(crate) async fn modules_tools_grant(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
    token: String,
    tools: Vec<module_packages::ToolIdentity>,
    state: State<'_, AppState>,
) -> Result<String, String> {
    validate_host_request("modules_tools_grant", window.label(), request.body())?;
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    // Only the explicit SDK revoke operation maps to an empty replacement.
    if tools.is_empty() {
        return manager.revoke_tools(&token).await;
    }
    let prepared = manager.prepare_tool_grant(&token, &tools).await?;
    let message = prepared.message.clone();
    let decision = tauri::async_runtime::spawn_blocking(move || {
        rfd::MessageDialog::new()
            .set_title("MokuDesk · 插件数据授权")
            .set_description(&message)
            .set_level(rfd::MessageLevel::Info)
            .set_buttons(rfd::MessageButtons::YesNo)
            .show()
    })
    .await
    .map_err(|_| "TOOLS_APPROVAL_FAILED")?;
    if decision != rfd::MessageDialogResult::Yes {
        return Err("TOOLS_PERMISSION_DECLINED".into());
    }
    manager.grant_tools(&token, prepared).await
}

#[tauri::command]
pub(crate) async fn modules_tools_list_modules(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
    token: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_tools_list_modules", window.label(), request.body())?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .list_modules_for_tools(&token)
        .await
}

#[tauri::command]
pub(crate) async fn modules_tools_open_module(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    token: String,
    module_id: String,
    focus: Option<bool>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_tools_open_module", window.label(), request.body())?;
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    let focus_flag = focus.unwrap_or(false);
    match manager
        .prepare_module_open(&token, &module_id, focus_flag)
        .await?
    {
        module_packages::PreparedModuleOpen::AlreadyOpen {
            module_id,
            label,
            version,
            focus,
            ..
        } => {
            if focus {
                let _ = app.emit(
                    "module-tools-open",
                    json!({ "moduleId": module_id, "focus": true }),
                );
            }
            manager
                .wait_module_ready_for_tools(&token, &module_id, &label, &version, 3_000)
                .await
        }
        module_packages::PreparedModuleOpen::NeedsApproval {
            message,
            module_id,
            label,
            version,
            focus,
        } => {
            let decision = tauri::async_runtime::spawn_blocking(move || {
                rfd::MessageDialog::new()
                    .set_title("MokuDesk · 打开功能页签确认")
                    .set_description(&message)
                    .set_level(rfd::MessageLevel::Info)
                    .set_buttons(rfd::MessageButtons::YesNo)
                    .show()
            })
            .await
            .map_err(|_| "TOOLS_APPROVAL_FAILED")?;
            if decision != rfd::MessageDialogResult::Yes {
                return Err("TOOLS_OPEN_DECLINED".into());
            }
            let _ = app.emit(
                "module-tools-open",
                json!({ "moduleId": module_id, "focus": focus }),
            );
            manager
                .wait_module_ready_for_tools(&token, &module_id, &label, &version, 15_000)
                .await
        }
    }
}

#[tauri::command]
pub(crate) async fn modules_tools_call(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
    token: String,
    grant_revision: String,
    tool: module_packages::ToolIdentity,
    arguments: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_tools_call", window.label(), request.body())?;
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    match manager.prepare_tool_call(&token, &grant_revision, tool, arguments).await? {
        module_packages::PreparedToolCall::Direct(approved) => {
            manager.execute_prepared_tool_call(&token, approved).await
        }
        module_packages::PreparedToolCall::NeedsApproval { message, call } => {
            let decision = tauri::async_runtime::spawn_blocking(move || {
                rfd::MessageDialog::new()
                    .set_title("MokuDesk · 插件写操作确认")
                    .set_description(&message)
                    .set_level(rfd::MessageLevel::Warning)
                    .set_buttons(rfd::MessageButtons::YesNo)
                    .show()
            })
            .await
            .map_err(|_| "TOOLS_APPROVAL_FAILED")?;
            if decision != rfd::MessageDialogResult::Yes {
                return Err("TOOLS_WRITE_DECLINED".into());
            }
            manager.execute_prepared_tool_call(&token, call).await
        }
    }
}

#[tauri::command]
pub(crate) async fn modules_call(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    token: String,
    method: String,
    params: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_call", window.label(), request.body())?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .call(&token, &method, params)
        .await?;
    if state.module_smoke && method == "test.echo" {
        state
            .module_ui_calls
            .lock()
            .await
            .insert(token, result.clone());
    }
    Ok(result)
}

#[tauri::command]
pub(crate) async fn modules_load_failed(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    token: String,
    reason: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_host_request("modules_load_failed", window.label(), request.body())?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .report_load_failed(&token, &reason)
        .await;
    let surface_result = reconcile_module_surface(&app, &state).await;
    let _ = app.emit("modules-changed", ());
    result.and_then(|value| surface_result.map(|()| value))
}

#[tauri::command]
pub(crate) async fn modules_close(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    token: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("modules_close", window.label(), request.body())?;
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .close(&token)
        .await;
    let surface_result = reconcile_module_surface(&app, &state).await;
    result?;
    surface_result?;
    if state.module_smoke {
        state.module_ui_closed.lock().await.insert(token);
    }
    Ok(())
}

async fn reconcile_module_surface(app: &tauri::AppHandle, state: &AppState) -> Result<(), String> {
    module_surface::reconcile(app, state)
        .await
        .map_err(|error| {
            state
                .diagnostics
                .record("error", "module.surface_reconcile", &error);
            error
        })
}

#[tauri::command]
pub(crate) async fn modules_ui_ready(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    token: String,
    id: String,
    version: String,
    digest: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("modules_ui_ready", window.label(), request.body())?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .validate_session(&token, &id, &version, &digest)
        .await?;
    state
        .diagnostics
        .record("info", "module.ui_ready", &format!("{id}@{version}"));
    if state.module_smoke {
        state
            .module_ui_ready
            .lock()
            .await
            .insert(token, json!({"id":id,"version":version,"digest":digest}));
    }
    Ok(())
}
