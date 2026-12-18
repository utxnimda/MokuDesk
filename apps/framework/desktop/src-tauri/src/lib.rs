mod companion;
mod companion_panel;
mod smart;
mod companion_menu;
mod companion_smoke;
mod companion_store;
mod data_location;
#[cfg(windows)]
mod maintenance;
mod diagnostics;
mod module_packages;
mod module_smoke;
mod module_surface;
mod personalization;
mod process_job;
mod managed_io;
mod atomic_file;
mod remote_access;
mod remote_gateway;
mod remote_tunnel;
mod settings;
mod worker;

mod commands;
mod window_events;

use commands::{authorize_companion_menu_action, complete_settings_change, validate_command_request};
use diagnostics::Diagnostics;
use module_packages::ModuleManager;
use serde_json::Value;
use settings::SettingsStore;
use std::{path::PathBuf, sync::{atomic::AtomicBool, Arc}};
use tauri::Manager;
use window_events::{recall_saved_companion, report_exit_failure, show_main_result};
use worker::WorkerManager;

struct AppState {
    smart: Arc<smart::Runtime>,
    data_root: PathBuf,
    settings: SettingsStore,
    companion_store: companion_store::CompanionStore,
    diagnostics: Arc<Diagnostics>,
    worker: WorkerManager,
    modules: Result<Arc<ModuleManager>, String>,
    remote_access: Arc<remote_access::RemoteAccessStore>,
    remote_gateway: Arc<remote_gateway::RemoteGateway>,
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

pub(crate) fn build_gateway_context(
    app: &tauri::AppHandle,
    state: &AppState,
) -> Arc<remote_gateway::GatewayContext> {
    let resolver_app = app.clone();
    let dev_root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../../dist/frontend");
    let assets: remote_gateway::AssetResolver = Arc::new(move |rel: &str| {
        let clean = rel.trim_start_matches('/');
        if clean.is_empty() || clean.contains("..") || clean.contains('\\') {
            return None;
        }
        if let Some(asset) = resolver_app.asset_resolver().get(clean.to_owned()) {
            return Some((asset.bytes, asset.mime_type));
        }
        #[cfg(debug_assertions)]
        {
            if let Ok(base) = dev_root.canonicalize() {
                if let Ok(full) = dev_root.join(clean).canonicalize() {
                    if full.starts_with(&base) && full.is_file() {
                        if let Ok(bytes) = std::fs::read(&full) {
                            let mime = if clean.ends_with(".html") {
                                "text/html; charset=utf-8"
                            } else if clean.ends_with(".js") || clean.ends_with(".mjs") {
                                "application/javascript; charset=utf-8"
                            } else if clean.ends_with(".css") {
                                "text/css; charset=utf-8"
                            } else if clean.ends_with(".webmanifest") || clean.ends_with(".json") {
                                "application/manifest+json; charset=utf-8"
                            } else if clean.ends_with(".png") {
                                "image/png"
                            } else if clean.ends_with(".svg") {
                                "image/svg+xml"
                            } else {
                                "application/octet-stream"
                            };
                            return Some((bytes, mime.to_owned()));
                        }
                    }
                }
            }
        }
        let _ = &dev_root;
        None
    });
    Arc::new(remote_gateway::GatewayContext {
        data_root: state.data_root.clone(),
        store: state.remote_access.clone(),
        settings: SettingsStore::new(&state.data_root),
        modules: state.modules.as_ref().ok().cloned(),
        smart: state.smart.clone(),
        diagnostics: state.diagnostics.clone(),
        assets,
        events: state.remote_gateway.event_sender(),
        status_cache: state.remote_gateway.status_handle(),
    })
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
mod startup_tests {
    use super::*;
    use crate::settings::Settings;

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
    #[cfg(windows)]
    let _maintenance_lease = maintenance::before_startup(mode == StartupMode::Normal);
    let mut builder = tauri::Builder::default();
    if mode == StartupMode::Normal {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _, _| {
            window_events::show_main(app)
        }));
    }
    let app = builder
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .invoke_handler(tauri::generate_handler![
            commands::host::host_info,
            commands::preferences::settings_get,
            commands::preferences::settings_save,
            commands::preferences::settings_save_appearance,
            commands::preferences::settings_save_package_updates,
            commands::preferences::settings_save_remote_updates,
            commands::companions::companion_select,
            commands::companions::companion_configure,
            commands::companions::companion_list_custom,
            commands::companions::companion_delete_custom,
            commands::companions::companion_install_from_module,
            commands::companions::companion_update,
            commands::companions::companion_open_main,
            commands::companions::companion_show,
            companion_panel::companion_panel_window,
            smart::smart_request,
            smart::smart_surface,
            commands::companions::companion_hide,
            commands::companions::companion_start_drag,
            commands::companions::companion_set_hit_mask,
            commands::companions::companion_get_state,
            commands::companions::companion_ready,
            commands::companions::companion_menu_show,
            commands::companions::companion_menu_get_context,
            commands::companions::companion_menu_close,
            commands::companions::companion_menu_ready,
            commands::host::worker_call,
            commands::host::worker_stop,
            commands::modules::modules_list,
            commands::modules::modules_import,
            commands::modules::modules_scan_updates,
            commands::catalog::catalog_check_updates,
            commands::catalog::catalog_probe_source,
            commands::catalog::catalog_add_source,
            commands::catalog::catalog_remove_source,
            commands::catalog::catalog_toggle_source,
            commands::catalog::catalog_dismiss_update,
            commands::catalog::catalog_clear_dismissed,
            commands::catalog::catalog_download_module,
            commands::catalog::catalog_download_app_asset,
            commands::catalog::catalog_cancel_download,
            commands::catalog::catalog_reveal_app_asset,
            commands::catalog::catalog_open_external,
            commands::modules::modules_install_candidates,
            commands::modules::modules_switch_versions,
            commands::modules::modules_add_scan_dir,
            commands::modules::modules_remove_scan_dir,
            commands::modules::modules_select,
            commands::modules::modules_enable,
            commands::modules::modules_open,
            commands::modules::modules_call,
            commands::modules::modules_tools_list,
            commands::modules::modules_tools_list_modules,
            commands::modules::modules_tools_open_module,
            commands::modules::modules_tools_grant,
            commands::modules::modules_tools_call,
            commands::modules::modules_close,
            commands::modules::modules_ui_ready,
            commands::modules::modules_load_failed,
            commands::remote::remote_get_status,
            commands::remote::remote_save_config,
            commands::remote::remote_install_cloudflared,
            commands::remote::remote_pair_create,
            commands::remote::remote_device_revoke,
            module_surface::module_surface_open,
            module_surface::module_surface_context,
            module_surface::module_surface_call,
            module_surface::module_surface_close,
            module_surface::module_surface_start_drag,
            module_surface::module_surface_set_always_on_top,
            commands::host::window_start_drag,
            commands::host::window_minimize,
            commands::host::window_toggle_maximize,
            commands::host::window_is_maximized,
            commands::host::window_close,
            commands::host::frontend_ready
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
            let modules = ModuleManager::new(data_root.clone(), bundled_root, diagnostics.clone())
                .map(Arc::new);
            if let Err(error) = &modules {
                diagnostics.record("error", "modules.initialize", error);
            }
            let remote_access = Arc::new(remote_access::RemoteAccessStore::new(&data_root));
            let remote_gateway = Arc::new(remote_gateway::RemoteGateway::new());
            app.manage(AppState {
                smart: Arc::new(smart::Runtime::default()),
                settings: SettingsStore::new(&data_root),
                companion_store: companion_store::CompanionStore::new(&data_root),
                worker: WorkerManager::new(diagnostics.clone(), worker::ai_config_dir(&data_root)),
                modules,
                remote_access,
                remote_gateway,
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
            if mode == StartupMode::Normal {
                let handle = app.handle().clone();
                tauri::async_runtime::spawn(async move {
                    let state = handle.state::<AppState>();
                    if let Ok(cfg) = state.remote_access.load() {
                        if cfg.enabled {
                            let ctx = build_gateway_context(&handle, &state);
                            state.remote_gateway.reconcile(&cfg, ctx).await;
                        }
                    }
                });
            }
            window_events::install_tray_and_shortcut(app)?;
            if smoke_test || module_smoke || companion_smoke {
                window_events::start_smoke_timeout(app, module_smoke, companion_smoke);
            }
            Ok(())
        })
        .on_window_event(window_events::on_window_event)
        .build(tauri::generate_context!())
        .expect("MokuDesk failed to initialize");
    app.run(window_events::on_run_event);
}
