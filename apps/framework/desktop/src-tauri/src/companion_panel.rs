//! One host-owned chat / activity view. The module never receives a native window handle.
use crate::{companion, validate_command_request, AppState};
use serde_json::{json, Value};
use tauri::{Manager, PhysicalPosition, PhysicalRect, PhysicalSize, State, WebviewWindow};

pub const LABEL: &str = "companion-panel";
pub(crate) const SUPPRESSED: &str = "COMPANION_PANEL_SUPPRESSED";

#[derive(Default)]
struct Protection {
    fullscreen: bool,
    locked: bool,
}

impl Protection {
    fn check(
        &self,
        automatic: bool,
        protect_fullscreen: bool,
        visible: bool,
    ) -> Result<(), String> {
        if self.locked || (automatic && (!visible || (protect_fullscreen && self.fullscreen))) {
            return Err(SUPPRESSED.into());
        }
        Ok(())
    }
}

#[cfg(windows)]
fn foreground_fullscreen(app: &tauri::AppHandle) -> Result<Option<bool>, String> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetDesktopWindow, GetForegroundWindow, GetShellWindow, GetWindowInfo, WINDOWINFO,
    };
    let mut info = WINDOWINFO {
        cbSize: std::mem::size_of::<WINDOWINFO>() as u32,
        ..Default::default()
    };
    // SAFETY: read geometry only. If the foreground changes mid-query, fall back to the shell.
    unsafe {
        let window = GetForegroundWindow();
        if window.is_null() {
            return Ok(None);
        }
        if window == GetDesktopWindow() || window == GetShellWindow() {
            return Ok(Some(false));
        }
        if GetWindowInfo(window, &mut info) == 0 {
            return Ok(None);
        }
    }
    // Use the client area. A maximized normal window has invisible borders larger than
    // its monitor. The actual content still stops at the title bar and taskbar.
    let r = info.rcClient;
    let center = |a, b| (f64::from(a) + f64::from(b)) / 2.0;
    let monitor = app
        .monitor_from_point(center(r.left, r.right), center(r.top, r.bottom))
        .map_err(|e| e.to_string())?;
    Ok(monitor.map(|m| {
        let (x, y) = (m.position().x, m.position().y);
        r.left <= x
            && r.top <= y
            && i64::from(r.right) >= i64::from(x) + i64::from(m.size().width)
            && i64::from(r.bottom) >= i64::from(y) + i64::from(m.size().height)
    }))
}

#[cfg(windows)]
fn protection(app: &tauri::AppHandle) -> Result<Protection, String> {
    use windows_sys::Win32::UI::Shell::{
        SHQueryUserNotificationState, QUNS_BUSY, QUNS_NOT_PRESENT, QUNS_PRESENTATION_MODE,
        QUNS_RUNNING_D3D_FULL_SCREEN,
    };
    // NOT_PRESENT includes locked sessions and screen savers. BUSY can also be reported for
    // background apps on the primary monitor. Prefer the actual active display when available.
    let mut state = 0;
    // SAFETY: the shell writes one QUERY_USER_NOTIFICATION_STATE to this local variable.
    let result = unsafe { SHQueryUserNotificationState(&mut state) };
    if result < 0 {
        return Err(format!(
            "Failed to check desktop notification state: 0x{result:08x}"
        ));
    }
    let locked = state == QUNS_NOT_PRESENT;
    let fullscreen = matches!(state, QUNS_RUNNING_D3D_FULL_SCREEN | QUNS_PRESENTATION_MODE)
        || (!locked && foreground_fullscreen(app)?.unwrap_or(state == QUNS_BUSY));
    Ok(Protection { fullscreen, locked })
}

#[cfg(not(windows))]
fn protection(_app: &tauri::AppHandle) -> Result<Protection, String> {
    Ok(Protection::default())
}

pub fn desktop_context(app: &tauri::AppHandle) -> Result<Value, String> {
    let guard = protection(app)?;
    let panel_visible = app
        .get_webview_window(LABEL)
        .map(|panel| panel.is_visible())
        .transpose()
        .map_err(|e| e.to_string())?
        .unwrap_or(false);
    Ok(json!({
        "visible": companion::state(app)?.visible,
        "fullscreen": guard.fullscreen,
        "locked": guard.locked,
        "panelVisible": panel_visible
    }))
}

