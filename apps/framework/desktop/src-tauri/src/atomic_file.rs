//! Single-file JSON persistence. Store-level publication and recovery remain with the caller.
use serde::Serialize;
use std::{fs, io::Write, path::Path};

pub fn write_json(path: &Path, value: &impl Serialize, prefix: &str) -> Result<(), String> {
    let parent = path.parent().ok_or("Invalid destination path")?;
    let bytes = serde_json::to_vec_pretty(value).map_err(|e| e.to_string())?;
    fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    let temporary = parent.join(format!("{prefix}-{}.tmp", uuid::Uuid::new_v4()));
    // Never remove a colliding path when exclusive creation itself fails.
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)
        .map_err(|e| e.to_string())?;
    let result = file.write_all(&bytes).and_then(|()| file.sync_all());
    drop(file);
    let result = result
        .map_err(|e| e.to_string())
        .and_then(|()| replace_file(&temporary, path));
    if let Err(error) = result {
        if let Err(cleanup) = fs::remove_file(&temporary) {
            if cleanup.kind() != std::io::ErrorKind::NotFound {
                return Err(format!(
                    "{error} (temporary file cleanup failed: {cleanup})"
                ));
            }
        }
        return Err(error);
    }
    Ok(())
}

pub fn replace_file(from: &std::path::Path, to: &std::path::Path) -> Result<(), String> {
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
