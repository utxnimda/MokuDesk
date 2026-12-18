//! Cancellable, digest-verified downloads. The committing worker retains its download ID.
use super::{
    build_http_client, installed_origin_for, AppAssetDownloadResult, CatalogManager,
    DownloadProgressEvent, CURRENT_TARGET, MAX_APP_ASSET_BYTES, OFFICIAL_SOURCE_ID,
};
use crate::{
    module_packages::store::{self, is_link, Receipt, Store, HOST_API, MAX_ZIP},
    settings::normalize_remote_url,
};
use futures_util::StreamExt;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicU8, Ordering as AtomicOrdering},
        Arc, Mutex,
    },
    time::Duration,
};

const DOWNLOAD_TIMEOUT_SECS: u64 = 600;

const RECEIVING: u8 = 0;
const CANCELLED: u8 = 1;
const COMMITTING: u8 = 2;

#[derive(Default)]
pub(super) struct DownloadState {
    phase: AtomicU8,
    wake: tokio::sync::Notify,
}
impl DownloadState {
    fn cancel(&self) -> bool {
        if self.phase.compare_exchange(RECEIVING, CANCELLED, AtomicOrdering::SeqCst, AtomicOrdering::SeqCst).is_err() {
            return false;
        }
        self.wake.notify_one();
        true
    }

    fn commit(&self) -> Result<(), String> {
        self.phase.compare_exchange(RECEIVING, COMMITTING, AtomicOrdering::SeqCst, AtomicOrdering::SeqCst)
            .map(|_| ()).map_err(|_| "下载已取消。".to_owned())
    }

    async fn wait<T>(&self, work: impl std::future::Future<Output=T>) -> Result<T, String> {
        use futures_util::future::{select, Either};
        let cancelled = self.wake.notified();
        futures_util::pin_mut!(cancelled, work);
        match select(cancelled, work).await {
            Either::Left(_) => Err("下载已取消。".into()),
            Either::Right((value, _)) => Ok(value),
        }
    }
}

pub(super) type ActiveDownloads = Arc<Mutex<HashMap<String, Arc<DownloadState>>>>;

// A blocking commit keeps its own Arc so dropping an IPC future cannot release its ID early.
struct DownloadJob {
    active: ActiveDownloads,
    state: Arc<DownloadState>,
    event: DownloadProgressEvent,
}

impl DownloadJob {
    fn register(active: &ActiveDownloads, id: String, kind: &str, target: &str, version: &str, bytes: u64) -> Result<Arc<Self>, String> {
        if id.is_empty() || id.len() > 128
            || !id.bytes().all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, b'-' | b'_' | b'.')) {
            return Err("CATALOG_DOWNLOAD_ID_INVALID".into());
        }
        let state = Arc::new(DownloadState::default());
        let mut guard = active.lock().map_err(|_| "CATALOG_DOWNLOAD_LOCK_UNAVAILABLE")?;
        if guard.contains_key(&id) { return Err("CATALOG_DOWNLOAD_DUPLICATE".into()); }
        guard.insert(id.clone(), state.clone());
        Ok(Arc::new(Self { active: active.clone(), state, event: DownloadProgressEvent {
            download_id: id, target_kind: kind.into(), target_id: target.into(), version: version.into(),
            downloaded_bytes: 0, total_bytes: Some(bytes), phase: String::new(),
        }}))
    }

    fn progress(&self, phase: &str, bytes: u64) -> DownloadProgressEvent {
        DownloadProgressEvent { phase: phase.into(), downloaded_bytes: bytes, ..self.event.clone() }
    }

    fn finish<T>(&self, result: Result<T, String>, emit: &mut impl FnMut(DownloadProgressEvent)) -> Result<T, String> {
        let phase = self.state.phase.swap(COMMITTING, AtomicOrdering::SeqCst);
        if phase == CANCELLED {
            emit(self.progress("cancelled", 0));
            return Err("下载已取消。".into());
        }
        emit(if result.is_ok() {
            self.progress("done", self.event.total_bytes.unwrap_or_default())
        } else {
            self.progress("failed", 0)
        });
        result
    }
}

impl Drop for DownloadJob {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.active.lock() { guard.remove(&self.event.download_id); }
    }
}

