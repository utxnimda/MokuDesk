//! The desktop companion is an owned auxiliary surface, not a separate process.
use crate::personalization::{PetMode, PetSettings};
use serde::{Deserialize, Serialize};
use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex, OnceLock,
    },
    time::{Duration, Instant},
};
use tauri::{Emitter, Manager};

pub const LABEL: &str = "companion";
// A 420-DIP irregular cloud/dialogue bubble can extend 86% of its width to either side of the head.
// Reserve both sides up front so a new message never moves the avatar.
pub const SPEECH_WIDTH: f64 = 736.0;
// Up to 330 DIP for expanded organic cloud/dialogue bubble + tail, 35 for toolbar, 15 for padding/shadow.
pub const WINDOW_CHROME: u16 = 380;

#[derive(Debug, Clone, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct HitRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

impl HitRect {
    fn validate(&self) -> Result<(), String> {
        if !self.x.is_finite()
            || !self.y.is_finite()
            || !self.width.is_finite()
            || !self.height.is_finite()
            || self.width < 0.0
            || self.height < 0.0
            || self.width > 4096.0
            || self.height > 4096.0
        {
            return Err("Invalid companion hit rectangle.".into());
        }
        Ok(())
    }

    fn contains(&self, x: f64, y: f64) -> bool {
        self.width > 0.0
            && self.height > 0.0
            && x >= self.x
            && x <= self.x + self.width
            && y >= self.y
            && y <= self.y + self.height
    }
}

#[derive(Debug, Clone, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct CompanionHitMask {
    pub window_width: f64,
    pub window_height: f64,
    pub cols: u16,
    pub rows: u16,
    pub bits: Vec<u8>,
    #[serde(default)]
    pub hover_rects: Vec<HitRect>,
}

impl CompanionHitMask {
    pub fn validate(&self) -> Result<(), String> {
        if !self.window_width.is_finite()
            || !self.window_height.is_finite()
            || self.window_width < 1.0
            || self.window_height < 1.0
            || self.window_width > 4096.0
            || self.window_height > 4096.0
        {
            return Err("Invalid companion hit-mask dimensions.".into());
        }
        if self.cols == 0 || self.rows == 0 || self.cols > 128 || self.rows > 128 {
            return Err("Invalid companion hit-mask resolution.".into());
        }
        let expected_bytes = (usize::from(self.cols) * usize::from(self.rows)).div_ceil(8);
        if self.bits.len() != expected_bytes {
            return Err("Companion hit-mask bitset length mismatch.".into());
        }
        if self.hover_rects.len() > 8 {
            return Err("Too many companion hover rectangles.".into());
        }
        for rect in &self.hover_rects {
            rect.validate()?;
        }
        Ok(())
    }

    pub fn contains_primary(&self, lx: f64, ly: f64) -> bool {
        if !lx.is_finite()
            || !ly.is_finite()
            || lx < 0.0
            || ly < 0.0
            || lx >= self.window_width
            || ly >= self.window_height
        {
            return false;
        }
        let col = ((lx / self.window_width) * f64::from(self.cols)).floor() as usize;
        let row = ((ly / self.window_height) * f64::from(self.rows)).floor() as usize;
        let col = col.min(usize::from(self.cols) - 1);
        let row = row.min(usize::from(self.rows) - 1);
        let idx = row * usize::from(self.cols) + col;
        let byte = self.bits.get(idx / 8).copied().unwrap_or(0);
        (byte & (1u8 << (idx % 8))) != 0
    }

    pub fn contains_hover_rect(&self, lx: f64, ly: f64) -> bool {
        self.hover_rects.iter().any(|rect| rect.contains(lx, ly))
    }
}

struct HitTestState {
    mask: Mutex<Option<CompanionHitMask>>,
    drag_grace_until: Mutex<Option<Instant>>,
    loop_started: AtomicBool,
}

fn hit_test_state() -> &'static Arc<HitTestState> {
    static STATE: OnceLock<Arc<HitTestState>> = OnceLock::new();
    STATE.get_or_init(|| {
        Arc::new(HitTestState {
            mask: Mutex::new(None),
            drag_grace_until: Mutex::new(None),
            loop_started: AtomicBool::new(false),
        })
    })
}

