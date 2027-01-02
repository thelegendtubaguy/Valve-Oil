//! The app's side of Settings → Calibration → Bed PID (`screens::bed_pid`).

use super::{App, Req};
use crate::screens::bed_pid::{self, Act};
use crate::ui::toast::Toast;
use std::time::Instant;

impl App {
    pub(super) fn bed_pid_act(&mut self, act: Act) {
        self.dirty = true;
        let view = &mut self.view.settings.bed_pid;
        match act {
            Act::Open => view.open = bed_pid::available(&self.state),
            Act::Step(up) => bed_pid::step(&self.state, view, up),
            Act::Start => {
                if let Some(call) = bed_pid::start(&self.state, view) {
                    view.stopping = false;
                    self.request(call.method, call.params, Req::BedPid);
                }
            }
            Act::Stop if bed_pid::running(&self.state) => {
                view.stopping = true;
                let call = bed_pid::stop();
                self.request(call.method, call.params, Req::Action);
            }
            Act::Stop => {}
        }
    }

    /// The calibration this screen started ended, with Klipper's reason when it failed. Stop needs no word.
    pub(super) fn bed_pid_answered(&mut self, refused: Option<&str>) {
        self.dirty = true;
        let stopped = std::mem::take(&mut self.view.settings.bed_pid.stopping);
        let now = Instant::now();
        match refused {
            None => {
                let text = self.state.language().text("The bed now runs on its new PID values.");
                self.toast(Toast::ok(text, now));
            }
            Some(_) if stopped => {}
            Some(message) => {
                self.note(format_args!("refused: {message}"));
                self.toast(Toast::error(message, now));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::Event;
    use super::*;
    use crate::data::moonraker::Moonraker;
    use crate::ui::frame::MemoryPanel;
    use serde_json::json;

    fn app(fixture: &str) -> App {
        let (tx, _rx) = std::sync::mpsc::channel();
        let path = std::path::PathBuf::from("/nonexistent/vo-screen-bed-pid-test.sock");
        let mr = Moonraker::start(path, tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        (app.state, app.view) = crate::fixture::load(std::path::Path::new(fixture)).unwrap();
        app
    }

    #[test]
    fn a_stopped_calibration_says_nothing_and_a_finished_or_failed_one_does() {
        let mut app = app("tests/fixtures/bed-pid.json");
        app.bed_pid_act(Act::Start);
        assert!(app.pending.values().any(|r| matches!(r, Req::BedPid)));
        app.notify("notify_status_update", json!([{"pid_calibrate": {"heater": "heater_bed", "progress": 0.25}}]));
        app.bed_pid_act(Act::Stop);
        assert!(app.view.settings.bed_pid.stopping);
        app.bed_pid_answered(Some("PID_CALIBRATE stopped"));
        assert!(app.view.toast.is_none() && !app.view.settings.bed_pid.stopping);
        app.bed_pid_answered(Some("Heater is busy"));
        assert!(app.view.toast.take().is_some());
        app.bed_pid_answered(None);
        assert!(app.view.toast.is_some());
    }
}
