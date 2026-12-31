//! Valve Oil's services' Moonraker client.
//!
//! - [`rpc`]: JSON-RPC 2.0 over Moonraker's Unix socket, each message ended by ETX (0x03), with calls out and
//!   requests and notifications in, as the agent QIDI's components call. [`rpc::KlipperLink`] asks Klipper's API socket,
//!   as vo-status does for the live accelerometer and when Moonraker doesn't answer.
//! - [`http`]: Moonraker's HTTP API on the loopback.
//! - [`status`]: merging status updates into what was known, as QIDI's Klipper sends them.

use std::os::unix::fs::MetadataExt;

pub mod http;
pub mod rpc;
pub mod status;

/// Moonraker's Unix socket on the printer.
pub const SOCKET: &str = "/home/qidi/printer_data/comms/moonraker.sock";
/// Klipper's API socket on the printer.
pub const KLIPPER_SOCKET: &str = "/home/qidi/printer_data/comms/klippy.sock";
/// Moonraker's HTTP API on the printer.
pub const URL: &str = "http://127.0.0.1:7125";

/// What tells Klipper's starts apart: its socket's inode and change time, as Klipper removes the socket and makes it
/// again at each, a RESTART or FIRMWARE_RESTART among them (`webhooks.py`). None without one.
pub fn klipper_start() -> Option<(u64, i64, i64)> {
    let socket = std::fs::metadata(vo_common::paths::host(KLIPPER_SOCKET)).ok()?;
    Some((socket.ino(), socket.ctime(), socket.ctime_nsec()))
}