// Pin each existing component before creating the next. In particular, never
// create staging files through a junction or re-resolve a moved parent at commit.
fn pin_directory(path: &Path, create: bool) -> std::io::Result<Vec<fs::File>> {
    use std::io::{Error, ErrorKind};
    use std::path::Component;
    if !path.is_absolute() || path.components().any(|c| c == Component::ParentDir) {
        return Err(Error::other("下载目录必须是绝对路径且不能包含 .."));
    }
    let mut pins = Vec::new();
    let mut at = PathBuf::new();
    for part in path.components() {
        at.push(part);
        if !matches!(part, Component::Normal(_)) { continue; }
        if create {
            if let Err(err) = fs::create_dir(&at) {
                if err.kind() != ErrorKind::AlreadyExists { return Err(err); }
            }
        }
        let mut options = fs::OpenOptions::new();
        options.read(true);
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            use windows_sys::Win32::Storage::FileSystem::*;
            // FILE_READ_ATTRIBUTES alone doesn't prevent a rename.
            options.access_mode(FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES)
                .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
                .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE);
        }
        let pin = options.open(&at)?;
        if !pin.metadata()?.is_dir() || is_link(&fs::symlink_metadata(&at)?) {
            return Err(Error::other("下载路径包含重定向或非目录项"));
        }
        pins.push(pin);
    }
    Ok(pins)
}

// Give each transfer its own namespace. Never sweep a directory by name or
// age, including orphaned files written by older releases without ownership.
struct ScratchDirectory {
    path: PathBuf,
    _pin: fs::File,
}

impl ScratchDirectory {
    fn create(parent: &Path) -> std::io::Result<Self> {
        let path = parent.join(format!(".receive-{}", uuid::Uuid::new_v4()));
        fs::create_dir(&path)?;
        let created = fs::symlink_metadata(&path)?;
        if !created.is_dir() || is_link(&created) {
            return Err(std::io::Error::other("下载临时目录已重定向。"));
        }
        let mut options = fs::OpenOptions::new();
        options.read(true);
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            use windows_sys::Win32::Storage::FileSystem::*;
            options.access_mode(FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES | DELETE)
                .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
                .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE);
        }
        let pin = options.open(&path)?;
        let meta = pin.metadata()?;
        if !meta.is_dir() || is_link(&meta) || is_link(&fs::symlink_metadata(&path)?) {
            return Err(std::io::Error::other("下载临时目录已重定向。"));
        }
        Ok(Self { path, _pin: pin })
    }
}

#[cfg(windows)]
impl Drop for ScratchDirectory {
    fn drop(&mut self) {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::*;
        // Only the pinned directory, and only if it is still empty. Never
        // arm deletion on an unchecked directory or on a replacement by name.
        let info = FILE_DISPOSITION_INFO { DeleteFile: true };
        let ok = unsafe {
            SetFileInformationByHandle(self._pin.as_raw_handle(), FileDispositionInfo,
                std::ptr::from_ref(&info).cast(), size_of::<FILE_DISPOSITION_INFO>() as u32)
        };
        if ok == 0 {
            eprintln!("CATALOG_TEMP_DIRECTORY_RETAINED: {}", std::io::Error::last_os_error());
        }
    }
}

#[cfg(windows)]
fn retain_published_file(file: &fs::File) -> std::io::Result<()> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::*;
    let info = FILE_DISPOSITION_INFO_EX {
        Flags: FILE_DISPOSITION_FLAG_ON_CLOSE,
    };
    let ok = unsafe {
        SetFileInformationByHandle(file.as_raw_handle(), FileDispositionInfoEx,
            std::ptr::from_ref(&info).cast(), size_of::<FILE_DISPOSITION_INFO_EX>() as u32)
    };
    if ok == 0 { return Err(std::io::Error::last_os_error()); }
    Ok(())
}

#[cfg(unix)]
impl Drop for ScratchDirectory {
    fn drop(&mut self) {
        use std::os::unix::fs::MetadataExt;
        if let (Ok(a), Ok(b)) = (self._pin.metadata(), fs::symlink_metadata(&self.path)) {
            if (a.dev(), a.ino()) == (b.dev(), b.ino()) {
                if let Err(error) = fs::remove_dir(&self.path) {
                    eprintln!("CATALOG_TEMP_DIRECTORY_RETAINED: {error}");
                }
            }
        }
    }
}

