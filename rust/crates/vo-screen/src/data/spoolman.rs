//! Spools as the screens use them: a compact row per spool, parsed from what Moonraker's Spoolman proxy
//! passes through, `vo_spool_library`'s spool for each Box slot, and VO UI's search, material filter, sort, and checks before
//! a spool changes during a print (`ui/src/components/spoolman/spoolman.ts`), ported with the same cases in its tests.

use super::printer::Printer;
use super::spool_library::Place;
use crate::data::qbox::EXTERNAL_SLOT;
use crate::gfx::color::Color;
use serde_json::{json, Value};
use std::cell::RefCell;
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet};
use std::rc::Rc;

/// The `vo_spool_library` object Valve Oil's Klipper module reports the slots' spools in.
pub const OBJECT: &str = "vo_spool_library";
/// Its fields the screens read.
pub const FIELDS: &[&str] =
    &["place", "spools", "needs_spool", "loaded_slot", "auto_create", "starting_weight", "locations"];

/// A spool, with the values VO UI derives from Spoolman's (`toSpool`) and nothing the screens don't show or sort by.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Spool {
    pub id: u64,
    /// VO UI's `filament_name`: the vendor and the filament's name, or the ID.
    pub name: String,
    /// The filament's own name and vendor, which search reads.
    pub filament: Option<String>,
    pub vendor: Option<String>,
    pub material: Option<String>,
    pub color: Option<Color>,
    /// Every color, and the filament's ID in the filament library, of the printer's own spools only
    /// (`Spool::of_library`). A Spoolman server keeps IDs of its own there.
    pub colors: Vec<Color>,
    pub filament_id: Option<String>,
    pub comment: Option<String>,
    pub location: Option<String>,
    /// Grams.
    pub remaining_weight: Option<f64>,
    /// Grams: the spool's, else its filament's.
    pub initial_weight: Option<f64>,
    pub used_weight: Option<f64>,
    /// Millimetres, from Spoolman or from the weight.
    pub remaining_length: Option<f64>,
    /// Seconds since the epoch.
    pub first_used: Option<f64>,
    pub last_used: Option<f64>,
    pub archived: bool,
    /// The paired printer it was started on, when that's another one (`Spool::of_library`).
    pub started_on: Option<Box<StartedOn>>,
    /// The paired printer that has it in a slot, in the library's list.
    pub loaded_on: Option<Box<LoadedOn>>,
}

/// The slot of a paired printer a spool is in.
#[derive(Clone, Debug, PartialEq)]
pub struct LoadedOn {
    pub printer: String,
    pub name: String,
    pub slot: usize,
}

/// Where a spool shared by a paired printer was started, and its number there.
#[derive(Clone, Debug, PartialEq)]
pub struct StartedOn {
    pub printer: String,
    pub name: String,
    pub spool: u64,
}

/// Grams to millimetres of filament (`weightToLength`).
fn weight_to_length(weight: f64, density: f64, diameter: f64) -> Option<f64> {
    let area = std::f64::consts::PI / 4.0 * diameter * diameter;
    (density > 0.0 && area > 0.0).then(|| weight / density / area * 1000.0)
}

impl Spool {
    /// A spool from Spoolman's JSON. None without an ID.
    pub fn parse(v: &Value) -> Option<Spool> {
        let id = v["id"].as_u64()?;
        let f = &v["filament"];
        let text = |v: &Value| v.as_str().map(str::trim).filter(|s| !s.is_empty()).map(String::from);
        let num = |v: &Value| v.as_f64().filter(|n| n.is_finite());
        let filament = text(&f["name"]);
        let vendor = text(&f["vendor"]["name"]);
        let name = [vendor.clone(), filament.clone()].into_iter().flatten().collect::<Vec<_>>().join(" - ");
        let hex = f["multi_color_hexes"]
            .as_str()
            .and_then(|m| m.split(',').next())
            .filter(|h| !h.is_empty())
            .or_else(|| f["color_hex"].as_str());
        // Spoolman allows RRGGBBAA; the spool shades by the opaque color.
        let color = hex.and_then(|h| Color::parse(&format!("#{}", h.get(..6).unwrap_or(h))));
        let remaining_weight = num(&v["remaining_weight"]);
        let initial_weight = num(&v["initial_weight"]).or_else(|| num(&f["weight"])).filter(|w| *w > 0.0);
        let length = |w: Option<f64>| weight_to_length(w?, num(&f["density"])?, num(&f["diameter"])?);
        Some(Spool {
            id,
            name: if name.is_empty() { id.to_string() } else { name },
            filament,
            vendor,
            material: text(&f["material"]),
            color,
            colors: Vec::new(),
            filament_id: None,
            comment: text(&v["comment"]),
            location: text(&v["location"]),
            remaining_weight,
            initial_weight,
            used_weight: num(&v["used_weight"]),
            remaining_length: num(&v["remaining_length"]).or_else(|| length(remaining_weight)),
            first_used: v["first_used"].as_str().and_then(parse_time),
            last_used: v["last_used"].as_str().and_then(parse_time),
            archived: v["archived"].as_bool().unwrap_or(false),
            started_on: None,
            loaded_on: None,
        })
    }

