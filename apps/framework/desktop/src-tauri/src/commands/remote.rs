//! Desktop main-window commands for configuring opt-in mobile remote access.
use super::validate_command_request;
use crate::{
    remote_access::{
        detect_tailscale_host, PublicRemoteConfig, RemoteConfigUpdate, RemoteTransportMode,
        WebAppPortMapping,
    },
    remote_tunnel::{detect_lan_ipv4, install_cloudflared, resolve_cloudflared, CLOUDFLARED_VERSION},
    AppState,
};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use tauri::State;

fn build_status(state: &AppState) -> Result<Value, String> {
    let config = state.remote_access.load()?;
    let eligible_modules = match &state.modules {
        Ok(manager) => manager.mobile_catalog(&config.allowed_modules)?,
        Err(_) => Vec::new(),
    };
    let runtime = state.remote_gateway.status();
    let tailscale_detected = detect_tailscale_host();
    let lan_detected = detect_lan_ipv4();
    let cloudflared_path = resolve_cloudflared(&state.data_root);
    Ok(json!({
        "config": PublicRemoteConfig::from(&config),
        "runtime": runtime,
        "tailscaleDetected": tailscale_detected,
        "lanDetected": lan_detected,
        "cloudflared": {
            "installed": cloudflared_path.is_some(),
            "version": CLOUDFLARED_VERSION,
            "path": cloudflared_path.map(|p| p.display().to_string()),
        },
        "eligibleModules": eligible_modules,
    }))
}

#[tauri::command]
pub(crate) async fn remote_get_status(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    build_status(&state)
}

#[tauri::command]
pub(crate) async fn remote_save_config(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
    app: tauri::AppHandle,
    enabled: bool,
    transport_mode: RemoteTransportMode,
    lan_host: String,
    tailscale_host: String,
    main_port: u16,
    allowed_modules: BTreeMap<String, bool>,
    webapp_ports: BTreeMap<String, WebAppPortMapping>,
) -> Result<Value, String> {
    validate_command_request(
        window.label(),
        &["main"],
        request.body(),
        &[
            "enabled",
            "transportMode",
            "lanHost",
            "tailscaleHost",
            "mainPort",
            "allowedModules",
            "webappPorts",
        ],
    )?;
    let saved = state.remote_access.save_update(RemoteConfigUpdate {
        enabled,
        transport_mode,
        lan_host,
        tailscale_host,
        main_port,
        allowed_modules,
        webapp_ports,
    })?;
    let ctx = crate::build_gateway_context(&app, &state);
    state.remote_gateway.reconcile(&saved, ctx).await;
    state.remote_gateway.notify_catalog_changed();
    state.diagnostics.record(
        "info",
        "remote.config.saved",
        &format!(
            "enabled={} mode={:?} mainPort={}",
            saved.enabled, saved.transport_mode, saved.main_port
        ),
    );
    build_status(&state)
}

#[tauri::command]
pub(crate) async fn remote_install_cloudflared(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    install_cloudflared(&state.data_root, &state.diagnostics).await?;
    build_status(&state)
}

#[tauri::command]
pub(crate) async fn remote_pair_create(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &[])?;
    let runtime = state.remote_gateway.status();
    let ticket = state
        .remote_access
        .create_pair_ticket(runtime.public_url.as_deref())?;
    state
        .diagnostics
        .record("info", "remote.pair.created", "one-time pairing ticket issued");
    serde_json::to_value(ticket).map_err(|error| error.to_string())
}

#[tauri::command]
pub(crate) async fn remote_device_revoke(
    window: tauri::WebviewWindow,
    request: tauri::ipc::Request<'_>,
    state: State<'_, AppState>,
    device_id: String,
) -> Result<Value, String> {
    validate_command_request(window.label(), &["main"], request.body(), &["deviceId"])?;
    state.remote_access.revoke_device(&device_id)?;
    state.remote_gateway.notify_revoked(&device_id);
    if let Ok(manager) = &state.modules {
        manager.release_remote_device(&device_id).await;
    }
    state.diagnostics.record(
        "info",
        "remote.device.revoked",
        &format!("deviceId={device_id}"),
    );
    build_status(&state)
}
