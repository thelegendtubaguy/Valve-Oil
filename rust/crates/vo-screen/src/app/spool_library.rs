//! The app's side of the printer's own spool library (`data::spool_library`): whether Moonraker reaches it, the changes
//! it sends, the pages of spools the list shows, and a slot's change that waits for Klipper.

use super::{App, Req};
use crate::data::commands::{self, Call};
use crate::data::i18n;
use crate::data::spool_library::{self, SpoolPages, Waiting};
use crate::data::spoolman::unwrap_proxy;
use crate::data::state::{Spool, SpoolList};
use crate::screens::qbox::{self, spool};
use crate::ui::toast::Toast;
use serde_json::Value;
use std::collections::BTreeSet;
use std::time::Instant;

/// What a request to the library was for.
#[derive(Clone, Debug, PartialEq)]
pub enum LibraryReq {
    /// Whether Moonraker reaches it.
    Status,
    /// The command that gives a slot a spool.
    Give,
    Delete(u64),
    Materials(u64),
    /// A page of the list, by the list's run.
    Page(u64, usize),
}

/// Moonraker can't reach the library. Its own words for that name Spoolman.
fn unreachable(v: &Value) -> bool {
    v["error"]["status_code"] == 503
}

/// What a page that couldn't be read says under "The spool library isn't available."
fn detail(v: &Value, message: &str) -> String {
    if unreachable(v) {
        String::new()
    } else {
        message.to_string()
    }
}

impl App {
    fn library_ask(&mut self, call: Call, why: LibraryReq) {
        self.request(call.method, call.params, Req::Library(why));
    }

    /// Says why the library refused a change. `v` is its answer.
    fn library_error(&mut self, v: &Value, message: &str) {
        self.note(format_args!("refused: {message}"));
        let own = |text| i18n::text(self.state.language(), text);
        let text = if v["error"]["status_code"] == 404 {
            own("This spool was deleted.")
        } else if self.state.library.up && !unreachable(v) {
            message
        } else {
            own("The spool library isn't available.")
        };
        self.toast(Toast::error(text, Instant::now()));
    }

    /// The slots' spools to read: none while the library doesn't answer.
    pub(super) fn slot_spool_wants(&self) -> BTreeSet<u64> {
        let s = &self.state;
        if !s.connected || (s.own_spools() && !s.library.up) {
            return BTreeSet::new();
        }
        let mut ids: BTreeSet<u64> = s.slots().map(|ss| ss.spools.into_values().collect()).unwrap_or_default();
        if let qbox::Page::Spool(p) = &self.view.qbox.page {
            ids.extend(p.opened);
        }
        ids
    }

    pub(super) fn library_status_ask(&mut self) {
        self.library_ask(commands::spools_status(), LibraryReq::Status);
    }

    /// Moonraker reaches the library, or doesn't.
    pub(super) fn library_connected(&mut self, up: bool) {
        self.dirty = true;
        let library = &mut self.state.library;
        library.up = up;
        library.error = None;
        library.gone.clear();
        if up {
            self.read_slot_spools(true);
            if self.state.library.pages.is_some() {
                self.pages_read();
            }
        } else {
            self.state.slot_spools.clear();
            self.slot_spool_ids.clear();
            if let Some(pages) = &mut self.state.library.pages {
                pages.failed = Some(String::new());
            }
        }
    }

    /// The connection to Moonraker went, and every answer with it.
    pub(super) fn library_lost(&mut self) {
        self.library_connected(false);
        self.state.library.waiting = None;
        self.weight_answered(false);
    }

    /// A slot's spool couldn't be read.
    pub(super) fn library_spool_refused(&mut self, id: u64, v: &Value, message: &str) {
        if v["error"]["status_code"] == 404 {
            self.state.library.gone.insert(id);
            self.state.library.error = None;
            self.opened_deleted(id);
        } else {
            self.state.library.error = Some(detail(v, message));
        }
    }

