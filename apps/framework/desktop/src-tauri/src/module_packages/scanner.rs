//! Local read-only directory scanner for uninstalled newer .ndpkg packages and switchable versions.
//! Never downloads anything from the network, never mutates selections, and binds each scanned
//! candidate to an authoritative path + SHA-256 digest before installation.

use super::store::{is_link, sha256_file, Installed, Manifest, Store, MAX_ZIP};
use serde::Serialize;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    fs::{self, File},
    io::Read,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_SCAN_DIRS: usize = 512;
const MAX_SCAN_FILES: usize = 256;
const MAX_MANIFEST_BYTES: u64 = 65536;
const SKIPPED_CHILD_DIRS: &[&str] = &[
    "node_modules",
    ".git",
    "target",
    ".cache",
    ".venv",
    ".venvs",
    "__pycache__",
    "module-build",
    "module-fixtures",
    "_internal",
    "bundled-modules",
];

pub fn semver_key(version: &str) -> Option<(u64, u64, u64)> {
    if !super::store::valid_version(version) { return None; }
    let mut parts = version.split('.');
    let major = parts.next()?.parse::<u64>().ok()?;
    let minor = parts.next()?.parse::<u64>().ok()?;
    let patch = parts.next()?.parse::<u64>().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Some((major, minor, patch))
}

