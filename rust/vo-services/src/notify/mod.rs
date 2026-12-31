//! `vo-services notify`: messages about the printer through the services set up in Valve Oil UI's Settings, run as qidi
//! by vo-notify.service on 127.0.0.1:7136 behind nginx's `/vo-notify/`, which authorizes every request through
//! Moonraker.
//!
//! - `GET /api/destinations`: the services set up, without their addresses' secrets, and how the last message went.
//! - `GET /api/services`: every service Apprise knows, with the fields its address is made of.
//! - `POST /api/save` (`id` or null, `name`, `url` or null to keep it, `events`, `photo`), `/api/delete` (`id`), and
//!   `/api/test` (`id`), which answers once the service took the message.
//! - `/share/v1/notifications/`: the destinations as paired printers share them ([`shared`]), and
//!   `GET /share/v1/alerts`: the alerts that hold ([`alerts`]), both for vo-peers alone.
//!
//! [`follow`] watches the printer only while there is a destination or a paired printer shares alerts, [`watch`] tells
//! what happened, [`text`] words it, and [`deliver`] sends it through Apprise with `installer/system/vo_notify.py`,
//! which runs for each message and exits, so Apprise takes no memory between messages.

mod alerts;
mod deliver;
mod follow;
mod shared;
mod store;
mod text;
mod watch;

use std::sync::Arc;

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_http::{websocket, ActionCheck, Reply, Request, Server};

use crate::share::shelf::{Home, Shelf};
use crate::share::{self, Owner};

use deliver::Courier;
use follow::Follower;
use shared::Destinations;
use store::{Destination, Store};

const LISTEN: &str = "127.0.0.1:7136";
const DESTINATIONS: &str = "/home/qidi/printer_data/valve_oil/notifications.json";
/// What paired printers share of them, with their addresses.
const SHARED: &str = "/home/qidi/printer_data/valve_oil/notifications-shared.json";
/// Apprise unpacked, what was last told, and a photo on its way (`CACHE` in installer/runtime/notify_service.py).
const CACHE: &str = "/home/qidi/.cache/valve-oil/notify";
const ALERTS: &str = "/share/v1/alerts";
const MAX_DESTINATIONS: usize = 10;
const MAX_NAME: usize = 60;
const MAX_URL: usize = 2048;
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "notify",
    max_body: 16 * 1024,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

pub fn log(message: &str) {
    println!("{message}");
}

struct Service {
    /// The `Host` of a request sent to the service itself.
    address: String,
    store: Arc<Store>,
    courier: Arc<Courier>,
    follower: Arc<Follower>,
    shared: Shelf<Destinations>,
}

fn valid_name(name: &str) -> bool {
    !name.is_empty() && name.chars().count() <= MAX_NAME && !name.chars().any(char::is_control)
}

fn valid_url(url: &str) -> bool {
    !url.is_empty() && url.len() <= MAX_URL && !url.chars().any(char::is_control)
}

type Answer = Result<Value, (u16, String)>;

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services notify");
        return 2;
    }
    let cache = host(CACHE);
    let shared = host(SHARED);
    let store = Arc::new(Store::open(host(DESTINATIONS), &shared::was(&shared)));
    let courier = Arc::new(Courier::new(Arc::clone(&store), cache.clone()));
    let follower = Arc::new(Follower::new(Arc::clone(&store), Arc::clone(&courier), &cache));
    let address = vo_common::net::local(LISTEN);
    let destinations = Destinations {
        store: Arc::clone(&store),
        follower: Arc::clone(&follower),
    };
    let service = Service {
        address: address.to_string(),
        shared: Shelf::new(destinations, shared),
        store,
        courier: Arc::clone(&courier),
        follower: Arc::clone(&follower),
    };
    let server = match Server::bind(&*address) {
        Ok(server) => server,
        Err(error) => {
            log(&format!("Couldn't listen on {LISTEN}: {error}"));
            return 1;
        }
    };
    std::thread::spawn(move || courier.run());
    std::thread::spawn(move || follower.run());
    log(&format!("Listening on {LISTEN}"));
    let error = server.serve(move |mut request| {
        if share::is_route(request.path()) && request.path() != ALERTS {
            let shared = |kind: &str| (kind == Destinations::KIND).then_some(&service.shared as &dyn Owner);
            return share::serve(request, &service.address, shared);
        }
        let reply = service.answer(&mut request);
        request.respond(reply);
    });
    log(&format!("Stopped listening: {error}"));
    1
}

impl Service {
    fn answer(&self, request: &mut Request) -> Reply {
        let path = request.path().trim_end_matches('/').to_string();
        if path == ALERTS {
            return self.alerts(request);
        }
        let answer = match (request.method(), path.as_str()) {
            ("GET", "/api/destinations") => Ok(self.destinations()),
            ("GET", "/api/services") => self.courier.helper("services", None).map_err(unavailable),
            ("POST", "/api/save" | "/api/delete" | "/api/test") => ACTION_CHECK
                .check(request)
                .map_err(|error| (error.status, error.message))
                .and_then(|body| match path.as_str() {
                    "/api/save" => self.save(&body),
                    "/api/delete" => self.delete(&body),
                    _ => self.test(&body),
                }),
            ("GET" | "POST", _) => Err((404, "Not found.".into())),
            _ => Err((405, "Method not allowed.".into())),
        };
        match answer {
            Ok(body) => Reply::json(200, &body),
            Err((status, message)) => Reply::error(status, &message),
        }
    }

