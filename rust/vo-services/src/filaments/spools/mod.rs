//! The spool library (openspec/changes/archive/2026-12-27-add-spool-library/design.md): the spools the printer has had, and how much was
//! used from each. It answers the part of Spoolman's API that Moonraker's Spoolman component and Valve Oil's UIs use,
//! under `/spools/api/v1/`, with a spool in Spoolman's shape.
//!
//! - `GET spool/<id>`, `PUT spool/<id>/use`, `PATCH spool/<id>`, and `DELETE spool/<id>`: one spool.
//! - `GET spool?limit=&before=&search=&material=`: a page of earlier spools. `GET material`: the materials they have.
//!   With `there=1` both have what is only in paired printers' slots too, with an ID below 0, and `loaded_on` says which
//!   printer has a spool in which slot ([`there`]).
//!   `GET color`: the filament library's filaments they have, each with its spools' colors.
//! - `POST spool/slot`: Klipper asks for the spool of a slot.
//! - WebSocket `spool`: every change ([`events`]).
//!
//! `/share/v1/spools/` gives and takes the changes of paired printers, for vo-peers alone ([`crate::share`],
//! [`Sharing`]).
//!
//! Only Moonraker asks here, and the UIs through it. Nginx passes `/vo-filaments/` to this port too, so a request must
//! be sent to the loopback address itself.

mod density;
mod events;
mod shared;
mod store;
mod there;

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::{Connection, OptionalExtension};
use serde_json::{json, Map, Value};
use vo_http::{websocket, Reply, Request};

use crate::share::sqlite::{self, Rows};
use crate::share::{self, Ask, Change, Owner, Refused, Table};
use store::{Action, Failed, Filament, Page, SlotRequest, Store, Use};

const PREFIX: &str = "/spools/";
/// What spools are among what paired printers share.
pub const KIND: &str = "spools";
pub const SLOTS_KIND: &str = there::KIND;
/// What every printer knows a filament of Valve Oil's by, before its ID.
const SHIPPED: &str = "shipped:";
const MAX_BODY: usize = 64 * 1024;
/// The Box's 16 slots, and 16 for the external spool.
const LAST_SLOT: i64 = 16;
const DEFAULT_LIMIT: usize = 50;
const MAX_LIMIT: usize = 200;
/// The heaviest spool and the most use taken, in grams.
const MAX_GRAMS: f64 = 1_000_000.0;
/// The longest brand, name, or material kept.
const MAX_TEXT: usize = 100;
/// The most colors kept for a filament.
const MAX_COLORS: usize = 16;
/// The most colors a filament's spools are listed with.
const MAX_LISTED_COLORS: usize = 64;

pub type Answer = Result<Value, Failed>;

/// Whether a path is the spool library's.
pub fn is_route(path: &str) -> bool {
    path.trim_start_matches('/').starts_with(PREFIX.trim_start_matches('/'))
}

pub struct Spools {
    store: Store,
    /// The `Host` of a request sent to the service itself.
    address: String,
}

impl Spools {
    pub fn new(database: PathBuf, address: &str) -> Spools {
        Spools {
            store: Store::new(database),
            address: address.to_string(),
        }
    }

    /// Answer a request. `described` gives a filament library filament's name, vendor, and type, with a hold that
    /// keeps its ID its own until the spool has it.
    pub fn serve<Hold>(
        &self,
        mut request: Request,
        described: impl FnOnce(&str) -> (Option<[Option<String>; 3]>, Hold),
    ) {
        let host = request.header("Host").unwrap_or("");
        if host != self.address || !websocket::same_origin(request.header("Origin").unwrap_or(""), host) {
            return request.respond(refusal(403, "The spool library answers only Moonraker."));
        }
        let path = request.path().to_string();
        let route: Vec<&str> = path.split('/').filter(|part| !part.is_empty()).collect();
        let ["spools", "api", "v1", route @ ..] = &route[..] else {
            return request.respond(refusal(404, "Not found."));
        };
        if (request.method(), route) == ("GET", &["spool"]) && request.header("Upgrade").is_some() {
            // Moonraker then sees a library whose file can't be read as one that's away, and Fluidd asks it for nothing.
            if let Err(Failed::Storage(error)) = self.store.spool(0) {
                return request.respond(unsaved(&error));
            }
            if let Some(connection) = request.websocket() {
                self.store.hub.serve(connection);
            }
            return;
        }
        let method = request.method().to_string();
        let query = parameters(request.query().unwrap_or(""));
        let body = match method.as_str() {
            "GET" | "DELETE" => Ok(Map::new()),
            _ => object(&mut request),
        };
        let answer = body.and_then(|body| match (method.as_str(), route) {
            ("GET", ["info"]) => Ok(Some(json!({"version": env!("CARGO_PKG_VERSION")}))),
            ("GET", ["material"]) => Ok(Some(json!(self.store.materials(asks_there(&query))?))),
            ("GET", ["color"]) => Ok(Some(json!(self.store.colors()?))),
            ("GET", ["spool"]) => self.page(&query).map(Some),
            ("POST", ["spool", "slot"]) => self.slot(&body, described).map(Some),
            ("GET", ["spool", id]) => self.store.spool(number(id)?).map(Some),
            ("PATCH", ["spool", id]) => self.weigh(number(id)?, &body).map(Some),
            ("DELETE", ["spool", id]) => {
                self.store.delete(number(id)?)?;
                Ok(Some(json!({"message": "Success"})))
            }
            ("PUT", ["spool", id, "use"]) => self.charge(number(id)?, &body).map(Some),
            _ => Ok(None),
        });
        request.respond(match answer {
            Ok(Some(body)) => Reply::json(200, &body),
            Ok(None) => refusal(404, "Not found."),
            Err(Failed::Bad(message)) => refusal(400, &message),
            Err(Failed::Unknown(id)) => refusal(404, &format!("Spool {id} isn't in the library.")),
            Err(Failed::Storage(error)) => unsaved(&error),
        });
    }

