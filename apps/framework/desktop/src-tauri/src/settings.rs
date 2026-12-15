use crate::personalization::{CompanionChange, CompanionStageConfig, Personalization, PetActionMode};
use serde::{Deserialize, Serialize};
use std::{collections::HashSet, fs, path::{Path, PathBuf}, sync::Mutex};

const MAX_SCAN_DIRECTORIES: usize = 32;
const MAX_SCAN_DIR_LEN: usize = 1024;

fn default_auto_prompt() -> bool {
    true
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct PackageUpdateSettings {
    #[serde(default = "default_auto_prompt")]
    pub auto_prompt: bool,
    #[serde(default)]
    pub scan_directories: Vec<String>,
}

impl Default for PackageUpdateSettings {
    fn default() -> Self {
        Self {
            auto_prompt: true,
            scan_directories: Vec::new(),
        }
    }
}

pub fn normalize_scan_directory(raw: &str) -> Result<String, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || trimmed.len() > MAX_SCAN_DIR_LEN
        || trimmed.chars().any(char::is_control)
    {
        return Err("Invalid package scan directory path.".into());
    }
    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err("Package scan directory must be an absolute local path.".into());
    }
    #[cfg(windows)]
    {
        use std::path::{Component, Prefix};
        let is_disk = matches!(
            path.components().next(),
            Some(Component::Prefix(prefix)) if matches!(prefix.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_))
        );
        if !is_disk {
            return Err("Package scan directory must be on a local drive.".into());
        }
    }
    let mut normalized = trimmed.to_owned();
    while normalized.len() > 3 && (normalized.ends_with('\\') || normalized.ends_with('/')) {
        normalized.pop();
    }
    Ok(normalized)
}

fn scan_dir_key(path: &str) -> String {
    #[cfg(windows)]
    {
        path.replace('/', "\\").to_ascii_lowercase()
    }
    #[cfg(not(windows))]
    {
        path.to_owned()
    }
}