type Bounds = PhysicalRect<i32, u32>;

const DEFAULT_WIDTH_DIP: f64 = 390.0;
const DEFAULT_HEIGHT_DIP: f64 = 540.0;
const MIN_WIDTH_DIP: f64 = 310.0;
const MIN_HEIGHT_DIP: f64 = 260.0;
const MAX_WIDTH_DIP: f64 = 920.0;
const MAX_HEIGHT_DIP: f64 = 1200.0;

fn live_size_dip(size: PhysicalSize<u32>, scale: f64) -> Option<(f64, f64)> {
    if size.width == 0 || size.height == 0 || !scale.is_finite() || scale <= 0.0 {
        return None;
    }
    Some((
        f64::from(size.width) / scale,
        f64::from(size.height) / scale,
    ))
}

// Work area, anchor and retained position are all physical. Only the requested panel is in DIPs.
fn layout(
    work: &Bounds,
    scale: f64,
    anchor: &Bounds,
    fixed: Option<PhysicalPosition<i32>>,
    preferred_dip: Option<(f64, f64)>,
) -> Result<Bounds, String> {
    let (req_w, req_h) = match preferred_dip {
        Some((w, h)) if w.is_finite() && h.is_finite() => (
            w.clamp(MIN_WIDTH_DIP, MAX_WIDTH_DIP),
            h.clamp(MIN_HEIGHT_DIP, MAX_HEIGHT_DIP),
        ),
        _ => (DEFAULT_WIDTH_DIP, DEFAULT_HEIGHT_DIP),
    };
    if !scale.is_finite()
        || scale <= 0.0
        || req_h * scale > f64::from(i32::MAX)
        || req_w * scale > f64::from(i32::MAX)
        || work.size.width == 0
        || work.size.height == 0
    {
        return Err("Invalid companion panel monitor geometry.".into());
    }
    let size = PhysicalSize::new(
        ((req_w * scale).ceil() as u32).min(work.size.width),
        ((req_h * scale).ceil() as u32).min(work.size.height),
    );
    let left = i64::from(work.position.x);
    let top = i64::from(work.position.y);
    let right = left + i64::from(work.size.width);
    let bottom = top + i64::from(work.size.height);
    let width = i64::from(size.width);
    let height = i64::from(size.height);
    let (x, y) = match fixed {
        Some(p) => (i64::from(p.x), i64::from(p.y)),
        None => {
            let a = i64::from(anchor.position.x);
            let b = a + i64::from(anchor.size.width);
            let gap = (8.0 * scale).ceil() as i64;
            // Keep the pet exposed on the outside edge, flipping to the roomier side.
            let x = if a - left >= right - b {
                a - gap - width
            } else {
                b + gap
            };
            (
                x,
                i64::from(anchor.position.y) + i64::from(anchor.size.height) - height,
            )
        }
    };
    Ok(Bounds {
        position: PhysicalPosition::new(
            x.clamp(left, (right - width).min(i64::from(i32::MAX))) as i32,
            y.clamp(top, (bottom - height).min(i64::from(i32::MAX))) as i32,
        ),
        size,
    })
}

// Tao's focused(false) only covers creation. Subsequent show() calls can steal keyboard
// focus, so use the same native path for both opening and hiding this owned window.
#[cfg(windows)]
fn place(
    panel: &WebviewWindow,
    bounds: Option<Bounds>,
    automatic: bool,
    top: bool,
) -> Result<(), String> {
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        SetWindowPos, HWND_NOTOPMOST, HWND_TOPMOST, SWP_FRAMECHANGED, SWP_HIDEWINDOW,
        SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SWP_SHOWWINDOW,
    };
    let hwnd = panel.hwnd().map_err(|e| e.to_string())?;
    let order = if top { HWND_TOPMOST } else { HWND_NOTOPMOST };
    let (x, y, width, height, mut flags) = match bounds {
        Some(rect) => (
            rect.position.x,
            rect.position.y,
            rect.size.width as i32,
            rect.size.height as i32,
            // Tao makes an undecorated top-level HWND borderless in WM_NCCALCSIZE.
            // Our native show path bypasses Tao's frame refresh. Force it here even
            // if this is the first show at the exact size used during creation.
            SWP_SHOWWINDOW | SWP_FRAMECHANGED,
        ),
        None => (
            0,
            0,
            0,
            0,
            SWP_HIDEWINDOW | SWP_NOZORDER | SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
        ),
    };
    if automatic {
        flags |= SWP_NOACTIVATE;
    }
    // SAFETY: the only HWND comes from this live host-owned panel. The call retains no pointers.
    if unsafe { SetWindowPos(hwnd.0, order, x, y, width, height, flags) } == 0 {
        return Err(format!(
            "Cannot update companion panel: {}",
            std::io::Error::last_os_error()
        ));
    }
    Ok(())
}