    #[cfg(test)]
    pub fn kept(&self, id: i64) -> Answer {
        self.store.spool(id)
    }

    /// Take a filament library ID off the spools, before the library gives it to another filament. `now` is the ID of the
    /// filament it was joined to.
    pub fn forget_filament(&self, id: &str, now: Option<&str>) -> Result<(), String> {
        self.store.forget_filament(id, now).map_err(|failed| match failed {
            Failed::Storage(error) => format!("the spool library couldn't be saved: {error}"),
            other => format!("{other:?}"),
        })
    }

    fn page(&self, query: &[(String, String)]) -> Answer {
        let value = |name: &str| {
            let found = query.iter().find(|(key, _)| key == name)?;
            Some(found.1.trim()).filter(|value| !value.is_empty())
        };
        let limit = match value("limit") {
            None => DEFAULT_LIMIT,
            Some(text) => match text.parse::<usize>() {
                Ok(limit) if limit > 0 => limit.min(MAX_LIMIT),
                _ => return Err(bad("limit must be a whole number above 0.")),
            },
        };
        let before = match value("before") {
            None => None,
            Some(text) => Some(
                text.split_once('-')
                    .and_then(|(last, id)| Some((last.parse().ok()?, id.parse().ok()?)))
                    .ok_or_else(|| bad("before must be the last page's next."))?,
            ),
        };
        let (spools, next) = self.store.page(&Page {
            limit,
            before,
            search: value("search").unwrap_or("").to_string(),
            material: value("material").map(str::to_string),
            there: asks_there(query),
        })?;
        Ok(json!({"spools": spools, "next": next.map(|(last, id)| format!("{last}-{id}"))}))
    }

    fn charge(&self, id: i64, body: &Map<String, Value>) -> Answer {
        let amount = match (body.get("use_length"), body.get("use_weight")) {
            (Some(length), None) => Use::Length(
                length
                    .as_f64()
                    // A gram of any filament is under a metre.
                    .filter(|length| (0.0..=MAX_GRAMS * 1000.0).contains(length))
                    .ok_or_else(|| bad("use_length must be a length in mm, 0 or more."))?,
            ),
            (None, Some(weight)) => Use::Weight(milligrams("use_weight", weight)?),
            _ => return Err(bad("Expected use_length or use_weight.")),
        };
        self.store.charge(id, amount, now())
    }

    fn weigh(&self, id: i64, body: &Map<String, Value>) -> Answer {
        let weight = |name: &str| body.get(name).map(|value| milligrams(name, value)).transpose();
        let (start, left) = (weight("initial_weight")?, weight("remaining_weight")?);
        if start.is_none() && left.is_none() {
            return Err(bad("Expected initial_weight or remaining_weight."));
        }
        if start == Some(0) {
            return Err(bad("initial_weight must be above 0."));
        }
        self.store.weigh(id, start, left)
    }

    /// `POST spool/slot`.
    pub(super) fn slot<Hold>(
        &self,
        body: &Map<String, Value>,
        described: impl FnOnce(&str) -> (Option<[Option<String>; 3]>, Hold),
    ) -> Answer {
        let given = |name: &str| body.get(name).filter(|value| !value.is_null());
        let action = match given("action").and_then(Value::as_str) {
            Some("find") => Action::Find,
            Some("start") => Action::Start,
            Some("new") => Action::New,
            Some("give") => Action::Give,
            Some("filament") => Action::Filament,
            _ => return Err(bad("action must be find, start, new, give, or filament.")),
        };
        let slot = given("slot")
            .and_then(Value::as_i64)
            .filter(|slot| (0..=LAST_SLOT).contains(slot))
            .ok_or_else(|| bad("slot must be 0 to 16."))?;
        let spool = given("spool")
            .map(|spool| spool.as_i64().ok_or_else(|| bad("spool must be a spool's number.")))
            .transpose()?;
        let tag = given("tag")
            .map(|tag| {
                tag.as_str()
                    .and_then(hex)
                    .filter(|tag| (4..=10).contains(&tag.len()))
                    .ok_or_else(|| bad("tag must be 4 to 10 bytes in hex."))
            })
            .transpose()?;
        let mut filament = given("filament").map(filament).transpose()?;
        let mut _hold = None;
        if let Some(filament) = &mut filament {
            // An ID the filament library doesn't know isn't kept, as the library may give it to another filament.
            if let Some(id) = filament.library.take() {
                let (known, hold) = described(&id);
                _hold = Some(hold);
                if let Some(known) = known {
                    let [name, vendor, material] = known.map(|text| text.as_deref().and_then(kept_text));
                    (filament.name, filament.vendor, filament.material) = (name, vendor, material);
                    filament.library = Some(id);
                }
            }
        }
        let spool = self.store.slot(&SlotRequest {
            slot,
            action,
            spool,
            tag,
            filament,
        })?;
        Ok(json!({ "spool": spool }))
    }
}

