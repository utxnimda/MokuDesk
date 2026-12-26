//! Host-owned background clock and narrowly scoped companion surfaces.
use crate::{companion, companion_menu, companion_panel, settings, AppState};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    path::Path,
    sync::{atomic::Ordering, Mutex},
    time::Duration,
};
use tauri::{Emitter, Manager, State};
use tokio::sync::{Mutex as AsyncMutex, Notify};

const LEVELS: [&str; 5] = ["record", "status", "badge", "bubble", "panel"];
const KINDS: [&str; 10] = [
    "proactive",
    "reply",
    "assigned",
    "outing",
    "share",
    "receipt",
    "draft",
    "thought",
    "memory",
    "error",
];

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum BubbleStyle {
    Auto,
    Dialogue,
    Cloud,
    Round,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
enum BubbleLayout {
    Expanded,
    Expandable,
    Summary,
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Preferences {
    enabled: bool,
    paused: bool,
    mute_until: u64,
    privacy: bool,
    fullscreen: bool,
    unshared: bool,
    muted_sources: Vec<String>,
    bubble_seconds: u8,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    bubble_style: Option<BubbleStyle>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    bubble_layout: Option<BubbleLayout>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    chat_opacity: Option<u8>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    chat_frosted: Option<bool>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    panel_width: Option<u16>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    panel_height: Option<u16>,
    interval_minutes: u8,
    levels: BTreeMap<String, String>,
}
impl Preferences {
    fn validate(&self) -> Result<(), String> {
        if !(3..=60).contains(&self.bubble_seconds)
            || self.interval_minutes > 120
            || self.chat_opacity.is_some_and(|v| !(35..=100).contains(&v))
            || self.panel_width.is_some_and(|v| !(310..=920).contains(&v))
            || self.panel_height.is_some_and(|v| !(260..=1200).contains(&v))
            || self.mute_until > 9_007_199_254_740_991
            || self.muted_sources.len() > 32
            || self
                .muted_sources
                .iter()
                .any(|s| s.is_empty() || s.len() > 80)
            || self.levels.len() != KINDS.len()
            || KINDS.iter().any(|k| {
                !self
                    .levels
                    .get(*k)
                    .is_some_and(|v| LEVELS.contains(&v.as_str()))
            })
        {
            return Err("Invalid companion feedback settings".into());
        }
        Ok(())
    }
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Saved {
    schema_version: u32,
    provider: String,
    settings: Preferences,
}
fn read_config(path: &Path) -> Result<Option<Saved>, String> {
    let text = match std::fs::read_to_string(path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(e.to_string()),
        Ok(t) => t,
    };
    let saved: Saved = serde_json::from_str(&text)
        .map_err(|e| format!("Invalid companion feedback file, preserved: {e}"))?;
    if saved.schema_version != 1 {
        return Err("Unsupported companion feedback version, file preserved".into());
    }
    saved.settings.validate()?;
    Ok(Some(saved))
}

#[derive(Clone, Debug)]
struct PanelPrefs {
    fullscreen: bool,
    frosted: bool,
    saved_size: Option<(u16, u16)>,
}

impl PanelPrefs {
    fn from_saved(saved: &Saved) -> Self {
        let saved_size = match (saved.settings.panel_width, saved.settings.panel_height) {
            (Some(w), Some(h)) => Some((w, h)),
            _ => None,
        };
        Self {
            fullscreen: saved.settings.fullscreen,
            frosted: saved.settings.chat_frosted.unwrap_or(false),
            saved_size,
        }
    }
}

#[derive(Default)]
struct Active {
    config: Option<Saved>,
    topic: Option<String>,
    sources: Vec<String>,
    media: Vec<String>,
}
#[derive(Default)]
pub struct Runtime {
    active: AsyncMutex<Active>,
    panel_prefs: Mutex<Option<PanelPrefs>>,
    wake: Notify,
    presentation: Mutex<Value>,
    panel_read: std::sync::atomic::AtomicBool,
    pet_sync_requests: std::sync::atomic::AtomicUsize,
}

impl Runtime {
    fn set_panel_prefs(&self, config: Option<&Saved>) {
        if let Ok(mut guard) = self.panel_prefs.lock() {
            *guard = config.map(PanelPrefs::from_saved);
        }
    }
    pub fn wake(&self) {
        self.wake.notify_one();
    }
    pub(crate) fn remote_pet_summary(&self) -> Value {
        self.presentation
            .lock()
            .ok()
            .and_then(|guard| guard.get("pet").cloned())
            .unwrap_or(Value::Null)
    }
    pub(crate) fn pet_sync_requests(&self) -> usize {
        self.pet_sync_requests.load(Ordering::SeqCst)
    }
    pub(crate) fn pet_quick_ready(&self) -> Result<bool, String> {
        let current = self
            .presentation
            .lock()
            .map_err(|_| "COMPANION_STATE_LOCK")?;
        Ok(current["pet"]["quick"]["topicId"]
            .as_str()
            .is_some_and(|id| !id.is_empty()))
    }
    pub(crate) fn panel_ready(&self, view: &str) -> Result<bool, String> {
        let current = self
            .presentation
            .lock()
            .map_err(|_| "COMPANION_STATE_LOCK")?;
        Ok(self.panel_read.load(Ordering::SeqCst)
            && current["panel"]["view"] == view
            && current["panel"]["visible"] == true
            && current["panel"]["snapshot"]["v"] == 1)
    }
    // Read panel display prefs without blocking on in-flight companion.snapshot / companion.send RPCs.
    pub async fn with_panel<T>(
        &self,
        show: impl FnOnce(bool, bool, Option<(u16, u16)>) -> Result<T, String>,
    ) -> Result<T, String> {
        let prefs = self
            .panel_prefs
            .lock()
            .map_err(|_| "COMPANION_STATE_LOCK")?
            .clone()
            .ok_or(companion_panel::SUPPRESSED)?;
        show(prefs.fullscreen, prefs.frosted, prefs.saved_size)
    }
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "camelCase", deny_unknown_fields)]
pub enum Request {
    Status,
    Save {
        provider: String,
        settings: Preferences,
    },
    Preview {
        provider: String,
    },
    Topic {
        id: Option<String>,
    },
    Send {
        message: Value,
    },
    Source {
        url: String,
    },
}

fn update_event(key: &str) -> &'static str {
    match key {
        "pet" => "smart-update-pet",
        "panel" => "smart-update-panel",
        "menu" => "smart-update-menu",
        _ => "smart-update",
    }
}

fn clear(app: &tauri::AppHandle, runtime: &Runtime) -> Result<(), String> {
    *runtime
        .presentation
        .lock()
        .map_err(|_| "COMPANION_STATE_LOCK")? = Value::Null;
    for label in [
        companion::LABEL,
        companion_panel::LABEL,
        companion_menu::LABEL,
    ] {
        if let Some(key) = surface(label) {
            app.emit_to(
                tauri::EventTarget::webview_window(label),
                update_event(key),
                Value::Null,
            )
            .map_err(|e| e.to_string())?;
        }
    }
    companion_panel::hide(app)
}

#[tauri::command]
pub async fn smart_request(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
    request: Request,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("COMPANION_WINDOW_FORBIDDEN".into());
    }
    let manager = state.modules.as_ref().map_err(Clone::clone)?;
    let runtime = &state.smart;
    let mut active = runtime.active.lock().await;
    let path = state
        .data_root
        .join("config/framework/companion-feedback.json");
    let stored = read_config(&path)?;
    let provider = manager.companion_provider(stored.as_ref().map(|s| s.provider.as_str()))?;
    let Some(provider) = provider else {
        if active.config.take().is_some() {
            runtime.set_panel_prefs(None);
            active.topic = None;
            active.sources.clear();
            active.media.clear();
            clear(&app, runtime)?;
        }
        return Ok(Value::Null);
    };
    let mut saved = stored.filter(|s| s.provider == provider);
    let enabled = saved.as_ref().is_some_and(|s| s.settings.enabled);
    let paused = saved.as_ref().is_some_and(|s| s.settings.paused);
    match request {
        Request::Status => {}
        Request::Save {
            provider: expected,
            settings,
        } => {
            if expected != provider {
                return Err("COMPANION_PROVIDER_CHANGED".into());
            }
            settings.validate()?;
            let frosted = settings.chat_frosted.unwrap_or(false);
            let config = Saved {
                provider: provider.clone(),
                schema_version: 1,
                settings,
            };
            settings::write_config(&path, &config)?;
            companion_panel::sync_backdrop(&app, frosted);
            saved = Some(config);
        }
        Request::Preview { provider: expected } => {
            if expected != provider {
                return Err("COMPANION_PROVIDER_CHANGED".into());
            }
            let data = manager
                .companion_request(
                    &provider,
                    enabled,
                    paused,
                    "companion.snapshot",
                    json!({"tick":false}),
                )
                .await?;
            return Ok(data["summary"].clone());
        }
        _ if !enabled => return Err("COMPANION_DISABLED".into()),
        Request::Topic { id } => {
            if id.as_ref().is_some_and(|s| s.len() > 160) {
                return Err("INVALID_TOPIC".into());
            }
            active.topic = id;
            runtime.wake.notify_one();
            return Ok(Value::Null);
        }
        Request::Send { message } => {
            if message.to_string().len() > 32000 {
                return Err("MESSAGE_TOO_LARGE".into());
            }
            // Release active mutex before awaiting worker RPC so UI panel open / polling never stall.
            drop(active);
            let result = manager
                .companion_request(&provider, true, paused, "companion.send", message)
                .await?;
            runtime.wake.notify_one();
            return Ok(result);
        }
        Request::Source { url } => {
            if !active.sources.contains(&url) {
                return Err("COMPANION_SOURCE_EXPIRED".into());
            }
            drop(active);
            return manager
                .companion_request(
                    &provider,
                    true,
                    paused,
                    "companion.source",
                    json!({"url":url}),
                )
                .await;
        }
    }
    let next = saved.as_ref().filter(|s| s.settings.enabled).cloned();
    let previous = active.config.take();
    let changed = previous.as_ref().map(|s| &s.provider) != next.as_ref().map(|s| &s.provider);
    if changed {
        active.topic = None;
        active.sources.clear();
        active.media.clear();
        runtime.set_panel_prefs(None);
        clear(&app, runtime)?;
    }
    runtime.set_panel_prefs(next.as_ref());
    active.config = next;
    if active.config.is_some() {
        runtime.wake.notify_one();
    } else if previous.is_some_and(|s| s.provider == provider) {
        manager
            .companion_request(&provider, false, false, "companion.control", json!({}))
            .await?;
    }
    Ok(json!({"provider":provider,"settings":saved.map(|s|s.settings)}))
}