#[cfg(not(windows))]
fn place(
    panel: &WebviewWindow,
    bounds: Option<Bounds>,
    automatic: bool,
    top: bool,
) -> Result<(), String> {
    let Some(bounds) = bounds else {
        return panel.hide().map_err(|e| e.to_string());
    };
    panel
        .set_position(bounds.position)
        .map_err(|e| e.to_string())?;
    panel.set_size(bounds.size).map_err(|e| e.to_string())?;
    panel.set_always_on_top(top).map_err(|e| e.to_string())?;
    panel.show().map_err(|e| e.to_string())?;
    if !automatic {
        panel.set_focus().map_err(|e| e.to_string())?;
    }
    Ok(())
}

#[cfg(windows)]
#[repr(C)]
struct AccentPolicy {
    accent_state: u32,
    accent_flags: u32,
    gradient_color: u32,
    animation_id: u32,
}

#[cfg(windows)]
#[repr(C)]
struct WindowCompositionAttribData {
    attrib: u32,
    pv_data: *mut core::ffi::c_void,
    cb_data: usize,
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn GetModuleHandleA(lp_module_name: *const u8) -> *mut core::ffi::c_void;
    fn GetProcAddress(
        h_module: *mut core::ffi::c_void,
        lp_proc_name: *const u8,
    ) -> *const core::ffi::c_void;
}

#[cfg(windows)]
type SetWindowCompositionAttributeFn = unsafe extern "system" fn(
    windows_sys::Win32::Foundation::HWND,
    *mut WindowCompositionAttribData,
) -> i32;

#[cfg(windows)]
#[link(name = "dwmapi")]
extern "system" {
    fn DwmSetWindowAttribute(
        hwnd: windows_sys::Win32::Foundation::HWND,
        dw_attribute: u32,
        pv_attribute: *const core::ffi::c_void,
        cb_attribute: u32,
    ) -> i32;
}

// Keep the user's preference separate from the temporary Win32 move/size
// loop. A nonzero window property stores flags, never a data pointer.
// Older comctl32 does not export GetWindowSubclass by name.
#[cfg(windows)]
const PANEL_STATE: *const u16 = windows_sys::w!("MokuDesk.CompanionPanel.State");
#[cfg(windows)]
const INSTALLED: usize = 1;
#[cfg(windows)]
const WANTS_GLASS: usize = 2;
#[cfg(windows)]
const MOVING: usize = 4;

#[cfg(windows)]
fn glass_enabled(flags: usize) -> bool {
    flags & (WANTS_GLASS | MOVING) == WANTS_GLASS
}

#[cfg(windows)]
fn panel_flags(hwnd: windows_sys::Win32::Foundation::HWND) -> usize {
    // SAFETY: the property contains only the three integer flags above.
    unsafe { windows_sys::Win32::UI::WindowsAndMessaging::GetPropW(hwnd, PANEL_STATE) as usize }
}

#[cfg(windows)]
fn update_panel_flags(
    hwnd: windows_sys::Win32::Foundation::HWND,
    previous: usize,
    next: usize,
) -> Result<(), String> {
    use windows_sys::Win32::UI::WindowsAndMessaging::SetPropW;
    if previous == next {
        return Ok(());
    }
    // SAFETY: on the owner thread, storing a nonzero value, removed on WM_NCDESTROY.
    if unsafe { SetPropW(hwnd, PANEL_STATE, next as *mut core::ffi::c_void) } == 0 {
        return Err(format!(
            "无法更新小窗拖动状态：{}",
            std::io::Error::last_os_error()
        ));
    }
    if previous == 0 || (previous ^ next) & WANTS_GLASS != 0 {
        apply_corners(hwnd, next & WANTS_GLASS != 0);
    }
    if previous == 0 || glass_enabled(previous) != glass_enabled(next) {
        apply_acrylic(hwnd, glass_enabled(next));
    }
    Ok(())
}

