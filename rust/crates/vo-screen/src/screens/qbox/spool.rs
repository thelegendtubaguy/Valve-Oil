//! A slot's Spoolman spool (mockups `spoolman-pick*` and `spoolman-weight`, approved 2026-12-12): Spoolman's unarchived
//! spools with VO UI's material filter, sort, and search, the slot's own spool marked, and separate actions below the list. One tap gives
//! the slot that spool, after VO UI's questions, with VO UI's command, and the spool's filament and color when the slot
//! could be edited now. The slot's spool has a pencil that sets the filament left on it in Spoolman with the keypad.
//! VO UI's Spool selection (`components/spoolman/SpoolSelectionDialog.tsx`) does the same.
//!
//! The list is Spoolman's, read when the page opens (`State::spool_list`) and dropped when it's left. For the printer's
//! own library the page opens on the slot's spool ([`super::library`]), and the list is the library's, a page at a time
//! (`Library::pages`), searched and filtered by the library. The Spools tab is either list for no slot, where a tap opens
//! the spool, a Spoolman server's in [`super::server_spool`].

use super::library::{self, Own};
use super::server_spool;
use super::{BoxAction, Effect, Page};
use crate::data::commands;
use crate::data::filaments;
use crate::data::format;
use crate::data::i18n::Language;
use crate::data::qbox::{slot_label, EXTERNAL_SLOT};
use crate::data::spool_library::{count, SpoolPages};
use crate::data::spoolman::{self as sm, Check, SortOrder, Spool};
use crate::data::state::{SpoolList, State};
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::filament_measure;
use crate::screens::frame::{content, RAIL};
use crate::screens::measure_charts::facts;
use crate::screens::{scroll, settings, Action};
use crate::ui::frame::Ui;
use crate::ui::keyboard::{self, Keys};
use crate::ui::keypad::{self, KeypadLook};
use crate::ui::picker::{self, Choice};
use crate::ui::step::{Ring, Step};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, REGULAR, SEMIBOLD};
use std::rc::Rc;

/// The spool page's state, part of the Box tab's view.
#[derive(Clone, Debug, PartialEq)]
pub struct SpoolPage {
    /// The slot the page is for, or None on the Spools tab.
    pub slot: Option<usize>,
    /// Klipper has no `vo_spool_library`, so the choice sets Moonraker's active spool (VO UI's Change spool).
    pub active_only: bool,
    /// The printer's own library keeps the spools.
    pub own: Option<Own>,
    /// On the Spools tab, the spool opened from the list.
    pub opened: Option<u64>,
    pub material: Option<String>,
    pub search: String,
    /// The keyboard, while the search is typed.
    pub keys: Option<Keys>,
    pub picker: Option<Picker>,
    /// A choice waiting on VO UI's questions: the spool (None for none) and the questions still to answer.
    pub ask: Option<(Option<u64>, Vec<Check>)>,
    /// Weight to edit, entry and whether the next digit replaces it.
    pub weight: Option<(Weight, String, bool)>,
    pub list_y: f32,
    /// How far the list was scrolled when the finger went down on it.
    pub drag: Option<f32>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Weight {
    Remaining(u64),
    Starting,
    /// A library spool's own starting weight.
    Initial(u64),
}

impl Weight {
    fn max(self, s: &State) -> u32 {
        match self {
            Self::Remaining(id) => match known(s, id).and_then(|sp| sp.initial_weight) {
                Some(weight) => weight.round() as u32,
                // The library makes the starting weight from what's left.
                None if s.own_spools() => MAX_WEIGHT,
                None => 0,
            },
            Self::Starting | Self::Initial(_) => MAX_WEIGHT,
        }
    }

    fn min(self) -> u32 {
        u32::from(matches!(self, Self::Initial(_)))
    }
}

/// A list of choices over the page.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Picker {
    Material,
    Sort,
    Registration,
}

/// What a touch on the spool page asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum SpoolAct {
    /// A material, or every material.
    Material(Option<String>),
    /// Open a picker.
    Pick(Picker),
    /// Sort by a key; the key already chosen turns the order round.
    Sort(String),
    ClosePicker,
    /// Open the keyboard for the search.
    Search,
    Key(keyboard::Key),
    SearchDone,
    SearchClear,
    ResetFilters,
    Refresh,
    /// Give the slot this spool, or none.
    Choose(Option<u64>),
    /// Answer the question shown.
    Answer(bool),
    /// Open the keypad for the filament left on this spool.
    Weigh(u64),
    AutoCreate(bool),
    /// Show each slot as its spool's location in Spoolman.
    Locations(bool),
    StartingWeight,
    WeighKey(keypad::Key),
    // The printer's own library.
    /// Open the keypad for this spool's starting weight.
    WeighStart(u64),
    /// Start a new spool in the slot.
    New,
    /// Open the list to choose the slot's spool from.
    ChooseAnother,
    /// Open this spool on the Spools tab.
    Open(u64),
    /// Ask before deleting this spool.
    Delete(u64),
    DeleteAnswer(bool),
    /// Ask before clearing what this printer measured of this filament of the library's.
    Clear(String),
    ClearAnswer(bool),
}

impl From<SpoolAct> for Action {
    fn from(a: SpoolAct) -> Action {
        Action::Box(BoxAction::Spool(a))
    }
}

/// The most characters the search takes.
const SEARCH_LIMIT: usize = 40;
/// The most digits the filament left takes: up to 99999 g.
const WEIGHT_DIGITS: usize = 5;
/// The most a spool holds, in grams.
const MAX_WEIGHT: u32 = 100_000;
/// What a library spool's starting weight is offered as.
const USUAL_WEIGHT: f64 = 1000.0;

/// What a library spool's weight would usually be, for the keypad to suggest while the spool has none.
fn suggested(s: &State, kind: Weight) -> Option<f64> {
    let (Weight::Remaining(id) | Weight::Initial(id)) = kind else { return None };
    let spool = known(s, id).filter(|sp| s.own_spools() && sp.initial_weight.is_none())?;
    match kind {
        Weight::Remaining(_) => Some((USUAL_WEIGHT - spool.used_weight.unwrap_or(0.0)).max(0.0)),
        _ => Some(USUAL_WEIGHT),
    }
}

impl SpoolPage {
    pub fn open(s: &State, slot: usize) -> SpoolPage {
        SpoolPage { slot: Some(slot), active_only: s.slots().is_none(), ..SpoolPage::tab(s) }
    }

    /// The Spools tab: every spool in the printer's own library, or Spoolman's.
    pub fn tab(s: &State) -> SpoolPage {
        SpoolPage {
            slot: None,
            active_only: false,
            own: s.own_spools().then(Own::default),
            opened: None,
            material: None,
            search: String::new(),
            keys: None,
            picker: None,
            ask: None,
            weight: None,
            list_y: 0.0,
            drag: None,
        }
    }

