//! The app's side of the queue's page (`screens::queue`): each change sent to Klipper once its taps have stopped, and
//! the page closed once its print leaves the queue, whoever took it out.

use super::{App, Req};
use crate::data::commands::Call;
use crate::data::files::file_tools;
use crate::data::print_queue::{self, Choices, Queued, LAST, MAX_COPIES};
use crate::data::qbox::{self, EXTERNAL_SLOT};
use crate::screens::files::{FilesAction, FilesTab};
use crate::screens::print_setup::{self, Setup};
use crate::screens::queue::{self, Item, QueueAct, Tapped};
use crate::screens::{Action, Tab};
use crate::ui::toast::Toast;
use std::time::Instant;

impl App {
    pub(super) fn queue_act(&mut self, act: QueueAct) {
        let now = Instant::now();
        match act {
            QueueAct::StopTake | QueueAct::CloseTake => self.take_act(&act),
            QueueAct::Show => self.show_queue(),
            QueueAct::Choose(id) if id == LAST => {
                let from = self.view.tab;
                let last = print_queue::queue(&self.state.printer).and_then(|q| q.last);
                if let Some(last) = last {
                    self.leave_print_pages();
                    self.open_setup(&last.file, last.plate, from);
                }
            }
            QueueAct::Choose(id) => {
                let from = self.view.tab;
                self.show_queue();
                self.view.queue.item = Some(Item::new(&id, from));
            }
            QueueAct::Open(id) => self.view.queue.item = Some(Item::new(&id, Tab::Files)),
            QueueAct::Back => self.close_queued(now),
            QueueAct::Place(earlier) => self.queued_place(earlier, now),
            QueueAct::Copies(more) => self.queued_copies(more, now),
            QueueAct::Slot(tool, slot) => self.queued_source(Some((tool, slot)), now),
            QueueAct::External => self.queued_source(None, now),
            QueueAct::Remove => {
                let Some(item) = self.view.queue.item.as_mut().filter(|item| !item.removing) else { return };
                item.forget();
                item.removing = true;
                let id = item.id.clone();
                self.queue_change(id.clone(), print_queue::remove(&id));
            }
            QueueAct::PrintHere(printer, id) => self.print_here(&printer, &id),
            QueueAct::TakeBack(take) => {
                if self.view.queue.returning.as_ref() != Some(&take) {
                    self.view.queue.returning = Some(take.clone());
                    self.queue_change(take.clone(), print_queue::take_back(&take));
                }
            }
        }
    }

    fn show_queue(&mut self) {
        self.act(Action::Tab(Tab::Files));
        self.files_act(FilesAction::Tab(FilesTab::Queue));
    }

    /// Sends what was tapped at once, before the page is left.
    pub(super) fn queue_flush(&mut self, now: Instant) {
        if let Some(item) = self.view.queue.item.as_mut() {
            item.send_now(now);
            self.queue_send(now);
        }
    }

    /// Leaves the page.
    fn close_queued(&mut self, now: Instant) {
        self.queue_flush(now);
        let from = self.view.queue.item.take().map_or(Tab::Files, |item| item.from);
        self.view.tab = from;
        if from != Tab::Files {
            self.files_drop();
        }
        self.dirty = true;
    }

    fn queued_place(&mut self, earlier: bool, now: Instant) {
        let Some(shown) = queue::shown(&self.state, &self.view) else { return };
        let place = if earlier { shown.place.checked_sub(1) } else { Some(shown.place + 1) };
        let (Some(place), Some(item)) = (place.filter(|p| *p < shown.count), self.view.queue.item.as_mut()) else {
            return;
        };
        item.place = Tapped::again(item.place.take(), place, now);
    }

    fn queued_copies(&mut self, more: bool, now: Instant) {
        let Some(shown) = queue::shown(&self.state, &self.view) else { return };
        let copies = if more { shown.entry.copies + 1 } else { shown.entry.copies.saturating_sub(1) };
        if let Some(item) = self.view.queue.item.as_mut().filter(|_| (1..=MAX_COPIES).contains(&copies)) {
            item.copies = Tapped::again(item.copies.take(), copies, now);
        }
    }

