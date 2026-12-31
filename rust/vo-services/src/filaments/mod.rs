//! `vo-services filaments`: Valve Oil's filament library service, run as qidi by vo-filaments.service on
//! 127.0.0.1:7135 behind nginx's `/vo-filaments/`, which authorizes every request through Moonraker. It is the only
//! writer of the library's `operator` table (openspec/changes/add-valve-oil-filament-library/design.md, "Contract").
//!
//! - `GET /api/library`: the merged view with each filament's origin, Valve Oil's values for an edit, the slots
//!   holding it, the migration report, and the next free ID.
//! - `GET /api/qidi.json`: the VO screen's copy's filaments in QIDI's `filament-0.4.json` shape, for Fluidd's pickers:
//!   those the extruder reaches and those saved slots hold ([`library::offered`]).
//! - `POST /api/save`, `/api/delete`, `/api/reset`, and `/api/report/dismiss` change it ([`library`]).
//! - `/spools/api/v1/` is the spool library, for Moonraker alone ([`spools`]).
//! - `GET /api/flows` and below it: what the QIDI Box's flows did ([`flows`]).
//!
//! - `/share/v1/filaments/` gives and takes the changes of paired printers, for vo-peers alone ([`crate::share`],
//!   [`shared`]).
//!
//! After every change, and at start, it writes the copy the VO screen reads ([`follow`]). Each request runs on a thread
//! of its own, and changes are made one at a time.

mod flows;
mod follow;
mod library;
mod shared;
mod spools;

use std::collections::BTreeSet;
use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

use rusqlite::{Transaction, TransactionBehavior};
use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_http::{ActionCheck, Reply, Request, Server};
use vo_moonraker::http::Client;

use flows::Flows;
use follow::{Follower, Inputs};
use library::Refusal;
use spools::Spools;

use crate::share::sqlite::Rows;
use crate::share::{self, Ask, Change, Group, Log, Owner, Table, Verdict};

const LISTEN: &str = "127.0.0.1:7135";
const DATABASE: &str = "/home/qidi/printer_data/valve_oil/filaments.db";
const SPOOLS: &str = "/home/qidi/printer_data/valve_oil/spools.db";
const FLOWS: &str = "/home/qidi/printer_data/valve_oil/box_flows.db";
/// The copy the VO screen reads, in the format of QIDI's `filament-0.4.json`.
const COPY: &str = "/home/qidi/printer_data/valve_oil/qidi-filaments.json";
/// Every ID any release shipped, from the installed package (`installer/filaments/ids.json`).
const REGISTRY: &str = "/home/qidi/valve-oil/installer/filaments/ids.json";
const SAVED_VARIABLES: &str = "/home/qidi/printer_data/config/saved_variables.cfg";
/// The POST check: `X-Valve-Oil: filaments`, same origin, and a JSON object of at most 64 KB.
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "filaments",
    max_body: 64 * 1024,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

pub fn log(message: &str) {
    println!("{message}");
}

struct Paths {
    database: PathBuf,
    copy: PathBuf,
    registry: PathBuf,
    saved_variables: PathBuf,
    group: PathBuf,
}

impl Paths {
    fn printer() -> Paths {
        Paths {
            database: host(DATABASE),
            copy: host(COPY),
            registry: host(REGISTRY),
            saved_variables: host(SAVED_VARIABLES),
            group: host(share::GROUP),
        }
    }
}

