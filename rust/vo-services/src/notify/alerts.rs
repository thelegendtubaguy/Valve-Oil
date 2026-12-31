//! What the pages of paired printers are told about this one: a print that finished, failed, or paused without the
//! operator asking, and a stopped Klipper, each for as long as it holds.
//!
//! vo-peers asks for them only while a paired printer shares alerts, and its asking is what makes [`super::follow`]
//! follow a printer without a destination. An alert keeps its ID through a restart, in the same file as what was told,
//! so a page shows it once.

use std::sync::{Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::clock;

use super::watch::{Seen, What};

/// How long after a question the printer is still followed, in seconds.
const ASKED: f64 = 90.0;
/// The longest a question waits for a change, in seconds.
const WAIT: f64 = 25.0;

#[derive(Clone, Debug, PartialEq)]
pub struct Alert {
    id: String,
    event: &'static str,
    message: String,
    holds: Holds,
}

/// What ends an alert.
#[derive(Clone, Debug, PartialEq)]
enum Holds {
    /// The pause that began then is over.
    Pause(f64),
    /// Klipper is back.
    Stop,
    /// Another print starts, or Klipper no longer names this file as its last, as after **Done**.
    Ended(String),
}

impl Alert {
    /// An alert about `what`, with the file Klipper names then; None for what no other printer's page is told.
    pub fn new(what: &What, message: String, file: &str) -> Option<Alert> {
        let ended = || Holds::Ended(file.to_string());
        let (event, holds) = match what {
            What::Attention { since, .. } => ("paused", Holds::Pause(*since)),
            What::Finished => ("finished", ended()),
            What::Interrupted | What::Slipped | What::Error { .. } => ("failed", ended()),
            What::Stopped { .. } => ("klipper", Holds::Stop),
            What::Started | What::Resumed | What::Cancelled | What::QueueRunout { .. } => return None,
        };
        Some(Alert {
            id: crate::share::uuid(),
            event,
            message,
            holds,
        })
    }

    /// Whether it still holds, with the last print's file when Klipper is there to name it.
    fn still(&self, seen: &Seen, file: Option<&str>) -> bool {
        match &self.holds {
            Holds::Pause(since) => seen.pause == Some(*since),
            Holds::Stop => seen.stopped,
            Holds::Ended(last) => seen.print.is_none() && file.is_none_or(|file| file == last),
        }
    }

    fn shown(&self) -> Value {
        json!({"id": self.id, "event": self.event, "message": self.message})
    }

    fn saved(&self) -> Value {
        let mut value = self.shown();
        match &self.holds {
            Holds::Pause(since) => value["pause"] = json!(since),
            Holds::Stop => {}
            Holds::Ended(file) => value["file"] = json!(file),
        }
        value
    }

    fn parse(value: &Value) -> Option<Alert> {
        let text = |key: &str| value.get(key)?.as_str().map(str::to_string);
        let event = ["finished", "failed", "paused", "klipper"]
            .into_iter()
            .find(|event| value["event"] == *event)?;
        Some(Alert {
            id: text("id")?,
            event,
            message: text("message")?,
            holds: match event {
                "paused" => Holds::Pause(value.get("pause")?.as_f64()?),
                "klipper" => Holds::Stop,
                _ => Holds::Ended(text("file")?),
            },
        })
    }
}

/// The alerts that hold, for the file they are kept in.
pub fn saved(alerts: &[Alert]) -> Value {
    alerts.iter().map(Alert::saved).collect()
}

struct State {
    /// Until when the printer is followed for alerts.
    until: Option<Instant>,
    /// Names the alerts as they are now, so a question can wait for others.
    token: String,
    alerts: Vec<Alert>,
}

pub struct Alerts {
    state: Mutex<State>,
    changed: Condvar,
}

impl Alerts {
    /// The alerts kept in a file of what was told. A file that has them was written while a paired printer shared
    /// alerts, so the printer is followed until vo-peers has had time to ask again.
    pub fn new(kept: Option<&Value>) -> Alerts {
        let kept = kept.and_then(Value::as_array);
        Alerts {
            state: Mutex::new(State {
                until: kept.map(|_| Instant::now() + clock::seconds(ASKED)),
                token: crate::share::uuid(),
                alerts: kept.into_iter().flatten().filter_map(Alert::parse).collect(),
            }),
            changed: Condvar::new(),
        }
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// How long the printer is still followed for alerts; None when no paired printer shares them.
    pub fn asked(&self) -> Option<Duration> {
        self.lock()
            .until?
            .checked_duration_since(Instant::now())
            .filter(|left| !left.is_zero())
    }

    /// vo-peers asks, which keeps the printer followed.
    pub fn ask(&self) {
        self.lock().until = Some(Instant::now() + clock::seconds(ASKED));
    }

    /// The alerts that hold. With the token of the last answer it waits until they change.
    pub fn answer(&self, since: Option<&str>) -> Value {
        let state = self
            .changed
            .wait_timeout_while(self.lock(), clock::seconds(WAIT), |state| {
                since == Some(state.token.as_str())
            })
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .0;
        json!({"state": state.token, "alerts": state.alerts.iter().map(Alert::shown).collect::<Vec<_>>()})
    }

    /// The alerts with `new` ones, without those that are over.
    pub fn with(&self, new: Vec<Alert>, seen: &Seen, file: Option<&str>) -> Vec<Alert> {
        let mut alerts = self.lock().alerts.clone();
        alerts.extend(new);
        alerts.retain(|alert| alert.still(seen, file));
        alerts
    }

    pub fn set(&self, alerts: Vec<Alert>) {
        let mut state = self.lock();
        if state.alerts != alerts {
            state.alerts = alerts;
            state.token = crate::share::uuid();
            self.changed.notify_all();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn attention(since: f64) -> What {
        What::Attention {
            reason: "tangled".into(),
            since,
            error: None,
        }
    }

    fn alert(what: What) -> Alert {
        Alert::new(&what, "why".into(), "cube.gcode").unwrap()
    }

    fn events(alerts: &[Alert]) -> Vec<&str> {
        alerts.iter().map(|alert| alert.event).collect()
    }

    #[test]
    fn each_alert_holds_until_what_it_is_about_is_over() {
        let alerts = Alerts::new(None);
        let all = || {
            vec![
                alert(attention(5.0)),
                alert(What::Finished),
                alert(What::Slipped),
                alert(What::Stopped { message: String::new() }),
            ]
        };
        let paused = Seen {
            print: Some("cube.gcode".into()),
            pause: Some(5.0),
            ..Seen::default()
        };
        assert_eq!(events(&alerts.with(all(), &paused, Some("cube.gcode"))), ["paused"]);
        let another = Seen {
            pause: Some(9.0),
            ..paused
        };
        assert!(alerts.with(all(), &another, Some("cube.gcode")).is_empty());
        let ended = Seen::default();
        assert_eq!(
            events(&alerts.with(all(), &ended, Some("cube.gcode"))),
            ["finished", "failed"]
        );
        assert!(alerts.with(all(), &ended, Some("")).is_empty(), "cleared with Done");
        let stopped = Seen {
            stopped: true,
            ..Seen::default()
        };
        assert_eq!(
            events(&alerts.with(all(), &stopped, None)),
            ["finished", "failed", "klipper"]
        );
        assert!(Alert::new(&What::Cancelled, String::new(), "").is_none());
    }

    #[test]
    fn an_alert_keeps_its_id_through_a_restart_while_a_paired_printer_shares_them() {
        let alerts = Alerts::new(None);
        assert!(alerts.asked().is_none());
        let held = vec![alert(attention(5.5)), alert(What::Finished)];
        alerts.set(held.clone());
        let kept: Value = serde_json::from_str(&saved(&held).to_string()).unwrap();
        let again = Alerts::new(Some(&kept));
        assert_eq!(again.lock().alerts, held);
        assert!(again.asked().is_some(), "followed until vo-peers asks again");
        assert_eq!(again.answer(None)["alerts"], alerts.answer(None)["alerts"]);
        assert_eq!(
            again.answer(None)["alerts"][0],
            json!({"id": held[0].id, "event": "paused", "message": "why"})
        );
    }

    #[test]
    fn a_question_waits_until_the_alerts_change() {
        let alerts = std::sync::Arc::new(Alerts::new(None));
        let now = alerts.answer(None);
        assert_eq!(now["alerts"], json!([]));
        let waiting = std::sync::Arc::clone(&alerts);
        let token = now["state"].as_str().unwrap().to_string();
        let answer = std::thread::spawn(move || waiting.answer(Some(&token)));
        alerts.set(Vec::new());
        alerts.set(vec![alert(What::Finished)]);
        let answer = answer.join().unwrap();
        assert_eq!(answer["alerts"][0]["event"], "finished");
        assert_ne!(answer["state"], now["state"]);
    }
}