    /// The library added, changed, or deleted a spool.
    pub(super) fn library_changed(&mut self, event: &Value) {
        let payload = &event["payload"];
        if event["type"] == "deleted" {
            if let Some(id) = payload["id"].as_u64() {
                self.opened_deleted(id);
                self.library_forget(id);
            }
        } else if let Some(spool) = Spool::of_library(payload) {
            self.spool_read(spool);
        }
    }

    /// The spool opened on the Spools tab was deleted: its page goes back to the list, and says so unless the delete was
    /// this screen's.
    pub(super) fn opened_deleted(&mut self, id: u64) {
        let qbox::Page::Spool(p) = &mut self.view.qbox.page else { return };
        if p.opened != Some(id) {
            return;
        }
        p.close_opened();
        self.dirty = true;
        if !self.pending.values().any(|r| matches!(r, Req::Library(LibraryReq::Delete(d)) if *d == id)) {
            let text = i18n::text(self.state.language(), "This spool was deleted.");
            self.toast(Toast::error(text, Instant::now()));
        }
    }

    /// Spoolman added, changed, or deleted a spool. One shown in no slot or list isn't kept.
    pub(super) fn server_changed(&mut self, event: &Value) {
        let payload = &event["payload"];
        if event["type"] == "deleted" {
            let Some(id) = payload["id"].as_u64() else { return };
            self.opened_deleted(id);
            self.dirty |= self.state.slot_spools.remove(&id).is_some();
            if let SpoolList::Loaded(list) = &mut self.state.spool_list {
                list.remove(id);
                self.dirty = true;
            }
        } else if let Some(spool) = Spool::parse(payload) {
            let listed = matches!(self.state.spool_list, SpoolList::Loaded(_));
            let active = self.state.spool.as_ref().is_some_and(|a| a.id == spool.id);
            if listed || active || self.slot_spool_ids.contains(&spool.id) {
                self.spool_read(spool);
            }
        }
    }

    fn library_forget(&mut self, id: u64) {
        if self.state.slot_spools.remove(&id).is_some() {
            self.state.library.gone.insert(id);
        }
        if let Some(pages) = &mut self.state.library.pages {
            pages.remove(id);
        }
        self.dirty = true;
    }

    /// Reads the spools from the newest, for the page's search and material.
    pub(super) fn pages_read(&mut self) {
        let qbox::Page::Spool(p) = &self.view.qbox.page else { return };
        self.library_run += 1;
        let run = self.library_run;
        let materials = self.state.library.pages.take().and_then(|e| e.materials);
        self.state.library.pages = Some(SpoolPages::new(&p.search, p.material.as_deref(), materials, run));
        let call = commands::spool_materials(p.slot.is_none());
        self.library_ask(call, LibraryReq::Materials(run));
        self.dirty = true;
    }

    /// Reads the pages of the list that show, and drops the ones scrolled away.
    pub(super) fn pages_fetch(&mut self) {
        let qbox::Page::Spool(p) = &self.view.qbox.page else { return };
        if self.state.library.pages.is_none() {
            return;
        }
        let (first, last) = spool::visible_rows(&self.state, p);
        let Some(pages) = &mut self.state.library.pages else { return };
        let run = pages.run;
        // Another printer's spool can't be put in a slot here from the list.
        let there = p.slot.is_none();
        let page = |pages: &SpoolPages, before: Option<String>| {
            commands::spools_page(before.as_deref(), &pages.search, pages.material.as_deref(), there)
        };
        let calls: Vec<(usize, Call)> =
            pages.show(first, last).into_iter().map(|(i, before)| (i, page(pages, before))).collect();
        for (i, call) in calls {
            self.library_ask(call, LibraryReq::Page(run, i));
        }
    }

    /// The list was left: its spools go.
    pub(super) fn pages_left(&mut self) {
        // An opened spool's list stays under it.
        let showing = qbox::shows(self.view.tab)
            && matches!(&self.view.qbox.page, qbox::Page::Spool(p) if p.own.is_some() && (p.lists() || p.slot.is_none()));
        if !showing {
            self.state.library.pages = None;
        }
    }

