//! Native window, tray and shutdown events. Only a completed cleanup permits exit.
use crate::{
    companion, companion_menu, companion_panel, module_surface, personalization::PetMode,
    settings::Settings, AppState,
};
use serde_json::json;
use std::sync::atomic::{AtomicBool, Ordering};
use tauri::{Emitter, Manager};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

pub(super) fn recall_saved_companion(app: &tauri::AppHandle, settings: &Settings) -> Result<(), String> {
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

pub(super) fn show_main_result(app: &tauri::AppHandle) -> Result<(), String> {
    let window = app
        .get_webview_window("main")
        .ok_or("The main window is not available.")?;
    window.show().map_err(|error| error.to_string())?;
    window.unminimize().map_err(|error| error.to_string())?;
    window.set_focus().map_err(|error| error.to_string())
}

pub(super) fn show_main(app: &tauri::AppHandle) {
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

pub(super) fn report_exit_failure(app: &tauri::AppHandle, error: &str) {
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
        state.remote_gateway.stop().await;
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

pub(super) fn install_tray_and_shortcut(app: &tauri::App) -> Result<(), Box<dyn std::error::Error>> {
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
    Ok(())
}

pub(super) fn start_smoke_timeout(app: &tauri::App, module_smoke: bool, companion_smoke: bool) {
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

pub(super) fn on_window_event(window: &tauri::Window, event: &tauri::WindowEvent) {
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
}

pub(super) fn on_run_event(app: &tauri::AppHandle, event: tauri::RunEvent) {
    if let tauri::RunEvent::ExitRequested { api, .. } = event {
        if !app.state::<AppState>().exiting.load(Ordering::SeqCst) {
            api.prevent_exit();
            request_exit(app);
        }
    }
}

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
