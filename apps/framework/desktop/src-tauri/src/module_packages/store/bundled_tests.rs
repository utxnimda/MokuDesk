//! Use real zip archives and a disposable Store. A failed package must not
//! publish an earlier package or a default selection during initial validation.
use super::*;
use serde_json::{json, Value};
use std::io::Write;

struct Fixture(PathBuf);

impl Fixture {
    fn new() -> Self {
        let root = std::env::temp_dir().join(format!("bundle-test-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(root.join("bundle")).unwrap();
        Self(root)
    }

    fn package(&self, id: &str, declared: &str, schema: u32) -> Value {
        let name = format!("{id}-1.0.0.ndpkg");
        let path = self.0.join("bundle").join(&name);
        let mut zip = zip::ZipWriter::new(File::create(&path).unwrap());
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("manifest.json", options).unwrap();
        let manifest = json!({
            "schemaVersion":1,"id":declared,"label":id,"version":"1.0.0","hostApi":1,
            "target":"windows-x64","frontend":"frontend/index.html","worker":null,
            "methods":[],"dataSchema":schema,"source":{"commit":null,"dirty":true}
        });
        zip.write_all(manifest.to_string().as_bytes()).unwrap();
        zip.start_file("frontend/index.html", options).unwrap();
        zip.write_all(b"test").unwrap();
        zip.finish().unwrap();
        json!({"id":id, "version":"1.0.0", "file":name, "sha256":sha256_file(&path).unwrap(),
            "defaultEnabled": id == "alpha"})
    }

    fn entries(&self) -> Vec<Value> {
        vec![
            self.package("alpha", "alpha", 1),
            self.package("beta", "beta", 1),
        ]
    }

    fn write(&self, entries: &[Value], host: &str) {
        atomic_json(
            &self.0.join("bundle/app-manifest.json"),
            &json!({"schemaVersion":1, "hostVersion":host, "modules":entries}),
        )
        .unwrap();
    }

    fn open(&self) -> Result<Store, String> {
        open(&self.0)
    }

    fn rejected(&self, reason: &str) {
        let error = self.open().err().expect("incomplete bundle accepted");
        let root = self.0.join("data/module-packages");
        assert!(
            !root.join("registry.json").exists(),
            "{error} left a partial registry"
        );
        assert_eq!(
            fs::read_dir(root.join("imports")).unwrap().count(),
            0,
            "{error}"
        );
        assert!(error.contains(reason), "{error}");
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn open(root: &Path) -> Result<Store, String> {
    Store::with_bundles(
        root.join("data"),
        &root.join("bundle"),
        &["alpha".into(), "beta".into()],
        None,
    )
}

#[test]
fn bad_second_archive_is_detected_before_any_import() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    let path = fixture.0.join("bundle/beta-1.0.0.ndpkg");
    fs::write(&path, b"not a zip").unwrap();
    entries[1]["sha256"] = json!(sha256_file(&path).unwrap());
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("PACKAGE_ZIP_INVALID");
}

#[test]
fn wrong_identity_never_installs_even_under_another_id() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    entries[1] = fixture.package("beta", "other", 1);
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("IDENTITY_MISMATCH");
}

#[test]
fn digest_conflict_and_duplicate_id_are_batch_failures() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    entries[1]["sha256"] = json!("0".repeat(64));
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("PACKAGE_DIGEST_MISMATCH");
    entries[1] = entries[0].clone();
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("BUNDLED_CATALOG_INVALID");
}

#[test]
fn other_host_version_is_not_a_valid_seed_catalog() {
    let fixture = Fixture::new();
    fixture.write(&fixture.entries(), "99.0.0");
    fixture.rejected("BUNDLED_CATALOG_INVALID");
}

#[test]
fn version_directory_conflict_prevents_publication_of_the_entire_batch() {
    let fixture = Fixture::new();
    let version = fixture.0.join("data/module-packages/store/beta/1.0.0");
    fs::create_dir_all(&version).unwrap();
    fs::write(version.join("private"), b"private").unwrap();
    fixture.write(&fixture.entries(), env!("CARGO_PKG_VERSION"));
    fixture.rejected("PACKAGE_STORE_CONFLICT");
    assert_eq!(fs::read(version.join("private")).unwrap(), b"private");
}

#[test]
fn second_package_cannot_change_an_existing_data_schema() {
    let fixture = Fixture::new();
    let mut store = Store::new(fixture.0.join("data"), &fixture.0.join("none")).unwrap();
    let mut state = store.state.clone();
    state.data_schemas.insert("beta".into(), 2);
    store.commit(state).unwrap();
    let registry = store.root.join("registry.json");
    let before = fs::read(&registry).unwrap();
    fixture.write(&fixture.entries(), env!("CARGO_PKG_VERSION"));
    let error = fixture.open().err().expect("schema change accepted");
    assert_eq!(before, fs::read(registry).unwrap(), "partial import");
    assert!(error.contains("MODULE_DATA_SCHEMA_INCOMPATIBLE"), "{error}");
}

#[test]
fn a_declared_build_cannot_skip_a_missing_or_incomplete_catalog() {
    let fixture = Fixture::new();
    fixture.rejected("BUNDLED_CATALOG_MISSING");
    let entries = fixture.entries();
    fixture.write(&entries[..1], env!("CARGO_PKG_VERSION"));
    fixture.rejected("BUNDLED_CATALOG_INVALID");
}

#[test]
fn a_same_version_different_digest_is_rejected_before_importing_the_first_entry() {
    let fixture = Fixture::new();
    let mut store = Store::new(fixture.0.join("data"), &fixture.0.join("none")).unwrap();
    fixture.package("beta", "beta", 2);
    let beta = fixture.0.join("bundle/beta-1.0.0.ndpkg");
    let existing = store.import_package(&beta, "imported", None).unwrap();
    assert_eq!(existing.status, "installed");
    let registry = store.root.join("registry.json");
    let old = fs::read(&registry).unwrap();
    fixture.write(&fixture.entries(), env!("CARGO_PKG_VERSION"));
    let error = fixture.open().err().expect("conflicting version accepted");
    assert!(error.contains("PACKAGE_VERSION_CONFLICT"), "{error}");
    assert!(old == fs::read(registry).unwrap());
    assert_eq!(fs::read_dir(store.root.join("imports")).unwrap().count(), 1);
}

pub(super) fn after_import(id: &str) {
    if id == "alpha" && std::env::var_os(CHILD).is_some() {
        std::process::exit(73);
    }
}

#[cfg(debug_assertions)]
#[test]
fn unbundled_development_does_not_load_stale_dist_packages() {
    let fixture = Fixture::new();
    fixture.write(&fixture.entries(), "0.0.0");
    let store = Store::new(fixture.0.join("data"), &fixture.0.join("bundle")).unwrap();
    assert!(store.state.versions.is_empty() && store.state.imports.is_empty());
    assert!(!store.root.join("registry.json").exists());
}

#[test]
fn release_catalog_must_match_the_build_even_if_the_archives_are_valid() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    let root = fixture.0.join("bundle");
    let data = fixture.0.join("data");
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    let pinned = fs::read(root.join("app-manifest.json")).unwrap();
    let ids = ["alpha".to_owned(), "beta".to_owned()];
    entries[1]["defaultEnabled"] = json!(true);
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    let changed = Store::with_bundles(data.clone(), &root, &ids, Some(&pinned));
    assert!(changed
        .err()
        .unwrap()
        .contains("does not match this host build"));
    assert!(!data.join("module-packages/registry.json").exists());
    fs::write(root.join("app-manifest.json"), &pinned).unwrap();
    let store = Store::with_bundles(data, &root, &ids, Some(&pinned)).unwrap();
    assert_eq!(store.state.imports.len(), 2);
    assert!(!store.state.selections["beta"].enabled);
}

