//! Wire format and validation shared by cached entries and every catalog source.
use super::{CURRENT_TARGET, MAX_APP_ASSET_BYTES};
use crate::{
    module_packages::store::{valid_digest, valid_id, valid_version, MAX_ZIP},
    settings::normalize_remote_url,
};
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;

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
pub(super) fn default_u32_one() -> u32 {
    1
}
pub(super) fn default_target() -> String {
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
            if !valid_version(&ver.version) {
                return Err(format!("模块 {} 版本 {} 不可安装，请使用三段数字并通过 beta 渠道标识预发布。", module.id, ver.version));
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

#[cfg(test)]
mod tests {
    use super::Semver;

    #[test]
    fn semver_ordering_puts_stable_above_prerelease() {
        let s1 = Semver::parse("1.6.0").unwrap();
        let s2 = Semver::parse("1.6.0-beta.1").unwrap();
        let s3 = Semver::parse("1.5.9").unwrap();
        assert!(s1 > s2);
        assert!(s2 > s3);
    }
}
