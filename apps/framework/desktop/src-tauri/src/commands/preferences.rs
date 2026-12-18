use super::{
    complete_settings_change, record_settings_write, validate_command_request, validate_host_request,
};
use crate::{companion_menu, settings::{self, Settings, Theme, UiStyle}, AppState};
use tauri::{Emitter, State};

#[tauri::command]
pub(crate) fn settings_get(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_host_request("settings_get", window.label(), request.body())?;
    state.settings.load()
}

#[tauri::command]
pub(crate) fn settings_save_appearance(
    theme: Theme,
    ui_style: UiStyle,
    frosted_glass: bool,
    stage_visual: settings::StageVisual,
    close_to_tray: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["theme", "uiStyle", "frostedGlass", "stageVisual", "closeToTray"],
    )?;
    let saved = record_settings_write(
        &state,
        "settings.save_appearance",
        state
            .settings
            .save_appearance(theme, ui_style, frosted_glass, stage_visual, close_to_tray),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn settings_save_package_updates(
    auto_prompt: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["autoPrompt"])?;
    let saved = record_settings_write(
        &state,
        "settings.save_package_updates",
        state.settings.save_package_updates(auto_prompt),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) fn settings_save_remote_updates(
    remote_check_enabled: bool,
    check_interval_hours: u32,
    include_prerelease: bool,
    official_catalog_url: Option<String>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &[
            "remoteCheckEnabled",
            "checkIntervalHours",
            "includePrerelease",
            "officialCatalogUrl",
        ],
    )?;
    let saved = record_settings_write(
        &state,
        "settings.save_remote_updates",
        super::catalog::edit_settings(&state, || {
            state.settings.save_remote_updates(
                remote_check_enabled,
                check_interval_hours,
                include_prerelease,
                official_catalog_url,
            )
        }),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
pub(crate) async fn settings_save(
    request: tauri::ipc::Request<'_>,
    settings: Settings,
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_host_request("settings_save", window.label(), request.body())?;
    settings.validate()?;
    let _guard = state.companion_show_lock.lock().await;
    let result = super::catalog::edit_settings(&state, || state.settings.save(settings));
    state.diagnostics.record(
        if result.is_ok() { "info" } else { "error" },
        "settings.save",
        if result.is_ok() {
            "saved"
        } else {
            "failed; existing data preserved"
        },
    );
    if result.is_ok() {
        if let Err(error) = app.emit("settings-changed", ()) {
            state
                .diagnostics
                .record("warn", "settings.notification", &error.to_string());
        }
    }
    let saved = result?;
    companion_menu::reconcile(&app, &saved.personalization.pet)?;
    Ok(saved)
}