struct Service {
    paths: Paths,
    /// Held through each change and the copy's write that follows it.
    writing: Mutex<()>,
    follower: Arc<Follower>,
    spools: Spools,
    flows: Arc<Flows>,
    log: Log,
    /// What the VO screen's copy was last written for, None while the library may be another than it has.
    copied: Mutex<Option<Inputs>>,
    /// Whether a change from another printer may still wait to be taken over. True until the first look.
    waiting: AtomicBool,
    /// Whether the log has what is in the library since this service started.
    noted: AtomicBool,
    /// Whether a print runs or is paused, a command runs, or Moonraker doesn't say.
    busy: fn(&Paths) -> bool,
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services filaments");
        return 2;
    }
    let address = vo_common::net::local(LISTEN);
    let service = Arc::new(Service {
        paths: Paths::printer(),
        writing: Mutex::new(()),
        follower: Arc::new(Follower::new()),
        spools: Spools::new(host(SPOOLS), &address),
        flows: Arc::new(Flows::new(host(FLOWS))),
        log: Log::default(),
        copied: Mutex::default(),
        waiting: AtomicBool::new(true),
        noted: AtomicBool::new(false),
        busy: |_| crate::shares::must_wait(),
    });
    let following = Arc::clone(&service);
    std::thread::Builder::new()
        .name("follow".into())
        .spawn(move || {
            let printer = follow::Host {
                moonraker: Client::new(&vo_common::net::local(vo_moonraker::URL)),
            };
            following.follower.run(&*following, &printer);
        })
        .expect("a thread for the VO screen's copy");
    let flows = Arc::clone(&service.flows);
    std::thread::Builder::new()
        .name("flows".into())
        .spawn(move || flows.follow(host(vo_moonraker::KLIPPER_SOCKET)))
        .expect("a thread for the Box's flows");
    let server = match Server::bind(&*address) {
        Ok(server) => server,
        Err(error) => {
            log(&format!("Couldn't listen on {LISTEN}: {error}"));
            return 1;
        }
    };
    log(&format!("Listening on {LISTEN}"));
    let error = server.serve(move |request| service.serve(request, &address));
    log(&format!("Stopped listening: {error}"));
    1
}

impl Service {
    fn serve(&self, mut request: Request, address: &str) {
        if share::is_route(request.path()) {
            let spools = || spools::Sharing {
                spools: &self.spools,
                filaments: || self.library(),
            };
            let slots = spools::SharingSlots {
                spools: spools(),
                slots: || {
                    let saved = std::fs::read_to_string(&self.paths.saved_variables).ok()?;
                    spools::slot_spools(&saved)
                },
            };
            let spools = spools();
            return share::serve(request, address, |kind| match kind {
                shared::KIND => Some(self as &dyn Owner),
                spools::KIND => Some(&spools),
                spools::SLOTS_KIND => Some(&slots),
                _ => None,
            });
        }
        if spools::is_route(request.path()) {
            return self.spools.serve(request, |id| self.described(id));
        }
        let reply = self.reply(&mut request);
        request.respond(reply);
    }