#[cfg(windows)]
fn apply_corners(hwnd: windows_sys::Win32::Foundation::HWND, frosted: bool) {
    // DWMWA_WINDOW_CORNER_PREFERENCE = 33; DWMWCP_DONOTROUND = 1; DWMWCP_ROUND = 2
    // Match Win11 system corner rounding when Acrylic is enabled so corners never bleed blur.
    let corner: u32 = if frosted { 2 } else { 1 };
    // SAFETY: hwnd is a valid host-owned WebviewWindow handle; corner is a 4-byte stack u32.
    unsafe {
        let _ = DwmSetWindowAttribute(
            hwnd,
            33,
            (&corner as *const u32).cast::<core::ffi::c_void>(),
            std::mem::size_of::<u32>() as u32,
        );
    }
}

#[cfg(windows)]
fn apply_acrylic(hwnd: windows_sys::Win32::Foundation::HWND, frosted: bool) {
    // WCA_ACCENT_POLICY = 19; ACCENT_DISABLED = 0; ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
    // Using alpha=0x01 in gradient_color activates hardware DWM blur while letting CSS control exact theme tint & opacity.
    let mut policy = if frosted {
        AccentPolicy {
            accent_state: 4,
            accent_flags: 2,
            gradient_color: 0x0100_0000,
            animation_id: 0,
        }
    } else {
        AccentPolicy {
            accent_state: 0,
            accent_flags: 0,
            gradient_color: 0,
            animation_id: 0,
        }
    };
    let mut data = WindowCompositionAttribData {
        attrib: 19,
        pv_data: (&mut policy as *mut AccentPolicy).cast::<core::ffi::c_void>(),
        cb_data: std::mem::size_of::<AccentPolicy>(),
    };
    // SAFETY: resolve runtime-only user32 export SetWindowCompositionAttribute safely; no-op if unavailable.
    unsafe {
        let module = GetModuleHandleA(b"user32.dll\0".as_ptr());
        if !module.is_null() {
            let proc = GetProcAddress(module, b"SetWindowCompositionAttribute\0".as_ptr());
            if !proc.is_null() {
                let func: SetWindowCompositionAttributeFn = core::mem::transmute(proc);
                let _ = func(hwnd, &mut data);
            }
        }
    }
}

#[cfg(not(windows))]
fn apply_backdrop(_panel: &WebviewWindow, _frosted: bool) -> Result<(), String> {
    Ok(())
}

pub fn sync_backdrop(app: &tauri::AppHandle, frosted: bool) {
    if let Some(panel) = app.get_webview_window(LABEL) {
        if let Err(error) = apply_backdrop(&panel, frosted) {
            app.state::<AppState>()
                .diagnostics
                .record("error", "companion.panel.backdrop", &error);
        }
    }
}

pub fn hide(app: &tauri::AppHandle) -> Result<(), String> {
    if let Some(panel) = app.get_webview_window(LABEL) {
        place(&panel, None, false, false)?;
    }
    Ok(())
}

