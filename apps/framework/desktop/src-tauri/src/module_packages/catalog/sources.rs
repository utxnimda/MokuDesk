//! Bounded reads and conversion of static catalogs and GitHub Releases into validated documents.
use super::{
    document::{default_target, default_u32_one},
    now_secs, validate_catalog_document, CatalogDocument, CatalogModuleEntry, CatalogModuleVersion,
    Semver, CURRENT_TARGET,
};
use crate::{
    module_packages::store::{valid_digest, valid_id, valid_version, MAX_ZIP},
    settings::normalize_remote_url,
};
use futures_util::StreamExt;
use serde::Deserialize;
use std::{collections::{BTreeMap, HashMap}, time::Duration};

const MAX_CATALOG_BYTES: usize = 4 * 1024 * 1024; // 4 MiB
const MAX_SIDECAR_BYTES: usize = 512 * 1024; // 512 KiB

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
        if valid_id(candidate_id) && valid_version(candidate_ver) {
            return Some((candidate_id.to_owned(), candidate_ver.to_owned()));
        }
    }
    None
}

fn parse_module_tag(tag: &str) -> Option<(String, String)> {
    let rest = tag.strip_prefix("modules/")?;
    let (id, v_part) = rest.split_once("/v")?;
    if valid_id(id) && valid_version(v_part) {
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
        if rel.tag_name.starts_with("modules/") && tag_identity.is_none() { continue; }
        if sidecar_manifest.as_ref().is_some_and(|m| !valid_id(&m.id) || !valid_version(&m.version)) {
            continue;
        }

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
                .filter(|m| valid_id(&m.id) && valid_version(&m.version))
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
            let channel = if rel.prerelease {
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

pub(super) enum FetchOutcome {
    NotModified,
    Fresh {
        document: CatalogDocument,
        etag: Option<String>,
        resolved_url: String,
    },
}

pub(super) async fn fetch_static_catalog_once(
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
    #[cfg(test)]
    super::tests::rounds::note_valid_document();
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

pub(super) async fn fetch_github_repo_catalog(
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stage_b_catalog_uses_installable_numeric_versions_for_both_channels() {
        let fixture: serde_json::Value = serde_json::from_str(include_str!(
            "../../../../../../../tests/fixtures/package-contract.json"
        )).unwrap();
        for case in fixture["versions"].as_array().unwrap() {
            let version = case["version"].as_str().unwrap();
            let valid = case["accepted"].as_bool().unwrap();
            let doc: CatalogDocument = serde_json::from_value(serde_json::json!({
                "schemaVersion":1,"catalogId":"test","title":"Test",
                "modules":[{"id":"demo","label":"Demo","versions":[{
                    "version":version, "channel":case["channel"], "bytes":4,
                    "fileName":format!("demo-{version}.ndpkg"), "downloadUrl":"https://example.invalid/a.ndpkg"
                }]}]
            })).unwrap();
            assert_eq!(validate_catalog_document(&doc, false).is_ok(), valid, "{version}");
            assert_eq!(parse_module_tag(&format!("modules/demo/v{version}")).is_some(), valid);
            assert_eq!(parse_ndpkg_filename(&format!("demo-{version}.ndpkg")).is_some(), valid);
        }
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
}
