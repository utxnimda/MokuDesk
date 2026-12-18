//! Static plugin catalog (official + personal sources), ETag-cached update checks,
//! compatibility + source-pinning evaluation, and cancellable SHA-256-verified downloads.
//! All network access stays exclusively in the Rust host; never silently downloads or executes.

mod document;
mod download;
mod sources;
#[cfg(test)]
mod tests;

pub use document::*;
use download::ActiveDownloads;
use futures_util::StreamExt;
use sources::{fetch_github_repo_catalog, fetch_static_catalog_once, FetchOutcome};

use super::store::{atomic_json, Store, HOST_API};
use crate::settings::{parse_remote_source_input, PackageUpdateSettings, RemoteSourceKind};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, HashMap},
    fs,
    path::PathBuf,
    sync::{Arc, Mutex},
    time::{Duration, SystemTime, UNIX_EPOCH},
};

pub const OFFICIAL_SOURCE_ID: &str = "official";
pub const OFFICIAL_SOURCE_NAME: &str = "MokuDesk 官方插件库";
pub const DEFAULT_OFFICIAL_CATALOG_URL: &str = "https://utxnimda.github.io/MokuDesk/catalog.json";
pub const FALLBACK_OFFICIAL_CATALOG_URL: &str =
    "https://raw.githubusercontent.com/utxnimda/MokuDesk/gh-pages/catalog.json";

const CURRENT_TARGET: &str = "windows-x64";
const MAX_APP_ASSET_BYTES: u64 = 512 * 1024 * 1024; // 512 MiB
const HTTP_TIMEOUT_SECS: u64 = 15;
const USER_AGENT: &str = concat!("MokuDesk/", env!("CARGO_PKG_VERSION"));

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

// ---------------------------------------------------------------------------
// Persistent local cache (<data_root>/module-packages/catalog-cache.json)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct CachedSourceEntry {
    pub etag: Option<String>,
    pub fetched_at: u64,
    pub resolved_url: String,
    pub last_error: Option<String>,
    pub document: Option<CatalogDocument>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct CatalogCacheFile {
    pub schema_version: u32,
    #[serde(default)]
    pub entries: BTreeMap<String, CachedSourceEntry>,
}

impl Default for CatalogCacheFile {
    fn default() -> Self {
        Self {
            schema_version: 1,
            entries: BTreeMap::new(),
        }
    }
}