/// The spools as paired printers share them. `filaments` gives the filament library for one call, taken before the
/// spools are, as a filament's deletion takes them in that order.
pub struct Sharing<'a, F> {
    pub spools: &'a Spools,
    pub filaments: F,
}

impl<H, F: Fn() -> Library<H>> Sharing<'_, F> {
    fn call(&self, work: impl FnOnce(&Store, &Library<H>) -> Answer) -> share::Answer {
        if !self.spools.store.shares() {
            return Err(Refused(409, "This printer doesn't share its spools.".into()));
        }
        work(&self.spools.store, &(self.filaments)()).map_err(|failed| match failed {
            Failed::Storage(error) => Refused(500, unsaved_message(&error)),
            other => Refused(500, format!("{other:?}")),
        })
    }
}

impl<H, F: Fn() -> Library<H>> Owner for Sharing<'_, F> {
    fn changes(&self, ask: &Ask) -> share::Answer {
        self.call(|store, filaments| store.changes(ask, filaments))
    }

    fn take(&self, _: &str, changes: &[Change]) -> share::Answer {
        self.call(|store, filaments| store.take(changes, filaments))
    }
}

/// What is in the printers' slots, as paired printers share it. `slots` reads the spool in each slot here.
pub struct SharingSlots<'a, F, S> {
    pub spools: Sharing<'a, F>,
    pub slots: S,
}

impl<H, F: Fn() -> Library<H>, S: Fn() -> Option<BTreeMap<i64, i64>>> Owner for SharingSlots<'_, F, S> {
    fn changes(&self, ask: &Ask) -> share::Answer {
        let slots = (self.slots)();
        self.spools
            .call(|store, filaments| store.slots_changes(ask, slots.as_ref(), now(), filaments))
    }

    fn take(&self, _: &str, changes: &[Change]) -> share::Answer {
        self.spools
            .call(|store, filaments| store.slots_take(changes, filaments))
    }
}

/// The library's spool in each slot, `vo_spool_library_spools` in Klipper's `save_variables` file. None when the file is
/// just being written.
pub fn slot_spools(text: &str) -> Option<BTreeMap<i64, i64>> {
    let mut lines = text.lines().map(str::trim);
    lines.find(|line| line.eq_ignore_ascii_case("[variables]"))?;
    let saved = lines.find_map(|line| {
        let (name, value) = line.split_once(['=', ':'])?;
        name.trim()
            .eq_ignore_ascii_case("vo_spool_library_spools")
            .then_some(value)
    });
    // A Python dict of `'slot3': 17`. 0 is a slot the operator left without a spool.
    let entries = saved.unwrap_or("").trim().trim_matches(['{', '}']).split(',');
    let entry = |entry: &str| {
        let (slot, spool) = entry.split_once(':')?;
        let slot = slot
            .trim()
            .trim_matches(['\'', '"'])
            .strip_prefix("slot")?
            .parse()
            .ok()?;
        let spool = spool.trim().parse().ok().filter(|spool| *spool > 0)?;
        (0..=LAST_SLOT).contains(&slot).then_some((slot, spool))
    };
    Some(entries.filter_map(entry).collect())
}

/// The filament library, None when it can't be opened, with a hold that keeps each filament's ID its own meanwhile.
pub struct Library<H> {
    pub connection: Option<Connection>,
    pub _hold: H,
}

impl<H> Library<H> {
    /// Whether the library here has the ID, and whether that is the operator's own filament.
    fn own(&self, library: &str) -> Option<bool> {
        let origin = "SELECT origin = 'own' FROM merged WHERE id = ?1";
        let own = self.connection.as_ref()?.query_row(origin, [library], |row| row.get(0));
        own.optional().ok().flatten()
    }

    fn items(&self) -> Option<Rows<'_>> {
        self.connection
            .as_ref()
            .filter(|connection| sqlite::exists(connection).unwrap_or(false))
            .map(Rows)
    }
}

impl<H> shared::Filaments for Library<H> {
    fn shared_id(&self, library: &str) -> Option<String> {
        if !self.own(library)? {
            return Some(format!("{SHIPPED}{library}"));
        }
        let items = self.items()?;
        let item = items.local(library).ok()?.into_iter().find(|item| !item.deleted)?;
        // One joined to another filament keeps its ID until no print needs it.
        share::root(&items, &item.id)
            .ok()
            .filter(|id| share::uuid_bytes(id).is_some())
    }

    fn library_id(&self, shared: &str) -> Option<String> {
        if let Some(library) = shared.strip_prefix(SHIPPED) {
            return self.own(library).filter(|own| !own).map(|_| library.to_string());
        }
        let items = self.items()?;
        let item = items.get(&share::root(&items, shared).ok()?).ok()??;
        item.local
            .filter(|library| !item.deleted && self.own(library) == Some(true))
    }
}

/// Whether a request wants what is in paired printers' slots too.
fn asks_there(query: &[(String, String)]) -> bool {
    query.iter().any(|(name, value)| name == "there" && value == "1")
}

fn bad(message: &str) -> Failed {
    Failed::Bad(message.to_string())
}

fn refusal(status: u16, message: &str) -> Reply {
    Reply::json(status, &json!({ "message": message }))
}

fn unsaved(error: &impl std::fmt::Display) -> Reply {
    refusal(500, &unsaved_message(error))
}

fn unsaved_message(error: &impl std::fmt::Display) -> String {
    format!("The spool library couldn't be read or saved: {error}")
}

fn now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |elapsed| elapsed.as_secs() as i64)
}