    /// Known only from another printer's slot, so there's nothing to open or change here. It has no number, which is 0.
    pub fn only_there(&self) -> bool {
        self.id == 0 && self.loaded_on.is_some()
    }

    /// How full the spool is, 0 to 1, when Spoolman knows (VO UI's `progress`).
    pub fn left(&self) -> Option<f64> {
        let (initial, used) = (self.initial_weight?, self.used_weight?);
        (initial > 0.0).then(|| ((initial - used) / initial).clamp(0.0, 1.0))
    }

    /// Little enough is left to say so in the warning color, by the rule of VO UI: under 100 g, in the
    /// whole grams shown. Never when what's left isn't known.
    pub fn low(&self) -> bool {
        self.remaining_weight.is_some_and(|left| left.round() < 100.0)
    }

    /// The filament left can be set: Spoolman takes `remaining_weight` only with an initial weight.
    pub fn weighable(&self) -> bool {
        self.initial_weight.is_some_and(|w| w >= 1.0)
    }
}

/// Spoolman's times, ISO 8601 in UTC (`2026-12-01T10:22:33Z`, or without the zone), as seconds since the epoch.
pub fn parse_time(s: &str) -> Option<f64> {
    let s = s.trim();
    let (date, time) = s.split_once(['T', ' '])?;
    let mut d = date.splitn(3, '-').map(|p| p.parse::<i64>().ok());
    let (y, m, day) = (d.next()??, d.next()??, d.next()??);
    // The zone: Z, +HH:MM, -HH:MM, or none (UTC).
    let (clock, offset) = match time.find(['Z', '+', '-']) {
        Some(i) => {
            let zone = &time[i..];
            let off = if zone == "Z" {
                0
            } else {
                let sign = if zone.starts_with('-') { -1 } else { 1 };
                let digits: String = zone[1..].chars().filter(char::is_ascii_digit).collect();
                let h: i64 = digits.get(..2)?.parse().ok()?;
                let mm: i64 = digits.get(2..4).map_or(Some(0), |p| p.parse().ok())?;
                sign * (h * 3600 + mm * 60)
            };
            (&time[..i], off)
        }
        None => (time, 0),
    };
    let mut c = clock.splitn(3, ':');
    let (hh, mm) = (c.next()?.parse::<i64>().ok()?, c.next()?.parse::<i64>().ok()?);
    let ss = c.next().map_or(Some(0.0), |p| p.parse::<f64>().ok())?;
    if !(1..=12).contains(&m) || !(1..=31).contains(&day) {
        return None;
    }
    // Days since 1970-01-01 (Howard Hinnant's days_from_civil).
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    Some((days * 86_400 + hh * 3600 + mm * 60 - offset) as f64 + ss)
}

/// What Moonraker's proxy answered: the response, or Spoolman's error (`unwrapProxy`).
pub fn unwrap_proxy(v: &Value) -> Result<&Value, String> {
    if v.get("response").is_some() && v.get("error").is_some() {
        return match &v["error"] {
            Value::Null => Ok(&v["response"]),
            Value::String(e) => Err(e.clone()),
            e => Err(e["message"].as_str().map(String::from).unwrap_or_else(|| e.to_string())),
        };
    }
    Ok(v)
}

/// The proxy's parameters for a Spoolman request.
pub fn proxy(method: &str, path: &str, body: Option<Value>) -> Value {
    let mut p = json!({"request_method": method, "path": path, "use_v2_response": true});
    if let Some(b) = body {
        p["body"] = b;
    }
    p
}

