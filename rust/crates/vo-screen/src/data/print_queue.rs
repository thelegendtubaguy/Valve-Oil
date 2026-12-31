//! The prints waiting for the build plate (`installer/klipper/extras/print_queue.py`), which Klipper keeps and starts,
//! and the changes both UIs send it: VO UI's `state/print-queue.ts` and `state/print-queue-needs.ts`. Nothing starts
//! from the queue until the operator says that the plate is clear.

use super::commands::Call;
use super::files::PrintChoice;
use super::format;
use super::i18n::Language;
use super::job::{print_key, split_key, FileMeta, Job};
use super::printer::Printer;
use super::qbox::{self, slot_label, EXTERNAL_SLOT};
use super::queue_text;
use super::spool_needs::{grams_by_slot, spool_needs, Need, Needs, Short, Spools};
use super::state::State;
use crate::gfx::color::Color;
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::rc::Rc;

pub const OBJECT: &str = "vo_print_queue";
/// The start's `id` for the print that started last.
pub const LAST: &str = "last";
/// How many copies of a print the queue holds, as Klipper's `MAX_COPIES`.
pub const MAX_COPIES: u32 = 100;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Problem {
    FileMissing,
    FileChanged,
    BoxOn,
    BoxOff,
}

impl Problem {
    fn parse(v: &Value) -> Option<Problem> {
        Some(match v.as_str()? {
            "file_missing" => Problem::FileMissing,
            "file_changed" => Problem::FileChanged,
            "box_on" => Problem::BoxOn,
            "box_off" => Problem::BoxOff,
            _ => return None,
        })
    }

    pub fn text(self, language: Language) -> String {
        let key = match self {
            Problem::FileMissing => "problem.file_missing",
            Problem::FileChanged => "problem.file_changed",
            Problem::BoxOn => "problem.box_on",
            Problem::BoxOff => "problem.box_off",
        };
        queue_text::text(language, key, &[])
    }
}

/// What a tool's slot held when the print was queued.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Filament {
    pub kind: String,
    pub name: String,
    pub vendor: String,
    pub color: Option<Color>,
}

