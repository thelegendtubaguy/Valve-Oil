//! The support bundle's line about QIDI's RS-485 Box, which Valve Oil doesn't support and nobody has reported yet.
//!
//! It connects through a USB-to-RS-485 adapter rather than running Klipper over USB. Klipper's `box485` asks it who it is,
//! and QIDI's own saved its ID, so what the one counted or the other saved is proof. The adapter alone isn't, as its chip
//! is in many other USB devices. Reads Klipper's status, saved_variables.cfg, and the adapter's name, and never opens a
//! serial port.

use std::fs;

use serde_json::Value;

use super::live;
use super::util::host;

/// Where QIDI's `[box485]` looks for the adapter on every printer.
const ADAPTER: &str = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0";
const SAVED_VARIABLES: &str = "/home/qidi/printer_data/config/saved_variables.cfg";

/// The line, when an RS-485 Box is or was connected, or a device is where its adapter would be.
pub fn line() -> Option<String> {
    let answered = live::objects(&["box485"])
        .ok()
        .and_then(|read| connected(read.get("box485")?));
    let saved = fs::read_to_string(host(SAVED_VARIABLES)).map_or(0, |text| saved_devices(&text));
    let adapter = host(ADAPTER).symlink_metadata().is_ok();
    describe(answered, saved, adapter).map(|found| format!("RS-485 QIDI Box: {found}"))
}

fn describe(answered: Option<String>, saved: usize, adapter: bool) -> Option<String> {
    if let Some(what) = answered {
        return Some(format!("connected, not supported by Valve Oil; {what}"));
    }
    if saved > 0 {
        let now = if adapter {
            "its USB adapter is connected, but nothing answers on it"
        } else {
            "not connected now"
        };
        return Some(format!(
            "seen earlier, not supported by Valve Oil; saved_variables.cfg has the ID of {}; {now}",
            devices(saved)
        ));
    }
    adapter.then(|| {
        "not confirmed; a CH340 USB serial adapter (1a86) is connected, the kind an RS-485 Box uses, but nothing \
         answered as a Box, and many other USB devices have that chip"
            .to_string()
    })
}

fn devices(count: usize) -> String {
    format!("{count} device{}", if count == 1 { "" } else { "s" })
}

/// What answered Klipper's `box485`, by its status; None when nothing has.
fn connected(status: &Value) -> Option<String> {
    let boxes = status["box_count"].as_u64().unwrap_or(0);
    let buffer = status["buffer"].as_object().is_some_and(|buffer| !buffer.is_empty());
    let mut found = Vec::new();
    if boxes > 0 {
        found.push(format!("{boxes} Box{}", if boxes == 1 { "" } else { "es" }));
    }
    if buffer {
        found.push("a buffer".to_string());
    }
    (!found.is_empty()).then(|| format!("{} answered", found.join(" and ")))
}

/// How many RS-485 devices' chip IDs QIDI's `box485` saved, `box0_mcu_id` to `box3_mcu_id`, which it does once a device
/// has answered it. Its BOX_CLEAR_MCU_IDS saves `0` for each, so only a whole chip ID counts.
fn saved_devices(text: &str) -> usize {
    text.lines()
        .filter_map(|line| line.split_once(['=', ':']))
        .filter(|(name, value)| {
            let slot = name
                .trim()
                .strip_prefix("box")
                .and_then(|rest| rest.strip_suffix("_mcu_id"));
            let id = value.trim().trim_matches(['\'', '"']);
            slot.is_some_and(|slot| !slot.is_empty() && slot.bytes().all(|byte| byte.is_ascii_digit()))
                && id.len() == 24
                && id.bytes().all(|byte| byte.is_ascii_hexdigit())
        })
        .count()
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn nothing_is_said_without_a_sign_of_an_rs485_box() {
        assert_eq!(connected(&json!({"box_count": 0, "boxes": [], "buffer": {}})), None);
        // What QIDI's BOX_CLEAR_MCU_IDS saves (issue #479), and a USB Box's settings.
        let text = "[Variables]\nbox0_mcu_id = '0'\nbox1_mcu_id = ''\nbox_count = 1\nfilament_slot0 = 'QFA00'\n";
        assert_eq!(saved_devices(text), 0);
        assert_eq!(describe(None, 0, false), None);
    }

    #[test]
    fn a_box_that_answered_counts_and_its_adapter_alone_does_not() {
        let box_and_buffer = connected(&json!({"box_count": 2, "boxes": [], "buffer": {"online": true}}));
        assert_eq!(
            describe(box_and_buffer, 2, true).unwrap(),
            "connected, not supported by Valve Oil; 2 Boxes and a buffer answered"
        );
        let saved = saved_devices("[Variables]\nbox0_mcu_id = 'b0b1b2b3b4b5b6b7b8b9babb'\n");
        assert_eq!(
            describe(None, saved, false).unwrap(),
            "seen earlier, not supported by Valve Oil; saved_variables.cfg has the ID of 1 device; not connected now"
        );
        assert!(describe(None, 0, true).unwrap().starts_with("not confirmed; a CH340"));
    }
}