impl PackageUpdateSettings {
    pub fn validate(&self) -> Result<(), String> {
        if self.scan_directories.len() > MAX_SCAN_DIRECTORIES {
            return Err(format!(
                "At most {MAX_SCAN_DIRECTORIES} package scan directories are supported."
            ));
        }
        let mut seen = HashSet::new();
        for dir in &self.scan_directories {
            let normalized = normalize_scan_directory(dir)?;
            if !seen.insert(scan_dir_key(&normalized)) {
                return Err("Duplicate package scan directory.".into());
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Settings {
    pub schema_version: u32,
    pub theme: Theme,
    #[serde(default)]
    pub ui_style: UiStyle,
    #[serde(default)]
    pub frosted_glass: bool,
    #[serde(default)]
    pub stage_visual: StageVisual,
    pub close_to_tray: bool,
    #[serde(default)]
    pub personalization: Personalization,
    #[serde(default)]
    pub package_updates: PackageUpdateSettings,
}

#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "kebab-case")]
pub enum StageVisual {
    #[default]
    Orbit,
    Mobius,
    AuroraWave,
    NebulaVortex,
    CyberCube,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum UiStyle {
    #[default]
    #[serde(
        alias = "simple",
        alias = "codex",
        alias = "anime",
        alias = "cursor",
        alias = "web",
        alias = "glass",
        alias = "mint",
        alias = "report",
        alias = "expedition",
        alias = "unreal",
        alias = "fractal"
    )]
    Lumen,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
pub enum Theme {
    System,
    #[serde(alias = "forest", alias = "sand")]
    Light,
    #[serde(alias = "graphite")]
    Dark,
    Dusk,
    Sakura,
    Ocean,
}

impl Default for Settings {
    fn default() -> Self {
        serde_json::from_str(include_str!(
            "../../../../../config/framework/defaults.json"
        ))
        .expect("checked framework defaults")
    }
}

impl Settings {
    pub fn validate(&self) -> Result<(), String> {
        if self.schema_version != 1 {
            return Err("Unsupported settings schema; existing data is preserved.".into());
        }
        self.personalization.validate()?;
        self.package_updates.validate()?;
        Ok(())
    }
}

pub struct SettingsStore {
    path: PathBuf,
    write_lock: Mutex<()>,
}

impl SettingsStore {
    pub fn new(root: &std::path::Path) -> Self {
        Self {
            path: root.join("config/framework/settings.json"),
            write_lock: Mutex::new(()),
        }
    }

    pub fn load(&self) -> Result<Settings, String> {
        if !self.path.exists() {
            return Ok(Settings::default());
        }
        let text = fs::read_to_string(&self.path).map_err(|e| e.to_string())?;
        let settings: Settings = serde_json::from_str(&text)
            .map_err(|e| format!("Invalid settings; file preserved: {e}"))?;
        settings.validate()?;
        Ok(settings)
    }

    pub fn save(&self, settings: Settings) -> Result<Settings, String> {
        settings.validate()?;
        let _guard = self
            .write_lock
            .lock()
            .map_err(|_| "Settings lock unavailable")?;
        // Never silently overwrite a future or malformed schema.
        self.load()?;
        self.persist(&settings)?;
        Ok(settings)
    }

    /// Read, apply a partial change, validate and persist while holding one lock.
    /// Callers must not provide a stale whole-settings snapshot for local changes.
    pub fn update(
        &self,
        change: impl FnOnce(&mut Settings) -> Result<(), String>,
    ) -> Result<Settings, String> {
        let _guard = self
            .write_lock
            .lock()
            .map_err(|_| "Settings lock unavailable")?;
        let mut settings = self.load()?;
        change(&mut settings)?;
        settings.validate()?;
        self.persist(&settings)?;
        Ok(settings)
    }

    pub fn select_companion(&self, model_id: Option<String>) -> Result<Settings, String> {
        self.update(move |settings| {
            let pet = &mut settings.personalization.pet;
            if pet.model_id != model_id {
                pet.action_mode = PetActionMode::Idle;
            }
            pet.enabled = model_id.is_some();
            pet.model_id = model_id;
            Ok(())
        })
    }

    pub fn update_companion(&self, change: CompanionChange) -> Result<Settings, String> {
        self.update(move |settings| {
            change.apply(&mut settings.personalization.pet);
            Ok(())
        })
    }

    pub fn configure_companion(&self, config: CompanionStageConfig) -> Result<Settings, String> {
        self.update(move |settings| {
            config.apply(&mut settings.personalization.pet);
            Ok(())
        })
    }

    pub fn save_appearance(
        &self,
        theme: Theme,
        ui_style: UiStyle,
        frosted_glass: bool,
        stage_visual: StageVisual,
        close_to_tray: bool,
    ) -> Result<Settings, String> {
        self.update(move |settings| {
            settings.theme = theme;
            settings.ui_style = ui_style;
            settings.frosted_glass = frosted_glass;
            settings.stage_visual = stage_visual;
            settings.close_to_tray = close_to_tray;
            Ok(())
        })
    }

    pub fn save_package_updates(&self, auto_prompt: bool) -> Result<Settings, String> {
        self.update(move |settings| {
            settings.package_updates.auto_prompt = auto_prompt;
            Ok(())
        })
    }

    pub fn add_package_scan_dir(&self, dir: String) -> Result<Settings, String> {
        let normalized = normalize_scan_directory(&dir)?;
        let key = scan_dir_key(&normalized);
        self.update(move |settings| {
            if settings
                .package_updates
                .scan_directories
                .iter()
                .any(|existing| scan_dir_key(existing) == key)
            {
                return Ok(());
            }
            if settings.package_updates.scan_directories.len() >= MAX_SCAN_DIRECTORIES {
                return Err(format!(
                    "At most {MAX_SCAN_DIRECTORIES} package scan directories are supported."
                ));
            }
            settings.package_updates.scan_directories.push(normalized);
            Ok(())
        })
    }

    pub fn remove_package_scan_dir(&self, dir: String) -> Result<Settings, String> {
        let key = scan_dir_key(&normalize_scan_directory(&dir)?);
        self.update(move |settings| {
            settings
                .package_updates
                .scan_directories
                .retain(|existing| scan_dir_key(existing) != key);
            Ok(())
        })
    }

    fn persist(&self, settings: &Settings) -> Result<(), String> {
        write_config(&self.path, settings)
    }
}

pub(crate) fn write_config(path: &Path, settings: &impl Serialize) -> Result<(), String> {
    let parent = path.parent().ok_or("Invalid settings path")?;
    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    let staged = parent.join(format!("settings-{}.tmp", uuid::Uuid::new_v4()));
    let result = (|| {
        use std::io::Write;
        let mut file = fs::OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&staged)
            .map_err(|e| e.to_string())?;
        file.write_all(
            serde_json::to_string_pretty(settings)
                .map_err(|e| e.to_string())?
                .as_bytes(),
        )
        .map_err(|e| e.to_string())?;
        file.sync_all().map_err(|e| e.to_string())?;
        drop(file);
        replace_file(&staged, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&staged);
    }
    result?;
    Ok(())
}

fn replace_file(from: &std::path::Path, to: &std::path::Path) -> Result<(), String> {
    #[cfg(windows)]
    {
        use std::os::windows::ffi::OsStrExt;
        use windows_sys::Win32::Storage::FileSystem::{
            MoveFileExW, MOVEFILE_REPLACE_EXISTING, MOVEFILE_WRITE_THROUGH,
        };
        let from: Vec<u16> = from.as_os_str().encode_wide().chain(Some(0)).collect();
        let to: Vec<u16> = to.as_os_str().encode_wide().chain(Some(0)).collect();
        if unsafe {
            MoveFileExW(
                from.as_ptr(),
                to.as_ptr(),
                MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH,
            )
        } == 0
        {
            return Err(std::io::Error::last_os_error().to_string());
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        fs::rename(from, to).map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selecting_a_role_preserves_preferences_and_resets_only_a_changed_role_action() {
        let root = std::env::temp_dir().join(format!("opendesk-select-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        let mut original = Settings::default();
        original.theme = Theme::Dark;
        original.ui_style = UiStyle::Lumen;
        original.close_to_tray = false;
        original.personalization.pet.mode = crate::personalization::PetMode::InApp;
        original.personalization.pet.size = 208;
        original.personalization.pet.always_on_top = false;
        original.personalization.pet.animated = false;
        original.personalization.pet.model_id = Some("first-role".into());
        original.personalization.pet.action_mode = PetActionMode::Thinking;
        store.save(original.clone()).unwrap();

        let selected = store.select_companion(Some("first-role".into())).unwrap();
        let mut expected = original.clone();
        expected.personalization.pet.enabled = true;
        assert_eq!(selected, expected);
        assert_eq!(
            selected.personalization.pet.action_mode,
            PetActionMode::Thinking
        );

        let changed = store.select_companion(Some("second-role".into())).unwrap();
        expected.personalization.pet.model_id = Some("second-role".into());
        expected.personalization.pet.action_mode = PetActionMode::Idle;
        assert_eq!(changed, expected);
        let disabled = store.select_companion(None).unwrap();
        expected.personalization.pet.enabled = false;
        expected.personalization.pet.model_id = None;
        assert_eq!(disabled, expected);
        assert_eq!(store.load().unwrap(), expected);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn configure_companion_controls_stage_and_desktop_independently_with_shared_character() {
        let root = std::env::temp_dir().join(format!("opendesk-stage-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        let initial = store.load().unwrap();
        assert!(initial.personalization.pet.stage_enabled);
        assert_eq!(initial.personalization.pet.stage_action, PetActionMode::Thinking);
        assert!(!initial.personalization.pet.enabled);

        // Switching character updates shared modelId without forcibly popping up desktop pet
        let chosen = store
            .configure_companion(CompanionStageConfig {
                model_id: Some("amu-moon".into()),
                ..Default::default()
            })
            .unwrap();
        assert_eq!(chosen.personalization.pet.model_id.as_deref(), Some("amu-moon"));
        assert!(!chosen.personalization.pet.enabled);
        assert!(chosen.personalization.pet.stage_enabled);

        // Turning off stage while turning on desktop keeps both switches independent
        let updated = store
            .configure_companion(CompanionStageConfig {
                stage_enabled: Some(false),
                desktop_enabled: Some(true),
                stage_action: Some(PetActionMode::Eat),
                opacity: Some(65),
                ..Default::default()
            })
            .unwrap();
        assert!(!updated.personalization.pet.stage_enabled);
        assert!(updated.personalization.pet.enabled);
        assert_eq!(updated.personalization.pet.stage_action, PetActionMode::Eat);
        assert_eq!(updated.personalization.pet.opacity, 65);
        assert_eq!(updated.personalization.pet.model_id.as_deref(), Some("amu-moon"));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn each_companion_change_preserves_other_fields_and_never_enables_a_disabled_role() {
        let root =
            std::env::temp_dir().join(format!("opendesk-pet-patch-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        let mut original = Settings::default();
        original.theme = Theme::Ocean;
        original.personalization.pet.model_id = Some("disabled-role".into());
        let pet = original.personalization.pet.clone();
        for (change, expected_pet) in [
            (
                CompanionChange::Mode(crate::personalization::PetMode::InApp),
                crate::personalization::PetSettings {
                    mode: crate::personalization::PetMode::InApp,
                    ..pet.clone()
                },
            ),
            (
                CompanionChange::Size(256),
                crate::personalization::PetSettings {
                    size: 256,
                    ..pet.clone()
                },
            ),
            (
                CompanionChange::Opacity(60),
                crate::personalization::PetSettings {
                    opacity: 60,
                    ..pet.clone()
                },
            ),
            (
                CompanionChange::AlwaysOnTop(false),
                crate::personalization::PetSettings {
                    always_on_top: false,
                    ..pet.clone()
                },
            ),
            (
                CompanionChange::Animated(false),
                crate::personalization::PetSettings {
                    animated: false,
                    ..pet.clone()
                },
            ),
            (
                CompanionChange::ActionMode(PetActionMode::Thinking),
                crate::personalization::PetSettings {
                    action_mode: PetActionMode::Thinking,
                    ..pet
                },
            ),
        ] {
            store.save(original.clone()).unwrap();
            let mut expected = original.clone();
            expected.personalization.pet = expected_pet;
            assert_eq!(store.update_companion(change).unwrap(), expected);
            assert!(!store.load().unwrap().personalization.pet.enabled);
            assert_eq!(
                store
                    .load()
                    .unwrap()
                    .personalization
                    .pet
                    .model_id
                    .as_deref(),
                Some("disabled-role")
            );
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn rejected_partial_updates_preserve_original_bytes() {
        let root =
            std::env::temp_dir().join(format!("opendesk-rejected-patch-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        store.save(Settings::default()).unwrap();
        let original = fs::read(&store.path).unwrap();
        for size in [0, 95, 257, u16::MAX] {
            assert!(store.update_companion(CompanionChange::Size(size)).is_err());
            assert_eq!(fs::read(&store.path).unwrap(), original);
        }
        for id in ["", "../other", "Uppercase", "https://example.invalid/pet"] {
            assert!(store.select_companion(Some(id.into())).is_err());
            assert_eq!(fs::read(&store.path).unwrap(), original);
        }
        let malformed = r#"{"schemaVersion":99,"theme":"light","closeToTray":true}"#;
        fs::write(&store.path, malformed).unwrap();
        assert!(store.select_companion(Some("valid-role".into())).is_err());
        assert!(store
            .update_companion(CompanionChange::Animated(false))
            .is_err());
        assert!(store
            .save_appearance(Theme::Dark, UiStyle::Lumen, false, StageVisual::Orbit, false)
            .is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), malformed);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn appearance_update_keeps_latest_pet_preferences() {
        let root = std::env::temp_dir().join(format!(
            "opendesk-appearance-patch-{}",
            uuid::Uuid::new_v4()
        ));
        let store = SettingsStore::new(&root);
        store.select_companion(Some("active-role".into())).unwrap();
        store.update_companion(CompanionChange::Size(240)).unwrap();
        let latest = store
            .update_companion(CompanionChange::ActionMode(PetActionMode::Thinking))
            .unwrap();
        let saved = store
            .save_appearance(Theme::Ocean, UiStyle::Lumen, true, StageVisual::Mobius, false)
            .unwrap();
        assert_eq!(saved.personalization, latest.personalization);
        assert_eq!(saved.theme, Theme::Ocean);
        assert_eq!(saved.ui_style, UiStyle::Lumen);
        assert!(saved.frosted_glass);
        assert_eq!(saved.stage_visual, StageVisual::Mobius);
        assert!(!saved.close_to_tray);
        assert_eq!(store.load().unwrap(), saved);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn partial_updates_hold_the_lock_across_read_change_and_write() {
        use std::{
            sync::{mpsc, Arc},
            time::Duration,
        };
        let root = std::env::temp_dir().join(format!(
            "opendesk-concurrent-patch-{}",
            uuid::Uuid::new_v4()
        ));
        let store = Arc::new(SettingsStore::new(&root));
        store.save(Settings::default()).unwrap();
        let (entered_tx, entered_rx) = mpsc::channel();
        let (release_tx, release_rx) = mpsc::channel();
        let first = Arc::clone(&store);
        let writer = std::thread::spawn(move || {
            first
                .update(|settings| {
                    settings.theme = Theme::Dark;
                    entered_tx.send(()).unwrap();
                    release_rx.recv_timeout(Duration::from_secs(5)).unwrap();
                    Ok(())
                })
                .unwrap()
        });
        entered_rx.recv_timeout(Duration::from_secs(5)).unwrap();
        let (second_entered_tx, second_entered_rx) = mpsc::channel();
        let second = Arc::clone(&store);
        let pet_writer = std::thread::spawn(move || {
            second
                .update(|settings| {
                    second_entered_tx.send(()).unwrap();
                    settings.personalization.pet.size = 208;
                    Ok(())
                })
                .unwrap()
        });
        assert!(second_entered_rx
            .recv_timeout(Duration::from_millis(50))
            .is_err());
        release_tx.send(()).unwrap();
        writer.join().unwrap();
        pet_writer.join().unwrap();
        let saved = store.load().unwrap();
        assert_eq!(saved.theme, Theme::Dark);
        assert_eq!(saved.personalization.pet.size, 208);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn save_round_trip_and_preserve_future_schema() {
        let root = std::env::temp_dir().join(format!("opendesk-settings-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        assert_eq!(store.load().unwrap(), Settings::default());
        for theme in [
            Theme::System,
            Theme::Light,
            Theme::Dark,
            Theme::Sakura,
            Theme::Ocean,
        ] {
            let settings = Settings {
                theme,
                ..Settings::default()
            };
            store.save(settings.clone()).unwrap();
            // A new store represents the next app session reading the same file.
            assert_eq!(SettingsStore::new(&root).load().unwrap(), settings);
        }
        fs::write(
            &store.path,
            r#"{"schemaVersion":99,"theme":"dark","closeToTray":false}"#,
        )
        .unwrap();
        assert!(store.save(Settings::default()).is_err());
        assert!(fs::read_to_string(&store.path).unwrap().contains("99"));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn unknown_theme_is_rejected_without_replacing_original() {
        let root = std::env::temp_dir().join(format!("opendesk-settings-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        store.save(Settings::default()).unwrap();
        let original = r#"{"schemaVersion":1,"theme":"unknown-future-theme","closeToTray":true}"#;
        fs::write(&store.path, original).unwrap();
        assert!(store.load().unwrap_err().contains("file preserved"));
        assert!(store.save(Settings::default()).is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_settings_default_to_simple_without_changing_existing_preferences() {
        let root = std::env::temp_dir().join(format!("opendesk-settings-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        let original = r#"{"schemaVersion":1,"theme":"graphite","closeToTray":false}"#;
        fs::write(&store.path, original).unwrap();
        let settings = store.load().unwrap();
        assert_eq!(settings.ui_style, UiStyle::Lumen);
        assert_eq!(settings.theme, Theme::Dark);
        assert!(!settings.close_to_tray);
        assert_eq!(settings.personalization, Personalization::default());
        // Loading upgrades only the in-memory representation; a successful explicit save
        // is the first operation that writes the new optional field to an old file.
        assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        store.save(settings.clone()).unwrap();
        assert_eq!(SettingsStore::new(&root).load().unwrap(), settings);
        let persisted: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&store.path).unwrap()).unwrap();
        assert_eq!(persisted["uiStyle"], "lumen");
        assert_eq!(persisted["theme"], "dark");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn each_ui_style_round_trips_independently_of_theme() {
        let root = std::env::temp_dir().join(format!("opendesk-settings-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        for (theme, expected) in [
            (Theme::Ocean, "ocean"),
            (Theme::Dusk, "dusk"),
            (Theme::Dark, "dark"),
        ] {
            let settings = Settings {
                ui_style: UiStyle::Lumen,
                theme,
                close_to_tray: false,
                ..Settings::default()
            };
            assert_eq!(store.save(settings.clone()).unwrap(), settings);
            assert_eq!(SettingsStore::new(&root).load().unwrap(), settings);
            let persisted: serde_json::Value =
                serde_json::from_str(&fs::read_to_string(&store.path).unwrap()).unwrap();
            assert_eq!(persisted["uiStyle"], "lumen");
            assert_eq!(persisted["theme"], expected);
        }
        // Retired styles & themes load compatibly in memory without touching disk.
        for (retired_theme, retired_style, expected_theme) in [
            ("forest", "simple", Theme::Light),
            ("sand", "codex", Theme::Light),
            ("sakura", "anime", Theme::Sakura),
            ("forest", "cursor", Theme::Light),
            ("sand", "report", Theme::Light),
            ("graphite", "expedition", Theme::Dark),
            ("graphite", "glass", Theme::Dark),
            ("sand", "mint", Theme::Light),
            ("forest", "web", Theme::Light),
            ("dark", "unreal", Theme::Dark),
            ("dark", "fractal", Theme::Dark),
        ] {
            let raw = format!(
                r#"{{"schemaVersion":1,"theme":"{retired_theme}","uiStyle":"{retired_style}","closeToTray":true}}"#
            );
            fs::write(&store.path, &raw).unwrap();
            let loaded = store.load().unwrap();
            assert_eq!(loaded.theme, expected_theme);
            assert_eq!(loaded.ui_style, UiStyle::Lumen);
            assert_eq!(fs::read_to_string(&store.path).unwrap(), raw);
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn unknown_ui_style_is_rejected_without_replacing_original() {
        let root = std::env::temp_dir().join(format!("opendesk-settings-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        store.save(Settings::default()).unwrap();
        let original =
            r#"{"schemaVersion":1,"theme":"dark","uiStyle":"future-style","closeToTray":true}"#;
        fs::write(&store.path, original).unwrap();
        assert!(store.load().unwrap_err().contains("file preserved"));
        assert!(store.save(Settings::default()).is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn personalization_round_trip_and_invalid_existing_ranges_are_preserved() {
        let root =
            std::env::temp_dir().join(format!("opendesk-personalization-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        let mut settings = Settings::default();
        settings.personalization.pet.enabled = true;
        settings.personalization.pet.mode = crate::personalization::PetMode::InApp;
        settings.personalization.pet.size = 208;
        store.save(settings.clone()).unwrap();
        assert_eq!(SettingsStore::new(&root).load().unwrap(), settings);
        let mut invalid = serde_json::to_value(&settings).unwrap();
        invalid["personalization"]["pet"]["size"] = serde_json::json!(20);
        let original = serde_json::to_string(&invalid).unwrap();
        fs::write(&store.path, &original).unwrap();
        assert!(store.load().is_err());
        assert!(store.save(Settings::default()).is_err());
        assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn retired_background_and_effects_are_discarded_only_on_explicit_save() {
        let root = std::env::temp_dir().join(format!("opendesk-legacy-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        let original = r#"{
            "schemaVersion":1,"theme":"graphite","uiStyle":"glass","closeToTray":false,
            "personalization":{
                "background":{"assetId":"missing-retired-image","placement":"sidebar","opacity":75,"blur":0,"dim":25},
                "effects":{"material":"glass","transparency":78,"motion":"subtle","decoration":"stars"},
                "pet":{"enabled":true,"mode":"in-app","modelId":"sample-companion","size":208,"alwaysOnTop":false,"animated":false}
            }
        }"#;
        fs::write(&store.path, original).unwrap();
        let settings = store.load().unwrap();
        assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        assert!(!root.join("wallpapers").exists());
        assert_eq!(settings.theme, Theme::Dark);
        assert_eq!(settings.ui_style, UiStyle::Lumen);
        assert!(!settings.close_to_tray);
        assert_eq!(
            settings.personalization.pet,
            crate::personalization::PetSettings {
                enabled: true,
                mode: crate::personalization::PetMode::InApp,
                model_id: Some("sample-companion".into()),
                size: 208,
                opacity: 100,
                always_on_top: false,
                animated: false,
                action_mode: PetActionMode::Idle,
                stage_enabled: true,
                stage_action: PetActionMode::Thinking,
            }
        );
        store.save(settings.clone()).unwrap();
        assert_eq!(SettingsStore::new(&root).load().unwrap(), settings);
        let persisted: serde_json::Value =
            serde_json::from_str(&fs::read_to_string(&store.path).unwrap()).unwrap();
        assert_eq!(persisted["personalization"].as_object().unwrap().len(), 1);
        assert_eq!(
            persisted["personalization"]["pet"]["modelId"],
            "sample-companion"
        );
        assert!(!root.join("wallpapers").exists());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn legacy_compatibility_never_accepts_unknown_settings_invalid_pet_or_future_schema() {
        let root = std::env::temp_dir().join(format!("opendesk-invalid-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        let mut baseline = serde_json::to_value(Settings::default()).unwrap();
        baseline["personalization"]["background"] = serde_json::json!({"assetId":"removed"});
        baseline["personalization"]["effects"] = serde_json::json!({"motion":"removed"});
        for (path, value) in [
            ("/personalization/unknown", serde_json::json!({})),
            ("/personalization/pet/unknown", serde_json::json!(true)),
            (
                "/personalization/pet/mode",
                serde_json::json!("external-process"),
            ),
            ("/personalization/pet/size", serde_json::json!(257)),
            ("/personalization/pet/enabled", serde_json::json!("true")),
            ("/schemaVersion", serde_json::json!(99)),
        ] {
            let mut invalid = baseline.clone();
            let (parent, key) = path.rsplit_once('/').unwrap();
            invalid.pointer_mut(parent).unwrap()[key] = value;
            let original = serde_json::to_string(&invalid).unwrap();
            fs::write(&store.path, &original).unwrap();
            assert!(store.load().is_err(), "must reject {path}");
            assert!(
                store.save(Settings::default()).is_err(),
                "must preserve {path}"
            );
            assert_eq!(fs::read_to_string(&store.path).unwrap(), original);
        }
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn package_update_settings_default_backward_compat_and_narrow_updates() {
        let root = std::env::temp_dir().join(format!("opendesk-updates-{}", uuid::Uuid::new_v4()));
        let store = SettingsStore::new(&root);
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        let legacy = r#"{"schemaVersion":1,"theme":"sakura","uiStyle":"anime","closeToTray":true}"#;
        fs::write(&store.path, legacy).unwrap();
        let loaded = store.load().unwrap();
        assert!(loaded.package_updates.auto_prompt);
        assert!(loaded.package_updates.scan_directories.is_empty());

        let muted = store.save_package_updates(false).unwrap();
        assert!(!muted.package_updates.auto_prompt);
        assert_eq!(muted.theme, Theme::Sakura);

        let dir = root.join("packages");
        let dir_text = dir.to_string_lossy().into_owned();
        let added = store.add_package_scan_dir(dir_text.clone()).unwrap();
        assert_eq!(added.package_updates.scan_directories.len(), 1);
        // Duplicate add is idempotent
        let again = store.add_package_scan_dir(format!("{dir_text}\\")).unwrap();
        assert_eq!(again.package_updates.scan_directories.len(), 1);
        assert!(!again.package_updates.auto_prompt);

        // Relative or invalid paths are rejected without altering saved settings
        assert!(store.add_package_scan_dir("relative/path".into()).is_err());
        let removed = store.remove_package_scan_dir(dir_text).unwrap();
        assert!(removed.package_updates.scan_directories.is_empty());
        fs::remove_dir_all(root).unwrap();
    }
}
