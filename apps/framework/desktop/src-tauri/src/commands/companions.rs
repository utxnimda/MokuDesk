use super::{
    authorize_companion_menu_action, complete_settings_change, record_settings_write,
    validate_command_request, validate_companion_action_request, validate_host_request,
};
use crate::{
    companion, companion_menu, companion_store,
    personalization::{self, CompanionChange, PetMode},
    recall_saved_companion, settings::{Settings, SettingsStore}, show_main_result, AppState,
};
use serde_json::Value;
use tauri::{Emitter, Manager, State};

#[tauri::command]
pub(crate) fn companion_list_custom(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Vec<Value>, String> {
    validate_command_request(
        window.label(),
        &["main", companion::LABEL, companion_menu::LABEL],
        request.body(),
        &[],
    )?;
    state.companion_store.list_models()
}

// Persist the fallback before moving the directory. Window failures cannot
// undo either commit, and a retry also repairs older dangling selections.
pub(super) fn remove_custom_model(
    store: &companion_store::CompanionStore,
    settings: &SettingsStore,
    id: &str,
    notify: impl FnOnce(Option<Settings>) -> Result<(), String>,
) -> Result<(), String> {
    let mut saved = None;
    let deletion = store.delete_after_selection(id, || {
        if settings.load()?.personalization.pet.model_id.as_deref() == Some(id) {
            saved = Some(settings.select_companion(None)?);
        }
        Ok(())
    });
    let applied = if saved.is_some() || deletion.is_ok() { notify(saved) } else { Ok(()) };
    deletion?;
    applied
}

#[tauri::command]
pub(crate) async fn companion_delete_custom(
    id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Vec<Value>, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["id"])?;
    let _guard = state.companion_show_lock.lock().await;
    remove_custom_model(&state.companion_store, &state.settings, &id, |saved| {
        let applied = saved.map(|value| {
            complete_settings_change(&app, &state, value, companion::hide(&app))
        }).transpose();
        let notification = app.emit("companions-changed", ()).map_err(|error| {
            state.diagnostics.record("error", "companion.delete_notify", &error.to_string());
            format!("Model removed, but the list could not refresh. Reopen settings: {error}")
        });
        applied?;
        notification
    }).inspect_err(|error| { state.diagnostics.record("error", "companion.delete", error); })?;
    state.companion_store.list_models()
}

#[tauri::command]
pub(crate) async fn companion_install_from_module(
    token: String,
    export_id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &["token", "exportId"],
    )?;
    if !companion_store::valid_export_slug(&export_id) {
        return Err("COMPANION_EXPORT_INVALID".into());
    }
    let module_data = state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .module_data_dir_for_token(&token)?;
    let source_dir = module_data.join("companion-exports").join(&export_id);
    let installed = state.companion_store.install_from_directory(&source_dir)?;
    state.diagnostics.record(
        "info",
        "companion.install_custom",
        installed["id"].as_str().unwrap_or("custom"),
    );
    let _ = app.emit("companions-changed", ());
    Ok(installed)
}

#[tauri::command]
pub(crate) async fn companion_configure(
    config: personalization::CompanionStageConfig,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["config"])?;
    let window_unchanged = config.model_id.is_none() && config.desktop_enabled.is_none();
    let _guard = state.companion_show_lock.lock().await;
    let saved = record_settings_write(
        &state,
        "companion.configure",
        state.settings.configure_companion(config),
    )?;
    let pet = &saved.personalization.pet;
    let applied = if !pet.enabled {
        companion::hide(&app)
    } else if pet.mode == PetMode::Desktop {
        if window_unchanged
            && app
                .get_webview_window(companion::LABEL)
                .is_some_and(|w| w.is_visible().unwrap_or(false))
        {
            Ok(())
        } else {
            companion::show(&app, pet)
        }
    } else {
        companion::hide(&app)
    };
    complete_settings_change(&app, &state, saved, applied)
}

#[tauri::command]
pub(crate) async fn companion_select(
    model_id: Option<String>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["modelId"])?;
    let _guard = state.companion_show_lock.lock().await;
    let saved = record_settings_write(
        &state,
        "companion.select",
        state.settings.select_companion(model_id),
    )?;
    let applied = if saved.personalization.pet.enabled {
        recall_saved_companion(&app, &saved)
    } else {
        companion::hide(&app)
    };
    complete_settings_change(&app, &state, saved, applied)
}