    pub(super) fn give_spool(&mut self, slot: usize, give: Option<Spool>) {
        let from = self.state.slots().and_then(|ss| ss.spools.get(&slot).copied());
        let call = match &give {
            Some(spool) => commands::slot_spool(slot, Some(spool.id), None),
            None => commands::new_spool(slot),
        };
        self.state.library.waiting = Some(Waiting { slot, from, give, until: None });
        self.library_ask(call, LibraryReq::Give);
    }

    pub(super) fn delete_spool(&mut self, id: u64) {
        self.library_ask(commands::delete_spool(id), LibraryReq::Delete(id));
    }

    /// Klipper's status came: a slot that has the spool asked for takes its filament too. Sent before, Klipper would
    /// put that filament on the spool the slot had.
    pub(super) fn library_status(&mut self) {
        let Some(waiting) = &self.state.library.waiting else { return };
        let now = self.state.slots().and_then(|ss| ss.spools.get(&waiting.slot).copied());
        if !waiting.done(now) {
            return;
        }
        let Some(Waiting { slot, give, .. }) = self.state.library.waiting.take() else { return };
        self.dirty = true;
        let lines = give.and_then(|spool| spool_library::filament_lines(&self.state, slot, &spool));
        if let Some(lines) = lines {
            self.send(Call::gcode(lines));
        }
    }

    pub(super) fn library_due(&self) -> Option<Instant> {
        self.state.library.waiting.as_ref()?.until
    }

    /// Gives up on a change Klipper hasn't reported in time.
    pub(super) fn library_waits(&mut self, now: Instant) {
        if self.library_due().is_some_and(|at| now >= at) {
            self.state.library.waiting = None;
            let text = i18n::text(self.state.language(), "The spool library didn't answer. Try again.");
            self.toast(Toast::error(text, now));
        }
    }

    /// The keypad's weight was saved, which closes it, or refused, which keeps the entry.
    pub(super) fn weight_answered(&mut self, saved: bool) {
        let qbox::Page::Spool(p) = &mut self.view.qbox.page else { return };
        let Some(own) = p.own.as_mut().filter(|own| own.saving) else { return };
        own.saving = false;
        if saved {
            p.weight = None;
        }
    }

    pub(super) fn weight_refused(&mut self, v: &Value, message: &str) {
        self.weight_answered(false);
        self.library_error(v, message);
    }

    pub(super) fn library_reply(&mut self, why: LibraryReq, v: &Value) {
        let answer = match why {
            LibraryReq::Status => return self.library_connected(v["spoolman_connected"] == true),
            LibraryReq::Give => {
                if let Some(waiting) = &mut self.state.library.waiting {
                    waiting.until = Some(Instant::now() + spool_library::ANSWER_WITHIN);
                }
                return;
            }
            _ => match unwrap_proxy(v) {
                Ok(answer) => answer,
                Err(message) => return self.library_refused(why, v, &message),
            },
        };
        match why {
            LibraryReq::Delete(id) => {
                self.library_forget(id);
                match &mut self.view.qbox.page {
                    qbox::Page::Spool(p) if p.opened == Some(id) => p.close_opened(),
                    qbox::Page::Spool(p) if p.own.is_some() && !p.lists() && p.slot.is_some() => {
                        self.view.qbox.page = qbox::Page::Slots;
                    }
                    _ => {}
                }
            }
            LibraryReq::Materials(run) => {
                let all = answer.as_array().into_iter().flatten().filter_map(|m| m.as_str().map(String::from));
                let all = all.collect();
                if let Some(pages) = self.state.library.pages.as_mut().filter(|e| e.run == run) {
                    pages.materials = Some(all);
                }
            }
            LibraryReq::Page(run, index) => {
                // A slot isn't offered the spool it has.
                let qbox::Page::Spool(p) = &self.view.qbox.page else { return };
                let own = p.slot.and_then(|_| p.current(&self.state));
                if let Some(pages) = self.state.library.pages.as_mut().filter(|e| e.run == run) {
                    let spools = answer["spools"].as_array().into_iter().flatten().filter_map(Spool::of_library);
                    let spools = spools.filter(|spool| Some(spool.id) != own);
                    pages.take(index, spools.collect(), answer["next"].as_str().map(String::from));
                }
            }
            LibraryReq::Status | LibraryReq::Give => {}
        }
    }