// ---- the slots' spools ---------------------------------------------------------------------------------------------

/// `vo_spool_library`'s status: each slot's spool, the slots whose new tag has no spool yet, and the loaded slot.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct SlotSpools {
    pub loaded: Option<usize>,
    pub spools: BTreeMap<usize, u64>,
    pub needs_spool: BTreeSet<usize>,
}

impl SlotSpools {
    /// The slot the spool is in.
    pub fn of(&self, id: u64) -> Option<usize> {
        self.spools.iter().find(|(_, spool)| **spool == id).map(|(slot, _)| *slot)
    }
}

fn slot_number(v: &Value) -> Option<usize> {
    let n: usize = v.as_str()?.strip_prefix("slot")?.parse().ok()?;
    (n <= EXTERNAL_SLOT).then_some(n)
}

/// The slots' spools in the place in use, or None when Klipper has no `vo_spool_library` (VO UI's `slotSpools`).
/// Klipper's are another place's until it has followed a change, and their numbers mean other spools here. The
/// printer's library then has nothing to show, and a Spoolman server's slots go without a spool.
pub fn slot_spools(p: &Printer, place: Place) -> Option<SlotSpools> {
    if !p.has(OBJECT) {
        return None;
    }
    let st = p.status.get(OBJECT)?;
    let mut out = SlotSpools { loaded: slot_number(&st["loaded_slot"]), ..SlotSpools::default() };
    if st["place"].as_str() != Some(place.id()) {
        return (place == Place::Spoolman).then_some(out);
    }
    for (k, v) in st["spools"].as_object().into_iter().flatten() {
        if let (Some(slot), Some(id)) = (slot_number(&Value::String(k.clone())), v.as_u64().filter(|id| *id > 0)) {
            out.spools.insert(slot, id);
        }
    }
    for v in st["needs_spool"].as_array().into_iter().flatten() {
        if let Some(slot) = slot_number(v).filter(|s| !out.spools.contains_key(s)) {
            out.needs_spool.insert(slot);
        }
    }
    Some(out)
}

// ---- the spool page: search, materials, sort -----------------------------------------------------------------------

/// Fluidd's `filterResults`: the ID, comment, filament name, material, or vendor contains the query.
pub fn matches(s: &Spool, query: &str) -> bool {
    let q = query.trim().to_lowercase();
    if q.is_empty() {
        return true;
    }
    s.id.to_string().contains(&q)
        || [&s.comment, &s.filament, &s.material, &s.vendor]
            .into_iter()
            .flatten()
            .any(|v| v.to_lowercase().contains(&q))
}

/// A Fluidd column key and direction (`uiSettings.spoolman.selectionDialogSortOrder`).
#[derive(Clone, Debug, PartialEq)]
pub struct SortOrder {
    pub key: String,
    pub desc: bool,
}

impl Default for SortOrder {
    /// Fluidd's default.
    fn default() -> SortOrder {
        SortOrder { key: "last_used".into(), desc: false }
    }
}

impl SortOrder {
    /// From Fluidd's setting; a key the screen doesn't sort by falls back to the default.
    pub fn from_value(v: &Value) -> SortOrder {
        match v["key"].as_str().filter(|k| SORT_KEYS.iter().any(|(key, _)| key == k)) {
            Some(key) => SortOrder { key: key.into(), desc: v["desc"].as_bool().unwrap_or(false) },
            None => SortOrder::default(),
        }
    }

    pub fn to_value(&self) -> Value {
        json!({"key": self.key, "desc": self.desc})
    }
}

/// Fluidd's table columns by their sort key, with VO UI's label.
pub const SORT_KEYS: &[(&str, &str)] = &[
    ("filament_name", "Filament"),
    ("id", "ID"),
    ("filament.material", "Material"),
    ("remaining_weight", "Remaining weight"),
    ("used_weight", "Used weight"),
    ("location", "Location"),
    ("first_used", "First used"),
    ("last_used", "Last used"),
];

/// A value to sort by: a number or text.
enum Key<'a> {
    Num(f64),
    Text(&'a str),
}