    /// The spool the slot has now, or the active spool without `vo_spool_library`. On the Spools tab, the one opened.
    pub fn current(&self, s: &State) -> Option<u64> {
        let Some(slot) = self.slot else { return self.opened };
        match s.slots() {
            Some(ss) if !self.active_only => ss.spools.get(&slot).copied(),
            _ => s.spool.as_ref().map(|sp| sp.id),
        }
    }

    /// Something is open over the list: the keyboard, a picker, a question, or the keypad.
    pub fn covered(&self) -> bool {
        self.keys.is_some()
            || self.picker.is_some()
            || self.ask.is_some()
            || self.weight.is_some()
            || self.own.as_ref().is_some_and(|own| own.delete.is_some() || own.clear.is_some())
    }

    /// The place this page was opened for still keeps the spools.
    pub fn shows(&self, s: &State) -> bool {
        if self.own.is_some() {
            s.own_spools()
        } else {
            s.spoolman()
        }
    }

    /// The page is a list of spools, Spoolman's or the library's.
    pub fn lists(&self) -> bool {
        if self.slot.is_none() {
            self.opened.is_none()
        } else {
            self.own.as_ref().is_none_or(|own| own.choosing)
        }
    }

    /// Back to the list on the Spools tab, with nothing over it.
    pub fn close_opened(&mut self) {
        self.weight = None;
        self.back();
        self.opened = None;
    }

    /// Back closes what's open over the list first.
    pub fn back(&mut self) {
        if self.weight.take().is_some() {
            return;
        }
        self.keys = None;
        self.picker = None;
        self.ask = None;
        if let Some(own) = &mut self.own {
            own.delete = None;
            own.clear = None;
        }
    }
}

/// The top bar's title, or None for the Spools tab's list, which has nothing to go back to.
pub fn page_title(p: &SpoolPage, language: Language) -> Option<String> {
    let text = |text| Some(crate::data::i18n::text(language, text).into());
    let Some(slot) = p.slot else {
        return if p.opened.is_some() { text("Spool") } else { p.keys.as_ref().and_then(|_| text("Spools")) };
    };
    match &p.own {
        Some(own) if own.choosing => text("Choose a spool"),
        Some(_) if slot == EXTERNAL_SLOT => text("External spool"),
        _ => Some(title(slot, language)),
    }
}

fn title(slot: usize, language: Language) -> String {
    match (slot == EXTERNAL_SLOT, language) {
        (true, Language::Hungarian) => "Külső tekercs · Spoolman".into(),
        (true, Language::English) => "External spool · Spoolman".into(),
        (true, Language::French) => "Bobine externe · Spoolman".into(),
        (true, Language::Chinese) => "外部料盘 · Spoolman".into(),
        (true, Language::Japanese) => "外部スプール · Spoolman".into(),
        (true, Language::Russian) => "Внешняя катушка · Spoolman".into(),
        (false, Language::Hungarian) => format!("Box {} · {} tekercs", slot / 4 + 1, slot_label(slot)),
        (false, Language::English) => format!("Box {} · {} spool", slot / 4 + 1, slot_label(slot)),
        (false, Language::French) => format!("Box {} · bobine {}", slot / 4 + 1, slot_label(slot)),
        (false, Language::Chinese) => format!("Box {} · {} 料盘", slot / 4 + 1, slot_label(slot)),
        (false, Language::Japanese) => format!("Box {} · {} のスプール", slot / 4 + 1, slot_label(slot)),
        (false, Language::Russian) => format!("Box {} · катушка {}", slot / 4 + 1, slot_label(slot)),
    }
}

/// How many spools the operator can choose from, before the search and material filter.
pub fn available(s: &State) -> usize {
    match &s.spool_list {
        SpoolList::Loaded(list) => list.available(),
        _ => 0,
    }
}

/// The top bar has the list's search.
pub fn searchable(s: &State, p: &SpoolPage) -> bool {
    if p.own.is_none() {
        return p.lists() && available(s) > 0;
    }
    p.lists() && s.library.pages.as_ref().is_some_and(|e| e.failed.is_none() && (filtering(p) || !e.is_empty()))
}

fn filtering(p: &SpoolPage) -> bool {
    !p.search.is_empty() || p.material.is_some()
}

/// The rows the list has: the spools shown, and one for a library page still to come.
fn rows(s: &State, p: &SpoolPage) -> usize {
    match (&p.own, &s.library.pages) {
        (None, _) => shown(s, p).len(),
        (Some(_), Some(e)) if e.ready() && e.failed.is_none() && !e.is_empty() => e.rows(),
        _ => 0,
    }
}

/// The library's spools on the screen, by row: the first and the last.
pub fn visible_rows(s: &State, p: &SpoolPage) -> (usize, usize) {
    let v = viewport(s, p);
    let y = p.list_y.clamp(0.0, max_scroll(rows(s, p), v));
    let at = |y: f32| (y / (ROW_H + ROW_GAP)) as usize;
    (at(y), at(y + v.h))
}

/// The places in the list of the spools shown, filtered and sorted.
pub fn shown(s: &State, p: &SpoolPage) -> Rc<[usize]> {
    match &s.spool_list {
        SpoolList::Loaded(list) => list.selectable(&p.search, p.material.as_deref(), &s.spool_sort),
        _ => Rc::new([]),
    }
}

/// A spool that was read, for the list or for a slot.
pub fn known(s: &State, id: u64) -> Option<&Spool> {
    let pages = s.library.pages.as_ref();
    let list = s.spool_list.spools().iter().find(|sp| sp.id == id);
    list.or_else(|| s.slot_spools.get(&id)).or_else(|| pages?.find(id))
}

/// Whether the slot's filament is at the toolhead, so a change during a print is checked as VO UI checks it.
fn loaded(s: &State, p: &SpoolPage) -> bool {
    match s.slots() {
        Some(ss) if !p.active_only => ss.loaded == p.slot,
        // VO UI's Change spool is the active spool's, always checked.
        _ => true,
    }
}

/// What choosing sends. A spool given to a slot the operator could edit now also sets the slot's filament and color
/// from the spool, as the slot's Save would (VO UI's `spoolSlotLines`).
fn choose(s: &State, p: &SpoolPage, slot: usize, spool: Option<u64>) -> Effect {
    if p.active_only {
        return Effect::Send(commands::active_spool(spool));
    }
    let filament = spool.and_then(|id| known(s, id)).and_then(|sp| slot_filament(s, slot, sp));
    Effect::Send(commands::slot_spool(slot, spool, filament.as_deref()))
}

/// The lines that set `slot`'s filament from `spool`, or None when the slot can't be edited now, the library has
/// none of the spool's material, or nothing changes.
fn slot_filament(s: &State, slot: usize, spool: &Spool) -> Option<String> {
    let (sl, offered) = filaments::editable(s, slot)?;
    filaments::save_script(&sl, &filaments::spool_filament(offered, &sl, spool)?)
}

