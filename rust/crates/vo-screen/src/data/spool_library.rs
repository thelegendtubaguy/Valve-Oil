//! The printer's own spool library, which Moonraker's `vo_spool_library` component serves with Spoolman's calls: whether
//! it answers, the pages of spools near the ones on the screen, and a change waiting for Klipper. Only the
//! slots' spools and those pages are ever held, whatever the library holds.

use super::i18n::Language;
use super::qbox;
use super::spoolman::{LoadedOn, Spool, StartedOn};
use super::state::State;
use serde_json::Value;
use std::collections::BTreeSet;
use std::time::{Duration, Instant};

/// Where spools are kept, from the components Moonraker loaded.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Place {
    /// On the printer, in its spool library.
    Printer,
    /// On a Spoolman server.
    Spoolman,
}

impl Place {
    pub fn from_components(components: &[String]) -> Option<Place> {
        let has = |name: &str| components.iter().any(|c| c == name);
        if has("vo_spool_library") {
            return Some(Place::Printer);
        }
        has("spoolman").then_some(Place::Spoolman)
    }

    /// `vo_spool_library`'s `place` for it.
    pub fn id(self) -> &'static str {
        match self {
            Place::Printer => "library",
            Place::Spoolman => "spoolman",
        }
    }
}

/// How long Klipper has to report a slot's new spool once it ran the command.
pub const ANSWER_WITHIN: Duration = Duration::from_secs(10);
/// The spools in one page.
pub const PAGE: usize = 50;
/// How many spools past the ones on the screen are kept or read ahead.
const AHEAD: usize = 20;

/// The library as the screens use it.
#[derive(Clone, Debug, Default)]
pub struct Library {
    /// Moonraker reaches it.
    pub up: bool,
    /// Why a slot's spool couldn't be read.
    pub error: Option<String>,
    /// The slots' spools the library says it doesn't have.
    pub gone: BTreeSet<u64>,
    /// The spools of the list, while their list shows.
    pub pages: Option<SpoolPages>,
    pub waiting: Option<Waiting>,
}

/// A new spool or another one asked for a slot, until Klipper reports it.
#[derive(Clone, Debug, PartialEq)]
pub struct Waiting {
    pub slot: usize,
    /// The spool the slot had.
    pub from: Option<u64>,
    /// The other spool, or None for a new one.
    pub give: Option<Spool>,
    /// When to give up, once Klipper ran the command.
    pub until: Option<Instant>,
}

impl Waiting {
    /// The slot now has what was asked for.
    pub fn done(&self, now: Option<u64>) -> bool {
        match &self.give {
            Some(spool) => now == Some(spool.id),
            None => now.is_some() && now != self.from,
        }
    }
}

/// One page of spools. Its place in the list stays when its spools are dropped.
#[derive(Clone, Debug, PartialEq, Default)]
struct Page {
    /// The service's token for where it starts. None is the newest.
    before: Option<String>,
    len: usize,
    spools: Option<Vec<Spool>>,
    asked: bool,
}

/// The spools of a search and material, newest use first.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct SpoolPages {
    pub search: String,
    pub material: Option<String>,
    /// The library's materials, once read.
    pub materials: Option<Vec<String>>,
    pages: Vec<Page>,
    pub failed: Option<String>,
    /// Tells this list's answers from a search's before it.
    pub run: u64,
}

impl SpoolPages {
    pub fn new(search: &str, material: Option<&str>, materials: Option<Vec<String>>, run: u64) -> SpoolPages {
        SpoolPages {
            search: search.into(),
            material: material.map(String::from),
            materials,
            pages: vec![Page::default()],
            failed: None,
            run,
        }
    }

    /// The first page and the materials have come, or the list can't be read.
    pub fn ready(&self) -> bool {
        self.failed.is_some()
            || (self.materials.is_some() && self.pages.first().is_some_and(|p| p.spools.is_some() || p.len > 0))
    }

