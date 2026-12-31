//! The shared copy of the temperature presets, whose own list is in Moonraker's database, where both UIs and Fluidd
//! read and write it (openspec/changes/archive/2026-12-27-pair-printers/design.md, "Presets").
//!
//! Moonraker says nothing when that list changes, so it is compared with what it last held each time vo-peers asks
//! ([`crate::share::list`]). Two things a page can't know are caught here. A page that read the list before another
//! printer's change arrived writes the old list back with its own edit, which would undo that change everywhere. And
//! a database put back from an earlier copy, or a new one, has presets that others changed since. A mark in the
//! database, new with each change, tells it from the one this copy goes with.

use std::collections::{BTreeMap, BTreeSet};
use std::os::unix::fs::MetadataExt;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_moonraker::http::{Client, Error};
use vo_screen::data::control::{preset_heater_object, Preset, PresetValue};
use vo_screen::data::heaters::{advertised_max, target_range};

use super::owner::{Answer, Owner, Refused};
use crate::share;
use crate::share::list::{Entry, List, Settled};
use crate::share::shelf::{Home, Shelf};
use crate::share::Owner as _;

/// What paired printers share of the presets, those this printer can't use included.
const SHARED: &str = "/home/qidi/printer_data/valve_oil/presets-shared.json";
/// Fluidd's list, by namespace and key, and the mark beside Valve Oil UI's settings.
const PRESETS: [&str; 2] = ["fluidd", "uiSettings.dashboard.tempPresets"];
const MARK: [&str; 2] = ["valve_oil_ui", "paired_presets"];
const DATABASE: &str = "/server/database/item";
/// What this printer has, for [`Printer`].
const PRINTER: &str = "/printer/objects/query?webhooks=state&gcode=commands&configfile=settings";
/// Klipper's API socket, which it makes again at each start, when its commands and settings can change.
const KLIPPER_SOCKET: &str = "/home/qidi/printer_data/comms/klippy.sock";
/// How many of the lists that others' changes replaced are kept, for a page that writes one back.
const EARLIER: usize = 8;
const WAIT: Duration = Duration::from_secs(5);

/// The presets' owner, as vo-peers asks it.
pub struct Presets(Shelf<Database>);

impl Presets {
    pub fn new() -> Presets {
        let database = Database {
            moonraker: Client::new(&vo_common::net::local(vo_moonraker::URL)),
            read: Mutex::default(),
            printer: Mutex::default(),
        };
        Presets(Shelf::new(database, host(SHARED)))
    }
}

fn answer(answer: share::Answer) -> Answer {
    answer.map_err(|share::Refused(status, message)| Refused::new(status, message))
}

impl Owner for Presets {
    fn changes(&self, log: Option<&str>, after: u64, limit: usize) -> Answer {
        answer(self.0.changes(&share::Ask {
            log: log.unwrap_or("").to_string(),
            after: i64::try_from(after).unwrap_or(i64::MAX),
            limit: Some(limit),
        }))
    }

    fn take(&self, from: &str, changes: Value) -> Answer {
        answer(self.0.take_sent(from, &changes))
    }

    fn questions(&self) -> Answer {
        answer(self.0.questions())
    }

    fn answer(&self, body: &Value) -> Answer {
        answer(self.0.answer_sent(body))
    }
}

/// The list as last read from Moonraker.
#[derive(Default)]
struct Read {
    /// None when the database has no list, unlike one whose last preset was removed.
    presets: Option<Vec<Value>>,
    /// The same with a UUID for each preset, when one had none.
    named: Option<Vec<Value>>,
    mark: Option<String>,
}

struct Database {
    moonraker: Client,
    read: Mutex<Read>,
    /// What the printer has, with the start of Klipper's that said it.
    printer: Mutex<Option<(Option<Start>, Printer)>>,
}

type Start = (u64, i64, i64);

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn klipper_start() -> Option<Start> {
    let socket = std::fs::metadata(host(KLIPPER_SOCKET)).ok()?;
    Some((socket.ino(), socket.ctime(), socket.ctime_nsec()))
}

impl Database {
    /// A value of Moonraker's database, null when it has none, or None without an answer.
    fn get(&self, [namespace, key]: [&str; 2]) -> Option<Value> {
        let path = format!("{DATABASE}?namespace={namespace}&key={key}");
        match self.moonraker.get_json(&path, WAIT) {
            Ok(answer) => Some(answer["result"]["value"].clone()),
            Err(Error::Status(404, _)) => Some(Value::Null),
            Err(_) => None,
        }
    }