/// Only printers that report both fields support registration. Zero uses the catalog.
fn registration(s: &State) -> Option<(bool, u64)> {
    if !s.spoolman() || !s.connected || s.printer.klippy != crate::data::printer::Klippy::Ready {
        return None;
    }
    let st = s.printer.status.get(sm::OBJECT)?;
    Some((st["auto_create"].as_bool()?, st["starting_weight"].as_u64().filter(|g| *g <= 100_000)?))
}

/// Whether each slot's spool has the slot as its location in Spoolman, on printers that report it.
fn locations(s: &State) -> Option<bool> {
    s.printer.status.get(sm::OBJECT)?["locations"].as_bool()
}

/// VO UI's `registrationCommand`: the switch alone keeps the saved starting weight, and a weight of 0 uses the
/// catalog's.
fn configure(on: bool, weight: Option<u32>) -> Effect {
    super::gcode(match weight {
        Some(grams) => format!("VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT={grams}"),
        None => format!("VO_SPOOL_LIBRARY AUTO_CREATE={}", u8::from(on)),
    })
}

/// Carries out a spool page action. The page closes after a choice, as VO UI's dialog does.
pub fn act(page: &mut Page, s: &State, a: SpoolAct) -> Vec<Effect> {
    let Page::Spool(p) = page else { return Vec::new() };
    let slot = p.slot;
    let filter = (p.search.clone(), p.material.clone());
    match a {
        SpoolAct::Material(m) => {
            p.material = m;
            p.picker = None;
            p.list_y = 0.0;
        }
        SpoolAct::Pick(which) => p.picker = Some(which),
        SpoolAct::ClosePicker => p.picker = None,
        SpoolAct::Sort(key) => {
            p.picker = None;
            let order = if s.spool_sort.key == key {
                SortOrder { key, desc: !s.spool_sort.desc }
            } else {
                SortOrder { key, desc: false }
            };
            p.list_y = 0.0;
            return vec![Effect::Sort(order)];
        }
        SpoolAct::Search => p.keys = Some(Keys::new(&p.search, SEARCH_LIMIT)),
        SpoolAct::Key(k) => {
            if let Some(keys) = &mut p.keys {
                keys.press(k);
            }
        }
        SpoolAct::SearchDone => {
            if let Some(keys) = p.keys.take() {
                p.search = keys.text.trim().to_string();
                p.list_y = 0.0;
            }
        }
        SpoolAct::Refresh => {
            if can_refresh(s) && !p.covered() {
                p.list_y = 0.0;
                return vec![match &p.own {
                    None => Effect::SpoolPage,
                    Some(own) if own.choosing => Effect::LibraryPages,
                    Some(_) => Effect::SpoolRows,
                }];
            }
        }
        SpoolAct::SearchClear | SpoolAct::ResetFilters => {
            if a == SpoolAct::ResetFilters {
                p.material = None;
            }
            p.search.clear();
            p.list_y = 0.0;
        }
        SpoolAct::Choose(spool) => {
            let Some(slot) = slot else { return Vec::new() };
            if spool.is_some_and(|id| known(s, id).is_none()) {
                return Vec::new();
            }
            if let Some(own) = &mut p.own {
                // The library asks nothing. The slot's spool shows again and waits for Klipper.
                let Some(sp) = spool.and_then(|id| known(s, id)).filter(|_| can_change(s)) else {
                    return Vec::new();
                };
                own.choosing = false;
                return vec![Effect::GiveSpool(slot, Some(Box::new(sp.clone())))];
            }
            let meta = s.job_meta();
            let chosen = spool.and_then(|id| known(s, id));
            let questions = sm::questions(chosen, loaded(s, p), &s.printer, meta, s.spool_warn);
            if questions.is_empty() {
                let effect = choose(s, p, slot, spool);
                *page = Page::Slots;
                return vec![effect, Effect::SpoolRows];
            }
            p.ask = Some((spool, questions));
        }
        SpoolAct::Answer(go) => {
            let (Some((spool, mut left)), Some(slot)) = (p.ask.take(), slot) else { return Vec::new() };
            if !go {
                return Vec::new();
            }
            left.remove(0);
            if left.is_empty() {
                let effect = choose(s, p, slot, spool);
                *page = Page::Slots;
                return vec![effect, Effect::SpoolRows];
            }
            p.ask = Some((spool, left));
        }
        SpoolAct::AutoCreate(on) => {
            if registration(s).is_some_and(|(current, _)| current != on) {
                return vec![configure(on, None)];
            }
        }
        SpoolAct::Locations(on) => {
            if registration(s).is_some() && locations(s).is_some_and(|current| current != on) {
                return vec![super::gcode(format!("VO_SPOOL_LIBRARY LOCATIONS={}", u8::from(on)))];
            }
        }
        SpoolAct::StartingWeight => {
            if let Some((true, grams)) = registration(s) {
                p.weight = Some((Weight::Starting, grams.to_string(), true));
            }
        }
        SpoolAct::Weigh(id) => {
            if let Some(sp) = known(s, id).filter(|sp| p.own.is_some() || sp.weighable()) {
                let entry = match sp.remaining_weight {
                    Some(left) => left.max(0.0).round().to_string(),
                    None if p.own.is_some() => String::new(),
                    None => "0".into(),
                };
                open_weight(p, Weight::Remaining(id), entry);
            }
        }
        SpoolAct::WeighStart(id) => {
            if let Some(sp) = known(s, id) {
                let entry = sp.initial_weight.map(|start| start.round().to_string()).unwrap_or_default();
                open_weight(p, Weight::Initial(id), entry);
            }
        }
        SpoolAct::New => {
            if let Some(slot) = slot.filter(|_| can_change(s)) {
                return vec![Effect::GiveSpool(slot, None)];
            }
        }
        SpoolAct::Open(id) => {
            if slot.is_none() {
                p.opened = Some(id);
                return vec![Effect::SpoolRows];
            }
        }
        SpoolAct::ChooseAnother => {
            if let Some(own) = &mut p.own {
                own.choosing = true;
                p.search.clear();
                p.material = None;
                p.list_y = 0.0;
                return vec![Effect::LibraryPages];
            }
        }
        SpoolAct::Delete(id) => {
            if let Some(own) = &mut p.own {
                own.delete = Some(id);
            }
        }
        SpoolAct::DeleteAnswer(go) => {
            if let Some(id) = p.own.as_mut().and_then(|own| own.delete.take()).filter(|_| go) {
                return vec![Effect::DeleteSpool(id)];
            }
        }
        SpoolAct::Clear(id) => {
            if let Some(own) = p.own.as_mut().filter(|_| filament_measure::removal(s, &id).is_some()) {
                own.clear = Some(id);
            }
        }
        SpoolAct::ClearAnswer(go) => {
            let id = p.own.as_mut().and_then(|own| own.clear.take()).filter(|_| go);
            if let Some(call) = id.and_then(|id| filament_measure::removal(s, &id)) {
                return vec![Effect::Send(call)];
            }
        }
        SpoolAct::WeighKey(key) => {
            let Some((kind, entry, selected)) = &mut p.weight else { return Vec::new() };
            let max = kind.max(s);
            let saving = p.own.as_ref().is_some_and(|own| own.saving);
            match key {
                keypad::Key::Cancel => p.weight = None,
                _ if saving => {}
                keypad::Key::Card | keypad::Key::Off => {}
                keypad::Key::Set => {
                    if let Some(g) = entry.parse::<u32>().ok().filter(|g| (kind.min()..=max).contains(g)) {
                        let effect = match *kind {
                            Weight::Remaining(id) => Effect::SpoolWeight(id, g),
                            Weight::Initial(id) => Effect::StartingWeight(id, g),
                            Weight::Starting if matches!(registration(s), Some((true, _))) => configure(true, Some(g)),
                            Weight::Starting => return Vec::new(),
                        };
                        match &mut p.own {
                            // The entry stays until the library has it.
                            Some(own) => own.saving = true,
                            None => p.weight = None,
                        }
                        return vec![effect];
                    }
                }
                keypad::Key::Digit(_) | keypad::Key::Delete => {
                    let from = if *selected && matches!(key, keypad::Key::Digit(_)) { "" } else { entry.as_str() };
                    let digits = if max == MAX_WEIGHT { 6 } else { WEIGHT_DIGITS };
                    *entry = keypad::press_to(from, key, digits);
                    *selected = false;
                }
            }
        }
    }
    // The library searches and filters its own list, so it's read again.
    if p.own.is_some() && filter != (p.search.clone(), p.material.clone()) {
        return vec![Effect::LibraryPages];
    }
    Vec::new()
}

