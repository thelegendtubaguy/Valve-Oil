//! What this printer tells of itself: its name, model, release, and color, and what it's doing.
//!
//! Moonraker is asked only when someone wants to know, and its answer serves for a while, so an unpaired printer with
//! no page open asks nothing.

use std::net::Ipv4Addr;
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::paths::host;
use vo_common::{clock, jobs, net};

use super::web::{Error, Web};
use super::{group, queue};

const STATUS: &str = "/home/qidi/printer_data/.vo_status.json";
/// The macros the installer put in Klipper's configuration, which carry the release.
const MACRO_GLOBALS: &str = "/home/qidi/printer_data/config/vo-macros/globals.cfg";
const INTERFACES: &str = "/sys/class/net";
const WAIT: Duration = Duration::from_secs(5);
/// How long an answer serves, in seconds.
const NAMES_SERVE: f64 = 60.0;
const DOING_SERVES: f64 = 3.0;

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Own {
    pub name: String,
    /// The installer's ID for the model, such as `max4`.
    pub model: String,
    pub version: String,
    pub color: Option<String>,
    /// `printing`, `paused`, `klipper` while Klipper isn't ready, or `idle`; None while Moonraker doesn't answer.
    pub state: Option<&'static str>,
    pub progress: Option<f64>,
    /// How many prints wait in its queue ([`queue::brief`]), or null.
    pub queue: Value,
    /// Whether the spools are kept in the library on this printer.
    pub spools: bool,
}

impl Own {
    /// Whether a print runs or is paused.
    pub fn prints(&self) -> bool {
        matches!(self.state, Some("printing" | "paused"))
    }
}

#[derive(Default)]
struct Known {
    own: Own,
    named: Option<Instant>,
    seen: Option<Instant>,
    addresses: Vec<Ipv4Addr>,
    looked: Option<Instant>,
}

pub struct Printer {
    web: Web,
    moonraker: String,
    /// Held while Moonraker is asked, so callers that come together ask once.
    asking: Mutex<()>,
    known: Mutex<Known>,
}

fn stale(at: Option<Instant>, seconds: f64) -> bool {
    at.is_none_or(|at| at.elapsed() >= clock::seconds(seconds))
}

impl Printer {
    pub fn new(web: Web) -> Printer {
        let known = Known {
            own: Own {
                spools: true,
                ..Own::default()
            },
            ..Known::default()
        };
        Printer {
            web,
            moonraker: net::local(vo_moonraker::URL).into_owned(),
            asking: Mutex::default(),
            known: Mutex::new(known),
        }
    }

    fn lock(&self) -> MutexGuard<'_, Known> {
        self.known.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// What was last read.
    pub fn last(&self) -> Own {
        self.lock().own.clone()
    }

    #[cfg(test)]
    pub fn set_model(&self, model: &str) {
        self.lock().own.model = model.into();
    }

    #[cfg(test)]
    pub fn set_state(&self, state: &'static str) {
        self.lock().own.state = Some(state);
    }

    /// Read again what has served long enough.
    pub fn read(&self) -> Own {
        #[cfg(test)]
        if self.web.net.is_some() {
            return self.last();
        }
        let _asking = self.asking.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let (mut own, named, seen) = {
            let known = self.lock();
            (known.own.clone(), known.named, known.seen)
        };
        let (names, doing) = (stale(named, NAMES_SERVE), stale(seen, DOING_SERVES));
        if names {
            self.names(&mut own);
        }
        if doing {
            (own.state, own.progress, own.queue) = self.doing();
        }
        let mut known = self.lock();
        known.own = own.clone();
        if names {
            known.named = Some(Instant::now());
        }
        if doing {
            known.seen = Some(Instant::now());
        }
        own
    }

    /// This printer's addresses, which may have changed a few seconds ago.
    pub fn addresses(&self) -> Vec<Ipv4Addr> {
        #[cfg(test)]
        if let Some(net) = &self.web.net {
            return vec![net.address()];
        }
        let mut known = self.lock();
        if stale(known.looked, DOING_SERVES) {
            known.addresses = addresses();
            known.looked = Some(Instant::now());
        }
        known.addresses.clone()
    }

    /// Whether the printer does nothing a large read or an update check would disturb, asked now.
    pub fn idle(&self) -> bool {
        self.doing().0 == Some("idle")
    }

    /// GET `path` of this printer's Moonraker.
    pub fn get(&self, path: &str) -> Result<Value, Error> {
        self.web.get_local(&format!("{}{path}", self.moonraker), &[], WAIT)
    }