struct DownloadFile {
    path: PathBuf,
    // Fields drop in declaration order. Close the payload before its empty
    // parent and keep all ancestor pins until both operations have finished.
    handle: fs::File,
    _scratch: ScratchDirectory,
    _parents: Vec<fs::File>,
}

impl DownloadFile {
    fn create(path: PathBuf, parents: Vec<fs::File>) -> std::io::Result<Self> {
        let parent = path.parent().ok_or_else(|| std::io::Error::other("临时路径缺少父目录。"))?;
        let name = path.file_name().ok_or_else(|| std::io::Error::other("临时路径缺少文件名。"))?;
        let scratch = ScratchDirectory::create(parent)?;
        let path = scratch.path.join(name);
        let mut options = fs::OpenOptions::new();
        options.create_new(true).read(true).write(true);
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            use windows_sys::Win32::Storage::FileSystem::*;
            // Bind cleanup to this exact file object at CREATE_NEW, including
            // process exit before a Rust destructor or recovery pass can run.
            options.access_mode(FILE_GENERIC_READ | FILE_GENERIC_WRITE | DELETE)
                .custom_flags(FILE_FLAG_DELETE_ON_CLOSE | FILE_FLAG_OPEN_REPARSE_POINT)
                .share_mode(FILE_SHARE_READ);
        }
        let handle = options.open(&path)?;
        Ok(Self { path, handle, _scratch: scratch, _parents: parents })
    }

    #[cfg(windows)]
    fn publish(self, dest: &Path) -> std::io::Result<()> {
        use std::os::windows::{ffi::OsStrExt, io::AsRawHandle};
        use windows_sys::Win32::Storage::FileSystem::*;
        let name: Vec<_> = dest.as_os_str().encode_wide().collect();
        // The variable-sized FILE_RENAME_INFO requires pointer alignment. The
        // zeroed flags deny replacement even if a conflicting file just appeared.
        let bytes = size_of::<FILE_RENAME_INFO>() + name.len() * 2;
        let mut storage = vec![0usize; bytes.div_ceil(size_of::<usize>())];
        let info = storage.as_mut_ptr().cast::<FILE_RENAME_INFO>();
        unsafe {
            (*info).FileNameLength = (name.len() * 2) as u32;
            std::ptr::copy_nonoverlapping(name.as_ptr(), std::ptr::addr_of_mut!((*info).FileName).cast(), name.len());
            if SetFileInformationByHandle(self.handle.as_raw_handle(), FileRenameInfo, info.cast(), bytes as u32) == 0 {
                return Err(std::io::Error::last_os_error());
            }
        }
        // Disarm only after a verified non-replacing rename. A failed or
        // interrupted publish leaves this object scheduled for removal.
        retain_published_file(&self.handle)
    }

    #[cfg(unix)]
    fn check_identity(&self) -> std::io::Result<()> {
        use std::os::unix::fs::MetadataExt;
        let original = self.handle.metadata()?;
        let current = fs::symlink_metadata(&self.path)?;
        if (original.dev(), original.ino()) != (current.dev(), current.ino()) {
            return Err(std::io::Error::other("下载临时文件已被替换"));
        }
        Ok(())
    }
    #[cfg(unix)]
    fn publish(self, dest: &Path) -> std::io::Result<()> {
        self.check_identity()?;
        fs::hard_link(&self.path, dest)
    }
    #[cfg(unix)]
    fn discard(&self) -> std::io::Result<()> {
        self.check_identity()?;
        fs::remove_file(&self.path)
    }
}
#[cfg(unix)]
impl Drop for DownloadFile {
    fn drop(&mut self) {
        if let Err(err) = self.discard() {
            if err.kind() != std::io::ErrorKind::NotFound {
                eprintln!("CATALOG_TEMP_CLEANUP_FAILED: {err}");
            }
        }
    }
}