    fn put(&self, [namespace, key]: [&str; 2], value: &Value) -> Result<(), String> {
        let body = json!({"namespace": namespace, "key": key, "value": value});
        let put = self.moonraker.post_json(DATABASE, Some(&body), WAIT);
        put.map(|_| ())
            .map_err(|error| format!("The presets couldn't be saved: {error}"))
    }

    /// Fluidd's list, as in [`Read`]; None without an answer, and for one that isn't a list of presets, which is left
    /// alone.
    fn presets(&self) -> Option<Option<Vec<Value>>> {
        match self.get(PRESETS)? {
            Value::Null => Some(None),
            Value::Array(presets) => presets.iter().all(Value::is_object).then_some(Some(presets)),
            _ => None,
        }
    }
}

/// Give each preset a UUID in place of an ID that isn't one, such as Fluidd's numbers, or that another preset has.
/// `ids` keeps which one each got, as a page that still has the number can write it back. Answers whether any did.
fn name(presets: &mut [Value], ids: &mut Map<String, Value>) -> bool {
    let own = |preset: &Value| {
        let id = preset["id"].as_str().filter(|id| share::uuid_bytes(id).is_some());
        id.map(str::to_string)
    };
    let mut taken: BTreeSet<String> = presets.iter().filter_map(own).collect();
    let mut seen = BTreeSet::new();
    let mut named = false;
    for preset in presets.iter_mut() {
        if own(preset).is_some_and(|id| seen.insert(id)) {
            continue;
        }
        let was = preset["id"].to_string();
        // Fluidd's list can have a number twice.
        let id = (1..)
            .find_map(|count| {
                let id = ids
                    .entry(format!("{was} {count}"))
                    .or_insert_with(|| json!(share::uuid()));
                id.as_str().filter(|id| !taken.contains(*id)).map(str::to_string)
            })
            .unwrap_or_default();
        taken.insert(id.clone());
        seen.insert(id.clone());
        preset["id"] = json!(id);
        named = true;
    }
    named
}

fn entry(preset: &Value) -> Entry {
    let mut value = preset.clone();
    let id = value.as_object_mut().and_then(|fields| fields.shift_remove("id"));
    Entry {
        id: id.as_ref().and_then(Value::as_str).unwrap_or("").to_string(),
        value,
    }
}

fn preset(entry: &Entry) -> Value {
    let mut preset = json!({"id": entry.id});
    for (name, value) in entry.value.as_object().into_iter().flatten() {
        preset[name] = value.clone();
    }
    preset
}

/// Tell a page that wrote back what it read before others' changes arrived from an operator who undid them. The page
/// made an edit of its own too, and nothing that arrived since it read the list is left.
fn look_for_an_old_page(list: &mut List, now: &[Entry]) {
    let map = |list: &[Entry]| -> BTreeMap<String, Value> {
        list.iter()
            .map(|entry| (entry.id.clone(), entry.value.clone()))
            .collect()
    };
    let (held, is) = (map(&list.last()), map(now));
    if is == held {
        return;
    }
    let Some(Value::Array(earlier)) = list.own.shift_remove("earlier") else {
        return;
    };
    let earlier: Vec<Vec<Entry>> = earlier
        .iter()
        .map(|list| list.as_array().into_iter().flatten().map(entry).collect())
        .collect();
    if earlier.iter().any(|was| was == now) {
        return;
    }
    // The oldest it can be, as a later one has some of what arrived, which would look removed.
    let old = earlier.iter().rev().find(|was| {
        let was = map(was);
        let mut arrived = held
            .keys()
            .chain(was.keys())
            .filter(|id| held.get(*id) != was.get(*id))
            .peekable();
        arrived.peek().is_some() && arrived.all(|id| is.get(id) != held.get(id))
    });
    if let Some(old) = old {
        list.written_back(old);
    }
}

impl Home for Database {
    const KIND: &'static str = "presets";
    const MOST: usize = usize::MAX;