/// A spool's number from the path.
fn number(text: &str) -> Result<i64, Failed> {
    text.parse().map_err(|_| bad("A spool's number is a whole number."))
}

/// The body's JSON object.
fn object(request: &mut Request) -> Result<Map<String, Value>, Failed> {
    let body = request.body(MAX_BODY).unwrap_or_default();
    match serde_json::from_slice(&body) {
        Ok(Value::Object(object)) => Ok(object),
        _ => Err(bad("Expected a JSON object.")),
    }
}

/// A weight in grams as milligrams.
fn milligrams(name: &str, value: &Value) -> Result<i64, Failed> {
    value
        .as_f64()
        .filter(|grams| (0.0..=MAX_GRAMS).contains(grams))
        .map(|grams| (grams * 1000.0).round() as i64)
        .ok_or_else(|| Failed::Bad(format!("{name} must be a weight in grams, 0 or more.")))
}

/// Text as kept: trimmed and not too long, None when empty.
fn kept_text(text: &str) -> Option<String> {
    let text: String = text.trim().chars().take(MAX_TEXT).collect();
    (!text.is_empty()).then_some(text)
}

fn filament(value: &Value) -> Result<Filament, Failed> {
    let object = value
        .as_object()
        .ok_or_else(|| bad("filament must be an object or null."))?;
    let text = |name: &str| match object.get(name) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(text)) => Ok(kept_text(text)),
        Some(_) => Err(Failed::Bad(format!("filament.{name} must be text or null."))),
    };
    let mut colors = Vec::new();
    match object.get("colors") {
        None | Some(Value::Null) => {}
        Some(Value::Array(list)) if list.len() <= MAX_COLORS => {
            for color in list {
                let color = color.as_str().and_then(hex).filter(|color| color.len() == 3);
                colors.extend(color.ok_or_else(|| bad("filament.colors must be colors such as FF0000."))?);
            }
        }
        Some(_) => return Err(bad("filament.colors must be a list of at most 16 colors.")),
    }
    let gradient = match object.get("gradient") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(gradient)) => *gradient && colors.len() > 3,
        Some(_) => return Err(bad("filament.gradient must be true or false.")),
    };
    Ok(Filament {
        library: text("library")?,
        elsewhere: None,
        vendor: text("vendor")?,
        name: text("name")?,
        material: text("material")?,
        colors,
        gradient,
    })
}

/// A filament's colors as text, from 3 bytes each.
fn colors_text(colors: &[u8]) -> Vec<String> {
    let text = |color: &[u8]| color.iter().map(|byte| format!("{byte:02X}")).collect();
    colors.chunks_exact(3).map(text).collect()
}

fn hex(text: &str) -> Option<Vec<u8>> {
    let digits: Vec<u8> = text
        .chars()
        .map(|digit| digit.to_digit(16).map(|value| value as u8))
        .collect::<Option<_>>()?;
    digits
        .len()
        .is_multiple_of(2)
        .then(|| digits.chunks_exact(2).map(|pair| pair[0] << 4 | pair[1]).collect())
}

/// A query string's names and values, decoded as a form's.
pub fn parameters(query: &str) -> Vec<(String, String)> {
    query
        .split('&')
        .map(|pair| pair.split_once('=').unwrap_or((pair, "")))
        .map(|(name, value)| (decoded(name), decoded(value)))
        .collect()
}