/// A slot's spool can be changed in the library: Klipper takes the command, and no other change is waiting.
fn can_change(s: &State) -> bool {
    s.connected && s.library.up && s.printer.ready() && s.library.waiting.is_none()
}

fn open_weight(p: &mut SpoolPage, kind: Weight, entry: String) {
    p.weight = Some((kind, entry, true));
    if let Some(own) = &mut p.own {
        own.saving = false;
    }
}

// ---- layout -------------------------------------------------------------------------------------------------------

const GAP: f32 = 12.0;
const TOP_H: f32 = 44.0;
const ROW_H: f32 = 64.0;
const ACTION_H: f32 = 48.0;
const ACTION_W: f32 = 232.0;
const ROW_GAP: f32 = 6.0;
const CHIP_GAP: f32 = 8.0;
const CHIP_STYLE: TextStyle = TextStyle::new(16.0, CONTROL);

fn can_refresh(s: &State) -> bool {
    if s.own_spools() {
        let failed = s.library.pages.as_ref().map_or(s.library.error.is_some(), |e| e.failed.is_some());
        return s.connected && s.library.up && failed;
    }
    s.connected
        && s.spoolman()
        && match &s.spool_list {
            SpoolList::Failed(_) => true,
            SpoolList::Loaded(_) => available(s) == 0,
            _ => false,
        }
}

/// The slot can already have a spool even if the inventory no longer lists it. A slot with neither a spool nor a new
/// tag waiting for one has nothing to clear. VO UI's `clearAction` is the same.
fn no_spool_action(s: &State, p: &SpoolPage) -> Option<&'static str> {
    let SpoolList::Loaded(_) = &s.spool_list else { return None };
    if p.current(s).is_some() {
        Some("Unassign spool")
    } else if !p.active_only && s.slots().is_some_and(|ss| p.slot.is_some_and(|slot| ss.needs_spool.contains(&slot))) {
        Some("Without tracking")
    } else {
        None
    }
}

fn filters(s: &State, p: &SpoolPage) -> bool {
    if p.own.is_some() {
        let failed = s.library.pages.as_ref().is_some_and(|pages| pages.failed.is_some());
        return !failed && (filtering(p) || materials(s).len() > 1);
    }
    let n = available(s);
    n > 1 || (n == 1 && (!p.search.is_empty() || p.material.is_some()))
}

/// The list, drag area and clipped row targets all stop before the fixed actions.
fn viewport(s: &State, p: &SpoolPage) -> Rect {
    let mut v = content();
    if filters(s, p) {
        v = v.split_top(TOP_H, GAP).1;
    }
    if no_spool_action(s, p).is_some() {
        // Four complete rows fit between the filters and the action bar.
        v = v.split_bottom(ACTION_H + GAP, 10.0).0;
    }
    v
}

fn max_scroll(n: usize, v: Rect) -> f32 {
    scroll::overflow(n as f32 * (ROW_H + ROW_GAP) - ROW_GAP, v.h)
}

/// A finger went down at (x, y): remembers the scroll when it's on the list.
pub fn press(p: &mut SpoolPage, s: &State, x: f32, y: f32) {
    let v = viewport(s, p);
    p.drag = (p.lists() && !p.covered() && v.contains(x, y)).then(|| p.list_y.min(max_scroll(rows(s, p), v)));
}

/// A drag scrolls the list it started on. True when it moved.
pub fn drag(p: &mut SpoolPage, s: &State, from: (f32, f32), to: (f32, f32)) -> bool {
    let Some(base) = p.drag else { return false };
    let max = max_scroll(rows(s, p), viewport(s, p));
    scroll::pixels(&mut p.list_y, base, from.1, to.1, max)
}

/// The material choice's label.
fn material_label(ui: &Ui<Action>, m: Option<&str>) -> String {
    m.map_or_else(|| ui.tr("All materials").to_string(), String::from)
}

/// The materials to filter by.
fn materials(s: &State) -> Rc<[String]> {
    match &s.library.pages {
        Some(e) if s.own_spools() => e.materials.as_deref().unwrap_or_default().into(),
        _ => match &s.spool_list {
            SpoolList::Loaded(list) => list.materials(),
            _ => Rc::new([]),
        },
    }
}

/// A weight in whole grams.
pub fn grams(g: f64, language: Language) -> String {
    let unit = if language == Language::Russian { "г" } else { "g" };
    format!("{} {unit}", g.max(0.0).round())
}

/// "Last used 3 days ago", or "Never used".
pub fn last_used(ui: &Ui<Action>, s: &State, sp: &Spool) -> String {
    let language = s.language();
    let Some(at) = sp.last_used else { return ui.tr("Never used").to_string() };
    let ago = format::ago(at, s.now, language);
    match language {
        Language::Hungarian => format!("Utoljára használva {ago}"),
        Language::English => format!("Last used {ago}"),
        Language::French => format!("Utilisée {ago}"),
        Language::Chinese => format!("上次使用于 {ago}"),
        Language::Japanese => format!("最終使用 {ago}"),
        Language::Russian => format!("Использована {ago}"),
    }
}