    /// The library as the shared spools need it, with a hold on its changes. The operator's filaments have their UUIDs
    /// in it.
    fn library(&self) -> spools::Library<MutexGuard<'_, ()>> {
        let connection = self.logged().ok();
        let hold = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        spools::Library {
            connection,
            _hold: hold,
        }
    }

    /// A filament's name, vendor, and type, with a hold on the library's changes, so its ID stays its own until the
    /// hold is dropped. A library that can't be read knows no filament.
    fn described(&self, id: &str) -> (Option<[Option<String>; 3]>, MutexGuard<'_, ()>) {
        let writing = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let described = library::open(&self.paths.database).and_then(|connection| library::described(&connection, id));
        (described.ok().flatten(), writing)
    }

    fn reply(&self, request: &mut Request) -> Reply {
        let route = route(request.path());
        let (status, body) = match request.method() {
            "GET" => {
                if let Some(text) = self.get(&route) {
                    return match text {
                        Ok(text) => {
                            Reply::bytes(200, "application/json", text.into_bytes()).header("Cache-Control", "no-store")
                        }
                        Err(refusal) => {
                            let (status, body) = refusal.answer();
                            Reply::json(status, &body)
                        }
                    };
                }
                if let Some(("flows", rest)) = route.split_first().map(|(first, rest)| (first.as_str(), rest)) {
                    let (status, body) = self.flows.get(rest, &spools::parameters(request.query().unwrap_or("")));
                    return Reply::json(status, &body).header("Cache-Control", "no-store");
                }
                (404, json!({"error": "Not found."}))
            }
            "POST" => match ACTION_CHECK.check(request) {
                Ok(body) => self.post(&route, &body),
                Err(error) => (error.status, json!({"error": error.message})),
            },
            _ => (405, json!({"error": "Method not allowed."})),
        };
        Reply::json(status, &body)
    }

    /// The JSON text of an answer about the library, None for another path.
    fn get(&self, route: &[String]) -> Option<Result<String, Refusal>> {
        if route == ["qidi.json"] {
            return Some(self.qidi_text());
        }
        (route == ["library"]).then(|| {
            let connection = library::open(&self.paths.database)?;
            library::library(&connection, &self.registry(), &self.slots())
        })
    }

    fn post(&self, route: &[String], body: &Map<String, Value>) -> (u16, Value) {
        let route: Vec<&str> = route.iter().map(String::as_str).collect();
        if !matches!(route[..], ["save"] | ["delete"] | ["reset"] | ["report", "dismiss"]) {
            return (404, json!({"error": "Not found."}));
        }
        let changed = self.change(true, |transaction| {
            let slots = self.slots();
            let id = match route[..] {
                ["save"] => library::save(transaction, body, &self.registry())?,
                ["delete"] => library::delete(transaction, body, &slots, |id| self.forget(id, None))?,
                ["reset"] => library::reset(transaction, body)?,
                _ => {
                    library::dismiss_report(transaction)?;
                    return Ok((None, json!({"report": Value::Null})));
                }
            };
            match route[..] {
                ["save"] => {
                    let filament = library::filament(transaction, &slots, &id)?;
                    Ok((Some(id), json!({ "filament": filament })))
                }
                _ => Ok((None, json!({ "id": id }))),
            }
        });
        match changed {
            Ok((body, _)) => {
                share::news(shared::KIND);
                (200, body)
            }
            Err(refusal) => refusal.answer(),
        }
    }

    /// Take an ID off the spools before its filament is deleted, or give them the one it has `now` that it was joined.
    fn forget(&self, id: &str, now: Option<&str>) -> Result<(), Refusal> {
        self.spools.forget_filament(id, now).map_err(Refusal::Unavailable)
    }

    /// Change the library and its log in one transaction, take over what waits when it may be, and write the copy when
    /// that changed the library or the operator did (`local`). `work` also gives the ID the operator saved.
    /// Answers whether something that waited was taken over too.
    fn change<T>(
        &self,
        local: bool,
        work: impl FnOnce(&Transaction) -> Result<(Option<String>, T), Refusal>,
    ) -> Result<(T, bool), Refusal> {
        let waited = self.waiting.load(Ordering::Relaxed);
        // A change that may come from another printer, or one that waits, needs the printer's state. The operator's own
        // is saved whatever the printer does.
        let slots = Some(())
            .filter(|()| waited && !(self.busy)(&self.paths))
            .and_then(|()| self.saved_slots());
        let _writing = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let mut connection = library::open(&self.paths.database)?;
        let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
        let group = Group::read(&self.paths.group);
        let shares = group.shares(shared::KIND);
        if shared::prepare(&transaction)? {
            shared::record(&transaction, &self.log, shares, None)?;
        }
        let (saved, answer) = work(&transaction)?;
        shared::record(&transaction, &self.log, shares, saved.as_deref())?;
        let registry = slots.as_ref().map(|_| self.registry());
        let here = slots
            .as_ref()
            .zip(registry.as_ref())
            .map(|(slots, registry)| shared::Here { slots, registry });
        let settled = shared::settle(&transaction, &self.log, &group.me, here.as_ref(), &mut |id, now| {
            self.forget(id, now)
        })?;
        let waits = !Rows(&transaction).waiting()?.is_empty();
        if local || settled {
            *self.copied() = None;
        }
        transaction.commit()?;
        self.waiting.store(waits, Ordering::Relaxed);
        self.noted.store(true, Ordering::Relaxed);
        if local || settled {
            self.follower
                .copy_written(&self.write_copy(&connection, &self.inputs()));
        }
        Ok((answer, settled))
    }

    /// The copy's inputs now: `max_temp` as the follow thread last read it, and the slots as saved.
    fn inputs(&self) -> Inputs {
        Inputs {
            max_temp: self.follower.max_temp(),
            held: follow::Library::held(self),
        }
    }

    fn copied(&self) -> MutexGuard<'_, Option<Inputs>> {
        self.copied.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The VO screen's copy as it is now: the file, unless it was written for something else.
    fn qidi_text(&self) -> Result<String, Refusal> {
        let inputs = self.inputs();
        let written = self.copied().as_ref() == Some(&inputs);
        if let Some(text) = written
            .then(|| std::fs::read_to_string(&self.paths.copy).ok())
            .flatten()
        {
            return Ok(text);
        }
        let connection = library::open(&self.paths.database)?;
        Ok(library::copy_text(
            library::merged(&connection)?,
            inputs.max_temp,
            &inputs.held,
        ))
    }

    fn write_copy(&self, connection: &rusqlite::Connection, inputs: &Inputs) -> io::Result<()> {
        let filaments = library::merged(connection).map_err(|refusal| io::Error::other(format!("{refusal:?}")))?;
        follow::write_copy(
            &self.paths.copy,
            &library::copy_text(filaments, inputs.max_temp, &inputs.held),
        )?;
        *self.copied() = Some(inputs.clone());
        Ok(())
    }

    /// The IDs every release shipped. Without the file, new IDs skip only those in the library, which is logged once.
    fn registry(&self) -> BTreeSet<String> {
        static LOGGED: AtomicBool = AtomicBool::new(false);
        match vo_common::jobs::read_json(&self.paths.registry, 4 * 1024 * 1024) {
            Some(Value::Object(ids)) => ids.keys().cloned().collect(),
            _ => {
                if !LOGGED.swap(true, Ordering::Relaxed) {
                    log(&format!(
                        "Couldn't read the ID registry {}",
                        self.paths.registry.display()
                    ));
                }
                BTreeSet::new()
            }
        }
    }

    fn slots(&self) -> Vec<(u32, String)> {
        std::fs::read_to_string(&self.paths.saved_variables)
            .map(|text| library::slot_filaments(&text))
            .unwrap_or_default()
    }

    /// The same for a change nobody is there to see: None when the file can't be read, or is just being written.
    fn saved_slots(&self) -> Option<Vec<(u32, String)>> {
        match std::fs::read_to_string(&self.paths.saved_variables) {
            Ok(text) => {
                let whole = text.lines().any(|line| line.trim().eq_ignore_ascii_case("[variables]"));
                whole.then(|| library::slot_filaments(&text))
            }
            Err(error) => (error.kind() == io::ErrorKind::NotFound).then(Vec::new),
        }
    }

    /// Make the log in a library that has none yet, as one put back from an earlier release.
    fn logged(&self) -> Result<rusqlite::Connection, Refusal> {
        let connection = library::open(&self.paths.database)?;
        if !share::sqlite::exists(&connection)? {
            self.change(false, |_| Ok((None, ())))?;
        }
        Ok(connection)
    }
}

