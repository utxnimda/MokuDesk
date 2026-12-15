mod companion;
mod companion_panel;
mod smart;
mod companion_menu;
mod companion_smoke;
mod companion_store;
mod data_location;
mod diagnostics;
mod module_packages;
mod module_smoke;
mod module_surface;
mod personalization;
mod process_job;
mod settings;
mod worker;

use diagnostics::Diagnostics;
use module_packages::ModuleManager;
use personalization::{CompanionChange, PetMode};
use serde_json::{json, Value};
use settings::{Settings, SettingsStore, Theme, UiStyle};
use std::{
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
};
use tauri::{Emitter, Manager, State};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
use worker::WorkerManager;

struct AppState {
    smart: smart::Runtime,
    data_root: PathBuf,
    settings: SettingsStore,
    companion_store: companion_store::CompanionStore,
    diagnostics: Arc<Diagnostics>,
    worker: WorkerManager,
    modules: Result<ModuleManager, String>,
    // Pending cleanup does not grant permission to leave the event loop.
    exit_requested: AtomicBool,
    exiting: AtomicBool,
    smoke_test: bool,
    module_smoke: bool,
    module_smoke_started: AtomicBool,
    companion_smoke: bool,
    companion_smoke_started: AtomicBool,
    companion_ready: tokio::sync::Mutex<Option<String>>,
    companion_show_lock: tokio::sync::Mutex<()>,
    companion_menu: companion_menu::MenuSession,
    module_surface: module_surface::SurfaceSession,
    module_surface_lock: tokio::sync::Mutex<()>,
    module_ui_ready: tokio::sync::Mutex<std::collections::BTreeMap<String, Value>>,
    module_ui_calls: tokio::sync::Mutex<std::collections::BTreeMap<String, Value>>,
    module_ui_closed: tokio::sync::Mutex<std::collections::HashSet<String>>,
}

#[tauri::command]
async fn host_info(state: State<'_, AppState>) -> Result<Value, String> {
    Ok(json!({
        "appVersion": env!("CARGO_PKG_VERSION"), "platform": std::env::consts::OS,
        "architecture": std::env::consts::ARCH, "dataDir": state.data_root,
        "workerState": state.worker.state().await, "packaged": !cfg!(debug_assertions),
        "moduleSmoke": state.module_smoke
    }))
}
#[tauri::command]
fn settings_get(state: State<'_, AppState>) -> Result<Settings, String> {
    state.settings.load()
}

fn validate_command_request(
    label: &str,
    allowed_windows: &[&str],
    body: &tauri::ipc::InvokeBody,
    fields: &[&str],
) -> Result<(), String> {
    if !allowed_windows.contains(&label) {
        return Err(
            "This window is not allowed to perform the requested settings operation.".into(),
        );
    }
    let tauri::ipc::InvokeBody::Json(Value::Object(arguments)) = body else {
        return Err("Command arguments must be a JSON object.".into());
    };
    if arguments
        .keys()
        .any(|field| !fields.contains(&field.as_str()))
    {
        return Err("Unknown command argument; settings were not changed.".into());
    }
    if fields.iter().any(|field| !arguments.contains_key(*field)) {
        return Err("Missing command argument; settings were not changed.".into());
    }
    Ok(())
}

fn validate_companion_action_request(
    label: &str,
    body: &tauri::ipc::InvokeBody,
    fields: &[&str],
    generation: Option<u64>,
) -> Result<(), String> {
    if label == companion_menu::LABEL {
        let mut menu_fields = fields.to_vec();
        menu_fields.push("menuGeneration");
        validate_command_request(label, &[companion_menu::LABEL], body, &menu_fields)?;
        if generation.is_none() {
            return Err("A companion menu generation is required.".into());
        }
        Ok(())
    } else {
        validate_command_request(label, &["main", companion::LABEL], body, fields)
    }
}

async fn authorize_companion_menu_action(
    app: &tauri::AppHandle,
    state: &AppState,
    generation: Option<u64>,
) -> Result<(), String> {
    if let Some(generation) = generation {
        let pet = state.settings.load()?.personalization.pet;
        let ready = state.companion_ready.lock().await;
        companion_menu::authorize(app, generation, &pet, ready.as_deref())?;
    }
    Ok(())
}

fn record_settings_write(
    state: &AppState,
    operation: &str,
    result: Result<Settings, String>,
) -> Result<Settings, String> {
    state.diagnostics.record(
        if result.is_ok() { "info" } else { "error" },
        operation,
        if result.is_ok() {
            "saved"
        } else {
            "save failed; existing data preserved"
        },
    );
    result
}

fn complete_settings_change(
    app: &tauri::AppHandle,
    state: &AppState,
    saved: Settings,
    applied: Result<(), String>,
) -> Result<Settings, String> {
    let menu_effect = companion_menu::reconcile(app, &saved.personalization.pet);
    // Notify after every committed change, even when a native window effect fails.
    let notification = app.emit("settings-changed", ()).map_err(|error| {
        state
            .diagnostics
            .record("error", "settings.notification", &error.to_string());
        format!("Settings were saved, but window notification failed: {error}")
    });
    if let Err(error) = applied.and(menu_effect) {
        state
            .diagnostics
            .record("error", "companion.apply_settings", &error);
        return Err(format!(
            "Settings were saved, but the companion window could not be updated: {error}"
        ));
    }
    notification?;
    Ok(saved)
}

