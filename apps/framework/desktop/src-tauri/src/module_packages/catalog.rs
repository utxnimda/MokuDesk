//! Static plugin catalog (official + personal sources), ETag-cached update checks,
//! compatibility + source-pinning evaluation, and cancellable SHA-256-verified downloads.
//! All network access stays exclusively in the Rust host; never silently downloads or executes.

use super::store::{atomic_json, is_link, valid_digest, valid_id, HOST_API, MAX_ZIP, Receipt, Store};
use crate::settings::{
    normalize_remote_url, parse_remote_source_input, PackageUpdateSettings, RemoteSourceKind,
};
use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    cmp::Ordering,
    collections::{BTreeMap, HashMap},
    fs::{self, File},
    io::Write,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering as AtomicOrdering},
        Arc, Mutex,
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};

pub const OFFICIAL_SOURCE_ID: &str = "official";
pub const OFFICIAL_SOURCE_NAME: &str = "MokuDesk 官方插件库";
pub const DEFAULT_OFFICIAL_CATALOG_URL: &str = "https://utxnimda.github.io/MokuDesk/catalog.json";
pub const FALLBACK_OFFICIAL_CATALOG_URL: &str =
    "https://raw.githubusercontent.com/utxnimda/MokuDesk/gh-pages/catalog.json";

const CURRENT_TARGET: &str = "windows-x64";
const MAX_CATALOG_BYTES: usize = 4 * 1024 * 1024; // 4 MiB
const MAX_SIDECAR_BYTES: usize = 512 * 1024; // 512 KiB
const MAX_APP_ASSET_BYTES: u64 = 512 * 1024 * 1024; // 512 MiB
const HTTP_TIMEOUT_SECS: u64 = 15;
const DOWNLOAD_TIMEOUT_SECS: u64 = 600;
const USER_AGENT: &str = concat!("MokuDesk/", env!("CARGO_PKG_VERSION"));

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

/// SemVer parser supporting `MAJOR.MINOR.PATCH` and optional `-prerelease`.
/// Stable versions sort strictly higher than prereleases of the same core tuple.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Semver {
    pub major: u64,
    pub minor: u64,
    pub patch: u64,
    pub pre: Option<String>,
}

impl Semver {
    pub fn parse(raw: &str) -> Option<Self> {
        let trimmed = raw.trim();
        let (core, pre) = match trimmed.split_once('-') {
            Some((c, p)) if !p.is_empty() && p.chars().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '.' | '-')) => {
                (c, Some(p.to_owned()))
            }
            Some(_) => return None,
            None => (trimmed, None),
        };
        let mut parts = core.split('.');
        let parse_num = |seg: &str| -> Option<u64> {
            if seg.is_empty() || (seg.len() > 1 && seg.starts_with('0')) {
                return None;
            }
            seg.parse::<u64>().ok()
        };
        let major = parse_num(parts.next()?)?;
        let minor = parse_num(parts.next()?)?;
        let patch = parse_num(parts.next()?)?;
        if parts.next().is_some() {
            return None;
        }
        Some(Self {
            major,
            minor,
            patch,
            pre,
        })
    }
}

impl Ord for Semver {
    fn cmp(&self, other: &Self) -> Ordering {
        (self.major, self.minor, self.patch)
            .cmp(&(other.major, other.minor, other.patch))
            .then_with(|| match (&self.pre, &other.pre) {
                (None, None) => Ordering::Equal,
                (None, Some(_)) => Ordering::Greater,
                (Some(_), None) => Ordering::Less,
                (Some(a), Some(b)) => a.cmp(b),
            })
    }
}