fn evaluate_hit(
    mask: &CompanionHitMask,
    lx: f64,
    ly: f64,
    now: Instant,
    hover_until: &mut Option<Instant>,
) -> bool {
    if mask.contains_primary(lx, ly) {
        *hover_until = Some(now + Duration::from_millis(450));
        return true;
    }
    if hover_until.is_some_and(|until| now <= until) && mask.contains_hover_rect(lx, ly) {
        *hover_until = Some(now + Duration::from_millis(450));
        return true;
    }
    false
}

fn ensure_hit_test_loop(app: &tauri::AppHandle) {
    let state = Arc::clone(hit_test_state());
    if state.loop_started.swap(true, Ordering::AcqRel) {
        return;
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        let mut last_ignored: Option<bool> = None;
        let mut hover_until: Option<Instant> = None;
        loop {
            let Some(window) = handle.get_webview_window(LABEL) else {
                last_ignored = None;
                hover_until = None;
                std::thread::sleep(Duration::from_millis(220));
                continue;
            };
            if !window.is_visible().unwrap_or(false) {
                if last_ignored == Some(true) {
                    let _ = window.set_ignore_cursor_events(false);
                }
                last_ignored = None;
                hover_until = None;
                std::thread::sleep(Duration::from_millis(180));
                continue;
            }
            let now = Instant::now();
            let in_drag_grace = state
                .drag_grace_until
                .lock()
                .ok()
                .and_then(|g| *g)
                .is_some_and(|until| now <= until);
            if in_drag_grace {
                if last_ignored != Some(false) {
                    let _ = window.set_ignore_cursor_events(false);
                    last_ignored = Some(false);
                }
                std::thread::sleep(Duration::from_millis(30));
                continue;
            }
            let mask = state.mask.lock().ok().and_then(|g| g.clone());
            let Some(mask) = mask else {
                if last_ignored != Some(false) {
                    let _ = window.set_ignore_cursor_events(false);
                    last_ignored = Some(false);
                }
                std::thread::sleep(Duration::from_millis(60));
                continue;
            };
            let hit = (|| -> Option<bool> {
                let cursor = window.cursor_position().ok()?;
                let pos = window.outer_position().ok()?;
                let scale = window.scale_factor().ok()?;
                if !scale.is_finite() || scale <= 0.0 {
                    return Some(true);
                }
                let lx = (cursor.x - f64::from(pos.x)) / scale;
                let ly = (cursor.y - f64::from(pos.y)) / scale;
                Some(evaluate_hit(&mask, lx, ly, now, &mut hover_until))
            })()
            .unwrap_or(false);
            let next_ignore = !hit;
            if last_ignored != Some(next_ignore) {
                if window.set_ignore_cursor_events(next_ignore).is_ok() {
                    last_ignored = Some(next_ignore);
                }
            }
            std::thread::sleep(Duration::from_millis(28));
        }
    });
}

pub fn set_hit_mask(
    window: &tauri::WebviewWindow,
    mask: Option<CompanionHitMask>,
) -> Result<(), String> {
    if window.label() != LABEL {
        return Err("Only the companion surface may update its hit mask.".into());
    }
    if let Some(ref m) = mask {
        m.validate()?;
    }
    let state = hit_test_state();
    if let Ok(mut guard) = state.mask.lock() {
        *guard = mask.clone();
    }
    if mask.is_none() {
        let _ = window.set_ignore_cursor_events(false);
    } else if let Some(ref m) = mask {
        ensure_hit_test_loop(window.app_handle());
        if let (Ok(cursor), Ok(pos), Ok(scale)) = (
            window.cursor_position(),
            window.outer_position(),
            window.scale_factor(),
        ) {
            if scale.is_finite() && scale > 0.0 {
                let lx = (cursor.x - f64::from(pos.x)) / scale;
                let ly = (cursor.y - f64::from(pos.y)) / scale;
                let hit = m.contains_primary(lx, ly);
                let _ = window.set_ignore_cursor_events(!hit);
            }
        }
    }
    Ok(())
}