// Never adopt a cache alias (including a hard link to someone's download).
// Hash through this handle so a replacement cannot change which file we read.
fn open_asset(path: &Path) -> std::io::Result<fs::File> {
    use std::io::Error;
    let entry = fs::symlink_metadata(path)?;
    if !entry.is_file() || is_link(&entry) {
        return Err(Error::other("更新文件不是常规文件。"));
    }
    let mut options = fs::OpenOptions::new();
    options.read(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        use windows_sys::Win32::Storage::FileSystem::*;
        options.custom_flags(FILE_FLAG_OPEN_REPARSE_POINT).share_mode(FILE_SHARE_READ);
    }
    let file = options.open(path)?;
    let metadata = file.metadata()?;
    if !metadata.is_file() || is_link(&metadata) {
        return Err(Error::other("更新文件不是常规文件。"));
    }
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::*;
        let mut info = BY_HANDLE_FILE_INFORMATION::default();
        if unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) } == 0 {
            return Err(Error::last_os_error());
        }
        if info.nNumberOfLinks != 1 {
            return Err(Error::other("更新文件含多个硬链接。"));
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let current = fs::symlink_metadata(path)?;
        if metadata.nlink() != 1 || (metadata.dev(), metadata.ino()) != (current.dev(), current.ino()) {
            return Err(Error::other("更新文件含多个硬链接或已被替换。"));
        }
    }
    Ok(file)
}

fn valid_asset_key(version: &str, sha: &str) -> bool {
    super::Semver::parse(version).is_some() && version.trim() == version
        && store::safe_relative(version).is_ok() && store::valid_digest(sha)
}

fn safe_asset_name(name: &str) -> bool {
    !name.contains(['/', '\\', ':']) && store::safe_relative(name).is_ok()
        && !name.to_ascii_lowercase().ends_with(".part")
}

fn cached_asset_matches(path: &Path, size: u64, expected: &str) -> std::io::Result<bool> {
    let mut file = open_asset(path)?;
    if file.metadata()?.len() != size {
        return Ok(false);
    }
    let mut sha = Sha256::new();
    std::io::copy(&mut file, &mut sha)?;
    Ok(format!("{:x}", sha.finalize()) == expected)
}

impl CatalogManager {
    pub fn cancel_download(&self, download_id: &str) -> bool {
        self.downloads.lock().ok().is_some_and(|jobs| jobs.get(download_id).is_some_and(|job| job.cancel()))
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

        let job = DownloadJob::register(&self.downloads, download_id, "module", module_id, version, ver_meta.bytes)?;
        let result = async {
            // Register before waiting for the store, including when a prior import is still committing.
            // Recheck the same policy under the import lock in case the source or schema changed.
            let check = {
                let source_id = source_id.to_owned();
                let module_id = module_id.to_owned();
                let schema = ver_meta.data_schema;
                let candidate = ver_meta.version.clone();
                let digest = ver_meta.sha256.clone();
                move |store: &Store| -> Result<(), String> {
                    if let Some(origin) = installed_origin_for(&store.state, &module_id) {
                        if origin != source_id && !allow_source_override {
                            return Err(format!("SOURCE_PINNING_CONFLICT: 模块 {module_id} 已从「{origin}」安装，请明确确认是否改用「{source_name}」。"));
                        }
                    }
                    if store.state.data_schemas.get(&module_id).is_some_and(|current| *current != schema) {
                        return Err(format!("数据格式不兼容：该版本需要 dataSchema={schema}。"));
                    }
                    if store.state.versions.iter().any(|item| item.manifest.id == module_id &&
                        item.manifest.version == candidate && digest.as_ref().is_some_and(|sha| sha != &item.digest)) {
                        return Err("PACKAGE_VERSION_CONFLICT: 已安装同版本的不同内容。".into());
                    }
                    Ok(())
                }
            };
            let locked = store.clone();
            let check = job.state.wait(tauri::async_runtime::spawn_blocking(move || {
                let guard = locked.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())?;
                check(&guard)?;
                Ok::<_, String>(check)
            })).await?.map_err(|e| e.to_string())??;
            let staging = self.data_root.join("module-packages").join("staging");
            let parents = pin_directory(&staging, true).map_err(|e| format!("创建临时下载目录失败：{e}"))?;
            let dest = staging.join(format!("dl-{}.ndpkg", uuid::Uuid::new_v4()));
            let (file, digest) = stream_verified_file(
                &ver_meta.download_url, dest, parents, MAX_ZIP, ver_meta.bytes, ver_meta.sha256.as_deref(), &job, &mut on_progress
            ).await?;
            job.state.commit()?;
            on_progress(job.progress("installing", ver_meta.bytes));
            let store = store.clone();
            let transaction = job.clone();
            let source = source_id.to_owned();
            let receipt = tauri::async_runtime::spawn_blocking(move || {
                let event = &transaction.event;
                let mut guard = store.lock().map_err(|_| "MODULE_STORE_UNAVAILABLE".to_owned())?;
                check(&guard)?;
                guard.import_package_with_origin(&file.path, "imported", Some(&digest),
                    Some((&event.target_id, &event.version)), Some(source))
            }).await.map_err(|e| e.to_string())??;
            if receipt.status == "rejected" {
                return Err(receipt.error.unwrap_or_else(|| "包体校验未通过，已保留原件供检查。".into()));
            }
            Ok(receipt)
        }.await;
        job.finish(result, &mut on_progress)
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