fn show(
    app: &tauri::AppHandle,
    automatic: bool,
    pinned: bool,
    protect_fullscreen: bool,
    frosted: bool,
    saved_size: Option<(u16, u16)>,
) -> Result<(), String> {
    let visible = companion::state(app)?.visible;
    protection(app)?.check(automatic, protect_fullscreen, visible)?;
    let existing = app.get_webview_window(LABEL);
    let pet = if visible {
        app.get_webview_window(companion::LABEL)
    } else {
        None
    };
    // An explicit opening is also available from the host when the desktop pet is off.
    let anchor = pet
        .or_else(|| app.get_webview_window("main"))
        .ok_or("Missing companion panel anchor.")?;
    let fixed = existing.as_ref().filter(|_| pinned);
    let monitor = fixed
        .unwrap_or(&anchor)
        .current_monitor()
        .map_err(|e| e.to_string())?
        .or(app.primary_monitor().map_err(|e| e.to_string())?)
        .ok_or("No monitor available for the companion panel.")?;
    let scale = monitor.scale_factor();
    // A reopened panel can move to the pet's monitor. Decode its existing size
    // at its own DPI before layout applies the destination monitor's scale.
    let preferred_dip = existing
        .as_ref()
        .and_then(|w| live_size_dip(w.inner_size().ok()?, w.scale_factor().ok()?))
        .or_else(|| saved_size.map(|(w, h)| (f64::from(w), f64::from(h))));
    let bounds = layout(
        monitor.work_area(),
        scale,
        &Bounds {
            position: anchor.outer_position().map_err(|e| e.to_string())?,
            size: anchor.outer_size().map_err(|e| e.to_string())?,
        },
        fixed
            .map(|w| w.outer_position())
            .transpose()
            .map_err(|e| e.to_string())?,
        preferred_dip,
    )?;
    let top = pinned
        || app
            .state::<AppState>()
            .settings
            .load()?
            .personalization
            .pet
            .always_on_top;
    let init_w = preferred_dip
        .map(|(w, _)| w.clamp(MIN_WIDTH_DIP, MAX_WIDTH_DIP))
        .unwrap_or(DEFAULT_WIDTH_DIP);
    let init_h = preferred_dip
        .map(|(_, h)| h.clamp(MIN_HEIGHT_DIP, MAX_HEIGHT_DIP))
        .unwrap_or(DEFAULT_HEIGHT_DIP);
    let panel = match existing {
        Some(window) => window,
        None => tauri::WebviewWindowBuilder::new(
            app,
            LABEL,
            tauri::WebviewUrl::App("index.html?window=companion-panel".into()),
        )
        .title("MokuDesk · 智能陪伴")
        .inner_size(init_w, init_h)
        .min_inner_size(MIN_WIDTH_DIP, MIN_HEIGHT_DIP)
        .max_inner_size(MAX_WIDTH_DIP, MAX_HEIGHT_DIP)
        .decorations(false)
        .transparent(true)
        .background_color(tauri::window::Color(0, 0, 0, 0))
        .shadow(false)
        .resizable(true)
        .minimizable(false)
        .maximizable(false)
        .focused(false)
        .visible(false)
        .skip_taskbar(true)
        .build()
        .map_err(|e| format!("Cannot create companion panel: {e}"))?,
    };
    // First creation can take long enough for a game or lock screen to take over.
    protection(app)?.check(
        automatic,
        protect_fullscreen,
        companion::state(app)?.visible,
    )?;
    apply_backdrop(&panel, frosted)?;
    place(&panel, Some(bounds), automatic, top)
}

fn parse_resize_hit_test(action: &str) -> Option<usize> {
    // Win32 WM_NCHITTEST hit-test codes for native frameless window resizing.
    match action {
        "resize:w" => Some(10),  // HTLEFT
        "resize:e" => Some(11),  // HTRIGHT
        "resize:n" => Some(12),  // HTTOP
        "resize:nw" => Some(13), // HTTOPLEFT
        "resize:ne" => Some(14), // HTTOPRIGHT
        "resize:s" => Some(15),  // HTBOTTOM
        "resize:sw" => Some(16), // HTBOTTOMLEFT
        "resize:se" => Some(17), // HTBOTTOMRIGHT
        _ => None,
    }
}

#[cfg(windows)]
fn packed_point(x: i32, y: i32) -> isize {
    ((y as u16 as isize) << 16) | x as u16 as isize
}

