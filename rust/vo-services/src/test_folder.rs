//! The tests' folders, which go when the test program ends. Left behind, they came to tens of thousands.

use std::path::{Path, PathBuf};
use std::sync::OnceLock;

static ROOT: OnceLock<PathBuf> = OnceLock::new();

/// The folder this run of the tests keeps its own in.
pub fn root() -> &'static Path {
    ROOT.get_or_init(|| {
        let root = std::env::temp_dir().join(format!("vo-tests-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        // SAFETY: `remove` is an extern "C" function that takes nothing and never unwinds.
        unsafe { libc::atexit(remove) };
        root
    })
}

extern "C" fn remove() {
    if let Some(root) = ROOT.get() {
        let _ = std::fs::remove_dir_all(root);
    }
}
