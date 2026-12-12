//! The app's side of the power-loss resume (`data::power_loss`, Home's offer): reading the recorded layer when the
//! newest job was interrupted, and sending Resume or Discard once asked, as VO UI's `usePowerLossOffer`,
//! `resumePowerLoss`, and `discardPowerLoss` do.
//!
//! The layer is read again each time history is read or changes, which includes each time Klipper becomes ready (the
//! subscription's answer reads history), so nothing is polled.

use super::{App, Req};
use crate::data::commands;
use crate::data::i18n;
use crate::data::power_loss;
use crate::data::printer::Klippy;
use crate::screens::home::PowerLossAct;
use crate::screens::Dialog;
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::time::Instant;

/// VO UI's `home.power_loss.busy`.
const BUSY: &str =
    "The printer can't resume this print now. Wait until Klipper is ready and no print is running or paused.";

/// Klipper refuses QIDI's resume while the toolhead's filament switch sees none.
const LOAD_FIRST: &str = "Load filament first";

impl App {
    /// The newest job changed or was read again: its recorded layer is read when it was interrupted and Klipper is
    /// ready, as VO UI reads it.
    pub(super) fn power_loss_check(&mut self) {
        let Some(job) = self.state.last_job.as_ref().filter(|j| j.status == "interrupted") else { return };
        if self.state.printer.klippy != Klippy::Ready {
            return;
        }
        let id = job.job_id.clone();
        let call = commands::recorded_layer();
        self.request(call.method, call.params, Req::RecordedLayer(id));
    }

    /// QIDI's Moonraker's answer for the recorded layer, or None when it refused (upstream Moonraker has no settings
    /// table, so no resume).
    pub(super) fn power_loss_layer(&mut self, job_id: String, answer: Option<&Value>) {
        let layer = answer.and_then(power_loss::recorded_layer);
        self.state.power_loss.layer = Some((job_id, layer));
        self.dirty = true;
    }

    pub(super) fn power_loss_act(&mut self, act: PowerLossAct) {
        match act {
            PowerLossAct::AskResume => self.view.dialog = Some(Dialog::ResumePrint),
            PowerLossAct::AskDiscard => self.view.dialog = Some(Dialog::DiscardPrint),
            PowerLossAct::Resume => {
                self.view.dialog = None;
                if self.state.power_loss.sending {
                    return;
                }
                // Checked again just before it's sent, as VO UI's confirmation does.
                if !power_loss::allowed_now(&self.state) {
                    let text = i18n::text(self.state.language(), BUSY);
                    self.toast(Toast::error(text, Instant::now()));
                    return;
                }
                if power_loss::filament_missing(&self.state) {
                    let text = i18n::text(self.state.language(), LOAD_FIRST);
                    self.toast(Toast::error(text, Instant::now()));
                    return;
                }
                let Some(offer) = power_loss::shown(&self.state) else { return };
                self.state.power_loss.sending = true;
                let call = commands::power_off_print();
                self.request(call.method, call.params, Req::PowerLossResume(offer.job_id));
            }
            PowerLossAct::Discard => {
                self.view.dialog = None;
                if self.state.power_loss.sending {
                    return;
                }
                let Some(job) = self.state.last_job.as_ref().filter(|j| j.status == "interrupted") else { return };
                if self.state.power_loss.handled.contains(&job.job_id) {
                    return;
                }
                let id = job.job_id.clone();
                self.state.power_loss.sending = true;
                let call = commands::discard_job(&id);
                self.request(call.method, call.params, Req::PowerLossDiscard(id));
            }
        }
    }

    /// Moonraker's answer to Resume: the job is hidden here at once. A refusal shows, and the offer comes back.
    pub(super) fn power_loss_resumed(&mut self, job_id: String, refused: Option<&str>) {
        self.state.power_loss.sending = false;
        match refused {
            None => self.state.power_loss.handled.push(job_id),
            Some(message) => self.toast(Toast::error(message, Instant::now())),
        }
        self.dirty = true;
    }