// tauri-runtime-wry's native resize border can post a pointer-shaped LPARAM.
// Normalize it and the WebView's caption / resize requests on the owner thread.
#[cfg(windows)]
unsafe extern "system" fn panel_proc(
    hwnd: windows_sys::Win32::Foundation::HWND,
    message: u32,
    hit: usize,
    mut param: isize,
    id: usize,
    _data: usize,
) -> isize {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        GetAsyncKeyState, GetCapture, ReleaseCapture, VK_LBUTTON, VK_RBUTTON,
    };
    use windows_sys::Win32::UI::Shell::{DefSubclassProc, RemoveWindowSubclass};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetCursorPos, GetSystemMetrics, IsChild, IsWindowVisible, RemovePropW, HTCAPTION,
        SM_SWAPBUTTON, WM_ENTERSIZEMOVE, WM_EXITSIZEMOVE, WM_NCDESTROY, WM_NCLBUTTONDOWN,
    };
    // SAFETY: comctl32 invokes this callback only on the owned panel's GUI
    // thread. Never dereference the incoming LPARAM or release another window.
    if message == WM_NCDESTROY {
        RemovePropW(hwnd, PANEL_STATE);
        RemoveWindowSubclass(hwnd, Some(panel_proc), id);
    } else if matches!(message, WM_ENTERSIZEMOVE | WM_EXITSIZEMOVE) {
        // Acrylic on Windows 10 can stall DWM during both moving and resizing.
        // Switch once at each boundary, never per WM_MOVE or WM_SIZE. Windows
        // also sends WM_EXITSIZEMOVE for a drag cancelled with Escape.
        let flags = panel_flags(hwnd);
        let next = if message == WM_ENTERSIZEMOVE {
            flags | MOVING
        } else {
            flags & !MOVING
        };
        if let Err(error) = update_panel_flags(hwnd, flags, next) {
            eprintln!("companion.panel.motion: {error}");
        }
    } else if message == WM_NCLBUTTONDOWN && (hit == HTCAPTION as usize || (10..=17).contains(&hit))
    {
        let primary = if GetSystemMetrics(SM_SWAPBUTTON) == 0 {
            VK_LBUTTON
        } else {
            VK_RBUTTON
        };
        if panel_flags(hwnd) & MOVING != 0
            || IsWindowVisible(hwnd) == 0
            || GetAsyncKeyState(i32::from(primary)) >= 0
        {
            return 0; // Ignore clicks released before the posted message arrives.
        }
        let captured = GetCapture();
        if !captured.is_null() {
            if captured != hwnd && IsChild(hwnd, captured) == 0 {
                return 0;
            }
            if ReleaseCapture() == 0 {
                return 0;
            }
        }
        let mut pt = POINT::default();
        if GetCursorPos(&mut pt) == 0 {
            return 0;
        }
        param = packed_point(pt.x, pt.y);
    }
    DefSubclassProc(hwnd, message, hit, param)
}

#[cfg(windows)]
fn configure_panel(
    hwnd: windows_sys::Win32::Foundation::HWND,
    frosted: bool,
) -> Result<(), String> {
    use windows_sys::Win32::UI::Shell::SetWindowSubclass;
    // Settings can be saved mid-drag. Keep MOVING set until Windows
    // ends the loop and restore only the latest requested effect.
    let previous = panel_flags(hwnd);
    // SAFETY: static callback and integer state on the owning thread.
    if previous & INSTALLED == 0 && unsafe { SetWindowSubclass(hwnd, Some(panel_proc), 1, 0) } == 0
    {
        return Err("无法注册小窗拖动和磨砂处理程序。".to_owned());
    }
    let next = INSTALLED | (previous & MOVING) | if frosted { WANTS_GLASS } else { 0 };
    update_panel_flags(hwnd, previous, next)
}

#[cfg(windows)]
fn apply_backdrop(window: &WebviewWindow, frosted: bool) -> Result<(), String> {
    let panel = window.clone();
    window
        .run_on_main_thread(move || {
            let result = panel
                .hwnd()
                .map_err(|e| e.to_string())
                .and_then(|hwnd| configure_panel(hwnd.0, frosted));
            if let Err(error) = result {
                panel.state::<AppState>().diagnostics.record(
                    "error",
                    "companion.panel.backdrop",
                    &error,
                );
            }
        })
        .map_err(|e| e.to_string())
}

#[cfg(windows)]
fn start_native_drag(window: &WebviewWindow, resize: Option<usize>) -> Result<(), String> {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetCursorPos, PostMessageW, HTCAPTION, WM_NCLBUTTONDOWN,
    };
    // Don't mark a Tao drag in progress or release capture before panel_proc
    // checks whether the initiating button is still down on the owner thread.
    let hit_test = resize.unwrap_or(HTCAPTION as usize);
    let hwnd = window.hwnd().map_err(|e| e.to_string())?;
    let mut pt = POINT::default();
    // SAFETY: post only an allowed non-client hit code and inline screen coordinates.
    if unsafe {
        GetCursorPos(&mut pt) == 0
            || PostMessageW(hwnd.0, WM_NCLBUTTONDOWN, hit_test, packed_point(pt.x, pt.y)) == 0
    } {
        return Err(format!(
            "无法移动小窗或调整大小：{}",
            std::io::Error::last_os_error()
        ));
    }
    Ok(())
}

