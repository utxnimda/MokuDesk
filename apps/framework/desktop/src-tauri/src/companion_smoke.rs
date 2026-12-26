use crate::{
    companion, companion_menu, complete_settings_change,
    personalization::{CompanionChange, PetActionMode, PetMode},
    recall_saved_companion,
    settings::{Settings, Theme, UiStyle},
    AppState,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    ffi::OsStr,
    io::Read,
    path::{Path, PathBuf},
    sync::atomic::Ordering,
};
use tauri::{Emitter, Manager};

#[derive(Debug, PartialEq, Eq)]
struct ProviderFixture {
    path: PathBuf,
    sha256: String,
}

fn is_reparse_or_link(meta: &std::fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        meta.file_type().is_symlink() || meta.file_attributes() & 0x0400 != 0
    }
    #[cfg(not(windows))]
    {
        meta.file_type().is_symlink()
    }
}

fn parse_provider_fixture(
    package: Option<&OsStr>,
    sha256: Option<&str>,
) -> Result<Option<ProviderFixture>, String> {
    let (Some(package), Some(expected)) = (package, sha256) else {
        if package.is_some() || sha256.is_some() {
            return Err(
                "Companion smoke provider requires both OPENDESK_COMPANION_PROVIDER_PACKAGE and OPENDESK_COMPANION_PROVIDER_SHA256."
                    .into(),
            );
        }
        return Ok(None);
    };
    if expected.len() != 64
        || !expected
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
    {
        return Err("Companion smoke provider digest must be a 64-character lowercase SHA-256.".into());
    }
    let path = PathBuf::from(package);
    if !path.is_absolute()
        || !path
            .file_name()
            .and_then(OsStr::to_str)
            .is_some_and(|name| name.ends_with(".ndpkg"))
    {
        return Err("Companion smoke provider must be an absolute .ndpkg file path.".into());
    }
    let meta = std::fs::symlink_metadata(&path)
        .map_err(|error| format!("Companion smoke provider stat failed: {error}"))?;
    if !meta.is_file() || is_reparse_or_link(&meta) {
        return Err("Companion smoke provider must be a regular non-link file.".into());
    }
    let mut source = std::fs::File::open(&path)
        .map_err(|error| format!("Companion smoke provider open failed: {error}"))?;
    let mut hash = Sha256::new();
    let mut buffer = [0u8; 65536];
    loop {
        let count = source
            .read(&mut buffer)
            .map_err(|error| format!("Companion smoke provider read failed: {error}"))?;
        if count == 0 {
            break;
        }
        hash.update(&buffer[..count]);
    }
    if format!("{:x}", hash.finalize()) != expected {
        return Err("Companion smoke provider SHA-256 mismatch.".into());
    }
    Ok(Some(ProviderFixture {
        path,
        sha256: expected.to_owned(),
    }))
}

fn locate_imported_version(catalog: &Value, expected_digest: &str) -> Result<(String, String), String> {
    if let Some(modules) = catalog["modules"].as_array() {
        for module in modules {
            let Some(id) = module["id"].as_str() else {
                continue;
            };
            if let Some(versions) = module["versions"].as_array() {
                for row in versions {
                    if row["digest"].as_str() == Some(expected_digest) {
                        if let Some(version) = row["version"].as_str() {
                            return Ok((id.to_owned(), version.to_owned()));
                        }
                    }
                }
            }
        }
    }
    if let Some(reason) = catalog["imports"].as_array().and_then(|rows| {
        rows.iter()
            .rev()
            .find(|row| row["digest"].as_str() == Some(expected_digest))
            .and_then(|row| row["error"].as_str())
    }) {
        return Err(format!("Companion smoke provider import rejected: {reason}"));
    }
    Err("Companion smoke provider was not installed after import.".into())
}

fn verify_feedback_provider(data_root: &Path, expected_id: &str) -> Result<(), String> {
    let feedback_path = data_root.join("config/framework/companion-feedback.json");
    if !feedback_path.exists() {
        return Ok(());
    }
    let raw = std::fs::read_to_string(&feedback_path)
        .map_err(|error| format!("Companion feedback config read failed: {error}"))?;
    let parsed: Value = serde_json::from_str(&raw)
        .map_err(|error| format!("Companion feedback config parse failed: {error}"))?;
    if parsed["provider"].as_str() != Some(expected_id) {
        return Err("Companion smoke provider ID does not match companion-feedback.json.".into());
    }
    Ok(())
}

