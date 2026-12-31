//! The app's side of Control → Lubricate (`screens::lubricate`): asking about the build plate, sending a job's moves one
//! at a time, and closing a job once a print starts or filament dries on the bed.

use super::{App, Req};
use crate::data::lubricate::{self, Change, Move};
use crate::screens::control::Sub;
use crate::screens::lubricate::{Act, Page};
use crate::screens::{Action, Dialog, Tab};
use std::time::Instant;

impl App {
    pub(super) fn lubricate_act(&mut self, a: Act) {
        let ready = self.state.printer.ready() && lubricate::offered(&self.state.printer);
        match a {
            Act::Open(job, from) => {
                if from == Tab::Home {
                    self.act(Action::ControlTab(Sub::Lubricate));
                }
                self.view.control.lubricate = Some(Page::new(job, from));
            }
            Act::Back => {
                let from = self.view.control.lubricate.take().map(|page| page.from);
                if from == Some(Tab::Home) {
                    self.act(Action::Tab(Tab::Home));
                }
            }
            Act::Go if ready => match self.lubricate_next() {
                Some(Move::Ready) => self.view.dialog = Some(Dialog::Lubricate),
                Some(_) => self.lubricate_go(),
                None => {}
            },
            Act::Confirm => {
                if self.view.dialog.take() == Some(Dialog::Lubricate) && ready {
                    self.lubricate_go();
                }
            }
            Act::Stop => self.send(lubricate::stop()),
            Act::Record(job, change) => {
                if let (Change::Every(_), Some(page)) = (change, self.view.control.lubricate.as_mut()) {
                    page.choosing = false;
                }
                if ready {
                    self.send(lubricate::record(job, change));
                }
            }
            Act::Choose(open) => {
                if let Some(page) = self.view.control.lubricate.as_mut() {
                    page.choosing = open;
                }
            }
            Act::Go => {}
        }
    }

    /// The open job's next move, when none runs or waits for Klipper's answer.
    fn lubricate_next(&self) -> Option<Move> {
        let page = self.view.control.lubricate.as_ref()?;
        let status = lubricate::read(&self.state.printer)?;
        (status.moving.is_none() && !self.view.control.lubricate_sent).then(|| status.next_move(page.job))
    }

    fn lubricate_go(&mut self) {
        let (Some(step), Some(page)) = (self.lubricate_next(), self.view.control.lubricate.as_ref()) else { return };
        let call = lubricate::run(page.job, step);
        self.view.control.lubricate_sent = true;
        self.request(call.method, call.params, Req::Lubricate);
    }

    /// The move ended, was refused, or its answer was lost with the connection.
    pub(super) fn lubricate_answered(&mut self) {
        self.view.control.lubricate_sent = false;
        self.dirty = true;
    }

    /// Klipper's status changed: a print or a dry closes the open job and its question.
    pub(super) fn lubricate_status(&mut self) {
        let page = &mut self.view.control.lubricate;
        if page.is_none() || !self.state.printer.ready() || lubricate::offered(&self.state.printer) {
            return;
        }
        *page = None;
        if self.view.dialog == Some(Dialog::Lubricate) {
            self.view.dialog = None;
        }
        self.dirty = true;
    }

    /// The open job's picture follows the printer.
    pub(super) fn lubricate_tick(&mut self, now: Instant) {
        if self.view.standby || self.view.tab != Tab::Control {
            return;
        }
        if let Some(page) = self.view.control.lubricate.as_mut() {
            self.dirty |= page.tick(&self.state, now);
        }
    }

    pub(super) fn lubricate_due(&self) -> Option<Instant> {
        let showing = !self.view.standby && self.view.tab == Tab::Control;
        self.view.control.lubricate.as_ref().filter(|_| showing)?.due()
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::lubricate::Job;
    use crate::data::moonraker::Incoming;
    use crate::data::printer::Klippy;
    use serde_json::{json, Value};
    use std::path::Path;

    /// Home between prints with the rods due.
    fn due_app() -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/home-lubricate.json")).unwrap();
        app.state = state;
        app.view = view;
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        app
    }

    fn act(app: &mut App, a: Act) {
        app.act(Action::Lubricate(a));
    }