// The clock runs on the desktop runtime, independently of WebView timer throttling.
pub fn start(app: tauri::AppHandle) {
    tauri::async_runtime::spawn(async move {
        let state = app.state::<AppState>();
        let runtime = &state.smart;
        let Ok(manager) = &state.modules else {
            return;
        };
        while !state.exiting.load(Ordering::SeqCst) {
            let (config, topic) = {
                let active = runtime.active.lock().await;
                (active.config.clone(), active.topic.clone())
            };
            let Some(config) = config else {
                runtime.wake.notified().await;
                continue;
            };
            let mut params =
                json!({"tick":!state.companion_smoke && !state.module_smoke && !state.smoke_test});
            if let Some(topic) = &topic {
                params["topicId"] = json!(topic);
            }
            let result = manager
                .companion_request(
                    &config.provider,
                    true,
                    config.settings.paused,
                    "companion.snapshot",
                    params,
                )
                .await;
            let mut active = runtime.active.lock().await;
            let still_same = active
                .config
                .as_ref()
                .is_some_and(|c| c.provider == config.provider);
            let (update, delay) = match result {
                Ok(snapshot) if still_same => {
                    active.media = media_ids(&snapshot);
                    active.sources = snapshot["events"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(|e| e["url"].as_str())
                        .take(40)
                        .map(str::to_owned)
                        .collect();
                    let context = companion_panel::desktop_context(&app);
                    let ms = if matches!(
                        snapshot["reply"]["status"].as_str(),
                        Some("running" | "cancelling")
                    ) {
                        400
                    } else {
                        3000
                    };
                    match context {
                        Ok(ctx) => (json!({"snapshot":snapshot,"context":ctx}), ms),
                        Err(e) => {
                            state.diagnostics.record("warn", "companion.context", &e);
                            (json!({"error":e}), 5000)
                        }
                    }
                }
                Ok(_) => {
                    drop(active);
                    continue;
                }
                Err(e) if e == "COMPANION_PROVIDER_CHANGED" => {
                    active.config = None;
                    runtime.set_panel_prefs(None);
                    active.topic = None;
                    active.sources.clear();
                    active.media.clear();
                    if let Err(err) = clear(&app, runtime) {
                        state.diagnostics.record("error", "companion.clear", &err);
                    }
                    (json!({"refresh":true}), 1000)
                }
                Err(e) => {
                    state.diagnostics.record("warn", "companion.snapshot", &e);
                    if still_same {
                        active.media.clear();
                    }
                    (json!({"error":e}), 15000)
                }
            };
            drop(active);
            if let Err(err) = app.emit_to("main", "smart-snapshot", update) {
                state
                    .diagnostics
                    .record("error", "companion.snapshot", &err.to_string());
            }
            let _elapsed =
                tokio::time::timeout(Duration::from_millis(delay), runtime.wake.notified()).await;
        }
    });
}

fn media_ids(snapshot: &Value) -> Vec<String> {
    ["messages", "events"].into_iter()
        .flat_map(|field| snapshot[field].as_array().into_iter().flatten())
        .filter_map(|row| row["media"]["episodeId"].as_str())
        .filter(|id| !id.is_empty() && id.len() <= 160 && !id.chars().any(char::is_control))
        .take(130)
        .map(str::to_owned)
        .collect()
}

#[derive(Deserialize, Serialize, Copy, Clone)]
#[serde(rename_all = "camelCase")]
pub enum MediaAction {
    Cover,
    Stream,
    Open,
}

fn media_result(action: MediaAction, value: &Value) -> Result<Value, String> {
    let mut result = match action {
        MediaAction::Cover => {
            let data = value["coverDataUrl"].as_str().ok_or("INVALID_COVER")?;
            if data.len() > 246_000 || (!data.is_empty() && !["jpeg", "png", "webp", "gif"]
                .iter().any(|kind| data.starts_with(&format!("data:image/{kind};base64,")))) {
                return Err("INVALID_COVER".into());
            }
            json!({"coverDataUrl":data,"duration":value["duration"].as_str().filter(|s| s.len()<=64)})
        }
        MediaAction::Stream => {
            let url = value["streamUrl"].as_str().ok_or("INVALID_STREAM")?;
            let (port, token) = url.strip_prefix("http://127.0.0.1:")
                .and_then(|s| s.strip_suffix(".mp4"))
                .and_then(|s| s.split_once("/stream/")).ok_or("INVALID_STREAM")?;
            if !port.bytes().all(|b| b.is_ascii_digit()) || port.parse::<u16>().unwrap_or(0) == 0
                || token.len() != 32 || !token.bytes().all(|b| b.is_ascii_hexdigit()) {
                return Err("INVALID_STREAM".into());
            }
            json!({"streamUrl":url,"quality":value["quality"].as_str().filter(|s| s.len()<=64)})
        }
        MediaAction::Open if value["opened"] == true => return Ok(json!({"opened":true})),
        MediaAction::Open => return Err("COMPANION_OPEN_FAILED".into()),
    };
    if let Some(views) = value["views"].as_u64() {
        result["views"] = json!(views);
    }
    Ok(result)
}

#[derive(Deserialize)]
#[serde(tag = "type", rename_all = "camelCase", deny_unknown_fields)]
pub enum SurfaceRequest {
    Media {
        #[serde(rename = "episodeId")]
        episode_id: String,
        action: MediaAction,
    },
    Publish {
        pet: Value,
        panel: Value,
        menu: Value,
    },
    Read,
    Action {
        action: Value,
    },
}

fn surface(label: &str) -> Option<&'static str> {
    match label {
        companion::LABEL => Some("pet"),
        companion_menu::LABEL => Some("menu"),
        companion_panel::LABEL => Some("panel"),
        _ => None,
    }
}
fn permits(surface: &str, action: &str) -> bool {
    match surface {
        "pet" => matches!(
            action,
            "chat" | "feed" | "open" | "later" | "read" | "quickSend" | "sync"
        ),
        "panel" => matches!(
            action,
            "chat" | "feed" | "topic" | "send" | "read" | "source" | "pin" | "close" | "main" | "appearance"
        ),
        "menu" => matches!(
            action,
            "chat" | "feed" | "live" | "mute" | "pause" | "settings"
        ),
        _ => false,
    }
}