async fn install_smoke_provider(app: &tauri::AppHandle) -> Result<(), String> {
    let package = std::env::var_os("OPENDESK_COMPANION_PROVIDER_PACKAGE");
    let expected = std::env::var("OPENDESK_COMPANION_PROVIDER_SHA256").ok();
    let Some(fixture) = parse_provider_fixture(package.as_deref(), expected.as_deref())? else {
        return Ok(());
    };
    let state = app.state::<AppState>();
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    let catalog = manager.import_package(&fixture.path).await?;
    let (id, version) = locate_imported_version(&catalog, &fixture.sha256)?;
    verify_feedback_provider(&state.data_root, &id)?;
    manager.select(&id, &version, &fixture.sha256).await?;
    manager.set_enabled(&id, true).await?;
    app.emit("modules-changed", ()).map_err(|e| e.to_string())?;
    Ok(())
}

#[cfg(windows)]
fn observe_panel(app: &tauri::AppHandle, view: &str, visible: bool, trace: &mut Vec<Value>) -> Result<(), String> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{GetWindowInfo, WINDOWINFO, WS_SIZEBOX};
    let panel = app.get_webview_window(crate::companion_panel::LABEL)
        .ok_or("Companion panel is missing")?;
    let hwnd = panel.hwnd().map_err(|e| e.to_string())?;
    let actual = panel.is_visible().map_err(|e| e.to_string())?;
    if actual != visible {
        return Err(format!("Unexpected {view} panel visibility: {actual}"));
    }
    let id = hwnd.0 as usize;
    if trace.first().is_some_and(|first| first["hwnd"] != json!(id)) {
        return Err(format!("Companion panel was replaced during {view}"));
    }
    trace.push(json!({"view":view, "visible":actual, "hwnd":id}));
    if !visible {
        return Ok(());
    }
    let mut info = WINDOWINFO {
        cbSize: std::mem::size_of::<WINDOWINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: the host owns this live panel and GetWindowInfo writes one WINDOWINFO.
    if unsafe { GetWindowInfo(hwnd.0, &mut info) } == 0 {
        return Err(std::io::Error::last_os_error().to_string());
    }
    let (w, c) = (info.rcWindow, info.rcClient);
    if info.dwStyle & WS_SIZEBOX == 0 {
        return Err("Companion panel lost its native resize style".into());
    }
    let insets = [c.left - w.left, c.top - w.top, w.right - c.right, w.bottom - c.bottom];
    if insets != [0; 4] {
        return Err(format!("Unexpected native frame around the companion panel: {insets:?}"));
    }
    Ok(())
}