impl Filament {
    /// `filamentName`: "Polymaker PETG", or its type.
    pub fn label(&self) -> String {
        let parts: Vec<&str> =
            [self.vendor.as_str(), self.name.as_str()].into_iter().filter(|s| !s.is_empty()).collect();
        if parts.is_empty() {
            self.kind.clone()
        } else {
            parts.join(" ")
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Queued {
    /// [`LAST`] for the last print.
    pub id: String,
    pub file: String,
    /// The plate it prints, of a file with several.
    pub plate: Option<u64>,
    pub copies: u32,
    /// The slot each tool would print from now, None for one still to be chosen.
    pub slots: BTreeMap<u32, Option<usize>>,
    pub filaments: BTreeMap<u32, Filament>,
    /// The tools whose filament isn't loaded, or that have no slot.
    pub missing: Vec<u32>,
    pub problem: Option<Problem>,
    pub mesh: Option<String>,
    pub polar_cooler: Option<bool>,
}

fn by_tool<T>(v: &Value, read: impl Fn(&Value) -> T) -> BTreeMap<u32, T> {
    v.as_object().into_iter().flatten().filter_map(|(tool, v)| Some((tool.parse().ok()?, read(v)))).collect()
}

/// What each tool's slot held, from a print queued here or on a paired printer.
pub fn filaments(v: &Value) -> BTreeMap<u32, Filament> {
    let text = |v: &Value| v.as_str().unwrap_or("").to_string();
    by_tool(v, |f| Filament {
        kind: text(&f["type"]),
        name: text(&f["name"]),
        vendor: text(&f["vendor"]),
        color: qbox::color(&f["color"]),
    })
}

impl Away {
    fn parse(v: &Value) -> Option<Away> {
        let text = |key: &str| v[key].as_str().filter(|s| !s.is_empty()).map(String::from);
        let place = v["place"].as_u64().unwrap_or(0) as usize;
        let print = print_key(&text("file")?, v["plateindex"].as_u64());
        Some(Away { take: text("take")?, print, name: text("name").unwrap_or_default(), place })
    }
}

impl Queued {
    fn parse(v: &Value) -> Option<Queued> {
        let text = |v: &Value| v.as_str().unwrap_or("").to_string();
        let (id, file) = (text(&v["id"]), text(&v["file"]));
        (!id.is_empty() && !file.is_empty()).then(|| Queued {
            id,
            file,
            plate: v["plateindex"].as_u64(),
            copies: v["copies"].as_u64().unwrap_or(1) as u32,
            slots: by_tool(&v["slots"], |slot| slot.as_u64().map(|n| n as usize)),
            filaments: filaments(&v["filaments"]),
            missing: v["missing"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|tool| tool.as_str()?.parse().ok())
                .collect(),
            problem: Problem::parse(&v["problem"]),
            mesh: v["mesh_profile"].as_str().map(String::from),
            polar_cooler: v["polar_cooler"].as_u64().map(|on| on == 1),
        })
    }

    /// Its [`print_key`].
    pub fn key(&self) -> String {
        print_key(&self.file, self.plate)
    }

    /// `printName`: "toy · Plate 2".
    pub fn name(&self, language: Language) -> String {
        print_name(&self.key(), language)
    }

    /// Whether it can start from where the queue has it now.
    pub fn can_start(&self) -> bool {
        self.problem.is_none() && self.missing.is_empty()
    }
}

/// `plateLabel`: "Plate 2", or "" for a file with one.
pub fn plate_label(plate: &str, language: Language) -> String {
    if plate.is_empty() {
        return String::new();
    }
    queue_text::text(language, "plate_number", &[("n", plate)])
}

/// A print's name with its plate, by its [`print_key`].
pub fn print_name(key: &str, language: Language) -> String {
    let (file, plate) = split_key(key);
    let (name, plate) = (format::display_name(file), plate_label(plate, language));
    if plate.is_empty() {
        name
    } else {
        format!("{name} · {plate}")
    }
}

/// A copy that a paired printer is taking. It doesn't start here.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Away {
    pub take: String,
    /// Its [`print_key`].
    pub print: String,
    /// The printer's name.
    pub name: String,
    /// The entry it comes before, 0 first.
    pub place: usize,
}

/// The queued prints, shared by every copy of the [`Queue`] they were read into.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Entries(Rc<Vec<Queued>>);

impl std::ops::Deref for Entries {
    type Target = Vec<Queued>;

    fn deref(&self) -> &Vec<Queued> {
        &self.0
    }
}

impl IntoIterator for Entries {
    type Item = Queued;
    type IntoIter = std::vec::IntoIter<Queued>;

    fn into_iter(self) -> Self::IntoIter {
        Rc::unwrap_or_clone(self.0).into_iter()
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Queue {
    pub entries: Entries,
    pub away: Vec<Away>,
    /// Changes with every print that starts, so an answer that the plate is clear holds until the next one.
    pub plate: String,
    /// The first print that can start now.
    pub next: Option<String>,
    /// The print that started last, for printing it again.
    pub last: Option<Queued>,
    /// How far the timelapse being saved is, in percent.
    pub saving: Option<u32>,
    /// The [`print_key`] of the confirmed print that waits for the timelapse.
    pub waiting: Option<String>,
    /// Why a print that waited for the timelapse then didn't start.
    pub error: String,
    pub takes_over: BTreeMap<usize, Vec<usize>>,
}

/// The queue, or None on a printer without it. It's read from the status once for each change Klipper reports.
pub fn queue(p: &Printer) -> Option<Queue> {
    let status = p.status.get(OBJECT)?;
    p.queue.get_or_init(|| read(status)).clone()
}

fn read(status: &Value) -> Option<Queue> {
    let entries = status["entries"].as_array()?;
    Some(Queue {
        entries: Entries(Rc::new(entries.iter().filter_map(Queued::parse).collect())),
        away: status["away"].as_array().into_iter().flatten().filter_map(Away::parse).collect(),
        plate: status["plate"].as_str().unwrap_or("").to_string(),
        next: status["next"].as_str().map(String::from),
        last: Queued::parse(&status["last"]),
        saving: status["saving"].as_u64().map(|n| n as u32),
        waiting: status["waiting"]["file"]
            .as_str()
            .map(|file| print_key(file, status["waiting"]["plateindex"].as_u64())),
        error: status["error"].as_str().unwrap_or("").to_string(),
        takes_over: status["takes_over"]
            .as_object()
            .into_iter()
            .flatten()
            .filter_map(|(slot, to)| {
                let to = to.as_array()?.iter().filter_map(|n| Some(n.as_u64()? as usize)).collect();
                Some((slot.parse().ok()?, to))
            })
            .collect(),
    })
}

impl Queue {
    pub fn entry(&self, id: &str) -> Option<&Queued> {
        self.entries.iter().find(|e| e.id == id)
    }

    /// `nextPrints`: the question's print, the first in the queue, and when it can't start, the first that can.
    pub fn next_prints(&self) -> (Option<&Queued>, Option<&Queued>) {
        let first = self.entries.first();
        if first.is_none_or(Queued::can_start) {
            return (first, None);
        }
        (first, self.entries.iter().find(|e| Some(&e.id) == self.next.as_ref() && e.can_start()))
    }
}

// ---- whether the spools are enough -------------------------------------------------------------------------------------

/// Where a print being set up goes in the queue.
#[derive(Clone, Debug, PartialEq)]
pub enum Place {
    First,
    Last,
    /// In place of this entry.
    Of(String),
}

/// A print being set up.
pub struct Draft<'a> {
    pub meta: Option<&'a FileMeta>,
    pub slots: BTreeMap<u32, Option<usize>>,
    pub copies: u32,
    pub at: Place,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct QueueNeeds {
    /// By entry ID.
    pub entries: BTreeMap<String, Needs>,
    pub draft: Option<Needs>,
    /// The running print's. None when several slots feed it, as how much of each is still to come isn't known.
    pub running: Option<Needs>,
}

/// `useQueueNeeds`: what each queued print, and the one being set up, is short of. `metas` has the metadata by a
/// print's [`print_key`].
pub fn queue_needs<'a>(
    s: &'a State,
    queue: &Queue,
    metas: impl Fn(&str) -> Option<&'a FileMeta>,
    draft: Option<&Draft>,
) -> QueueNeeds {
    let mut needs = Vec::new();
    let running = s.printer.job_active();
    if running {
        let file = s.printer.text("print_stats", "filename").trim_start_matches('/');
        let meta =
            s.meta.get(file).or_else(|| metas(file)).map(|m| m.plate(s.printer.text("print_stats", "plateindex")));
        needs.push(Need { copies: 1, grams: running_grams(s, meta) });
    }
    let mine = draft.map(|d| Need { copies: d.copies, grams: grams_by_slot(d.meta, &sources(d.meta, &d.slots)) });
    let at = draft.map(|d| &d.at);
    let mut places: Vec<Option<&Queued>> = Vec::new();
    if at == Some(&Place::First) {
        places.push(None);
    }
    places.extend(queue.entries.iter().map(|e| (at != Some(&Place::Of(e.id.clone()))).then_some(e)));
    if at == Some(&Place::Last) {
        places.push(None);
    }
    needs.extend(places.iter().map(|place| match place {
        Some(e) => {
            let meta = metas(&e.key());
            Need { copies: e.copies, grams: grams_by_slot(meta, &sources(meta, &e.slots)) }
        }
        None => mine.clone().unwrap_or_default(),
    }));
    let spools = Spools { left: slot_grams(s), takes_over: queue.takes_over.clone() };
    let mut out = QueueNeeds::default();
    let mut results = spool_needs(&spools, &needs).into_iter();
    if running {
        out.running = results.next().filter(|_| needs[0].grams.len() == 1);
    }
    for (place, result) in places.iter().zip(results) {
        match place {
            Some(e) => {
                out.entries.insert(e.id.clone(), result);
            }
            None => out.draft = Some(result),
        }
    }
    out
}

/// The slots a print takes its filament from. One queued without any prints from the external spool.
fn sources(meta: Option<&FileMeta>, slots: &BTreeMap<u32, Option<usize>>) -> BTreeMap<u32, Option<usize>> {
    match meta {
        Some(meta) if slots.is_empty() => {
            super::files::file_tools(meta).0.iter().map(|t| (t.tool, Some(EXTERNAL_SLOT))).collect()
        }
        _ => slots.clone(),
    }
}

/// `useSlotGrams`: the grams left on each slot's spool, only where they're known.
pub fn slot_grams(s: &State) -> BTreeMap<usize, f64> {
    let slots = s.slots().map(|slots| slots.spools).unwrap_or_default();
    slots.iter().filter_map(|(slot, id)| Some((*slot, s.slot_spools.get(id)?.remaining_weight?.max(0.0)))).collect()
}

/// What the running print still takes from the slots its tools have now, which a runout changes.
fn running_grams(s: &State, meta: Option<&FileMeta>) -> BTreeMap<usize, Option<f64>> {
    let p = &s.printer;
    let on_box = qbox::box_enabled(p) && qbox::box_count(p) > 0;
    let slots = meta
        .map(|m| super::files::file_tools(m).0)
        .unwrap_or_default()
        .iter()
        .map(|t| {
            let slot =
                if on_box { qbox::slot_number(p.variable(&format!("value_t{}", t.tool))) } else { Some(EXTERNAL_SLOT) };
            (t.tool, slot)
        })
        .collect();
    // By whole percents, as VO UI counts them.
    let left = 1.0 - (Job::read(p).progress().clamp(0.0, 1.0) * 100.0).floor() / 100.0;
    grams_by_slot(meta, &slots).into_iter().map(|(slot, grams)| (slot, grams.map(|g| g * left))).collect()
}

/// `shortText`: the warning for a print's short spools.
pub fn short_text(short: &Short, copies: u32, language: Language) -> String {
    let labels: Vec<String> = short.spools.iter().map(|slot| slot_label(*slot)).collect();
    let spools = if labels.len() > 1 {
        let backups = super::box_model::list_and(&labels[1..], language);
        let vars = [("slot", labels[0].as_str()), ("backups", backups.as_str())];
        queue_text::plural(language, "short.spools", labels.len() as u64 - 1, &vars)
    } else {
        labels[0].clone()
    };
    let grams = |g: f64| format!("{}", g.max(0.0).round());
    let (left, after, need) = (grams(short.left), grams(short.left - short.ahead), grams(short.need));
    let has_ahead = short.ahead.round() > 0.0;
    let count = labels.len() as u64;
    let (n, enough) = (copies.to_string(), short.enough.to_string());
    if copies > 1 {
        let key = if has_ahead { "short.copies_after" } else { "short.copies" };
        let left = if has_ahead { after } else { left };
        let vars = [
            ("copies", n.as_str()),
            ("spools", spools.as_str()),
            ("left", left.as_str()),
            ("need", need.as_str()),
            ("enough", enough.as_str()),
        ];
        return queue_text::plural(language, key, count, &vars);
    }
    if has_ahead {
        let need = grams(short.ahead + short.need);
        let vars = [("spools", spools.as_str()), ("left", left.as_str()), ("need", need.as_str())];
        return queue_text::plural(language, "short.ahead", count, &vars);
    }
    let vars = [("spools", spools.as_str()), ("left", left.as_str()), ("need", need.as_str())];
    queue_text::text(language, "short.print", &vars)
}

/// `missingText`: why a tool's filament isn't there.
pub fn missing_text(s: &State, entry: &Queued, tool: u32, language: Language) -> String {
    let filament = entry.filaments.get(&tool).cloned().unwrap_or_default();
    let Some(Some(slot)) = entry.slots.get(&tool) else {
        return queue_text::text(language, "missing.no_slot", &[("tool", &format!("T{tool}"))]);
    };
    let label = slot_label(*slot);
    let needs = filament.label();
    let held = qbox::derive(&s.printer);
    let Some(held) = held.slot(*slot).filter(|h| h.present) else {
        return queue_text::text(language, "missing.empty", &[("slot", &label), ("filament", &needs)]);
    };
    let parts: Vec<&str> = [held.vendor.as_deref(), held.name.as_deref()].into_iter().flatten().collect();
    let has = if parts.is_empty() { held.kind.clone().unwrap_or_default() } else { parts.join(" ") };
    if has.is_empty() || needs.is_empty() {
        return queue_text::text(language, "missing.unknown", &[("slot", &label)]);
    }
    queue_text::text(language, "missing.other", &[("slot", &label), ("has", &has), ("filament", &needs)])
}

/// "5 prints · 7 h 52 m", with the time where every file says it.
pub fn totals_text<'a>(queue: &Queue, metas: impl Fn(&str) -> Option<&'a FileMeta>, language: Language) -> String {
    let prints: u64 = queue.entries.iter().map(|e| e.copies as u64).sum();
    let time: Option<f64> =
        queue.entries.iter().map(|e| Some(metas(&e.key())?.estimated_time? * e.copies as f64)).sum();
    let prints = queue_text::plural(language, "prints", prints, &[]);
    match time {
        Some(time) if time > 0.0 => format!("{prints} · {}", format::duration(time, language)),
        _ => prints,
    }
}

// ---- changes -----------------------------------------------------------------------------------------------------------

/// What the print options chose for a queued print.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Choices {
    /// Each tool's slot, None for one still to be chosen.
    pub slots: BTreeMap<u32, Option<usize>>,
    pub mesh: Option<String>,
    pub polar_cooler: Option<bool>,
}

impl Choices {
    /// The mesh and polar cooler only where they differ from the printer's (`queueChoice`).
    pub fn new(slots: BTreeMap<u32, Option<usize>>, chosen: &PrintChoice, defaults: &PrintChoice) -> Choices {
        Choices {
            slots,
            mesh: (chosen.mesh != defaults.mesh).then(|| chosen.mesh.clone()),
            polar_cooler: chosen.polar_cooler.filter(|on| Some(*on) != defaults.polar_cooler),
        }
    }