    fn moves(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::Lubricate)).count()
    }

    fn records(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::Action)).count()
    }

    fn status(app: &mut App, change: Value) {
        app.notify("notify_status_update", json!([change]));
    }

    fn hits(app: &mut App) -> Vec<Action> {
        app.draw(Instant::now());
        app.hits.iter().map(|(_, a)| a.clone()).collect()
    }

    fn reply(app: &mut App, result: Result<Value, (i64, String)>) {
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::Lubricate)).expect("VO_LUBRICATE").0;
        app.moonraker(Incoming::Reply { id, result });
    }

    #[test]
    fn homes_line_opens_the_job_and_back_returns_home() {
        let mut app = due_app();
        let open = Action::Lubricate(Act::Open(Job::Rods, Tab::Home));
        assert!(hits(&mut app).contains(&open));
        app.act(open);
        assert_eq!((app.view.tab, app.view.control.sub), (Tab::Control, Sub::Lubricate));
        assert!(hits(&mut app).contains(&Action::Lubricate(Act::Go)));
        act(&mut app, Act::Back);
        assert_eq!((app.view.tab, app.view.control.lubricate.is_none()), (Tab::Home, true));
    }

    #[test]
    fn getting_ready_asks_first_and_is_sent_once() {
        let mut app = due_app();
        act(&mut app, Act::Open(Job::Rods, Tab::Home));
        act(&mut app, Act::Confirm);
        assert_eq!(moves(&app), 0, "nothing moves without the question");
        act(&mut app, Act::Go);
        assert_eq!((app.view.dialog.clone(), moves(&app)), (Some(Dialog::Lubricate), 0));
        app.act(Action::Dismiss);
        assert_eq!((app.view.control.lubricate.is_some(), moves(&app)), (true, 0), "not clear: the job stays open");
        act(&mut app, Act::Go);
        act(&mut app, Act::Confirm);
        assert_eq!(moves(&app), 1);
        act(&mut app, Act::Go);
        assert_eq!((app.view.dialog.clone(), moves(&app)), (None, 1), "Klipper hasn't answered");
        status(&mut app, json!({"vo_lubricate": {"job": "rods", "moving": "ready"}}));
        let shown = hits(&mut app);
        assert!(shown.contains(&Action::Lubricate(Act::Stop)) && !shown.contains(&Action::Lubricate(Act::Go)));
        status(&mut app, json!({"vo_lubricate": {"moving": null, "next": "spread"}}));
        reply(&mut app, Ok(json!("ok")));
        act(&mut app, Act::Go);
        assert_eq!((app.view.dialog.clone(), moves(&app)), (None, 1), "the next move doesn't ask");
    }

    #[test]
    fn a_refused_move_says_why_and_can_be_tried_again() {
        let mut app = due_app();
        act(&mut app, Act::Open(Job::Screws, Tab::Home));
        act(&mut app, Act::Go);
        act(&mut app, Act::Confirm);
        reply(&mut app, Err((400, "Homing failed".into())));
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some("Homing failed"));
        assert!(hits(&mut app).contains(&Action::Lubricate(Act::Go)));
    }

    #[test]
    fn a_print_closes_the_job_and_its_question() {
        let mut app = due_app();
        act(&mut app, Act::Open(Job::Rods, Tab::Home));
        act(&mut app, Act::Go);
        status(&mut app, json!({"print_stats": {"state": "printing"}}));
        assert_eq!((app.view.dialog.clone(), app.view.control.lubricate.is_none()), (None, true));
        assert!(!hits(&mut app).iter().any(|a| matches!(a, Action::Lubricate(_))));
        act(&mut app, Act::Record(Job::Rods, Change::Skip));
        assert_eq!((records(&app), moves(&app)), (0, 0));
    }

    #[test]
    fn a_lost_connection_leaves_the_job_as_klipper_reports_it_once_back() {
        let mut app = due_app();
        act(&mut app, Act::Open(Job::Rods, Tab::Home));
        act(&mut app, Act::Go);
        act(&mut app, Act::Confirm);
        app.moonraker(Incoming::Disconnected);
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        status(&mut app, json!({"vo_lubricate": {"job": "rods", "moving": "ready"}}));
        assert!(!hits(&mut app).contains(&Action::Lubricate(Act::Stop)), "off until Klipper answers the subscription");
        app.state.printer.unanswered = false;
        assert!(hits(&mut app).contains(&Action::Lubricate(Act::Stop)));
        status(&mut app, json!({"vo_lubricate": {"moving": null, "job": null}}));
        assert!(hits(&mut app).contains(&Action::Lubricate(Act::Go)));
    }

    #[test]
    fn the_reminder_and_skip_are_recorded() {
        let mut app = due_app();
        let before = records(&app);
        act(&mut app, Act::Record(Job::Rods, Change::Skip));
        assert_eq!(records(&app), before + 1);
        act(&mut app, Act::Open(Job::Rods, Tab::Home));
        act(&mut app, Act::Choose(true));
        let never = Act::Record(Job::Rods, Change::Every(0));
        assert!(hits(&mut app).contains(&Action::Lubricate(never.clone())));
        act(&mut app, never);
        assert_eq!((records(&app), app.view.control.lubricate.as_ref().unwrap().choosing), (before + 2, false));
    }
}