fn window_size(size: u16, display: Option<(u32, f64)>) -> tauri::LogicalSize<f64> {
    let preferred = (f64::from(size) + 80.0).max(SPEECH_WIDTH);
    let width = match display {
        Some((pixels, scale)) if pixels > 0 && scale.is_finite() && scale > 0.0 => {
            preferred.min((f64::from(pixels) / scale).floor().max(1.0))
        }
        _ => preferred,
    };
    tauri::LogicalSize::new(width, f64::from(size) + f64::from(WINDOW_CHROME))
}

/// Positions and work areas are physical pixels; requested content size is logical.
/// Keep an already-valid position exactly, including on monitors with negative origins.
fn clamp_position(
    position: tauri::PhysicalPosition<i32>,
    logical_size: tauri::LogicalSize<f64>,
    scale_factor: f64,
    work_area: &tauri::PhysicalRect<i32, u32>,
) -> Result<tauri::PhysicalPosition<i32>, String> {
    let physical_width = (logical_size.width * scale_factor).ceil();
    let physical_height = (logical_size.height * scale_factor).ceil();
    if !scale_factor.is_finite()
        || scale_factor <= 0.0
        || !physical_width.is_finite()
        || !physical_height.is_finite()
        || physical_width <= 0.0
        || physical_height <= 0.0
        || physical_width > f64::from(u32::MAX)
        || physical_height > f64::from(u32::MAX)
    {
        return Err("Invalid companion size or monitor scale factor.".into());
    }
    let clamp_axis = |value: i32, origin: i32, extent: u32, window_extent: f64| {
        let minimum = i64::from(origin);
        // A window larger than the available work area stays anchored at its origin,
        // keeping its controls reachable instead of creating an invalid clamp range.
        let maximum = (minimum + i64::from(extent) - window_extent as i64)
            .max(minimum)
            .min(i64::from(i32::MAX));
        i64::from(value).clamp(minimum, maximum) as i32
    };
    Ok(tauri::PhysicalPosition::new(
        clamp_axis(
            position.x,
            work_area.position.x,
            work_area.size.width,
            physical_width,
        ),
        clamp_axis(
            position.y,
            work_area.position.y,
            work_area.size.height,
            physical_height,
        ),
    ))
}

#[derive(Serialize)]
pub struct CompanionState {
    pub visible: bool,
}

pub fn state(app: &tauri::AppHandle) -> Result<CompanionState, String> {
    let visible = match app.get_webview_window(LABEL) {
        Some(window) => window.is_visible().map_err(|e| e.to_string())?,
        None => false,
    };
    Ok(CompanionState { visible })
}

pub fn show(app: &tauri::AppHandle, settings: &PetSettings) -> Result<(), String> {
    if !settings.enabled || settings.mode != PetMode::Desktop {
        return Err("Save enabled desktop companion mode before opening its window.".into());
    }
    // Choose the monitor before resizing so widening the speech area cannot
    // switch displays. A new pet initially follows the main window.
    let existing = app.get_webview_window(LABEL);
    let anchor = existing.clone().or_else(|| app.get_webview_window("main"));
    let monitor = if let Some(window) = anchor {
        window.current_monitor().map_err(|e| e.to_string())?
    } else {
        None
    }
    .or(app.primary_monitor().map_err(|e| e.to_string())?);
    let size = window_size(
        settings.size,
        monitor.as_ref().map(|m| (m.work_area().size.width, m.scale_factor())),
    );
    if let Some(window) = existing {
        let previous_position = window.outer_position().map_err(|e| e.to_string())?;
        window.set_size(size).map_err(|e| e.to_string())?;
        if let Some(monitor) = monitor {
            let position = clamp_position(
                previous_position,
                size,
                monitor.scale_factor(),
                monitor.work_area(),
            )?;
            if position != previous_position {
                window.set_position(position).map_err(|e| e.to_string())?;
            }
        }
        window
            .set_always_on_top(settings.always_on_top)
            .map_err(|e| e.to_string())?;
        window.show().map_err(|e| e.to_string())?;
        ensure_hit_test_loop(app);
        app.state::<crate::AppState>().smart.wake();
        window
            .emit("companion-visibility-changed", true)
            .map_err(|e| e.to_string())?;
        return Ok(());
    }
    let window = tauri::WebviewWindowBuilder::new(
        app,
        LABEL,
        tauri::WebviewUrl::App("index.html?surface=companion".into()),
    )
    .title("MokuDesk Companion")
    .inner_size(size.width, size.height)
    .decorations(false)
    .transparent(true)
    .background_color(tauri::window::Color(0, 0, 0, 0))
    .shadow(false)
    .resizable(false)
    .focused(false)
    .skip_taskbar(true)
    .always_on_top(settings.always_on_top)
    .visible(false)
    .build()
    .map_err(|e| format!("Cannot create desktop companion: {e}"))?;
    let position_result = (|| -> Result<(), String> {
        if let Some(monitor) = monitor {
            let area = monitor.work_area();
            let corner = clamp_position(
                tauri::PhysicalPosition::new(i32::MAX, i32::MAX),
                size,
                monitor.scale_factor(),
                area,
            )?;
            let x = corner.x.saturating_sub(24).max(area.position.x);
            let y = corner.y.saturating_sub(24).max(area.position.y);
            window
                .set_position(tauri::PhysicalPosition::new(x, y))
                .map_err(|e| e.to_string())?;
        }
        window.show().map_err(|e| e.to_string())?;
        ensure_hit_test_loop(app);
        app.state::<crate::AppState>().smart.wake();
        Ok(())
    })();
    if position_result.is_err() {
        let _ = window.destroy();
    }
    position_result
}