impl PartialOrd for Semver {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

// ---------------------------------------------------------------------------
// External static catalog.json schema v1 (unknown fields ignored forward-compat)
// ---------------------------------------------------------------------------

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogAppAsset {
    pub kind: String, // "setup" | "portable"
    pub target: String,
    pub file_name: String,
    pub url: String,
    pub bytes: u64,
    pub sha256: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogAppInfo {
    pub latest: String,
    pub published_at: u64,
    #[serde(default)]
    pub release_url: Option<String>,
    #[serde(default)]
    pub changelog: Option<String>,
    #[serde(default)]
    pub assets: Vec<CatalogAppAsset>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogModuleVersion {
    pub version: String,
    #[serde(default = "default_channel")]
    pub channel: String, // "stable" | "beta"
    #[serde(default)]
    pub published_at: u64,
    #[serde(default = "default_u32_one")]
    pub host_api: u32,
    #[serde(default)]
    pub web_app: bool,
    #[serde(default = "default_u32_one")]
    pub data_schema: u32,
    #[serde(default)]
    pub min_host_version: Option<String>,
    #[serde(default = "default_target")]
    pub target: String,
    pub file_name: String,
    pub download_url: String,
    pub bytes: u64,
    #[serde(default)]
    pub sha256: Option<String>,
    #[serde(default)]
    pub release_url: Option<String>,
    #[serde(default)]
    pub changelog: Option<String>,
    #[serde(default)]
    pub yanked: bool,
}

fn default_channel() -> String {
    "stable".into()
}
fn default_u32_one() -> u32 {
    1
}
fn default_target() -> String {
    CURRENT_TARGET.into()
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogModuleEntry {
    pub id: String,
    pub label: String,
    #[serde(default)]
    pub summary: Option<String>,
    #[serde(default)]
    pub author: Option<String>,
    #[serde(default)]
    pub category: Option<String>,
    #[serde(default)]
    pub homepage: Option<String>,
    #[serde(default)]
    pub repository: Option<String>,
    pub versions: Vec<CatalogModuleVersion>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CatalogDocument {
    pub schema_version: u32,
    pub catalog_id: String,
    pub title: String,
    #[serde(default)]
    pub description: Option<String>,
    #[serde(default)]
    pub generated_at: u64,
    #[serde(default)]
    pub app: Option<CatalogAppInfo>,
    #[serde(default)]
    pub modules: Vec<CatalogModuleEntry>,
}

pub fn validate_catalog_document(doc: &CatalogDocument, require_sha256: bool) -> Result<(), String> {
    if doc.schema_version != 1 {
        return Err(format!(
            "不支持的插件索引格式版本 schemaVersion={}（当前仅支持 1）。",
            doc.schema_version
        ));
    }
    if doc.catalog_id.trim().is_empty() || doc.title.trim().is_empty() {
        return Err("插件索引缺少 catalogId 或 title。".into());
    }
    if let Some(app) = &doc.app {
        if Semver::parse(&app.latest).is_none() {
            return Err(format!("插件索引中的宿主版本号无效：{}", app.latest));
        }
        if let Some(url) = &app.release_url {
            normalize_remote_url(url)?;
        }
        for asset in &app.assets {
            if !matches!(asset.kind.as_str(), "setup" | "portable") {
                return Err(format!("不支持的宿主附件类型：{}", asset.kind));
            }
            normalize_remote_url(&asset.url)?;
            if asset.bytes == 0 || asset.bytes > MAX_APP_ASSET_BYTES {
                return Err(format!("宿主附件体积越界：{}", asset.file_name));
            }
            if !valid_digest(&asset.sha256) {
                return Err(format!("宿主附件缺少有效 SHA-256：{}", asset.file_name));
            }
        }
    }
    let mut seen_ids = std::collections::HashSet::new();
    for module in &doc.modules {
        if !valid_id(&module.id) {
            return Err(format!("插件索引包含非法模块 ID：{}", module.id));
        }
        if !seen_ids.insert(module.id.as_str()) {
            return Err(format!("插件索引中存在重复模块 ID：{}", module.id));
        }
        if module.label.trim().is_empty() {
            return Err(format!("模块 {} 缺少名称。", module.id));
        }
        if let Some(url) = &module.homepage {
            normalize_remote_url(url)?;
        }
        if let Some(url) = &module.repository {
            normalize_remote_url(url)?;
        }
        if module.versions.is_empty() {
            return Err(format!("模块 {} 未列出任何版本。", module.id));
        }
        let mut seen_vers = std::collections::HashSet::new();
        for ver in &module.versions {
            if Semver::parse(&ver.version).is_none() {
                return Err(format!("模块 {} 包含非法版本号：{}", module.id, ver.version));
            }
            if !seen_vers.insert(ver.version.as_str()) {
                return Err(format!("模块 {} 存在重复版本：{}", module.id, ver.version));
            }
            if !matches!(ver.channel.as_str(), "stable" | "beta") {
                return Err(format!("模块 {}@{} 的发布通道无效。", module.id, ver.version));
            }
            if ver.host_api == 0 || ver.data_schema == 0 {
                return Err(format!("模块 {}@{} 的契约字段无效。", module.id, ver.version));
            }
            if let Some(min_host) = &ver.min_host_version {
                if Semver::parse(min_host).is_none() {
                    return Err(format!(
                        "模块 {}@{} 的 minHostVersion 无效：{}",
                        module.id, ver.version, min_host
                    ));
                }
            }
            if !ver.file_name.to_ascii_lowercase().ends_with(".ndpkg") {
                return Err(format!(
                    "模块 {}@{} 的包文件名必须以 .ndpkg 结尾。",
                    module.id, ver.version
                ));
            }
            normalize_remote_url(&ver.download_url)?;
            if ver.bytes == 0 || ver.bytes > MAX_ZIP {
                return Err(format!(
                    "模块 {}@{} 的包体积超过限制（最大 128 MiB）。",
                    module.id, ver.version
                ));
            }
            match &ver.sha256 {
                Some(sha) if valid_digest(sha) => {}
                Some(_) => {
                    return Err(format!("模块 {}@{} 的 SHA-256 摘要格式无效。", module.id, ver.version));
                }
                None if require_sha256 => {
                    return Err(format!("插件索引缺少 {}@{} 的 SHA-256 摘要。", module.id, ver.version));
                }
                None => {}
            }
            if let Some(url) = &ver.release_url {
                normalize_remote_url(url)?;
            }
        }
    }
    Ok(())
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

// ---------------------------------------------------------------------------
// GitHub Releases adapter (for personal `github:owner/repo` links)
// ---------------------------------------------------------------------------

#[derive(Deserialize)]
struct GhAsset {
    name: String,
    size: u64,
    browser_download_url: String,
}

#[derive(Deserialize)]
struct GhRelease {
    tag_name: String,
    #[serde(default)]
    draft: bool,
    #[serde(default)]
    prerelease: bool,
    #[serde(default)]
    published_at: Option<String>,
    #[serde(default)]
    created_at: Option<String>,
    #[serde(default)]
    html_url: Option<String>,
    #[serde(default)]
    body: Option<String>,
    #[serde(default)]
    assets: Vec<GhAsset>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct SidecarManifest {
    id: String,
    label: String,
    version: String,
    #[serde(default = "default_u32_one")]
    host_api: u32,
    #[serde(default)]
    web_app: bool,
    #[serde(default = "default_u32_one")]
    data_schema: u32,
    #[serde(default = "default_target")]
    target: String,
}

#[derive(Deserialize)]
struct SidecarReleaseArtifact {
    file: String,
    sha256: String,
}

#[derive(Deserialize)]
struct SidecarReleaseManifest {
    #[serde(default)]
    artifacts: Vec<SidecarReleaseArtifact>,
}

fn parse_sha256_sums(text: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    for line in text.lines() {
        let trimmed = line.trim();
        if trimmed.len() < 66 {
            continue;
        }
        let hash = &trimmed[..64];
        if !valid_digest(&hash.to_ascii_lowercase()) {
            continue;
        }
        let rest = trimmed[64..].trim_start();
        let file_name = rest.strip_prefix('*').unwrap_or(rest).trim();
        if !file_name.is_empty() {
            map.insert(file_name.to_owned(), hash.to_ascii_lowercase());
        }
    }
    map
}

fn parse_rfc3339_approx_secs(value: Option<&str>) -> u64 {
    // Minimal zero-dependency RFC3339 UTC parser (`YYYY-MM-DDTHH:MM:SSZ`) for display/sorting.
    let Some(raw) = value else {
        return 0;
    };
    let bytes = raw.as_bytes();
    if bytes.len() < 19 {
        return 0;
    }
    let parse_u = |range: std::ops::Range<usize>| raw.get(range)?.parse::<i64>().ok();
    let (Some(y), Some(m), Some(d), Some(hh), Some(mm), Some(ss)) = (
        parse_u(0..4),
        parse_u(5..7),
        parse_u(8..10),
        parse_u(11..13),
        parse_u(14..16),
        parse_u(17..19),
    ) else {
        return 0;
    };
    if !(1970..=3000).contains(&y) || !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return 0;
    }
    // Howard Hinnant's civil-from-days inverse
    let y_adj = if m <= 2 { y - 1 } else { y };
    let era = y_adj.div_euclid(400);
    let yoe = (y_adj - era * 400) as u64;
    let m_adj = if m > 2 { (m - 3) as u64 } else { (m + 9) as u64 };
    let doy = (153 * m_adj + 2) / 5 + (d as u64) - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146097 + (doe as i64) - 719468;
    let secs = days * 86400 + hh * 3600 + mm * 60 + ss;
    secs.max(0) as u64
}

fn summarize_changelog(body: Option<&str>) -> Option<String> {
    let text = body?;
    let cleaned: String = text
        .replace("\r\n", "\n")
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty() && !line.starts_with("!["))
        .collect::<Vec<_>>()
        .join("\n");
    if cleaned.is_empty() {
        return None;
    }
    let mut out = String::new();
    for (idx, ch) in cleaned.chars().enumerate() {
        if idx >= 400 {
            out.push('…');
            break;
        }
        out.push(ch);
    }
    Some(out)
}

/// Infer `(module_id, version)` from `<id>-<semver>.ndpkg` filename when sidecar manifest is absent.
fn parse_ndpkg_filename(name: &str) -> Option<(String, String)> {
    let stem = name.strip_suffix(".ndpkg").or_else(|| name.strip_suffix(".NDPKG"))?;
    // Find the earliest `-<digit>` separator where the tail parses as valid SemVer and head is valid module ID.
    for (idx, _) in stem.match_indices('-') {
        let candidate_id = &stem[..idx];
        let candidate_ver = &stem[idx + 1..];
        if valid_id(candidate_id) && Semver::parse(candidate_ver).is_some() {
            return Some((candidate_id.to_owned(), candidate_ver.to_owned()));
        }
    }
    None
}

fn parse_module_tag(tag: &str) -> Option<(String, String)> {
    let rest = tag.strip_prefix("modules/")?;
    let (id, v_part) = rest.split_once("/v")?;
    if valid_id(id) && Semver::parse(v_part).is_some() {
        Some((id.to_owned(), v_part.to_owned()))
    } else {
        None
    }
}

fn github_owner_repo(url: &str) -> Result<(String, String), String> {
    let parsed = reqwest::Url::parse(url).map_err(|_| "GitHub 仓库 URL 无效。".to_owned())?;
    let segs: Vec<&str> = parsed
        .path_segments()
        .map(|it| it.filter(|s| !s.is_empty()).collect())
        .unwrap_or_default();
    if segs.len() < 2 {
        return Err("GitHub 仓库 URL 必须包含 owner/repo。".into());
    }
    Ok((segs[0].to_owned(), segs[1].trim_end_matches(".git").to_owned()))
}

async fn read_bounded_bytes(resp: reqwest::Response, max_bytes: usize) -> Result<Vec<u8>, String> {
    if let Some(len) = resp.content_length() {
        if len > max_bytes as u64 {
            return Err(format!("响应体体积超过上限（最大 {} 字节）。", max_bytes));
        }
    }
    let mut stream = resp.bytes_stream();
    let mut buf = Vec::new();
    while let Some(chunk) = stream.next().await {
        let bytes = chunk.map_err(|e| format!("读取网络数据失败：{e}"))?;
        if buf.len().saturating_add(bytes.len()) > max_bytes {
            return Err(format!("响应体体积超过上限（最大 {} 字节）。", max_bytes));
        }
        buf.extend_from_slice(&bytes);
    }
    Ok(buf)
}

async fn fetch_optional_sidecar(client: &reqwest::Client, assets: &[GhAsset], name: &str) -> Option<Vec<u8>> {
    let asset = assets
        .iter()
        .find(|a| a.name == name && a.size > 0 && a.size <= MAX_SIDECAR_BYTES as u64)?;
    if normalize_remote_url(&asset.browser_download_url).is_err() {
        return None;
    }
    let resp = client
        .get(&asset.browser_download_url)
        .timeout(Duration::from_secs(10))
        .send()
        .await
        .ok()?;
    if !resp.status().is_success() {
        return None;
    }
    read_bounded_bytes(resp, MAX_SIDECAR_BYTES).await.ok()
}

fn build_catalog_from_github_releases(
    repo_url: &str,
    owner_repo: &str,
    releases: Vec<(GhRelease, Option<SidecarManifest>, HashMap<String, String>)>,
) -> Result<CatalogDocument, String> {
    let mut by_module: BTreeMap<String, (String, Vec<CatalogModuleVersion>)> = BTreeMap::new();
    for (rel, sidecar_manifest, sha_map) in releases {
        if rel.draft {
            continue;
        }
        let published_at = parse_rfc3339_approx_secs(
            rel.published_at.as_deref().or(rel.created_at.as_deref()),
        );
        let release_url = rel
            .html_url
            .filter(|u| normalize_remote_url(u).is_ok());
        let changelog = summarize_changelog(rel.body.as_deref());
        let tag_identity = parse_module_tag(&rel.tag_name);

        for asset in &rel.assets {
            if !asset.name.to_ascii_lowercase().ends_with(".ndpkg") {
                continue;
            }
            if asset.size == 0 || asset.size > MAX_ZIP {
                continue;
            }
            if normalize_remote_url(&asset.browser_download_url).is_err() {
                continue;
            }
            let Some((module_id, version)) = sidecar_manifest
                .as_ref()
                .filter(|m| valid_id(&m.id) && Semver::parse(&m.version).is_some())
                .map(|m| (m.id.clone(), m.version.clone()))
                .or_else(|| parse_ndpkg_filename(&asset.name))
                .or_else(|| tag_identity.clone())
            else {
                continue;
            };
            let label = sidecar_manifest
                .as_ref()
                .filter(|m| m.id == module_id && !m.label.trim().is_empty())
                .map(|m| m.label.clone())
                .unwrap_or_else(|| module_id.clone());
            let host_api = sidecar_manifest
                .as_ref()
                .filter(|m| m.id == module_id && m.host_api >= 1)
                .map(|m| m.host_api)
                .unwrap_or(1);
            let web_app = sidecar_manifest
                .as_ref()
                .filter(|m| m.id == module_id)
                .is_some_and(|m| m.web_app);
            let data_schema = sidecar_manifest
                .as_ref()
                .filter(|m| m.id == module_id && m.data_schema >= 1)
                .map(|m| m.data_schema)
                .unwrap_or(1);
            let target = sidecar_manifest
                .as_ref()
                .filter(|m| m.id == module_id && !m.target.trim().is_empty())
                .map(|m| m.target.clone())
                .unwrap_or_else(|| CURRENT_TARGET.to_owned());
            let channel = if rel.prerelease || version.contains('-') {
                "beta".to_owned()
            } else {
                "stable".to_owned()
            };
            let sha256 = sha_map.get(&asset.name).cloned();

            let entry = by_module
                .entry(module_id.clone())
                .or_insert_with(|| (label.clone(), Vec::new()));
            if !entry.1.iter().any(|v| v.version == version) {
                entry.1.push(CatalogModuleVersion {
                    version,
                    channel,
                    published_at,
                    host_api,
                    web_app,
                    data_schema,
                    min_host_version: None,
                    target,
                    file_name: asset.name.clone(),
                    download_url: asset.browser_download_url.clone(),
                    bytes: asset.size,
                    sha256,
                    release_url: release_url.clone(),
                    changelog: changelog.clone(),
                    yanked: false,
                });
            }
        }
    }

    let mut modules = Vec::new();
    for (id, (label, mut versions)) in by_module {
        versions.sort_by(|a, b| {
            Semver::parse(&b.version)
                .cmp(&Semver::parse(&a.version))
                .then_with(|| b.published_at.cmp(&a.published_at))
        });
        modules.push(CatalogModuleEntry {
            id,
            label,
            summary: Some(format!("来自 GitHub 仓库 {owner_repo} 的发布版本")),
            author: owner_repo.split('/').next().map(str::to_owned),
            category: Some("personal".into()),
            homepage: Some(repo_url.to_owned()),
            repository: Some(repo_url.to_owned()),
            versions,
        });
    }

    let doc = CatalogDocument {
        schema_version: 1,
        catalog_id: format!("github-{}", owner_repo.replace('/', "-").to_ascii_lowercase()),
        title: format!("GitHub · {owner_repo}"),
        description: Some(format!("自动解析 {repo_url} 的 Releases（含 .ndpkg 附件）")),
        generated_at: now_secs(),
        app: None,
        modules,
    };
    validate_catalog_document(&doc, false)?;
    Ok(doc)
}

enum FetchOutcome {
    NotModified,
    Fresh {
        document: CatalogDocument,
        etag: Option<String>,
        resolved_url: String,
    },
}

fn build_http_client(timeout_secs: u64) -> Result<reqwest::Client, String> {
    reqwest::Client::builder()
        .user_agent(USER_AGENT)
        .timeout(Duration::from_secs(timeout_secs))
        .redirect(reqwest::redirect::Policy::limited(5))
        .build()
        .map_err(|e| format!("初始化 HTTP 客户端失败：{e}"))
}

async fn fetch_static_catalog_once(
    client: &reqwest::Client,
    url: &str,
    etag: Option<&str>,
    require_sha256: bool,
) -> Result<FetchOutcome, String> {
    let norm = normalize_remote_url(url)?;
    let mut req = client.get(&norm).header("Accept", "application/json");
    if let Some(tag) = etag {
        req = req.header("If-None-Match", tag);
    }
    let resp = req.send().await.map_err(|e| format!("请求插件索引失败：{e}"))?;
    if resp.status() == reqwest::StatusCode::NOT_MODIFIED {
        return Ok(FetchOutcome::NotModified);
    }
    if !resp.status().is_success() {
        return Err(format!("插件索引返回 HTTP {}。", resp.status().as_u16()));
    }
    let new_etag = resp
        .headers()
        .get(reqwest::header::ETAG)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let body = read_bounded_bytes(resp, MAX_CATALOG_BYTES).await?;
    let mut doc: CatalogDocument =
        serde_json::from_slice(&body).map_err(|e| format!("插件索引 JSON 解析失败：{e}"))?;
    validate_catalog_document(&doc, require_sha256)?;
    // Sort versions descending within each module for deterministic display
    for module in &mut doc.modules {
        module
            .versions
            .sort_by(|a, b| Semver::parse(&b.version).cmp(&Semver::parse(&a.version)));
    }
    Ok(FetchOutcome::Fresh {
        document: doc,
        etag: new_etag,
        resolved_url: norm,
    })
}

async fn fetch_github_repo_catalog(
    client: &reqwest::Client,
    repo_url: &str,
    etag: Option<&str>,
    api_base_override: Option<&str>,
) -> Result<FetchOutcome, String> {
    let (owner, repo) = github_owner_repo(repo_url)?;
    let owner_repo = format!("{owner}/{repo}");
    let api_base = api_base_override.unwrap_or("https://api.github.com");
    let api_url = format!("{}/repos/{}/{}/releases?per_page=30", api_base.trim_end_matches('/'), owner, repo);

    let mut req = client
        .get(&api_url)
        .header("Accept", "application/vnd.github+json")
        .header("X-GitHub-Api-Version", "2022-11-28");
    if let Some(tag) = etag {
        req = req.header("If-None-Match", tag);
    }
    let resp = req
        .send()
        .await
        .map_err(|e| format!("访问 GitHub Releases 失败：{e}"))?;
    if resp.status() == reqwest::StatusCode::NOT_MODIFIED {
        return Ok(FetchOutcome::NotModified);
    }
    if resp.status() == reqwest::StatusCode::FORBIDDEN || resp.status() == reqwest::StatusCode::TOO_MANY_REQUESTS {
        return Err("GitHub API 触发频率限制，请稍后重试或改用静态 catalog.json 链接。".into());
    }
    if !resp.status().is_success() {
        return Err(format!("GitHub Releases 返回 HTTP {}。", resp.status().as_u16()));
    }
    let new_etag = resp
        .headers()
        .get(reqwest::header::ETAG)
        .and_then(|v| v.to_str().ok())
        .map(str::to_owned);
    let body = read_bounded_bytes(resp, MAX_CATALOG_BYTES).await?;
    let gh_releases: Vec<GhRelease> =
        serde_json::from_slice(&body).map_err(|e| format!("GitHub Releases 响应解析失败：{e}"))?;

    let mut enriched = Vec::new();
    for rel in gh_releases {
        if rel.draft || !rel.assets.iter().any(|a| a.name.to_ascii_lowercase().ends_with(".ndpkg")) {
            continue;
        }
        let mut sha_map = HashMap::new();
        if let Some(bytes) = fetch_optional_sidecar(client, &rel.assets, "SHA256SUMS.txt").await {
            if let Ok(text) = String::from_utf8(bytes) {
                sha_map.extend(parse_sha256_sums(&text));
            }
        }
        if let Some(bytes) = fetch_optional_sidecar(client, &rel.assets, "release-manifest.json").await {
            if let Ok(rm) = serde_json::from_slice::<SidecarReleaseManifest>(&bytes) {
                for art in rm.artifacts {
                    if valid_digest(&art.sha256) {
                        sha_map.insert(art.file, art.sha256.to_ascii_lowercase());
                    }
                }
            }
        }
        let sidecar_manifest =
            if let Some(bytes) = fetch_optional_sidecar(client, &rel.assets, "manifest.json").await {
                serde_json::from_slice::<SidecarManifest>(&bytes).ok()
            } else {
                None
            };
        enriched.push((rel, sidecar_manifest, sha_map));
    }

    let doc = build_catalog_from_github_releases(repo_url, &owner_repo, enriched)?;
    Ok(FetchOutcome::Fresh {
        document: doc,
        etag: new_etag,
        resolved_url: repo_url.to_owned(),
    })
}

// ---------------------------------------------------------------------------
// CatalogManager: caching, evaluation, and cancellable verified downloads
// ---------------------------------------------------------------------------

pub struct CatalogManager {
    data_root: PathBuf,
    cache_path: PathBuf,
    cache: Mutex<CatalogCacheFile>,
    downloads: Mutex<HashMap<String, Arc<AtomicBool>>>,
}

impl CatalogManager {
    pub fn new(data_root: PathBuf) -> Self {
        let cache_path = data_root.join("module-packages").join("catalog-cache.json");
        let loaded = fs::read(&cache_path)
            .ok()
            .and_then(|bytes| serde_json::from_slice::<CatalogCacheFile>(&bytes).ok())
            .filter(|file| file.schema_version == 1)
            .unwrap_or_default();
        Self {
            data_root,
            cache_path,
            cache: Mutex::new(loaded),
            downloads: Mutex::new(HashMap::new()),
        }
    }

    fn persist_cache(&self) {
        if let Ok(guard) = self.cache.lock() {
            let _ = atomic_json(&self.cache_path, &*guard);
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

    pub fn cancel_download(&self, download_id: &str) -> bool {
        if let Ok(guard) = self.downloads.lock() {
            if let Some(flag) = guard.get(download_id) {
                flag.store(true, AtomicOrdering::SeqCst);
                return true;
            }
        }
        false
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

    /// Refresh official + enabled personal sources (respecting TTL & ETag unless `force == true`)
    /// and evaluate compatibility, source pinning, and host/module updates against live `Store`.
    pub async fn check_updates(
        &self,
        store: &Arc<Mutex<Store>>,
        settings: &PackageUpdateSettings,
        host_version: &str,
        force: bool,
    ) -> Result<CatalogCheckReport, String> {
        let now = now_secs();
        let ttl_secs = if settings.check_interval_hours == 0 {
            u64::MAX
        } else {
            u64::from(settings.check_interval_hours) * 3600
        };

        let mut source_defs: Vec<(String, String, bool, RemoteSourceKind, Vec<String>, bool)> =
            Vec::new();
        source_defs.push((
            OFFICIAL_SOURCE_ID.to_owned(),
            OFFICIAL_SOURCE_NAME.to_owned(),
            true,
            RemoteSourceKind::Catalog,
            Self::effective_official_urls(settings),
            settings.remote_check_enabled,
        ));
        for src in &settings.sources {
            source_defs.push((
                src.id.clone(),
                src.name.clone(),
                false,
                src.kind,
                vec![src.url.clone()],
                settings.remote_check_enabled && src.enabled,
            ));
        }

        let mut any_network_fetch = false;
        let client = if settings.remote_check_enabled {
            Some(build_http_client(HTTP_TIMEOUT_SECS)?)
        } else {
            None
        };

        for (source_id, _name, is_official, kind, urls, active) in &source_defs {
            if !*active {
                continue;
            }
            let cached = self
                .cache
                .lock()
                .ok()
                .and_then(|g| g.entries.get(source_id).cloned());
            let cache_fresh = !force
                && cached.as_ref().is_some_and(|c| {
                    c.document.is_some()
                        && c.resolved_url == urls[0]
                        && now.saturating_sub(c.fetched_at) < ttl_secs
                });
            if cache_fresh {
                continue;
            }
            let Some(http) = client.as_ref() else {
                continue;
            };
            any_network_fetch = true;
            let etag = cached
                .as_ref()
                .filter(|c| urls.contains(&c.resolved_url))
                .and_then(|c| c.etag.as_deref());

            let mut last_err = None;
            let mut fetched: Option<FetchOutcome> = None;
            for candidate_url in urls {
                let res = match kind {
                    RemoteSourceKind::Catalog => {
                        fetch_static_catalog_once(http, candidate_url, etag, *is_official).await
                    }
                    RemoteSourceKind::GithubRepo => {
                        fetch_github_repo_catalog(http, candidate_url, etag, None).await
                    }
                };
                match res {
                    Ok(outcome) => {
                        fetched = Some(outcome);
                        break;
                    }
                    Err(err) => {
                        last_err = Some(err);
                    }
                }
            }

            if let Ok(mut guard) = self.cache.lock() {
                let entry = guard.entries.entry(source_id.clone()).or_default();
                match fetched {
                    Some(FetchOutcome::NotModified) => {
                        entry.fetched_at = now;
                        entry.last_error = None;
                    }
                    Some(FetchOutcome::Fresh {
                        document,
                        etag,
                        resolved_url,
                    }) => {
                        entry.fetched_at = now;
                        entry.etag = etag;
                        entry.resolved_url = resolved_url;
                        entry.last_error = None;
                        entry.document = Some(document);
                    }
                    None => {
                        entry.last_error = last_err;
                    }
                }
            }
        }

        if any_network_fetch {
            self.persist_cache();
        }

        // Prune removed personal sources from cache
        if let Ok(mut guard) = self.cache.lock() {
            let valid_ids: std::collections::HashSet<&str> = source_defs
                .iter()
                .map(|(id, _, _, _, _, _)| id.as_str())
                .collect();
            guard.entries.retain(|k, _| valid_ids.contains(k.as_str()));
        }

        let cache_snapshot = self
            .cache
            .lock()
            .map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?
            .clone();
        let store_state = store
            .lock()
            .map_err(|_| "MODULE_STORE_UNAVAILABLE")?
            .state
            .clone();

        Ok(evaluate_catalog_report(
            &source_defs,
            &cache_snapshot,
            &store_state,
            settings,
            host_version,
            now,
            !any_network_fetch,
        ))
    }

    pub fn remove_source_cache(&self, source_id: &str) {
        if let Ok(mut guard) = self.cache.lock() {
            guard.entries.remove(source_id);
        }
        self.persist_cache();
    }

    /// Download a verified `.ndpkg` from a cached catalog entry, enforce SHA-256 + identity,
    /// and import atomically into `Store`. Never accepts arbitrary URLs from callers.
    pub async fn download_module<F>(
        &self,
        download_id: String,
        source_id: &str,
        module_id: &str,
        version: &str,
        allow_source_override: bool,
        store: &Arc<Mutex<Store>>,
        mut on_progress: F,
    ) -> Result<Receipt, String>
    where
        F: FnMut(DownloadProgressEvent),
    {
        let (ver_meta, source_name) = {
            let guard = self
                .cache
                .lock()
                .map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?;
            let entry = guard
                .entries
                .get(source_id)
                .ok_or_else(|| "未找到该插件源缓存，请先刷新插件库。".to_owned())?;
            let doc = entry
                .document
                .as_ref()
                .ok_or_else(|| "该插件源尚未成功拉取索引，请先刷新。".to_owned())?;
            let module = doc
                .modules
                .iter()
                .find(|m| m.id == module_id)
                .ok_or_else(|| format!("插件源中未找到模块 {module_id}。"))?;
            let ver = module
                .versions
                .iter()
                .find(|v| v.version == version)
                .ok_or_else(|| format!("插件源中未找到 {module_id} v{version}。"))?;
            (ver.clone(), doc.title.clone())
        };

        if ver_meta.yanked {
            return Err("该版本已被发布方撤回（yanked），不允许下载安装。".into());
        }
        if ver_meta.host_api > HOST_API {
            return Err(format!(
                "该版本需要 hostApi={}，当前宿主仅支持 hostApi<={}。",
                ver_meta.host_api, HOST_API
            ));
        }

        // Enforce Source Pinning unless user explicitly confirmed override
        {
            let guard = store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE")?;
            if let Some(existing_origin) = installed_origin_for(&guard.state, module_id) {
                if existing_origin != source_id && !allow_source_override {
                    return Err(format!(
                        "SOURCE_PINNING_CONFLICT: 模块 {module_id} 当前已从「{existing_origin}」安装，拒绝自动从「{source_name}」覆盖。如确需从此个人源安装，请明确确认。"
                    ));
                }
            }
            if let Some(existing_schema) = guard.state.data_schemas.get(module_id) {
                if *existing_schema != ver_meta.data_schema {
                    return Err(format!(
                        "数据格式不兼容：该版本需要 dataSchema={}，当前本地数据为 dataSchema={}。",
                        ver_meta.data_schema, existing_schema
                    ));
                }
            }
        }

        let cancel_flag = Arc::new(AtomicBool::new(false));
        {
            let mut active = self
                .downloads
                .lock()
                .map_err(|_| "CATALOG_DOWNLOAD_LOCK_UNAVAILABLE")?;
            active.insert(download_id.clone(), cancel_flag.clone());
        }

        let staging_dir = self.data_root.join("module-packages").join("staging");
        fs::create_dir_all(&staging_dir).map_err(|e| format!("创建临时下载目录失败：{e}"))?;
        let staging_file = staging_dir.join(format!("dl-{}.ndpkg", uuid::Uuid::new_v4()));

        let download_result = stream_verified_file(
            &ver_meta.download_url,
            &staging_file,
            MAX_ZIP,
            Some(ver_meta.bytes),
            ver_meta.sha256.as_deref(),
            &cancel_flag,
            &download_id,
            "module",
            module_id,
            version,
            &mut on_progress,
        )
        .await;

        if let Ok(mut active) = self.downloads.lock() {
            active.remove(&download_id);
        }

        let digest = match download_result {
            Ok((digest, _bytes)) => digest,
            Err(err) => {
                let _ = fs::remove_file(&staging_file);
                let phase = if cancel_flag.load(AtomicOrdering::SeqCst) {
                    "cancelled"
                } else {
                    "failed"
                };
                on_progress(DownloadProgressEvent {
                    download_id: download_id.clone(),
                    target_kind: "module".into(),
                    target_id: module_id.to_owned(),
                    version: version.to_owned(),
                    downloaded_bytes: 0,
                    total_bytes: Some(ver_meta.bytes),
                    phase: phase.into(),
                });
                return Err(err);
            }
        };

        on_progress(DownloadProgressEvent {
            download_id: download_id.clone(),
            target_kind: "module".into(),
            target_id: module_id.to_owned(),
            version: version.to_owned(),
            downloaded_bytes: ver_meta.bytes,
            total_bytes: Some(ver_meta.bytes),
            phase: "installing".into(),
        });

        let store_clone = store.clone();
        let mod_id_owned = module_id.to_owned();
        let ver_owned = version.to_owned();
        let src_owned = source_id.to_owned();
        let staging_for_import = staging_file.clone();
        let import_res = tauri::async_runtime::spawn_blocking(move || {
            let mut guard = store_clone
                .lock()
                .map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())?;
            guard.import_package_with_origin(
                &staging_for_import,
                "imported",
                Some(&digest),
                Some((&mod_id_owned, &ver_owned)),
                Some(src_owned),
            )
        })
        .await
        .map_err(|e| e.to_string())?;

        let _ = fs::remove_file(&staging_file);

        let receipt = import_res?;
        if receipt.status == "rejected" {
            on_progress(DownloadProgressEvent {
                download_id: download_id.clone(),
                target_kind: "module".into(),
                target_id: module_id.to_owned(),
                version: version.to_owned(),
                downloaded_bytes: ver_meta.bytes,
                total_bytes: Some(ver_meta.bytes),
                phase: "failed".into(),
            });
            return Err(receipt
                .error
                .unwrap_or_else(|| "包体校验未通过，已保留原件供检查。".into()));
        }

        on_progress(DownloadProgressEvent {
            download_id,
            target_kind: "module".into(),
            target_id: module_id.to_owned(),
            version: version.to_owned(),
            downloaded_bytes: ver_meta.bytes,
            total_bytes: Some(ver_meta.bytes),
            phase: "done".into(),
        });
        Ok(receipt)
    }

    /// Download a verified official MokuDesk app installer or portable zip into `<data_root>/updates/`.
    /// Never executes the installer automatically; returns the verified path for user inspection.
    pub async fn download_app_asset<F>(
        &self,
        download_id: String,
        version: &str,
        asset_kind: &str,
        mut on_progress: F,
    ) -> Result<AppAssetDownloadResult, String>
    where
        F: FnMut(DownloadProgressEvent),
    {
        let asset = {
            let guard = self
                .cache
                .lock()
                .map_err(|_| "CATALOG_CACHE_LOCK_UNAVAILABLE")?;
            let entry = guard
                .entries
                .get(OFFICIAL_SOURCE_ID)
                .ok_or_else(|| "官方插件库缓存为空，请先检查更新。".to_owned())?;
            let app = entry
                .document
                .as_ref()
                .and_then(|d| d.app.as_ref())
                .ok_or_else(|| "官方索引中未包含宿主版本信息。".to_owned())?;
            if app.latest != version {
                return Err(format!(
                    "官方最新宿主版本已更新为 v{}，请先刷新后再下载。",
                    app.latest
                ));
            }
            app.assets
                .iter()
                .find(|a| a.kind == asset_kind && a.target == CURRENT_TARGET)
                .cloned()
                .ok_or_else(|| format!("未找到宿主 v{version} 的 {asset_kind} 附件。"))?
        };

        if asset.file_name.contains(['/', '\\', ':']) || asset.file_name.is_empty() {
            return Err("宿主附件文件名不安全。".into());
        }

        let updates_dir = self.app_updates_dir();
        fs::create_dir_all(&updates_dir).map_err(|e| format!("创建更新下载目录失败：{e}"))?;
        let final_path = updates_dir.join(&asset.file_name);
        let part_path = updates_dir.join(format!(".{}-{}.part", asset.file_name, uuid::Uuid::new_v4()));

        // Reuse already-downloaded file if byte-for-byte SHA-256 matches!
        if final_path.is_file() {
            if let Ok(existing_sha) = super::store::sha256_file(&final_path) {
                if existing_sha == asset.sha256 {
                    on_progress(DownloadProgressEvent {
                        download_id,
                        target_kind: "app".into(),
                        target_id: "mokudesk".into(),
                        version: version.to_owned(),
                        downloaded_bytes: asset.bytes,
                        total_bytes: Some(asset.bytes),
                        phase: "done".into(),
                    });
                    return Ok(AppAssetDownloadResult {
                        version: version.to_owned(),
                        kind: asset.kind,
                        file_name: asset.file_name,
                        file_path: final_path.to_string_lossy().into_owned(),
                        bytes: asset.bytes,
                        sha256: asset.sha256,
                    });
                }
            }
        }

        let cancel_flag = Arc::new(AtomicBool::new(false));
        {
            let mut active = self
                .downloads
                .lock()
                .map_err(|_| "CATALOG_DOWNLOAD_LOCK_UNAVAILABLE")?;
            active.insert(download_id.clone(), cancel_flag.clone());
        }

        let result = stream_verified_file(
            &asset.url,
            &part_path,
            MAX_APP_ASSET_BYTES,
            Some(asset.bytes),
            Some(&asset.sha256),
            &cancel_flag,
            &download_id,
            "app",
            "mokudesk",
            version,
            &mut on_progress,
        )
        .await;

        if let Ok(mut active) = self.downloads.lock() {
            active.remove(&download_id);
        }

        let (digest, written) = match result {
            Ok(ok) => ok,
            Err(err) => {
                let _ = fs::remove_file(&part_path);
                let phase = if cancel_flag.load(AtomicOrdering::SeqCst) {
                    "cancelled"
                } else {
                    "failed"
                };
                on_progress(DownloadProgressEvent {
                    download_id,
                    target_kind: "app".into(),
                    target_id: "mokudesk".into(),
                    version: version.to_owned(),
                    downloaded_bytes: 0,
                    total_bytes: Some(asset.bytes),
                    phase: phase.into(),
                });
                return Err(err);
            }
        };

        if final_path.exists() {
            let _ = fs::remove_file(&final_path);
        }
        fs::rename(&part_path, &final_path).map_err(|e| {
            let _ = fs::remove_file(&part_path);
            format!("保存宿主更新包失败：{e}")
        })?;

        on_progress(DownloadProgressEvent {
            download_id,
            target_kind: "app".into(),
            target_id: "mokudesk".into(),
            version: version.to_owned(),
            downloaded_bytes: written,
            total_bytes: Some(asset.bytes),
            phase: "done".into(),
        });

        Ok(AppAssetDownloadResult {
            version: version.to_owned(),
            kind: asset.kind,
            file_name: asset.file_name,
            file_path: final_path.to_string_lossy().into_owned(),
            bytes: written,
            sha256: digest,
        })
    }

    pub fn app_updates_dir(&self) -> PathBuf {
        self.data_root.join("updates")
    }

    /// Ensure a path requested for Explorer reveal is an actual ordinary file inside `<data_root>/updates/`.
    pub fn verify_revealable_app_asset(&self, raw_path: &str) -> Result<PathBuf, String> {
        let updates_dir = self
            .app_updates_dir()
            .canonicalize()
            .map_err(|_| "尚未下载宿主更新包。".to_owned())?;
        let candidate = Path::new(raw_path);
        let meta = fs::symlink_metadata(candidate)
            .map_err(|_| "指定的宿主更新文件不存在。".to_owned())?;
        if !meta.is_file() || is_link(&meta) {
            return Err("只能定位宿主下载的常规更新文件。".into());
        }
        let resolved = candidate
            .canonicalize()
            .map_err(|_| "无法解析更新文件路径。".to_owned())?;
        if !resolved.starts_with(&updates_dir) {
            return Err("拒绝打开更新目录之外的文件路径。".into());
        }
        Ok(resolved)
    }
}

#[allow(clippy::too_many_arguments)]
async fn stream_verified_file<F>(
    url: &str,
    dest_path: &Path,
    hard_max_bytes: u64,
    expected_bytes: Option<u64>,
    expected_sha256: Option<&str>,
    cancel_flag: &AtomicBool,
    download_id: &str,
    target_kind: &str,
    target_id: &str,
    version: &str,
    on_progress: &mut F,
) -> Result<(String, u64), String>
where
    F: FnMut(DownloadProgressEvent),
{
    let norm = normalize_remote_url(url)?;
    let client = build_http_client(DOWNLOAD_TIMEOUT_SECS)?;
    let resp = client
        .get(&norm)
        .send()
        .await
        .map_err(|e| format!("下载连接失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("下载失败：服务器返回 HTTP {}。", resp.status().as_u16()));
    }
    let total = expected_bytes.or_else(|| resp.content_length());
    if let Some(len) = total {
        if len > hard_max_bytes {
            return Err(format!("文件体积超过安全上限（{} 字节）。", hard_max_bytes));
        }
    }

    let mut file = File::create(dest_path).map_err(|e| format!("创建临时文件失败：{e}"))?;
    let mut hasher = Sha256::new();
    let mut downloaded: u64 = 0;
    let mut last_emit = std::time::Instant::now();
    on_progress(DownloadProgressEvent {
        download_id: download_id.to_owned(),
        target_kind: target_kind.to_owned(),
        target_id: target_id.to_owned(),
        version: version.to_owned(),
        downloaded_bytes: 0,
        total_bytes: total,
        phase: "downloading".into(),
    });

    let mut stream = resp.bytes_stream();
    while let Some(chunk) = stream.next().await {
        if cancel_flag.load(AtomicOrdering::SeqCst) {
            return Err("下载已取消。".into());
        }
        let bytes = chunk.map_err(|e| format!("下载流中断：{e}"))?;
        downloaded = downloaded.saturating_add(bytes.len() as u64);
        if downloaded > hard_max_bytes {
            return Err(format!("下载文件超过大小上限（{} 字节）。", hard_max_bytes));
        }
        if let Some(exp) = expected_bytes {
            if downloaded > exp {
                return Err("下载文件体积大于索引声明，已中止。".into());
            }
        }
        file.write_all(&bytes)
            .map_err(|e| format!("写入下载文件失败：{e}"))?;
        hasher.update(&bytes);
        if last_emit.elapsed() >= Duration::from_millis(120) {
            last_emit = std::time::Instant::now();
            on_progress(DownloadProgressEvent {
                download_id: download_id.to_owned(),
                target_kind: target_kind.to_owned(),
                target_id: target_id.to_owned(),
                version: version.to_owned(),
                downloaded_bytes: downloaded,
                total_bytes: total,
                phase: "downloading".into(),
            });
        }
    }
    file.sync_all().map_err(|e| format!("落盘失败：{e}"))?;
    drop(file);

    if cancel_flag.load(AtomicOrdering::SeqCst) {
        return Err("下载已取消。".into());
    }

    on_progress(DownloadProgressEvent {
        download_id: download_id.to_owned(),
        target_kind: target_kind.to_owned(),
        target_id: target_id.to_owned(),
        version: version.to_owned(),
        downloaded_bytes: downloaded,
        total_bytes: total,
        phase: "verifying".into(),
    });

    if let Some(exp) = expected_bytes {
        if downloaded != exp {
            return Err(format!(
                "文件字节数不匹配：预期 {exp} 字节，实际下载 {downloaded} 字节。"
            ));
        }
    }
    let actual_sha = format!("{:x}", hasher.finalize());
    if let Some(exp_sha) = expected_sha256 {
        if actual_sha != exp_sha {
            return Err(format!(
                "PACKAGE_DIGEST_MISMATCH: SHA-256 校验失败（预期 {}…，实际 {}…），已丢弃该文件。",
                &exp_sha[..exp_sha.len().min(12)],
                &actual_sha[..actual_sha.len().min(12)]
            ));
        }
    }

    Ok((actual_sha, downloaded))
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
    source_defs: &[(String, String, bool, RemoteSourceKind, Vec<String>, bool)],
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
        let cached = cache.entries.get(source_id);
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
                    let installed = installed_list
                        .iter()
                        .any(|i| i.manifest.version == ver.version);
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::settings::RemotePluginSource;
    use std::sync::atomic::AtomicUsize;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;

    fn make_ndpkg_bytes(id: &str, label: &str, version: &str, schema: u32) -> (Vec<u8>, String) {
        let mut cursor = std::io::Cursor::new(Vec::new());
        {
            let mut zip = zip::ZipWriter::new(&mut cursor);
            let manifest = serde_json::json!({
                "schemaVersion": 1,
                "id": id,
                "label": label,
                "version": version,
                "hostApi": 1,
                "target": "windows-x64",
                "frontend": "frontend/index.html",
                "worker": null,
                "methods": [],
                "dataSchema": schema,
                "source": { "commit": null, "dirty": false }
            });
            let options = zip::write::SimpleFileOptions::default();
            zip.start_file("manifest.json", options).unwrap();
            zip.write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
                .unwrap();
            zip.start_file("frontend/index.html", options).unwrap();
            zip.write_all(b"<html>ok</html>").unwrap();
            zip.finish().unwrap();
        }
        let bytes = cursor.into_inner();
        let mut hasher = Sha256::new();
        hasher.update(&bytes);
        let sha = format!("{:x}", hasher.finalize());
        (bytes, sha)
    }

    #[test]
    fn semver_ordering_puts_stable_above_prerelease() {
        let s1 = Semver::parse("1.6.0").unwrap();
        let s2 = Semver::parse("1.6.0-beta.1").unwrap();
        let s3 = Semver::parse("1.5.9").unwrap();
        assert!(s1 > s2);
        assert!(s2 > s3);
    }

    #[test]
    fn github_releases_adapter_parses_ndpkg_and_sha256sums() {
        let sha = "a".repeat(64);
        let rel = GhRelease {
            tag_name: "modules/demo-tool/v0.2.0".into(),
            draft: false,
            prerelease: false,
            published_at: Some("2026-12-15T05:00:00Z".into()),
            created_at: None,
            html_url: Some("https://github.com/alice/demo/releases/tag/modules/demo-tool/v0.2.0".into()),
            body: Some("Initial release".into()),
            assets: vec![GhAsset {
                name: "demo-tool-0.2.0.ndpkg".into(),
                size: 4096,
                browser_download_url: "https://github.com/alice/demo/releases/download/v0.2.0/demo-tool-0.2.0.ndpkg".into(),
            }],
        };
        let mut sums = HashMap::new();
        sums.insert("demo-tool-0.2.0.ndpkg".into(), sha.clone());
        let doc = build_catalog_from_github_releases(
            "https://github.com/alice/demo",
            "alice/demo",
            vec![(rel, None, sums)],
        )
        .unwrap();
        assert_eq!(doc.modules.len(), 1);
        assert_eq!(doc.modules[0].id, "demo-tool");
        assert_eq!(doc.modules[0].versions[0].version, "0.2.0");
        assert_eq!(doc.modules[0].versions[0].sha256.as_deref(), Some(sha.as_str()));
    }

    #[test]
    fn catalog_fetch_etag_download_verify_and_source_pinning_work_end_to_end() {
        tauri::async_runtime::block_on(async {
        let root = std::env::temp_dir().join(format!("opendesk-catalog-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&root).unwrap();
        let store = Arc::new(Mutex::new(
            Store::new(root.clone(), &root.join("no-bundled")).unwrap(),
        ));
        let (pkg_100, sha_100) = make_ndpkg_bytes("alpha", "Alpha", "1.0.0", 1);
        let (pkg_110, sha_110) = make_ndpkg_bytes("alpha", "Alpha", "1.1.0", 1);
        let (pkg_spoof, sha_spoof) = make_ndpkg_bytes("evil", "Evil", "9.9.9", 1);
        let (pkg_personal, sha_personal) = make_ndpkg_bytes("alpha", "Alpha Fork", "2.0.0", 1);

        let hits = Arc::new(AtomicUsize::new(0));
        let mut routes: HashMap<String, (Vec<u8>, &'static str, Option<String>)> = HashMap::new();
        // Placeholder first, we'll fill base URL after bind? We bind first by constructing listener directly.
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let port = listener.local_addr().unwrap().port();
        drop(listener);
        // Spawn via helper with known routes after bind using two-step route swap:
        let (base_url, server_handle) = {
            // Use Arc<Mutex<routes>> so we can populate exact URLs with actual bound port
            let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            let base = format!("http://127.0.0.1:{}", addr.port());
            let official_doc = serde_json::json!({
                "schemaVersion": 1,
                "catalogId": "mokudesk-official",
                "title": "Official Test",
                "generatedAt": 1797312000,
                "app": {
                    "latest": "9.9.0",
                    "publishedAt": 1797312000,
                    "releaseUrl": format!("{base}/releases/v9.9.0"),
                    "changelog": "Big release",
                    "assets": [
                        {
                            "kind": "setup",
                            "target": "windows-x64",
                            "fileName": "MokuDesk_9.9.0_x64-setup.exe",
                            "url": format!("{base}/setup.exe"),
                            "bytes": 5,
                            "sha256": format!("{:x}", Sha256::digest(b"hello"))
                        }
                    ]
                },
                "modules": [
                    {
                        "id": "alpha",
                        "label": "Alpha",
                        "versions": [
                            {
                                "version": "1.1.0",
                                "channel": "stable",
                                "publishedAt": 1797312000,
                                "hostApi": 1,
                                "dataSchema": 1,
                                "target": "windows-x64",
                                "fileName": "alpha-1.1.0.ndpkg",
                                "downloadUrl": format!("{base}/alpha-1.1.0.ndpkg"),
                                "bytes": pkg_110.len(),
                                "sha256": sha_110
                            },
                            {
                                "version": "1.0.0",
                                "channel": "stable",
                                "publishedAt": 1797311000,
                                "hostApi": 1,
                                "dataSchema": 1,
                                "target": "windows-x64",
                                "fileName": "alpha-1.0.0.ndpkg",
                                "downloadUrl": format!("{base}/alpha-1.0.0.ndpkg"),
                                "bytes": pkg_100.len(),
                                "sha256": sha_100
                            }
                        ]
                    },
                    {
                        "id": "spoofed",
                        "label": "Spoofed",
                        "versions": [
                            {
                                "version": "1.0.0",
                                "channel": "stable",
                                "publishedAt": 1797312000,
                                "hostApi": 1,
                                "dataSchema": 1,
                                "target": "windows-x64",
                                "fileName": "spoofed-1.0.0.ndpkg",
                                "downloadUrl": format!("{base}/spoof.ndpkg"),
                                "bytes": pkg_spoof.len(),
                                "sha256": sha_spoof
                            }
                        ]
                    }
                ]
            });
            let personal_doc = serde_json::json!({
                "schemaVersion": 1,
                "catalogId": "alice-personal",
                "title": "Alice Personal",
                "generatedAt": 1797312000,
                "modules": [
                    {
                        "id": "alpha",
                        "label": "Alpha Fork",
                        "versions": [
                            {
                                "version": "2.0.0",
                                "channel": "stable",
                                "publishedAt": 1797313000,
                                "hostApi": 1,
                                "dataSchema": 1,
                                "target": "windows-x64",
                                "fileName": "alpha-2.0.0.ndpkg",
                                "downloadUrl": format!("{base}/alpha-2.0.0.ndpkg"),
                                "bytes": pkg_personal.len(),
                                "sha256": sha_personal
                            }
                        ]
                    }
                ]
            });
            routes.insert("/official.json".into(), (serde_json::to_vec(&official_doc).unwrap(), "application/json", Some("\"etag-v1\"".into())));
            routes.insert("/personal.json".into(), (serde_json::to_vec(&personal_doc).unwrap(), "application/json", Some("\"etag-p1\"".into())));
            routes.insert("/alpha-1.0.0.ndpkg".into(), (pkg_100.clone(), "application/octet-stream", None));
            routes.insert("/alpha-1.1.0.ndpkg".into(), (pkg_110.clone(), "application/octet-stream", None));
            routes.insert("/alpha-2.0.0.ndpkg".into(), (pkg_personal.clone(), "application/octet-stream", None));
            routes.insert("/spoof.ndpkg".into(), (pkg_spoof.clone(), "application/octet-stream", None));
            routes.insert("/setup.exe".into(), (b"hello".to_vec(), "application/octet-stream", None));
            let _ = port;
            let routes = Arc::new(routes);
            let hits = hits.clone();
            let handle = tokio::spawn(async move {
                loop {
                    let Ok((mut sock, _)) = listener.accept().await else { break };
                    let routes = routes.clone();
                    let hits = hits.clone();
                    tokio::spawn(async move {
                        let mut buf = vec![0u8; 8192];
                        let n = sock.read(&mut buf).await.unwrap_or(0);
                        let req = String::from_utf8_lossy(&buf[..n]);
                        let path = req.lines().next().and_then(|l| l.split_whitespace().nth(1)).unwrap_or("/");
                        let inm = req.lines().find_map(|l| {
                            let (k, v) = l.split_once(':')?;
                            k.eq_ignore_ascii_case("if-none-match").then(|| v.trim().to_owned())
                        });
                        hits.fetch_add(1, AtomicOrdering::SeqCst);
                        if let Some((body, ct, etag)) = routes.get(path) {
                            if let (Some(r), Some(s)) = (inm, etag) {
                                if r == *s {
                                    let _ = sock.write_all(format!("HTTP/1.1 304 Not Modified\r\nETag: {s}\r\nConnection: close\r\n\r\n").as_bytes()).await;
                                    return;
                                }
                            }
                            let etag_h = etag.as_ref().map(|t| format!("ETag: {t}\r\n")).unwrap_or_default();
                            let _ = sock.write_all(format!("HTTP/1.1 200 OK\r\nContent-Type: {ct}\r\nContent-Length: {}\r\n{etag_h}Connection: close\r\n\r\n", body.len()).as_bytes()).await;
                            let _ = sock.write_all(body).await;
                        } else {
                            let _ = sock.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await;
                        }
                    });
                }
            });
            (base, handle)
        };

        let mgr = CatalogManager::new(root.clone());
        let mut settings = PackageUpdateSettings::default();
        settings.official_catalog_url = Some(format!("{base_url}/official.json"));
        settings.sources.push(RemotePluginSource {
            id: "alice".into(),
            name: "Alice".into(),
            kind: RemoteSourceKind::Catalog,
            url: format!("{base_url}/personal.json"),
            enabled: true,
        });

        // 1. Initial check fetches both catalogs & reports app update 1.6.0 -> 9.9.0
        let rep1 = mgr.check_updates(&store, &settings, "1.6.0", false).await.unwrap();
        assert!(!rep1.from_cache);
        assert!(rep1.app_update.as_ref().unwrap().has_update);
        assert_eq!(rep1.sources.len(), 2);
        let hits_after_first = hits.load(AtomicOrdering::SeqCst);
        assert_eq!(hits_after_first, 2);

        // 2. Non-forced check within TTL serves purely from cache (0 HTTP requests)
        let rep_cached = mgr.check_updates(&store, &settings, "1.6.0", false).await.unwrap();
        assert!(rep_cached.from_cache);
        assert_eq!(hits.load(AtomicOrdering::SeqCst), hits_after_first);

        // 3. Forced check sends ETag and receives 304 Not Modified while keeping full catalog
        let rep_forced = mgr.check_updates(&store, &settings, "1.6.0", true).await.unwrap();
        assert_eq!(rep_forced.sources[0].modules.len(), 2);

        // 4. Download & install official alpha 1.0.0 -> verifies SHA-256 + binds origin_source_id="official"
        let receipt = mgr
            .download_module("dl-1".into(), OFFICIAL_SOURCE_ID, "alpha", "1.0.0", false, &store, |_| {})
            .await
            .unwrap();
        assert_eq!(receipt.status, "installed");

        // 5. Re-evaluate: official alpha 1.1.0 is an update; personal alpha 2.0.0 is flagged as source_conflict!
        let rep2 = mgr.check_updates(&store, &settings, "1.6.0", false).await.unwrap();
        assert_eq!(rep2.available_updates.len(), 1);
        assert_eq!(rep2.available_updates[0].source_id, OFFICIAL_SOURCE_ID);
        assert_eq!(rep2.available_updates[0].latest_version, "1.1.0");
        let personal_alpha = &rep2.sources[1].modules[0];
        assert!(personal_alpha.source_conflict);
        assert_eq!(personal_alpha.status, "source_conflict");

        // 6. Attempting to download personal alpha without explicit override is rejected!
        assert!(mgr
            .download_module("dl-conflict".into(), "alice", "alpha", "2.0.0", false, &store, |_| {})
            .await
            .unwrap_err()
            .contains("SOURCE_PINNING_CONFLICT"));

        // 7. Spoofed archive (catalog claims spoofed@1.0.0, zip manifest says evil@9.9.9) is rejected!
        let spoof_err = mgr
            .download_module("dl-spoof".into(), OFFICIAL_SOURCE_ID, "spoofed", "1.0.0", false, &store, |_| {})
            .await
            .unwrap_err();
        assert!(spoof_err.contains("PACKAGE_IDENTITY_MISMATCH"));

        // 8. Official app setup installer downloads & verifies SHA-256 cleanly
        let app_dl = mgr
            .download_app_asset("dl-app".into(), "9.9.0", "setup", |_| {})
            .await
            .unwrap();
        assert_eq!(app_dl.bytes, 5);
        assert!(mgr.verify_revealable_app_asset(&app_dl.file_path).is_ok());
        assert!(mgr.verify_revealable_app_asset(&root.join("outside.txt").to_string_lossy()).is_err());

        server_handle.abort();
        let _ = fs::remove_dir_all(root);
        });
    }
}