impl Owner for Service {
    fn changes(&self, ask: &Ask) -> share::Answer {
        let connection = self.logged().map_err(shared::refused)?;
        // One view of the log and the names, whatever is saved meanwhile.
        let view = connection.unchecked_transaction().map_err(shared::unsaved)?;
        let me = Group::read(&self.paths.group).me;
        let value = &mut |item: &share::Item| shared::value(&view, item);
        self.log.page(&Rows(&view), &me, ask, value).map_err(shared::unsaved)
    }

    fn take(&self, _from: &str, changes: &[Change]) -> share::Answer {
        self.waiting.store(true, Ordering::Relaxed);
        let me = Group::read(&self.paths.group).me;
        let taken = self.change(false, |transaction| {
            Ok((None, shared::take(transaction, &self.log, &me, changes)?))
        });
        let (taken, _) = taken.map_err(shared::refused)?;
        let connection = library::open(&self.paths.database).map_err(shared::refused)?;
        let rows = Rows(&connection);
        let state = rows.state().map_err(shared::unsaved)?;
        let waiting = rows.waiting().map_err(shared::unsaved)?.len();
        Ok(json!({"taken": taken, "waiting": waiting, "log": state.log, "last": state.last}))
    }

    fn questions(&self) -> share::Answer {
        let connection = self.logged().map_err(shared::refused)?;
        let me = Group::read(&self.paths.group).me;
        shared::questions(&connection, &me, &self.slots()).map_err(shared::refused)
    }