#[tauri::command]
pub(crate) async fn companion_update(
    change: CompanionChange,
    menu_generation: Option<u64>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_companion_action_request(
        window.label(),
        request.body(),
        &["change"],
        menu_generation,
    )?;
    let recall_in_app = matches!(change, CompanionChange::Mode(PetMode::InApp));
    let opacity_only = matches!(change, CompanionChange::Opacity(_));
    let _guard = state.companion_show_lock.lock().await;
    authorize_companion_menu_action(&app, &state, menu_generation).await?;
    let saved = record_settings_write(
        &state,
        "companion.update",
        state.settings.update_companion(change),
    )?;
    let pet = &saved.personalization.pet;
    let applied = if recall_in_app {
        recall_saved_companion(&app, &saved)
    } else if !pet.enabled {
        companion::hide(&app)
    } else if pet.mode == PetMode::Desktop {
        if opacity_only
            && app
                .get_webview_window(companion::LABEL)
                .is_some_and(|w| w.is_visible().unwrap_or(false))
        {
            Ok(())
        } else {
            companion::show(&app, pet)
        }
    } else {
        companion::hide(&app)
    };
    complete_settings_change(&app, &state, saved, applied)
}

#[tauri::command]
pub(crate) fn companion_open_main(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
) -> Result<(), String> {
    validate_command_request(
        window.label(),
        &["main", companion::LABEL, companion_menu::LABEL],
        request.body(),
        &[],
    )?;
    show_main_result(&app)
}

#[tauri::command]
pub(crate) async fn companion_show(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("companion_show", window.label(), request.body())?;
    let _guard = state.companion_show_lock.lock().await;
    companion::show(&app, &state.settings.load()?.personalization.pet)
}
#[tauri::command]
pub(crate) async fn companion_hide(
    menu_generation: Option<u64>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_companion_action_request(window.label(), request.body(), &[], menu_generation)?;
    let _guard = state.companion_show_lock.lock().await;
    authorize_companion_menu_action(&app, &state, menu_generation).await?;
    companion::hide(&app)
}

#[tauri::command]
pub(crate) async fn companion_menu_show(
    model_id: String,
    can_animate: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<companion_menu::MenuContext, String> {
    validate_command_request(
        window.label(),
        &["main", companion::LABEL],
        request.body(),
        &["modelId", "canAnimate"],
    )?;
    let _guard = state.companion_show_lock.lock().await;
    let pet = state.settings.load()?.personalization.pet;
    if !companion::state(&app)?.visible {
        return Err("Show the desktop companion before opening its menu.".into());
    }
    let ready = state.companion_ready.lock().await;
    companion_menu::show(&app, &pet, ready.as_deref(), model_id, can_animate)
}

#[tauri::command]
pub(crate) async fn companion_menu_get_context(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<companion_menu::MenuContext, String> {
    validate_command_request(
        window.label(),
        &[companion_menu::LABEL],
        request.body(),
        &[],
    )?;
    let _guard = state.companion_show_lock.lock().await;
    let context = state.companion_menu.context()?;
    let pet = state.settings.load()?.personalization.pet;
    let ready = state.companion_ready.lock().await;
    if companion_menu::effective_model(&pet, ready.as_deref())? != context.model_id
        || state.companion_menu.changed_selection(&pet)?
    {
        return Err("The companion changed; reopen its menu.".into());
    }
    Ok(context)
}

#[tauri::command]
pub(crate) async fn companion_menu_close(
    generation: u64,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_command_request(
        window.label(),
        &["main", companion::LABEL, companion_menu::LABEL],
        request.body(),
        &["generation"],
    )?;
    let _guard = state.companion_show_lock.lock().await;
    companion_menu::close(&app, Some(generation))
}

#[tauri::command]
pub(crate) async fn companion_menu_ready(
    generation: u64,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_command_request(
        window.label(),
        &[companion_menu::LABEL],
        request.body(),
        &["generation"],
    )?;
    let _guard = state.companion_show_lock.lock().await;
    authorize_companion_menu_action(&app, &state, Some(generation)).await?;
    state.companion_menu.mark_ready(generation)?;
    state
        .diagnostics
        .record("info", "companion.menu_ready", &generation.to_string());
    Ok(())
}

#[tauri::command]
pub(crate) fn companion_start_drag(
    request: tauri::ipc::Request<'_>,
    window: tauri::WebviewWindow,
) -> Result<(), String> {
    validate_host_request("companion_start_drag", window.label(), request.body())?;
    companion::start_drag(&window)
}
#[tauri::command]
pub(crate) fn companion_set_hit_mask(
    mask: Option<companion::CompanionHitMask>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
) -> Result<(), String> {
    validate_command_request(window.label(), &[companion::LABEL], request.body(), &["mask"])?;
    companion::set_hit_mask(&window, mask)
}
#[tauri::command]
pub(crate) fn companion_get_state(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
) -> Result<companion::CompanionState, String> {
    validate_host_request("companion_get_state", window.label(), request.body())?;
    companion::state(&app)
}
#[tauri::command]
pub(crate) async fn companion_ready(
    request: tauri::ipc::Request<'_>,
    model_id: String,
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_host_request("companion_ready", window.label(), request.body())?;
    if model_id.is_empty()
        || model_id.len() > 64
        || !model_id
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    {
        return Err("Invalid companion readiness identity.".into());
    }
    state
        .diagnostics
        .record("info", "companion.ready", &model_id);
    *state.companion_ready.lock().await = Some(model_id);
    Ok(())
}