fn valid_panel_appearance(action: &Value) -> bool {
    let Some(fields) = action.as_object() else {
        return false;
    };
    if !fields
        .keys()
        .all(|k| matches!(k.as_str(), "type" | "chatOpacity" | "chatFrosted" | "panelWidth" | "panelHeight"))
    {
        return false;
    }
    let opacity_ok = fields.get("chatOpacity").is_none_or(|v| {
        v.as_u64()
            .is_some_and(|n| (35..=100).contains(&n))
    });
    let frosted_ok = fields.get("chatFrosted").is_none_or(Value::is_boolean);
    let width_ok = fields.get("panelWidth").is_none_or(|v| {
        v.as_u64()
            .is_some_and(|n| (310..=920).contains(&n))
    });
    let height_ok = fields.get("panelHeight").is_none_or(|v| {
        v.as_u64()
            .is_some_and(|n| (260..=1200).contains(&n))
    });
    opacity_ok
        && frosted_ok
        && width_ok
        && height_ok
        && (fields.contains_key("chatOpacity")
            || fields.contains_key("chatFrosted")
            || fields.contains_key("panelWidth")
            || fields.contains_key("panelHeight"))
}

// A pet can forward text with a displayed event ID. Only the main controller can
// resolve it to a topic or an episode, and only the provider starts the turn.
fn valid_quick_send(action: &Value) -> bool {
    fn key(value: &Value) -> bool {
        value.as_str().is_some_and(|s| !s.is_empty() && s.len() <= 160 && !s.chars().any(char::is_control))
    }
    let Some(fields) = action.as_object() else { return false };
    let Some(message) = action["message"].as_object() else { return false };
    fields.keys().all(|k| matches!(k.as_str(), "type" | "id" | "message"))
        && fields.get("id").is_none_or(|id| id == "" || key(id))
        && message.len() == 3
        && message.get("topicId").is_some_and(key)
        && message.get("requestId").is_some_and(key)
        && message.get("text").and_then(Value::as_str)
            .is_some_and(|text| !text.trim().is_empty() && text.encode_utf16().count() <= 4000)
}