    fn names(&self, own: &mut Own) {
        let status = jobs::read_json(&host(STATUS), 256 * 1024).unwrap_or_default();
        own.model = group::text(&status["printer"]["id"]);
        own.version = version().unwrap_or_default();
        let model = group::text(&status["printer"]["name"]);
        let default = model.strip_prefix("QIDI ").unwrap_or(&model);
        if let Some(name) = self.setting("fluidd", "uiSettings.general.instanceName") {
            own.name = group::text(&name);
        }
        if own.name.is_empty() {
            own.name = default.to_string();
        }
        if let Some(color) = self.setting("valve_oil_ui", "identity.color") {
            own.color = color.as_str().and_then(color_from);
        }
        if let Ok(info) = self.get("/server/info") {
            if let Some(components) = info["result"]["components"].as_array() {
                own.spools = components.contains(&json!("vo_spool_library"));
            }
        }
    }

    /// A value of Moonraker's database, null when it has none, or None without an answer.
    fn setting(&self, namespace: &str, key: &str) -> Option<Value> {
        match self.get(&format!("/server/database/item?namespace={namespace}&key={key}")) {
            Ok(answer) => Some(answer["result"]["value"].clone()),
            Err(Error::Status(..)) => Some(Value::Null),
            Err(Error::Away(_)) => None,
        }
    }

    fn doing(&self) -> (Option<&'static str>, Option<f64>, Value) {
        const OBJECTS: &str = "webhooks=state&print_stats=state&virtual_sdcard=progress&display_status=progress\
                               &vo_print_queue=entries,waiting";
        let status = match self.get(&format!("/printer/objects/query?{OBJECTS}")) {
            Ok(answer) => answer["result"]["status"].clone(),
            // Moonraker answers an error while Klipper isn't connected.
            Err(Error::Status(..)) => return (Some("klipper"), None, Value::Null),
            Err(Error::Away(_)) => return (None, None, Value::Null),
        };
        // As both UIs read it: the slicer's own progress when it sends it, else the file's.
        let progress = ["display_status", "virtual_sdcard"]
            .iter()
            .filter_map(|object| status[object]["progress"].as_f64())
            .find(|progress| *progress > 0.0)
            .unwrap_or(0.0)
            .clamp(0.0, 1.0);
        // As the pages show it, so they aren't sent every step.
        let progress = (progress * 100.0).round() / 100.0;
        let (state, progress) = match (
            status["webhooks"]["state"].as_str(),
            status["print_stats"]["state"].as_str(),
        ) {
            (Some(state), _) if state != "ready" => (Some("klipper"), None),
            (_, Some("printing")) => (Some("printing"), Some(progress)),
            (_, Some("paused")) => (Some("paused"), Some(progress)),
            _ => (Some("idle"), None),
        };
        (state, progress, queue::brief(&status["vo_print_queue"]))
    }
}

/// `#rrggbb`, or None for anything else.
pub fn color_from(text: &str) -> Option<String> {
    let digits = text.strip_prefix('#')?;
    let color = digits.len() == 6 && digits.bytes().all(|digit| digit.is_ascii_hexdigit());
    color.then(|| text.to_ascii_lowercase())
}

/// The installed release.
fn version() -> Option<String> {
    let globals = std::fs::read_to_string(host(MACRO_GLOBALS)).ok()?;
    let value = globals
        .lines()
        .find_map(|line| line.strip_prefix("variable_package_version:"))?;
    Some(group::text(&json!(value.trim().trim_matches(['"', '\'']))))
}

/// This printer's own addresses on its networks.
pub fn addresses() -> Vec<Ipv4Addr> {
    let mut interfaces = vec!["wlan0".to_string(), "eth0".to_string()];
    // A VPN's interface has a name of its own.
    if let Ok(entries) = std::fs::read_dir(host(INTERFACES)) {
        for name in entries.flatten().take(32) {
            let name = name.file_name().to_string_lossy().into_owned();
            if !interfaces.contains(&name) {
                interfaces.push(name);
            }
        }
    }
    interfaces
        .iter()
        .filter_map(|interface| net::ipv4_address(interface).ok())
        .filter(|address| super::web::allowed(*address))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_color_is_a_color() {
        assert_eq!(color_from("#FF8800"), Some("#ff8800".into()));
        for text in ["", "ff8800", "#ff88", "#ff880g", "#ff88001", "url(x)"] {
            assert_eq!(color_from(text), None, "{text}");
        }
    }
}