pub fn hide(app: &tauri::AppHandle) -> Result<(), String> {
    crate::companion_panel::hide(app)?;
    crate::companion_menu::close(app, None)?;
    if let Ok(mut guard) = hit_test_state().mask.lock() {
        *guard = None;
    }
    if let Some(window) = app.get_webview_window(LABEL) {
        let _ = window.set_ignore_cursor_events(false);
        window.hide().map_err(|e| e.to_string())?;
        window
            .emit("companion-visibility-changed", false)
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

pub fn start_drag(window: &tauri::WebviewWindow) -> Result<(), String> {
    if window.label() != LABEL {
        return Err("Only the companion surface may start its own drag.".into());
    }
    if let Ok(mut guard) = hit_test_state().drag_grace_until.lock() {
        *guard = Some(Instant::now() + Duration::from_millis(450));
    }
    let _ = window.set_ignore_cursor_events(false);
    window.start_dragging().map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tauri::{LogicalSize, PhysicalPosition, PhysicalRect, PhysicalSize};

    fn area(x: i32, y: i32, width: u32, height: u32) -> PhysicalRect<i32, u32> {
        PhysicalRect {
            position: PhysicalPosition::new(x, y),
            size: PhysicalSize::new(width, height),
        }
    }

    #[test]
    fn side_bubbles_share_a_stable_center_and_fit_narrow_scaled_displays() {
        assert_eq!(window_size(160, None), LogicalSize::new(736.0, 540.0));
        let normal = window_size(256, Some((1920, 1.5)));
        assert_eq!(normal, LogicalSize::new(736.0, 636.0));
        assert!(normal.width / 2.0 >= 420.0 * 0.86 + 6.0);
        assert_eq!(window_size(512, Some((1920, 1.5))).width, 736.0);

        let work = area(-775, 24, 775, 1080);
        let narrow = window_size(256, Some((work.size.width, 1.5)));
        assert_eq!(narrow, LogicalSize::new(516.0, normal.height));
        let corner = clamp_position(PhysicalPosition::new(0, 1200), narrow, 1.5, &work).unwrap();
        assert_eq!(corner, PhysicalPosition::new(-774, 150));
    }

    #[test]
    fn valid_position_is_preserved_when_resizing_or_shrinking() {
        let work = area(0, 0, 1920, 1040);
        let position = PhysicalPosition::new(350, 420);
        for size in [
            LogicalSize::new(336.0, 356.0),
            LogicalSize::new(240.0, 260.0),
        ] {
            assert_eq!(
                clamp_position(position, size, 1.0, &work).unwrap(),
                position
            );
        }
    }

    #[test]
    fn growing_from_160_to_256_repositions_only_the_overflowing_edges() {
        let work = area(0, 0, 1920, 1040);
        let old_position = PhysicalPosition::new(1656, 756); // 240x260, 24px inset.
        assert_eq!(
            clamp_position(old_position, LogicalSize::new(240.0, 260.0), 1.0, &work).unwrap(),
            old_position
        );
        assert_eq!(
            clamp_position(old_position, LogicalSize::new(336.0, 356.0), 1.0, &work).unwrap(),
            PhysicalPosition::new(1584, 684)
        );
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(100, 756),
                LogicalSize::new(336.0, 356.0),
                1.0,
                &work
            )
            .unwrap(),
            PhysicalPosition::new(100, 684)
        );
    }

    #[test]
    fn negative_monitor_origins_and_fractional_dpi_use_physical_bounds() {
        let work = area(-2560, -200, 2560, 1400);
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(-300, 1000),
                LogicalSize::new(336.0, 356.0),
                1.5,
                &work
            )
            .unwrap(),
            PhysicalPosition::new(-504, 666)
        );
        let valid = PhysicalPosition::new(-2200, -100);
        assert_eq!(
            clamp_position(valid, LogicalSize::new(336.0, 356.0), 1.5, &work).unwrap(),
            valid
        );
        let fractional = area(0, 0, 1200, 900);
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(1100, 800),
                LogicalSize::new(241.0, 261.0),
                1.25,
                &fractional
            )
            .unwrap(),
            PhysicalPosition::new(898, 573)
        );
    }

    #[test]
    fn offscreen_and_oversized_windows_stay_reachable_without_overflow() {
        let work = area(-1920, 40, 1920, 1000);
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(-3000, -400),
                LogicalSize::new(240.0, 260.0),
                1.0,
                &work
            )
            .unwrap(),
            work.position
        );
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(300, 300),
                LogicalSize::new(3000.0, 2000.0),
                1.0,
                &work
            )
            .unwrap(),
            work.position
        );
        let extreme = area(i32::MAX - 100, i32::MIN, 500, 500);
        assert_eq!(
            clamp_position(
                PhysicalPosition::new(i32::MAX, i32::MIN),
                LogicalSize::new(240.0, 260.0),
                1.0,
                &extreme
            )
            .unwrap(),
            PhysicalPosition::new(i32::MAX, i32::MIN)
        );
    }

    #[test]
    fn invalid_dpi_is_rejected() {
        let work = area(0, 0, 1920, 1040);
        for scale in [0.0, -1.0, f64::NAN, f64::INFINITY] {
            assert!(clamp_position(
                PhysicalPosition::new(0, 0),
                LogicalSize::new(240.0, 260.0),
                scale,
                &work
            )
            .is_err());
        }
    }

    #[test]
    fn hit_mask_distinguishes_transparent_pixels_opaque_pixels_and_hover_toolbar() {
        // 4x4 grid over 200x200 window; mark cell (2, 1) opaque (index 1*4 + 2 = 6 -> bit 6 of byte 0)
        let mask = CompanionHitMask {
            window_width: 200.0,
            window_height: 200.0,
            cols: 4,
            rows: 4,
            bits: vec![1u8 << 6, 0],
            hover_rects: vec![HitRect {
                x: 60.0,
                y: 165.0,
                width: 80.0,
                height: 30.0,
            }],
        };
        assert!(mask.validate().is_ok());

        let t0 = Instant::now();
        let mut hover_until = None;
        // Transparent top-left passes through
        assert!(!evaluate_hit(&mask, 10.0, 10.0, t0, &mut hover_until));
        // Hidden toolbar area passes through when pet was not recently hovered
        assert!(!evaluate_hit(&mask, 100.0, 180.0, t0, &mut hover_until));
        // Opaque character pixel (col=2 -> x=120, row=1 -> y=70) captures input
        assert!(evaluate_hit(&mask, 120.0, 70.0, t0, &mut hover_until));
        // Sliding cursor down onto hover toolbar right after hovering pet keeps capturing
        assert!(evaluate_hit(
            &mask,
            100.0,
            180.0,
            t0 + Duration::from_millis(120),
            &mut hover_until
        ));
        // After hover grace expires, hidden toolbar area becomes click-through again
        assert!(!evaluate_hit(
            &mask,
            100.0,
            180.0,
            t0 + Duration::from_secs(2),
            &mut hover_until
        ));

        // Invalid bitset length is rejected
        let bad = CompanionHitMask {
            bits: vec![0],
            ..mask
        };
        assert!(bad.validate().is_err());
    }
}
