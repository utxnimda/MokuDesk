//! Share the installer's per-user lock before the host can open a Worker,
//! modify preferences or forward a request to an existing instance.
use std::{
    ffi::OsString,
    fs::{self, File, OpenOptions},
    io,
    os::windows::{
        ffi::OsStringExt,
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    },
    path::{Component, Path, PathBuf},
    ptr::null_mut,
};
use tauri::utils::config::BundleType;
use windows_sys::Win32::{
    Foundation::ERROR_SHARING_VIOLATION,
    Storage::FileSystem::*,
    UI::Shell::{SHGetFolderPathW, CSIDL_LOCAL_APPDATA, SHGFP_TYPE_CURRENT},
};

#[derive(Debug)]
pub(crate) struct Lease {
    _lock: File,
    _directories: Vec<File>,
}

#[derive(Debug, PartialEq)]
enum Refusal {
    Busy,
    Recover,
    Unavailable,
}

pub(crate) fn before_startup(interactive: bool) -> Option<Lease> {
    let refusal = match acquire(tauri::utils::platform::bundle_type(), local_app_data) {
        Ok(lease) => return lease,
        Err(error) => error,
    };
    let (code, message) = match refusal {
        Refusal::Busy => (90, "MokuDesk 正在安装、升级、卸载或恢复。请等待维护结束后重新启动。"),
        Refusal::Recover => (91, "检测到未完成的 MokuDesk 维护。请使用本次维护的可信安装包加 /RECOVER 参数恢复，再启动 MokuDesk。"),
        Refusal::Unavailable => (91, "无法安全检查 MokuDesk 维护状态。请检查本地应用数据目录及其访问权限，不要删除恢复记录。"),
    };
    eprintln!("{message}");
    if interactive {
        rfd::MessageDialog::new()
            .set_title("MokuDesk 暂时无法启动")
            .set_level(rfd::MessageLevel::Error)
            .set_description(message)
            .show();
    }
    std::process::exit(code);
}

// Use the shell location used by NSIS $LOCALAPPDATA even when callers set
// custom data roots or override environment variables.
fn local_app_data() -> io::Result<PathBuf> {
    let mut buffer = [0u16; 260];
    let result = unsafe {
        SHGetFolderPathW(
            null_mut(),
            CSIDL_LOCAL_APPDATA as i32,
            null_mut(),
            SHGFP_TYPE_CURRENT as u32,
            buffer.as_mut_ptr(),
        )
    };
    if result != 0 {
        return Err(io::Error::other("Local AppData unavailable"));
    }
    let end = buffer.iter().position(|&c| c == 0).unwrap_or(0);
    Ok(PathBuf::from(OsString::from_wide(&buffer[..end])))
}

fn acquire(
    bundle: Option<BundleType>,
    local: impl FnOnce() -> io::Result<PathBuf>,
) -> Result<Option<Lease>, Refusal> {
    if !matches!(bundle, Some(BundleType::Nsis)) {
        return Ok(None);
    }
    let root = local().map_err(|_| Refusal::Unavailable)?;
    let maintenance = root.join(".moku-maintenance-MokuDesk");
    let directories = pin_directories(&maintenance).map_err(|_| Refusal::Unavailable)?;

    // OPEN_ALWAYS without truncation. access_mode overrides the write bit
    // required by Rust's create option. Every host has only shared read access.
    let lock = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(false)
        .access_mode(FILE_GENERIC_READ)
        .share_mode(FILE_SHARE_READ)
        .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
        .open(maintenance.join("lock"))
        .map_err(|error| {
            if error.raw_os_error() == Some(ERROR_SHARING_VIOLATION as i32) {
                Refusal::Busy
            } else {
                Refusal::Unavailable
            }
        })?;
    let mut info = BY_HANDLE_FILE_INFORMATION::default();
    if unsafe { GetFileInformationByHandle(lock.as_raw_handle(), &mut info) } == 0
        || info.dwFileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY) != 0
        || info.nNumberOfLinks != 1
    {
        return Err(Refusal::Unavailable);
    }
    // The installer also records the last durable journal boundary in this
    // handle. A missing pending.bin alone cannot prove a clean exit.
    if info.nFileSizeHigh != 0 || info.nFileSizeLow != 0 {
        return Err(Refusal::Recover);
    }
    match fs::symlink_metadata(maintenance.join("pending.bin")) {
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(Some(Lease {
            _lock: lock,
            _directories: directories,
        })),
        _ => Err(Refusal::Recover),
    }
}