    pub(super) fn into_params(self, mut params: Map<String, Value>) -> Value {
        let slots: Map<String, Value> = self.slots.iter().map(|(tool, slot)| (tool.to_string(), json!(slot))).collect();
        params.insert("slots".into(), slots.into());
        params.insert("mesh_profile".into(), json!(self.mesh));
        params.insert("polar_cooler".into(), json!(self.polar_cooler.map(u8::from)));
        params.into()
    }
}

const CHANGE: &str = "printer.vo_print_queue.change";
const START: &str = "printer.vo_print_queue.start";
const WAIT: &str = "printer.vo_print_queue.wait";

pub(super) fn params(v: Value) -> Map<String, Value> {
    match v {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

/// Adds every plate of the file, or with `plate` that one alone.
pub fn add(file: &str, plate: Option<u64>, choices: Choices) -> Call {
    let mut body = params(json!({"action": "add", "file": file}));
    if let Some(plate) = plate {
        body.insert("plateindex".into(), plate.into());
    }
    Call::new(CHANGE, choices.into_params(body))
}

/// The plate is clear: starts one plate of a file alone.
pub fn start_plate(file: &str, plate: u64, choices: Choices) -> Call {
    Call::new(START, choices.into_params(params(json!({"file": file, "plateindex": plate}))))
}

pub fn edit(id: &str, choices: Choices) -> Call {
    Call::new(CHANGE, choices.into_params(params(json!({"action": "edit", "id": id}))))
}

pub fn copies(id: &str, copies: u32) -> Call {
    Call::new(CHANGE, json!({"action": "edit", "id": id, "copies": copies}))
}

/// `to` is its new place, 0 first.
pub fn move_to(id: &str, to: usize) -> Call {
    Call::new(CHANGE, json!({"action": "move", "id": id, "to": to}))
}

pub fn remove(id: &str) -> Call {
    Call::new(CHANGE, json!({"action": "remove", "id": id}))
}

/// Puts a copy that a paired printer is taking back in its place.
pub fn take_back(take: &str) -> Call {
    Call::new(CHANGE, json!({"action": "give_back", "take": take}))
}

/// The plate is clear: starts a queued print, or [`LAST`] again.
pub fn start(id: &str) -> Call {
    Call::new(START, json!({"id": id}))
}

/// While a confirmed print waits for the timelapse.
pub fn start_without_video() -> Call {
    Call::new(WAIT, json!({"action": "skip"}))
}

pub fn stop_waiting() -> Call {
    Call::new(WAIT, json!({"action": "cancel"}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_queue_is_read_once_for_each_change() {
        let mut p = Printer::default();
        assert_eq!(queue(&p), None);
        let entry = |id: &str| json!({"id": id, "file": "a.gcode"});
        p.merge(&json!({OBJECT: {"entries": [entry("1")]}}));
        let first = queue(&p).unwrap();
        p.merge(&json!({"extruder": {"temperature": 25.0}}));
        assert!(Rc::ptr_eq(&first.entries.0, &queue(&p).unwrap().entries.0), "not read again");
        p.merge(&json!({OBJECT: {"entries": [entry("1"), entry("2")], "error": "gone"}}));
        let next = queue(&p).unwrap();
        assert_eq!((next.entries.len(), next.error.as_str()), (2, "gone"));
        p.merge(&json!({OBJECT: {"next": "2"}}));
        assert_eq!(queue(&p).unwrap().next.as_deref(), Some("2"));
        p.set_objects(&json!({"objects": ["webhooks"]}));
        assert_eq!(queue(&p), None, "Klipper started without it");
    }

    /// The bodies `queueCommands` sends in VO UI's `state/print-queue.ts`.
    #[test]
    fn changes_are_vo_uis() {
        let choices =
            |slots: &[(u32, Option<usize>)]| Choices { slots: slots.iter().copied().collect(), ..Choices::default() };
        let change = |call: Call| {
            assert_eq!(call.method, "printer.vo_print_queue.change");
            call.params
        };
        assert_eq!(
            change(add("sub/a.gcode", None, choices(&[(0, Some(2)), (3, None)]))),
            json!({"action": "add", "file": "sub/a.gcode", "slots": {"0": 2, "3": null}, "mesh_profile": null, "polar_cooler": null})
        );
        let kept = Choices { mesh: Some(String::new()), polar_cooler: Some(false), ..choices(&[(0, Some(16))]) };
        assert_eq!(
            change(edit("b2", kept)),
            json!({"action": "edit", "id": "b2", "slots": {"0": 16}, "mesh_profile": "", "polar_cooler": 0})
        );
        assert_eq!(change(copies("b2", 4)), json!({"action": "edit", "id": "b2", "copies": 4}));
        assert_eq!(change(move_to("b2", 0)), json!({"action": "move", "id": "b2", "to": 0}));
        assert_eq!(change(remove("b2")), json!({"action": "remove", "id": "b2"}));
        assert_eq!(change(take_back("t1")), json!({"action": "give_back", "take": "t1"}));
    }
}
