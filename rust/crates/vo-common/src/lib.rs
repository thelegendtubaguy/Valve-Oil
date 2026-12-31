//! What Valve Oil's services share. Each module stands in for a piece the Python services each carried a copy of.

pub mod clock;
pub mod command;
pub mod device;
pub mod files;
pub mod jobs;
pub mod listen;
pub mod net;
pub mod notify;
pub mod paths;
pub mod plates;
pub mod pyjson;
pub mod pytext;
pub mod random;
pub mod root;
pub mod signals;
pub mod tz;

use std::sync::{Mutex, MutexGuard, PoisonError};

/// Lock `mutex`. What a thread that panicked left is taken as it is, as only tests unwind.
pub fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}