    /// How many spools are known so far.
    pub fn len(&self) -> usize {
        self.pages.iter().map(|p| p.len).sum()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Rows the list takes: the spools, and one for a page still to come.
    pub fn rows(&self) -> usize {
        self.len() + usize::from(self.pages.last().is_some_and(|p| p.spools.is_none() && p.len == 0))
    }

    /// The spool at a row, None while its page isn't held.
    pub fn at(&self, mut row: usize) -> Option<&Spool> {
        for page in &self.pages {
            if row < page.len {
                return page.spools.as_ref()?.get(row);
            }
            row -= page.len;
        }
        None
    }

    fn held(&self) -> impl Iterator<Item = &Spool> {
        self.pages.iter().filter_map(|p| p.spools.as_ref()).flatten()
    }

    pub fn find(&self, id: u64) -> Option<&Spool> {
        self.held().find(|s| s.id == id)
    }

    /// Drops the pages away from rows `first` to `last`, and returns the pages to read, each by its place and token.
    pub fn show(&mut self, first: usize, last: usize) -> Vec<(usize, Option<String>)> {
        let mut out = Vec::new();
        if self.failed.is_some() {
            return out;
        }
        let mut start = 0;
        for (i, page) in self.pages.iter_mut().enumerate() {
            let end = start + page.len.max(1);
            if end + AHEAD > first && start <= last + AHEAD {
                if page.spools.is_none() && !page.asked {
                    page.asked = true;
                    out.push((i, page.before.clone()));
                }
            } else {
                page.spools = None;
            }
            start += page.len;
        }
        out
    }

    /// A page came. When it no longer ends where the next one starts, the pages after it are read again.
    pub fn take(&mut self, index: usize, spools: Vec<Spool>, next: Option<String>) {
        let Some(page) = self.pages.get_mut(index) else { return };
        page.asked = false;
        page.len = spools.len();
        page.spools = Some(spools);
        if next.is_none() || self.pages.get(index + 1).is_none_or(|p| p.before != next) {
            self.pages.truncate(index + 1);
            if next.is_some() {
                self.pages.push(Page { before: next, ..Page::default() });
            }
        }
    }

    /// A spool changed: its row shows it where it was.
    pub fn update(&mut self, spool: &Spool) {
        for row in self.pages.iter_mut().filter_map(|p| p.spools.as_mut()).flatten() {
            if row.id == spool.id {
                // A change doesn't say where the spool is.
                let loaded_on = row.loaded_on.take();
                *row = Spool { loaded_on, ..spool.clone() };
            }
        }
    }

    pub fn remove(&mut self, id: u64) {
        for page in &mut self.pages {
            if let Some(spools) = &mut page.spools {
                spools.retain(|s| s.id != id);
                page.len = spools.len();
            }
        }
    }
}

impl Spool {
    /// One of the library's spools: Spoolman's shape, with the filament library's ID and every color.
    pub fn of_library(v: &Value) -> Option<Spool> {
        let f = &v["filament"];
        let hexes = f["multi_color_hexes"].as_str().or_else(|| f["color_hex"].as_str()).unwrap_or("");
        // Four are what a slot keeps.
        let colors =
            hexes.split(',').take(4).filter_map(|h| crate::gfx::color::Color::parse(&format!("#{h}"))).collect();
        let filament_id = f["external_id"].as_str().map(String::from);
        let from = &v["started_on"];
        let started_on = from["spool"].as_u64().map(|spool| {
            Box::new(StartedOn {
                printer: from["id"].as_str().unwrap_or("").to_string(),
                name: from["name"].as_str().unwrap_or("").trim().to_string(),
                spool,
            })
        });
        let at = &v["loaded_on"];
        let loaded_on = at["slot"].as_u64().map(|slot| {
            Box::new(LoadedOn {
                printer: at["id"].as_str().unwrap_or("").to_string(),
                name: at["name"].as_str().unwrap_or("").trim().to_string(),
                slot: slot as usize,
            })
        });
        let parsed = if loaded_on.is_some() && v["id"].as_i64().is_some_and(|id| id < 0) {
            let mut there = v.clone();
            there["id"] = 0.into();
            Spool::parse(&there)
        } else {
            Spool::parse(v)
        };
        let mut spool = Spool { filament_id, colors, started_on, loaded_on, ..parsed? };
        // The brand and name as one, unless the name starts with the brand ("QIDI PLA Basic").
        if let (Some(vendor), Some(name)) = (&spool.vendor, &spool.filament) {
            let has = name.to_lowercase().starts_with(&vendor.to_lowercase());
            spool.name = if has { name.clone() } else { format!("{vendor} {name}") };
        }
        Some(spool)
    }
}

/// What's left on a library spool with a starting weight, or used from one without, in whole grams.
pub fn count(spool: &Spool, language: Language) -> String {
    let Some(left) = spool.remaining_weight else { return used(spool, language) };
    let g = left.max(0.0).round();
    match language {
        Language::English => format!("{g} g left"),
        Language::French if g < 2.0 => format!("{g} g restant"),
        Language::French => format!("{g} g restants"),
        Language::Hungarian => format!("{g} g maradt"),
        Language::Russian => format!("остаток {g} г"),
        Language::Chinese => format!("剩余 {g} g"),
        Language::Japanese => format!("残り {g} g"),
    }
}

/// The grams used from a library spool.
pub fn used(spool: &Spool, language: Language) -> String {
    let g = spool.used_weight.unwrap_or(0.0).max(0.0).round();
    match language {
        Language::English => format!("{g} g used"),
        Language::French if g < 2.0 => format!("{g} g utilisé"),
        Language::French => format!("{g} g utilisés"),
        Language::Hungarian => format!("{g} g elhasználva"),
        Language::Russian => format!("расход {g} г"),
        Language::Chinese => format!("已用 {g} g"),
        Language::Japanese => format!("{g} g 使用"),
    }
}

/// The lines that give `slot` another spool's filament and colors, or None when the slot can't be edited now or
/// already has them. The filament is the one with the spool's ID in the filament library, else the one a Spoolman spool
/// would get. Every color is saved, since Klipper gives the slot's colors back to the spool.
pub fn filament_lines(s: &State, slot: usize, spool: &Spool) -> Option<String> {
    let (sl, offered) = super::filaments::editable(s, slot)?;
    let by_id = |id: &String| offered.iter().any(|f| f.id == *id);
    let filament = match spool.filament_id.clone().filter(by_id) {
        Some(id) => Some(id),
        None => super::filaments::spool_filament(offered, &sl, spool).and_then(|p| p.filament),
    }?;
    let saved = qbox::colors(s.printer.variable(&format!("color_slot{slot}")));
    let picked = super::filaments::Picked { filament: Some(filament), color: None };
    let mut lines: Vec<String> = super::filaments::save_script(&sl, &picked).into_iter().collect();
    if !spool.colors.is_empty() && spool.colors != saved {
        lines.push(super::filaments::save_colors(slot, &spool.colors));
    }
    (!lines.is_empty()).then(|| lines.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::path::Path;

    fn row(id: u64) -> Value {
        json!({"id": id, "archived": false, "used_weight": 85.4, "filament": {
            "id": id, "name": "PLA Matte", "material": "PLA", "vendor": {"id": id, "name": "QIDI"},
            "color_hex": "F2F2F2", "external_id": "QFA02"}})
    }

    fn page(from: u64) -> Vec<Spool> {
        (from..from + PAGE as u64).filter_map(|id| Spool::of_library(&row(id))).collect()
    }

    #[test]
    fn only_the_pages_near_the_ones_shown_are_held() {
        let mut list = SpoolPages::new("", None, Some(Vec::new()), 1);
        assert_eq!(list.show(0, 0), vec![(0, None)]);
        assert!(list.show(0, 0).is_empty(), "asked once");
        list.take(0, page(100), Some("a".into()));
        assert!(list.show(0, 5).is_empty(), "the next page isn't near yet");
        assert_eq!(list.show(28, 34), vec![(1, Some("a".into()))]);
        list.take(1, page(200), Some("b".into()));
        assert_eq!(list.show(80, 86), vec![(2, Some("b".into()))]);
        list.take(2, page(300), None);
        list.show(140, 149);
        assert_eq!(
            (list.held().count(), list.rows()),
            (PAGE, 150),
            "the pages scrolled away are dropped, not their rows"
        );
        assert!(list.at(0).is_none());
        assert_eq!(list.at(149).map(|s| s.id), Some(349));
        // Scrolled back, they're read again from where they started.
        assert_eq!(list.show(55, 60), vec![(0, None), (1, Some("a".into()))]);
        list.take(1, page(200), Some("b".into()));
        assert_eq!(list.rows(), 150);
        // The first page ends elsewhere now, so what followed it no longer does.
        list.take(0, page(99), Some("c".into()));
        assert_eq!(list.rows(), 51);
        assert_eq!(list.show(45, 50), vec![(1, Some("c".into()))]);
    }

    #[test]
    fn a_spool_in_another_printers_slot_says_where() {
        let mut v = row(9);
        v["loaded_on"] = json!({"id": "a", "name": " Plus 5 ", "slot": 16});
        let shared = Spool::of_library(&v).unwrap();
        let at = shared.loaded_on.as_deref().unwrap();
        assert_eq!((at.name.as_str(), at.slot, shared.id), ("Plus 5", 16, 9));
        assert!(!shared.only_there());
        v["id"] = (-65).into();
        assert!(Spool::of_library(&v).unwrap().only_there());

        // A change to it says nothing of the slot, which stays.
        let mut list = SpoolPages::new("", None, Some(Vec::new()), 1);
        list.show(0, 0);
        list.take(0, vec![shared.clone()], None);
        list.update(&Spool { used_weight: Some(90.0), ..Spool::of_library(&row(9)).unwrap() });
        let now = list.at(0).unwrap();
        assert_eq!((now.used_weight, &now.loaded_on), (Some(90.0), &shared.loaded_on));
    }

    #[test]
    fn a_spool_reads_as_whole_grams_used_or_left() {
        let mut spool = Spool::of_library(&row(17)).unwrap();
        assert_eq!(spool.name, "QIDI PLA Matte");
        assert_eq!(count(&spool, Language::English), "85 g used");
        assert_eq!(count(&spool, Language::Russian), "расход 85 г");
        spool.remaining_weight = Some(987.655);
        assert_eq!(count(&spool, Language::English), "988 g left");
        // Printed past its starting weight.
        spool.remaining_weight = Some(-3.0);
        assert_eq!(count(&spool, Language::French), "0 g restant");
        let mut branded = row(18);
        branded["filament"]["name"] = "QIDI PLA Basic".into();
        assert_eq!(Spool::of_library(&branded).unwrap().name, "QIDI PLA Basic", "the brand once");
    }

    #[test]
    fn a_change_is_done_when_the_slot_has_what_was_asked() {
        let new = Waiting { slot: 1, from: Some(17), give: None, until: None };
        assert!(!new.done(Some(17)) && !new.done(None) && new.done(Some(21)));
        let give = Waiting { give: Spool::of_library(&row(9)), ..new };
        assert!(!give.done(Some(21)) && give.done(Some(9)));
    }

    #[test]
    fn another_spools_filament_is_found_by_its_id_and_keeps_every_color() {
        let (s, _) = crate::fixture::load(Path::new("tests/fixtures/spool-library-choose.json")).unwrap();
        let mut v = row(9);
        // Renamed in the library since.
        v["filament"]["name"] = "Something else".into();
        v["filament"]["multi_color_hexes"] = "112233,445566".into();
        let lines = filament_lines(&s, 2, &Spool::of_library(&v).unwrap()).unwrap();
        assert!(lines.contains("VARIABLE=filament_slot2") && lines.contains("QFA02"), "{lines}");
        assert!(lines.contains("112233") && lines.contains("445566"), "{lines}");
        // Its filament was deleted: one of the same material, as for a Spoolman spool.
        v["filament"]["external_id"] = "QFZ99".into();
        let lines = filament_lines(&s, 2, &Spool::of_library(&v).unwrap()).unwrap();
        assert!(lines.contains("VARIABLE=filament_slot2") && !lines.contains("QFZ99"), "{lines}");
    }

    #[test]
    fn numbers_are_read_only_from_the_place_moonraker_runs() {
        let (mut s, _) = crate::fixture::load(Path::new("tests/fixtures/spool-library-box.json")).unwrap();
        assert_eq!(s.slots().unwrap().spools.get(&1), Some(&17));
        s.printer.merge(&json!({"vo_spool_library": {"place": "spoolman"}}));
        assert!(s.slots().is_none());
        s.place = Place::from_components(&["spoolman".into()]);
        assert_eq!(s.slots().unwrap().spools.get(&1), Some(&17));
        s.printer.merge(&json!({"vo_spool_library": {"place": null}}));
        assert!(s.slots().unwrap().spools.is_empty());
    }
}