    /// vo-peers asks for the alerts that hold. Nginx passes `/vo-notify/` to this port too, so a request must be sent
    /// to the loopback address itself, as [`share::serve`] checks for the other calls.
    fn alerts(&self, request: &Request) -> Reply {
        let host = request.header("Host").unwrap_or("");
        if host != self.address || !websocket::same_origin(request.header("Origin").unwrap_or(""), host) {
            return Reply::error(403, "Only this printer's own services ask here.");
        }
        let since = request.query().and_then(|query| query.strip_prefix("since="));
        Reply::json(200, &self.follower.alerts(since))
    }

    fn destinations(&self) -> Value {
        let shown: Vec<Value> = self
            .store
            .all()
            .iter()
            .map(|destination| {
                let mut value = destination.shown();
                value["last"] = self.courier.last(destination.id);
                value
            })
            .collect();
        json!({"destinations": shown, "max": MAX_DESTINATIONS})
    }

    fn find(&self, body: &Map<String, Value>) -> Result<Destination, (u16, String)> {
        body.get("id")
            .and_then(Value::as_u64)
            .and_then(|id| self.store.get(id))
            .ok_or_else(|| (404, "This notification service was removed.".into()))
    }

    fn save(&self, body: &Map<String, Value>) -> Answer {
        let wrong = |message: &str| (400, message.to_string());
        let name = body
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_string();
        if !valid_name(&name) {
            return Err(wrong("Give it a name of up to 60 characters."));
        }
        let kinds = body
            .get("events")
            .and_then(store::kinds)
            .ok_or_else(|| wrong("Unknown events."))?;
        let photo = body.get("photo").and_then(Value::as_bool).unwrap_or(false);
        let known = match body.get("id") {
            None | Some(Value::Null) => None,
            Some(_) => Some(self.find(body)?),
        };
        if known.is_none() && self.store.all().len() >= MAX_DESTINATIONS {
            return Err(wrong("Remove a notification service before adding another."));
        }
        // What a later release on a paired printer knows of it stays.
        let (later, more) = known.as_ref().map(Destination::unknown).unwrap_or_default();
        let mut destination = match (body.get("url").and_then(Value::as_str).map(str::trim), known) {
            (Some(url), known) if !url.is_empty() => {
                if !valid_url(url) {
                    return Err(wrong("This address is too long."));
                }
                let checked = self
                    .courier
                    .helper("check", Some(&json!({"url": url})))
                    .map_err(unavailable)?;
                if checked["ok"] != json!(true) {
                    return Err((400, checked["error"].as_str().unwrap_or("").to_string()));
                }
                let text = |key: &str| checked[key].as_str().unwrap_or("").to_string();
                Destination {
                    id: known.as_ref().map_or(0, |known| known.id),
                    uuid: known.map_or_else(share::uuid, |known| known.uuid),
                    name: String::new(),
                    url: url.to_string(),
                    service: text("service"),
                    takes_photo: checked["photo"] == json!(true),
                    address: text("address"),
                    events: Vec::new(),
                    photo: false,
                    more,
                }
            }
            (_, Some(known)) => known,
            _ => return Err(wrong("Give the service's address.")),
        };
        destination.name = name;
        destination.pick(&kinds, later);
        destination.photo = photo && destination.takes_photo;
        let id = self
            .store
            .change(|all| match all.iter_mut().find(|known| known.id == destination.id) {
                Some(known) => {
                    *known = destination.clone();
                    known.id
                }
                None => {
                    destination.id = all.iter().map(|known| known.id).max().unwrap_or(0) + 1;
                    all.push(destination.clone());
                    destination.id
                }
            })
            .map_err(unsaved)?;
        self.follower.wanted_changed();
        share::news(Destinations::KIND);
        Ok(json!({"id": id}))
    }

    fn delete(&self, body: &Map<String, Value>) -> Answer {
        let id = self.find(body)?.id;
        self.store
            .change(|all| all.retain(|destination| destination.id != id))
            .map_err(unsaved)?;
        self.follower.wanted_changed();
        share::news(Destinations::KIND);
        Ok(json!({"id": id}))
    }

    fn test(&self, body: &Map<String, Value>) -> Answer {
        let destination = self.find(body)?;
        self.courier
            .test(&destination, &self.follower.voice().test())
            .map(|()| json!({"id": destination.id}))
            .map_err(|error| (502, error))
    }
}

fn unavailable(error: String) -> (u16, String) {
    (503, error)
}

fn unsaved(error: std::io::Error) -> (u16, String) {
    (500, format!("It couldn't be saved: {error}"))
}
