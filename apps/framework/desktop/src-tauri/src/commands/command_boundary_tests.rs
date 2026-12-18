use super::*;
use super::companions::remove_custom_model;
use crate::{companion_store, settings::SettingsStore};
use serde_json::json;
use tauri::ipc::InvokeBody;

#[test]
fn registered_ipc_names_match_the_host_contract() {
    // Tauri dispatches on the last path component. Keep the expected API
    // independent of the internal module layout and registration order.
    let expected = "
        catalog_add_source catalog_cancel_download catalog_check_updates catalog_clear_dismissed
        catalog_dismiss_update catalog_download_app_asset catalog_download_module
        catalog_open_external catalog_probe_source catalog_remove_source
        catalog_reveal_app_asset catalog_toggle_source companion_configure
        companion_delete_custom companion_get_state companion_hide companion_install_from_module
        companion_list_custom companion_menu_close companion_menu_get_context
        companion_menu_ready companion_menu_show companion_open_main companion_panel_window
        companion_ready companion_select companion_set_hit_mask companion_show
        companion_start_drag companion_update frontend_ready host_info module_surface_call
        module_surface_close module_surface_context module_surface_open
        module_surface_set_always_on_top module_surface_start_drag modules_add_scan_dir
        modules_call modules_close modules_enable modules_import modules_install_candidates
        modules_list modules_load_failed modules_open modules_remove_scan_dir
        modules_scan_updates modules_select modules_switch_versions modules_tools_call
        modules_tools_grant modules_tools_list modules_tools_list_modules
        modules_tools_open_module modules_ui_ready remote_device_revoke remote_get_status
        remote_install_cloudflared remote_pair_create remote_save_config settings_get settings_save
        settings_save_appearance settings_save_package_updates settings_save_remote_updates
        smart_request smart_surface window_close window_is_maximized window_minimize
        window_start_drag window_toggle_maximize worker_call worker_stop
    ";
    let (_, handlers) = include_str!("../lib.rs")
        .rsplit_once(".invoke_handler(tauri::generate_handler![")
        .expect("the app must register a command handler");
    let (list, _) = handlers.split_once(']').unwrap();
    let mut registered = list
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(|path| path.rsplit("::").next().unwrap())
        .collect::<Vec<_>>();
    registered.sort_unstable();
    assert_eq!(registered, expected.split_whitespace().collect::<Vec<_>>());
}

#[test]
fn committed_deletion_survives_notification_failure_and_retry() {
    let root = std::env::temp_dir().join(format!("opendesk-delete-{}", uuid::Uuid::new_v4()));
    let id = "custom-model";
    let path = root.join("companions").join(id);
    std::fs::create_dir_all(&path).unwrap();
    let store = companion_store::CompanionStore::new(&root);
    let settings = SettingsStore::new(&root);
    settings.select_companion(Some(id.to_string())).unwrap();
    let result = remove_custom_model(&store, &settings, id, |saved| {
        assert!(saved.unwrap().personalization.pet.model_id.is_none());
        Err("window notification failed".into())
    });
    assert_eq!(result, Err("window notification failed".to_string()));
    assert!(!path.exists());
    let reopened = SettingsStore::new(&root);
    assert!(!reopened.load().unwrap().personalization.pet.enabled);
    remove_custom_model(&store, &reopened, id, |saved| {
        assert!(saved.is_none());
        Ok(())
    }).unwrap();
    reopened.select_companion(Some(id.to_string())).unwrap();
    remove_custom_model(&store, &reopened, id, |_| Ok(())).unwrap();
    assert!(reopened.load().unwrap().personalization.pet.model_id.is_none());
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn host_commands_check_role_and_exact_fields_before_accessing_services() {
    let windows = [
        ("main", include_str!("../../capabilities/main.json")),
        ("companion", include_str!("../../capabilities/companion.json")),
        ("companion-menu", include_str!("../../capabilities/companion-menu.json")),
        ("companion-panel", include_str!("../../capabilities/companion-panel.json")),
        ("module-surface", include_str!("../../capabilities/module-surface.json")),
        ("unknown", r#"{"permissions":[]}"#),
    ];
    let matrix: &[(&str, &[&str])] = &[
        ("host_info", &[]),
        ("settings_get", &[]),
        ("settings_save", &["settings"]),
        ("companion_show", &[]),
        ("companion_get_state", &[]),
        ("companion_ready", &["modelId"]),
        ("companion_start_drag", &[]),
        ("worker_call", &["method", "params"]),
        ("worker_stop", &[]),
        ("modules_list", &[]),
        ("modules_import", &[]),
        ("modules_select", &["id", "version", "digest"]),
        ("modules_enable", &["id", "enabled"]),
        ("modules_open", &["id"]),
        ("modules_tools_list", &["token"]),
        ("modules_tools_grant", &["token", "tools"]),
        ("modules_tools_list_modules", &["token"]),
        ("modules_tools_open_module", &["token", "moduleId", "focus"]),
        ("modules_tools_call", &["token", "grantRevision", "tool", "arguments"]),
        ("modules_call", &["token", "method", "params"]),
        ("modules_load_failed", &["token", "reason"]),
        ("modules_close", &["token"]),
        ("modules_ui_ready", &["token", "id", "version", "digest"]),
        ("frontend_ready", &[]),
    ];
    for &(name, fields) in matrix {
        let source = [
            include_str!("host.rs"),
            include_str!("companions.rs"),
            include_str!("preferences.rs"),
            include_str!("modules.rs"),
        ].into_iter()
            .find_map(|file| file.split_once(&format!("fn {name}(")))
            .unwrap_or_else(|| panic!("missing IPC adapter for {name}")).1;
        let body = source.split_once('{').unwrap().1.trim_start();
        assert!(body.starts_with(&format!("validate_host_request(\"{name}\", window.label(), request.body())?;")), "{name}");
        let permission = format!("allow-{}", name.replace('_', "-"));
        let mut args = json!({});
        for &field in fields {
            args[field] = json!("value");
        }
        for (window, raw) in windows {
            let capability: Value = serde_json::from_str(raw).unwrap();
            let allowed = capability["permissions"].as_array().unwrap().contains(&json!(permission));
            let check = |value| validate_host_request(name, window, &InvokeBody::Json(value));
            assert_eq!(check(args.clone()).is_ok(), allowed, "{name} in {window}");
            let mut extra = args.clone();
            extra["other"] = json!(true);
            assert!(check(extra).is_err());
            if !fields.is_empty() {
                assert!(check(json!({})).is_err());
            }
            if fields.contains(&"token") {
                let mut invalid = args.clone();
                invalid["token"] = json!("");
                assert!(check(invalid).is_err());
            }
        }
    }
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
    let main: Value = serde_json::from_str(include_str!("../../capabilities/main.json")).unwrap();
    let companion: Value =
        serde_json::from_str(include_str!("../../capabilities/companion.json")).unwrap();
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
        serde_json::from_str(include_str!("../../capabilities/companion-menu.json")).unwrap();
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
    let panel: Value = serde_json::from_str(include_str!("../../capabilities/companion-panel.json")).unwrap();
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