fn recall_saved_companion(app: &tauri::AppHandle, settings: &Settings) -> Result<(), String> {
    let pet = &settings.personalization.pet;
    if !pet.enabled {
        companion::hide(app)?;
        return show_main_result(app);
    }
    match pet.mode {
        PetMode::Desktop => companion::show(app, pet),
        PetMode::InApp => {
            companion::hide(app)?;
            show_main_result(app)?;
            app.emit_to("main", "companion-recall", ())
                .map_err(|error| error.to_string())
        }
    }
}

#[tauri::command]
fn companion_list_custom(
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

#[tauri::command]
async fn companion_delete_custom(
    id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Vec<Value>, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["id"])?;
    let _guard = state.companion_show_lock.lock().await;
    let deleted = state.companion_store.delete_model(&id)?;
    if deleted {
        if state
            .settings
            .load()?
            .personalization
            .pet
            .model_id
            .as_deref()
            == Some(id.as_str())
        {
            let saved = record_settings_write(
                &state,
                "companion.delete_fallback",
                state.settings.select_companion(None),
            )?;
            let _ = complete_settings_change(&app, &state, saved, companion::hide(&app));
        }
        let _ = app.emit("companions-changed", ());
    }
    state.companion_store.list_models()
}

#[tauri::command]
async fn companion_install_from_module(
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
async fn companion_configure(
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
async fn companion_select(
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
async fn companion_update(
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
fn settings_save_appearance(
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
fn settings_save_package_updates(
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
fn settings_save_remote_updates(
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
        state.settings.save_remote_updates(
            remote_check_enabled,
            check_interval_hours,
            include_prerelease,
            official_catalog_url,
        ),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
fn companion_open_main(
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
async fn settings_save(
    settings: Settings,
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    if window.label() != "main" {
        return Err("Only the main window may save complete settings.".into());
    }
    settings.validate()?;
    let _guard = state.companion_show_lock.lock().await;
    let result = state.settings.save(settings);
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
#[tauri::command]
async fn companion_show(app: tauri::AppHandle, state: State<'_, AppState>) -> Result<(), String> {
    let _guard = state.companion_show_lock.lock().await;
    companion::show(&app, &state.settings.load()?.personalization.pet)
}
#[tauri::command]
async fn companion_hide(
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
async fn companion_menu_show(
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
async fn companion_menu_get_context(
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
async fn companion_menu_close(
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
async fn companion_menu_ready(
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
fn window_start_drag(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may drag itself.".into());
    }
    window.start_dragging().map_err(|e| e.to_string())
}
#[tauri::command]
fn window_minimize(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may minimize itself.".into());
    }
    window.minimize().map_err(|e| e.to_string())
}
#[tauri::command]
fn window_toggle_maximize(window: tauri::WebviewWindow) -> Result<bool, String> {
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
fn window_is_maximized(window: tauri::WebviewWindow) -> Result<bool, String> {
    if window.label() != "main" {
        return Err("Only the main window may query maximize state.".into());
    }
    window.is_maximized().map_err(|e| e.to_string())
}
#[tauri::command]
fn window_close(window: tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != "main" {
        return Err("Only the main window may close itself.".into());
    }
    window.close().map_err(|e| e.to_string())
}
#[tauri::command]
fn companion_start_drag(window: tauri::WebviewWindow) -> Result<(), String> {
    companion::start_drag(&window)
}
#[tauri::command]
fn companion_set_hit_mask(
    mask: Option<companion::CompanionHitMask>,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
) -> Result<(), String> {
    validate_command_request(window.label(), &[companion::LABEL], request.body(), &["mask"])?;
    companion::set_hit_mask(&window, mask)
}
#[tauri::command]
fn companion_get_state(app: tauri::AppHandle) -> Result<companion::CompanionState, String> {
    companion::state(&app)
}
#[tauri::command]
async fn companion_ready(
    model_id: String,
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
) -> Result<(), String> {
    if window.label() != companion::LABEL {
        return Err("Only the companion surface may report readiness.".into());
    }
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
#[tauri::command]
async fn worker_call(
    method: String,
    params: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    state.worker.call(&method, params).await
}
#[tauri::command]
async fn worker_stop(state: State<'_, AppState>) -> Result<(), String> {
    state.worker.stop().await
}

#[tauri::command]
async fn modules_list(state: State<'_, AppState>) -> Result<Value, String> {
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog()
        .await
}

#[tauri::command]
async fn modules_import(
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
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
async fn modules_scan_updates(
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
async fn catalog_check_updates(
    force: bool,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["force"])?;
    let pkg_settings = state.settings.load()?.package_updates;
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .catalog_check_updates(&pkg_settings, env!("CARGO_PKG_VERSION"), force)
        .await
}

#[tauri::command]
async fn catalog_probe_source(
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
async fn catalog_add_source(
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
        state.settings.add_remote_source(source),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
fn catalog_remove_source(
    source_id: String,
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Settings, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["sourceId"])?;
    if let Ok(modules) = state.modules.as_ref() {
        modules.catalog_remove_source_cache(&source_id);
    }
    let saved = record_settings_write(
        &state,
        "catalog.remove_source",
        state.settings.remove_remote_source(&source_id),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
fn catalog_toggle_source(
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
        state.settings.set_remote_source_enabled(&source_id, enabled),
    )?;
    complete_settings_change(&app, &state, saved, Ok(()))
}

#[tauri::command]
fn catalog_dismiss_update(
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
fn catalog_clear_dismissed(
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
async fn catalog_download_module(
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
async fn catalog_download_app_asset(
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
fn catalog_cancel_download(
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
fn catalog_reveal_app_asset(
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
fn catalog_open_external(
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

#[tauri::command]
async fn modules_install_candidates(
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
async fn modules_switch_versions(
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
async fn modules_add_scan_dir(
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
fn modules_remove_scan_dir(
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
async fn modules_select(
    id: String,
    version: String,
    digest: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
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
async fn modules_enable(
    id: String,
    enabled: bool,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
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
async fn modules_open(id: String, state: State<'_, AppState>) -> Result<Value, String> {
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .open(&id)
        .await
}

#[tauri::command]
async fn modules_tools_list(
    window: tauri::WebviewWindow,
    token: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("TOOLS_WINDOW_DENIED".into());
    }
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .list_tools(&token)
        .await
}

#[tauri::command]
async fn modules_tools_grant(
    window: tauri::WebviewWindow,
    token: String,
    tools: Vec<module_packages::ToolIdentity>,
    state: State<'_, AppState>,
) -> Result<(), String> {
    if window.label() != "main" {
        return Err("TOOLS_WINDOW_DENIED".into());
    }
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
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
async fn modules_tools_list_modules(
    window: tauri::WebviewWindow,
    token: String,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("TOOLS_WINDOW_DENIED".into());
    }
    state
        .modules
        .as_ref()
        .map_err(Clone::clone)?
        .list_modules_for_tools(&token)
        .await
}

#[tauri::command]
async fn modules_tools_open_module(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    token: String,
    module_id: String,
    focus: Option<bool>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("TOOLS_WINDOW_DENIED".into());
    }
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
async fn modules_tools_call(
    window: tauri::WebviewWindow,
    token: String,
    tool: module_packages::ToolIdentity,
    arguments: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("TOOLS_WINDOW_DENIED".into());
    }
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    match manager.prepare_tool_call(&token, tool, arguments).await? {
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
async fn modules_call(
    token: String,
    method: String,
    params: Value,
    state: State<'_, AppState>,
) -> Result<Value, String> {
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
async fn modules_load_failed(
    token: String,
    reason: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<Value, String> {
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
async fn modules_close(
    token: String,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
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
async fn modules_ui_ready(
    token: String,
    id: String,
    version: String,
    digest: String,
    state: State<'_, AppState>,
) -> Result<(), String> {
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

// A real WebView must call this after Vue mounts. No worker is started in normal mode.
#[tauri::command]
async fn frontend_ready(app: tauri::AppHandle, state: State<'_, AppState>) -> Result<(), String> {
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

fn show_main_result(app: &tauri::AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window("main")
        .ok_or("The main window is not available.")?;
    window.show().map_err(|error| error.to_string())?;
    window.unminimize().map_err(|error| error.to_string())?;
    window.set_focus().map_err(|error| error.to_string())
}

fn show_main(app: &tauri::AppHandle) {
    if let Err(error) = show_main_result(app) {
        app.state::<AppState>()
            .diagnostics
            .record("warn", "window.activate", &error);
    }
}

fn claim_exit_request(exiting: &AtomicBool, requested: &AtomicBool) -> bool {
    !exiting.load(Ordering::SeqCst)
        && requested
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
}

fn report_exit_failure(app: &tauri::AppHandle, error: &str) {
    let state = app.state::<AppState>();
    state.exiting.store(false, Ordering::SeqCst);
    state.exit_requested.store(false, Ordering::SeqCst);
    state
        .diagnostics
        .record("error", "host.exit_blocked", error);
    let _ = app.emit("modules-changed", ());
    show_main(app);
    let description = format!(
        "后台任务尚未确认安全结束，MokuDesk 已保留运行。请检查功能状态，待任务完成后重试退出。\n\n{error}"
    );
    tauri::async_runtime::spawn_blocking(move || {
        rfd::MessageDialog::new()
            .set_title("MokuDesk 暂未退出")
            .set_description(description)
            .set_level(rfd::MessageLevel::Error)
            .show();
    });
}

fn request_exit(app: &tauri::AppHandle) {
    let state = app.state::<AppState>();
    if !claim_exit_request(&state.exiting, &state.exit_requested) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let state = app.state::<AppState>();
        if let Ok(manager) = &state.modules {
            if let Err(error) = manager.shutdown().await {
                report_exit_failure(&app, &error);
                return;
            }
        }
        match state.worker.stop().await {
            Ok(()) => state
                .diagnostics
                .record("info", "host.exiting", "owned worker stopped"),
            Err(error) => state
                .diagnostics
                .record("error", "host.exit_cleanup", &error),
        }
        state.companion_store.shutdown();
        state.exiting.store(true, Ordering::SeqCst);
        app.exit(0);
    });
}

fn apply_startup_preferences(data_root: &std::path::Path, args: &[String]) -> Result<(), String> {
    for argument in args.iter().skip(1) {
        reject_retired_flag(argument)?;
    }
    if !args.iter().skip(1).any(|arg| arg == "--enable-companion") {
        return Ok(());
    }
    let store = SettingsStore::new(data_root);
    // Load first: malformed existing preferences must never be replaced by defaults.
    let mut settings = store.load()?;
    settings.personalization.pet.enabled = true;
    settings.personalization.pet.mode = personalization::PetMode::Desktop;
    store.save(settings)?;
    Ok(())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum StartupMode {
    Normal,
    CoreSmoke,
    ModuleSmoke,
    CompanionSmoke,
}

fn reject_retired_flag(argument: &str) -> Result<(), String> {
    if argument == "--import-wallpaper" || argument.starts_with("--import-wallpaper=") {
        return Err(
            "--import-wallpaper is no longer supported; background images have been removed."
                .into(),
        );
    }
    if argument == "--personalization-smoke" || argument.starts_with("--personalization-smoke=") {
        return Err(
            "--personalization-smoke is no longer supported; use --companion-smoke.".into(),
        );
    }
    Ok(())
}

/// Test processes may bypass single-instance routing only with an explicit
/// absolute framework-data root. Validate this before plugins or file writes.
fn startup_mode(
    args: &[String],
    data_root: Option<&std::path::Path>,
) -> Result<StartupMode, String> {
    let mut mode = StartupMode::Normal;
    for argument in args.iter().skip(1) {
        reject_retired_flag(argument)?;
        let candidate = match argument.as_str() {
            "--smoke-test" => StartupMode::CoreSmoke,
            "--module-smoke" => StartupMode::ModuleSmoke,
            "--companion-smoke" => StartupMode::CompanionSmoke,
            _ => continue,
        };
        if mode != StartupMode::Normal {
            return Err("Only one smoke mode may run at a time.".into());
        }
        mode = candidate;
    }
    if mode != StartupMode::Normal && !data_root.is_some_and(std::path::Path::is_absolute) {
        return Err("Smoke modes require an explicit absolute OPENDESK_DATA_DIR; default user data will not be used.".into());
    }
    Ok(mode)
}

#[cfg(test)]
mod command_boundary_tests {
    use super::*;
    use tauri::ipc::InvokeBody;

    #[test]
    fn repeated_exit_requests_cannot_bypass_pending_cleanup_and_failure_allows_retry() {
        let exiting = AtomicBool::new(false);
        let requested = AtomicBool::new(false);
        assert!(claim_exit_request(&exiting, &requested));
        assert!(!exiting.load(Ordering::SeqCst));
        assert!(!claim_exit_request(&exiting, &requested));
        assert!(!exiting.load(Ordering::SeqCst));
        requested.store(false, Ordering::SeqCst);
        assert!(claim_exit_request(&exiting, &requested));
        exiting.store(true, Ordering::SeqCst);
        assert!(!claim_exit_request(&exiting, &requested));
    }

    #[test]
    fn local_commands_enforce_window_labels_and_exact_argument_keys() {
        let selection = InvokeBody::Json(json!({"modelId": "sample-role"}));
        assert!(validate_command_request("main", &["main"], &selection, &["modelId"]).is_ok());
        for label in ["companion", "module-sample", "unknown"] {
            assert!(validate_command_request(label, &["main"], &selection, &["modelId"]).is_err());
        }
        let change = InvokeBody::Json(json!({"change": {"type":"size","value":208}}));
        for label in ["main", "companion"] {
            assert!(
                validate_command_request(label, &["main", "companion"], &change, &["change"])
                    .is_ok()
            );
        }
        assert!(validate_command_request(
            "module-sample",
            &["main", "companion"],
            &change,
            &["change"]
        )
        .is_err());
        for body in [
            InvokeBody::Json(json!({})),
            InvokeBody::Json(json!({"modelId":null,"enabled":true})),
            InvokeBody::Json(json!({"modelId":null,"change":{"type":"size","value":208}})),
            InvokeBody::Json(json!(null)),
            InvokeBody::Raw(vec![1, 2]),
        ] {
            assert!(validate_command_request("main", &["main"], &body, &["modelId"]).is_err());
        }
        assert!(validate_command_request(
            "companion",
            &["main", "companion"],
            &InvokeBody::Json(json!({})),
            &[]
        )
        .is_ok());
        assert!(validate_command_request(
            "companion",
            &["main", "companion"],
            &InvokeBody::Json(json!({"target":"other"})),
            &[]
        )
        .is_err());
    }

    #[test]
    fn companion_capability_never_grants_full_settings_or_role_selection() {
        let main: Value = serde_json::from_str(include_str!("../capabilities/main.json")).unwrap();
        let companion: Value =
            serde_json::from_str(include_str!("../capabilities/companion.json")).unwrap();
        let main_permissions = main["permissions"].as_array().unwrap();
        let pet_permissions = companion["permissions"].as_array().unwrap();
        for forbidden in [
            "allow-settings-save",
            "allow-settings-save-appearance",
            "allow-companion-select",
        ] {
            assert!(!pet_permissions.contains(&json!(forbidden)));
            assert!(main_permissions.contains(&json!(forbidden)));
        }
        for permission in [
            "allow-companion-update",
            "allow-companion-open-main",
            "allow-companion-menu-show",
            "allow-companion-menu-close",
        ] {
            assert!(pet_permissions.contains(&json!(permission)));
            assert!(main_permissions.contains(&json!(permission)));
        }
        let menu: Value =
            serde_json::from_str(include_str!("../capabilities/companion-menu.json")).unwrap();
        assert_eq!(menu["windows"], json!(["companion-menu"]));
        let menu_permissions = menu["permissions"].as_array().unwrap();
        let expected = [
            "allow-smart-surface",
            "allow-settings-get",
            "allow-companion-list-custom",
            "allow-companion-update",
            "allow-companion-hide",
            "allow-companion-open-main",
            "allow-companion-menu-get-context",
            "allow-companion-menu-close",
            "allow-companion-menu-ready",
            "core:event:allow-listen",
            "core:event:allow-unlisten",
        ];
        assert_eq!(menu_permissions.len(), expected.len());
        let panel: Value = serde_json::from_str(include_str!("../capabilities/companion-panel.json")).unwrap();
        assert_eq!(panel["windows"], json!(["companion-panel"]));
        let panel_permissions = panel["permissions"].as_array().unwrap();
        assert_eq!(panel_permissions.len(), 4);
        assert!(panel_permissions.contains(&json!("allow-companion-panel-window")));
        for grants in [panel_permissions, pet_permissions, menu_permissions] {
            assert!(grants.contains(&json!("allow-smart-surface")));
            for forbidden in ["allow-smart-request", "allow-modules-call", "allow-worker-call"] {
                assert!(!grants.contains(&json!(forbidden)));
            }
        }
        assert!(main_permissions.contains(&json!("allow-smart-request")));
        for permission in expected {
            assert!(menu_permissions.contains(&json!(permission)));
        }
        for permission in [
            "allow-companion-delete-custom",
            "allow-companion-install-from-module",
        ] {
            assert!(!menu_permissions.contains(&json!(permission)));
            assert!(!pet_permissions.contains(&json!(permission)));
            assert!(main_permissions.contains(&json!(permission)));
        }
        for permission in [
            "core:menu:allow-new",
            "core:menu:allow-popup",
            "core:resources:allow-close",
        ] {
            assert!(!menu_permissions.contains(&json!(permission)));
            assert!(!pet_permissions.contains(&json!(permission)));
            assert!(!main_permissions.contains(&json!(permission)));
        }
    }

    #[test]
    fn menu_updates_require_a_generation_and_other_windows_cannot_supply_one() {
        use tauri::ipc::InvokeBody;
        let change = json!({"type":"size","value":160});
        let body = InvokeBody::Json(json!({"change":change,"menuGeneration":7}));
        assert!(validate_companion_action_request(
            companion_menu::LABEL,
            &body,
            &["change"],
            Some(7)
        )
        .is_ok());
        for label in ["main", "companion", "module-sample"] {
            assert!(validate_companion_action_request(label, &body, &["change"], Some(7)).is_err());
        }
        assert!(validate_companion_action_request(
            companion_menu::LABEL,
            &InvokeBody::Json(json!({"change":change})),
            &["change"],
            None
        )
        .is_err());
        assert!(validate_companion_action_request(
            companion_menu::LABEL,
            &InvokeBody::Json(json!({"change":change,"menuGeneration":null})),
            &["change"],
            None
        )
        .is_err());
        assert!(validate_companion_action_request(
            companion_menu::LABEL,
            &InvokeBody::Json(json!({"menuGeneration":7})),
            &[],
            Some(7)
        )
        .is_ok());
        assert!(validate_companion_action_request(
            companion_menu::LABEL,
            &InvokeBody::Json(json!({})),
            &[],
            None
        )
        .is_err());
        assert!(validate_companion_action_request(
            "companion",
            &InvokeBody::Json(json!({})),
            &[],
            None
        )
        .is_ok());
    }
}

#[cfg(test)]
mod startup_tests {
    use super::*;

    #[test]
    fn normal_startup_keeps_single_instance_even_with_an_explicit_data_root() {
        let root = std::env::temp_dir().join("opendesk-mode-test");
        let normal = vec!["opendesk".into(), "--enable-companion".into()];
        assert_eq!(startup_mode(&normal, None).unwrap(), StartupMode::Normal);
        assert_eq!(
            startup_mode(&normal, Some(&root)).unwrap(),
            StartupMode::Normal
        );
    }

    #[test]
    fn every_smoke_mode_requires_an_absolute_isolated_data_root() {
        let root = std::env::temp_dir().join("opendesk-mode-test");
        assert!(root.is_absolute());
        for (flag, expected) in [
            ("--smoke-test", StartupMode::CoreSmoke),
            ("--module-smoke", StartupMode::ModuleSmoke),
            ("--companion-smoke", StartupMode::CompanionSmoke),
        ] {
            let args = vec!["opendesk".into(), flag.into()];
            assert_eq!(startup_mode(&args, Some(&root)).unwrap(), expected);
            for invalid in [
                None,
                Some(std::path::Path::new("")),
                Some(std::path::Path::new("relative/test")),
            ] {
                assert!(startup_mode(&args, invalid)
                    .unwrap_err()
                    .contains("absolute OPENDESK_DATA_DIR"));
            }
        }
    }

    #[test]
    fn mixed_or_repeated_smoke_modes_are_rejected_before_startup_side_effects() {
        let root = std::env::temp_dir().join("opendesk-mode-test");
        for flags in [
            ["--smoke-test", "--module-smoke"],
            ["--companion-smoke", "--smoke-test"],
            ["--companion-smoke", "--companion-smoke"],
            ["--smoke-test", "--smoke-test"],
        ] {
            let args = vec!["opendesk".into(), flags[0].into(), flags[1].into()];
            assert!(startup_mode(&args, Some(&root))
                .unwrap_err()
                .contains("Only one smoke mode"));
        }
    }

    #[test]
    fn explicit_companion_cli_preserves_preferences_and_retired_flags_preserve_file() {
        let root = std::env::temp_dir().join(format!("opendesk-startup-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&root).unwrap();
        let settings = Settings {
            theme: settings::Theme::Ocean,
            close_to_tray: false,
            personalization: personalization::Personalization {
                pet: personalization::PetSettings {
                    enabled: false,
                    mode: personalization::PetMode::InApp,
                    model_id: Some("sample-companion".into()),
                    size: 208,
                    opacity: 100,
                    always_on_top: false,
                    animated: false,
                    action_mode: personalization::PetActionMode::Idle,
                    stage_enabled: true,
                    stage_action: personalization::PetActionMode::Thinking,
                },
            },
            ..Settings::default()
        };
        SettingsStore::new(&root).save(settings.clone()).unwrap();
        let settings_path = root.join("config/framework/settings.json");
        let original = std::fs::read(&settings_path).unwrap();
        assert!(apply_startup_preferences(
            &root,
            &[
                "opendesk".into(),
                "--import-wallpaper".into(),
                "relative.jpg".into()
            ]
        )
        .is_err());
        assert_eq!(std::fs::read(&settings_path).unwrap(), original);
        apply_startup_preferences(&root, &["opendesk".into(), "--enable-companion".into()])
            .unwrap();
        let loaded = SettingsStore::new(&root).load().unwrap();
        assert_eq!(loaded.theme, settings::Theme::Ocean);
        assert!(!loaded.close_to_tray);
        assert_eq!(
            loaded.personalization.pet,
            personalization::PetSettings {
                enabled: true,
                mode: personalization::PetMode::Desktop,
                ..settings.personalization.pet
            }
        );
        let corrupt = r#"{"schemaVersion":99,"theme":"forest","closeToTray":false}"#;
        std::fs::write(&settings_path, corrupt).unwrap();
        assert!(apply_startup_preferences(
            &root,
            &["opendesk".into(), "--enable-companion".into()]
        )
        .is_err());
        assert_eq!(std::fs::read_to_string(&settings_path).unwrap(), corrupt);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn retired_cli_flags_are_rejected_before_single_instance_or_file_writes() {
        let root = std::env::temp_dir().join("opendesk-mode-test");
        for flag in [
            "--import-wallpaper",
            "--import-wallpaper=C:/removed.jpg",
            "--personalization-smoke",
            "--personalization-smoke=true",
        ] {
            let args = vec!["opendesk".into(), flag.into()];
            for data_root in [None, Some(root.as_path())] {
                assert!(startup_mode(&args, data_root)
                    .unwrap_err()
                    .contains("no longer supported"));
            }
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let args: Vec<String> = std::env::args().collect();
    let data_root_override = std::env::var_os("OPENDESK_DATA_DIR").map(PathBuf::from);
    let mode = match startup_mode(&args, data_root_override.as_deref()) {
        Ok(mode) => mode,
        Err(error) => {
            eprintln!("MokuDesk startup refused: {error}");
            std::process::exit(2);
        }
    };
    let mut builder = tauri::Builder::default();
    if mode == StartupMode::Normal {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _, _| {
            show_main(app)
        }));
    }
    let app = builder
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            host_info,
            settings_get,
            settings_save,
            settings_save_appearance,
            settings_save_package_updates,
            settings_save_remote_updates,
            companion_select,
            companion_configure,
            companion_list_custom,
            companion_delete_custom,
            companion_install_from_module,
            companion_update,
            companion_open_main,
            companion_show,
            companion_panel::companion_panel_window,
            smart::smart_request,
            smart::smart_surface,
            companion_hide,
            companion_start_drag,
            companion_set_hit_mask,
            companion_get_state,
            companion_ready,
            companion_menu_show,
            companion_menu_get_context,
            companion_menu_close,
            companion_menu_ready,
            worker_call,
            worker_stop,
            modules_list,
            modules_import,
            modules_scan_updates,
            catalog_check_updates,
            catalog_probe_source,
            catalog_add_source,
            catalog_remove_source,
            catalog_toggle_source,
            catalog_dismiss_update,
            catalog_clear_dismissed,
            catalog_download_module,
            catalog_download_app_asset,
            catalog_cancel_download,
            catalog_reveal_app_asset,
            catalog_open_external,
            modules_install_candidates,
            modules_switch_versions,
            modules_add_scan_dir,
            modules_remove_scan_dir,
            modules_select,
            modules_enable,
            modules_open,
            modules_call,
            modules_tools_list,
            modules_tools_list_modules,
            modules_tools_open_module,
            modules_tools_grant,
            modules_tools_call,
            modules_close,
            modules_ui_ready,
            modules_load_failed,
            module_surface::module_surface_open,
            module_surface::module_surface_context,
            module_surface::module_surface_call,
            module_surface::module_surface_close,
            module_surface::module_surface_start_drag,
            module_surface::module_surface_set_always_on_top,
            window_start_drag,
            window_minimize,
            window_toggle_maximize,
            window_is_maximized,
            window_close,
            frontend_ready
        ])
        .setup(move |app| {
            let data_root = match data_location::configured_root(
                data_root_override.clone(),
                &std::env::current_exe()?,
            )? {
                Some(path) => path,
                None => app.path().app_data_dir()?,
            };
            std::fs::create_dir_all(&data_root)?;
            apply_startup_preferences(&data_root, &args)?;
            let diagnostics = Arc::new(Diagnostics::new(&data_root));
            diagnostics.record("info", "host.starting", env!("CARGO_PKG_VERSION"));
            let smoke_test = mode == StartupMode::CoreSmoke;
            let module_smoke = mode == StartupMode::ModuleSmoke;
            let companion_smoke = mode == StartupMode::CompanionSmoke;
            let bundled_root = if cfg!(debug_assertions) {
                PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../dist/bundled-modules")
            } else {
                app.path().resource_dir()?.join("bundled-modules")
            };
            let modules = ModuleManager::new(data_root.clone(), bundled_root, diagnostics.clone());
            if let Err(error) = &modules {
                diagnostics.record("error", "modules.initialize", error);
            }
            app.manage(AppState {
                smart: smart::Runtime::default(),
                settings: SettingsStore::new(&data_root),
                companion_store: companion_store::CompanionStore::new(&data_root),
                worker: WorkerManager::new(diagnostics.clone(), worker::ai_config_dir(&data_root)),
                modules,
                data_root,
                diagnostics,
                exit_requested: AtomicBool::new(false),
                exiting: AtomicBool::new(false),
                smoke_test,
                module_smoke,
                module_smoke_started: AtomicBool::new(false),
                companion_smoke,
                companion_smoke_started: AtomicBool::new(false),
                companion_ready: tokio::sync::Mutex::new(None),
                companion_show_lock: tokio::sync::Mutex::new(()),
                companion_menu: companion_menu::MenuSession::default(),
                module_surface: module_surface::SurfaceSession::default(),
                module_surface_lock: tokio::sync::Mutex::new(()),
                module_ui_ready: tokio::sync::Mutex::new(std::collections::BTreeMap::new()),
                module_ui_calls: tokio::sync::Mutex::new(std::collections::BTreeMap::new()),
                module_ui_closed: tokio::sync::Mutex::new(std::collections::HashSet::new()),
            });
            smart::start(app.handle().clone());
            use tauri::{
                menu::{Menu, MenuItem},
                tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
            };
            let show = MenuItem::with_id(app, "show", "打开 MokuDesk", true, None::<&str>)?;
            // Always available: with no selected/enabled pet it opens the main UI.
            let show_companion =
                MenuItem::with_id(app, "show-companion", "显示宠物", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &show_companion, &quit])?;
            TrayIconBuilder::with_id("main-tray")
                .icon(tauri::image::Image::from_bytes(include_bytes!(
                    "../icons/icon.png"
                ))?)
                .tooltip("MokuDesk")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => show_main(app),
                    "show-companion" => {
                        let app = app.clone();
                        tauri::async_runtime::spawn(async move {
                            let state = app.state::<AppState>();
                            let _guard = state.companion_show_lock.lock().await;
                            let result = state
                                .settings
                                .load()
                                .and_then(|settings| recall_saved_companion(&app, &settings));
                            if let Err(error) = result {
                                state
                                    .diagnostics
                                    .record("error", "companion.recall", &error);
                            }
                        });
                    }
                    "quit" => request_exit(app),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if matches!(
                        event,
                        TrayIconEvent::Click {
                            button: MouseButton::Left,
                            button_state: MouseButtonState::Up,
                            ..
                        }
                    ) {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;
            let shortcut = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Space);
            if let Err(error) = app
                .global_shortcut()
                .on_shortcut(shortcut, |app, _, event| {
                    if event.state() == ShortcutState::Pressed {
                        show_main(app);
                    }
                })
            {
                app.state::<AppState>().diagnostics.record(
                    "warn",
                    "shortcut.unavailable",
                    &error.to_string(),
                );
            }
            if smoke_test || module_smoke || companion_smoke {
                // If the frontend fails to load, fail explicitly instead of leaving a hidden process.
                let app = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    tokio::time::sleep(std::time::Duration::from_secs(if module_smoke {
                        120
                    } else {
                        45
                    }))
                    .await;
                    let state = app.state::<AppState>();
                    if claim_exit_request(&state.exiting, &state.exit_requested) {
                        // This state belongs only to this explicit smoke process and its
                        // isolated data root. Never enumerate or stop unrelated processes.
                        let cleanup = if let Ok(manager) = &state.modules {
                            manager.shutdown().await
                        } else {
                            Ok(())
                        };
                        let report = match &cleanup {
                            Ok(()) => json!({"status":"failed","error":"Frontend ready timeout"}),
                            Err(error) => json!({"status":"failed","error":"Frontend ready timeout","cleanupError":error}),
                        };
                        let _ = std::fs::write(
                            state.data_root.join(if companion_smoke {
                                "companion-smoke-result.json"
                            } else if module_smoke {
                                "module-smoke-result.json"
                            } else {
                                "smoke-result.json"
                            }),
                            serde_json::to_vec_pretty(&report).unwrap_or_default(),
                        );
                        if let Err(error) = cleanup {
                            report_exit_failure(&app, &error);
                            return;
                        }
                        if let Err(error) = state.worker.stop().await {
                            state.diagnostics.record("error", "smoke.exit_cleanup", &error);
                        }
                        state.exiting.store(true, Ordering::SeqCst);
                        app.exit(1);
                    }
                });
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == module_surface::LABEL {
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    let state = window.state::<AppState>();
                    if state.exiting.load(Ordering::SeqCst) { return; }
                    api.prevent_close();
                    let generation = match state.module_surface.current() {
                        Ok(Some(context)) => context.generation,
                        Ok(None) => {
                            if let Err(error) = window.destroy() {
                                state.diagnostics.record("error", "module.surface_close", &error.to_string());
                            }
                            return;
                        }
                        Err(error) => {
                            state.diagnostics.record("error", "module.surface_close", &error);
                            return;
                        }
                    };
                    let app = window.app_handle().clone();
                    tauri::async_runtime::spawn(async move {
                        let state = app.state::<AppState>();
                        if let Err(error) = module_surface::close_native(&app, &state, &generation).await {
                            state.diagnostics.record("error", "module.surface_close", &error);
                        }
                    });
                }
                return;
            }
            if window.label() == companion_menu::LABEL {
                match event {
                    tauri::WindowEvent::CloseRequested { api, .. } => {
                        if !window.state::<AppState>().exiting.load(Ordering::SeqCst) {
                            api.prevent_close();
                        }
                    }
                    tauri::WindowEvent::Focused(false) => {
                        match (
                            window.is_focused(),
                            window.state::<AppState>().companion_menu.is_visible(),
                        ) {
                            (Ok(false), Ok(true)) => {}
                            (Ok(_), Ok(_)) => return,
                            (focused, visible) => {
                                window.state::<AppState>().diagnostics.record(
                                    "error",
                                    "companion.menu_focus",
                                    &format!("focus={focused:?}; visible={visible:?}"),
                                );
                                return;
                            }
                        }
                    }
                    _ => return,
                }
                if let Err(error) = companion_menu::close(window.app_handle(), None) {
                    window.state::<AppState>().diagnostics.record(
                        "error",
                        "companion.menu_close",
                        &error,
                    );
                }
                return;
            }
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let state = window.state::<AppState>();
                if state.exiting.load(Ordering::SeqCst) {
                    return;
                }
                api.prevent_close();
                if window.label() == companion_panel::LABEL {
                    if let Err(error) = companion_panel::hide(window.app_handle()) {
                        state.diagnostics.record("error", "companion.panel.hide", &error);
                    }
                    return;
                }
                if window.label() == companion::LABEL {
                    if let Err(error) = companion::hide(window.app_handle()) {
                        state.diagnostics.record("error", "companion.hide", &error);
                    }
                    return;
                }
                if window.label() != "main" {
                    return;
                }
                if state
                    .settings
                    .load()
                    .map(|s| s.close_to_tray)
                    .unwrap_or(false)
                {
                    if let Err(error) = window.hide() {
                        state
                            .diagnostics
                            .record("error", "window.hide", &error.to_string());
                    }
                } else {
                    request_exit(window.app_handle());
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("MokuDesk failed to initialize");
    app.run(|app, event| {
        if let tauri::RunEvent::ExitRequested { api, .. } = event {
            if !app.state::<AppState>().exiting.load(Ordering::SeqCst) {
                api.prevent_exit();
                request_exit(app);
            }
        }
    });
}
