//! Replacing and removing files so a power cut keeps the old file or the new one whole. The printers' root file system
//! is ext4 with delayed allocation, where a file replaced by a rename without `fsync` can come back empty after a reset,
//! and a rename or removal whose folder wasn't flushed can be undone. This is `installer/runtime/fs_atomic.py`'s
//! `atomic_write_bytes`, `atomic_delete`, and `fsync_directory`.

use std::ffi::CString;
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::Path;

/// Replace `path` with `bytes`: write `.<name>.<pid>.tmp` beside it, made with `mode` and never through a file or link
/// already there, flush it, rename it over `path`, and flush the folder.
pub fn replace(path: &Path, bytes: &[u8], mode: u32) -> io::Result<()> {
    swap(path, bytes, mode)?;
    sync_folder(path)
}

/// [`replace`] without the folder's flush, for a file that is made again anyway: a power cut right after can bring the
/// old one back.
pub fn swap(path: &Path, bytes: &[u8], mode: u32) -> io::Result<()> {
    let name = path
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let temporary = path.with_file_name(format!(".{name}.{}.tmp", std::process::id()));
    // One a power cut left behind under the same process number.
    let _ = fs::remove_file(&temporary);
    let written = (|| {
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(mode)
            .open(&temporary)?;
        // Whatever the umask is.
        file.set_permissions(fs::Permissions::from_mode(mode))?;
        file.write_all(bytes)?;
        file.sync_all()?;
        fs::rename(&temporary, path)
    })();
    if written.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    written
}

/// Remove `path`, which may be missing already, and flush its folder.
pub fn remove(path: &Path) -> io::Result<()> {
    match fs::remove_file(path) {
        Ok(()) => sync_folder(path),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(error) => Err(error),
    }
}

/// Flush the folder `path` is in, so a file made, renamed, or removed in it stays that way after a power cut.
pub fn sync_folder(path: &Path) -> io::Result<()> {
    let folder = match path.parent() {
        Some(folder) if !folder.as_os_str().is_empty() => folder,
        _ => Path::new("."),
    };
    File::open(folder)?.sync_all()
}

/// The bytes free to this user and the bytes in all, on the storage `path` is on.
#[allow(clippy::unnecessary_cast)]
pub fn free_space(path: &Path) -> io::Result<(u64, u64)> {
    let path = CString::new(path.as_os_str().as_bytes())?;
    // SAFETY: a zeroed statvfs is a valid one, which statvfs(3) fills for a NUL-terminated path.
    let mut stat: libc::statvfs = unsafe { std::mem::zeroed() };
    // SAFETY: as above.
    if unsafe { libc::statvfs(path.as_ptr(), &mut stat) } != 0 {
        return Err(io::Error::last_os_error());
    }
    let block = stat.f_frsize as u64;
    Ok((stat.f_bavail as u64 * block, stat.f_blocks as u64 * block))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn folder(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!("vo-common-files-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn a_file_is_replaced_whole_and_nothing_is_left_beside_it() {
        let dir = folder("replace");
        let path = dir.join("settings.json");
        fs::write(&path, "old").unwrap();
        // A temporary file a power cut left under this process number doesn't stop the write.
        fs::write(dir.join(format!(".settings.json.{}.tmp", std::process::id())), "stale").unwrap();
        replace(&path, b"new\n", 0o600).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "new\n");
        assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        let names: Vec<_> = fs::read_dir(&dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name())
            .collect();
        assert_eq!(names, vec![std::ffi::OsString::from("settings.json")]);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_failed_write_leaves_the_file_and_no_temporary() {
        let dir = folder("fails");
        let path = dir.join("missing").join("record.json");
        assert!(replace(&path, b"{}", 0o644).is_err());
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 0);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn removing_a_missing_file_is_fine() {
        let dir = folder("remove");
        let path = dir.join("marker");
        fs::write(&path, "").unwrap();
        remove(&path).unwrap();
        assert!(!path.exists());
        remove(&path).unwrap();
        fs::remove_dir_all(&dir).unwrap();
    }
}