#[test]
fn archive_alias_and_wrong_allowlist_are_not_bundle_members() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    entries[1]["file"] = json!("alpha-1.0.0.ndpkg");
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("BUNDLED_CATALOG_INVALID");
    entries[1] = fixture.package("gamma", "gamma", 1);
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    fixture.rejected("BUNDLED_CATALOG_INVALID");
}

#[test]
fn prior_selection_and_confirmation_survive_default_changes() {
    let fixture = Fixture::new();
    let mut entries = fixture.entries();
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    let mut store = fixture.open().unwrap();
    let mut state = store.state.clone();
    state
        .confirmed
        .insert("alpha".into(), state.selections["alpha"].clone());
    state.selections.get_mut("alpha").unwrap().enabled = false;
    store.commit(state).unwrap();
    let registry = store.root.join("registry.json");
    let before = fs::read(&registry).unwrap();
    entries[1]["defaultEnabled"] = json!(true);
    fixture.write(&entries, env!("CARGO_PKG_VERSION"));
    let reopened = fixture.open().unwrap();
    assert!(!reopened.state.selections["alpha"].enabled);
    assert!(!reopened.state.selections["beta"].enabled);
    assert_eq!(reopened.state.confirmed.len(), 1);
    assert!(reopened.state.confirmed["alpha"].enabled);
    assert_eq!(before, fs::read(registry).unwrap());
}

