//! The app's side of Dry (`screens::dry`): asking for an empty bed, sending `VO_BED_DRY` and saying the printer is
//! getting ready until it answers or Klipper reports the dry running, then the spools' turn, and Home's Stop. A dry
//! started elsewhere closes Dry and Preheat while they choose, and a lost connection leaves Home to show the dry from
//! Klipper's status once it's back.

use super::{App, Req};
use crate::data::bed_dry;
use crate::data::commands;
use crate::screens::dry::{self, Act, Phase};
use crate::screens::{Dialog, Tab};
use crate::ui::toast::Toast;
use std::time::Instant;

impl App {
    pub(super) fn dry_act(&mut self, a: Act) {
        match a {
            Act::Open => {
                dry::act(&mut self.view.dry, &self.state, Act::Open);
                if self.view.dry.is_some() {
                    self.view.preheat = None;
                    if self.state.filament_db.is_none() {
                        self.load_library();
                    }
                }
            }
            Act::Start => {
                if self.dry_choosing() && bed_dry::offered(&self.state.printer) {
                    self.view.dialog = Some(Dialog::DryBed);
                }
            }
            Act::Confirm => {
                if self.view.dialog.take() != Some(Dialog::DryBed) {
                    return;
                }
                if !self.dry_choosing() || !bed_dry::offered(&self.state.printer) {
                    return;
                }
                let Some(d) = self.view.dry.as_mut() else { return };
                d.phase = Phase::Preparing;
                d.pick.step = None;
                self.dry_waiting = true;
                let call = commands::bed_dry(d.temp, d.hours);
                self.request(call.method, call.params, Req::BedDry);
            }
            Act::Stop => {
                if bed_dry::drying(&self.state.printer) {
                    self.send(commands::bed_dry_stop());
                }
            }
            a => dry::act(&mut self.view.dry, &self.state, a),
        }
    }

    fn dry_choosing(&self) -> bool {
        self.view.dry.as_ref().is_some_and(|d| d.phase == Phase::Choose)
    }

    /// `VO_BED_DRY` answered, or Klipper reports the dry running: heating has started, so the spools go on the bed.
    /// Dry says so, or a toast does when the page was closed while the printer got ready, as VO UI does.
    pub(super) fn dry_started(&mut self) {
        if !self.dry_waiting {
            return;
        }
        self.dry_waiting = false;
        match self.view.dry.as_mut() {
            Some(d) if d.phase == Phase::Preparing => d.phase = Phase::Ready,
            _ => {
                let text = self.state.language().text("Put the spools on the bed.");
                self.toast(Toast::ok(text, Instant::now()));
            }
        }
        self.dirty = true;
    }

    /// `VO_BED_DRY` refused: Klipper's message, and the choices again.
    pub(super) fn dry_refused(&mut self, message: &str) {
        self.dry_waiting = false;
        self.note(format_args!("refused: {message}"));
        self.toast(Toast::error(message, Instant::now()));
        if let Some(d) = self.view.dry.as_mut().filter(|d| d.phase == Phase::Preparing) {
            d.phase = Phase::Choose;
        }
    }

    /// Klipper's status changed: a dry running closes Dry and Preheat while they choose, and ends getting ready.
    pub(super) fn dry_status(&mut self) {
        if !bed_dry::drying(&self.state.printer) {
            return;
        }
        if self.view.preheat.take().is_some() {
            self.dirty = true;
        }
        if self.view.dry.as_ref().is_some_and(|d| d.phase == Phase::Choose) {
            self.view.dry = None;
            if self.view.dialog == Some(Dialog::DryBed) {
                self.view.dialog = None;
            }
            self.dirty = true;
        }
        self.dry_started();
    }

    /// The connection went with `VO_BED_DRY`'s answer: Home shows the dry from Klipper's status once it's back.
    pub(super) fn dry_lost(&mut self) {
        self.dry_waiting = false;
        if self.view.dry.as_ref().is_some_and(|d| d.phase == Phase::Preparing) {
            self.view.dry = None;
        }
    }

    /// A finger went down: Dry's Brand and Filament lists scroll from there.
    pub(super) fn dry_press(&mut self, x: f32, y: f32) {
        if let Some(d) = self.view.dry.as_mut().filter(|_| self.view.tab == Tab::Home && self.view.dialog.is_none()) {
            d.press(x, y);
        }
    }