fn sort_label(key: &str) -> &'static str {
    sm::SORT_KEYS.iter().find(|(k, _)| *k == key).map_or("Last used", |(_, label)| label)
}

/// "412 g" and "of 1 kg".
pub fn amounts(sp: &Spool, language: Language) -> (String, Option<String>) {
    let left = sp.remaining_weight.map_or_else(|| "—".to_string(), |w| format::weight(w.max(0.0), language));
    let of = sp.initial_weight.map(|w| match language {
        Language::Hungarian => format!("/ {}", format::weight(w, language)),
        Language::English => format!("of {}", format::weight(w, language)),
        Language::French => format!("sur {}", format::weight(w, language)),
        Language::Chinese => format!("/ {}", format::weight(w, language)),
        Language::Japanese => format!("/ {}", format::weight(w, language)),
        Language::Russian => format!("из {}", format::weight(w, language)),
    });
    (left, of)
}

/// The color of a spool's grams: the warning color on a low one, else `ink`.
pub fn grams_ink<A: Clone + PartialEq>(ui: &Ui<A>, spool: &Spool, ink: Color) -> Color {
    if spool.low() {
        ui.theme.warn
    } else {
        ink
    }
}

/// A spool and what's left on it, out to `size` across, centred at (cx, cy). None is an empty place for one.
pub fn spool_icon(ui: &mut Ui<Action>, cx: f32, cy: f32, size: f32, spool: Option<&Spool>) {
    let left = spool.and_then(Spool::left).map(|left| left as f32);
    // The glyph keeps 3 px round it for the loaded slot's ring, less the rim's own width.
    widgets::spool_left(ui, (cx, cy), size + 4.0, spool.and_then(|sp| sp.color), spool.is_some(), false, left);
}

// ---- drawing ------------------------------------------------------------------------------------------------------

/// Draws the page under the frame: the filters and the list, or the keyboard while the search is typed.
pub fn draw(ui: &mut Ui<Action>, s: &State, p: &SpoolPage) {
    if let Some(keys) = &p.keys {
        search_page(ui, keys);
        return;
    }
    if !p.lists() {
        return match (&p.own, p.opened.and_then(|id| known(s, id))) {
            (Some(_), _) => library::draw(ui, s, p),
            (None, Some(spool)) => server_spool::draw(ui, s, p, spool),
            (None, None) => empty(ui, s, p, content()),
        };
    }
    let v = viewport(s, p);
    let hits = ui.hit_count();
    list(ui, s, p, v);
    scroll::clip(ui, v, hits, RAIL);
    if filters(s, p) {
        top_row(ui, s, p);
    }
    if let Some(action) = no_spool_action(s, p) {
        let (_, bar) = content().split_bottom(ACTION_H, 0.0);
        ui.push(Step::Box {
            r: Rect::new(bar.x, bar.y - GAP, bar.w, 1.0),
            radius: 0.0,
            fill: ui.theme.line,
            ring: None,
        });
        if registration(s).is_some() {
            registration_button(ui, bar.split_left(ACTION_W, 0.0).0);
        }
        widgets::button(
            ui,
            bar.split_right(ACTION_W, 0.0).1,
            ButtonKind::Plain,
            Label::new(ui.tr(action), 17.0),
            SpoolAct::Choose(None).into(),
            true,
        );
    }
}

fn registration_button(ui: &mut Ui<Action>, r: Rect) {
    widgets::button(
        ui,
        r,
        ButtonKind::Plain,
        Label::new(ui.tr("Spool settings"), 17.0).icon(Icon::SlidersHorizontal, 19.0),
        SpoolAct::Pick(Picker::Registration).into(),
        true,
    );
}

fn registration_picker(ui: &mut Ui<Action>, s: &State, screen: Rect) {
    let config = registration(s);
    let row_h = 68.0;
    let located = config.and_then(|_| locations(s));
    let rows = 2.0 + f32::from(u8::from(matches!(config, Some((true, _))))) + f32::from(u8::from(located.is_some()));
    // The switch stays under the finger when the weight row appears.
    let card = screen.center(480.0, row_h * 4.0).split_top(row_h * rows, 0.0).0;
    let (header, body) = card.split_top(row_h, 0.0);
    widgets::dim(ui, screen);
    ui.hit(screen, SpoolAct::ClosePicker.into());
    widgets::card(ui, card);
    let inner = header.inset_xy(16.0, 12.0);
    widgets::text(
        ui,
        inner.x,
        inner.center_y() - lh(21.0) / 2.0,
        lh(21.0),
        ui.tr("Spools · All slots"),
        TextStyle::new(21.0, BOLD),
        ui.theme.ink,
    );
    widgets::button(
        ui,
        inner.split_right(44.0, 0.0).1,
        ButtonKind::Plain,
        Label::new("", 17.0).icon(Icon::X, 20.0),
        SpoolAct::ClosePicker.into(),
        true,
    );
    let Some((on, grams)) = config else {
        widgets::centered_label(
            ui,
            body,
            &Label::new(ui.tr("Spool settings unavailable"), 17.0),
            SEMIBOLD,
            0.0,
            ui.theme.ink_2,
        );
        return;
    };
    let (auto, rest) = body.split_top(row_h, 0.0);
    let (weight, last) = if on { rest.split_top(row_h, 0.0) } else { (rest, rest) };
    let r = settings::row(ui, auto, "Auto-create spools from tags", None, false);
    toggle::toggle(
        ui,
        r.right() - toggle::WIDTH,
        r.center_y() - toggle::HEIGHT / 2.0,
        on,
        auto,
        SpoolAct::AutoCreate(!on).into(),
        true,
    );
    if on {
        let value = match (grams, s.language()) {
            (0, _) => ui.tr("Catalog").to_string(),
            (_, Language::Russian) => format!("{grams} г"),
            (_, Language::Hungarian) => format!("{grams} g"),
            (_, Language::English) => format!("{grams} g"),
            (_, Language::French) => format!("{grams} g"),
            (_, Language::Chinese) => format!("{grams} g"),
            (_, Language::Japanese) => format!("{grams} g"),
        };
        let r = settings::row(ui, weight, "Starting weight", None, false);
        ui.hit(weight, SpoolAct::StartingWeight.into());
        settings::open_button(ui, r.right(), r.center_y(), &value, SpoolAct::StartingWeight.into(), true);
    }
    if let Some(on) = located {
        let r = settings::row(ui, last, "Show slots as locations in Spoolman", None, false);
        toggle::toggle(
            ui,
            r.right() - toggle::WIDTH,
            r.center_y() - toggle::HEIGHT / 2.0,
            on,
            last,
            SpoolAct::Locations(!on).into(),
            true,
        );
    }
}

