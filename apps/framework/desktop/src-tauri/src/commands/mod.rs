//! Tauri command adapters share request validation and settings notifications.
//! Keep runtime state and lifecycle decisions with the services in AppState.
pub(super) mod catalog;
pub(super) mod companions;
pub(super) mod host;
pub(super) mod modules;
pub(super) mod preferences;
pub(super) mod remote;

#[cfg(test)]
mod command_boundary_tests;

use crate::{companion, companion_menu, module_surface, settings::Settings, AppState};
use serde_json::Value;
use tauri::Emitter;

// Tauri checks argument types. Check the source and exact outer keys too.
// ModuleManager still verifies session identity and liveness before dispatch.
fn validate_host_request(
    command: &str,
    label: &str,
    body: &tauri::ipc::InvokeBody,
) -> Result<(), String> {
    let (roles, fields): (&[&str], &[&str]) = match command {
        "host_info" => (&["main"], &[]),
        "settings_get" => (&["main", companion::LABEL, companion_menu::LABEL, module_surface::LABEL], &[]),
        "settings_save" => (&["main"], &["settings"]),
        "companion_show" => (&["main"], &[]),
        "companion_get_state" => (&["main", companion::LABEL], &[]),
        "companion_ready" => (&[companion::LABEL], &["modelId"]),
        "companion_start_drag" => (&[companion::LABEL], &[]),
        "worker_call" => (&["main"], &["method", "params"]),
        "worker_stop" => (&["main"], &[]),
        "modules_list" => (&["main"], &[]),
        "modules_import" => (&["main"], &[]),
        "modules_select" => (&["main"], &["id", "version", "digest"]),
        "modules_enable" => (&["main"], &["id", "enabled"]),
        "modules_open" => (&["main"], &["id"]),
        "modules_tools_list" => (&["main"], &["token"]),
        "modules_tools_grant" => (&["main"], &["token", "tools"]),
        "modules_tools_list_modules" => (&["main"], &["token"]),
        "modules_tools_open_module" => (&["main"], &["token", "moduleId", "focus"]),
        "modules_tools_call" => (&["main"], &["token", "grantRevision", "tool", "arguments"]),
        "modules_call" => (&["main"], &["token", "method", "params"]),
        "modules_load_failed" => (&["main"], &["token", "reason"]),
        "modules_close" => (&["main"], &["token"]),
        "modules_ui_ready" => (&["main"], &["token", "id", "version", "digest"]),
        "frontend_ready" => (&["main"], &[]),
        _ => return Err("Unregistered host command.".into()),
    };
    validate_command_request(label, roles, body, fields)?;
    if fields.contains(&"token") {
        let tauri::ipc::InvokeBody::Json(args) = body else { return Err("Missing session.".into()) };
        if args["token"].as_str().is_none_or(|token| token.trim().is_empty()) {
            return Err("Missing session token.".into());
        }
    }
    Ok(())
}

pub(super) fn validate_command_request(
    label: &str,
    allowed_windows: &[&str],
    body: &tauri::ipc::InvokeBody,
    fields: &[&str],
) -> Result<(), String> {
    if !allowed_windows.contains(&label) {
        return Err(
            "This window is not allowed to perform the requested command.".into(),
        );
    }
    let tauri::ipc::InvokeBody::Json(Value::Object(arguments)) = body else {
        return Err("Command arguments must be a JSON object.".into());
    };
    if arguments
        .keys()
        .any(|field| !fields.contains(&field.as_str()))
    {
        return Err("Unknown command argument.".into());
    }
    if fields.iter().any(|field| !arguments.contains_key(*field)) {
        return Err("Missing command argument.".into());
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

pub(super) async fn authorize_companion_menu_action(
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

pub(super) fn complete_settings_change(
    app: &tauri::AppHandle,
    state: &AppState,
    saved: Settings,
    applied: Result<(), String>,
) -> Result<Settings, String> {
    let menu_effect = companion_menu::reconcile(app, &saved.personalization.pet);
    state.remote_gateway.notify_settings_changed();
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
    state.remote_gateway.notify_settings_changed();
    notification?;
    Ok(saved)
}