    /// Moonraker's answer to Discard. QIDI's Moonraker reports a failure in the answer, and sends no history
    /// notification for the change, so history is read again.
    pub(super) fn power_loss_discarded(&mut self, job_id: String, answer: Result<&Value, &str>) {
        self.state.power_loss.sending = false;
        self.dirty = true;
        let error = match answer {
            Ok(v) => match v.get("error") {
                None | Some(Value::Null) => None,
                Some(Value::String(e)) => Some(e.clone()),
                Some(e) => Some(e.to_string()),
            },
            Err(message) => Some(message.to_string()),
        };
        if let Some(message) = error {
            self.note(format_args!("refused: {message}"));
            self.toast(Toast::error(message, Instant::now()));
            return;
        }
        if let Some(j) = self.state.files.history.iter_mut().find(|j| j.job_id == job_id) {
            j.status = "cancelled".into();
        }
        self.state.power_loss.handled.push(job_id);
        self.request("server.history.list", json!({"limit": 1, "order": "desc"}), Req::History);
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::moonraker::Incoming;
    use crate::screens::Action;

    fn interrupted() -> Value {
        json!({"count": 1, "jobs": [{"job_id": "0000A3", "filename": "parts/bracket.gcode", "status": "interrupted", "end_time": 100.0, "print_duration": 600.0, "metadata": {}}]})
    }

    fn reply(app: &mut App, pick: impl Fn(&Req) -> bool, result: Result<Value, (i64, String)>) {
        let id = *app.pending.iter().find(|(_, r)| pick(r)).expect("the request").0;
        app.moonraker(Incoming::Reply { id, result });
    }

    fn asked(app: &App, pick: impl Fn(&Req) -> bool) -> usize {
        app.pending.values().filter(|r| pick(r)).count()
    }

    fn offered() -> App {
        let mut app = app();
        app.state.connected = true;
        app.notify(
            "notify_status_update",
            json!([{"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}]),
        );
        app.state.printer.klippy = Klippy::Ready;
        app.reply(Req::History, interrupted());
        let layer = json!({"status": "success", "result": {"print_state.current_layer": "32"}});
        reply(&mut app, |r| matches!(r, Req::RecordedLayer(_)), Ok(layer));
        app
    }

    #[test]
    fn an_interrupted_newest_job_reads_its_layer_and_home_offers_it() {
        let mut app = offered();
        let offer = power_loss::shown(&app.state).expect("offered");
        assert_eq!((offer.job_id.as_str(), offer.layer), ("0000A3", 32));
        app.draw(Instant::now());
        assert!(app.hits.iter().any(|(_, a)| *a == Action::PowerLoss(PowerLossAct::AskResume)));
        assert!(app.hits.iter().any(|(_, a)| *a == Action::PowerLoss(PowerLossAct::AskDiscard)));
    }

    #[test]
    fn the_layer_is_read_only_for_an_interrupted_job_with_klipper_ready() {
        let mut app = app();
        app.state.printer.klippy = Klippy::Startup;
        app.reply(Req::History, interrupted());
        assert_eq!(asked(&app, |r| matches!(r, Req::RecordedLayer(_))), 0, "not while Klipper starts");
        app.state.printer.klippy = Klippy::Ready;
        let done =
            json!({"jobs": [{"job_id": "0000A4", "filename": "a.gcode", "status": "completed", "metadata": {}}]});
        app.reply(Req::History, done);
        assert_eq!(asked(&app, |r| matches!(r, Req::RecordedLayer(_))), 0, "not for a completed job");
        app.reply(Req::History, interrupted());
        assert_eq!(asked(&app, |r| matches!(r, Req::RecordedLayer(_))), 1);
        reply(&mut app, |r| matches!(r, Req::RecordedLayer(_)), Err((-32601, "Method not found".into())));
        assert_eq!(app.state.power_loss.layer, Some(("0000A3".into(), None)), "upstream Moonraker: no resume");
        assert!(power_loss::shown(&app.state).is_none());
    }

    #[test]
    fn resume_asks_then_sends_power_off_print_once_and_hides_the_offer() {
        let mut app = offered();
        app.act(Action::PowerLoss(PowerLossAct::AskResume));
        assert_eq!(app.view.dialog, Some(Dialog::ResumePrint));
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        assert_eq!(app.view.dialog, None);
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossResume(_))), 1);
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossResume(_))), 1, "not sent twice");
        reply(&mut app, |r| matches!(r, Req::PowerLossResume(_)), Ok(json!("ok")));
        assert!(power_loss::shown(&app.state).is_none(), "a handled job isn't offered again");
        app.reply(Req::History, interrupted());
        reply(
            &mut app,
            |r| matches!(r, Req::RecordedLayer(_)),
            Ok(json!({"status": "success", "result": {"print_state.current_layer": 32}})),
        );
        assert!(power_loss::shown(&app.state).is_none(), "nor after history is read again");
    }

    #[test]
    fn resume_is_checked_again_before_it_is_sent() {
        let mut app = offered();
        app.act(Action::PowerLoss(PowerLossAct::AskResume));
        app.notify("notify_status_update", json!([{"print_stats": {"state": "paused"}}]));
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossResume(_))), 0);
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some(BUSY));
    }

    #[test]
    fn no_filament_at_the_toolhead_turns_resume_off_and_keeps_discard() {
        let mut app = offered();
        let sensor = power_loss::FILAMENT_SENSOR;
        app.notify("notify_status_update", json!([{sensor: {"filament_detected": false}}]));
        app.draw(Instant::now());
        assert!(!app.hits.iter().any(|(_, a)| *a == Action::PowerLoss(PowerLossAct::AskResume)), "Resume is off");
        assert!(app.hits.iter().any(|(_, a)| *a == Action::PowerLoss(PowerLossAct::AskDiscard)));
        // A question asked before the filament went isn't sent either.
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossResume(_))), 0);
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some(LOAD_FIRST));
        app.notify("notify_status_update", json!([{sensor: {"filament_detected": true}}]));
        app.draw(Instant::now());
        assert!(app.hits.iter().any(|(_, a)| *a == Action::PowerLoss(PowerLossAct::AskResume)));
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossResume(_))), 1);
    }

    #[test]
    fn a_refused_resume_shows_and_the_offer_comes_back() {
        let mut app = offered();
        app.act(Action::PowerLoss(PowerLossAct::Resume));
        reply(&mut app, |r| matches!(r, Req::PowerLossResume(_)), Err((400, "SD busy".into())));
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some("SD busy"));
        assert!(power_loss::shown(&app.state).is_some());
    }

    #[test]
    fn discard_marks_the_job_cancelled_and_reads_history_again() {
        let mut app = offered();
        app.act(Action::PowerLoss(PowerLossAct::AskDiscard));
        assert_eq!(app.view.dialog, Some(Dialog::DiscardPrint));
        app.act(Action::PowerLoss(PowerLossAct::Discard));
        assert_eq!(asked(&app, |r| matches!(r, Req::PowerLossDiscard(_))), 1);
        let histories = asked(&app, |r| matches!(r, Req::History));
        reply(&mut app, |r| matches!(r, Req::PowerLossDiscard(_)), Ok(json!({"status": "success"})));
        assert!(power_loss::shown(&app.state).is_none());
        assert_eq!(asked(&app, |r| matches!(r, Req::History)), histories + 1);
    }

    #[test]
    fn a_failed_discard_shows_and_the_offer_stays() {
        let mut app = offered();
        app.act(Action::PowerLoss(PowerLossAct::Discard));
        reply(&mut app, |r| matches!(r, Req::PowerLossDiscard(_)), Ok(json!({"error": "Job not found"})));
        assert_eq!(app.view.toast.as_ref().map(|t| t.text.as_str()), Some("Job not found"));
        assert!(power_loss::shown(&app.state).is_some());
    }
}