#[derive(Clone, Debug)]
pub struct ScannedCandidate {
    pub candidate_id: String,
    pub path: PathBuf,
    pub digest: String,
    pub module_id: String,
    pub label: String,
    pub version: String,
    pub current_selected_version: Option<String>,
    pub highest_installed_version: Option<String>,
    pub kind: String, // "update" | "new"
    pub file_name: String,
    pub directory: String,
    pub file_size: u64,
    pub compatible: bool,
    pub error: Option<String>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct InstallCandidateView {
    pub candidate_id: String,
    pub module_id: String,
    pub label: String,
    pub version: String,
    pub current_selected_version: Option<String>,
    pub highest_installed_version: Option<String>,
    pub kind: String,
    pub file_name: String,
    pub directory: String,
    pub digest: String,
    pub file_size: u64,
    pub compatible: bool,
    pub error: Option<String>,
}

impl From<&ScannedCandidate> for InstallCandidateView {
    fn from(item: &ScannedCandidate) -> Self {
        Self {
            candidate_id: item.candidate_id.clone(),
            module_id: item.module_id.clone(),
            label: item.label.clone(),
            version: item.version.clone(),
            current_selected_version: item.current_selected_version.clone(),
            highest_installed_version: item.highest_installed_version.clone(),
            kind: item.kind.clone(),
            file_name: item.file_name.clone(),
            directory: item.directory.clone(),
            digest: item.digest.clone(),
            file_size: item.file_size,
            compatible: item.compatible,
            error: item.error.clone(),
        }
    }
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScanDirectoryStatus {
    pub path: String,
    pub source: String,
    pub exists: bool,
    pub removable: bool,
    pub package_files: usize,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SwitchVersionOption {
    pub version: String,
    pub digest: String,
    pub source: String,
    pub compatible: bool,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SwitchCandidateView {
    pub module_id: String,
    pub label: String,
    pub enabled: bool,
    pub recommended: bool,
    pub current_version: Option<String>,
    pub current_digest: Option<String>,
    pub latest_version: String,
    pub latest_digest: String,
    pub available_versions: Vec<SwitchVersionOption>,
}

#[derive(Clone, Debug, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ScanReport {
    pub scanned_at: u64,
    pub directories: Vec<ScanDirectoryStatus>,
    pub install_candidates: Vec<InstallCandidateView>,
    pub switch_candidates: Vec<SwitchCandidateView>,
}

fn dir_dedup_key(path: &Path) -> String {
    let target = path.canonicalize().unwrap_or_else(|_| path.to_path_buf());
    let text = target.to_string_lossy();
    #[cfg(windows)]
    {
        text.replace('/', "\\").to_ascii_lowercase()
    }
    #[cfg(not(windows))]
    {
        text.into_owned()
    }
}

/// Quickly read and validate only `manifest.json` from a local `.ndpkg` archive.
fn peek_manifest(path: &Path) -> Result<(Manifest, u64), String> {
    let metadata = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
    if !metadata.is_file() || is_link(&metadata) {
        return Err("PACKAGE_SOURCE_INVALID".into());
    }
    let file_size = metadata.len();
    if file_size == 0 || file_size > MAX_ZIP {
        return Err("PACKAGE_TOO_LARGE".into());
    }
    let file = File::open(path).map_err(|e| e.to_string())?;
    let mut archive = zip::ZipArchive::new(file).map_err(|e| format!("PACKAGE_ZIP_INVALID: {e}"))?;
    let mut entry = archive
        .by_name("manifest.json")
        .map_err(|_| "PACKAGE_MANIFEST_MISSING".to_owned())?;
    if entry.is_dir() || entry.size() > MAX_MANIFEST_BYTES {
        return Err("PACKAGE_MANIFEST_TOO_LARGE".into());
    }
    let mut bytes = Vec::with_capacity(entry.size().min(MAX_MANIFEST_BYTES) as usize);
    entry
        .by_ref()
        .take(MAX_MANIFEST_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > MAX_MANIFEST_BYTES {
        return Err("PACKAGE_MANIFEST_TOO_LARGE".into());
    }
    let manifest: Manifest =
        serde_json::from_slice(&bytes).map_err(|e| format!("PACKAGE_MANIFEST_INVALID: {e}"))?;
    manifest.validate()?;
    Ok((manifest, file_size))
}

fn collect_ndpkg_files(
    root: &Path,
    max_depth: usize,
    remaining_dirs: &mut usize,
    remaining_files: &mut usize,
    out: &mut Vec<PathBuf>,
) {
    let mut stack: Vec<(PathBuf, usize)> = vec![(root.to_path_buf(), 0)];
    while let Some((dir, depth)) = stack.pop() {
        if *remaining_dirs == 0 || *remaining_files == 0 {
            break;
        }
        *remaining_dirs -= 1;
        let Ok(entries) = fs::read_dir(&dir) else {
            continue;
        };
        let mut children: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
        children.sort();
        for child in children {
            if *remaining_files == 0 {
                break;
            }
            let Ok(meta) = fs::symlink_metadata(&child) else {
                continue;
            };
            if is_link(&meta) {
                continue;
            }
            if meta.is_dir() {
                if depth < max_depth {
                    let name = child
                        .file_name()
                        .map(|n| n.to_string_lossy().to_ascii_lowercase())
                        .unwrap_or_default();
                    if !SKIPPED_CHILD_DIRS.contains(&name.as_str()) {
                        stack.push((child, depth + 1));
                    }
                }
            } else if meta.is_file() {
                let is_ndpkg = child
                    .extension()
                    .and_then(|ext| ext.to_str())
                    .is_some_and(|ext| ext.eq_ignore_ascii_case("ndpkg"));
                if is_ndpkg {
                    *remaining_files -= 1;
                    out.push(child);
                }
            }
        }
    }
}

pub fn build_switch_candidates(store: &Store) -> Vec<SwitchCandidateView> {
    let mut grouped: BTreeMap<String, Vec<&Installed>> = BTreeMap::new();
    for installed in &store.state.versions {
        grouped
            .entry(installed.manifest.id.clone())
            .or_default()
            .push(installed);
    }
    let mut candidates = Vec::new();
    for (module_id, mut versions) in grouped {
        versions.sort_by(|a, b| {
            semver_key(&b.manifest.version)
                .cmp(&semver_key(&a.manifest.version))
                .then_with(|| b.digest.cmp(&a.digest))
        });
        let selection = store.state.selections.get(&module_id);
        let current_key = selection.and_then(|sel| semver_key(&sel.version));
        let newer: Vec<SwitchVersionOption> = versions
            .iter()
            .filter(|item| store.check_schema(item).is_ok())
            .filter(|item| match (semver_key(&item.manifest.version), current_key) {
                (Some(v), Some(cur)) => v > cur,
                (Some(_), None) => true,
                _ => false,
            })
            .map(|item| SwitchVersionOption {
                version: item.manifest.version.clone(),
                digest: item.digest.clone(),
                source: item.source.clone(),
                compatible: true,
            })
            .collect();
        let Some(latest) = newer.first() else {
            continue;
        };
        let label = selection
            .and_then(|sel| versions.iter().find(|v| v.digest == sel.digest))
            .or_else(|| versions.first())
            .map(|v| v.manifest.label.clone())
            .unwrap_or_else(|| module_id.clone());
        let enabled = selection.is_some_and(|sel| sel.enabled);
        let recommended = enabled || selection.is_none();
        candidates.push(SwitchCandidateView {
            module_id,
            label,
            enabled,
            recommended,
            current_version: selection.map(|sel| sel.version.clone()),
            current_digest: selection.map(|sel| sel.digest.clone()),
            latest_version: latest.version.clone(),
            latest_digest: latest.digest.clone(),
            available_versions: newer,
        });
    }
    candidates
}

pub fn scan_updates(
    store: &Store,
    exe_dir: Option<&Path>,
    custom_dirs: &[String],
) -> (ScanReport, HashMap<String, ScannedCandidate>) {
    let mut roots: Vec<(PathBuf, &'static str, bool, usize)> = Vec::new();
    let mut seen_roots = HashSet::new();

    // 1. User-configured directories take priority
    for raw in custom_dirs {
        let path = PathBuf::from(raw);
        if seen_roots.insert(dir_dedup_key(&path)) {
            roots.push((path, "custom", true, 3));
        }
    }

    // 2. Dedicated local drop-in folder inside MokuDesk data root
    let inbox = store.root.join("inbox");
    if seen_roots.insert(dir_dedup_key(&inbox)) {
        roots.push((inbox, "inbox", false, 2));
    }

    // 3. Portable / sibling packages directory next to MokuDesk executable
    if let Some(dir) = exe_dir {
        let sibling = dir.join("packages");
        if seen_roots.insert(dir_dedup_key(&sibling)) {
            roots.push((sibling, "app-packages", false, 2));
        }
        if seen_roots.insert(dir_dedup_key(dir)) {
            roots.push((dir.to_path_buf(), "app-dir", false, 0));
        }
    }

    // Precompute highest installed version per module ID
    let mut highest_installed: HashMap<&str, (u64, u64, u64, &str)> = HashMap::new();
    let mut installed_pairs: HashSet<(&str, &str)> = HashSet::new();
    for item in &store.state.versions {
        installed_pairs.insert((item.manifest.id.as_str(), item.manifest.version.as_str()));
        if let Some(key) = semver_key(&item.manifest.version) {
            let entry = highest_installed
                .entry(item.manifest.id.as_str())
                .or_insert((key.0, key.1, key.2, item.manifest.version.as_str()));
            if key > (entry.0, entry.1, entry.2) {
                *entry = (key.0, key.1, key.2, item.manifest.version.as_str());
            }
        }
    }

    let mut remaining_dirs = MAX_SCAN_DIRS;
    let mut remaining_files = MAX_SCAN_FILES;
    let mut directories = Vec::new();
    // Best candidate per module ID (keep strictly highest version; flag same-version conflict)
    let mut best_by_module: BTreeMap<String, ((u64, u64, u64), ScannedCandidate)> = BTreeMap::new();

    for (root, source, removable, max_depth) in roots {
        let exists = fs::symlink_metadata(&root)
            .map(|meta| meta.is_dir() && !is_link(&meta))
            .unwrap_or(false);
        let mut files = Vec::new();
        if exists {
            collect_ndpkg_files(
                &root,
                max_depth,
                &mut remaining_dirs,
                &mut remaining_files,
                &mut files,
            );
        }
        let package_files = files.len();
        directories.push(ScanDirectoryStatus {
            path: root.to_string_lossy().into_owned(),
            source: source.to_owned(),
            exists,
            removable,
            package_files,
        });

        for file_path in files {
            let Ok((manifest, file_size)) = peek_manifest(&file_path) else {
                continue;
            };
            let Some(ver_key) = semver_key(&manifest.version) else {
                continue;
            };
            // Skip versions already installed or older/equal to highest installed version
            if installed_pairs.contains(&(manifest.id.as_str(), manifest.version.as_str())) {
                continue;
            }
            let existing_high = highest_installed.get(manifest.id.as_str()).copied();
            if let Some((maj, min, pat, _)) = existing_high {
                if ver_key <= (maj, min, pat) {
                    continue;
                }
            }
            // If we already found a strictly higher uninstalled version for this module, skip hashing this older one
            if let Some((best_ver, _)) = best_by_module.get(&manifest.id) {
                if ver_key < *best_ver {
                    continue;
                }
            }
            let Ok(digest) = sha256_file(&file_path) else {
                continue;
            };

            let schema_error = store
                .state
                .data_schemas
                .get(&manifest.id)
                .filter(|schema| **schema != manifest.data_schema)
                .map(|schema| {
                    format!(
                        "数据格式不兼容：该包需要 dataSchema={}，当前已有数据为 dataSchema={}。",
                        manifest.data_schema, schema
                    )
                });

            let kind = if existing_high.is_some() {
                "update".to_owned()
            } else {
                "new".to_owned()
            };
            let current_selected_version = store
                .state
                .selections
                .get(&manifest.id)
                .map(|sel| sel.version.clone());
            let file_name = file_path
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into_owned();
            let directory = file_path
                .parent()
                .map(|p| p.to_string_lossy().into_owned())
                .unwrap_or_default();

            if let Some((best_ver, existing)) = best_by_module.get_mut(&manifest.id) {
                if ver_key == *best_ver {
                    if existing.digest != digest {
                        existing.compatible = false;
                        existing.error = Some(
                            "扫描目录中存在同版本不同内容的冲突包体，请先确认后手动导入。".into(),
                        );
                    }
                    continue;
                }
            }

            let candidate = ScannedCandidate {
                candidate_id: uuid::Uuid::new_v4().to_string(),
                path: file_path,
                digest,
                module_id: manifest.id.clone(),
                label: manifest.label.clone(),
                version: manifest.version.clone(),
                current_selected_version,
                highest_installed_version: existing_high.map(|(_, _, _, v)| v.to_owned()),
                kind,
                file_name,
                directory,
                file_size,
                compatible: schema_error.is_none(),
                error: schema_error,
            };
            best_by_module.insert(manifest.id, (ver_key, candidate));
        }
    }

    let mut cache = HashMap::new();
    let mut install_candidates = Vec::new();
    for (_, (_, candidate)) in best_by_module {
        install_candidates.push(InstallCandidateView::from(&candidate));
        cache.insert(candidate.candidate_id.clone(), candidate);
    }

    let switch_candidates = build_switch_candidates(store);
    let scanned_at = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64;

    (
        ScanReport {
            scanned_at,
            directories,
            install_candidates,
            switch_candidates,
        },
        cache,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::store::Selection;
    use std::io::Write;

    fn temp_root() -> PathBuf {
        let root = std::env::temp_dir().join(format!("opendesk-scan-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&root).unwrap();
        root
    }

    fn write_pkg(dir: &Path, filename: &str, id: &str, label: &str, version: &str, schema: u32, body: &str) -> PathBuf {
        fs::create_dir_all(dir).unwrap();
        let path = dir.join(filename);
        let mut zip = zip::ZipWriter::new(File::create(&path).unwrap());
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
            "source": { "commit": null, "dirty": true }
        });
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("manifest.json", options).unwrap();
        zip.write_all(serde_json::to_string(&manifest).unwrap().as_bytes())
            .unwrap();
        zip.start_file("frontend/index.html", options).unwrap();
        zip.write_all(body.as_bytes()).unwrap();
        zip.finish().unwrap();
        path
    }

    #[test]
    fn scans_only_newer_uninstalled_and_new_packages_and_tracks_switch_candidates() {
        let root = temp_root();
        let data = root.join("data");
        let scan_dir = root.join("drop");
        let mut store = Store::new(data.clone(), &root.join("no-bundled")).unwrap();

        // Install alpha v1.2.0 and select/enable it
        let alpha_old = write_pkg(&root.join("seed"), "alpha-1.2.0.ndpkg", "alpha", "Alpha", "1.2.0", 1, "v120");
        let r1 = store.import_package(&alpha_old, "imported", None).unwrap();
        let mut next = store.state.clone();
        next.data_schemas.insert("alpha".into(), 1);
        next.selections.insert(
            "alpha".into(),
            Selection {
                version: "1.2.0".into(),
                digest: r1.digest.unwrap(),
                enabled: true,
            },
        );
        store.commit(next).unwrap();

        // Install beta v1.0.0 (disabled) and v1.1.0 (installed but not selected)
        let beta_10 = write_pkg(&root.join("seed"), "beta-1.0.0.ndpkg", "beta", "Beta", "1.0.0", 1, "b10");
        let beta_11 = write_pkg(&root.join("seed"), "beta-1.1.0.ndpkg", "beta", "Beta", "1.1.0", 1, "b11");
        let rb10 = store.import_package(&beta_10, "imported", None).unwrap();
        store.import_package(&beta_11, "imported", None).unwrap();
        let mut next = store.state.clone();
        next.data_schemas.insert("beta".into(), 1);
        next.selections.insert(
            "beta".into(),
            Selection {
                version: "1.0.0".into(),
                digest: rb10.digest.unwrap(),
                enabled: false,
            },
        );
        store.commit(next).unwrap();

        // Put packages in scan_dir:
        // - alpha 1.1.0 (older -> ignored)
        // - alpha 1.2.0 (same -> ignored)
        // - alpha 1.3.0 and 1.4.0 (both newer -> picks highest 1.4.0)
        // - gamma 0.1.0 (brand new -> kind="new")
        // - broken.ndpkg (invalid zip -> ignored)
        // - nested module-fixtures/delta-1.0.0.ndpkg (skipped child dir)
        write_pkg(&scan_dir, "alpha-1.1.0.ndpkg", "alpha", "Alpha", "1.1.0", 1, "v110");
        write_pkg(&scan_dir, "alpha-1.2.0.ndpkg", "alpha", "Alpha", "1.2.0", 1, "v120");
        write_pkg(&scan_dir.join("alpha/1.3.0"), "alpha-1.3.0.ndpkg", "alpha", "Alpha", "1.3.0", 1, "v130");
        write_pkg(&scan_dir.join("alpha/1.4.0"), "alpha-1.4.0.ndpkg", "alpha", "Alpha", "1.4.0", 1, "v140");
        write_pkg(&scan_dir, "gamma-0.1.0.ndpkg", "gamma", "Gamma", "0.1.0", 1, "g010");
        fs::write(scan_dir.join("broken.ndpkg"), b"not-a-zip").unwrap();
        write_pkg(&scan_dir.join("module-fixtures"), "delta-1.0.0.ndpkg", "delta", "Delta", "1.0.0", 1, "d100");

        let custom = vec![scan_dir.to_string_lossy().into_owned()];
        let (report, cache) = scan_updates(&store, None, &custom);

        assert_eq!(report.install_candidates.len(), 2);
        let alpha = report.install_candidates.iter().find(|c| c.module_id == "alpha").unwrap();
        assert_eq!(alpha.version, "1.4.0");
        assert_eq!(alpha.kind, "update");
        assert_eq!(alpha.highest_installed_version.as_deref(), Some("1.2.0"));
        assert!(alpha.compatible);

        let gamma = report.install_candidates.iter().find(|c| c.module_id == "gamma").unwrap();
        assert_eq!(gamma.version, "0.1.0");
        assert_eq!(gamma.kind, "new");
        assert!(gamma.highest_installed_version.is_none());
        assert!(gamma.compatible);
        assert!(cache.contains_key(&alpha.candidate_id));

        // Disabled beta shows up in switch_candidates with recommended=false
        assert_eq!(report.switch_candidates.len(), 1);
        assert_eq!(report.switch_candidates[0].module_id, "beta");
        assert!(!report.switch_candidates[0].recommended);

        // Install alpha 1.4.0 with expected digest -> now alpha appears as recommended switch candidate
        let alpha_cand = cache.get(&alpha.candidate_id).unwrap();
        let receipt = store
            .import_package(&alpha_cand.path, "imported", Some(&alpha_cand.digest))
            .unwrap();
        assert_eq!(receipt.status, "installed");

        let (after, _) = scan_updates(&store, None, &custom);
        assert!(after.install_candidates.iter().all(|c| c.module_id != "alpha"));
        let alpha_switch = after.switch_candidates.iter().find(|c| c.module_id == "alpha").unwrap();
        assert!(alpha_switch.recommended);
        assert_eq!(alpha_switch.current_version.as_deref(), Some("1.2.0"));
        assert_eq!(alpha_switch.latest_version, "1.4.0");

        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn flags_incompatible_data_schema_and_same_version_digest_conflict() {
        let root = temp_root();
        let data = root.join("data");
        let scan_dir = root.join("drop");
        let mut store = Store::new(data, &root.join("no-bundled")).unwrap();

        let v1 = write_pkg(&root.join("seed"), "demo-1.0.0.ndpkg", "demo", "Demo", "1.0.0", 1, "v1");
        let r1 = store.import_package(&v1, "imported", None).unwrap();
        let mut next = store.state.clone();
        next.data_schemas.insert("demo".into(), 1);
        next.selections.insert(
            "demo".into(),
            Selection {
                version: "1.0.0".into(),
                digest: r1.digest.unwrap(),
                enabled: true,
            },
        );
        store.commit(next).unwrap();

        // Newer version with incompatible dataSchema=2
        write_pkg(&scan_dir, "demo-2.0.0.ndpkg", "demo", "Demo", "2.0.0", 2, "v2");
        // Conflicting new module: two files with same id/version but different content
        write_pkg(&scan_dir.join("a"), "dup-1.0.0.ndpkg", "dup", "Dup", "1.0.0", 1, "body-a");
        write_pkg(&scan_dir.join("b"), "dup-1.0.0.ndpkg", "dup", "Dup", "1.0.0", 1, "body-b");

        let (report, _) = scan_updates(&store, None, &[scan_dir.to_string_lossy().into_owned()]);
        let demo = report.install_candidates.iter().find(|c| c.module_id == "demo").unwrap();
        assert!(!demo.compatible);
        assert!(demo.error.as_deref().unwrap().contains("dataSchema=2"));

        let dup = report.install_candidates.iter().find(|c| c.module_id == "dup").unwrap();
        assert!(!dup.compatible);
        assert!(dup.error.as_deref().unwrap().contains("冲突"));

        fs::remove_dir_all(root).unwrap();
    }
}