fn key<'a>(s: &'a Spool, k: &str) -> Option<Key<'a>> {
    match k {
        "filament_name" => Some(Key::Text(&s.name)),
        "id" => Some(Key::Num(s.id as f64)),
        "filament.material" => s.material.as_deref().map(Key::Text),
        "remaining_weight" => s.remaining_weight.map(Key::Num),
        "used_weight" => s.used_weight.map(Key::Num),
        "location" => s.location.as_deref().map(Key::Text),
        "first_used" => s.first_used.map(Key::Num),
        "last_used" => s.last_used.map(Key::Num),
        _ => None,
    }
}

/// VO UI's collator: case- and accent-blind enough for names, with numbers in their order ("Spool 2" before "Spool 10").
fn collate(a: &str, b: &str) -> Ordering {
    let (mut x, mut y) = (a.chars().peekable(), b.chars().peekable());
    loop {
        match (x.peek().copied(), y.peek().copied()) {
            (None, None) => return Ordering::Equal,
            (None, _) => return Ordering::Less,
            (_, None) => return Ordering::Greater,
            (Some(c), Some(d)) if c.is_ascii_digit() && d.is_ascii_digit() => {
                let mut n = String::new();
                while let Some(c) = x.next_if(char::is_ascii_digit) {
                    n.push(c);
                }
                let mut m = String::new();
                while let Some(d) = y.next_if(char::is_ascii_digit) {
                    m.push(d);
                }
                let (n, m) = (n.trim_start_matches('0'), m.trim_start_matches('0'));
                match n.len().cmp(&m.len()).then_with(|| n.cmp(m)) {
                    Ordering::Equal => {}
                    o => return o,
                }
            }
            (Some(c), Some(d)) => {
                let o = c.to_lowercase().cmp(d.to_lowercase());
                if o != Ordering::Equal {
                    return o;
                }
                x.next();
                y.next();
            }
        }
    }
}

/// Sorted by a Fluidd column key; spools without the value, such as never used ones by last used, go last either way.
pub fn sort(spools: &mut [Spool], order: &SortOrder) {
    spools.sort_by(|a, b| compare(a, b, order));
}

fn compare(a: &Spool, b: &Spool, order: &SortOrder) -> Ordering {
    let (ka, kb) = (key(a, &order.key), key(b, &order.key));
    let empty = |k: &Option<Key>| matches!(k, None | Some(Key::Text("")));
    match (empty(&ka), empty(&kb)) {
        (true, true) => return a.id.cmp(&b.id),
        (true, false) => return Ordering::Greater,
        (false, true) => return Ordering::Less,
        _ => {}
    }
    let c = match (ka, kb) {
        (Some(Key::Num(x)), Some(Key::Num(y))) => x.partial_cmp(&y).unwrap_or(Ordering::Equal),
        (Some(Key::Text(x)), Some(Key::Text(y))) => collate(x, y),
        _ => Ordering::Equal,
    };
    let c = if order.desc { c.reverse() } else { c };
    c.then(a.id.cmp(&b.id))
}

pub fn filtered<'a>(spools: &'a [Spool], query: &'a str, material: Option<&'a str>) -> impl Iterator<Item = &'a Spool> {
    spools.iter().filter(move |s| offered(s, query, material))
}

/// Unarchived, and matching the search and material.
fn offered(s: &Spool, query: &str, material: Option<&str>) -> bool {
    !s.archived && matches(s, query) && material.is_none_or(|m| s.material.as_deref().unwrap_or("") == m)
}

/// The search, material, and order a list was last shown with, and the places of the spools it showed.
type Shown = (String, Option<String>, SortOrder, Rc<[usize]>);

/// Spoolman's spools, which keep the order they were last shown in until they, the search, the material, or the
/// order change, so a frame that only scrolls them doesn't sort them again. The unarchived ones' number and materials
/// are kept the same way.
#[derive(Clone, Debug, Default)]
pub struct Spools {
    list: Vec<Spool>,
    shown: RefCell<Option<Shown>>,
    unarchived: RefCell<Option<(usize, Rc<[String]>)>>,
}

impl Spools {
    /// The places of the unarchived spools matching the search and material, in the chosen order
    /// (`selectableSpools`).
    pub fn selectable(&self, query: &str, material: Option<&str>, order: &SortOrder) -> Rc<[usize]> {
        let mut shown = self.shown.borrow_mut();
        if let Some((q, m, o, places)) = shown.as_ref() {
            if q == query && m.as_deref() == material && o == order {
                return places.clone();
            }
        }
        let list = &self.list;
        let mut places: Vec<usize> = (0..list.len()).filter(|&i| offered(&list[i], query, material)).collect();
        places.sort_by(|&a, &b| compare(&list[a], &list[b], order));
        let places: Rc<[usize]> = places.into();
        *shown = Some((query.to_string(), material.map(String::from), order.clone(), places.clone()));
        places
    }