/// The material chips (or one button for them when they don't fit), the sort, and a search's text with its clear.
fn top_row(ui: &mut Ui<Action>, s: &State, p: &SpoolPage) {
    let t = ui.theme;
    let r = Rect::new(content().x, content().y, content().w, TOP_H);
    if !p.search.is_empty() {
        let clear = Rect::new(r.right() - 48.0, r.y, 48.0, TOP_H);
        let field = Rect::new(r.x, r.y, clear.x - CHIP_GAP - r.x, TOP_H);
        widgets::rounded(ui, field, 12.0, t.inset);
        ui.push(Step::Icon {
            icon: Icon::Search,
            x: field.x + 12.0,
            y: field.center_y() - 9.0,
            size: 18.0,
            color: t.ink_3,
        });
        let style = TextStyle::new(17.0, SEMIBOLD);
        widgets::text_fit(
            ui,
            field.x + 38.0,
            field.center_y() - lh(17.0) / 2.0,
            lh(17.0),
            &p.search,
            style,
            t.ink,
            field.w - 50.0,
        );
        ui.hit(field, SpoolAct::Search.into());
        widgets::button(
            ui,
            clear,
            ButtonKind::Plain,
            Label::new("", 17.0).icon(Icon::X, 20.0),
            SpoolAct::SearchClear.into(),
            true,
        );
        return;
    }
    let mut room = r.w;
    // The library's list is always by last use, newest first.
    if p.own.is_none() {
        let order = &s.spool_sort;
        let icon = if order.desc { Icon::ArrowDownWideNarrow } else { Icon::ArrowUpNarrowWide };
        let sort_text = ui.tr(sort_label(&order.key)).to_string();
        let sort_w = 12.0 + 18.0 + 6.0 + ui.measure(&sort_text, &CHIP_STYLE) + 12.0;
        let sort = Rect::new(r.right() - sort_w, r.y, sort_w, TOP_H);
        widgets::button(
            ui,
            sort,
            ButtonKind::Plain,
            Label::new(&sort_text, 16.0).icon(icon, 18.0),
            SpoolAct::Pick(Picker::Sort).into(),
            true,
        );
        room = sort.x - GAP - r.x;
    }
    let mats = materials(s);
    if mats.len() < 2 && p.material.is_none() {
        return;
    }
    let labels: Vec<Option<String>> = std::iter::once(None).chain(mats.iter().cloned().map(Some)).collect();
    let widths: Vec<f32> =
        labels.iter().map(|m| 32.0 + ui.measure(&material_label(ui, m.as_deref()), &CHIP_STYLE)).collect();
    let total = widths.iter().sum::<f32>() + CHIP_GAP * (widths.len() as f32 - 1.0);
    if total <= room {
        let mut x = r.x;
        for (m, w) in labels.iter().zip(widths) {
            let kind = if *m == p.material { ButtonKind::On } else { ButtonKind::Plain };
            let label = material_label(ui, m.as_deref());
            widgets::button(
                ui,
                Rect::new(x, r.y, w, TOP_H),
                kind,
                Label::new(&label, 16.0),
                SpoolAct::Material(m.clone()).into(),
                true,
            );
            x += w + CHIP_GAP;
        }
    } else {
        let label = material_label(ui, p.material.as_deref());
        let w = (16.0 + ui.measure(&label, &CHIP_STYLE) + 8.0 + 18.0 + 14.0).min(room);
        let kind = if p.material.is_some() { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(r.x, r.y, w, TOP_H);
        widgets::button(ui, b, kind, Label::new(&label, 16.0), SpoolAct::Pick(Picker::Material).into(), true);
    }
}

/// Loading, an empty inventory, a search with no matches and a failed request have different next steps. VO UI's
/// Spool selection shows the same states with the same words.
fn empty(ui: &mut Ui<Action>, s: &State, p: &SpoolPage, v: Rect) {
    let pages = s.library.pages.as_ref().filter(|_| p.own.is_some());
    let inventory = match pages {
        Some(e) => e.ready() && e.failed.is_none() && !filtering(p),
        None => matches!(&s.spool_list, SpoolList::Loaded(_)) && available(s) == 0,
    };
    let retry = can_refresh(s).then_some(("Try again", SpoolAct::Refresh));
    let (message, action) = match &s.spool_list {
        _ if pages.is_some_and(|e| e.failed.is_some()) => ("The spool library isn't available.", retry),
        _ if pages.is_some() && inventory => (if p.slot.is_some() { "No other spools" } else { "No spools yet" }, None),
        _ if pages.is_some_and(SpoolPages::ready) => {
            ("No spools found", Some(("Clear filters", SpoolAct::ResetFilters)))
        }
        SpoolList::Closed | SpoolList::Loading => ("Loading…", None),
        SpoolList::Failed(_) => ("Spoolman server not available.", retry),
        SpoolList::Loaded(_) if inventory => {
            ("No available spools in Spoolman", can_refresh(s).then_some(("Refresh list", SpoolAct::Refresh)))
        }
        SpoolList::Loaded(_) => ("No spools found", Some(("Clear filters", SpoolAct::ResetFilters))),
    };
    // Spoolman's or Moonraker's reason tells a wrong address from a server that's down.
    let detail_style = TextStyle::new(15.0, REGULAR);
    let failure = match (pages, &s.spool_list) {
        (Some(e), _) => e.failed.as_deref().unwrap_or(""),
        (None, SpoolList::Failed(e)) => e,
        _ => "",
    };
    let detail = widgets::wrap(ui, failure.trim(), &detail_style, v.w - 80.0, 3);
    let line = lh(21.0);
    let gap = 16.0;
    let above = if inventory { 56.0 + gap } else { 0.0 };
    let inline_settings = p.slot.is_some()
        && v.bottom() == content().bottom()
        && registration(s).is_some()
        && !matches!(s.spool_list, SpoolList::Closed | SpoolList::Loading);
    let below = if action.is_some() || inline_settings { ACTION_H + gap } else { 0.0 };
    let details = if detail.is_empty() { 0.0 } else { 6.0 + detail.len() as f32 * lh(15.0) };
    let y = v.center_y() - (above + line + details + below) / 2.0;
    if inventory {
        spool_icon(ui, v.center_x(), y + 28.0, 56.0, None);
    }
    let title = Rect::new(v.x, y + above, v.w, line);
    widgets::centered_label(ui, title, &Label::new(ui.tr(message), 21.0), SEMIBOLD, 0.0, ui.theme.ink);
    for (i, text) in detail.iter().enumerate() {
        let w = ui.measure(text, &detail_style);
        let y = title.bottom() + 6.0 + i as f32 * lh(15.0);
        widgets::text(ui, v.center_x() - w / 2.0, y, lh(15.0), text, detail_style, ui.theme.ink_2);
    }
    let shift = if inline_settings && action.is_some() { (ACTION_W + GAP) / 2.0 } else { 0.0 };
    let top = title.bottom() + details;
    let button = |dx| Rect::new(v.center_x() - ACTION_W / 2.0 + dx, top + gap, ACTION_W, ACTION_H);
    if inline_settings {
        registration_button(ui, button(-shift));
    }
    if let Some((name, action)) = action {
        let icon = if action == SpoolAct::Refresh { Icon::RefreshCw } else { Icon::X };
        let b = button(shift);
        widgets::button(ui, b, ButtonKind::Plain, Label::new(ui.tr(name), 17.0).icon(icon, 18.0), action.into(), true);
    }
}

fn list(ui: &mut Ui<Action>, s: &State, p: &SpoolPage, v: Rect) {
    let shown = shown(s, p);
    let rows = rows(s, p);
    if rows == 0 {
        return empty(ui, s, p, v);
    }
    let pages = s.library.pages.as_ref().filter(|_| p.own.is_some());
    let scroll = p.list_y.clamp(0.0, max_scroll(rows, v));
    let current = p.current(s);
    let slots = s.slots().unwrap_or_default();
    let first = (scroll / (ROW_H + ROW_GAP)) as usize;
    for i in first..rows {
        let r = Rect::new(v.x, v.y - scroll + i as f32 * (ROW_H + ROW_GAP), v.w, ROW_H);
        if r.y > v.bottom() {
            break;
        }
        let spool = match pages {
            Some(e) => e.at(i),
            None => Some(&s.spool_list.spools()[shown[i]]),
        };
        let Some(sp) = spool else {
            // Its page is on its way.
            widgets::rounded(ui, r, 12.0, ui.theme.inset);
            widgets::centered_label(ui, r, &Label::new(ui.tr("Loading…"), 15.0), REGULAR, 0.0, ui.theme.ink_3);
            continue;
        };
        let here = Some(sp.id) == current;
        row(ui, s, p, r, sp, here, slots.of(sp.id));
    }
}

/// A spool's row: its drawing, name and slot, details, and what's left, with the pencil on the slot's own spool.
#[allow(clippy::too_many_arguments)]
fn row(ui: &mut Ui<Action>, s: &State, p: &SpoolPage, r: Rect, sp: &Spool, here: bool, slot: Option<usize>) {
    let t = ui.theme;
    let language = s.language();
    if here {
        ui.push(Step::Box { r, radius: 12.0, fill: t.accent_tint, ring: Some(Ring::inset(t.accent, 1.5)) });
    } else {
        widgets::rounded(ui, r, 12.0, t.inset);
    }
    let own = p.own.is_some();
    let there = sp.only_there();
    if there {
        // Nothing of it can be opened here.
    } else if p.slot.is_none() {
        ui.hit(r, SpoolAct::Open(sp.id).into());
    } else if !(own && here) {
        // The library's spool the slot already has is only marked.
        ui.hit(r, SpoolAct::Choose(Some(sp.id)).into());
    }
    spool_icon(ui, r.x + 12.0 + 21.0, r.center_y(), 42.0, Some(sp));
    let mut right = r.right() - 12.0;
    if here && sp.weighable() && !own {
        let b = Rect::new(right - 44.0, r.center_y() - 22.0, 44.0, 44.0);
        widgets::button(
            ui,
            b,
            ButtonKind::Plain,
            Label::new("", 17.0).icon(Icon::Pencil, 18.0),
            SpoolAct::Weigh(sp.id).into(),
            true,
        );
        right = b.x - 12.0;
    }
    let (left, of) = if there {
        (String::new(), None)
    } else if own {
        (count(sp, language), None)
    } else {
        amounts(sp, language)
    };
    let top = r.center_y() - (lh(17.0) * 0.95 + lh(14.0)) / 2.0;
    let lw = widgets::text_right(ui, right, top, lh(17.0), &left, TextStyle::new(17.0, BOLD), grams_ink(ui, sp, t.ink));
    let mut amount_w = right - lw;
    if let Some(of) = &of {
        let ow = right
            - widgets::text_right(ui, right, top + lh(17.0), lh(14.0), of, TextStyle::new(14.0, REGULAR), t.ink_3);
        amount_w = amount_w.max(ow);
    } else if own {
        // What this printer measured of its filament. One in a slot says when it has no curve here.
        let mut x = right;
        for (i, (text, curve)) in facts(ui, s, sp.filament_id.as_deref(), slot.is_some()).iter().rev().enumerate() {
            if i > 0 {
                x = widgets::text_right(ui, x, top + lh(17.0), lh(14.0), " · ", TextStyle::new(14.0, REGULAR), t.ink_3);
            }
            let (weight, ink) = if *curve { (SEMIBOLD, t.accent_ink) } else { (REGULAR, t.ink_3) };
            x = widgets::text_right(ui, x, top + lh(17.0), lh(14.0), text, TextStyle::new(14.0, weight), ink);
        }
        amount_w = amount_w.max(right - x);
    }
    let tx = r.x + 12.0 + 42.0 + 12.0;
    let tw = right - amount_w - 12.0 - tx;
    let name_style = TextStyle::new(17.0, BOLD);
    let label = slot.map(|slot| slot_label(slot).to_string()).or_else(|| s.loaded_on(sp));
    let pill_w = label.as_ref().map_or(0.0, |l| super::parts::pill_width(ui, l, 12.0) + 8.0);
    let nw = widgets::text_fit(ui, tx, top, lh(17.0), &sp.name, name_style, t.ink, tw - pill_w);
    if let Some(l) = &label {
        let (fill, ink) = if here { (t.accent_tint, t.accent_ink) } else { (Color::TRANSPARENT, t.ink) };
        super::parts::pill(ui, tx + nw + 8.0, top + (lh(17.0) - lh(13.5) - 8.0) / 2.0, l, 12.0, fill, ink);
    }
    let mut details = Vec::new();
    if !there {
        details.push(s.spool_number(sp));
    }
    details.extend(sp.material.clone());
    details.extend(sp.location.clone());
    if !there {
        details.push(last_used(ui, s, sp));
    }
    details.extend(sp.comment.clone());
    let st = TextStyle::new(14.0, REGULAR);
    widgets::text_fit(ui, tx, top + lh(17.0), lh(14.0), &details.join(" · "), st, t.ink_2, tw);
}

/// The search's field with Done, and the keyboard.
fn search_page(ui: &mut Ui<Action>, keys: &Keys) {
    let t = ui.theme;
    let (top, board) = content().split_top(52.0, 10.0);
    let done_w = 110.0;
    let field = Rect::new(top.x, top.y, top.w - done_w - 8.0, top.h);
    ui.push(Step::Box { r: field, radius: 12.0, fill: t.inset, ring: Some(Ring::inset(t.accent, 1.5)) });
    ui.push(Step::Icon {
        icon: Icon::Search,
        x: field.x + 14.0,
        y: field.center_y() - 10.0,
        size: 20.0,
        color: t.ink_3,
    });
    let style = TextStyle::new(21.0, SEMIBOLD);
    let x = field.x + 44.0;
    let w =
        widgets::text_fit(ui, x, field.center_y() - lh(21.0) / 2.0, lh(21.0), &keys.text, style, t.ink, field.w - 60.0);
    ui.push(Step::Box {
        r: Rect::new(x + w + 1.0, field.center_y() - 13.0, 2.0, 26.0),
        radius: 0.0,
        fill: t.accent,
        ring: None,
    });
    let done = Rect::new(field.right() + 8.0, top.y, done_w, top.h);
    widgets::button(ui, done, ButtonKind::Primary, Label::new(ui.tr("Done"), 17.0), SpoolAct::SearchDone.into(), true);
    keyboard::keyboard(ui, board, keys, |k| SpoolAct::Key(k).into());
}

/// The grams the library's keypad takes.
fn range(min: u32, max: u32, language: Language) -> String {
    match language {
        Language::English => format!("{min} to {max} g"),
        Language::French => format!("{min} à {max} g"),
        Language::Hungarian => format!("{min}–{max} g"),
        Language::Russian => format!("От {min} до {max} г"),
        Language::Chinese => format!("{min} 到 {max} g"),
        Language::Japanese => format!("{min}〜{max} g"),
    }
}

/// What's drawn over the frame: a picker, a question, or the keypad.
pub fn over(ui: &mut Ui<Action>, s: &State, p: &SpoolPage) {
    let screen = crate::screens::frame::screen();
    if let Some(which) = p.picker.filter(|_| p.weight.is_none()) {
        match which {
            Picker::Registration => registration_picker(ui, s, screen),
            Picker::Material => {
                let mats = materials(s);
                let labels: Vec<(Option<String>, String)> = std::iter::once(None)
                    .chain(mats.iter().cloned().map(Some))
                    .map(|m| (m.clone(), material_label(ui, m.as_deref())))
                    .collect();
                let choices: Vec<Choice<Action>> = labels
                    .iter()
                    .map(|(m, label)| Choice {
                        label,
                        action: SpoolAct::Material(m.clone()).into(),
                        chosen: *m == p.material,
                    })
                    .collect();
                picker::picker(ui, screen, ui.tr("Material"), &choices, SpoolAct::ClosePicker.into());
            }
            Picker::Sort => {
                let labels: Vec<(&str, String)> =
                    sm::SORT_KEYS.iter().map(|(k, label)| (*k, ui.tr(label).to_string())).collect();
                let choices: Vec<Choice<Action>> = labels
                    .iter()
                    .map(|(k, label)| Choice {
                        label,
                        action: SpoolAct::Sort(k.to_string()).into(),
                        chosen: s.spool_sort.key == *k,
                    })
                    .collect();
                picker::picker(ui, screen, ui.tr("Sort by"), &choices, SpoolAct::ClosePicker.into());
            }
        }
    }
    if let Some(id) = p.own.as_ref().and_then(|own| own.delete) {
        library::ask_delete(ui, s, id);
    }
    if p.own.as_ref().is_some_and(|own| own.clear.is_some()) {
        library::ask_clear(ui, s, p);
    }
    if let Some((_, left)) = &p.ask {
        if let Some(check) = left.first() {
            let (title, cancel, go) = (ui.tr("Confirm"), ui.tr("Cancel"), ui.tr("Continue"));
            let body = ui.tr(check.text());
            widgets::confirm_body(
                ui,
                screen,
                title,
                body,
                Label::new(cancel, 17.0),
                (Label::new(go, 17.0), ButtonKind::Primary),
                SpoolAct::Answer(false).into(),
                SpoolAct::Answer(true).into(),
            );
        }
    }
    if let Some((kind, entry, selected)) = &p.weight {
        let (min, max) = (kind.min(), kind.max(s));
        let own = p.own.as_ref();
        let (title, range) = match (*kind, s.language()) {
            (Weight::Initial(_) | Weight::Remaining(_), language) if own.is_some() => {
                let title = if min == 0 { "Left" } else { "Starting weight" };
                (ui.tr(title).to_string(), range(min, max, language))
            }
            (Weight::Starting | Weight::Initial(_), _) => {
                (ui.tr("Starting weight").to_string(), ui.tr("0 (catalog) to 100000 g").to_string())
            }
            (Weight::Remaining(id), Language::Hungarian) => {
                (format!("Maradék a tekercsen (#{id})"), format!("0–{max} g"))
            }
            (Weight::Remaining(id), Language::English) => {
                (format!("Filament left on spool #{id}"), format!("0 to {max} g"))
            }
            (Weight::Remaining(id), Language::French) => {
                (format!("Filament restant sur la bobine n° {id}"), format!("0 à {max} g"))
            }
            (Weight::Remaining(id), Language::Chinese) => (format!("料盘 #{id} 的剩余耗材"), format!("0 到 {max} g")),
            (Weight::Remaining(id), Language::Japanese) => {
                (format!("スプール #{id} の残りのフィラメント"), format!("0〜{max} g"))
            }
            (Weight::Remaining(id), Language::Russian) => {
                (format!("Остаток филамента на катушке #{id}"), format!("От 0 до {max} g"))
            }
        };
        let value = entry.parse::<u32>().ok();
        let hint = suggested(s, *kind).map(|grams| grams.round().to_string()).unwrap_or_default();
        let look = KeypadLook {
            title: &title,
            range: &range,
            entry,
            hint: &hint,
            selected: *selected,
            error: value.is_some_and(|v| v > max),
            can_set: value.is_some_and(|v| (min..=max).contains(&v))
                && own.is_none_or(|own| !own.saving)
                && (*kind != Weight::Starting || matches!(registration(s), Some((true, _)))),
            off: false,
        };
        keypad::keypad(ui, screen, &look, |k| SpoolAct::WeighKey(k).into());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn titles_name_the_slot() {
        assert_eq!(title(1, Language::English), "Box 1 · 1B spool");
        assert_eq!(title(EXTERNAL_SLOT, Language::English), "External spool · Spoolman");
        assert_eq!(title(5, Language::Russian), "Box 2 · катушка 2B");
        assert_eq!(title(1, Language::Chinese), "Box 1 · 1B 料盘");
        assert_eq!(title(EXTERNAL_SLOT, Language::Chinese), "外部料盘 · Spoolman");
    }
}
