//! The `events` WebSocket, which sends the pages and the VO screen the state at each change, and the other printers'
//! alerts as they come and when they're over.

use std::sync::Mutex;

use serde_json::{json, Value};
use vo_common::lock;
use vo_common::{clock, pyjson};
use vo_http::websocket::{self, Connection};

/// The pages that may listen at once.
const MAX_PAGES: usize = 32;
/// Nginx gives up a connection that says nothing for 60 seconds.
const PING_SECONDS: f64 = 25.0;

pub struct Hub {
    pages: websocket::Hub,
    /// The state and the alerts that hold, as they were last sent.
    shown: Mutex<(Value, Vec<Value>)>,
}

impl Hub {
    pub fn new() -> Hub {
        Hub {
            pages: websocket::Hub::new(MAX_PAGES, clock::seconds(PING_SECONDS)),
            shown: Mutex::default(),
        }
    }

    /// Send what is new in the state and the alerts that `made` gives. They're made here, so earlier ones are never sent
    /// after later ones.
    pub fn show(&self, made: impl FnOnce() -> (Value, Vec<Value>)) {
        self.update(&mut lock(&self.shown), made());
    }

    /// Serve a page until it leaves, starting with the state and alerts `first` gives.
    pub fn serve(&self, connection: Connection, first: impl FnOnce() -> (Value, Vec<Value>)) {
        let mut shown = lock(&self.shown);
        self.update(&mut shown, first());
        let state = pyjson::dumps(&json!({"type": "state", "state": shown.0}));
        let alerts = shown
            .1
            .iter()
            .take(websocket::WAITING / 2)
            .map(|alert| message(alert, true));
        let first = std::iter::once(state).chain(alerts).collect();
        self.pages.serve(connection, first, || drop(shown));
    }

    fn update(&self, shown: &mut (Value, Vec<Value>), (state, alerts): (Value, Vec<Value>)) {
        if shown.0 != state {
            self.pages
                .send(|| pyjson::dumps(&json!({"type": "state", "state": state})));
            shown.0 = state;
        }
        let before = std::mem::replace(&mut shown.1, alerts);
        for alert in before.iter().filter(|alert| !holds(alert, &shown.1)) {
            self.pages.send(|| message(alert, false));
        }
        for alert in shown.1.iter().filter(|alert| !holds(alert, &before)) {
            self.pages.send(|| message(alert, true));
        }
    }
}

fn holds(alert: &Value, alerts: &[Value]) -> bool {
    alerts
        .iter()
        .any(|other| other["id"] == alert["id"] && other["printer"] == alert["printer"])
}

fn message(alert: &Value, active: bool) -> String {
    let mut alert = alert.clone();
    alert["active"] = json!(active);
    pyjson::dumps(&json!({"type": "alert", "alert": alert}))
}
