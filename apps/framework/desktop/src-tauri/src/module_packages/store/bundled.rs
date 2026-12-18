//! The host build declares which packages can seed the local store. Validate
//! the whole batch before publishing any package or writing default selections.
use super::*;

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Distribution {
    bundled_modules: Vec<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct BundledCatalog {
    schema_version: u32,
    host_version: String,
    modules: Vec<BundledEntry>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct BundledEntry {
    id: String,
    version: String,
    file: String,
    sha256: String,
    default_enabled: bool,
}

// Tauri's beforeBuildCommand generates this file before compiling the release
// host. Development and test builds must also work without any dist tree.
#[cfg(all(not(debug_assertions), not(test)))]
const BUILD_CATALOG: Option<&[u8]> = Some(include_bytes!(concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../../../../dist/bundled-modules/app-manifest.json"
)));
#[cfg(any(debug_assertions, test))]
const BUILD_CATALOG: Option<&[u8]> = None;

fn regular_file(path: &Path) -> Result<File, String> {
    let meta = fs::symlink_metadata(path).map_err(|e| package_io("bundle.stat", path, &e))?;
    if !meta.is_file() || is_link(&meta) || !local_absolute_file(path) {
        return Err(format!("BUNDLED_SOURCE_INVALID: {}", path.display()));
    }
    let mut opts = File::options();
    opts.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        // Hold the same source through the last import. The import path also
        // verifies the digest and identity of its retained copy.
        opts.share_mode(windows_sys::Win32::Storage::FileSystem::FILE_SHARE_READ);
    }
    opts.open(path)
        .map_err(|e| package_io("bundle.open", path, &e))
}