#[tauri::command]
pub async fn smart_surface(
    app: tauri::AppHandle,
    window: tauri::WebviewWindow,
    state: State<'_, AppState>,
    request: SurfaceRequest,
) -> Result<Value, String> {
    let label = window.label();
    let cache = &state.smart.presentation;
    match request {
        SurfaceRequest::Media { episode_id, action } if label == companion_panel::LABEL => {
            // Never accept a URL from a WebView or put expiring stream URLs in the
            // presentation cache. Only a visible, unlocked panel can ask for a card.
            let ctx = companion_panel::desktop_context(&app)?;
            if ctx["panelVisible"] != true || ctx["locked"] != false {
                return Err("COMPANION_PANEL_SUPPRESSED".into());
            }
            let active = state.smart.active.lock().await;
            let config = active.config.as_ref().ok_or("COMPANION_DISABLED")?.clone();
            if !active.media.contains(&episode_id) {
                return Err("这条见闻已失效，请在伙伴动态中查看。".into());
            }
            drop(active);
            let manager = state.modules.as_ref().map_err(Clone::clone)?;
            let result = manager.companion_request(&config.provider, true, config.settings.paused,
                "companion.media", json!({"episodeId":episode_id,"action":action})).await?;
            return media_result(action, &result);
        }
        SurfaceRequest::Publish { pet, panel, menu } if label == "main" => {
            let next = json!({"pet":pet,"panel":panel,"menu":menu});
            if next.to_string().len() > 1_500_000 {
                state
                    .diagnostics
                    .record("error", "companion.publish", "COMPANION_VIEW_TOO_LARGE");
                return Err("COMPANION_VIEW_TOO_LARGE".into());
            }
            let mut old = cache.lock().map_err(|_| "COMPANION_STATE_LOCK")?;
            let old_hint = if old["pet"].is_object() && !old["pet"]["quick"].is_object() {
                old["pet"]["syncHint"].as_str().unwrap_or("none")
            } else {
                ""
            };
            let now_unsynced = next["pet"].is_object() && !next["pet"]["quick"].is_object();
            if now_unsynced {
                let hint = next["pet"]["syncHint"].as_str().unwrap_or("none");
                if hint != old_hint {
                    state.diagnostics.record(
                        "warn",
                        "companion.pet_unsynced",
                        &format!("hint={hint}"),
                    );
                }
            }
            for target in [
                companion::LABEL,
                companion_panel::LABEL,
                companion_menu::LABEL,
            ] {
                if let Some(key) = surface(target) {
                    if next[key] != old[key] {
                        app.emit_to(
                            tauri::EventTarget::webview_window(target),
                            update_event(key),
                            &next[key],
                        )
                        .map_err(|e| e.to_string())?;
                    }
                }
            }
            *old = next;
        }
        SurfaceRequest::Read => {
            let key = surface(label).ok_or("COMPANION_WINDOW_FORBIDDEN")?;
            if state.companion_smoke && key == "panel" {
                state.smart.panel_read.store(true, Ordering::SeqCst);
            }
            return Ok(cache.lock().map_err(|_| "COMPANION_STATE_LOCK")?[key].clone());
        }
        SurfaceRequest::Action { action } => {
            let key = surface(label).ok_or("COMPANION_WINDOW_FORBIDDEN")?;
            if !permits(key, action["type"].as_str().unwrap_or_default())
                || action.to_string().len() > 34000
            {
                return Err("COMPANION_ACTION_NOT_ALLOWED".into());
            }
            if key == "pet" && action["type"] == "sync" {
                state.smart.pet_sync_requests.fetch_add(1, Ordering::SeqCst);
                let cached_pet = cache.lock().map_err(|_| "COMPANION_STATE_LOCK")?["pet"].clone();
                let has_quick = cached_pet["quick"].is_object();
                let hint = cached_pet["syncHint"].as_str().unwrap_or("none");
                state.diagnostics.record(
                    "info",
                    "companion.surface_sync",
                    &format!("hasQuick={has_quick} hint={hint}"),
                );
                if has_quick {
                    app.emit_to(
                        tauri::EventTarget::webview_window(companion::LABEL),
                        update_event("pet"),
                        &cached_pet,
                    )
                    .map_err(|e| e.to_string())?;
                    return Ok(Value::Null);
                }
                state.smart.wake();
            }
            if action["type"] == "quickSend" {
                let context = companion_panel::desktop_context(&app)?;
                if !valid_quick_send(&action) || context["locked"] != false || context["visible"] != true {
                    return Err("请在桌宠可见时发送 1 至 4000 个字符。".into());
                }
            }
            if action["type"] == "appearance" && !valid_panel_appearance(&action) {
                return Err("COMPANION_ACTION_NOT_ALLOWED".into());
            }
            if key == "menu" {
                let generation = action["generation"]
                    .as_u64()
                    .ok_or("MENU_GENERATION_REQUIRED")?;
                crate::authorize_companion_menu_action(&app, &state, Some(generation)).await?;
            }
            app.emit_to("main", "smart-action", action)
                .map_err(|e| e.to_string())?;
        }
        _ => return Err("COMPANION_WINDOW_FORBIDDEN".into()),
    }
    Ok(Value::Null)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn surfaces_have_separate_capabilities() {
        assert!(permits("panel", "send"));
        assert!(!permits("pet", "send"));
        assert!(permits("pet", "quickSend"));
        assert!(permits("pet", "read"));
        assert!(permits("pet", "sync"));
        assert!(!permits("pet", "source"));
        assert!(!permits("menu", "quickSend"));
        assert!(!permits("menu", "source"));
        assert!(!permits("panel", "pause"));
        assert!(surface("main").is_none());
    }
    #[test]
    fn only_scoped_media_descriptors_and_bounded_results() {
        let snapshot = json!({"events":[{"media":{"episodeId":"event"}},{"episodeId":"private"}],
            "messages":[{"media":{"episodeId":"chat"}},{"media":{"episodeId":""}}]});
        assert_eq!(media_ids(&snapshot), vec!["chat","event"]);
        let good = json!({"type":"media","episodeId":"chat","action":"stream"});
        assert!(serde_json::from_value::<SurfaceRequest>(good.clone()).is_ok());
        let mut bad = good;
        bad["url"] = json!("https://example.invalid/");
        assert!(serde_json::from_value::<SurfaceRequest>(bad).is_err());
        let url = format!("http://127.0.0.1:51000/stream/{}.mp4","a".repeat(32));
        let stream = media_result(MediaAction::Stream, &json!({"streamUrl":url,"upstreamUrl":"private"})).unwrap();
        assert!(stream.get("upstreamUrl").is_none());
        for forged in [url.replace("127.0.0.1","remote.invalid"), url.replace("51000","0"), format!("{url}?other")] {
            assert!(media_result(MediaAction::Stream, &json!({"streamUrl":forged})).is_err());
        }
        assert!(media_result(MediaAction::Cover,&json!({"coverDataUrl":"data:image/svg+xml;base64,123"})).is_err());
    }
    #[test]
    fn pet_can_only_submit_a_bounded_question() {
        let msg = json!({"type":"quickSend","id":"story","message":{"topicId":"topic","requestId":"req","text":"后来呢？"}});
        assert!(valid_quick_send(&msg));
        let mut forged = msg.clone();
        forged["message"]["focusEpisodeId"] = json!("private");
        assert!(!valid_quick_send(&forged));
        let mut long = msg;
        long["message"]["text"] = json!("🌙".repeat(2001));
        assert!(!valid_quick_send(&long));
    }
    #[test]
    fn validate_all_categories_and_limits() {
        let mut p = Preferences {
            enabled: false,
            paused: false,
            mute_until: 0,
            privacy: false,
            fullscreen: true,
            unshared: false,
            muted_sources: vec![],
            bubble_seconds: 8,
            bubble_style: None,
            bubble_layout: None,
            chat_opacity: None,
            chat_frosted: None,
            panel_width: None,
            panel_height: None,
            interval_minutes: 10,
            levels: KINDS.iter().map(|&k| (k.into(), "record".into())).collect(),
        };
        assert!(p.validate().is_ok());
        assert!(permits("panel", "appearance"));
        assert!(!permits("pet", "appearance"));
        assert!(valid_panel_appearance(&json!({"type":"appearance","chatOpacity":72,"chatFrosted":true})));
        assert!(!valid_panel_appearance(&json!({"type":"appearance","chatOpacity":20})));
        assert!(!valid_panel_appearance(&json!({"type":"appearance","extra":1})));
        p.chat_opacity = Some(34);
        assert!(p.validate().is_err());
        p.chat_opacity = Some(101);
        assert!(p.validate().is_err());
        p.chat_opacity = Some(72);
        p.chat_frosted = Some(true);
        assert!(p.validate().is_ok());
        p.chat_opacity = None;
        p.chat_frosted = None;
        let mut old = serde_json::to_value(&p).unwrap();
        assert!(old.get("bubbleStyle").is_none());
        assert!(old.get("bubbleLayout").is_none());
        assert!(serde_json::from_value::<Preferences>(old.clone()).is_ok());
        old["bubbleStyle"] = json!("cloud");
        old["bubbleLayout"] = json!("expandable");
        assert!(serde_json::from_value::<Preferences>(old.clone()).is_ok());
        old["bubbleLayout"] = json!("summary");
        assert!(serde_json::from_value::<Preferences>(old.clone()).is_ok());
        old["bubbleLayout"] = json!("invalid");
        assert!(serde_json::from_value::<Preferences>(old.clone()).is_err());
        old["bubbleLayout"] = json!("expanded");
        old["bubbleStyle"] = json!("invalid");
        assert!(serde_json::from_value::<Preferences>(old).is_err());
        p.bubble_seconds = 0;
        assert!(p.validate().is_err());
        p.bubble_seconds = 8;
        p.levels.remove("error");
        assert!(p.validate().is_err());
    }
}