        // A cached source document is local input. Check every path component
        // again before registering work, creating folders, or requesting a URL.
        if !valid_asset_key(version, &asset.sha256)
            || asset.bytes == 0 || asset.bytes > MAX_APP_ASSET_BYTES {
            return Err("宿主更新版本、摘要或体积无效。".into());
        }
        if !safe_asset_name(&asset.file_name) {
            return Err("宿主附件文件名不安全。".into());
        }

        let job = DownloadJob::register(&self.downloads, download_id, "app", "mokudesk", version, asset.bytes)?;
        let result = async {
            let updates_dir = self.app_updates_dir().join(version).join(&asset.sha256);
            let parents = pin_directory(&updates_dir, true).map_err(|e| format!("创建更新下载目录失败：{e}"))?;
            let final_path = updates_dir.join(&asset.file_name);
            let cached = final_path.clone();
            let size = asset.bytes;
            let expected = asset.sha256.clone();
            let reusable = tauri::async_runtime::spawn_blocking(move || {
                match cached_asset_matches(&cached, size, &expected) {
                    Ok(hit) => Ok(hit),
                    Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(false),
                    Err(err) => Err(format!("APP_ASSET_CONFLICT: 无法核对已缓存的文件，已保留原件。{err}")),
                }
            }).await.map_err(|e| e.to_string())??;
            if reusable {
                job.state.commit()?;
            } else {
                let part_path = updates_dir.join(format!(".{}.part", uuid::Uuid::new_v4()));
                let (file, digest) = stream_verified_file(
                    &asset.url, part_path, parents, MAX_APP_ASSET_BYTES, asset.bytes, Some(&asset.sha256), &job, &mut on_progress
                ).await?;
                job.state.commit()?;
                on_progress(job.progress("installing", asset.bytes));
                let dest = final_path.clone();
                let transaction = job.clone();
                tauri::async_runtime::spawn_blocking(move || {
                    let _transaction = transaction;
                    // Verify the staged payload on disk after the final progress callback.
                    let meta = fs::symlink_metadata(&file.path).map_err(|e| e.to_string())?;
                    if !meta.is_file() || is_link(&meta) || meta.len() != size
                        || store::sha256_file(&file.path)? != digest {
                        return Err("PACKAGE_DIGEST_MISMATCH: 待提交的更新文件已变更。".into());
                    }
                    file.publish(&dest).map_err(|e| {
                        if e.kind() == std::io::ErrorKind::AlreadyExists {
                            "APP_ASSET_CONFLICT: 已有同名文件，原文件已保留。请先检查更新目录。".to_owned()
                        } else { e.to_string() }
                    })
                }).await.map_err(|e| e.to_string())?.map_err(|e| format!("保存宿主更新包失败：{e}"))?;
            }
            Ok(AppAssetDownloadResult {
                version: version.to_owned(), kind: asset.kind, file_name: asset.file_name,
                file_path: final_path.to_string_lossy().into_owned(), bytes: asset.bytes, sha256: asset.sha256,
            })
        }.await;
        job.finish(result, &mut on_progress)
    }

    pub fn app_updates_dir(&self) -> PathBuf {
        self.data_root.join("updates")
    }

    /// Ensure a path requested for Explorer reveal is an actual ordinary file inside `<data_root>/updates/`.
    pub fn verify_revealable_app_asset(&self, raw_path: &str) -> Result<PathBuf, String> {
        let _pins = pin_directory(&self.app_updates_dir(), false).map_err(|e| e.to_string())?;
        let updates_dir = self
            .app_updates_dir()
            .canonicalize()
            .map_err(|_| "尚未下载宿主更新包。".to_owned())?;
        let candidate = Path::new(raw_path);
        // Retain reveal support for legacy flat downloads, without allowing
        // arbitrary subdirectories or in-flight transfer files.
        let relative = candidate.strip_prefix(self.app_updates_dir())
            .map_err(|_| "拒绝打开更新目录之外的文件路径。")?;
        let parts = relative.iter().map(|part| part.to_str())
            .collect::<Option<Vec<_>>>().ok_or("更新路径无效。")?;
        let name = match parts.as_slice() {
            [name] => *name,
            [version, sha, name] if valid_asset_key(version, sha) => *name,
            _ => return Err("更新路径无效。".into()),
        };
        if !safe_asset_name(name) {
            return Err("宿主附件文件名不安全。".into());
        }
        let _parents = pin_directory(candidate.parent().ok_or("更新路径无效。")?, false)
            .map_err(|e| e.to_string())?;
        let _file = open_asset(candidate).map_err(|e| format!("只能定位常规更新文件：{e}"))?;
        let resolved = candidate
            .canonicalize()
            .map_err(|_| "无法解析更新文件路径。".to_owned())?;
        if !resolved.starts_with(&updates_dir) {
            return Err("拒绝打开更新目录之外的文件路径。".into());
        }
        Ok(resolved)
    }
}

