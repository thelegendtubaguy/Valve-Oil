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

/// The most changes asked for at once.
pub const PAGE: usize = 200;
const WAIT: Duration = Duration::from_secs(20);

/// Why an owner didn't do what it was asked: 409 for a kind that isn't kept here, such as spools on a Spoolman server,
/// 503 for an owner that's away, and 500 with why for one that can't read or save.
#[derive(Clone, Debug, PartialEq)]
pub struct Refused {
    pub status: u16,
    pub message: String,
}

impl Refused {
    pub fn new(status: u16, message: impl Into<String>) -> Refused {
        Refused {
            status,
            message: message.into(),
        }
    }
}

pub type Answer = Result<Value, Refused>;

/// What keeps one kind of shared item. The answers are those of the owners' loopback calls.
pub trait Owner: Send + Sync {
    /// `{"log", "changes", "last", "more"}`: at most `limit` changes after number `after` of `log`, from the start for
    /// an unknown log or a number past its end. With a `limit` of 0, no changes and the log's last number.
    fn changes(&self, log: Option<&str>, after: u64, limit: usize) -> Answer;

    /// Take changes another printer gave, as `{"taken", "waiting"}`. Taking one again changes nothing.
    fn take(&self, from: &str, changes: Value) -> Answer;

    /// `{"questions": [...]}`: the items that look the same as another printer's.
    fn questions(&self) -> Answer {
        Ok(json!({"questions": []}))
    }

    /// Take the operator's answers, `{"answers": [...]}`.
    fn answer(&self, _body: &Value) -> Answer {
        Err(Refused::new(404, "Nothing is asked about these."))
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
        Error::Away(why) => Refused::new(503, format!("The service that keeps them isn't available: {why}")),
        Error::Status(status, body) => {
            let said = serde_json::from_slice::<Value>(&body).ok();
            let message = said
                .as_ref()
                .and_then(|said| said["message"].as_str())
                .map_or_else(|| format!("HTTP {status}"), str::to_string);
            Refused::new(status, message)
        }
    }
}

impl Owner for Loopback {
    fn changes(&self, log: Option<&str>, after: u64, limit: usize) -> Answer {
        let log = log.map(|log| format!("log={log}&")).unwrap_or_default();
        self.get(&format!("changes?{log}after={after}&limit={limit}"))
    }

    fn take(&self, from: &str, changes: Value) -> Answer {
        self.post("changes", &json!({"from": from, "changes": changes}))
    }

    fn questions(&self) -> Answer {
        self.get("questions")
    }

    fn answer(&self, body: &Value) -> Answer {
        self.post("questions", body)
    }
}