    fn unarchived(&self) -> (usize, Rc<[String]>) {
        let count = || self.list.iter().filter(|s| !s.archived).count();
        self.unarchived.borrow_mut().get_or_insert_with(|| (count(), materials(&self.list).into())).clone()
    }

    /// How many spools aren't archived.
    pub fn available(&self) -> usize {
        self.unarchived().0
    }

    /// [`materials`] of these spools.
    pub fn materials(&self) -> Rc<[String]> {
        self.unarchived().1
    }

    /// The spools changed: what was worked out from them is worked out again.
    fn changed(&mut self) {
        *self.shown.get_mut() = None;
        *self.unarchived.get_mut() = None;
    }

    pub fn push(&mut self, spool: Spool) {
        self.changed();
        self.list.push(spool);
    }

    pub fn remove(&mut self, id: u64) {
        self.changed();
        self.list.retain(|spool| spool.id != id);
    }
}

impl PartialEq for Spools {
    fn eq(&self, other: &Spools) -> bool {
        self.list == other.list
    }
}

impl std::ops::Deref for Spools {
    type Target = [Spool];

    fn deref(&self) -> &[Spool] {
        &self.list
    }
}

impl std::ops::DerefMut for Spools {
    /// A spool changed in place.
    fn deref_mut(&mut self) -> &mut [Spool] {
        self.changed();
        &mut self.list
    }
}

impl FromIterator<Spool> for Spools {
    fn from_iter<I: IntoIterator<Item = Spool>>(spools: I) -> Spools {
        Spools { list: spools.into_iter().collect(), ..Spools::default() }
    }
}

/// The unarchived spools' materials, in order.
pub fn materials(spools: &[Spool]) -> Vec<String> {
    let mut out: Vec<String> = spools
        .iter()
        .filter(|s| !s.archived)
        .filter_map(|s| s.material.clone())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    out.sort_by(|a, b| collate(a, b));
    out
}

// ---- checks before a spool changes during a print -------------------------------------------------------------------

/// Fluidd's questions before the spool changes, in VO UI's words.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Check {
    NoSpool,
    Mismatched,
    NoRequiredLength,
    NoFilament,
}

impl Check {
    pub fn text(self) -> &'static str {
        match self {
            Check::NoSpool => {
                "You haven't selected a spool. Are you sure you want to print without filament tracking?"
            }
            Check::Mismatched => {
                "The material of the selected filament does not match the selected material in the slicer. Are you sure you want to continue?"
            }
            Check::NoRequiredLength => {
                "The amount of filament required to print the selected file is unknown. Do you wish to continue?"
            }
            Check::NoFilament => {
                "The spool you selected may not have enough filament left on it to successfully finish the print job. Are you sure you want to continue?"
            }
        }
    }
}

/// The print the checks look at.
pub struct Job<'a> {
    pub state: &'a str,
    /// Millimetres used so far.
    pub filament_used: f64,
    /// Millimetres the file needs, from its metadata.
    pub filament_total: Option<f64>,
    pub filament_types: Vec<String>,
}

/// Fluidd's warnings, on unless turned off in its settings (`uiSettings.spoolman`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Warn {
    pub mismatch: bool,
    pub not_enough: bool,
}

impl Default for Warn {
    fn default() -> Warn {
        Warn { mismatch: true, not_enough: true }
    }
}

impl Warn {
    pub fn from_value(v: &Value) -> Warn {
        Warn {
            mismatch: v["warnOnFilamentTypeMismatch"].as_bool().unwrap_or(true),
            not_enough: v["warnOnNotEnoughFilament"].as_bool().unwrap_or(true),
        }
    }
}