// Resize only this isolated smoke window. Never move the user's mouse or send
// global input. Check the WebView -> controller -> persisted preferences path.
async fn resize_panel(app: &tauri::AppHandle) -> Result<(), String> {
    let panel = app.get_webview_window(crate::companion_panel::LABEL)
        .ok_or("Companion panel is missing")?;
    let config = app.state::<AppState>().data_root.join("config/framework/companion-feedback.json");
    panel.set_size(tauri::LogicalSize::new(360.0, 400.0)).map_err(|e| e.to_string())?;
    tokio::time::timeout(std::time::Duration::from_secs(6), async {
        loop {
            let saved: Value = serde_json::from_slice(&std::fs::read(&config).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
            let prefs = &saved["settings"];
            if prefs["panelWidth"] == 360 && prefs["panelHeight"] == 400 {
                return Ok::<(), String>(());
            }
            tokio::time::sleep(std::time::Duration::from_millis(60)).await;
        }
    }).await.map_err(|_| "Companion panel size was not persisted")?
}

// Only the explicit, isolated smoke process can exercise this path. The regular
// minimal host has no provider and must continue to pass without opening one.
async fn verify_panel(app: &tauri::AppHandle) -> Result<Option<Vec<Value>>, String> {
    let state = app.state::<AppState>();
    if !state.data_root.join("config/framework/companion-feedback.json").exists() {
        return Ok(None);
    }
    // The menu used to give the provider time to subscribe. Wait for the actual
    // initial snapshot before sending the first action, even on a cold startup.
    tokio::time::timeout(std::time::Duration::from_secs(12), async {
        while !state.smart.pet_quick_ready()? {
            if crate::companion_panel::desktop_context(app)?["locked"] == true {
                return Err("Smart panel unavailable: desktop reported user not present.".to_owned());
            }
            tokio::time::sleep(std::time::Duration::from_millis(60)).await;
        }
        Ok::<(), String>(())
    }).await.map_err(|_| "Companion provider snapshot not ready")??;
    let mut trace = Vec::new();
    let mut windows = None;
    for view in ["chat", "feed"] {
        app.emit_to("main", "smart-action", json!({"type":view})).map_err(|e| e.to_string())?;
        tokio::time::timeout(std::time::Duration::from_secs(12), async {
            loop {
                if state.smart.panel_ready(view)?
                    && state.smart.pet_quick_ready()?
                    && crate::companion_panel::desktop_context(app)?["panelVisible"] == true {
                    break Ok::<(), String>(());
                }
                tokio::time::sleep(std::time::Duration::from_millis(60)).await;
            }
        }).await.map_err(|_| format!("Companion panel {view} not ready"))??;
        #[cfg(windows)]
        observe_panel(app, view, true, &mut trace)?;
        if windows.replace(app.webview_windows().len()).is_some_and(|n| n != app.webview_windows().len()) {
            return Err("Companion panel was duplicated".into());
        }
        if view == "chat" {
            resize_panel(app).await?;
        } else {
            let panel = app.get_webview_window(crate::companion_panel::LABEL)
                .ok_or("Companion panel is missing")?;
            let size = panel.inner_size().map_err(|e| e.to_string())?
                .to_logical::<f64>(panel.scale_factor().map_err(|e| e.to_string())?);
            if (size.width - 360.0).abs() > 1.0 || (size.height - 400.0).abs() > 1.0 {
                return Err(format!("Reopened panel lost its size: {size:?}"));
            }
        }
        crate::companion_panel::hide(app)?;
        if crate::companion_panel::desktop_context(app)?["panelVisible"] != false {
            return Err("Companion panel did not hide".into());
        }
        #[cfg(windows)]
        observe_panel(app, view, false, &mut trace)?;
    }
    if let Some(pet_window) = app.get_webview_window(companion::LABEL) {
        let before = state.smart.pet_sync_requests();
        pet_window
            .eval("document.querySelector('.companion-avatar')?.click()")
            .map_err(|e| e.to_string())?;
        tokio::time::sleep(std::time::Duration::from_millis(600)).await;
        if state.smart.pet_sync_requests() != before {
            return Err("Pet bubble lost quick chat state after panel updates.".into());
        }
    }
    Ok(Some(trace))
}

async fn open_ready_menu(
    app: &tauri::AppHandle,
    model: &str,
    can_animate: bool,
) -> Result<companion_menu::MenuContext, String> {
    let state = app.state::<AppState>();
    let context = {
        let _guard = state.companion_show_lock.lock().await;
        let pet = state.settings.load()?.personalization.pet;
        let ready = state.companion_ready.lock().await;
        companion_menu::show(app, &pet, ready.as_deref(), model.to_owned(), can_animate)?
    };
    tokio::time::timeout(std::time::Duration::from_secs(20), async {
        loop {
            if state.companion_menu.is_ready(context.generation)? {
                break Ok::<(), String>(());
            }
            tokio::time::sleep(std::time::Duration::from_millis(30)).await;
        }
    })
    .await
    .map_err(|_| "Companion menu frontend/panel readiness timeout.")??;
    Ok(context)
}

fn menu_is_closed(app: &tauri::AppHandle) -> Result<bool, String> {
    Ok(app.state::<AppState>().companion_menu.context().is_err()
        && app
            .get_webview_window(companion_menu::LABEL)
            .map(|window| {
                window
                    .is_visible()
                    .map(|visible| !visible)
                    .map_err(|error| error.to_string())
            })
            .transpose()?
            .unwrap_or(true))
}

pub async fn run(app: tauri::AppHandle) {
    let state = app.state::<AppState>();
    let mut result = async {
        let settings = state.settings.load()?;
        if !settings.personalization.pet.enabled
            || settings.personalization.pet.mode != PetMode::Desktop
        {
            return Err(
                "Companion smoke requires an enabled desktop companion; pass --enable-companion."
                    .into(),
            );
        }
        state.settings.save(settings.clone())?;
        if state.settings.load()? != settings {
            return Err("Companion settings round trip failed.".into());
        }
        install_smoke_provider(&app).await?;
        {
            let _guard = state.companion_show_lock.lock().await;
            companion::show(&app, &settings.personalization.pet)?;
        }
        let model = tokio::time::timeout(std::time::Duration::from_secs(30), async {
            loop {
                if let Some(model) = state.companion_ready.lock().await.clone() {
                    break model;
                }
                tokio::time::sleep(std::time::Duration::from_millis(50)).await;
            }
        })
        .await
        .map_err(|_| "Companion image/frontend ready timeout.")?;
        if settings
            .personalization
            .pet
            .model_id
            .as_ref()
            .is_some_and(|expected| expected != &model)
        {
            return Err("Companion displayed a different model from the saved preference.".into());
        }
        if !companion::state(&app)?.visible {
            return Err("Companion was not visible after show.".into());
        }
        // Only the isolated --companion-smoke mode reaches this function.
        if std::env::args_os().any(|arg| arg == "--panel-only") {
            let trace = verify_panel(&app).await?.ok_or("Smart panel test requires a provider")?;
            return Ok(json!({
                "status":"passed", "appVersion":env!("CARGO_PKG_VERSION"),
                "frontendMounted":true, "companionImageReady":true,
                "smartPanelReadyAndReused":true, "panelTransitions":trace
            }));
        }
        // The real menu Vue surface must read its generation and report after nextTick.
        // Directly marking Rust ready here would not exercise the new WebView or ACL.
        let first_menu = open_ready_menu(&app, &model, true).await?;
        let menu_window = app.get_webview_window(companion_menu::LABEL).ok_or("Companion menu window missing")?;
        let menu_size = menu_window.inner_size().map_err(|error| error.to_string())?;
        let menu_position = menu_window.outer_position().map_err(|error| error.to_string())?;
        let monitor = menu_window.current_monitor().map_err(|error| error.to_string())?.ok_or("Companion menu monitor missing")?;
        let work_area = monitor.work_area();
        if menu_size.width > work_area.size.width || menu_size.height > work_area.size.height
            || menu_position.x < work_area.position.x || menu_position.y < work_area.position.y
            || i64::from(menu_position.x) + i64::from(menu_size.width) > i64::from(work_area.position.x) + i64::from(work_area.size.width)
            || i64::from(menu_position.y) + i64::from(menu_size.height) > i64::from(work_area.position.y) + i64::from(work_area.size.height) {
            return Err("Companion menu exceeded the monitor work area.".into());
        }
        let windows_before = app.webview_windows().len();
        let second_menu = open_ready_menu(&app, &model, false).await?;
        if second_menu.generation <= first_menu.generation || app.webview_windows().len() != windows_before || second_menu.can_animate {
            return Err("Companion menu did not reuse its owned surface with a new context.".into());
        }
        companion_menu::close(&app, Some(first_menu.generation))?;
        if !state.companion_menu.is_ready(second_menu.generation)? || !menu_window.is_visible().map_err(|error| error.to_string())? {
            return Err("A stale menu close hid the current menu.".into());
        }
        if state.companion_menu.mark_ready(first_menu.generation).is_ok()
            || companion_menu::authorize(&app, first_menu.generation, &settings.personalization.pet, Some(&model)).is_ok() {
            return Err("A stale companion menu generation was accepted.".into());
        }
        companion_menu::authorize(&app, second_menu.generation, &settings.personalization.pet, Some(&model))?;
        if state.settings.load()? != settings { return Err("Opening the companion menu changed saved settings.".into()); }
        companion_menu::close(&app, Some(second_menu.generation))?;
        if !menu_is_closed(&app)? { return Err("Companion menu stayed visible after close.".into()); }
        let mut legacy = serde_json::to_value(&settings).map_err(|error| error.to_string())?;
        legacy["personalization"]["pet"].as_object_mut().ok_or("Missing pet settings object")?.remove("actionMode");
        let legacy: Settings = serde_json::from_value(legacy).map_err(|error| error.to_string())?;
        if legacy.personalization.pet.action_mode != PetActionMode::Idle {
            return Err("Legacy pet settings did not default actionMode to idle.".into());
        }
        {
            let _guard = state.companion_show_lock.lock().await;
            let selected = state.settings.select_companion(Some(model.clone()))?;
            let mut expected = settings.personalization.pet.clone();
            expected.enabled = true;
            if expected.model_id.as_deref() != Some(model.as_str()) {
                expected.action_mode = PetActionMode::Idle;
            }
            expected.model_id = Some(model.clone());
            if selected.personalization.pet != expected {
                return Err("Selecting the active companion overwrote other pet preferences.".into());
            }
            let applied = recall_saved_companion(&app, &selected);
            complete_settings_change(&app, &state, selected, applied)?;
        }
        let resized = {
            let _guard = state.companion_show_lock.lock().await;
            let saved = state.settings.update_companion(CompanionChange::Size(256))?;
            let applied = companion::show(&app, &saved.personalization.pet);
            complete_settings_change(&app, &state, saved, applied)?
        };
        let window = app.get_webview_window(companion::LABEL).ok_or("Companion window missing after resize")?;
        let monitor = window.current_monitor().map_err(|error| error.to_string())?
            .ok_or("Companion monitor missing after resize")?;
        let work_width = f64::from(monitor.work_area().size.width);
        tokio::time::timeout(std::time::Duration::from_secs(2), async {
            loop {
                let size = window.inner_size().map_err(|error| error.to_string())?;
                let scale = window.scale_factor().map_err(|error| error.to_string())?;
                let expected_width = (companion::SPEECH_WIDTH.min((work_width / scale).floor()) * scale).round();
                let expected_height = ((256.0 + f64::from(companion::WINDOW_CHROME)) * scale).round();
                if (f64::from(size.width) - expected_width).abs() <= 1.0 && (f64::from(size.height) - expected_height).abs() <= 1.0 {
                    break Ok::<(), String>(());
                }
                tokio::time::sleep(std::time::Duration::from_millis(20)).await;
            }
        }).await.map_err(|_| "Companion native resize did not reach the saved size.")??;
        let appearance = state.settings.save_appearance(Theme::Ocean, UiStyle::Lumen, settings.frosted_glass, settings.stage_visual, !settings.close_to_tray)?;
        if appearance.personalization != resized.personalization {
            return Err("Saving appearance overwrote pet preferences.".into());
        }
        complete_settings_change(&app, &state, appearance, Ok(()))?;
        open_ready_menu(&app, &model, true).await?;
        {
            let _guard = state.companion_show_lock.lock().await;
            let in_app = state.settings.update_companion(CompanionChange::Mode(PetMode::InApp))?;
            let applied = recall_saved_companion(&app, &in_app);
            complete_settings_change(&app, &state, in_app, applied)?;
            if companion::state(&app)?.visible {
                return Err("Desktop window remained visible after switching to in-app mode.".into());
            }
            if !menu_is_closed(&app)? { return Err("Companion menu survived switching away from desktop mode.".into()); }
            let desktop = state.settings.update_companion(CompanionChange::Mode(PetMode::Desktop))?;
            let applied = recall_saved_companion(&app, &desktop);
            complete_settings_change(&app, &state, desktop, applied)?;
            if !companion::state(&app)?.visible {
                return Err("Desktop window did not return after switching mode.".into());
            }
            let disabled = state.settings.select_companion(None)?;
            complete_settings_change(&app, &state, disabled, companion::hide(&app))?;
            if companion::state(&app)?.visible {
                return Err("Companion remained visible after selecting no role.".into());
            }
            let disabled_update = state.settings.update_companion(CompanionChange::Animated(false))?;
            if disabled_update.personalization.pet.enabled || disabled_update.personalization.pet.model_id.is_some() {
                return Err("Updating a disabled companion silently selected or enabled a role.".into());
            }
            let restored = state.settings.save(settings.clone())?;
            let applied = companion::show(&app, &restored.personalization.pet);
            complete_settings_change(&app, &state, restored, applied)?;
        }
        open_ready_menu(&app, &model, true).await?;
        companion::hide(&app)?;
        if companion::state(&app)?.visible {
            return Err("Companion remained visible after hide.".into());
        }
        if !menu_is_closed(&app)? { return Err("Hiding the companion did not close its menu.".into()); }
        {
            let _guard = state.companion_show_lock.lock().await;
            companion::show(&app, &settings.personalization.pet)?;
        }
        if !companion::state(&app)?.visible {
            return Err("Companion did not reopen.".into());
        }
        let smart_panel = verify_panel(&app).await?;
        Ok::<Value, String>(json!({
            "smartPanelReadyAndReused":smart_panel.is_some(),
            "status":"passed", "appVersion":env!("CARGO_PKG_VERSION"), "frontendMounted":true,
            "settingsRoundTrip":true, "companionImageReady":true, "companionModel":model,
            "companionShowHide":true, "companionReopened":true, "windowOwnership":"same-process",
            "legacyActionModeDefault":true,"companionPartialUpdates":true,
            "companionSelectionPreservesPreferences":true,"appearancePreservesPet":true,
            "companionModeSwitch":true,"companionResize":true,"disabledCompanionRemainsDisabled":true,
            "menuPanelReady":true,"menuWindowReused":true,"menuStaleGenerationRejected":true,
            "menuClose":true,"menuClampedToWorkArea":true,"menuClosedOnPetHide":true,"menuClosedOnModeChange":true,
            "menuSizePhysical":{"width":menu_size.width,"height":menu_size.height},
            "menuPositionPhysical":{"x":menu_position.x,"y":menu_position.y}
        }))
    }
    .await;
    let cleanup = if let Ok(manager) = &state.modules {
        manager.shutdown().await
    } else {
        Ok(())
    };
    if let Err(error) = &cleanup {
        result = Err(format!(
            "Companion smoke module cleanup was not confirmed: {error}"
        ));
    } else if let Err(error) = state.worker.stop().await {
        result = Err(format!(
            "Companion smoke host worker cleanup failed: {error}"
        ));
    }
    let report = match &result {
        Ok(value) => value.clone(),
        Err(error) => json!({"status":"failed","error":error}),
    };
    let report_path = state.data_root.join("companion-smoke-result.json");
    let written = serde_json::to_vec_pretty(&report)
        .map_err(|error| error.to_string())
        .and_then(|bytes| std::fs::write(&report_path, bytes).map_err(|error| error.to_string()));
    if let Err(error) = &written {
        state
            .diagnostics
            .record("error", "companion.smoke_report", error);
    }
    if let Err(error) = cleanup {
        super::report_exit_failure(&app, &error);
        return;
    }
    state.exiting.store(true, Ordering::SeqCst);
    app.exit(if result.is_ok() && written.is_ok() {
        0
    } else {
        1
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn provider_fixture_validation_rejects_partial_relative_and_mismatched_inputs() {
        assert_eq!(parse_provider_fixture(None, None).unwrap(), None);
        assert!(parse_provider_fixture(Some(OsStr::new("C:\\a.ndpkg")), None).is_err());
        assert!(parse_provider_fixture(None, Some(&"a".repeat(64))).is_err());

        let root = std::env::temp_dir().join(format!("moku-companion-smoke-{}", uuid::Uuid::new_v4()));
        std::fs::create_dir_all(&root).unwrap();
        let pkg = root.join("virtual-partner-1.12.6.ndpkg");
        std::fs::write(&pkg, b"sample-package-payload").unwrap();
        let digest = format!("{:x}", Sha256::digest(b"sample-package-payload"));

        assert!(parse_provider_fixture(Some(OsStr::new("relative.ndpkg")), Some(&digest)).is_err());
        assert!(parse_provider_fixture(Some(root.as_os_str()), Some(&digest)).is_err());
        let txt = root.join("virtual-partner-1.12.6.txt");
        std::fs::write(&txt, b"sample-package-payload").unwrap();
        assert!(parse_provider_fixture(Some(txt.as_os_str()), Some(&digest)).is_err());
        assert!(parse_provider_fixture(Some(pkg.as_os_str()), Some(&digest.to_uppercase())).is_err());
        assert!(parse_provider_fixture(Some(pkg.as_os_str()), Some(&"0".repeat(64))).is_err());

        let parsed = parse_provider_fixture(Some(pkg.as_os_str()), Some(&digest))
            .unwrap()
            .unwrap();
        assert_eq!(parsed.path, pkg);
        assert_eq!(parsed.sha256, digest);

        let catalog = json!({
            "modules": [{
                "id": "virtual-partner",
                "versions": [{"version": "1.12.6", "digest": digest}]
            }],
            "imports": []
        });
        assert_eq!(
            locate_imported_version(&catalog, &parsed.sha256).unwrap(),
            ("virtual-partner".to_owned(), "1.12.6".to_owned())
        );

        let rejected = json!({
            "modules": [],
            "imports": [{"digest": parsed.sha256, "status": "rejected", "error": "PACKAGE_INCOMPATIBLE"}]
        });
        assert!(locate_imported_version(&rejected, &parsed.sha256)
            .unwrap_err()
            .contains("PACKAGE_INCOMPATIBLE"));

        std::fs::create_dir_all(root.join("config/framework")).unwrap();
        std::fs::write(
            root.join("config/framework/companion-feedback.json"),
            r#"{"schemaVersion":1,"provider":"virtual-partner"}"#,
        )
        .unwrap();
        assert!(verify_feedback_provider(&root, "virtual-partner").is_ok());
        assert!(verify_feedback_provider(&root, "other-plugin").is_err());

        std::fs::remove_dir_all(&root).unwrap();
    }
}