fn decoded(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut at = 0;
    while at < bytes.len() {
        let escaped = text.get(at + 1..at + 3).filter(|_| bytes[at] == b'%').and_then(hex);
        match (bytes[at], escaped) {
            (_, Some(byte)) => {
                out.extend(byte);
                at += 2;
            }
            (b'+', None) => out.push(b' '),
            (byte, None) => out.push(byte),
        }
        at += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpStream;
    use std::sync::Arc;
    use std::time::Duration;

    #[test]
    fn a_filament_is_known_by_its_id_when_valve_oil_ships_it_and_else_by_its_uuid() {
        use shared::Filaments;
        let database = crate::filaments::library::tests::temp("spools-library").join("filaments.db");
        let connection = crate::filaments::library::tests::create(&database);
        let library = || Library {
            connection: Connection::open(&database).ok(),
            _hold: (),
        };
        let names = |id: &str| library().shared_id(id);
        // One of the operator's has no UUID before filaments were shared.
        connection
            .execute_batch(
                "INSERT INTO operator (id, name, entry, origin, position) VALUES ('QFJ00', 'Shop', '{}', 'own', 1), \
                 ('QFJ01', 'Attic', '{}', 'own', 2), ('QFB01', 'Generic PETG', '{}', 'edited', 3);",
            )
            .unwrap();
        assert_eq!((names("QFJ00"), names("QFJ09")), (None, None));
        assert_eq!(names("QFA00").as_deref(), Some("shipped:QFA00"));
        assert_eq!(names("QFB01").as_deref(), Some("shipped:QFB01"));
        assert_eq!(library().library_id("shipped:QFB01").as_deref(), Some("QFB01"));
        assert!(library().library_id("shipped:QFJ00").is_none());

        sqlite::create(&connection).unwrap();
        let (low, high) = (
            "00000000-0000-4000-8000-000000000001",
            "00000000-0000-4000-8000-000000000002",
        );
        let log = share::Log::default();
        for (id, local) in [(low, "QFJ00"), (high, "QFJ01")] {
            let item = share::Item {
                local: Some(local.into()),
                ..share::Item::new(id, Some(json!({})))
            };
            log.change(&mut Rows(&connection), item).unwrap();
        }
        assert_eq!(names("QFJ01").as_deref(), Some(high));
        assert_eq!(library().library_id(high).as_deref(), Some("QFJ01"));
        log.join(&mut Rows(&connection), low, low, high, &mut |_, _| Ok(false))
            .unwrap();
        assert_eq!(names("QFJ01").as_deref(), Some(low));
        assert_eq!(library().library_id(high).as_deref(), Some("QFJ00"));
        let gone = Library {
            connection: None,
            _hold: (),
        };
        assert_eq!((gone.shared_id("QFA00"), gone.library_id(low)), (None, None));
    }

    #[test]
    fn a_printer_that_isnt_paired_shares_nothing() {
        let database = crate::filaments::library::tests::temp("spools-unpaired").join("spools.db");
        let spools = Spools::new(database.clone(), "127.0.0.1:0");
        let sharing = Sharing {
            spools: &spools,
            filaments: || Library {
                connection: None,
                _hold: (),
            },
        };
        assert_eq!(sharing.changes(&Ask::default()).unwrap_err().0, 409);
        assert_eq!(sharing.take("", &[]).unwrap_err().0, 409);
        assert!(!database.exists());
    }

    /// The library served on a port of its own, beside a filament library that knows only QFJ00.
    struct Served {
        port: u16,
        spools: Arc<Spools>,
        database: PathBuf,
    }

    impl Served {
        fn new(name: &str) -> Served {
            let server = vo_http::Server::bind("127.0.0.1:0").unwrap();
            let port = server.port();
            let database = crate::filaments::library::tests::temp(name).join("spools.db");
            let spools = Arc::new(Spools::new(database.clone(), &format!("127.0.0.1:{port}")));
            let serving = Arc::clone(&spools);
            std::thread::spawn(move || {
                server.serve(move |request| {
                    serving.serve(request, |id| {
                        let known = ["PLA Rapido", "QIDI", "PLA"].map(|text| Some(text.to_string()));
                        ((id == "QFJ00").then_some(known), ())
                    })
                })
            });
            Served { port, spools, database }
        }

        fn sent(&self, method: &str, path: &str, headers: &str, body: &str) -> (u16, Value) {
            let mut stream = TcpStream::connect(("127.0.0.1", self.port)).unwrap();
            let request = format!(
                "{method} {path} HTTP/1.1\r\n{headers}Connection: close\r\nContent-Length: {}\r\n\r\n{body}",
                body.len()
            );
            stream.write_all(request.as_bytes()).unwrap();
            let mut answer = String::new();
            stream.read_to_string(&mut answer).unwrap();
            let (head, body) = answer.split_once("\r\n\r\n").unwrap();
            let status = head.split(' ').nth(1).unwrap().parse().unwrap();
            (status, serde_json::from_str(body).unwrap_or_default())
        }

        /// A call as Moonraker sends it.
        fn call(&self, method: &str, path: &str, body: Value) -> (u16, Value) {
            let body = if body.is_null() {
                String::new()
            } else {
                body.to_string()
            };
            let host = format!("Host: 127.0.0.1:{}\r\n", self.port);
            self.sent(method, &format!("/spools/api/v1/{path}"), &host, &body)
        }

        fn get(&self, path: &str) -> Value {
            let (status, body) = self.call("GET", path, Value::Null);
            assert_eq!(status, 200, "{path} {body}");
            body
        }

        /// The number of the spool a slot call answers, None for no spool.
        fn slot(&self, slot: i64, action: &str, spool: Option<i64>, tag: Option<&str>) -> Option<i64> {
            let (status, body) = self.call("POST", "spool/slot", slot_call(slot, action, spool, tag));
            assert_eq!(status, 200, "{body}");
            body["spool"]["id"].as_i64()
        }

        fn listed(&self) -> Vec<i64> {
            let page = self.get("spool");
            let spools = page["spools"].as_array().unwrap();
            spools.iter().map(|spool| spool["id"].as_i64().unwrap()).collect()
        }

        fn status(&self, id: i64) -> u16 {
            self.call("GET", &format!("spool/{id}"), Value::Null).0
        }
    }

    fn slot_call(slot: i64, action: &str, spool: Option<i64>, tag: Option<&str>) -> Value {
        json!({"slot": slot, "action": action, "spool": spool, "tag": tag, "filament":
            {"library": null, "vendor": "Acme", "name": "Red", "material": "PETG", "colors": ["FF0000"]}})
    }

    #[test]
    fn only_requests_to_the_loopback_address_are_answered() {
        let served = Served::new("spools-host");
        let port = served.port;
        for headers in [
            "".to_string(),
            "Host: printer.local\r\n".into(),
            "Host: 127.0.0.1\r\n".into(),
            format!("Host: localhost:{port}\r\n"),
            format!("Host: 127.0.0.1:{port}\r\nOrigin: http://printer.local\r\n"),
        ] {
            for (method, path) in [
                ("GET", "spool"),
                ("DELETE", "spool/1"),
                ("POST", "spool/slot"),
                ("GET", "nothing"),
            ] {
                let (status, body) = served.sent(method, &format!("/spools/api/v1/{path}"), &headers, "{}");
                assert_eq!(status, 403, "{method} {path} {headers}");
                assert!(body["message"].is_string());
            }
        }
        assert_eq!(served.call("GET", "info", Value::Null).0, 200);
        assert_eq!(served.call("GET", "nothing", Value::Null).0, 404);
        assert!(is_route("/spools/api/v1/spool") && is_route("//spools/x") && !is_route("/api/library"));
    }

    #[test]
    fn use_is_counted_in_grams_and_past_the_starting_weight() {
        let served = Served::new("spools-use");
        let (_, body) = served.call(
            "POST",
            "spool/slot",
            json!({"slot": 16, "action": "start", "spool": null, "tag": null,
                "filament": {"library": "QFJ00", "vendor": "x", "name": "x", "material": "x", "colors": ["00ff00", "0000FF"]}}),
        );
        let spool = &body["spool"];
        assert_eq!((&spool["id"], &spool["used_weight"]), (&json!(1), &json!(0.0)));
        assert_eq!(spool["registered"], "1970-01-01T00:00:00Z");
        for unknown in ["first_used", "last_used", "initial_weight", "remaining_weight"] {
            assert!(spool.get(unknown).is_none(), "{unknown}");
        }
        // The filament library's own name, brand, and type.
        let filament = &spool["filament"];
        assert_eq!(filament["name"], "PLA Rapido");
        assert_eq!(filament["vendor"]["name"], "QIDI");
        assert_eq!(
            (&filament["material"], &filament["density"]),
            (&json!("PLA"), &json!(1.24))
        );
        assert_eq!(
            (&filament["external_id"], &filament["diameter"]),
            (&json!("QFJ00"), &json!(1.75))
        );
        assert_eq!(filament["multi_color_hexes"], "00FF00,0000FF");
        assert_eq!(filament["multi_color_direction"], "coaxial");
        assert!(filament.get("color_hex").is_none());

        let (status, spool) = served.call("PUT", "spool/1/use", json!({"use_length": 1000.0}));
        assert_eq!((status, &spool["used_weight"]), (200, &json!(2.983)));
        assert_eq!(spool["first_used"], spool["registered"]);
        assert_eq!(served.call("PATCH", "spool/1", json!({"initial_weight": 10})).0, 200);
        let (_, spool) = served.call("PUT", "spool/1/use", json!({"use_weight": 20}));
        assert_eq!(
            (&spool["used_weight"], &spool["remaining_weight"]),
            (&json!(22.983), &json!(0.0))
        );
        assert_eq!(served.get("spool/1"), spool);

        assert_eq!(served.call("PUT", "spool/7/use", json!({"use_length": 1})).0, 404);
        assert_eq!(served.call("PUT", "spool/7/use", json!({"use_weight": 1})).0, 404);
        for body in [
            json!({}),
            json!({"use_length": -1}),
            json!({"use_length": "1"}),
            json!({"use_length": 1, "use_weight": 1}),
            json!([]),
        ] {
            assert_eq!(served.call("PUT", "spool/1/use", body.clone()).0, 400, "{body}");
        }
    }

    #[test]
    fn weights_are_set_together_or_alone() {
        let served = Served::new("spools-weights");
        served.slot(0, "start", None, None);
        served.call("PUT", "spool/1/use", json!({"use_weight": 100}));
        let weigh = |body: Value| {
            let (status, spool) = served.call("PATCH", "spool/1", body);
            let grams = |name: &str| spool[name].as_f64().unwrap_or(-1.0);
            (
                status,
                grams("initial_weight"),
                grams("used_weight"),
                grams("remaining_weight"),
            )
        };
        // Without a starting weight, what's left makes one with the use so far.
        assert_eq!(weigh(json!({"remaining_weight": 400})), (200, 500.0, 100.0, 400.0));
        assert_eq!(weigh(json!({"remaining_weight": 300})), (200, 500.0, 200.0, 300.0));
        assert_eq!(weigh(json!({"initial_weight": 1000})), (200, 1000.0, 200.0, 800.0));
        assert_eq!(
            weigh(json!({"initial_weight": 750, "remaining_weight": 750.0})),
            (200, 750.0, 0.0, 750.0)
        );
        for refused in [
            json!({"remaining_weight": 751}),
            json!({"initial_weight": 100, "remaining_weight": 101}),
            json!({"initial_weight": 0}),
            json!({"initial_weight": null}),
            json!({}),
        ] {
            assert_eq!(weigh(refused.clone()).0, 400, "{refused}");
        }
        assert_eq!(served.get("spool/1")["remaining_weight"], 750.0);
        assert_eq!(served.call("PATCH", "spool/2", json!({"initial_weight": 1})).0, 404);
    }

    #[test]
    fn a_slot_keeps_at_most_one_untagged_spool_without_a_weight() {
        let served = Served::new("spools-loose");
        assert_eq!(served.slot(0, "start", None, None), Some(1));
        assert_eq!(served.slot(1, "start", None, None), Some(2));
        // Listed while it's the slot's, since it's what the slot counts on.
        assert_eq!(served.listed(), [2, 1]);
        assert_eq!(served.get("color"), json!({}));
        // The slot's next one takes its place, and no other slot's, with a number of its own.
        assert_eq!(served.slot(0, "new", None, None), Some(3));
        assert_eq!((served.status(1), served.status(2)), (404, 200));
        // A weight keeps it.
        served.call("PATCH", "spool/3", json!({"initial_weight": 1000}));
        assert_eq!(served.slot(0, "start", None, None), Some(4));
        assert_eq!(served.listed(), [4, 3, 2]);
        // So does a tag.
        assert_eq!(served.slot(0, "find", Some(4), Some("04AABBCC")), Some(4));
        assert_eq!(served.slot(0, "start", None, None), Some(5));
        assert_eq!(served.listed(), [5, 4, 3, 2]);
        // Given to another slot, it takes that slot's place.
        assert_eq!(served.slot(1, "give", Some(5), None), Some(5));
        assert_eq!(served.status(2), 404);
        assert_eq!(served.slot(0, "start", None, None), Some(6));
        assert_eq!(served.status(5), 200);
        assert_eq!(served.slot(1, "start", None, None), Some(7));
        assert_eq!(served.status(5), 404);
    }

    #[test]
    fn a_tag_leads_to_its_spool_until_another_takes_it() {
        let served = Served::new("spools-tags");
        let tag = Some("04AABBCCDDEEFF");
        // Reading a tag no spool has starts nothing.
        assert_eq!(served.slot(0, "find", None, tag), None);
        assert_eq!(served.slot(0, "find", Some(9), tag), None);
        assert_eq!(served.slot(0, "start", None, tag), Some(1));
        // In any slot, and also when the start is asked again.
        assert_eq!(served.slot(5, "find", None, Some("04aabbccddeeff")), Some(1));
        assert_eq!(served.slot(0, "start", None, tag), Some(1));
        // The tag's spool, not the slot's untagged one.
        assert_eq!(served.slot(2, "start", None, None), Some(2));
        assert_eq!(served.slot(2, "find", Some(2), tag), Some(1));
        // A new spool takes it, and so does an earlier one given to the slot.
        assert_eq!(served.slot(0, "new", None, tag), Some(3));
        assert_eq!(served.slot(0, "find", None, tag), Some(3));
        assert_eq!(served.slot(0, "give", Some(1), tag), Some(1));
        assert_eq!(served.slot(0, "find", None, tag), Some(1));
        // A second tag for the same spool.
        assert_eq!(served.slot(0, "give", Some(1), Some("11223344")), Some(1));
        assert_eq!(served.slot(0, "find", None, tag), Some(1));
        // A deleted spool's tag is unknown, and its number stays unused.
        assert_eq!(served.call("DELETE", "spool/1", Value::Null).1["message"], "Success");
        assert_eq!(served.call("DELETE", "spool/1", Value::Null).0, 404);
        assert_eq!(served.slot(0, "find", None, tag), None);
        assert_eq!(served.call("DELETE", "spool/3", Value::Null).0, 200);
        assert_eq!(served.slot(0, "start", None, tag), Some(4));
        assert_eq!(served.slot(0, "find", None, Some("11223344")), None);
    }

    #[test]
    fn a_slots_filament_change_reaches_its_spool() {
        let served = Served::new("spools-filament");
        served.slot(0, "start", None, None);
        let mut change = slot_call(0, "filament", Some(1), None);
        change["filament"] =
            json!({"library": "QFJ09", "vendor": " Acme ", "name": "Blue", "material": "ABS", "colors": []});
        let (_, body) = served.call("POST", "spool/slot", change.clone());
        let filament = &body["spool"]["filament"];
        assert_eq!(
            (&filament["name"], &filament["vendor"]["name"]),
            (&json!("Blue"), &json!("Acme"))
        );
        assert_eq!(filament["density"], 1.05);
        // The filament library doesn't know QFJ09, and may give it to another filament.
        assert!(filament.get("external_id").is_none());
        // A slot without a filament changes nothing.
        change["filament"] = Value::Null;
        assert_eq!(served.call("POST", "spool/slot", change).1, body);
        // A deleted spool leaves the slot without one.
        assert_eq!(served.slot(0, "filament", Some(8), None), None);
    }

    #[test]
    fn slot_calls_that_cant_be_read_are_refused() {
        let served = Served::new("spools-refused");
        let good = slot_call(0, "find", None, Some("04AABBCC"));
        for (name, value) in [
            ("slot", json!(17)),
            ("slot", json!(null)),
            ("action", json!("drop")),
            ("spool", json!("1")),
            ("tag", json!("04AABB")),
            ("tag", json!("04AABBCCD")),
            ("tag", json!("04AABBCCDDEEFF00112233")),
            ("tag", json!(null)),
            ("filament", json!([])),
            ("filament", json!({"colors": ["red"]})),
            ("filament", json!({"name": 5})),
        ] {
            let mut body = good.clone();
            body[name] = value;
            assert_eq!(served.call("POST", "spool/slot", body.clone()).0, 400, "{body}");
        }
        assert_eq!(
            served.call("POST", "spool/slot", slot_call(0, "give", None, None)).0,
            400
        );
        assert_eq!(
            served.call("POST", "spool/slot", slot_call(0, "give", Some(1), None)).0,
            404
        );
    }

    #[test]
    fn a_page_holds_at_most_200_spools() {
        let served = Served::new("spools-limit");
        for tag in 0..203 {
            served.slot(0, "start", None, Some(&format!("{tag:08X}")));
        }
        let length = |page: &Value| page["spools"].as_array().unwrap().len();
        // Fluidd asks for a spool at a print's start when this answer is a list, as Spoolman's is.
        assert!(served.get("spool").is_object());
        assert_eq!(length(&served.get("spool")), 50);
        let page = served.get("spool?limit=1000");
        assert_eq!(length(&page), 200);
        let next = page["next"].as_str().unwrap();
        let last = served.get(&format!(
            "spool?limit=1000&before={next}&search=acme+r%65d&material=PETG"
        ));
        assert_eq!((length(&last), &last["next"]), (3, &Value::Null));
        for query in ["limit=0", "limit=x", "before=5", "before=a-b"] {
            assert_eq!(
                served.call("GET", &format!("spool?{query}"), Value::Null).0,
                400,
                "{query}"
            );
        }
    }

    #[test]
    fn a_library_that_cant_be_read_says_so() {
        let served = Served::new("spools-unreadable");
        std::fs::write(&served.database, vec![b'x'; 9000]).unwrap();
        for (method, path, body) in [
            ("GET", "spool/1", Value::Null),
            ("GET", "spool", Value::Null),
            ("PUT", "spool/1/use", json!({"use_length": 1})),
            ("POST", "spool/slot", slot_call(0, "start", None, None)),
        ] {
            let (status, body) = served.call(method, path, body);
            assert_eq!(status, 500, "{method} {path} {body}");
            assert!(body["message"].is_string());
        }
        // Moonraker's connection is refused too, so it says the library is away and Fluidd asks it for nothing.
        let upgrade = format!(
            "Host: 127.0.0.1:{}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
             Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n",
            served.port
        );
        assert_eq!(served.sent("GET", "/spools/api/v1/spool", &upgrade, "").0, 500);
    }

    /// A WebSocket client as Moonraker's.
    struct Listener(TcpStream);

    impl Listener {
        fn connect(served: &Served) -> Listener {
            let mut stream = TcpStream::connect(("127.0.0.1", served.port)).unwrap();
            stream.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
            let request = format!(
                "GET /spools/api/v1/spool HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nUpgrade: websocket\r\n\
                 Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\
                 Sec-WebSocket-Version: 13\r\n\r\n",
                served.port
            );
            stream.write_all(request.as_bytes()).unwrap();
            let mut head = Vec::new();
            while !head.ends_with(b"\r\n\r\n") {
                let mut byte = [0];
                stream.read_exact(&mut byte).unwrap();
                head.push(byte[0]);
            }
            assert!(head.starts_with(b"HTTP/1.1 101"));
            let mut listener = Listener(stream);
            // Answered once it is among the clients told of changes.
            listener.send(websocket::OP_PING, b"hi");
            assert_eq!(listener.receive(), (websocket::OP_PONG, b"hi".to_vec()));
            listener
        }

        fn send(&mut self, opcode: u8, payload: &[u8]) {
            let mut frame = vec![0x80 | opcode, 0x80 | payload.len() as u8, 0, 0, 0, 0];
            frame.extend(payload);
            self.0.write_all(&frame).unwrap();
        }

        fn receive(&mut self) -> (u8, Vec<u8>) {
            let mut head = [0; 2];
            self.0.read_exact(&mut head).unwrap();
            let mut length = usize::from(head[1]);
            if length == 126 {
                let mut extended = [0; 2];
                self.0.read_exact(&mut extended).unwrap();
                length = usize::from(u16::from_be_bytes(extended));
            }
            let mut payload = vec![0; length];
            self.0.read_exact(&mut payload).unwrap();
            (head[0] & 0x0F, payload)
        }

        /// The next change's type and spool.
        fn change(&mut self) -> (String, Value) {
            let (opcode, payload) = self.receive();
            assert_eq!(opcode, websocket::OP_TEXT);
            let event: Value = serde_json::from_slice(&payload).unwrap();
            assert_eq!(event["resource"], "spool");
            (event["type"].as_str().unwrap().to_string(), event["payload"].clone())
        }
    }

    #[test]
    fn clients_are_told_of_every_change() {
        let served = Served::new("spools-events");
        let mut listener = Listener::connect(&served);
        served.slot(0, "start", None, None);
        let (kind, spool) = listener.change();
        assert_eq!((kind.as_str(), &spool["id"]), ("added", &json!(1)));
        let (_, charged) = served.call("PUT", "spool/1/use", json!({"use_length": 500}));
        assert_eq!(listener.change(), ("updated".to_string(), charged));
        // Nothing changed.
        served.slot(0, "filament", Some(1), None);
        served.call("PUT", "spool/1/use", json!({"use_length": 0}));
        served.call("PATCH", "spool/1", json!({"remaining_weight": -1}));
        // The slot's next untagged spool takes the first one's place.
        served.slot(0, "start", None, None);
        let (kind, spool) = listener.change();
        assert_eq!((kind.as_str(), &spool["id"]), ("deleted", &json!(1)));
        assert_eq!(listener.change().0, "added");
        listener.send(websocket::OP_CLOSE, &[0x03, 0xE8]);
        assert_eq!(listener.receive(), (websocket::OP_CLOSE, vec![0x03, 0xE8]));
        assert_eq!(listener.0.read(&mut [0; 8]).unwrap(), 0);
    }

    #[test]
    fn a_client_that_stops_reading_is_dropped_and_holds_nothing_up() {
        let served = Served::new("spools-stalled");
        let mut stalled = Listener::connect(&served);
        let mut reading = Listener::connect(&served);
        // Far more than the sockets and the waiting messages hold.
        let spool = json!({"name": "x".repeat(60_000)});
        for _ in 0..1000 {
            served.spools.store.hub.send("updated", spool.clone());
            assert_eq!(reading.change().1, spool);
        }
        let mut rest = Vec::new();
        // Ends, with or without a reset, instead of waiting for more.
        if let Err(error) = stalled.0.read_to_end(&mut rest) {
            assert_eq!(error.kind(), std::io::ErrorKind::ConnectionReset);
        }
        assert!(rest.len() < 1000 * 60_000);
    }
}