/// `spoolChecks`: the material differs from the slicer's, the file doesn't say how much it needs, or the spool hasn't
/// enough left for the rest of the print.
pub fn checks(spool: &Spool, job: &Job, warn: Warn) -> Vec<Check> {
    if matches!(job.state, "complete" | "cancelled") {
        return Vec::new();
    }
    let mut out = Vec::new();
    let material = spool.material.as_deref().map(str::to_lowercase);
    let types: Vec<String> = job.filament_types.iter().map(|t| t.to_lowercase()).collect();
    if let Some(m) = material.filter(|_| warn.mismatch && !types.is_empty()) {
        if !types.contains(&m) {
            out.push(Check::Mismatched);
        }
    }
    let mut required = job.filament_total.unwrap_or(0.0);
    if required > 0.0 && matches!(job.state, "printing" | "paused") {
        required = (required - job.filament_used).max(0.0);
    }
    if required <= 0.0 {
        out.push(Check::NoRequiredLength);
    } else if warn.not_enough && spool.remaining_length.is_some_and(|left| required >= left) {
        out.push(Check::NoFilament);
    }
    out
}

/// The slicer's filament types from file metadata, one `;`- or `,`-separated string (`fileFilamentTypes`).
pub fn file_filament_types(value: &str) -> Vec<String> {
    value.split([';', ',']).map(|s| s.trim().trim_matches('"').to_string()).filter(|s| !s.is_empty()).collect()
}