    /// A tool's Box slot, or None for the external spool, which every tool prints from. The other tools keep theirs, as
    /// in the print options, but what is chosen stays when it's touched again.
    fn queued_source(&mut self, slot: Option<(u32, usize)>, now: Instant) {
        let Some(shown) = queue::shown(&self.state, &self.view) else { return };
        let Some((tools, named)) = self.state.queue_meta(&shown.entry.key()).map(file_tools) else { return };
        let slots = qbox::derive(&self.state.printer).slots;
        let mut setup = Setup { mapping: queue::chosen(&shown.entry), ..Setup::default() };
        match slot {
            Some((tool, slot)) if setup.mapping.get(&tool) != Some(&slot) => {
                print_setup::choose_slot(&mut setup, &tools, &slots, tool, slot)
            }
            None if tools.iter().any(|t| setup.mapping.get(&t.tool) != Some(&EXTERNAL_SLOT)) => {
                setup.mapping = tools.iter().map(|t| (t.tool, EXTERNAL_SLOT)).collect()
            }
            _ => return,
        }
        let chosen = print_setup::queue_slots(&tools, named, &setup.mapping);
        if let Some(item) = self.view.queue.item.as_mut() {
            item.slots = Tapped::again(item.slots.take(), chosen, now);
        }
    }

    fn queue_change(&mut self, id: String, call: Call) {
        self.request(call.method, call.params, Req::Queue(id));
    }

    /// The page's entry as Klipper has it, and its place.
    fn queued_now(&self) -> Option<(usize, Queued)> {
        let id = &self.view.queue.item.as_ref()?.id;
        let entries = print_queue::queue(&self.state.printer)?.entries;
        entries.iter().enumerate().find(|(_, e)| e.id == *id).map(|(place, e)| (place, e.clone()))
    }

    /// When a change waiting for its taps to stop is sent.
    pub(super) fn queue_due(&self) -> Option<Instant> {
        self.view.queue.item.as_ref()?.due()
    }

    /// The changes whose taps have stopped. One that ends where it began isn't among them.
    fn queue_calls(&mut self, now: Instant) -> Vec<Call> {
        let Some((at, entry)) = self.queued_now() else { return Vec::new() };
        let Some(item) = self.view.queue.item.as_mut() else { return Vec::new() };
        let id = item.id.clone();
        let mut calls = Vec::new();
        if let Some(copies) = item.copies.as_mut().and_then(|t| t.take_due(now)).filter(|n| *n != entry.copies) {
            calls.push(print_queue::copies(&id, copies));
        }
        if let Some(place) = item.place.as_mut().and_then(|t| t.take_due(now)).filter(|p| *p != at) {
            calls.push(print_queue::move_to(&id, place));
        }
        if let Some(slots) = item.slots.as_mut().and_then(|t| t.take_due(now)) {
            // The bed mesh and the polar cooler stay as the print was queued.
            let choices = Choices { slots, mesh: entry.mesh.clone(), polar_cooler: entry.polar_cooler };
            calls.push(print_queue::edit(&id, choices));
        }
        calls
    }

    fn queue_send(&mut self, now: Instant) {
        let Some(id) = self.view.queue.item.as_ref().map(|item| item.id.clone()) else { return };
        for call in self.queue_calls(now) {
            self.dirty = true;
            self.queue_change(id.clone(), call);
        }
    }

    /// Follows the page's print: sends what was tapped, lets go of what Klipper now reports, and closes the page once
    /// the print has left the queue.
    pub(super) fn queue_tick(&mut self, now: Instant) {
        if self.view.queue.item.is_none() {
            return;
        }
        let printer = &self.state.printer;
        // While Klipper is away or restarts, what it last said stands.
        if !self.state.connected || !printer.ready() || printer.unanswered {
            return;
        }
        let Some((at, entry)) = self.queued_now() else {
            return self.close_queued(now);
        };
        self.queue_send(now);
        let Some(item) = self.view.queue.item.as_mut() else { return };
        let before = (item.copies.is_some(), item.place.is_some(), item.slots.is_some());
        item.copies.take_if(|t| t.over(t.value == entry.copies, now));
        item.place.take_if(|t| t.over(t.value == at, now));
        // Until Klipper has the new slots' filaments too, its answer still names the ones before.
        let taken = |slots: &std::collections::BTreeMap<u32, Option<usize>>| {
            *slots == entry.slots
                && entry.problem.is_none()
                && entry.missing.iter().all(|tool| slots.get(tool) == Some(&None))
        };
        item.slots.take_if(|t| t.over(taken(&t.value), now));
        self.dirty |= before != (item.copies.is_some(), item.place.is_some(), item.slots.is_some());
    }