    pub(super) fn dry_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        let Some(d) = self.view.dry.as_mut().filter(|_| self.view.tab == Tab::Home && self.view.dialog.is_none())
        else {
            return;
        };
        let ui =
            crate::ui::frame::Ui::new(&self.renderer.fonts, &self.look.theme, None).language(self.state.language());
        self.dirty |= d.drag(&ui, &self.state, from, to);
    }

    /// The filament library was read: Dry, open before it was, picks its default.
    pub(super) fn dry_library_read(&mut self) {
        if let Some(d) = self.view.dry.as_mut() {
            d.library_read(&self.state);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::super::Event;
    use super::*;
    use crate::data::moonraker::Incoming;
    use crate::data::printer::Klippy;
    use crate::screens::Action;
    use serde_json::{json, Value};
    use std::path::Path;

    /// Home between prints on a printer that dries on the bed, with the filament library read.
    fn dry_app() -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(Path::new("tests/fixtures/home-dry.json")).unwrap();
        app.state = state;
        app.view = view;
        let (with_db, _) = crate::fixture::load(Path::new("tests/fixtures/dry.json")).unwrap();
        app.state.set_filament_db(with_db.filament_db);
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        app
    }

    fn reply(app: &mut App, result: Result<Value, (i64, String)>) {
        let id = *app.pending.iter().find(|(_, r)| matches!(r, Req::BedDry)).expect("VO_BED_DRY").0;
        app.moonraker(Incoming::Reply { id, result });
    }

    fn asked(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::BedDry)).count()
    }

    fn phase(app: &App) -> Option<Phase> {
        app.view.dry.as_ref().map(|d| d.phase)
    }

    fn hits(app: &mut App) -> Vec<Action> {
        app.draw(Instant::now());
        app.hits.iter().map(|(_, a)| a.clone()).collect()
    }

    fn drying(app: &mut App) {
        let end = app.state.now + 3600.0;
        app.notify("notify_status_update", json!([{"vo_bed_dry": {"temperature": 80.0, "end_time": end}}]));
    }

    #[test]
    fn start_asks_for_an_empty_bed_then_gets_ready_and_asks_for_the_spools() {
        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        assert_eq!(phase(&app), Some(Phase::Choose));
        app.act(Action::Dry(Act::Start));
        assert_eq!(app.view.dialog, Some(Dialog::DryBed));
        assert_eq!(asked(&app), 0, "nothing is sent before the bed is confirmed empty");
        app.act(Action::Dry(Act::Confirm));
        assert_eq!((app.view.dialog.clone(), phase(&app), asked(&app)), (None, Some(Phase::Preparing), 1));
        app.act(Action::Dry(Act::Confirm));
        assert_eq!(asked(&app), 1, "sent once");
        reply(&mut app, Ok(json!("ok")));
        assert_eq!(phase(&app), Some(Phase::Ready));
        app.act(Action::Dry(Act::Done));
        assert!(app.view.dry.is_none());
    }

    #[test]
    fn a_refused_start_says_why_and_returns_to_the_choices() {
        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        app.act(Action::Dry(Act::Confirm));
        assert_eq!(asked(&app), 0, "Confirm without Start's question sends nothing");
        app.act(Action::Dry(Act::Start));
        app.act(Action::Dry(Act::Confirm));
        reply(&mut app, Err((400, "Homing failed".into())));
        assert_eq!(phase(&app), Some(Phase::Choose));
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some("Homing failed"));
    }

    #[test]
    fn the_dry_seen_running_ends_getting_ready_and_a_closed_page_gets_a_toast() {
        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        app.act(Action::Dry(Act::Start));
        app.act(Action::Dry(Act::Confirm));
        drying(&mut app);
        assert_eq!(phase(&app), Some(Phase::Ready), "Klipper's status can come before the answer");
        reply(&mut app, Ok(json!("ok")));
        assert!(app.view.toast.is_none(), "the page already says it");

        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        app.act(Action::Dry(Act::Start));
        app.act(Action::Dry(Act::Confirm));
        app.act(Action::Dry(Act::Back));
        assert!(app.view.dry.is_none());
        reply(&mut app, Ok(json!("ok")));
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some("Put the spools on the bed."));
    }

    #[test]
    fn a_dry_started_elsewhere_closes_dry_and_preheat_and_home_shows_it() {
        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        app.act(Action::Dry(Act::Start));
        drying(&mut app);
        assert!(app.view.dry.is_none() && app.view.dialog.is_none());
        let shown = hits(&mut app);
        assert!(shown.contains(&Action::Dry(Act::Stop)));
        assert!(
            !shown.contains(&Action::Dry(Act::Open))
                && !shown.contains(&Action::Preheat(crate::screens::preheat::Act::Open))
        );
        app.act(Action::Dry(Act::Open));
        app.act(Action::Preheat(crate::screens::preheat::Act::Open));
        assert!(app.view.dry.is_none() && app.view.preheat.is_none(), "neither opens while the bed dries");
    }

    #[test]
    fn stop_sends_vo_bed_dry_stop_only_while_the_bed_dries() {
        let mut app = dry_app();
        let actions = |app: &App| app.pending.values().filter(|r| matches!(r, Req::Action)).count();
        let before = actions(&app);
        app.act(Action::Dry(Act::Stop));
        assert_eq!(actions(&app), before);
        drying(&mut app);
        app.act(Action::Dry(Act::Stop));
        assert_eq!(actions(&app), before + 1);
    }

    #[test]
    fn a_lost_connection_while_getting_ready_leaves_home_to_show_the_dry_once_back() {
        let mut app = dry_app();
        app.act(Action::Dry(Act::Open));
        app.act(Action::Dry(Act::Start));
        app.act(Action::Dry(Act::Confirm));
        app.moonraker(Incoming::Disconnected);
        assert!(app.view.dry.is_none());
        app.state.connected = true;
        app.state.printer.klippy = Klippy::Ready;
        drying(&mut app);
        assert!(app.view.toast.is_none());
        assert!(!hits(&mut app).contains(&Action::Dry(Act::Stop)), "off until Klipper answers the subscription");
        app.state.printer.unanswered = false;
        assert!(hits(&mut app).contains(&Action::Dry(Act::Stop)));
    }

    #[test]
    fn dry_opened_before_the_library_picks_its_default_once_read() {
        let mut app = dry_app();
        let db = app.state.filament_db.take();
        app.act(Action::Dry(Act::Open));
        let d = app.view.dry.as_ref().unwrap();
        assert_eq!((d.pick.filament.as_deref(), d.temp, d.hours), (None, 50.0, 12.0));
        app.handle(Event::FilamentDb(crate::data::filaments::LibraryRead::Filaments(db.unwrap()), None));
        let d = app.view.dry.as_ref().unwrap();
        assert_eq!((d.pick.filament.as_deref(), d.temp, d.hours), (Some("QFG03"), 65.0, 12.0));
    }
}