#[cfg(not(windows))]
fn start_native_drag(window: &WebviewWindow, resize: Option<usize>) -> Result<(), String> {
    match resize {
        Some(_) => Err("当前系统不支持小窗边缘拖动。".into()),
        None => window.start_dragging().map_err(|e| e.to_string()),
    }
}

fn validate_action(label: &str, body: &tauri::ipc::InvokeBody, action: &str) -> Result<(), String> {
    let allowed: &[&str] = match action {
        "show" => &["main"],
        "hide" => &["main", LABEL],
        "drag" => &[LABEL],
        _ if parse_resize_hit_test(action).is_some() => &[LABEL],
        _ => return Err("Unknown companion panel action.".into()),
    };
    validate_command_request(label, allowed, body, &["action", "automatic", "pinned"])
}

#[tauri::command]
pub async fn companion_panel_window(
    action: String,
    automatic: bool,
    pinned: bool,
    window: WebviewWindow,
    request: tauri::ipc::Request<'_>,
    app: tauri::AppHandle,
    state: State<'_, AppState>,
) -> Result<(), String> {
    validate_action(window.label(), request.body(), &action)?;
    let resize = parse_resize_hit_test(&action);
    if action == "drag" || resize.is_some() {
        if !window.is_visible().map_err(|e| e.to_string())? {
            return Err("The companion panel is hidden.".into());
        }
        return start_native_drag(&window, resize);
    }
    if action == "hide" {
        let _guard = state.companion_show_lock.lock().await;
        return hide(&app);
    }
    let _guard = state.companion_show_lock.lock().await;
    state
        .smart
        .with_panel(|protect, frosted, saved_size| {
            show(&app, automatic, pinned, protect, frosted, saved_size)
        })
        .await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bounds(x: i32, y: i32, width: u32, height: u32) -> Bounds {
        Bounds {
            position: PhysicalPosition::new(x, y),
            size: PhysicalSize::new(width, height),
        }
    }

    #[test]
    fn inactive_provider_cannot_reopen_panel() {
        let runtime = crate::smart::Runtime::default();
        let result = tauri::async_runtime::block_on(runtime.with_panel(|_, _, _| Ok(())));
        assert_eq!(result.unwrap_err(), SUPPRESSED);
    }

    #[test]
    fn automatic_never_bypasses_a_hidden_pet_or_lock_screen() {
        let mut guard = Protection::default();
        assert!(guard.check(true, true, true).is_ok());
        assert!(guard.check(true, false, false).is_err());
        guard.fullscreen = true;
        assert!(guard.check(true, true, true).is_err());
        assert!(guard.check(true, false, true).is_ok());
        assert!(guard.check(false, true, true).is_ok());
        guard.locked = true;
        assert!(guard.check(true, false, true).is_err());
        assert!(guard.check(false, false, true).is_err());
    }

    #[test]
    fn panel_follows_pet_and_flips_with_negative_origins_and_dpi() {
        let work = bounds(-1920, -180, 1920, 1040);
        let left = layout(&work, 1.5, &bounds(-1900, -100, 300, 380), None, None).unwrap();
        assert_eq!(left.size, PhysicalSize::new(585, 810));
        assert_eq!(left.position, PhysicalPosition::new(-1588, -180));
        let right = layout(&work, 1.5, &bounds(-320, 500, 300, 380), None, None).unwrap();
        assert_eq!(right.position, PhysicalPosition::new(-917, 50));
        let custom = layout(
            &work,
            1.0,
            &bounds(-320, 500, 300, 380),
            None,
            Some((520.0, 680.0)),
        )
        .unwrap();
        assert_eq!(custom.size, PhysicalSize::new(520, 680));
    }

    #[test]
    fn pinned_panel_keeps_position_unless_work_area_shrinks() {
        let anchor = bounds(400, 400, 240, 300);
        let saved = PhysicalPosition::new(90, 64);
        let placed = layout(&bounds(0, 0, 1280, 720), 1.0, &anchor, Some(saved), None).unwrap();
        assert_eq!(placed.position, saved);
        let clamped = layout(&bounds(0, 10, 300, 440), 2.0, &anchor, Some(saved), None).unwrap();
        assert_eq!(clamped.position, PhysicalPosition::new(0, 10));
        assert_eq!(clamped.size, PhysicalSize::new(300, 440));
        assert!(layout(&anchor, f64::NAN, &anchor, None, None).is_err());
        assert!(layout(&bounds(0, 0, 0, 440), 1.0, &anchor, None, None).is_err());
    }

    #[test]
    #[cfg(windows)]
    fn native_move_and_resize_suspend_glass_until_exit_and_respect_setting_changes() {
        use std::ptr::{null, null_mut};
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            CreateWindowExW, DestroyWindow, SendMessageW, WM_ENTERSIZEMOVE, WM_EXITSIZEMOVE,
            WS_POPUP,
        };

        // SAFETY: exercise the real callback on a hidden test window owned and
        // destroyed by this thread, without sending mouse input to the desktop.
        unsafe {
            let hwnd = CreateWindowExW(
                0,
                windows_sys::w!("STATIC"),
                null(),
                WS_POPUP,
                0,
                0,
                64,
                64,
                null_mut(),
                null_mut(),
                null_mut(),
                null(),
            );
            assert!(!hwnd.is_null());
            let flags = || panel_flags(hwnd);
            let send = |message| SendMessageW(hwnd, message, 0, 0);
            configure_panel(hwnd, true).unwrap();
            assert!(glass_enabled(flags()));
            send(WM_ENTERSIZEMOVE);
            configure_panel(hwnd, true).unwrap(); // Size save during movement.
            assert_eq!(flags(), INSTALLED | MOVING | WANTS_GLASS);
            assert!(!glass_enabled(flags()));
            send(WM_EXITSIZEMOVE);
            assert!(glass_enabled(flags()));

            send(WM_ENTERSIZEMOVE);
            configure_panel(hwnd, false).unwrap();
            assert_eq!(flags(), INSTALLED | MOVING);
            send(WM_EXITSIZEMOVE);
            assert_eq!(flags(), INSTALLED);
            assert!(!glass_enabled(flags()));

            send(WM_ENTERSIZEMOVE);
            configure_panel(hwnd, true).unwrap();
            assert!(!glass_enabled(flags()));
            send(WM_EXITSIZEMOVE);
            assert!(glass_enabled(flags()));
            assert_ne!(DestroyWindow(hwnd), 0);
        }
    }

    #[test]
    #[cfg(windows)]
    fn resize_coordinates_preserve_negative_monitor_offsets() {
        let pos = packed_point(-1320, -12);
        assert_eq!(pos as i16, -1320);
        assert_eq!((pos >> 16) as i16, -12);
    }

    #[test]
    fn resized_panel_keeps_logical_dimensions_when_reopened_on_another_monitor() {
        let preferred = live_size_dip(PhysicalSize::new(900, 1200), 2.0);
        let work = bounds(-1920, 0, 1920, 1080);
        let anchor = bounds(-420, 820, 120, 120);
        let resized = layout(&work, 1.5, &anchor, None, preferred).unwrap();
        assert_eq!(resized.size, PhysicalSize::new(675, 900));
        assert_eq!(live_size_dip(resized.size, 0.0), None);
        assert_eq!(live_size_dip(PhysicalSize::new(0, 400), 1.25), None);
    }

    #[test]
    fn only_main_can_open_and_only_panel_can_drag() {
        let allowed = |label: &str, action: &str| {
            let body = tauri::ipc::InvokeBody::Json(json!({
                "action": action, "automatic": false, "pinned": false
            }));
            validate_action(label, &body, action).is_ok()
        };
        assert!(allowed("main", "show"));
        assert!(!allowed(LABEL, "show"));
        assert!(!allowed("main", "drag"));
        assert!(allowed(LABEL, "drag"));
        for (index, dir) in ["w", "e", "n", "nw", "ne", "s", "sw", "se"]
            .iter()
            .enumerate()
        {
            let action = format!("resize:{dir}");
            assert_eq!(parse_resize_hit_test(&action), Some(10 + index));
            assert!(allowed(LABEL, &action));
            assert!(!allowed("main", &action));
            assert!(!allowed("companion", &action));
        }
        assert!(!allowed(LABEL, "resize:invalid"));
        assert!(allowed("main", "hide"));
        assert!(allowed(LABEL, "hide"));
        assert!(!allowed("companion", "show"));
        assert!(!allowed("main", "open"));
        let extra = tauri::ipc::InvokeBody::Json(json!({
            "action": "show", "automatic": false, "pinned": false, "url": "x"
        }));
        assert!(validate_action("main", &extra, "show").is_err());
    }
}