    fn read(&self, list: &mut List) -> Option<(Vec<Entry>, bool)> {
        let presets = self.presets()?;
        let mark = self.get(MARK)?.as_str().map(str::to_string);
        let mut named = presets.clone().unwrap_or_default();
        let mut ids = match list.own.get("ids") {
            Some(Value::Object(ids)) => ids.clone(),
            _ => Map::new(),
        };
        let renamed = name(&mut named, &mut ids);
        if renamed {
            list.own.insert("ids".into(), ids.into());
        }
        let now: Vec<Entry> = named.iter().map(entry).collect();
        let put_back = list.earlier(mark.as_deref()) || presets.is_none();
        if !put_back {
            look_for_an_old_page(list, &now);
        }
        *lock(&self.read) = Read {
            presets,
            named: renamed.then_some(named),
            mark,
        };
        Some((now, put_back))
    }

    fn changed(&self, list: &mut List, there: Option<&[Entry]>) {
        list.mark(lock(&self.read).mark.as_deref());
        if let Some(there) = there {
            let earlier = list.own.entry("earlier").or_insert_with(|| json!([]));
            if let Value::Array(earlier) = earlier {
                earlier.insert(0, there.iter().map(preset).collect());
                earlier.truncate(EARLIER);
            }
        }
    }

    fn saved(&self, list: &mut List) {
        let mut read = lock(&self.read);
        if let Some(named) = read.named.take() {
            if self.presets().as_ref() == Some(&read.presets) && self.put(PRESETS, &json!(named)).is_ok() {
                read.presets = Some(named);
            }
        }
        if let Some(mark) = list.to_mark(read.mark.as_deref()) {
            if self.put(MARK, &json!(mark)).is_err() {
                return;
            }
            read.mark = Some(mark);
        }
        list.marked();
    }

    fn ready(&self) -> bool {
        let start = klipper_start();
        let mut printer = lock(&self.printer);
        if start.is_some() && printer.as_ref().is_some_and(|(said, _)| *said == start) {
            return true;
        }
        let answer = self.moonraker.get_json(PRINTER, 2 * WAIT).ok();
        match answer.as_ref().and_then(Printer::parse) {
            Some(now) => *printer = Some((start, now)),
            None => return false,
        }
        true
    }

    fn fits(&self, value: &Value) -> bool {
        let printer = lock(&self.printer);
        value["values"].is_object() && printer.as_ref().is_none_or(|(_, printer)| printer.fits(value))
    }

    fn alike(&self, one: &Value, other: &Value) -> bool {
        let name = |preset: &Value| preset["name"].as_str().map(|name| name.trim().to_string());
        name(one).is_some_and(|name| !name.is_empty()) && name(one) == name(other)
    }

    fn replace(&self, _now: &[Entry], settled: &Settled) -> Result<bool, String> {
        let read = lock(&self.read);
        if self.presets().as_ref() != Some(&read.presets) {
            return Ok(false);
        }
        let next: Value = settled.list.iter().map(|(_, entry)| preset(entry)).collect();
        self.put(PRESETS, &next).map(|()| true)
    }

    fn shown(&self, entry: &Entry) -> Value {
        preset(entry)
    }
}

/// What this printer can use, from Klipper's settings and commands.
struct Printer {
    /// Its heaters, fans, and the temperatures QIDI advertises for it.
    settings: Map<String, Value>,
    commands: BTreeSet<String>,
}

impl Printer {
    /// From Moonraker's answer to [`PRINTER`]; None while Klipper isn't ready, when it has only a few of its commands.
    fn parse(answer: &Value) -> Option<Printer> {
        let status = &answer["result"]["status"];
        if status["webhooks"]["state"] != "ready" {
            return None;
        }
        Some(Printer {
            settings: status["configfile"]["settings"]
                .as_object()?
                .iter()
                .filter(|(name, _)| {
                    [
                        "extruder",
                        "heater_",
                        "temperature_fan ",
                        "fan_generic ",
                        "gcode_macro _vo_printer",
                    ]
                    .iter()
                    .any(|section| name.starts_with(section))
                })
                .map(|(name, section)| (name.clone(), section.clone()))
                .collect(),
            commands: status["gcode"]["commands"]
                .as_object()?
                .keys()
                .map(|command| command.to_uppercase())
                .collect(),
        })
    }

    /// Whether `preset` can be used here: its heaters and fans are there, their targets are within what both UIs set,
    /// and Klipper knows its G-code's commands.
    fn fits(&self, preset: &Value) -> bool {
        let presets = Preset::list(&json!([preset]));
        let [preset] = &presets[..] else { return false };
        preset
            .values
            .iter()
            .filter(|value| value.active)
            .all(|value| self.takes(value))
            && preset
                .gcode
                .lines()
                .filter_map(command)
                .all(|command| self.commands.contains(&command))
    }