    fn answer(&self, answers: &[(String, Verdict)]) -> share::Answer {
        self.waiting.store(true, Ordering::Relaxed);
        let me = Group::read(&self.paths.group).me;
        // A refused answer leaves every one of them unsaved.
        let mut refused = None;
        let answered = self.change(false, |transaction| {
            shared::answer(transaction, &self.log, &me, answers).map_err(|refusal| {
                refused = Some(refusal);
                Refusal::Unavailable(String::new())
            })?;
            Ok((None, ()))
        });
        answered.map_err(|refusal| refused.unwrap_or_else(|| shared::refused(refusal)))?;
        share::news(shared::KIND);
        self.questions()
    }
}

impl follow::Library for Service {
    fn settle(&self) {
        let noted = self.noted.load(Ordering::Relaxed);
        let waits = self.waiting.load(Ordering::Relaxed);
        if noted && (!waits || (self.busy)(&self.paths)) {
            return;
        }
        // A library that can't be opened is tried again in the next round.
        if let Ok((_, true)) = self.change(false, |_| Ok((None, ()))) {
            share::news(shared::KIND);
        }
    }

    fn held(&self) -> BTreeSet<String> {
        self.slots().into_iter().map(|(_, id)| id).collect()
    }

    /// The copy's write at start, after a failed one, or for new inputs, taken between changes.
    fn write_copy(&self, inputs: &Inputs) -> io::Result<()> {
        let _writing = self.writing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let connection =
            library::open(&self.paths.database).map_err(|refusal| io::Error::other(format!("{refusal:?}")))?;
        Service::write_copy(self, &connection, inputs)
    }
}