// ---------------------------------------------------------------------------
// Frontend view models returned by catalog_check_updates / catalog_probe_source
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppUpdateView {
    pub current_version: String,
    pub latest_version: String,
    pub has_update: bool,
    pub dismissed: bool,
    pub published_at: u64,
    pub release_url: Option<String>,
    pub changelog: Option<String>,
    pub assets: Vec<CatalogAppAsset>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogVersionView {
    pub version: String,
    pub channel: String,
    pub published_at: u64,
    pub host_api: u32,
    pub web_app: bool,
    pub data_schema: u32,
    pub min_host_version: Option<String>,
    pub target: String,
    pub file_name: String,
    pub bytes: u64,
    pub has_sha256: bool,
    pub sha256: Option<String>,
    pub release_url: Option<String>,
    pub changelog: Option<String>,
    pub yanked: bool,
    pub compatible: bool,
    pub incompatible_reason: Option<String>,
    pub installed: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogModuleView {
    pub source_id: String,
    pub source_name: String,
    pub id: String,
    pub label: String,
    pub summary: Option<String>,
    pub author: Option<String>,
    pub category: Option<String>,
    pub homepage: Option<String>,
    pub repository: Option<String>,
    pub installed_version: Option<String>,
    pub selected_version: Option<String>,
    pub installed_origin_source_id: Option<String>,
    pub source_conflict: bool,
    pub source_conflict_note: Option<String>,
    pub recommended_version: Option<String>,
    pub status: String, // "installed" | "update_available" | "available" | "incompatible" | "source_conflict"
    pub versions: Vec<CatalogVersionView>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SourceCatalogView {
    pub id: String,
    pub name: String,
    pub is_official: bool,
    pub kind: RemoteSourceKind,
    pub url: String,
    pub enabled: bool,
    pub title: Option<String>,
    pub description: Option<String>,
    pub fetched_at: Option<u64>,
    pub last_error: Option<String>,
    pub modules: Vec<CatalogModuleView>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RemoteUpdateSummary {
    pub source_id: String,
    pub source_name: String,
    pub is_official: bool,
    pub module_id: String,
    pub label: String,
    pub current_version: String,
    pub latest_version: String,
    pub channel: String,
    pub bytes: u64,
    pub has_sha256: bool,
    pub changelog: Option<String>,
    pub release_url: Option<String>,
    pub dismissed: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogCheckReport {
    pub checked_at: u64,
    pub remote_check_enabled: bool,
    pub from_cache: bool,
    pub app_update: Option<AppUpdateView>,
    pub sources: Vec<SourceCatalogView>,
    pub available_updates: Vec<RemoteUpdateSummary>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ProbeSourceResult {
    pub kind: RemoteSourceKind,
    pub normalized_url: String,
    pub suggested_name: String,
    pub title: String,
    pub module_count: usize,
    pub has_app_info: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DownloadProgressEvent {
    pub download_id: String,
    pub target_kind: String, // "module" | "app"
    pub target_id: String,
    pub version: String,
    pub downloaded_bytes: u64,
    pub total_bytes: Option<u64>,
    pub phase: String, // "downloading" | "verifying" | "installing" | "done" | "cancelled" | "failed"
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AppAssetDownloadResult {
    pub version: String,
    pub kind: String,
    pub file_name: String,
    pub file_path: String,
    pub bytes: u64,
    pub sha256: String,
}

fn build_http_client(timeout_secs: u64) -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .user_agent(USER_AGENT)
        .timeout(Duration::from_secs(timeout_secs))
        .redirect(reqwest::redirect::Policy::limited(5))
        .build()
        .map_err(|e| format!("初始化 HTTP 客户端失败：{e}"))
}

const MAX_PARALLEL_SOURCES: usize = 3;
const CHECK_SUPERSEDED: &str = "CATALOG_CHECK_SUPERSEDED: 源设置已改变或有更新的检查，旧结果已丢弃。";
type SourceDef = (String, String, bool, RemoteSourceKind, Vec<String>, bool);

// One future owns a source, including its ordered mirrors. A validator from
// one URL never goes to a different mirror, even within the same source.
async fn refresh_source(
    client: reqwest::Client,
    id: String,
    official: bool,
    kind: RemoteSourceKind,
    urls: Vec<String>,
    mut entry: CachedSourceEntry,
    now: u64,
) -> (String, CachedSourceEntry) {
    // Even a first fetch that fails must bind its diagnostic to this URL.
    if entry.document.is_none() {
        entry.resolved_url = urls.first().cloned().unwrap_or_default();
        entry.etag = None;
    }
    for candidate in urls {
        let etag = entry.etag.as_deref().filter(|_| {
            entry.document.is_some() && candidate == entry.resolved_url
        });
        let result = match kind {
            RemoteSourceKind::Catalog => {
                fetch_static_catalog_once(&client, &candidate, etag, official).await
            }
            RemoteSourceKind::GithubRepo => {
                fetch_github_repo_catalog(&client, &candidate, etag, None).await
            }
        };
        match result {
            Ok(FetchOutcome::Fresh { document, etag, resolved_url }) => {
                entry.document = Some(document);
                entry.resolved_url = resolved_url;
                entry.etag = etag;
            }
            Ok(FetchOutcome::NotModified) if etag.is_some() => {}
            Ok(FetchOutcome::NotModified) => {
                entry.last_error = Some("索引返回 304，但对应地址没有可用的缓存验证标记。".into());
                continue;
            }
            Err(error) => {
                entry.last_error = Some(error);
                continue;
            }
        }
        entry.fetched_at = now;
        entry.last_error = None;
        break;
    }
    (id, entry)
}

pub struct CatalogManager {
    checks: tokio::sync::watch::Sender<()>,
    data_root: PathBuf,
    cache_path: PathBuf,
    cache: Mutex<CatalogCacheFile>,
    downloads: ActiveDownloads,
}

impl CatalogManager {
    pub fn new(data_root: PathBuf) -> Self {
        let cache_path = data_root.join("module-packages").join("catalog-cache.json");
        let mut loaded = fs::read(&cache_path)
            .ok()
            .and_then(|bytes| serde_json::from_slice::<CatalogCacheFile>(&bytes).ok())
            .filter(|file| file.schema_version == 1)
            .unwrap_or_default();
        // Discard older incompatible cached catalogs and their ETags together.
        loaded.entries.retain(|id, source| source.document.as_ref().is_none_or(|doc|
            validate_catalog_document(doc, id == OFFICIAL_SOURCE_ID).is_ok()));
        Self {
            data_root,
            cache_path,
            cache: Mutex::new(loaded),
            checks: tokio::sync::watch::channel(()).0,
            downloads: ActiveDownloads::default(),
        }
    }

    fn effective_official_urls(settings: &PackageUpdateSettings) -> Vec<String> {
        if let Some(custom) = &settings.official_catalog_url {
            vec![custom.clone()]
        } else {
            vec![
                DEFAULT_OFFICIAL_CATALOG_URL.to_owned(),
                FALLBACK_OFFICIAL_CATALOG_URL.to_owned(),
            ]
        }
    }

    /// Immediately probe a user-entered personal URL before saving it to settings.
    pub async fn probe_source(&self, raw_url: &str) -> Result<ProbeSourceResult, String> {
        let (kind, normalized_url, default_name) = parse_remote_source_input(raw_url)?;
        let client = build_http_client(HTTP_TIMEOUT_SECS)?;
        let outcome = match kind {
            RemoteSourceKind::Catalog => {
                fetch_static_catalog_once(&client, &normalized_url, None, false).await?
            }
            RemoteSourceKind::GithubRepo => {
                fetch_github_repo_catalog(&client, &normalized_url, None, None).await?
            }
        };
        let FetchOutcome::Fresh { document, .. } = outcome else {
            return Err("探测插件源未返回有效内容。".into());
        };
        let suggested_name = if !document.title.trim().is_empty() {
            document.title.trim().chars().take(60).collect()
        } else {
            default_name
        };
        Ok(ProbeSourceResult {
            kind,
            normalized_url,
            suggested_name,
            title: document.title,
            module_count: document.modules.len(),
            has_app_info: document.app.is_some(),
        })
    }

    fn source_defs(settings: &PackageUpdateSettings) -> Vec<SourceDef> {
        let mut sources = Vec::with_capacity(1 + settings.sources.len());
        sources.push((
            OFFICIAL_SOURCE_ID.to_owned(),
            OFFICIAL_SOURCE_NAME.to_owned(),
            true,
            RemoteSourceKind::Catalog,
            Self::effective_official_urls(settings),
            settings.remote_check_enabled,
        ));
        for source in &settings.sources {
            sources.push((
                source.id.clone(),
                source.name.clone(),
                false,
                source.kind,
                vec![source.url.clone()],
                settings.remote_check_enabled && source.enabled,
            ));
        }
        sources
    }

    fn prune(cache: &mut CatalogCacheFile, sources: &[SourceDef]) -> bool {
        let count = cache.entries.len();
        cache.entries.retain(|id, entry| {
            sources.iter().any(|(source_id, _, _, _, urls, _)| {
                id == source_id && urls.contains(&entry.resolved_url)
            })
        });
        count != cache.entries.len()
    }

    // Both the initial settings read and publication share this short critical
    // section with source edits. No store lock or network await inside it.
    pub(super) fn edit_settings(
        &self,
        save: impl FnOnce() -> Result<crate::settings::Settings, String>,
    ) -> Result<crate::settings::Settings, String> {
        let mut cache = self.cache.lock().map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?;
        let saved = save()?;
        self.checks.send_replace(());
        if Self::prune(&mut cache, &Self::source_defs(&saved.package_updates)) {
            if let Err(error) = atomic_json(&self.cache_path, &*cache) {
                // Settings are already durable. Never roll them back on a cache error.
                eprintln!("CATALOG_CACHE_PRUNE_FAILED: {error}");
            }
        }
        Ok(saved)
    }

    /// Schedule only stale, enabled sources. Explicit checks bypass the TTL,
    /// but use conditional requests when a matching document is available.
    pub async fn check_updates(
        &self,
        store: &Arc<Mutex<Store>>,
        load: impl FnOnce() -> Result<PackageUpdateSettings, String>,
        host_version: &str,
        force: bool,
    ) -> Result<CatalogCheckReport, String> {
        let (settings, mut cache, mut check) = {
            let current = self.cache.lock().map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?;
            let settings = load()?;
            self.checks.send_replace(());
            (settings, current.clone(), self.checks.subscribe())
        };
        let now = now_secs();
        let sources = Self::source_defs(&settings);
        let pruned = Self::prune(&mut cache, &sources);
        let can_fetch = settings.remote_check_enabled && (force || settings.check_interval_hours > 0);
        let ttl_secs = u64::from(settings.check_interval_hours) * 3600;
        let mut jobs = Vec::new();
        // Share connections within a check. Rebuild on the next network check
        // so changes in the host's proxy configuration are not kept indefinitely.
        let mut client: Option<reqwest::Client> = None;
        for (id, _, official, kind, urls, active) in &sources {
            if !can_fetch || !active {
                continue;
            }
            if !force && cache.entries.get(id).is_some_and(|entry| {
                entry.document.is_some()
                    && entry.resolved_url == urls[0]
                    && now.saturating_sub(entry.fetched_at) < ttl_secs
            }) {
                continue;
            }
            let http = match client.as_ref() {
                Some(existing) => existing,
                None => client.insert(build_http_client(HTTP_TIMEOUT_SECS)?),
            };
            jobs.push(refresh_source(
                http.clone(), id.clone(), *official, *kind, urls.clone(),
                cache.entries.remove(id).unwrap_or_default(), now,
            ));
        }

        let from_cache = jobs.is_empty();
        if !from_cache {
            let queue = check.clone();
            let requests = futures_util::stream::iter(jobs)
                .take_while(|_| futures_util::future::ready(!queue.has_changed().unwrap_or(true)))
                .buffer_unordered(MAX_PARALLEL_SOURCES)
                .collect::<Vec<_>>();
            let stop = check.changed();
            futures_util::pin_mut!(stop, requests);
            // Dropping the stream also drops outstanding requests, including
            // queued sources that must not start after switching offline.
            match futures_util::future::select(stop, requests).await {
                futures_util::future::Either::Left(_) => return Err(CHECK_SUPERSEDED.into()),
                futures_util::future::Either::Right((results, _)) => cache.entries.extend(results),
            };
        }

        {
            let mut current = self.cache.lock().map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?;
            if check.has_changed().unwrap_or(true) {
                return Err(CHECK_SUPERSEDED.into());
            }
            if pruned || !from_cache {
                atomic_json(&self.cache_path, &cache)
                    .map_err(|error| format!("CATALOG_CACHE_SAVE_FAILED: {error}"))?;
                *current = cache.clone();
            }
        }
        let store_state = store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?.state.clone();
        let report = evaluate_catalog_report(
            &sources, &cache, &store_state, &settings, host_version, now, from_cache,
        );
        // An installation can hold the store lock across a settings change.
        if check.has_changed().unwrap_or(true) {
            return Err(CHECK_SUPERSEDED.into());
        }
        Ok(report)
    }
}

fn installed_origin_for(state: &super::store::State, module_id: &str) -> Option<String> {
    if let Some(sel) = state.selections.get(module_id) {
        if let Some(found) = state
            .versions
            .iter()
            .find(|v| v.manifest.id == module_id && v.digest == sel.digest)
        {
            if found.origin_source_id.is_some() {
                return found.origin_source_id.clone();
            }
        }
    }
    // Fall back to highest installed version with an explicit origin_source_id
    state
        .versions
        .iter()
        .filter(|v| v.manifest.id == module_id && v.origin_source_id.is_some())
        .max_by(|a, b| Semver::parse(&a.manifest.version).cmp(&Semver::parse(&b.manifest.version)))
        .and_then(|v| v.origin_source_id.clone())
}

fn evaluate_catalog_report(
    source_defs: &[SourceDef],
    cache: &CatalogCacheFile,
    store_state: &super::store::State,
    settings: &PackageUpdateSettings,
    host_version: &str,
    checked_at: u64,
    from_cache: bool,
) -> CatalogCheckReport {
    let current_host_semver = Semver::parse(host_version);

    // Precompute installed version sets and highest installed version per module
    let mut installed_versions_by_mod: HashMap<&str, Vec<&super::store::Installed>> = HashMap::new();
    for inst in &store_state.versions {
        installed_versions_by_mod
            .entry(inst.manifest.id.as_str())
            .or_default()
            .push(inst);
    }

    let mut app_update: Option<AppUpdateView> = None;
    let mut sources_out = Vec::new();
    let mut available_updates = Vec::new();

    for (source_id, source_name, is_official, kind, urls, enabled) in source_defs {
        let cached = cache.entries.get(source_id)
            .filter(|c| c.document.is_none() || urls.contains(&c.resolved_url));
        let doc = cached.and_then(|c| c.document.as_ref());

        if *is_official {
            if let Some(app) = doc.and_then(|d| d.app.as_ref()) {
                let latest_sv = Semver::parse(&app.latest);
                let has_update = match (&latest_sv, &current_host_semver) {
                    (Some(lat), Some(cur)) => lat > cur,
                    _ => false,
                };
                let dismissed = settings
                    .dismissed_app_version
                    .as_deref()
                    .is_some_and(|d| d == app.latest);
                app_update = Some(AppUpdateView {
                    current_version: host_version.to_owned(),
                    latest_version: app.latest.clone(),
                    has_update,
                    dismissed,
                    published_at: app.published_at,
                    release_url: app.release_url.clone(),
                    changelog: app.changelog.clone(),
                    assets: app.assets.clone(),
                });
            }
        }

        let mut module_views = Vec::new();
        if let Some(doc) = doc {
            for module in &doc.modules {
                let installed_list = installed_versions_by_mod
                    .get(module.id.as_str())
                    .map(Vec::as_slice)
                    .unwrap_or(&[]);
                let highest_installed = installed_list
                    .iter()
                    .filter_map(|i| Semver::parse(&i.manifest.version).map(|sv| (sv, i.manifest.version.as_str())))
                    .max_by(|a, b| a.0.cmp(&b.0));
                let selected_version = store_state
                    .selections
                    .get(&module.id)
                    .map(|s| s.version.clone());
                let existing_schema = store_state.data_schemas.get(&module.id).copied();
                let origin_id = installed_origin_for(store_state, &module.id);
                let source_conflict = origin_id
                    .as_deref()
                    .is_some_and(|orig| orig != source_id.as_str());
                let source_conflict_note = if source_conflict {
                    let orig_label = if origin_id.as_deref() == Some(OFFICIAL_SOURCE_ID) {
                        OFFICIAL_SOURCE_NAME.to_owned()
                    } else {
                        origin_id.clone().unwrap_or_default()
                    };
                    Some(format!(
                        "来源不同：本地已安装版本来自「{orig_label}」，为防止同 ID 劫持，此源不会自动推送更新。"
                    ))
                } else {
                    None
                };

                let mut version_views = Vec::new();
                for ver in &module.versions {
                    if !settings.include_prerelease && ver.channel == "beta" {
                        continue;
                    }
                    let mut incompatible_reason = None;
                    if ver.yanked {
                        incompatible_reason = Some("该版本已被发布方撤回（yanked）。".into());
                    } else if ver.target != CURRENT_TARGET {
                        incompatible_reason = Some(format!("不支持当前平台（包目标：{}）。", ver.target));
                    } else if ver.host_api > HOST_API {
                        incompatible_reason = Some(format!(
                            "需要更新宿主：该包要求 hostApi={}，当前宿主仅支持 <={}。",
                            ver.host_api, HOST_API
                        ));
                    } else if let (Some(min_h), Some(cur_h)) = (
                        ver.min_host_version.as_deref().and_then(Semver::parse),
                        &current_host_semver,
                    ) {
                        if *cur_h < min_h {
                            incompatible_reason = Some(format!(
                                "需先将 MokuDesk 升级至 v{} 及以上版本。",
                                ver.min_host_version.as_deref().unwrap_or("")
                            ));
                        }
                    }
                    if incompatible_reason.is_none() {
                        if let Some(schema) = existing_schema {
                            if schema != ver.data_schema {
                                incompatible_reason = Some(format!(
                                    "数据格式不兼容：该版本需要 dataSchema={}，本地现有数据为 dataSchema={}。",
                                    ver.data_schema, schema
                                ));
                            }
                        }
                    }
                    let local = installed_list.iter().find(|i| i.manifest.version == ver.version);
                    let conflict = local.is_some_and(|i| ver.sha256.as_ref().is_some_and(|sha| sha != &i.digest));
                    if conflict {
                        incompatible_reason = Some("该版本与已安装包的 SHA-256 不同，不能覆盖。".into());
                    }
                    let installed = local.is_some() && !conflict;
                    version_views.push(CatalogVersionView {
                        version: ver.version.clone(),
                        channel: ver.channel.clone(),
                        published_at: ver.published_at,
                        host_api: ver.host_api,
                        web_app: ver.web_app,
                        data_schema: ver.data_schema,
                        min_host_version: ver.min_host_version.clone(),
                        target: ver.target.clone(),
                        file_name: ver.file_name.clone(),
                        bytes: ver.bytes,
                        has_sha256: ver.sha256.is_some(),
                        sha256: ver.sha256.clone(),
                        release_url: ver.release_url.clone(),
                        changelog: ver.changelog.clone(),
                        yanked: ver.yanked,
                        compatible: incompatible_reason.is_none(),
                        incompatible_reason,
                        installed,
                    });
                }

                version_views.sort_by(|a, b| super::scanner::semver_key(&b.version)
                    .cmp(&super::scanner::semver_key(&a.version)));
                // Pick recommended version: highest compatible stable (or beta if allowed and no stable)
                let recommended = version_views
                    .iter()
                    .find(|v| v.compatible && v.channel == "stable")
                    .or_else(|| version_views.iter().find(|v| v.compatible));
                let recommended_version = recommended.map(|v| v.version.clone());

                let is_update = match (recommended, &highest_installed) {
                    (Some(rec), Some((hi_sv, _))) => {
                        Semver::parse(&rec.version).is_some_and(|rv| rv > *hi_sv)
                    }
                    _ => false,
                };

                let status = if source_conflict {
                    "source_conflict"
                } else if recommended.is_none() {
                    "incompatible"
                } else if is_update {
                    "update_available"
                } else if highest_installed.is_some() {
                    "installed"
                } else {
                    "available"
                };

                if is_update && !source_conflict {
                    if let (Some(rec), Some((_, hi_str))) = (recommended, &highest_installed) {
                        let dismissed = settings
                            .dismissed_module_versions
                            .get(&module.id)
                            .is_some_and(|d| d == &rec.version);
                        available_updates.push(RemoteUpdateSummary {
                            source_id: source_id.clone(),
                            source_name: source_name.clone(),
                            is_official: *is_official,
                            module_id: module.id.clone(),
                            label: module.label.clone(),
                            current_version: selected_version
                                .clone()
                                .unwrap_or_else(|| (*hi_str).to_owned()),
                            latest_version: rec.version.clone(),
                            channel: rec.channel.clone(),
                            bytes: rec.bytes,
                            has_sha256: rec.has_sha256,
                            changelog: rec.changelog.clone(),
                            release_url: rec.release_url.clone(),
                            dismissed,
                        });
                    }
                }

                module_views.push(CatalogModuleView {
                    source_id: source_id.clone(),
                    source_name: source_name.clone(),
                    id: module.id.clone(),
                    label: module.label.clone(),
                    summary: module.summary.clone(),
                    author: module.author.clone(),
                    category: module.category.clone(),
                    homepage: module.homepage.clone(),
                    repository: module.repository.clone(),
                    installed_version: highest_installed.map(|(_, s)| s.to_owned()),
                    selected_version,
                    installed_origin_source_id: origin_id,
                    source_conflict,
                    source_conflict_note,
                    recommended_version,
                    status: status.to_owned(),
                    versions: version_views,
                });
            }
        }

        sources_out.push(SourceCatalogView {
            id: source_id.clone(),
            name: source_name.clone(),
            is_official: *is_official,
            kind: *kind,
            url: urls.first().cloned().unwrap_or_default(),
            enabled: *enabled,
            title: doc.map(|d| d.title.clone()),
            description: doc.and_then(|d| d.description.clone()),
            fetched_at: cached.filter(|c| c.fetched_at > 0).map(|c| c.fetched_at),
            last_error: cached.and_then(|c| c.last_error.clone()),
            modules: module_views,
        });
    }

    CatalogCheckReport {
        checked_at,
        remote_check_enabled: settings.remote_check_enabled,
        from_cache,
        app_update,
        sources: sources_out,
        available_updates,
    }
}