    fn takes(&self, value: &PresetValue) -> bool {
        let short = value.name.rsplit(' ').next().unwrap_or(&value.name);
        let object = match value.kind.as_str() {
            "heater" => preset_heater_object(&value.name),
            "fan" => format!("temperature_fan {short}"),
            "fan_speed" => format!("fan_generic {short}"),
            _ => return false,
        }
        .to_lowercase();
        let Some(section) = self.settings.get(&object) else {
            return false;
        };
        if value.kind == "fan_speed" || value.value == 0.0 {
            return true;
        }
        let range = target_range(Some(section), advertised_max(&self.settings, &object), value.value);
        (range.min..=range.max).contains(&value.value)
    }
}

/// The command a line of G-code starts with, as Klipper reads it; None for a line with nothing to run.
fn command(line: &str) -> Option<String> {
    let line = line.split(';').next().unwrap_or("").trim().to_uppercase();
    if line.is_empty() {
        return None;
    }
    let letters = line
        .find(|character: char| !(character.is_ascii_uppercase() || character == '_'))
        .unwrap_or(line.len());
    let (name, rest) = line.split_at(letters);
    let number = rest
        .split(|character: char| character.is_ascii_uppercase() || character == '*')
        .next()
        .and_then(|number| number.split_whitespace().next())
        // A name's own number follows it at once, as in M106. One after a space belongs to a letter alone, as in G 28.
        .filter(|_| name.len() == 1 || !rest.starts_with(char::is_whitespace))
        .unwrap_or("");
    Some(format!("{name}{number}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use vo_screen::data::control::AUX_FAN;

    /// A Max 4 without a Box.
    fn printer() -> Printer {
        let answer = json!({"result": {"status": {
        "webhooks": {"state": "ready"},
        "gcode": {"commands": {"M106": {}, "M141": {}, "G28": {}, "SET_FAN_SPEED": {}, "M117": {}}},
        "configfile": {"settings": {
            "extruder": {"min_temp": 0, "max_temp": 375},
            "heater_bed": {"min_temp": -100, "max_temp": 125},
            "heater_generic chamber": {"min_temp": -100, "max_temp": 68, "target_min_temp": 20},
            "temperature_fan board": {"min_temp": 0, "max_temp": 80},
            "fan_generic auxiliary_cooling_fan": {},
            "fan_generic chamber_circulation_fan": {},
            "stepper_x": {},
            "gcode_macro _vo_printer": {"variable_advertised_nozzle_max_temp": "370",
                                        "variable_advertised_bed_max_temp": "120",
                                        "variable_advertised_chamber_max_temp": "65"},
        }}}}});
        Printer::parse(&answer).unwrap()
    }

    fn fits(values: Value, gcode: &str) -> bool {
        printer().fits(&json!({"name": "PLA", "values": values, "gcode": gcode}))
    }

    fn heater(name: &str, value: f64) -> Value {
        json!({name: {"value": value, "type": "heater", "active": true}})
    }

    #[test]
    fn a_preset_fits_with_its_heaters_and_fans_and_targets_in_reach() {
        for (name, highest) in [("extruder", 370.0), ("heater_bed", 120.0), ("chamber", 65.0)] {
            assert!(fits(heater(name, highest), ""), "{name}");
            assert!(!fits(heater(name, highest + 1.0), ""), "{name}");
            assert!(fits(heater(name, 0.0), ""), "{name} off");
        }
        assert!(fits(heater("heater_generic chamber", 60.0), ""));
        assert!(!fits(heater("chamber", 10.0), ""), "below what it takes");
        assert!(!fits(heater("heater_box1", 45.0), ""));
        let unticked = json!({"heater_box1": {"value": 45, "type": "heater", "active": false}});
        assert!(fits(unticked, ""), "one that isn't set doesn't matter");
        let fan = |name: &str, kind: &str, value: i64| json!({name: {"value": value, "type": kind, "active": true}});
        assert!(fits(fan("board", "fan", 40), ""));
        assert!(!fits(fan("board", "fan", 90), ""));
        assert!(!fits(fan("chamber_fan", "fan", 40), ""));
        assert!(fits(fan(AUX_FAN, "fan_speed", 50), ""));
        assert!(fits(fan("fan_generic chamber_circulation_fan", "fan_speed", 25), ""));
        assert!(!fits(fan("auxiliary_cooling_fan2", "fan_speed", 50), ""));
    }

    #[test]
    fn a_preset_fits_when_klipper_has_the_commands_its_gcode_starts_lines_with() {
        for gcode in [
            "",
            "\n  ; only a comment\n",
            "M106 P2 S128 ; aux\nset_fan_speed FAN=x SPEED=0.5",
            "G28X0",
            "g 28",
            "M117 10 minutes",
        ] {
            assert!(fits(json!({}), gcode), "{gcode}");
        }
        for gcode in ["MY_MACRO", "M106 S1\nM1061", "SET_FAN_SPEED2 FAN=x", "{% if x %}"] {
            assert!(!fits(json!({}), gcode), "{gcode}");
        }
    }

    #[test]
    fn klipper_says_what_it_has_only_while_it_is_ready() {
        assert!(
            Printer::parse(&json!({"result": {"status": {"webhooks": {"state": "startup"},
            "gcode": {"commands": {}}, "configfile": {"settings": {}}}}}))
            .is_none()
        );
    }

    #[test]
    fn a_number_gets_one_uuid_for_good() {
        let own = share::uuid();
        let list = |ids: &[Value]| -> Vec<Value> { ids.iter().map(|id| json!({"id": id, "name": "x"})).collect() };
        let mut ids = Map::new();
        let mut first = list(&[json!(3), json!(own), json!(3), json!(own), json!("pla")]);
        assert!(name(&mut first, &mut ids));
        let given: BTreeSet<&str> = first.iter().map(|preset| preset["id"].as_str().unwrap()).collect();
        assert_eq!(given.len(), 5);
        assert!(given.iter().all(|id| share::uuid_bytes(id).is_some()));
        assert_eq!(first[1]["id"], json!(own));
        assert!(!name(&mut first.clone(), &mut ids), "nothing is left to name");
        // A page that read the list before writes the numbers back.
        let mut again = list(&[json!(3), json!(own), json!(3)]);
        assert!(name(&mut again, &mut ids));
        assert_eq!(again[..], first[..3]);
        // Fluidd gives the number to another preset, and the first one is still there.
        let mut beside = vec![first[0].clone(), json!({"id": 3, "name": "x"})];
        name(&mut beside, &mut ids);
        assert_ne!(beside[0]["id"], beside[1]["id"]);
    }

    #[test]
    fn a_preset_keeps_what_fluidd_reads() {
        let saved = json!({"id": share::uuid(), "name": "PLA", "values": {}, "gcode": "G28", "other": 1});
        assert_eq!(preset(&entry(&saved)), saved);
        assert!(entry(&saved).value.get("id").is_none());
    }

    #[test]
    fn a_page_from_before_a_change_arrived_undoes_only_its_own() {
        let log = share::Log::default();
        let alike = |_: &Value, _: &Value| false;
        let item = |number: usize, name: &str| Entry {
            id: format!("{number:08}-0000-4000-8000-000000000000"),
            value: json!({"name": name, "values": {}}),
        };
        let was = vec![item(1, "PLA"), item(2, "ABS")];
        let arrived = vec![item(1, "PLA 220"), item(2, "ABS"), item(3, "TPU")];
        let shared = || {
            let mut list = List::default();
            list.noticed(&log, "", &was, &alike, "", false);
            list.noticed(&log, "", &arrived, &alike, "", false);
            let was: Value = was.iter().map(preset).collect();
            list.own.insert("earlier".into(), json!([was]));
            list
        };
        let look = |now: &[Entry]| {
            let mut list = shared();
            let place = list.place().1;
            look_for_an_old_page(&mut list, now);
            list.noticed(&log, "", now, &alike, "", false);
            list.place().1 - place
        };
        assert_eq!(look(&arrived), 0);
        // The page renamed a preset in its old list: that is the one change.
        assert_eq!(look(&[item(1, "PLA"), item(2, "ABS 270")]), 1);
        // It changed the one that arrived changed, which is the later change.
        assert_eq!(look(&[item(1, "PLA 230"), item(2, "ABS")]), 1);
        // It moved one, which is no change to the others.
        assert_eq!(look(&[item(2, "ABS"), item(1, "PLA")]), 0);
        // An operator who sees the new list undoes all of it, or a part.
        assert_eq!(look(&was), 2);
        assert_eq!(look(&[item(1, "PLA 220"), item(2, "ABS")]), 1);
    }
}