/// The questions to ask before `spool` (None for no spool) becomes the slot's, as VO UI's Spool selection asks them:
/// no spool always asks, and a spool for the loaded slot runs the checks while a file prints, unless both warnings are
/// off or its metadata isn't known.
pub fn questions(
    spool: Option<&Spool>,
    loaded: bool,
    p: &Printer,
    meta: Option<&super::job::FileMeta>,
    warn: Warn,
) -> Vec<Check> {
    let Some(spool) = spool else { return vec![Check::NoSpool] };
    let filename = p.text("print_stats", "filename");
    if !loaded || filename.is_empty() || (!warn.mismatch && !warn.not_enough) {
        return Vec::new();
    }
    let Some(meta) = meta else { return Vec::new() };
    let job = Job {
        state: p.text("print_stats", "state"),
        filament_used: p.num("print_stats", "filament_used").unwrap_or(0.0),
        filament_total: meta.filament_total,
        filament_types: meta.filament_type.as_deref().map(file_filament_types).unwrap_or_default(),
    };
    checks(spool, &job, warn)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spool(id: u64, material: &str) -> Spool {
        Spool {
            id,
            name: format!("Spool {id}"),
            material: (!material.is_empty()).then(|| material.to_string()),
            remaining_length: Some(10_000.0),
            ..Spool::default()
        }
    }

    #[test]
    fn spools_parse_as_vo_ui_derives_them() {
        let v = json!({
            "id": 3, "registered": "2026-01-01T00:00:00Z", "archived": false,
            "remaining_weight": 412.0, "used_weight": 588.0, "location": "Shelf B", "comment": "dry",
            "last_used": "2026-12-01T10:22:33Z",
            "filament": {"id": 1, "name": "PLA Matte White", "material": "PLA", "density": 1.24, "diameter": 1.75,
                         "weight": 1000.0, "color_hex": "F2F2F2FF", "vendor": {"id": 1, "name": "QIDI"}}
        });
        let s = Spool::parse(&v).unwrap();
        assert_eq!(s.name, "QIDI - PLA Matte White");
        assert_eq!(s.initial_weight, Some(1000.0));
        assert_eq!(s.color, Color::parse("#f2f2f2"));
        assert!((s.left().unwrap() - 0.412).abs() < 1e-9);
        assert!(
            (s.remaining_length.unwrap() - 412.0 / 1.24 / (std::f64::consts::PI / 4.0 * 1.75 * 1.75) * 1000.0).abs()
                < 1e-6
        );
        assert_eq!(s.last_used, Some(1_796_120_553.0));
        assert!(s.weighable());
        let bare = Spool::parse(&json!({"id": 9, "filament": {}})).unwrap();
        assert_eq!(bare.name, "9");
        assert!(!bare.weighable());
        let multi =
            Spool::parse(&json!({"id": 1, "filament": {"multi_color_hexes": "ff0000,00ff00", "color_hex": "0000ff"}}));
        assert_eq!(multi.unwrap().color, Color::parse("#ff0000"));
    }

    #[test]
    fn times_parse_with_and_without_a_zone() {
        assert_eq!(parse_time("1970-01-01T00:00:00Z"), Some(0.0));
        assert_eq!(parse_time("1970-01-01T01:00:00"), Some(3600.0));
        assert_eq!(parse_time("1970-01-01T01:00:00+01:00"), Some(0.0));
        assert_eq!(parse_time("2000-03-01T00:00:00.5Z"), Some(951_868_800.5));
        assert_eq!(parse_time("nonsense"), None);
    }

    #[test]
    fn proxy_answers_unwrap_to_the_response_or_the_error() {
        assert_eq!(unwrap_proxy(&json!({"response": [1], "error": null})), Ok(&json!([1])));
        assert_eq!(unwrap_proxy(&json!({"response": null, "error": "down"})), Err("down".into()));
        assert_eq!(unwrap_proxy(&json!({"response": null, "error": {"message": "nope"}})), Err("nope".into()));
        assert_eq!(unwrap_proxy(&json!([2])), Ok(&json!([2])));
    }

    #[test]
    fn slot_spools_read_vo_spool_library() {
        let mut p = Printer::default();
        assert_eq!(slot_spools(&p, Place::Spoolman), None);
        p.set_objects(&json!({"objects": [OBJECT]}));
        p.merge(&json!({OBJECT: {"place": "spoolman", "loaded_slot": "slot1", "spools": {"slot1": 3, "slot16": 7, "slot2": 0, "slot99": 5},
                                 "needs_spool": ["slot2", "slot1"]}}));
        let s = slot_spools(&p, Place::Spoolman).unwrap();
        assert_eq!(s.loaded, Some(1));
        assert_eq!(s.spools, BTreeMap::from([(1, 3), (16, 7)]));
        assert_eq!(s.needs_spool, BTreeSet::from([2]));
        // Another place's numbers aren't this place's spools.
        assert_eq!(slot_spools(&p, Place::Printer), None);
        p.merge(&json!({OBJECT: {"place": "library"}}));
        let other = slot_spools(&p, Place::Spoolman).unwrap();
        assert_eq!((other.loaded, other.spools.len(), other.needs_spool.len()), (Some(1), 0, 0));
    }

    #[test]
    fn search_looks_at_the_id_comment_filament_material_and_vendor() {
        let s = Spool {
            id: 12,
            filament: Some("PolyLite Orange".into()),
            vendor: Some("Polymaker".into()),
            material: Some("PETG".into()),
            comment: Some("for brackets".into()),
            ..Spool::default()
        };
        for q in ["12", "orange", "POLYMAKER", "petg", "bracket", "  "] {
            assert!(matches(&s, q), "{q}");
        }
        assert!(!matches(&s, "pla"));
    }

    #[test]
    fn sort_puts_spools_without_the_value_last_either_way() {
        let mut a = spool(1, "PLA");
        a.last_used = Some(100.0);
        let mut b = spool(2, "PETG");
        b.last_used = Some(50.0);
        let c = spool(3, "ABS");
        let mut list = vec![a.clone(), b.clone(), c.clone()];
        sort(&mut list, &SortOrder::default());
        assert_eq!(list.iter().map(|s| s.id).collect::<Vec<_>>(), [2, 1, 3]);
        sort(&mut list, &SortOrder { key: "last_used".into(), desc: true });
        assert_eq!(list.iter().map(|s| s.id).collect::<Vec<_>>(), [1, 2, 3]);
        sort(&mut list, &SortOrder { key: "filament.material".into(), desc: false });
        assert_eq!(list.iter().map(|s| s.id).collect::<Vec<_>>(), [3, 2, 1]);
        let mut named = vec![
            Spool { id: 1, name: "Spool 10".into(), ..Spool::default() },
            Spool { id: 2, name: "spool 2".into(), ..Spool::default() },
        ];
        sort(&mut named, &SortOrder { key: "filament_name".into(), desc: false });
        assert_eq!(named[0].id, 2);
    }

    #[test]
    fn selectable_leaves_out_archived_and_other_materials() {
        let mut archived = spool(4, "PLA");
        archived.archived = true;
        let mut list: Spools = [spool(1, "PLA"), spool(2, "PETG"), archived, spool(3, "")].into_iter().collect();
        let ids = |list: &Spools, places: Rc<[usize]>| places.iter().map(|&i| list[i].id).collect::<Vec<_>>();
        let by_id = SortOrder { key: "id".into(), desc: true };
        assert_eq!(ids(&list, list.selectable("", None, &by_id)), [3, 2, 1]);
        assert_eq!(ids(&list, list.selectable("", Some("PLA"), &SortOrder::default())), [1]);
        assert_eq!(materials(&list), ["PETG", "PLA"]);
        // The order shown is kept until the spools or what's asked for change.
        let shown = list.selectable("", None, &by_id);
        assert!(Rc::ptr_eq(&shown, &list.selectable("", None, &by_id)));
        assert_eq!((list.available(), &*list.materials()), (3, &["PETG".to_string(), "PLA".to_string()][..]));
        list[1].archived = true;
        assert_eq!(ids(&list, list.selectable("", None, &by_id)), [3, 1]);
        assert_eq!((list.available(), &*list.materials()), (2, &["PLA".to_string()][..]));
        list.push(spool(5, "ABS"));
        assert_eq!((list.available(), &*list.materials()), (3, &["ABS".to_string(), "PLA".to_string()][..]));
        list.remove(1);
        assert_eq!((list.available(), &*list.materials()), (2, &["ABS".to_string()][..]));
    }

    #[test]
    fn sort_orders_from_fluidds_setting() {
        assert_eq!(
            SortOrder::from_value(&json!({"key": "id", "desc": true})),
            SortOrder { key: "id".into(), desc: true }
        );
        assert_eq!(SortOrder::from_value(&json!({"key": "price"})), SortOrder::default());
        assert_eq!(SortOrder::from_value(&Value::Null), SortOrder::default());
    }

    fn job(state: &str, used: f64, total: Option<f64>, types: &[&str]) -> Job<'static> {
        Job {
            state: if state == "printing" {
                "printing"
            } else if state == "complete" {
                "complete"
            } else {
                "standby"
            },
            filament_used: used,
            filament_total: total,
            filament_types: types.iter().map(|t| t.to_string()).collect(),
        }
    }

    #[test]
    fn checks_follow_fluidds() {
        let warn = Warn::default();
        let s = spool(1, "PLA");
        assert_eq!(checks(&s, &job("printing", 0.0, Some(1000.0), &["PLA"]), warn), []);
        assert_eq!(checks(&s, &job("printing", 0.0, Some(1000.0), &["petg"]), warn), [Check::Mismatched]);
        assert_eq!(checks(&s, &job("printing", 0.0, None, &["PLA"]), warn), [Check::NoRequiredLength]);
        assert_eq!(checks(&s, &job("printing", 0.0, Some(20_000.0), &[]), warn), [Check::NoFilament]);
        // What's printed already doesn't count against the spool.
        assert_eq!(checks(&s, &job("printing", 15_000.0, Some(20_000.0), &[]), warn), []);
        assert_eq!(checks(&s, &job("complete", 0.0, Some(20_000.0), &["ABS"]), warn), []);
        let off = Warn { mismatch: false, not_enough: false };
        assert_eq!(checks(&s, &job("printing", 0.0, Some(20_000.0), &["ABS"]), off), []);
    }

    #[test]
    fn file_types_split_on_semicolons_and_commas() {
        assert_eq!(file_filament_types("PLA;\"PETG\", ABS;"), ["PLA", "PETG", "ABS"]);
    }

    #[test]
    fn questions_ask_for_no_spool_always_and_checks_only_for_the_loaded_slot_during_a_print() {
        let mut p = Printer::default();
        p.merge(&json!({"print_stats": {"state": "printing", "filename": "a.gcode", "filament_used": 0.0}}));
        let meta =
            crate::data::job::FileMeta::parse("a.gcode", &json!({"filament_total": 1000.0, "filament_type": "PETG"}));
        let s = spool(1, "PLA");
        assert_eq!(questions(None, false, &p, None, Warn::default()), [Check::NoSpool]);
        assert_eq!(questions(Some(&s), true, &p, Some(&meta), Warn::default()), [Check::Mismatched]);
        assert_eq!(questions(Some(&s), false, &p, Some(&meta), Warn::default()), []);
        assert_eq!(questions(Some(&s), true, &p, None, Warn::default()), []);
        p.merge(&json!({"print_stats": {"state": "standby", "filename": ""}}));
        assert_eq!(questions(Some(&s), true, &p, Some(&meta), Warn::default()), []);
    }
}