    pub(super) fn library_refused(&mut self, why: LibraryReq, v: &Value, message: &str) {
        match why {
            // Asked again when Moonraker says it reaches the library.
            LibraryReq::Status => {}
            LibraryReq::Give => {
                self.state.library.waiting = None;
                self.toast(Toast::error(message, Instant::now()));
            }
            LibraryReq::Delete(_) => self.library_error(v, message),
            // The list goes without its filter, and search still finds a material.
            LibraryReq::Materials(run) => {
                if let Some(pages) = self.state.library.pages.as_mut().filter(|e| e.run == run) {
                    pages.materials.get_or_insert_default();
                    self.dirty = true;
                }
            }
            LibraryReq::Page(run, _) => {
                if let Some(pages) = self.state.library.pages.as_mut().filter(|e| e.run == run) {
                    pages.failed = Some(detail(v, message));
                    self.dirty = true;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::{asked, spool_app};
    use super::*;
    use crate::data::spoolman::SortOrder;
    use crate::screens::qbox::spool::{SpoolAct, Weight};
    use crate::screens::qbox::{BoxAction, Page};
    use crate::screens::{Action, Tab};
    use crate::ui::keypad::Key;
    use serde_json::json;
    use std::time::Duration;

    fn library_app(fixture: &str) -> App {
        let mut app = spool_app(fixture);
        app.slot_spool_ids = app.slot_spool_wants();
        app.pending.clear();
        app
    }

    fn row(id: u64) -> Value {
        json!({"id": id, "used_weight": 5.0, "filament": {"id": id, "name": "PLA Matte", "material": "PLA",
               "vendor": {"id": id, "name": "QIDI"}, "color_hex": "F2F2F2", "external_id": "QFA02"}})
    }

    fn page(from: u64, next: Option<&str>) -> Value {
        let rows: Vec<Value> = (from..from + 50).map(row).collect();
        json!({"response": {"spools": rows, "next": next}, "error": null})
    }

    fn refusal(code: u64, message: &str) -> Value {
        json!({"response": null, "error": {"status_code": code, "message": message}})
    }

    fn slots(app: &mut App, spools: Value) {
        app.notify("notify_status_update", json!([{"vo_spool_library": {"spools": spools}}]));
    }

    fn toast(app: &App) -> &str {
        app.view.toast.as_ref().map_or("", |t| t.text.as_str())
    }

    fn spool(app: &mut App, act: SpoolAct) {
        app.act(act.into());
    }

    fn pages(app: &App) -> Vec<(u64, usize)> {
        app.pending
            .values()
            .filter_map(|r| match r {
                Req::Library(LibraryReq::Page(run, i)) => Some((*run, *i)),
                _ => None,
            })
            .collect()
    }

    #[test]
    fn only_the_slots_spools_are_read_once_the_library_answers() {
        let mut app = library_app("spool-library-box.json");
        app.library_lost();
        app.reply(Req::Info, json!({"klippy_state": "ready", "components": ["vo_spool_library"]}));
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(_))), 0, "not before Moonraker reaches it");
        assert_eq!(asked(&app, |r| matches!(r, Req::SpoolId | Req::SpoolList | Req::SpoolmanSettings)), 0);
        app.reply(Req::Library(LibraryReq::Status), json!({"spoolman_connected": true}));
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(17 | 12))), 2);
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(_))), 2);
        app.reply(Req::SlotSpool(17), json!({"response": row(17), "error": null}));
        // A change to a slot's spool shows, and one to any other isn't kept.
        let mut changed = row(17);
        changed["used_weight"] = 6.0.into();
        for payload in [changed, row(40)] {
            let event = json!([{"type": "updated", "resource": "spool", "payload": payload}]);
            app.notify("notify_vo_spool_library_changed", event);
        }
        assert_eq!(app.state.slot_spools[&17].used_weight, Some(6.0));
        assert!(!app.state.slot_spools.contains_key(&40));
        // Stopped, then back.
        app.notify("notify_spoolman_status_changed", json!([{"spoolman_connected": false}]));
        assert!(!app.state.library.up && app.state.slot_spools.is_empty());
        app.loading.clear();
        app.pending.clear();
        app.notify("notify_spoolman_status_changed", json!([{"spoolman_connected": true}]));
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(_))), 2);
        assert!(app.view.toast.is_none(), "it says nothing by itself");
    }

    #[test]
    fn spools_are_read_a_page_at_a_time_and_dropped() {
        let mut app = library_app("spool-library-spool.json");
        spool(&mut app, SpoolAct::ChooseAnother);
        app.draw(Instant::now());
        app.draw(Instant::now());
        let run = app.library_run;
        assert_eq!(pages(&app), vec![(run, 0)]);
        app.reply(Req::Library(LibraryReq::Materials(run)), json!({"response": ["PETG", "PLA"], "error": null}));
        app.reply(Req::Library(LibraryReq::Page(run, 0)), page(100, Some("a")));
        app.pending.clear();
        let scroll = |app: &mut App, y: f32| {
            let Page::Spool(p) = &mut app.view.qbox.page else { panic!("no spool page") };
            p.list_y = y;
            app.draw(Instant::now());
        };
        scroll(&mut app, 0.0);
        assert!(pages(&app).is_empty(), "the next page waits until it's near");
        scroll(&mut app, 45.0 * 70.0);
        assert_eq!(pages(&app), vec![(run, 1)]);
        app.reply(Req::Library(LibraryReq::Page(run, 1)), page(200, None));
        scroll(&mut app, 95.0 * 70.0);
        let held = app.state.library.pages.as_ref().unwrap();
        assert!(held.find(100).is_none() && held.find(249).is_some(), "the first page was let go");

        // Another material is another list, and an answer for the last one is dropped.
        app.pending.clear();
        spool(&mut app, SpoolAct::Material(Some("PETG".into())));
        app.reply(Req::Library(LibraryReq::Page(run, 0)), page(100, None));
        app.draw(Instant::now());
        assert!(app.state.library.pages.as_ref().unwrap().is_empty());
        assert_eq!(pages(&app), vec![(run + 1, 0)]);

        app.act(BoxAction::Back.into());
        assert!(app.state.library.pages.is_none(), "nothing is kept once the list is left");
        app.reply(Req::Library(LibraryReq::Page(run + 1, 0)), page(100, None));
        assert!(app.state.library.pages.is_none());
    }

    #[test]
    fn a_page_that_cant_be_read_says_why_and_is_asked_again() {
        let mut app = library_app("spool-library-spool.json");
        spool(&mut app, SpoolAct::ChooseAnother);
        app.draw(Instant::now());
        let run = app.library_run;
        app.reply(Req::Library(LibraryReq::Page(run, 0)), refusal(500, "disk I/O error"));
        assert_eq!(app.state.library.pages.as_ref().unwrap().failed.as_deref(), Some("disk I/O error"));
        app.reply(Req::Library(LibraryReq::Page(run, 0)), refusal(503, "Spoolman server not available"));
        assert_eq!(app.state.library.pages.as_ref().unwrap().failed.as_deref(), Some(""), "it isn't Spoolman");
        app.pending.clear();
        spool(&mut app, SpoolAct::Refresh);
        app.draw(Instant::now());
        assert_eq!(pages(&app), vec![(run + 1, 0)]);
    }

    #[test]
    fn a_given_spool_brings_its_filament_only_once_the_slot_has_it() {
        let mut app = library_app("spool-library-choose.json");
        let Page::Spool(p) = &mut app.view.qbox.page else { panic!("no spool page") };
        p.slot = Some(2);
        spool(&mut app, SpoolAct::Choose(Some(9)));
        assert_eq!(asked(&app, |r| matches!(r, Req::Library(LibraryReq::Give))), 1);
        app.reply(Req::Library(LibraryReq::Give), json!("ok"));
        let lines = |app: &App| asked(app, |r| matches!(r, Req::Action));
        slots(&mut app, json!({"slot1": 17, "slot2": null}));
        assert_eq!(lines(&app), 0, "the slot doesn't have it yet");
        slots(&mut app, json!({"slot1": 17, "slot2": 9}));
        assert_eq!(lines(&app), 1);
        assert!(app.state.library.waiting.is_none());
        assert!(app.view.toast.is_none());
    }

    #[test]
    fn a_change_klipper_never_reports_fails_ten_seconds_after_it_ran() {
        let mut app = library_app("spool-library-spool.json");
        spool(&mut app, SpoolAct::New);
        // Klipper can be a while getting to it.
        app.library_waits(Instant::now() + Duration::from_secs(60));
        assert!(app.state.library.waiting.is_some());
        app.reply(Req::Library(LibraryReq::Give), json!("ok"));
        app.library_waits(Instant::now() + Duration::from_secs(9));
        assert!(app.state.library.waiting.is_some());
        app.library_waits(Instant::now() + Duration::from_secs(11));
        assert!(app.state.library.waiting.is_none());
        assert_eq!(toast(&app), "The spool library didn't answer. Try again.");
    }

    #[test]
    fn a_refused_weight_keeps_the_entry_and_a_saved_one_closes_the_keypad() {
        let mut app = library_app("spool-library-spool.json");
        let entry = |app: &App| match &app.view.qbox.page {
            Page::Spool(p) => p.weight.clone().map(|(kind, entry, _)| (kind, entry)),
            _ => None,
        };
        spool(&mut app, SpoolAct::WeighStart(17));
        for key in [Key::Digit(7), Key::Digit(5), Key::Digit(0), Key::Set] {
            spool(&mut app, SpoolAct::WeighKey(key));
        }
        assert_eq!(asked(&app, |r| matches!(r, Req::SpoolWeight)), 1);
        app.reply(Req::SpoolWeight, refusal(400, "initial_weight is too large"));
        assert_eq!(entry(&app), Some((Weight::Initial(17), "750".into())));
        assert_eq!(toast(&app), "initial_weight is too large");
        app.reply(Req::SpoolWeight, refusal(503, "Spoolman server not available"));
        assert_eq!(toast(&app), "The spool library isn't available.");
        app.reply(Req::SpoolWeight, refusal(404, "No spool with ID 17 found."));
        assert_eq!(toast(&app), "This spool was deleted.");
        spool(&mut app, SpoolAct::WeighKey(Key::Set));
        let mut saved = row(17);
        saved["initial_weight"] = 750.0.into();
        saved["remaining_weight"] = 745.0.into();
        app.reply(Req::SpoolWeight, json!({"response": saved, "error": null}));
        assert_eq!(entry(&app), None);
        assert_eq!(app.state.slot_spools[&17].remaining_weight, Some(745.0));
    }

    #[test]
    fn a_deleted_spool_leaves_its_slot_uncounted() {
        let mut app = library_app("spool-library-spool.json");
        spool(&mut app, SpoolAct::Delete(17));
        spool(&mut app, SpoolAct::DeleteAnswer(true));
        assert_eq!(asked(&app, |r| matches!(r, Req::Library(LibraryReq::Delete(17)))), 1);
        app.reply(Req::Library(LibraryReq::Delete(17)), refusal(500, "disk I/O error"));
        assert_eq!(toast(&app), "disk I/O error");
        assert!(app.state.slot_spools.contains_key(&17));
        app.reply(Req::Library(LibraryReq::Delete(17)), json!({"response": null, "error": null}));
        assert!(!app.state.slot_spools.contains_key(&17));
        assert_eq!(app.view.qbox.page, Page::Slots);
    }

    #[test]
    fn a_page_closes_when_spools_are_kept_elsewhere() {
        let mut app = library_app("spool-library-spool.json");
        app.reply(Req::Info, json!({"klippy_state": "ready", "components": ["spoolman"]}));
        assert_eq!(app.view.qbox.page, Page::Slots);
        assert_eq!(app.state.spool_sort, SortOrder::default());
        assert_eq!(app.state.spool_list, SpoolList::Closed);
    }

    fn on_rail(app: &mut App) -> bool {
        app.draw(Instant::now());
        app.hits.iter().any(|(_, a)| *a == Action::Tab(Tab::Spools))
    }

    fn opened(app: &App) -> Option<u64> {
        match &app.view.qbox.page {
            Page::Spool(p) => p.opened,
            _ => None,
        }
    }

    #[test]
    fn the_spools_tab_is_there_only_while_spools_are_kept() {
        let info = |on: bool| json!({"klippy_state": "ready", "components": if on { vec!["vo_spool_library"] } else { vec![] }});
        let mut app = library_app("spool-library-box.json");
        assert!(on_rail(&mut app));
        app.act(Action::Tab(Tab::Spools));
        app.draw(Instant::now());
        assert_eq!(pages(&app), vec![(app.library_run, 0)]);
        app.reply(Req::Library(LibraryReq::Page(app.library_run, 0)), page(0, None));
        assert!(app.state.library.pages.as_ref().unwrap().find(17).is_some(), "with those in a slot");
        spool(&mut app, SpoolAct::Open(9));
        // Turned off while it's open, also under an opened spool.
        app.reply(Req::Info, info(false));
        assert!(!on_rail(&mut app));
        assert_eq!((app.view.tab, &app.view.qbox.page), (Tab::Home, &Page::Slots));
        assert!(app.state.library.pages.is_none());
        app.reply(Req::Info, info(true));
        assert!(on_rail(&mut app));
        // Another tab starts its own page afresh.
        app.act(Action::Tab(Tab::Spools));
        app.act(Action::Tab(Tab::Box));
        assert_eq!(app.view.qbox.page, Page::Slots);
        assert!(app.state.library.pages.is_none());
    }

    #[test]
    fn the_spools_tab_lists_a_spoolman_servers_spools_and_follows_them() {
        let list = |app: &App| app.state.spool_list.spools().iter().map(|sp| sp.id).collect::<Vec<_>>();
        let event = |kind: &str, payload: Value| json!([{"type": kind, "resource": "spool", "payload": payload}]);
        let mut app = library_app("spoolman-box.json");
        assert!(on_rail(&mut app));
        app.act(Action::Tab(Tab::Spools));
        assert_eq!(asked(&app, |r| matches!(r, Req::SpoolList)), 1);
        assert_eq!(asked(&app, |r| matches!(r, Req::Library(_))), 0, "nothing of the printer's library");
        app.reply(Req::SpoolList, json!({"response": [row(3), row(9)], "error": null}));
        assert_eq!(list(&app), [3, 9]);

        // A tap opens a spool, and gives no slot one.
        app.draw(Instant::now());
        let acts: Vec<Action> = app.hits.iter().map(|(_, a)| a.clone()).collect();
        assert!(acts.contains(&SpoolAct::Open(9).into()));
        assert!(!acts.iter().any(|a| matches!(a, Action::Box(BoxAction::Spool(SpoolAct::Choose(_))))));
        app.act(SpoolAct::Open(9).into());
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(9))), 1);

        // Spoolman's changes show, and a deleted spool's page goes back to the list.
        let mut changed = row(9);
        changed["used_weight"] = 6.0.into();
        app.notify("notify_vo_spool_library_changed", event("updated", changed));
        app.notify("notify_vo_spool_library_changed", event("added", row(40)));
        assert_eq!((list(&app), app.state.spool_list.spools()[1].used_weight), (vec![3, 9, 40], Some(6.0)));
        app.notify("notify_vo_spool_library_changed", event("deleted", json!({"id": 9})));
        assert_eq!((opened(&app), toast(&app), list(&app)), (None, "This spool was deleted.", vec![3, 40]));

        // Deleted while Spoolman was away: it's read again and isn't there.
        app.act(SpoolAct::Open(40).into());
        app.pending.clear();
        app.loading.clear();
        app.notify("notify_spoolman_status_changed", json!([{"spoolman_connected": true}]));
        assert_eq!(asked(&app, |r| matches!(r, Req::SpoolList | Req::SlotSpool(40))), 2);
        app.reply(Req::SlotSpool(40), refusal(404, "No spool with ID 40 found."));
        assert_eq!(opened(&app), None);

        // The list goes when the tab is left, and the tab when spools are kept elsewhere.
        app.act(Action::Tab(Tab::Home));
        assert_eq!((&app.state.spool_list, &app.view.qbox.page), (&SpoolList::Closed, &Page::Slots));
        app.notify("notify_vo_spool_library_changed", event("updated", row(50)));
        assert!(!app.state.slot_spools.contains_key(&50));
        app.act(Action::Tab(Tab::Spools));
        app.reply(Req::Info, json!({"klippy_state": "ready", "components": ["vo_spool_library"]}));
        assert_eq!((app.view.tab, &app.view.qbox.page), (Tab::Home, &Page::Slots));
    }

    #[test]
    fn an_opened_spool_deleted_elsewhere_goes_back_to_the_list_and_says_so() {
        let deleted = |id: u64| json!([{"type": "deleted", "resource": "spool", "payload": {"id": id}}]);
        let mut app = library_app("spools.json");
        spool(&mut app, SpoolAct::Open(9));
        spool(&mut app, SpoolAct::WeighStart(9));
        app.notify("notify_vo_spool_library_changed", deleted(8));
        assert_eq!((opened(&app), toast(&app)), (Some(9), ""), "another spool's");
        app.notify("notify_vo_spool_library_changed", deleted(9));
        assert_eq!((opened(&app), toast(&app)), (None, "This spool was deleted."));
        let Page::Spool(p) = &app.view.qbox.page else { panic!("the list went too") };
        assert!(p.lists() && p.weight.is_none());
        assert!(app.state.library.pages.as_ref().unwrap().find(9).is_none());

        // This screen's own delete says nothing, whichever comes first.
        app.view.toast = None;
        spool(&mut app, SpoolAct::Open(12));
        spool(&mut app, SpoolAct::Delete(12));
        spool(&mut app, SpoolAct::DeleteAnswer(true));
        app.notify("notify_vo_spool_library_changed", deleted(12));
        app.pending.clear();
        app.reply(Req::Library(LibraryReq::Delete(12)), json!({"response": null, "error": null}));
        assert_eq!((opened(&app), toast(&app)), (None, ""));

        // Deleted while the connection was down: the spool is read again and isn't there.
        spool(&mut app, SpoolAct::Open(6));
        app.reply(Req::SlotSpool(6), refusal(404, "No spool with ID 6 found."));
        assert_eq!((opened(&app), toast(&app)), (None, "This spool was deleted."));
    }

    #[test]
    fn the_spools_tab_reads_again_after_moonraker_or_the_library_was_away() {
        let mut app = library_app("spools.json");
        spool(&mut app, SpoolAct::Open(9));
        app.library_lost();
        app.draw(Instant::now());
        assert_eq!(opened(&app), Some(9));
        assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::Box(BoxAction::Spool(SpoolAct::Delete(_))))));
        app.pending.clear();
        app.loading.clear();
        app.reply(Req::Library(LibraryReq::Status), json!({"spoolman_connected": true}));
        assert_eq!(asked(&app, |r| matches!(r, Req::SlotSpool(9))), 1);
        app.reply(Req::SlotSpool(9), json!({"response": row(9), "error": null}));
        app.act(BoxAction::Back.into());
        app.draw(Instant::now());
        assert_eq!(pages(&app), vec![(app.library_run, 0)]);
        app.reply(Req::Library(LibraryReq::Page(app.library_run, 0)), page(0, None));
        assert!(app.state.library.pages.as_ref().is_some_and(|p| p.failed.is_none() && p.find(9).is_some()));
    }
}