fn pin_directories(path: &Path) -> io::Result<Vec<File>> {
    if !path.is_absolute() || path.components().any(|c| c == Component::ParentDir) {
        return Err(io::Error::other("Invalid maintenance path"));
    }
    let mut pins = Vec::new();
    let mut current = PathBuf::new();
    for component in path.components() {
        current.push(component);
        if !matches!(component, Component::Normal(_)) {
            continue;
        }
        if current == path {
            if let Err(error) = fs::create_dir(&current) {
                if error.kind() != io::ErrorKind::AlreadyExists {
                    return Err(error);
                }
            }
        }
        let pin = OpenOptions::new()
            .access_mode(FILE_LIST_DIRECTORY | FILE_READ_ATTRIBUTES)
            .custom_flags(FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT)
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
            .open(&current)?;
        let metadata = pin.metadata()?;
        if !metadata.is_dir() || metadata.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(io::Error::other("Unsafe maintenance directory"));
        }
        pins.push(pin);
    }
    Ok(pins)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, fs::OpenOptions, os::windows::fs::OpenOptionsExt, path::PathBuf};
    use tauri::utils::config::BundleType;

    struct Profile(PathBuf);

    impl Profile {
        fn new() -> Self {
            let path = std::env::temp_dir().join(format!("moku-startup-{}", uuid::Uuid::new_v4()));
            fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn directory(&self) -> PathBuf {
            self.0.join(".moku-maintenance-MokuDesk")
        }

        fn installer_lock(&self) -> std::io::Result<fs::File> {
            OpenOptions::new()
                .read(true)
                .write(true)
                .share_mode(0)
                .open(self.directory().join("lock"))
        }

        fn launch(&self) -> Result<Option<Lease>, Refusal> {
            acquire(Some(BundleType::Nsis), || Ok(self.0.clone()))
        }
    }

    impl Drop for Profile {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    #[test]
    fn portable_and_non_nsis_hosts_do_not_touch_the_installed_profile() {
        for kind in [None, Some(BundleType::Msi)] {
            let lease = acquire(kind, || panic!("unexpected maintenance access")).unwrap();
            assert!(lease.is_none());
        }
    }

    #[test]
    fn both_host_instances_block_an_exclusive_installer_until_the_last_exit() {
        let profile = Profile::new();
        let host = profile.launch().unwrap().unwrap();
        let second = profile.launch().unwrap().unwrap();
        assert_eq!(
            profile.installer_lock().unwrap_err().raw_os_error(),
            Some(32)
        );
        drop(second);
        assert!(profile.installer_lock().is_err());
        drop(host);
        let installer = profile.installer_lock().unwrap();
        assert_eq!(profile.launch().unwrap_err(), Refusal::Busy);
        drop(installer);
        assert!(profile.launch().is_ok());
    }

    #[test]
    fn a_pending_or_unreadable_record_blocks_startup_but_not_repair() {
        let profile = Profile::new();
        fs::create_dir(profile.directory()).unwrap();
        let journal = profile.directory().join("pending.bin");
        fs::write(&journal, b"truncated").unwrap();
        assert_eq!(profile.launch().unwrap_err(), Refusal::Recover);
        assert_eq!(fs::read(&journal).unwrap(), b"truncated");
        let installer = profile.installer_lock().unwrap();
        assert_eq!(profile.launch().unwrap_err(), Refusal::Busy);
        fs::remove_file(&journal).unwrap();
        drop(installer);
        fs::create_dir(&journal).unwrap();
        assert_eq!(profile.launch().unwrap_err(), Refusal::Recover);
        fs::remove_dir(&journal).unwrap();
        assert!(profile.launch().is_ok());
    }

    #[test]
    fn a_nonempty_lock_requires_recovery_even_without_the_pending_journal() {
        let profile = Profile::new();
        fs::create_dir(profile.directory()).unwrap();
        let lock = profile.directory().join("lock");
        fs::write(&lock, b"unfinished").unwrap();
        assert!(!profile.directory().join("pending.bin").exists());
        assert_eq!(profile.launch().unwrap_err(), Refusal::Recover);
        assert_eq!(fs::read(&lock).unwrap(), b"unfinished");
        profile.installer_lock().unwrap().set_len(0).unwrap();
        assert!(profile.launch().is_ok());
    }

    #[test]
    fn invalid_or_aliased_lock_files_are_never_overwritten() {
        let profile = Profile::new();
        fs::create_dir(profile.directory()).unwrap();
        let other = profile.0.join("other");
        fs::write(&other, b"keep").unwrap();
        fs::hard_link(&other, profile.directory().join("lock")).unwrap();
        assert_eq!(profile.launch().unwrap_err(), Refusal::Unavailable);
        assert_eq!(fs::read(&other).unwrap(), b"keep");
        assert_eq!(
            acquire(Some(BundleType::Nsis), || Ok(PathBuf::from("relative"))).unwrap_err(),
            Refusal::Unavailable
        );
    }
}