async fn stream_verified_file(
    url: &str,
    dest: PathBuf,
    parents: Vec<fs::File>,
    hard_max_bytes: u64,
    expected_bytes: u64,
    expected_sha256: Option<&str>,
    job: &DownloadJob,
    on_progress: &mut impl FnMut(DownloadProgressEvent),
) -> Result<(DownloadFile, String), String> {
    use tokio::io::AsyncWriteExt;
    let norm = normalize_remote_url(url)?;
    if expected_bytes == 0 || expected_bytes > hard_max_bytes {
        return Err(format!("文件体积超过安全上限（{} 字节）。", hard_max_bytes));
    }
    let client = build_http_client(DOWNLOAD_TIMEOUT_SECS)?;
    let resp = job.state.wait(client.get(&norm).send()).await?
        .map_err(|e| format!("下载连接失败：{e}"))?;
    if !resp.status().is_success() {
        return Err(format!("下载失败：服务器返回 HTTP {}。", resp.status().as_u16()));
    }
    let owned = DownloadFile::create(dest, parents).map_err(|e| format!("创建临时文件失败：{e}"))?;
    let mut file = tokio::fs::File::from_std(owned.handle.try_clone().map_err(|e| e.to_string())?);
    let mut hasher = Sha256::new();
    let mut downloaded: u64 = 0;
    let mut last_emit = std::time::Instant::now();
    on_progress(job.progress("downloading", 0));
    let mut stream = resp.bytes_stream();
    while let Some(chunk) = job.state.wait(stream.next()).await? {
        let bytes = chunk.map_err(|e| format!("下载流中断：{e}"))?;
        downloaded = downloaded.saturating_add(bytes.len() as u64);
        if downloaded > expected_bytes {
            return Err("下载文件体积大于索引声明，已中止。".into());
        }
        file.write_all(&bytes).await.map_err(|e| format!("写入下载文件失败：{e}"))?;
        hasher.update(&bytes);
        if last_emit.elapsed() >= Duration::from_millis(120) {
            last_emit = std::time::Instant::now();
            on_progress(job.progress("downloading", downloaded));
        }
    }
    file.flush().await.map_err(|e| format!("写入下载文件失败：{e}"))?;
    file.sync_all().await.map_err(|e| format!("落盘失败：{e}"))?;
    drop(file);
    on_progress(job.progress("verifying", downloaded));
    if downloaded != expected_bytes {
        return Err(format!("文件字节数不匹配：预期 {expected_bytes} 字节，实际下载 {downloaded} 字节。"));
    }
    let actual_sha = format!("{:x}", hasher.finalize());
    if expected_sha256.is_some_and(|sha| sha != actual_sha) {
        return Err("PACKAGE_DIGEST_MISMATCH: SHA-256 校验失败，已丢弃该文件。".into());
    }
    Ok((owned, actual_sha))
}