impl Store {
    pub fn new(data_root: PathBuf, bundled_root: &Path) -> Result<Self, String> {
        let distribution: Distribution = serde_json::from_str(include_str!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../../../config/distribution.json"
        )))
        .map_err(|e| format!("BUNDLED_DISTRIBUTION_INVALID: {e}"))?;
        Self::with_bundles(
            data_root,
            bundled_root,
            &distribution.bundled_modules,
            BUILD_CATALOG,
        )
    }

    pub(super) fn with_bundles(
        data_root: PathBuf,
        root: &Path,
        declared: &[String],
        pinned: Option<&[u8]>,
    ) -> Result<Self, String> {
        let mut store = Self::load_registry(data_root)?;
        // beforeDevCommand does not generate a catalog. An old dist directory
        // cannot contribute modules to a development host that declares none.
        if declared.is_empty() && pinned.is_none() {
            return Ok(store);
        }
        let index = root.join("app-manifest.json");
        match fs::symlink_metadata(&index) {
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                if declared.is_empty() {
                    return Ok(store);
                }
                return Err(format!("BUNDLED_CATALOG_MISSING: {}", index.display()));
            }
            Err(error) => return Err(package_io("bundle.stat", &index, &error)),
            Ok(_) => {}
        }
        let meta = fs::symlink_metadata(root).map_err(|e| package_io("bundle.stat", root, &e))?;
        if !meta.is_dir() || is_link(&meta) {
            return Err("BUNDLED_CATALOG_INVALID: redirected resource directory".into());
        }
        let mut catalog_file = regular_file(&index)?;
        let mut bytes = Vec::new();
        catalog_file
            .read_to_end(&mut bytes)
            .map_err(|e| package_io("bundle.read", &index, &e))?;
        if pinned.is_some_and(|original| original != bytes) {
            return Err("BUNDLED_CATALOG_INVALID: does not match this host build".into());
        }
        let catalog: BundledCatalog =
            serde_json::from_slice(&bytes).map_err(|e| format!("BUNDLED_CATALOG_INVALID: {e}"))?;
        if catalog.schema_version != 1
            || catalog.host_version != env!("CARGO_PKG_VERSION")
            || catalog.modules.len() != declared.len()
        {
            return Err(
                "BUNDLED_CATALOG_INVALID: host version, schema or module count mismatch".into(),
            );
        }
        let mut seen = HashSet::new();
        let mut sources = Vec::new();
        for entry in &catalog.modules {
            if !valid_id(&entry.id)
                || !valid_version(&entry.version)
                || !valid_digest(&entry.sha256)
                || !declared.contains(&entry.id)
                || !seen.insert(&entry.id)
                || entry.file != format!("{}-{}.ndpkg", entry.id, entry.version)
            {
                return Err("BUNDLED_CATALOG_INVALID: invalid or duplicate entry".into());
            }
            let path = root.join(safe_relative(&entry.file)?);
            let source = regular_file(&path)?;
            store
                .preflight_bundle(entry, &path, &source)
                .map_err(|e| format!("BUNDLED_PACKAGE_REJECTED: {}: {e}", entry.file))?;
            sources.push(source);
        }

        // Each durable receipt is a resume point. Retain completed imports on
        // interruption but defer all new defaults until the entire batch exists.
        for entry in &catalog.modules {
            if store
                .lookup(&entry.id, &entry.version, &entry.sha256)
                .is_ok()
            {
                continue;
            }
            let receipt = store.import_package_with_origin(
                &root.join(&entry.file),
                "bundled",
                Some(&entry.sha256),
                Some((&entry.id, &entry.version)),
                None,
            )?;
            if receipt.status == "rejected" {
                return Err(format!(
                    "BUNDLED_PACKAGE_REJECTED: {}: {}",
                    entry.file,
                    receipt.error.unwrap_or_default()
                ));
            }
            #[cfg(test)]
            super::bundled_tests::after_import(&entry.id);
        }

        if catalog
            .modules
            .iter()
            .all(|entry| store.state.selections.contains_key(&entry.id))
        {
            return Ok(store);
        }
        let mut next = store.state.clone();
        for entry in catalog.modules {
            if next.selections.contains_key(&entry.id) {
                continue;
            }
            let installed = store.lookup(&entry.id, &entry.version, &entry.sha256)?;
            store.check_schema(&installed)?;
            next.data_schemas
                .insert(entry.id.clone(), installed.manifest.data_schema);
            next.selections.insert(
                entry.id,
                Selection {
                    version: entry.version,
                    digest: entry.sha256,
                    enabled: entry.default_enabled,
                },
            );
        }
        // Only the existing UI handshake can mark a selection as confirmed.
        store.commit(next)?;
        Ok(store)
    }

    fn preflight_bundle(
        &self,
        entry: &BundledEntry,
        path: &Path,
        source: &File,
    ) -> Result<(), String> {
        if source.metadata().map_err(|e| e.to_string())?.len() > MAX_ZIP {
            return Err("PACKAGE_TOO_LARGE".into());
        }
        if sha256_file(path)? != entry.sha256 {
            return Err("PACKAGE_DIGEST_MISMATCH".into());
        }
        let (manifest, files) = inspect_archive(path)?;
        manifest.validate()?;
        if manifest.id != entry.id || manifest.version != entry.version {
            return Err("BUNDLED_CATALOG_IDENTITY_MISMATCH".into());
        }
        let candidate = Installed {
            manifest,
            files,
            digest: entry.sha256.clone(),
            source: "bundled".into(),
            origin_source_id: None,
        };
        self.check_schema(&candidate)?;
        let existing =
            self.state.versions.iter().find(|item| {
                item.manifest.id == entry.id && item.manifest.version == entry.version
            });
        if let Some(item) = existing {
            if item.digest != entry.sha256 {
                return Err("PACKAGE_VERSION_CONFLICT".into());
            }
            if item.files != candidate.files || item.manifest != candidate.manifest {
                return Err("MODULE_INTEGRITY_FAILED: registered package mismatch".into());
            }
        }
        let mut parent = self.root.clone();
        for part in ["store", &entry.id, &entry.version] {
            parent.push(part);
            match fs::symlink_metadata(&parent) {
                Ok(meta) if meta.is_dir() && !is_link(&meta) => {}
                Ok(_) => return Err("PACKAGE_STORE_CONFLICT: redirected version directory".into()),
                Err(e) if e.kind() == std::io::ErrorKind::NotFound && existing.is_none() => {
                    return Ok(())
                }
                Err(e) => return Err(package_io("bundle.store", &parent, &e)),
            }
        }
        for item in fs::read_dir(&parent).map_err(|e| package_io("bundle.store", &parent, &e))? {
            if existing.is_none()
                || item.map_err(|e| e.to_string())?.path() != self.path(&candidate)
            {
                return Err("PACKAGE_STORE_CONFLICT: unindexed version content preserved".into());
            }
        }
        if let Some(installed) = existing {
            self.verify_files(installed)?;
        }
        Ok(())
    }
}
