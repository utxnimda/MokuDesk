use super::{complete_settings_change, record_settings_write, validate_command_request};
use crate::{settings::{self, Settings}, AppState};
use serde_json::Value;
use tauri::{Emitter, State};

pub(super) fn edit_settings(
    state: &AppState,
    save: impl FnOnce() -> Result<Settings, String>,
) -> Result<Settings, String> {
    match state.modules.as_ref() {
        Ok(modules) => modules.edit_catalog_settings(save),
        Err(_) => save(),
    }
}

#[tauri::command]
pub(crate) async fn catalog_check_updates(
    force: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["force"])?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_check_updates(
            || state.settings.load().map(|settings| settings.package_updates),
            env!("CARGO_PKG_VERSION"),
            force,
        )
        .await
}

#[tauri::command]
pub(crate) async fn catalog_probe_source(
    url: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["url"])?;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_probe_source(&url)
        .await
}

#[tauri::command]
pub(crate) async fn catalog_add_source(
    url: String,
    name: Option<String>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["url", "name"])?;
    let (kind, normalized_url, default_name) = settings::parse_remote_source_input(&url)?;
    let display_name = name
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .unwrap_or(default_name);
    let source = settings::RemotePluginSource {
        id: format!("src-{}", uuid::Uuid::new_v4().simple()),
        name: display_name,
        kind,
        url: normalized_url,
        enabled: true,
    };
    let saved = record_settings_write(
        &state,
        "catalog.add_source",
        edit_settings(&state, || state.settings.add_remote_source(source)),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn catalog_remove_source(
    source_id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["sourceId"])?;
    let saved = record_settings_write(
        &state,
        "catalog.remove_source",
        edit_settings(&state, || state.settings.remove_remote_source(&source_id)),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn catalog_toggle_source(
    source_id: String,
    enabled: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["sourceId", "enabled"],
    )?;
    let saved = record_settings_write(
        &state,
        "catalog.toggle_source",
        edit_settings(&state, || state.settings.set_remote_source_enabled(&source_id, enabled)),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn catalog_dismiss_update(
    target_type: String,
    module_id: Option<String>,
    version: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["targetType", "moduleId", "version"],
    )?;
    let saved = record_settings_write(
        &state,
        "catalog.dismiss_update",
        state.settings.dismiss_update(&target_type, module_id, version),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn catalog_clear_dismissed(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    let saved = record_settings_write(
        &state,
        "catalog.clear_dismissed",
        state.settings.clear_dismissed_updates(),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) async fn catalog_download_module(
    download_id: String,
    source_id: String,
    module_id: String,
    version: String,
    allow_source_override: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &[
            "downloadId",
            "sourceId",
            "moduleId",
            "version",
            "allowSourceOverride",
        ],
    )?;
    let app_for_emit = app.clone();
    let result = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_download_module(
            download_id,
            &source_id,
            &module_id,
            &version,
            allow_source_override,
            move |progress| {
                let _ = app_for_emit.emit("catalog-download-progress", &progress);
            },
        )
        .await;
    let _ = app.emit("modules-changed", ());
    result
}

#[tauri::command]
pub(crate) async fn catalog_download_app_asset(
    download_id: String,
    version: String,
    asset_kind: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["downloadId", "version", "assetKind"],
    )?;
    let app_for_emit = app.clone();
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_download_app_asset(download_id, &version, &asset_kind, move |progress| {
            let _ = app_for_emit.emit("catalog-download-progress", &progress);
        })
        .await
}

#[tauri::command]
pub(crate) fn catalog_cancel_download(
    download_id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["downloadId"])?;
    Ok(state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_cancel_download(&download_id))
}

#[tauri::command]
pub(crate) fn catalog_reveal_app_asset(
    path: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_command_request(window.label(), &["main"], request.body(), &["path"])?;
    let verified = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_verify_revealable_app_asset(&path)?;
    #[cfg(windows)]
    {
        let display = verified.to_string_lossy();
        let trimmed = display.strip_prefix(r"\\?\").unwrap_or(&display);
        std::process::Command::new("explorer.exe")
            .arg(format!("/select,{trimmed}"))
            .spawn()
            .map_err(|e| format!("无法打开资源管理器：{e}"))?;
        Ok(())
    }
    #[cfg(not(windows))]
    {
        let _ = verified;
        Err("当前平台暂不支持自动打开文件所在目录。".into())
    }
}

#[tauri::command]
pub(crate) fn catalog_open_external(
    url: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
) -> Result<(), String> {
    validate_command_request(window.label(), &["main"], request.body(), &["url"])?;
    let normalized = settings::normalize_remote_url(&url)?;
    if !normalized.starts_with("https://") {
        return Err("仅允许在浏览器中打开安全的 https:// 链接。".into());
    }
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::UI::Shell::ShellExecuteW;
        use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
        let op: Vec<u16> = std::ffi::OsStr::new("open").encode_wide().chain(Some(0)).collect();
        let target: Vec<u16> = std::ffi::OsStr::new(&normalized)
            .encode_wide()
            .chain(Some(0))
            .collect();
        let rc = unsafe {
            ShellExecuteW(
                std::ptr::null_mut(),
                op.as_ptr(),
                target.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
                SW_SHOWNORMAL,
            )
        } as isize;
        if rc <= 32 {
            return Err("无法调用系统默认浏览器打开链接。".into());
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        Err("当前平台暂不支持打开外部浏览器。".into())
    }
}
