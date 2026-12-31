//! The services that keep what is shared, and take and give its changes: vo-filaments for filaments and spools,
//! vo-notify for notification services, and in this program [`super::presets`] for temperature presets and
//! [`super::stats`] for print statistics.
//!
//! This service passes changes on without knowing what one holds. An owner decides what a change means and when to
//! take it over, such as after a print.

use std::time::Duration;

use serde_json::{json, Value};
use vo_common::net;

use super::web::{Error, Web};
use super::Kind;
use crate::share::{self, Answer, Ask, Refused};

/// The most changes asked for at once.
pub const PAGE: usize = 200;
const WAIT: Duration = Duration::from_secs(20);

/// What keeps one kind of shared item, asked as over loopback. It refuses with 409 a kind that isn't kept here, such as
/// spools on a Spoolman server, with 503 when it's away, and with 500 and why when it can't read or save.
pub trait Owner: Send + Sync {
    /// [`share::Log::page`]'s.
    fn changes(&self, ask: &Ask) -> Answer;
    /// Take changes another printer gave, as `{"taken", "waiting"}`. Taking one again changes nothing.
    fn take(&self, changes: Value) -> Answer;
    /// `{"questions": [...]}`: the items that look the same as another printer's.
    fn questions(&self) -> Answer;
    /// Take the operator's answers, `{"answers": [...]}`.
    fn answer(&self, body: &Value) -> Answer;
}

/// An owner in this program.
impl<O: share::Owner + Send + Sync> Owner for O {
    fn changes(&self, ask: &Ask) -> Answer {
        share::Owner::changes(self, ask)
    }

    fn take(&self, changes: Value) -> Answer {
        share::take(self, &changes)
    }

    fn questions(&self) -> Answer {
        share::Owner::questions(self)
    }

    fn answer(&self, body: &Value) -> Answer {
        share::answer(self, body)
    }
}

/// An owner in another service, asked over loopback under `/share/v1/<kind>/`.
pub struct Loopback {
    web: Web,
    base: String,
}

impl Loopback {
    pub fn new(web: Web, kind: Kind, address: &str) -> Loopback {
        Loopback {
            web,
            base: format!("http://{}/share/v1/{}", net::local(address), kind.name()),
        }
    }

    fn get(&self, path: &str) -> Answer {
        self.web
            .get_local(&format!("{}/{path}", self.base), &[], WAIT)
            .map_err(refused)
    }

    fn post(&self, path: &str, body: &Value) -> Answer {
        self.web
            .post_local(&format!("{}/{path}", self.base), &[], body, WAIT)
            .map_err(refused)
    }
}

fn refused(error: Error) -> Refused {
    match error {
        Error::Away(why) => Refused(503, format!("The service that keeps them isn't available: {why}")),
        Error::Status(status, body) => {
            let said = serde_json::from_slice::<Value>(&body).ok();
            let message = said
                .as_ref()
                .and_then(|said| said["message"].as_str())
                .map_or_else(|| format!("HTTP {status}"), str::to_string);
            Refused(status, message)
        }
    }
}

impl Owner for Loopback {
    fn changes(&self, ask: &Ask) -> Answer {
        let limit = ask.limit.unwrap_or(PAGE);
        self.get(&format!("changes?log={}&after={}&limit={limit}", ask.log, ask.after))
    }

    fn take(&self, changes: Value) -> Answer {
        self.post("changes", &json!({ "changes": changes }))
    }

    fn questions(&self) -> Answer {
        self.get("questions")
    }

    fn answer(&self, body: &Value) -> Answer {
        self.post("questions", body)
    }
}