/// The API path's parts after `api/` (nginx strips its `/vo-filaments/` prefix), without empty ones; none for another
/// path.
fn route(path: &str) -> Vec<String> {
    let mut parts = path.trim_matches('/').split('/');
    if parts.next() != Some("api") {
        return Vec::new();
    }
    parts.filter(|part| !part.is_empty()).map(str::to_string).collect()
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::fs;
    use std::path::Path;

    fn service(name: &str) -> (Service, PathBuf) {
        let dir = printer_data(name);
        (open(&dir), dir)
    }

    /// A folder as an install leaves it, with a slot that has a filament the library lacks.
    pub fn printer_data(name: &str) -> PathBuf {
        let dir = library::tests::temp(name);
        drop(library::tests::create(&dir.join("filaments.db")));
        fs::write(dir.join("ids.json"), r#"{"QFJ00": {"vendor": "Old", "type": "PLA"}}"#).unwrap();
        fs::write(
            dir.join("saved_variables.cfg"),
            "[Variables]\nfilament_slot1 = 'QFJ01'\n",
        )
        .unwrap();
        dir
    }

    /// The service started in such a folder. The printer is busy while a file `busy` is there.
    pub(in crate::filaments) fn open(dir: &Path) -> Service {
        Service {
            paths: Paths {
                database: dir.join("filaments.db"),
                copy: dir.join("qidi-filaments.json"),
                registry: dir.join("ids.json"),
                saved_variables: dir.join("saved_variables.cfg"),
                group: dir.join("group.json"),
            },
            writing: Mutex::new(()),
            follower: Arc::new(Follower::new()),
            spools: Spools::new(dir.join("spools.db"), LISTEN),
            flows: Arc::new(Flows::new(dir.join("box_flows.db"))),
            log: Log::default(),
            copied: Mutex::default(),
            waiting: AtomicBool::new(true),
            noted: AtomicBool::new(false),
            busy: |paths| paths.group.with_file_name("busy").exists(),
        }
    }

    /// An answer about the library as a page reads it.
    fn get(service: &Service, route: &str) -> (u16, Value) {
        match service.get(&[route.to_string()]).unwrap() {
            Ok(text) => (200, serde_json::from_str(&text).unwrap()),
            Err(refusal) => refusal.answer(),
        }
    }

    fn post(service: &Service, route: &[&str], body: Value) -> (u16, Value) {
        let route: Vec<String> = route.iter().map(|part| part.to_string()).collect();
        service.post(&route, body.as_object().unwrap())
    }

    #[test]
    fn routes_are_the_parts_after_api() {
        assert_eq!(route("/api/library"), ["library"]);
        assert_eq!(route("/api/report/dismiss/"), ["report", "dismiss"]);
        assert!(route("/vo-filaments/api/library").is_empty());
    }

    #[test]
    fn a_save_answers_the_filament_and_rewrites_the_copy() {
        let (service, dir) = service("service-save");
        let entry = library::tests::entry("", "Acme", "PLA", [200, 220]);
        let (status, body) = post(
            &service,
            &["save"],
            json!({"id": null, "name": "Acme PLA", "entry": entry}),
        );
        assert_eq!(status, 200, "{body}");
        // QFJ00 is in the registry.
        assert_eq!(body["filament"]["id"], "QFJ01");
        assert_eq!(body["filament"]["origin"], "own");
        assert_eq!(body["filament"]["in_use"], json!(["slot1"]));
        let copy: Value = serde_json::from_str(&fs::read_to_string(dir.join("qidi-filaments.json")).unwrap()).unwrap();
        assert_eq!(copy["Acme PLA"]["filament_id"], "QFJ01");
        assert_eq!(
            service.qidi_text().unwrap(),
            fs::read_to_string(dir.join("qidi-filaments.json")).unwrap()
        );
        // The slot holding it keeps it from being deleted.
        let (status, body) = post(&service, &["delete"], json!({"id": "QFJ01"}));
        assert_eq!((status, body), (409, json!({"error": "in_use", "slots": ["slot1"]})));
        let (status, body) = get(&service, "library");
        assert_eq!(status, 200);
        assert_eq!(body["next_id"], "QFJ02");
    }

    #[test]
    fn qidi_json_and_the_copy_leave_out_what_the_nozzle_cant_reach_unless_a_slot_holds_it() {
        let (service, dir) = service("service-nozzle");
        let names = |text: &str| -> Vec<String> {
            let shape: Value = serde_json::from_str(text).unwrap();
            shape.as_object().unwrap().keys().cloned().collect()
        };
        // max_temp unknown: everything.
        assert_eq!(
            names(&service.qidi_text().unwrap()),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        service.follower.assume_max_temp(315.0);
        assert_eq!(names(&service.qidi_text().unwrap()), ["QIDI PLA Basic", "Generic PETG"]);
        fs::write(
            dir.join("saved_variables.cfg"),
            "[Variables]\nfilament_slot16 = 'QFG05'\n",
        )
        .unwrap();
        assert_eq!(
            names(&service.qidi_text().unwrap()),
            ["QIDI PLA Basic", "Generic PETG", "QIDI PPS-CF"]
        );
        // The copy a change writes is the same, and the library itself keeps everything.
        let entry = library::tests::entry("QFA00", "QIDI", "PLA", [190, 245]);
        let (status, _) = post(
            &service,
            &["save"],
            json!({"id": "QFA00", "name": "QIDI PLA Basic", "entry": entry}),
        );
        assert_eq!(status, 200);
        let copy = fs::read_to_string(dir.join("qidi-filaments.json")).unwrap();
        assert_eq!(copy, service.qidi_text().unwrap());
        fs::write(dir.join("saved_variables.cfg"), "").unwrap();
        assert_eq!(names(&service.qidi_text().unwrap()), ["QIDI PLA Basic", "Generic PETG"]);
        assert_eq!(get(&service, "library").1["filaments"].as_array().unwrap().len(), 3);
    }

    #[test]
    fn qidi_json_is_the_copys_file_only_while_that_is_what_it_would_make() {
        let (service, dir) = service("service-copied");
        let copy = dir.join("qidi-filaments.json");
        let made = || {
            let inputs = service.inputs();
            let filaments = library::merged(&library::open(&service.paths.database).unwrap()).unwrap();
            library::copy_text(filaments, inputs.max_temp, &inputs.held)
        };
        let save = |name: &str| {
            let entry = library::tests::entry("QFA00", "QIDI", "PLA", [190, 240]);
            let body = json!({"id": "QFA00", "name": name, "entry": entry});
            assert_eq!(post(&service, &["save"], body).0, 200);
        };
        assert_eq!(service.qidi_text().unwrap(), made());
        save("Überall PLA");
        let written = fs::read_to_string(&copy).unwrap();
        assert_eq!((service.qidi_text().unwrap(), made()), (written.clone(), written));
        fs::write(&copy, "read from the file").unwrap();
        assert_eq!(service.qidi_text().unwrap(), "read from the file");
        // The nozzle's limit or a slot's filament changed since, or the file is gone.
        service.follower.assume_max_temp(315.0);
        assert_eq!(service.qidi_text().unwrap(), made());
        follow::Library::write_copy(&service, &service.inputs()).unwrap();
        fs::write(&copy, "read from the file").unwrap();
        assert_eq!(service.qidi_text().unwrap(), "read from the file");
        fs::write(
            dir.join("saved_variables.cfg"),
            "[Variables]\nfilament_slot16 = 'QFG05'\n",
        )
        .unwrap();
        assert_eq!(service.qidi_text().unwrap(), made());
        follow::Library::write_copy(&service, &service.inputs()).unwrap();
        fs::remove_file(&copy).unwrap();
        assert_eq!(service.qidi_text().unwrap(), made());
        // A change whose copy couldn't be written.
        follow::Library::write_copy(&service, &service.inputs()).unwrap();
        fs::create_dir(copy.with_extension("json.tmp")).unwrap();
        save("Another PLA");
        assert!(!fs::read_to_string(&copy).unwrap().contains("Another PLA"));
        assert!(made().contains("Another PLA"));
        assert_eq!(service.qidi_text().unwrap(), made());
    }

    #[test]
    fn refusals_answer_the_contracts_errors() {
        let (service, dir) = service("service-refuse");
        let entry = library::tests::entry("QFA00", "QIDI", "PLA", [190, 240]);
        let (status, body) = post(
            &service,
            &["save"],
            json!({"id": "QFA00", "name": "Generic PETG", "entry": entry}),
        );
        assert_eq!((status, body["error"].as_str()), (400, Some("name_taken")));
        let (status, body) = post(&service, &["save"], json!({"id": "QFA00", "name": "x", "entry": []}));
        assert_eq!((status, body["error"].as_str()), (400, Some("invalid")));
        assert_eq!(post(&service, &["delete"], json!({"id": "QFA00"})).0, 400);
        assert_eq!(post(&service, &["nothing"], json!({})).0, 404);
        assert!(service.get(&["nothing".to_string()]).is_none());
        // Nothing changed, so no copy was written.
        assert!(!dir.join("qidi-filaments.json").exists());
        assert_eq!(
            post(&service, &["report", "dismiss"], json!({})),
            (200, json!({"report": null}))
        );
    }

    #[test]
    fn without_a_database_the_library_is_unavailable() {
        let (mut service, dir) = service("service-missing");
        service.paths.database = dir.join("missing.db");
        assert_eq!(get(&service, "library").0, 503);
        assert!(follow::Library::write_copy(&service, &Inputs::default()).is_err());
        assert!(!dir.join("missing.db").exists());
    }

    #[test]
    fn a_deleted_filaments_id_leaves_its_spools_before_another_filament_takes_it() {
        let (service, dir) = service("service-spools");
        fs::write(dir.join("saved_variables.cfg"), "").unwrap();
        let add = |name: &str| {
            let entry = library::tests::entry("", "Acme", "PETG", [220, 250]);
            let (status, body) = post(&service, &["save"], json!({"id": null, "name": name, "entry": entry}));
            assert_eq!(status, 200, "{body}");
            body["filament"]["id"].as_str().unwrap().to_string()
        };
        let id = add("Acme Red");
        let filament =
            |library: &str| json!({"library": library, "vendor": "x", "name": "x", "material": "x", "colors": []});
        let start = |library: &str| {
            let body =
                json!({"slot": 0, "action": "new", "spool": null, "tag": "04AABBCC", "filament": filament(library)});
            let spool = service
                .spools
                .slot(body.as_object().unwrap(), |id| service.described(id))
                .unwrap();
            spool["spool"].clone()
        };
        let spool = start(&id);
        assert_eq!(spool["filament"]["external_id"], json!(id));
        assert_eq!(spool["filament"]["name"], "Acme Red");
        assert_eq!(spool["filament"]["material"], "PETG");
        let kept = || service.spools.kept(spool["id"].as_i64().unwrap()).unwrap()["filament"].clone();
        // Power lost between the two leaves the filament in the library, and the spool finds it by its name.
        service.spools.forget_filament(&id, None).unwrap();
        assert!(kept().get("external_id").is_none());
        assert_eq!(kept()["name"], "Acme Red");
        // A refused deletion takes nothing off.
        let spool = start(&id);
        let kept = || service.spools.kept(spool["id"].as_i64().unwrap()).unwrap()["filament"].clone();
        fs::write(
            dir.join("saved_variables.cfg"),
            format!("[Variables]\nfilament_slot1 = '{id}'\n"),
        )
        .unwrap();
        assert_eq!(post(&service, &["delete"], json!({"id": id})).0, 409);
        assert_eq!(kept()["external_id"], json!(id));
        fs::write(dir.join("saved_variables.cfg"), "").unwrap();
        assert_eq!(post(&service, &["delete"], json!({"id": id})).0, 200);
        assert_eq!(add("Acme Blue"), id);
        assert!(kept().get("external_id").is_none());
        assert_eq!(kept()["name"], "Acme Red");
    }

    #[test]
    fn filaments_can_be_changed_while_the_spools_cant_be_read() {
        let (service, dir) = service("service-spools-damaged");
        fs::write(dir.join("spools.db"), "not a database, and longer than nothing").unwrap();
        fs::write(dir.join("saved_variables.cfg"), "").unwrap();
        let entry = library::tests::entry("", "Acme", "PLA", [200, 220]);
        let (_, body) = post(&service, &["save"], json!({"id": null, "name": "Acme", "entry": entry}));
        let id = body["filament"]["id"].clone();
        assert_eq!(post(&service, &["delete"], json!({ "id": id })).0, 200);
        assert_eq!(get(&service, "library").0, 200);
    }
}