#[cfg(all(test, windows))]
#[test]
fn step2_download_directory_cannot_be_swapped_before_staging() {
    let root = std::env::temp_dir().join(format!("catalog-step2-{}", uuid::Uuid::new_v4()));
    let dir = root.join("updates");
    let pins = pin_directory(&dir, true).unwrap();
    let renamed = fs::rename(&dir, root.join("moved"));
    drop(pins);
    fs::remove_dir_all(&root).unwrap();
    assert_eq!(renamed.unwrap_err().raw_os_error(), Some(32));
}

// Exercise a real process exit, bypassing Rust destructors. The child has
// access only to randomly named files in the test directory.
#[cfg(all(test, windows))]
#[test]
fn step5_download_abrupt_exit_keeps_only_published_and_unrelated_files() {
    use std::io::Write;
    use std::os::windows::process::CommandExt;
    const CHILD: &str = "MOKU_CATALOG_EXIT_FIXTURE";
    if let Some(directory) = std::env::var_os(CHILD) {
        let root = PathBuf::from(directory);
        assert_eq!(root.parent(), Some(std::env::temp_dir().as_path()));
        assert!(root.file_name().unwrap().to_string_lossy().starts_with("catalog-exit-"));
        let create = |name: &str| {
            let mut file = DownloadFile::create(root.join(name), pin_directory(&root, false).unwrap()).unwrap();
            file.handle.write_all(b"payload").unwrap();
            file.handle.sync_all().unwrap();
            file
        };
        create("finished.part").publish(&root.join("finished.exe")).unwrap();
        let asset = create("partial.part");
        let package = create("dl-test.ndpkg");
        assert_ne!(asset.path.parent(), Some(root.as_path()));
        assert_ne!(asset.path.parent(), package.path.parent());
        let dir = package.path.parent().unwrap();
        fs::write(dir.join("keep.txt"), b"private").unwrap();
        std::process::exit(71);
    }
    let root = std::env::temp_dir().join(format!("catalog-exit-{}", uuid::Uuid::new_v4()));
    fs::create_dir(&root).unwrap();
    let foreign = root.join(format!(".{}.part", uuid::Uuid::new_v4()));
    fs::write(&foreign, b"user").unwrap();
    let active = DownloadFile::create(root.join("active.part"), pin_directory(&root, false).unwrap()).unwrap();
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .arg("step5_download_abrupt_exit_keeps_only_published_and_unrelated_files")
        .arg("--nocapture")
        .env(CHILD, &root)
        .creation_flags(0x08000000)
        .status().unwrap();
    assert_eq!(status.code(), Some(71));
    assert_eq!(fs::read(root.join("finished.exe")).unwrap(), b"payload");
    assert_eq!(fs::read(&foreign).unwrap(), b"user");
    assert!(active.path.is_file());
    let active_directory = active.path.parent().unwrap().to_owned();
    drop(active);
    assert!(!active_directory.exists());
    // Process shutdown skips directory cleanup. Do not search for or adopt
    // such empty directories during later launches.
    let mut retained = Vec::new();
    for item in fs::read_dir(&root).unwrap() {
        let path = item.unwrap().path();
        if path.is_dir() {
            for entry in fs::read_dir(&path).unwrap() {
                retained.push(entry.unwrap().path());
            }
        } else {
            assert!(path == foreign || path == root.join("finished.exe"));
        }
    }
    assert_eq!(retained.len(), 1, "unexpected remnants: {retained:?}");
    assert_eq!(retained[0].file_name().unwrap(), "keep.txt");
    assert_eq!(fs::read(&retained[0]).unwrap(), b"private");
    fs::remove_dir_all(&root).unwrap();
}