    /// Klipper refused a change, in its own words. The page shows the queue as it is again.
    pub(super) fn queue_refused(&mut self, id: &str, message: &str) {
        if let Some(item) = self.view.queue.item.as_mut().filter(|item| item.id == id) {
            item.forget();
        }
        self.view.queue.returning.take_if(|take| take == id);
        self.toast(Toast::error(message, Instant::now()));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::app::Event;
    use crate::data::moonraker::{Incoming, Moonraker};
    use crate::screens::print_flow::{SETTLE_TAPS, SHOW_SENT};
    use crate::ui::frame::MemoryPanel;
    use serde_json::{json, Value};
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;

    fn app(fixture: &str) -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-queue-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(&Path::new("tests/fixtures").join(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    fn tap(app: &mut App, act: QueueAct) {
        app.act(Action::Queue(act));
    }

    /// The changes waiting for Klipper's answer: their request IDs.
    fn sent(app: &App) -> Vec<u64> {
        app.pending.iter().filter(|(_, r)| matches!(r, Req::Queue(_))).map(|(id, _)| *id).collect()
    }

    /// Klipper's entries, changed by `change`.
    fn report(app: &mut App, change: impl FnOnce(&mut Vec<Value>)) {
        let mut entries = app.state.printer.get("vo_print_queue", "entries").as_array().unwrap().clone();
        change(&mut entries);
        app.state.printer.merge(&json!({"vo_print_queue": {"entries": entries}}));
    }

    fn copies(app: &App) -> u32 {
        queue::shown(&app.state, &app.view).unwrap().entry.copies
    }

    #[test]
    fn a_run_of_taps_on_copies_sends_the_last_number_once() {
        let mut app = app("queue-item.json");
        assert_eq!(copies(&app), 3);
        for _ in 0..4 {
            tap(&mut app, QueueAct::Copies(true));
        }
        tap(&mut app, QueueAct::Copies(false));
        assert_eq!(copies(&app), 6, "each tap shows at once");
        let now = Instant::now();
        assert!(app.queue_due().is_some() && app.queue_calls(now).is_empty(), "nothing goes while the taps come");
        let later = now + SETTLE_TAPS;
        assert_eq!(app.queue_calls(later), [print_queue::copies("b2", 6)]);
        app.queue_tick(later);
        assert_eq!((copies(&app), app.queue_due()), (6, None), "shown until Klipper reports it");
        report(&mut app, |entries| entries[1]["copies"] = json!(6));
        app.queue_tick(later);
        assert_eq!(app.view.queue.item.as_ref().unwrap().copies, None);
        // Changed in VO UI since.
        report(&mut app, |entries| entries[1]["copies"] = json!(2));
        assert_eq!(copies(&app), 2);
    }

    #[test]
    fn copies_stop_at_one_and_at_the_queues_limit() {
        let mut app = app("queue-item.json");
        for _ in 0..5 {
            tap(&mut app, QueueAct::Copies(false));
        }
        assert_eq!(copies(&app), 1);
        report(&mut app, |entries| entries[1]["copies"] = json!(MAX_COPIES));
        app.view.queue.item.as_mut().unwrap().forget();
        tap(&mut app, QueueAct::Copies(true));
        assert_eq!(copies(&app), MAX_COPIES);
        assert_eq!(app.queue_due(), None);
    }

    #[test]
    fn a_number_back_where_it_was_isnt_sent() {
        let mut app = app("queue-item.json");
        tap(&mut app, QueueAct::Copies(true));
        tap(&mut app, QueueAct::Copies(false));
        let later = Instant::now() + SETTLE_TAPS;
        app.queue_tick(later);
        assert!(sent(&app).is_empty() && app.view.queue.item.as_ref().unwrap().copies.is_none());
    }

    #[test]
    fn a_place_goes_as_the_last_tap_left_it() {
        let mut app = app("queue-item.json");
        tap(&mut app, QueueAct::Place(false));
        tap(&mut app, QueueAct::Place(false));
        assert_eq!(queue::shown(&app.state, &app.view).unwrap().place, 2, "stops at the last place");
        tap(&mut app, QueueAct::Place(true));
        tap(&mut app, QueueAct::Place(true));
        assert_eq!(app.queue_calls(Instant::now() + SETTLE_TAPS), [print_queue::move_to("b2", 0)]);
        report(&mut app, |entries| entries.swap(0, 1));
        app.queue_tick(Instant::now());
        assert_eq!(app.view.queue.item.as_ref().unwrap().place, None);
        assert_eq!(queue::shown(&app.state, &app.view).unwrap().place, 0);
    }

    #[test]
    fn a_slot_keeps_the_others_and_what_was_queued_with_it() {
        let mut app = app("queue-item-missing.json");
        report(&mut app, |entries| {
            entries[0]["mesh_profile"] = json!("default");
            entries[0]["polar_cooler"] = json!(1);
        });
        // T1's 1D is empty, so 1C takes its place, and T0 stays on 1B.
        tap(&mut app, QueueAct::Slot(0, 1));
        assert_eq!(app.queue_due(), None, "the slot it already prints from");
        tap(&mut app, QueueAct::Slot(1, 2));
        let shown = queue::shown(&app.state, &app.view).unwrap();
        assert!(shown.entry.missing.is_empty(), "taken as loaded until Klipper says otherwise");
        let choices = Choices {
            slots: [(0, Some(1)), (1, Some(2))].into(),
            mesh: Some("default".into()),
            polar_cooler: Some(true),
        };
        assert_eq!(app.queue_calls(Instant::now() + SETTLE_TAPS), [print_queue::edit("a1", choices)]);
        app.queue_tick(Instant::now());
        assert!(app.view.queue.item.as_ref().unwrap().slots.is_some(), "Klipper still has the empty slot");
        report(&mut app, |entries| {
            entries[0]["slots"] = json!({"0": 1, "1": 2});
            entries[0]["missing"] = json!([]);
        });
        app.queue_tick(Instant::now());
        assert_eq!(app.view.queue.item.as_ref().unwrap().slots, None);
    }

    #[test]
    fn a_missing_slot_not_chosen_yet_is_never_taken_as_it_is() {
        let mut app = app("queue-item-missing.json");
        tap(&mut app, QueueAct::Slot(0, 0));
        let choices = Choices { slots: [(0, Some(0)), (1, None)].into(), ..Choices::default() };
        assert_eq!(app.queue_calls(Instant::now() + SETTLE_TAPS), [print_queue::edit("a1", choices)]);
    }

    #[test]
    fn a_file_uploaded_again_has_every_slot_chosen_again() {
        let mut app = app("queue-item-changed.json");
        tap(&mut app, QueueAct::Slot(0, 1));
        let choices = Choices { slots: [(0, Some(1)), (1, None)].into(), ..Choices::default() };
        assert_eq!(app.queue_calls(Instant::now() + SETTLE_TAPS), [print_queue::edit("a1", choices)]);
    }

    #[test]
    fn the_external_spool_is_every_tools_also_with_the_box_off() {
        for fixture in ["queue-item-box-off.json", "queue-item-missing.json"] {
            let mut app = app(fixture);
            tap(&mut app, QueueAct::External);
            let slots = [(0, Some(EXTERNAL_SLOT)), (1, Some(EXTERNAL_SLOT))].into();
            let choices = Choices { slots, ..Choices::default() };
            assert_eq!(app.queue_calls(Instant::now() + SETTLE_TAPS), [print_queue::edit("a1", choices)]);
            tap(&mut app, QueueAct::External);
            assert_eq!(app.queue_due(), None, "chosen already");
        }
    }

    #[test]
    fn a_refusal_says_why_and_shows_the_queue_as_it_is() {
        let mut app = app("queue-item.json");
        tap(&mut app, QueueAct::Copies(true));
        app.queue_tick(Instant::now() + SETTLE_TAPS);
        let id = sent(&app)[0];
        app.moonraker(Incoming::Reply { id, result: Err((400, "Copies go from 1 to 100.".into())) });
        assert_eq!(copies(&app), 3);
        assert_eq!(app.view.toast.as_ref().unwrap().text, "Copies go from 1 to 100.");
    }

    #[test]
    fn a_number_klipper_never_reports_goes_after_a_while() {
        let mut app = app("queue-item.json");
        tap(&mut app, QueueAct::Copies(true));
        let sent = Instant::now() + SETTLE_TAPS;
        app.queue_tick(sent);
        app.queue_tick(sent + SHOW_SENT / 2);
        assert_eq!(copies(&app), 4);
        app.queue_tick(sent + SHOW_SENT * 2);
        assert_eq!(copies(&app), 3);
    }

    #[test]
    fn remove_goes_once_and_the_page_closes_when_the_print_has_left() {
        let mut app = app("queue-item.json");
        tap(&mut app, QueueAct::Remove);
        tap(&mut app, QueueAct::Remove);
        assert_eq!(sent(&app).len(), 1);
        app.queue_tick(Instant::now());
        assert!(app.view.queue.item.is_some());
        report(&mut app, |entries| drop(entries.remove(1)));
        app.queue_tick(Instant::now());
        assert!(app.view.queue.item.is_none());
        assert_eq!((app.view.tab, app.view.files.tab), (Tab::Files, FilesTab::Queue));
    }

    #[test]
    fn a_print_that_leaves_the_queue_closes_its_page_back_where_it_was_opened() {
        let mut app = app("queue-item-changed.json");
        // A restart says nothing about the queue yet.
        app.state.printer.unanswered = true;
        report(&mut app, Vec::clear);
        app.queue_tick(Instant::now());
        assert!(app.view.queue.item.is_some());
        app.state.printer.unanswered = false;
        app.queue_tick(Instant::now());
        assert!(app.view.queue.item.is_none());
        assert_eq!(app.view.tab, Tab::Home, "opened from the build plate question");
    }

    #[test]
    fn home_opens_the_queue_and_a_prints_slots() {
        let mut app = app("queue.json");
        app.view.tab = Tab::Home;
        app.view.files.tab = FilesTab::Folders;
        tap(&mut app, QueueAct::Show);
        assert_eq!((app.view.tab, app.view.files.tab), (Tab::Files, FilesTab::Queue));
        tap(&mut app, QueueAct::Open("b2".into()));
        tap(&mut app, QueueAct::Back);
        assert_eq!((app.view.tab, app.view.queue.item.is_none()), (Tab::Files, true));
        app.view.tab = Tab::Home;
        tap(&mut app, QueueAct::Choose("a1".into()));
        assert_eq!(queue::shown(&app.state, &app.view).unwrap().entry.id, "a1");
        tap(&mut app, QueueAct::Back);
        assert_eq!(app.view.tab, Tab::Home);
    }

    #[test]
    fn the_last_prints_slots_are_chosen_in_the_print_options() {
        let mut app = app("queue.json");
        let last = app.state.printer.get("vo_print_queue", "entries")[2].clone();
        app.state.printer.merge(&json!({"vo_print_queue": {"last": last}}));
        app.view.tab = Tab::Home;
        tap(&mut app, QueueAct::Choose(LAST.into()));
        let setup = app.view.setup.as_ref().unwrap();
        assert_eq!((setup.filename.as_str(), setup.from), ("wall_hook.gcode", Tab::Home));
    }

    #[test]
    fn leaving_the_page_sends_what_was_tapped() {
        for leave in [Action::Queue(QueueAct::Back), Action::Tab(Tab::Control)] {
            let mut app = app("queue-item.json");
            tap(&mut app, QueueAct::Copies(true));
            assert!(sent(&app).is_empty());
            app.act(leave);
            assert_eq!(sent(&app).len(), 1);
            assert!(app.view.queue.item.is_none());
        }
    }
}