const CHILD: &str = "MOKU_TEST_BUNDLE_EXIT";

#[test]
fn interrupted_first_launch_resumes_only_missing_archives_and_selects_once() {
    if std::env::var_os(CHILD).is_some() {
        open(&std::env::current_dir().unwrap()).unwrap();
        return;
    }
    let fixture = Fixture::new();
    fixture.write(&fixture.entries(), env!("CARGO_PKG_VERSION"));
    let mut child = std::process::Command::new(std::env::current_exe().unwrap());
    #[cfg(windows)]
    std::os::windows::process::CommandExt::creation_flags(&mut child, 0x08000000);
    let status = child
        .current_dir(&fixture.0)
        .env(CHILD, "1")
        .args([
            "--exact",
            &format!(
                "{}::interrupted_first_launch_resumes_only_missing_archives_and_selects_once",
                module_path!().split_once("::").unwrap().1
            ),
        ])
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(73));
    let registry = fixture.0.join("data/module-packages/registry.json");
    let before: State = serde_json::from_slice(&fs::read(&registry).unwrap()).unwrap();
    assert_eq!(before.imports.len(), 1);
    assert_eq!(before.versions.len(), 1);
    assert!(before.selections.is_empty() && before.confirmed.is_empty());

    let resumed = fixture.open().unwrap();
    assert_eq!(resumed.state.imports.len(), 2);
    assert_eq!(before.imports[0], resumed.state.imports[0]);
    assert_eq!(resumed.state.versions.len(), 2);
    assert!(resumed.state.selections["alpha"].enabled);
    assert!(!resumed.state.selections["beta"].enabled);
    assert!(resumed.state.confirmed.is_empty());
    let expected = fs::read(&registry).unwrap();
    let reopened = fixture.open().unwrap();
    assert_eq!(reopened.state.imports, resumed.state.imports);
    assert_eq!(fs::read(registry).unwrap(), expected);
    assert_eq!(
        fs::read_dir(resumed.root.join("imports")).unwrap().count(),
        2
    );
}

#[test]
fn a_repeat_launch_still_validates_the_supplied_archives_and_the_installed_copy() {
    let fixture = Fixture::new();
    fixture.write(&fixture.entries(), env!("CARGO_PKG_VERSION"));
    let store = fixture.open().unwrap();
    let registry = store.root.join("registry.json");
    let before = fs::read(&registry).unwrap();
    let source = fixture.0.join("bundle/beta-1.0.0.ndpkg");
    let bytes = fs::read(&source).unwrap();
    fs::write(&source, b"changed").unwrap();
    assert!(fixture.open().is_err());
    fs::write(&source, bytes).unwrap();
    fs::write(
        store
            .path(&store.state.versions[1])
            .join("frontend/index.html"),
        b"changed",
    )
    .unwrap();
    assert!(fixture.open().is_err());
    assert_eq!(before, fs::read(registry).unwrap());
}
