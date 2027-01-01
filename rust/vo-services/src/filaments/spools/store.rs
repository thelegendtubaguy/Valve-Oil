//! The spool database, `printer_data/valve_oil/spools.db` (`schema.sql`), which this service alone reads and writes.
//! What paired printers share of it is in tables of its own ([`shared`]).
//!
//! It is made when missing, and one that can't be read is left as it is, with every call refused until it can be. The
//! connection stays open, since closing it would write the journal into the file each time. Use is saved without
//! waiting for storage, so a power cut can lose the latest. Every other change waits, so a number Klipper has saved
//! is never given out again.

use std::cell::Cell;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BinaryHeap};
use std::ops::Deref;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use rusqlite::{params, Connection, ErrorCode, OpenFlags, OptionalExtension, Row, Transaction, TransactionBehavior};
use serde_json::{json, Map, Value};
use vo_common::jobs::{now_utc, utc};
use vo_common::{lock, pyjson};
use vo_http::websocket::Hub;

use super::density;
use super::shared::{self, Filaments, Rows};
use super::there;
use super::Answer;
use crate::share::{self, Ask, Change, Group, Log};

const SCHEMA: &str = include_str!("schema.sql");
const GRADIENT: &str = "ALTER TABLE filament ADD COLUMN gradient INTEGER NOT NULL DEFAULT 0;";

/// Whole spools, for `row_of`.
macro_rules! spool_where {
    ($rest:literal) => {
        concat!(
            "SELECT s.id, s.start, s.used, s.first, s.last, f.id, f.library, f.vendor, f.name, f.material, f.colors, ",
            "f.gradient FROM spool s CROSS JOIN filament f ON f.id = s.filament WHERE ",
            $rest
        )
    };
}

const SPOOL: &str = spool_where!("s.id = ?1");
const TAGGED: &str = "SELECT s.id FROM tag t CROSS JOIN spool s ON s.id = t.spool WHERE t.uid = ?1";
const CHARGE: &str = "UPDATE spool SET used = used + ?2, first = COALESCE(first, ?3), last = ?3 WHERE id = ?1";
/// The newest spools before a place in the list, which is a last use and an ID.
const PAGE: &str = spool_where!("(s.last, s.id) < (?1, ?2) ORDER BY s.last DESC, s.id DESC LIMIT ?3");
/// One filament's newest spool before a place in the list.
const NEXT_OF_FILAMENT: &str = "SELECT last, id FROM spool WHERE filament = ?1 AND (last, id) < (?2, ?3) \
     ORDER BY last DESC, id DESC LIMIT 1";
const NUMBERED: &str = "SELECT s.last, s.id, s.filament, f.material FROM spool s CROSS JOIN filament f \
     ON f.id = s.filament WHERE s.id = ?1";
const MATERIALS: &str = "SELECT DISTINCT f.material FROM filament f WHERE f.material IS NOT NULL AND (EXISTS \
     (SELECT 1 FROM spool s WHERE s.filament = f.id) OR ?1 AND EXISTS (SELECT 1 FROM there t \
     WHERE t.filament = f.id)) ORDER BY f.material";
/// The colors of every library filament earlier spools have, the last used first.
const COLORS: &str = "SELECT library, colors FROM (SELECT f.library, f.colors, (SELECT s.last FROM spool s \
     WHERE s.filament = f.id AND s.id NOT IN (SELECT spool FROM loose) ORDER BY s.last DESC LIMIT 1) AS newest \
     FROM filament f WHERE f.library IS NOT NULL) WHERE newest IS NOT NULL ORDER BY newest DESC";
pub const DROP_UNUSED_FILAMENT: &str =
    "DELETE FROM filament WHERE id = ?1 AND NOT EXISTS (SELECT 1 FROM spool WHERE filament = ?1) \
     AND NOT EXISTS (SELECT 1 FROM there WHERE filament = ?1)";
pub const DROP_ELSEWHERE: &str =
    "DELETE FROM elsewhere WHERE filament = ?1 AND NOT EXISTS (SELECT 1 FROM filament WHERE id = ?1)";
const SAME_FILAMENT: &str = "SELECT id FROM filament f WHERE vendor IS ?1 AND name IS ?2 AND material IS ?3 \
     AND colors IS ?4 AND library IS ?5 AND (SELECT e.id FROM elsewhere e WHERE e.filament = f.id) IS ?6 \
     AND gradient = ?7 LIMIT 1";

/// Why a call was refused.
#[derive(Debug)]
pub enum Failed {
    /// The request can't be done as sent.
    Bad(String),
    /// No spool has this number.
    Unknown(i64),
    /// The file couldn't be read or written.
    Storage(rusqlite::Error),
}

impl From<rusqlite::Error> for Failed {
    fn from(error: rusqlite::Error) -> Failed {
        Failed::Storage(error)
    }
}

/// A slot's filament as a spool keeps it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Filament {
    /// Its ID in the filament library.
    pub library: Option<String>,
    /// What every printer knows it as, when it is one of a paired printer's that isn't in the library here.
    pub elsewhere: Option<String>,
    pub vendor: Option<String>,
    pub name: Option<String>,
    pub material: Option<String>,
    /// 3 bytes a color.
    pub colors: Vec<u8>,
    /// The colors blend along the filament, rather than running side by side.
    pub gradient: bool,
}

/// What Klipper asks for a slot.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Action {
    Find,
    Start,
    New,
    Give,
    Filament,
}

#[derive(Clone, Debug)]
pub struct SlotRequest {
    pub slot: i64,
    pub action: Action,
    pub spool: Option<i64>,
    pub tag: Option<Vec<u8>>,
    pub filament: Option<Filament>,
}

#[derive(Clone, Copy, Debug)]
pub enum Use {
    /// Millimetres of filament.
    Length(f64),
    /// Milligrams.
    Weight(i64),
}

/// A spool's place in the list of earlier spools, its last use and ID.
pub type Place = (i64, i64);

/// A page of earlier spools.
#[derive(Clone, Debug)]
pub struct Page {
    pub limit: usize,
    /// The spool the page follows.
    pub before: Option<Place>,
    pub search: String,
    pub material: Option<String>,
    /// With what is only in other printers' slots ([`there`]).
    pub there: bool,
}

#[derive(Default)]
struct State {
    connection: Option<Connection>,
    /// Whether the last call failed, so one that keeps failing is logged once.
    failing: bool,
}

pub struct Store {
    path: PathBuf,
    state: Mutex<State>,
    /// Whether a charge may not have reached storage.
    unsaved: AtomicBool,
    log: Log,
    /// The log of the printers' slots.
    slots: Log,
    /// The group the file was last made to follow ([`Store::enter`]).
    entered: Mutex<Option<Group>>,
    /// This printer and those it is paired with.
    group: Box<dyn Fn() -> Group + Send + Sync>,
    /// The `spool` WebSocket's clients, Moonraker, told of every change to a spool as Spoolman does.
    pub hub: Hub,
}

/// The changes a call made, sent once they are saved.
pub type Events = Vec<(&'static str, Value)>;

/// A transaction, with what sharing needs besides.
pub struct Work<'a> {
    transaction: Transaction<'a>,
    pub log: &'a Log,
    pub group: &'a (dyn Fn() -> Group + Send + Sync),
    /// Whether there is something new for the other printers.
    pub sent: Cell<bool>,
}

impl<'a> Deref for Work<'a> {
    type Target = Transaction<'a>;

    fn deref(&self) -> &Transaction<'a> {
        &self.transaction
    }
}

impl Store {
    pub fn new(path: PathBuf) -> Store {
        Store::in_group(path, share::group)
    }

    pub fn in_group(path: PathBuf, group: impl Fn() -> Group + Send + Sync + 'static) -> Store {
        Store {
            path,
            state: Mutex::default(),
            unsaved: AtomicBool::default(),
            log: Log::default(),
            slots: Log::default(),
            entered: Mutex::default(),
            group: Box::new(group),
            // Moonraker sends pings of its own.
            hub: Hub::new(usize::MAX, Duration::MAX),
        }
    }

    /// Run `work` on the open database and send the changes it made, one call at a time.
    fn with<T>(&self, work: impl FnOnce(&mut Connection, &mut Events) -> Result<T, Failed>) -> Result<T, Failed> {
        let mut state = lock(&self.state);
        let mut events = Events::new();
        let result = (|| {
            if state.connection.is_none() {
                *self.entered() = None;
                state.connection = Some(open(&self.path)?);
            }
            work(state.connection.as_mut().expect("just opened"), &mut events)
        })();
        match &result {
            Err(Failed::Storage(error)) => {
                if !state.failing {
                    crate::filaments::log(&format!("Couldn't read or save the spool library: {error}"));
                }
                state.failing = true;
                // The next call opens the file as it is then.
                state.connection = None;
            }
            _ => {
                state.failing = false;
                for (kind, spool) in events {
                    self.hub.send(|| {
                        let date = now_utc();
                        pyjson::dumps(&json!({"type": kind, "resource": "spool", "date": date, "payload": spool}))
                    });
                }
            }
        }
        result
    }

    fn work<'a>(&'a self, connection: &'a mut Connection) -> Result<Work<'a>, Failed> {
        Ok(Work {
            transaction: connection.transaction_with_behavior(TransactionBehavior::Immediate)?,
            log: &self.log,
            group: &*self.group,
            sent: Cell::new(false),
        })
    }

    #[cfg(test)]
    pub fn path(&self) -> &Path {
        &self.path
    }

    fn entered(&self) -> MutexGuard<'_, Option<Group>> {
        lock(&self.entered)
    }

    /// Make the file follow the group, which costs something for each printer and so is done only once the group is
    /// another than before.
    fn enter(&self, work: &Work, group: &Group, filaments: &dyn Filaments) -> Result<(), Failed> {
        if self.entered().as_ref() != Some(group) {
            shared::begin(work, group)?;
            there::follow(work, group, Some(filaments))?;
        }
        Ok(())
    }

    /// Save a change made here, and tell the other printers there is one, of each of the `kinds`.
    fn finish(&self, work: Work, kinds: &[&str]) -> Result<(), Failed> {
        let sent = work.sent.get();
        work.transaction.commit()?;
        if sent {
            kinds.iter().for_each(|kind| share::news(kind));
        }
        Ok(())
    }

    /// [`Store::with`] in a transaction that has reached storage when this returns.
    fn change<T>(&self, work: impl FnOnce(&Work, &mut Events) -> Result<T, Failed>) -> Result<T, Failed> {
        self.with(|connection, events| {
            connection.pragma_update(None, "synchronous", "FULL")?;
            let result = (|| {
                let transaction = self.work(connection)?;
                let answer = work(&transaction, events)?;
                // A spool may have come to a slot or gone from one with it.
                self.finish(transaction, &[super::KIND, super::SLOTS_KIND])?;
                Ok(answer)
            })();
            if result.is_err() {
                events.clear();
            }
            connection.pragma_update(None, "synchronous", "NORMAL")?;
            result
        })
    }

    pub fn spool(&self, id: i64) -> Result<Value, Failed> {
        self.with(|connection, _| spool(connection, shared::number_now(connection, id)?))
    }

    /// Charge a spool for filament used.
    pub fn charge(&self, id: i64, amount: Use, now: i64) -> Result<Value, Failed> {
        self.with(|connection, events| {
            let transaction = self.work(connection)?;
            let id = shared::number_now(&transaction, id)?;
            let used = match amount {
                Use::Weight(milligrams) => milligrams,
                Use::Length(length) => {
                    let spool = spool(&transaction, id)?;
                    density::milligrams(length, spool["filament"]["material"].as_str()).round() as i64
                }
            };
            if used > 0 {
                transaction.prepare_cached(CHARGE)?.execute(params![id, used, now])?;
                shared::charged(&transaction, id)?;
                self.unsaved.store(true, Ordering::Relaxed);
            }
            let spool = spool(&transaction, id)?;
            self.finish(transaction, &[super::KIND])?;
            if used > 0 {
                events.push(("updated", spool.clone()));
            }
            Ok(spool)
        })
    }

    /// Set a spool's starting weight, what's left of it, or both, in milligrams.
    pub fn weigh(&self, id: i64, start: Option<i64>, left: Option<i64>) -> Result<Value, Failed> {
        self.change(|transaction, events| {
            let id = shared::number_now(transaction, id)?;
            shared::before_change(transaction, id)?;
            let (saved, used): (Option<i64>, i64) = transaction
                .query_row("SELECT start, used FROM spool WHERE id = ?1", [id], |row| {
                    Ok((row.get(0)?, row.get(1)?))
                })
                .optional()?
                .ok_or(Failed::Unknown(id))?;
            let start = start
                .or(saved)
                .unwrap_or_else(|| left.unwrap_or(0).saturating_add(used));
            // Below 0 when a join left more than the starting weight.
            let used = left.map_or(used.max(0), |left| start - left);
            if used < 0 {
                return Err(Failed::Bad("What's left is more than the starting weight.".into()));
            }
            transaction.execute(
                "UPDATE spool SET start = ?2, used = ?3 WHERE id = ?1",
                params![id, start, used],
            )?;
            transaction.execute("DELETE FROM loose WHERE spool = ?1", [id])?;
            shared::changed(transaction, id)?;
            let spool = spool(transaction, id)?;
            events.push(("updated", spool.clone()));
            Ok(spool)
        })
    }

    pub fn delete(&self, id: i64) -> Result<(), Failed> {
        self.change(|transaction, events| delete(transaction, shared::number_now(transaction, id)?, events))
    }

    /// The spool a slot has after what Klipper asks, or None.
    pub fn slot(&self, request: &SlotRequest) -> Result<Option<Value>, Failed> {
        self.change(|transaction, events| {
            let spool_now = request
                .spool
                .map(|id| shared::number_now(transaction, id))
                .transpose()?;
            let request = &SlotRequest {
                spool: spool_now,
                ..request.clone()
            };
            let id = match request.action {
                Action::Find => find(transaction, request)?,
                Action::Start => match tagged(transaction, request)? {
                    Some(id) => Some(id),
                    None => Some(start(transaction, request, events)?),
                },
                Action::New => Some(start(transaction, request, events)?),
                Action::Give => Some(give(transaction, request, events)?),
                Action::Filament => change_filament(transaction, request, events)?,
            };
            id.map(|id| spool(transaction, id)).transpose()
        })
    }

    /// Take a filament library ID off every spool's filament, before the library gives it to another filament. `now` is
    /// the ID of the filament it was joined to. A library that doesn't exist or can't be opened has none to take off.
    pub fn forget_filament(&self, library: &str, now: Option<&str>) -> Result<(), Failed> {
        if !self.path.exists() {
            return Ok(());
        }
        let cleared = self.change(|transaction, _| {
            transaction.execute(
                "UPDATE filament SET library = ?2 WHERE library = ?1",
                params![library, now],
            )?;
            Ok(())
        });
        match cleared {
            Err(Failed::Storage(error))
                if !matches!(
                    error.sqlite_error_code(),
                    Some(
                        ErrorCode::DiskFull
                            | ErrorCode::SystemIoFailure
                            | ErrorCode::DatabaseBusy
                            | ErrorCode::DatabaseLocked
                            | ErrorCode::ReadOnly
                    )
                ) =>
            {
                Ok(())
            }
            other => other,
        }
    }

    /// A page of earlier spools, newest use first, and the spool the next page follows.
    pub fn page(&self, page: &Page) -> Result<(Vec<Value>, Option<Place>), Failed> {
        if page.there {
            // Nobody asks for changes once this printer is unpaired or shares no spools, so what was there goes here.
            let group = (self.group)();
            if self.entered().as_ref() != Some(&group) {
                self.change(|work, _| there::follow(work, &group, None))?;
                // What went is found again by the next call that has the filaments.
                *self.entered() = None;
            }
        }
        self.with(|connection, _| {
            let before = page.before.unwrap_or((i64::MAX, i64::MAX));
            // One more than the page, to know whether another follows.
            let wanted = page.limit + 1;
            let mut rows = if page.search.is_empty() && page.material.is_none() {
                let mut rows = connection
                    .prepare_cached(PAGE)?
                    .query_map(params![before.0, before.1, wanted as i64], row_of)?
                    .collect::<Result<Vec<_>, _>>()?;
                if page.there {
                    let there: Vec<Place> = connection
                        .prepare_cached(there::PAGE)?
                        .query_map(params![before.0, before.1, wanted as i64], |row| {
                            Ok((row.get(0)?, row.get(1)?))
                        })?
                        .collect::<Result<_, _>>()?;
                    for place in there {
                        rows.push(row_there(connection, place)?);
                    }
                    rows.sort_by_key(|row| Reverse((row.last, row.id)));
                }
                rows
            } else {
                filtered(connection, page, before, wanted)?
            };
            let more = rows.len() > page.limit;
            rows.truncate(page.limit);
            let next = rows.last().filter(|_| more).map(|row| (row.last, row.id));
            let spools = rows
                .iter()
                .map(|row| {
                    let mut spool = described(connection, row)?;
                    if page.there {
                        let loaded = match row.id < 0 {
                            true => Some(there::loaded(connection, row.id)?),
                            false => there::of_spool(connection, row.id)?,
                        };
                        if let Some(loaded) = loaded {
                            spool["loaded_on"] = loaded;
                        }
                    }
                    Ok::<_, Failed>(spool)
                })
                .collect::<Result<_, _>>()?;
            Ok((spools, next))
        })
    }

    /// The changes another printer hasn't had ([`Log::page`]). A page may be empty with more after it, while the spools
    /// that were there before the sharing are being numbered.
    pub fn changes(&self, ask: &Ask, filaments: &dyn Filaments) -> Result<Value, Failed> {
        self.sharing(filaments, |work, group, _| {
            let page = |ask: &Ask| {
                self.log.page(&Rows(work), &group.me, ask, &mut |item| {
                    let id = item.local.as_deref().and_then(|id| id.parse().ok()).unwrap_or(0);
                    match shared::value(work, id, filaments) {
                        Ok(value) => Ok(value),
                        Err(Failed::Storage(error)) => Err(error),
                        Err(_) => Err(rusqlite::Error::QueryReturnedNoRows),
                    }
                })
            };
            let mut answer = page(ask)?;
            if answer["more"] == json!(false) {
                let given = answer["changes"].as_array().map_or(0, Vec::len);
                let room = ask.limit.unwrap_or(share::MOST_CHANGES).min(share::MOST_CHANGES);
                let more = shared::number(work, (room - given.min(room)) as i64)?;
                if work.sent.replace(false) {
                    answer = page(ask)?;
                }
                if more {
                    answer["more"] = json!(true);
                }
            }
            if self.unsaved.swap(false, Ordering::Relaxed) {
                // A power cut mustn't take back what another printer has been told. Any write that waits for storage
                // takes the charges before it along.
                work.execute("UPDATE run SET ord = ord", [])?;
            }
            Ok(answer)
        })
    }

    /// Run `work` for the printers this one shares with, in a file that follows the group.
    fn sharing(&self, filaments: &dyn Filaments, work: impl FnOnce(&Work, &Group, &mut Events) -> Answer) -> Answer {
        let group = (self.group)();
        let answer = self.change(|transaction, events| {
            self.enter(transaction, &group, filaments)?;
            shared::find_filaments(transaction, filaments)?;
            work(transaction, &group, events)
        })?;
        *self.entered() = Some(group);
        Ok(answer)
    }

    /// The printers' slots another printer hasn't had, with those of this one as they are now: `slots` has the spool
    /// in each, and is None when that isn't known.
    pub fn slots_changes(
        &self,
        ask: &Ask,
        slots: Option<&BTreeMap<i64, i64>>,
        now: i64,
        filaments: &dyn Filaments,
    ) -> Answer {
        self.sharing(filaments, |work, group, _| {
            if let Some(slots) = slots {
                there::told(work, &self.slots, &group.me, slots, now, filaments)?;
            }
            there::page(work, &self.slots, &group.me, ask)
        })
    }

    /// Take the slots of other printers, as [`Store::take`] does spools.
    pub fn slots_take(&self, changes: &[Change], filaments: &dyn Filaments) -> Answer {
        self.sharing(filaments, |work, group, _| {
            let mut taken = 0;
            for change in changes {
                match there::take(work, &self.slots, group, change, filaments) {
                    Ok(new) => taken += usize::from(new),
                    Err(Failed::Bad(message)) => crate::filaments::log(&message),
                    Err(failed) => return Err(failed),
                }
            }
            Ok(json!({"taken": taken, "waiting": 0}))
        })
    }

    /// Take changes from another printer, returning how many had anything new. One that can't be read is left out.
    pub fn take(&self, changes: &[Change], filaments: &dyn Filaments) -> Result<Value, Failed> {
        self.sharing(filaments, |work, _, events| {
            let mut taken = 0;
            for change in changes {
                match shared::take(work, change, filaments, events) {
                    Ok(new) => taken += usize::from(new),
                    Err(Failed::Bad(message)) => crate::filaments::log(&message),
                    Err(failed) => return Err(failed),
                }
            }
            // The others ask this printer in their own time.
            work.sent.set(false);
            Ok(json!({"taken": taken, "waiting": 0}))
        })
    }

    pub fn shares(&self) -> bool {
        (self.group)().shares(super::KIND)
    }

    /// The materials earlier spools have, sorted, and with `there` also those only in other printers' slots.
    pub fn materials(&self, there: bool) -> Result<Vec<String>, Failed> {
        self.with(|connection, _| {
            let mut statement = connection.prepare_cached(MATERIALS)?;
            let materials = statement.query_map([there], |row| row.get(0))?;
            Ok(materials.collect::<Result<_, _>>()?)
        })
    }

    /// The filaments of the library earlier spools have, by ID, each with its spools' colors, the last used first.
    pub fn colors(&self) -> Result<BTreeMap<String, Vec<String>>, Failed> {
        self.with(|connection, _| {
            let mut statement = connection.prepare_cached(COLORS)?;
            let mut rows = statement.query([])?;
            let mut filaments: BTreeMap<String, Vec<String>> = BTreeMap::new();
            while let Some(row) = rows.next()? {
                let bytes: Option<Vec<u8>> = row.get(1)?;
                let colors = filaments.entry(row.get(0)?).or_default();
                for color in super::colors_text(&bytes.unwrap_or_default()) {
                    if colors.len() < super::MAX_LISTED_COLORS && !colors.contains(&color) {
                        colors.push(color);
                    }
                }
            }
            Ok(filaments)
        })
    }
}

/// The database, with its tables made when it has none, as a file that was missing or whose making was cut short.
fn open(path: &Path) -> Result<Connection, rusqlite::Error> {
    let flags = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_CREATE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let connection = Connection::open_with_flags(path, flags)?;
    connection.busy_timeout(Duration::from_millis(5000))?;
    // A charge of a shared spool has more statements than the 16 that are kept otherwise.
    connection.set_prepared_statement_cache_capacity(48);
    // Read first, so a damaged file is refused before anything writes to it.
    let tables: i64 = connection.query_row("SELECT count(*) FROM sqlite_master", [], |row| row.get(0))?;
    connection.query_row("PRAGMA journal_mode = WAL", [], |_| Ok(()))?;
    let schema = if tables == 0 { SCHEMA } else { "" };
    let more = [shared::SCHEMA, there::SCHEMA].join("\n");
    // A file from before gradients.
    let gradient: bool = tables == 0
        || connection.query_row(
            "SELECT EXISTS (SELECT 1 FROM pragma_table_info('filament') WHERE name = 'gradient')",
            [],
            |row| row.get(0),
        )?;
    let added = if gradient { "" } else { GRADIENT };
    connection.execute_batch(&format!("BEGIN IMMEDIATE;\n{schema}\n{added}\n{more}\nCOMMIT;"))?;
    connection.pragma_update(None, "synchronous", "NORMAL")?;
    Ok(connection)
}

/// The spool of the request's tag, None without a tag or when the tag's spool is unknown or deleted.
fn tagged(transaction: &Work, request: &SlotRequest) -> Result<Option<i64>, Failed> {
    let Some(tag) = &request.tag else {
        return Ok(None);
    };
    Ok(transaction
        .prepare_cached(TAGGED)?
        .query_row([tag], |row| row.get(0))
        .optional()?)
}

/// Give the request's tag to a spool, whatever spool had it.
fn take_tag(transaction: &Work, tag: &[u8], id: i64) -> Result<(), Failed> {
    let before = transaction
        .query_row("SELECT spool FROM tag WHERE uid = ?1", [tag], |row| row.get(0))
        .optional()?;
    transaction.execute(
        "INSERT INTO tag (uid, spool) VALUES (?1, ?2) ON CONFLICT (uid) DO UPDATE SET spool = excluded.spool",
        params![tag, id],
    )?;
    transaction.execute("DELETE FROM loose WHERE spool = ?1", [id])?;
    shared::tagged(transaction, tag, id, before)
}

pub fn exists(transaction: &Work, id: i64) -> Result<bool, Failed> {
    Ok(
        transaction.query_row("SELECT EXISTS (SELECT 1 FROM spool WHERE id = ?1)", [id], |row| {
            row.get(0)
        })?,
    )
}

/// The tag's spool. A tag no spool has goes to the slot's untagged one.
fn find(transaction: &Work, request: &SlotRequest) -> Result<Option<i64>, Failed> {
    let Some(tag) = &request.tag else {
        return Err(Failed::Bad("Finding a spool needs its tag.".into()));
    };
    if let Some(id) = tagged(transaction, request)? {
        return Ok(Some(id));
    }
    match request.spool {
        Some(id) if exists(transaction, id)? => {
            take_tag(transaction, tag, id)?;
            Ok(Some(id))
        }
        _ => Ok(None),
    }
}

/// Start a new spool in the slot.
fn start(transaction: &Work, request: &SlotRequest, events: &mut Events) -> Result<i64, Failed> {
    drop_loose(transaction, request.slot, events)?;
    let filament = filament_row(transaction, &request.filament.clone().unwrap_or_default())?;
    transaction.execute("INSERT INTO spool (filament, last) VALUES (?1, 0)", [filament])?;
    let id = transaction.last_insert_rowid();
    match &request.tag {
        Some(tag) => take_tag(transaction, tag, id)?,
        None => keep_loose(transaction, request.slot, id)?,
    }
    events.push(("added", spool(transaction, id)?));
    Ok(id)
}

/// Give the slot an earlier spool, which takes the slot's tag. One with neither a tag nor a weight moves to the slot.
fn give(transaction: &Work, request: &SlotRequest, events: &mut Events) -> Result<i64, Failed> {
    let id = request
        .spool
        .ok_or_else(|| Failed::Bad("Giving a slot a spool needs its number.".into()))?;
    if !exists(transaction, id)? {
        return Err(Failed::Unknown(id));
    }
    if let Some(tag) = &request.tag {
        take_tag(transaction, tag, id)?;
    } else if transaction.execute("DELETE FROM loose WHERE spool = ?1", [id])? > 0 {
        drop_loose(transaction, request.slot, events)?;
        keep_loose(transaction, request.slot, id)?;
    }
    Ok(id)
}

/// Give the slot's spool the slot's filament. A deleted spool leaves the slot without one.
fn change_filament(transaction: &Work, request: &SlotRequest, events: &mut Events) -> Result<Option<i64>, Failed> {
    let id = request
        .spool
        .ok_or_else(|| Failed::Bad("Changing a spool's filament needs its number.".into()))?;
    let Some(before) = transaction
        .query_row("SELECT filament FROM spool WHERE id = ?1", [id], |row| {
            row.get::<_, i64>(0)
        })
        .optional()?
    else {
        return Ok(None);
    };
    let Some(filament) = &request.filament else {
        return Ok(Some(id));
    };
    let after = filament_row(transaction, filament)?;
    if after != before {
        shared::before_change(transaction, id)?;
        transaction.execute("UPDATE spool SET filament = ?2 WHERE id = ?1", [id, after])?;
        transaction.execute(DROP_UNUSED_FILAMENT, [before])?;
        transaction.execute(DROP_ELSEWHERE, [before])?;
        shared::changed(transaction, id)?;
        events.push(("updated", spool(transaction, id)?));
    }
    Ok(Some(id))
}

fn keep_loose(transaction: &Work, slot: i64, id: i64) -> Result<(), Failed> {
    transaction.execute("INSERT INTO loose (slot, spool) VALUES (?1, ?2)", [slot, id])?;
    Ok(())
}

/// Delete the untagged spool with no weight that was last in the slot.
fn drop_loose(transaction: &Work, slot: i64, events: &mut Events) -> Result<(), Failed> {
    let last = transaction
        .query_row("SELECT spool FROM loose WHERE slot = ?1", [slot], |row| row.get(0))
        .optional()?;
    match last {
        Some(id) => delete(transaction, id, events),
        None => Ok(()),
    }
}

fn delete(transaction: &Work, id: i64, events: &mut Events) -> Result<(), Failed> {
    drop_spool(transaction, id, events)?;
    shared::deleted(transaction, id)
}

/// Take a spool out of the library here.
pub fn drop_spool(transaction: &Work, id: i64, events: &mut Events) -> Result<(), Failed> {
    let spool = spool(transaction, id)?;
    transaction.execute("DELETE FROM spool WHERE id = ?1", [id])?;
    transaction.execute("DELETE FROM loose WHERE spool = ?1", [id])?;
    transaction.execute(DROP_UNUSED_FILAMENT, [spool["filament"]["id"].as_i64()])?;
    transaction.execute(DROP_ELSEWHERE, [spool["filament"]["id"].as_i64()])?;
    events.push(("deleted", spool));
    Ok(())
}

/// The row of a filament, added when there is none.
pub fn filament_row(transaction: &Work, filament: &Filament) -> Result<i64, Failed> {
    let Filament {
        library,
        elsewhere,
        vendor,
        name,
        material,
        colors,
        gradient,
    } = filament;
    let known = transaction
        .prepare_cached(SAME_FILAMENT)?
        .query_row(
            params![vendor, name, material, colors, library, elsewhere, gradient],
            |row| row.get(0),
        )
        .optional()?;
    if let Some(id) = known {
        return Ok(id);
    }
    transaction.execute(
        "INSERT INTO filament (vendor, name, material, colors, library, gradient) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
        params![vendor, name, material, colors, library, gradient],
    )?;
    let id = transaction.last_insert_rowid();
    if let Some(elsewhere) = elsewhere {
        transaction.execute(
            "INSERT INTO elsewhere (filament, id) VALUES (?1, ?2)",
            params![id, elsewhere],
        )?;
    }
    Ok(id)
}

/// The newest spools whose number, brand, name, or material the search matches, by taking the newest of each matching
/// filament's in turn.
fn filtered(connection: &Connection, page: &Page, before: Place, wanted: usize) -> Result<Vec<SpoolRow>, Failed> {
    let search = page.search.to_lowercase();
    let words: Vec<&str> = search.split_whitespace().collect();
    let mut next = connection.prepare_cached(NEXT_OF_FILAMENT)?;
    let mut next_there = connection.prepare_cached(there::NEXT_OF_FILAMENT)?;
    let mut newest_of = |there: bool, filament: i64, before: Place| {
        let next = if there { &mut next_there } else { &mut next };
        next.query_row(params![filament, before.0, before.1], |row| {
            Ok((row.get::<_, i64>(0)?, row.get::<_, i64>(1)?))
        })
        .optional()
    };
    // Each filament's newest spool not yet taken: its last use, its ID, and the filament.
    let mut newest: BinaryHeap<(i64, i64, Option<i64>)> = BinaryHeap::new();
    let number = search.trim_start_matches('#').parse::<i64>().ok();
    // The spool with the number here, and those that were started with it on another printer.
    let mut numbers: Vec<i64> = number.into_iter().collect();
    if let Some(number) = number {
        for id in connection
            .prepare_cached(shared::NUMBERED_THERE)?
            .query_map([number], |row| row.get(0))?
        {
            numbers.push(id?);
        }
        numbers.sort_unstable();
        numbers.dedup();
    }
    let mut numbered = Vec::new();
    for id in numbers {
        let found = connection
            .prepare_cached(NUMBERED)?
            .query_row([id], |row| {
                Ok((
                    (row.get::<_, i64>(0)?, row.get::<_, i64>(1)?),
                    row.get::<_, i64>(2)?,
                    row.get::<_, Option<String>>(3)?,
                ))
            })
            .optional()?;
        numbered.extend(
            found.filter(|(place, _, material)| {
                *place < before && (page.material.is_none() || *material == page.material)
            }),
        );
    }
    let mut filaments = connection.prepare_cached("SELECT id, vendor, name, material FROM filament")?;
    let mut rows = filaments.query([])?;
    while let Some(row) = rows.next()? {
        let id: i64 = row.get(0)?;
        let material: Option<String> = row.get(3)?;
        if page.material.is_some() && material != page.material {
            continue;
        }
        let text = [row.get(1)?, row.get(2)?, material]
            .map(Option::<String>::unwrap_or_default)
            .join("\n")
            .to_lowercase();
        if !words.iter().all(|word| text.contains(word)) {
            continue;
        }
        numbered.retain(|(_, filament, _)| *filament != id);
        for there in [false, true].into_iter().filter(|there| page.there || !there) {
            if let Some((last, spool)) = newest_of(there, id, before)? {
                newest.push((last, spool, Some(id)));
            }
        }
    }
    for ((last, id), ..) in numbered {
        newest.push((last, id, None));
    }
    let mut spools = Vec::new();
    while spools.len() < wanted {
        let Some((last, id, filament)) = newest.pop() else {
            break;
        };
        spools.push(match id < 0 {
            true => row_there(connection, (last, id))?,
            false => connection.prepare_cached(SPOOL)?.query_row([id], row_of)?,
        });
        if let Some(filament) = filament {
            if let Some((last, id)) = newest_of(id < 0, filament, (last, id))? {
                newest.push((last, id, Some(filament)));
            }
        }
    }
    Ok(spools)
}

struct SpoolRow {
    id: i64,
    start: Option<i64>,
    used: i64,
    first: Option<i64>,
    last: i64,
    filament_id: i64,
    filament: Filament,
}

fn row_of(row: &Row) -> Result<SpoolRow, rusqlite::Error> {
    Ok(SpoolRow {
        id: row.get(0)?,
        start: row.get(1)?,
        used: row.get(2)?,
        first: row.get(3)?,
        last: row.get(4)?,
        filament_id: row.get(5)?,
        filament: Filament {
            library: row.get(6)?,
            elsewhere: None,
            vendor: row.get(7)?,
            name: row.get(8)?,
            material: row.get(9)?,
            colors: row.get(10)?,
            gradient: row.get(11)?,
        },
    })
}

/// What is only in another printer's slot, as a spool that nothing is known to be used from.
fn row_there(connection: &Connection, (last, id): Place) -> Result<SpoolRow, rusqlite::Error> {
    connection.prepare_cached(there::ROW)?.query_row([id], |row| {
        Ok(SpoolRow {
            id,
            start: None,
            used: 0,
            first: None,
            last,
            filament_id: row.get(1)?,
            filament: Filament {
                library: row.get(2)?,
                elsewhere: None,
                vendor: row.get(3)?,
                name: row.get(4)?,
                material: row.get(5)?,
                colors: row.get(6)?,
                gradient: row.get(7)?,
            },
        })
    })
}

pub fn spool(connection: &Connection, id: i64) -> Result<Value, Failed> {
    let row = connection.prepare_cached(SPOOL)?.query_row([id], row_of).optional()?;
    described(connection, &row.ok_or(Failed::Unknown(id))?)
}

/// A spool with where it was started, if that was another printer.
fn described(connection: &Connection, row: &SpoolRow) -> Result<Value, Failed> {
    let mut spool = row.json();
    if let Some(started) = shared::started_on(connection, row.id)? {
        spool["started_on"] = started;
    }
    Ok(spool)
}

impl SpoolRow {
    /// The spool as Spoolman describes one, without what isn't known.
    fn json(&self) -> Value {
        let grams = |milligrams: i64| milligrams as f64 / 1000.0;
        let registered = utc(self.first.unwrap_or(0));
        let mut spool = json!({"id": self.id, "archived": false, "registered": registered});
        if let Some(first) = self.first {
            spool["first_used"] = json!(utc(first));
            spool["last_used"] = json!(utc(self.last));
        }
        if let Some(start) = self.start {
            spool["initial_weight"] = json!(grams(start));
        }
        spool["used_weight"] = json!(grams(self.used.max(0)));
        if let Some(start) = self.start {
            spool["remaining_weight"] = json!(grams((start - self.used).max(0)));
        }
        let mut filament = Map::new();
        filament.insert("id".into(), json!(self.filament_id));
        filament.insert("registered".into(), json!(registered));
        for (key, text) in [("name", &self.filament.name), ("material", &self.filament.material)] {
            if let Some(text) = text {
                filament.insert(key.into(), json!(text));
            }
        }
        if let Some(vendor) = &self.filament.vendor {
            filament.insert(
                "vendor".into(),
                json!({"id": self.filament_id, "registered": registered, "name": vendor}),
            );
        }
        filament.insert(
            "density".into(),
            json!(density::density(self.filament.material.as_deref())),
        );
        filament.insert("diameter".into(), json!(density::DIAMETER));
        let colors = super::colors_text(&self.filament.colors);
        match &colors[..] {
            [] => {}
            [color] => drop(filament.insert("color_hex".into(), json!(color))),
            _ => {
                // Spoolman's words for colors along the filament and side by side.
                let direction = if self.filament.gradient {
                    "longitudinal"
                } else {
                    "coaxial"
                };
                filament.insert("multi_color_hexes".into(), json!(colors.join(",")));
                filament.insert("multi_color_direction".into(), json!(direction));
            }
        }
        if let Some(library) = &self.filament.library {
            filament.insert("external_id".into(), json!(library));
        }
        spool["filament"] = Value::Object(filament);
        spool
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::filaments::library::tests::temp;
    use std::fs;

    fn store(name: &str) -> Store {
        Store::new(temp(name).join("spools.db"))
    }

    fn filament(name: &str, material: &str) -> Filament {
        Filament {
            library: None,
            elsewhere: None,
            vendor: Some("Acme".into()),
            name: Some(name.into()),
            material: Some(material.into()),
            colors: vec![255, 0, 0],
            gradient: false,
        }
    }

    /// A tagged spool of `filament`, last used at `last`.
    fn used(store: &Store, tag: u32, filament: Filament, last: i64) -> i64 {
        let request = SlotRequest {
            slot: 0,
            action: Action::New,
            spool: None,
            tag: Some(tag.to_be_bytes().to_vec()),
            filament: Some(filament),
        };
        let id = store.slot(&request).unwrap().unwrap()["id"].as_i64().unwrap();
        store.charge(id, Use::Weight(1000), last).unwrap();
        id
    }

    /// Every page's IDs, `limit` at a time.
    fn pages(store: &Store, limit: usize, search: &str, material: Option<&str>) -> Vec<Vec<i64>> {
        let mut out = Vec::new();
        let mut before = None;
        loop {
            let (spools, next) = store
                .page(&Page {
                    limit,
                    before,
                    search: search.into(),
                    material: material.map(str::to_string),
                    there: false,
                })
                .unwrap();
            out.push(spools.iter().map(|spool| spool["id"].as_i64().unwrap()).collect());
            if next.is_none() {
                return out;
            }
            before = next;
        }
    }

    #[test]
    fn pages_follow_each_other_newest_use_first() {
        let store = store("spools-pages");
        // Two pairs last used in the same second, and one never used.
        for (tag, last) in [(1, 50), (2, 70), (3, 50), (4, 90), (5, 70)] {
            used(&store, tag, filament(if tag < 3 { "Red" } else { "Blue" }, "PLA"), last);
        }
        let unused = SlotRequest {
            slot: 0,
            action: Action::New,
            spool: None,
            tag: Some(vec![9; 7]),
            filament: Some(filament("Blue", "PLA")),
        };
        store.slot(&unused).unwrap();
        assert_eq!(pages(&store, 2, "", None), [vec![4, 5], vec![2, 3], vec![1, 6]]);
        assert_eq!(pages(&store, 6, "", None), [vec![4, 5, 2, 3, 1, 6]]);
        assert_eq!(pages(&store, 4, "acme", None), [vec![4, 5, 2, 3], vec![1, 6]]);
        assert_eq!(pages(&store, 2, "blue", Some("PLA")), [vec![4, 5], vec![3, 6]]);
    }

    #[test]
    fn a_search_matches_a_number_brand_name_or_material() {
        let store = store("spools-search");
        used(&store, 1, filament("Rapido", "PLA"), 10);
        used(&store, 2, filament("Überzug 1", "PETG"), 20);
        used(&store, 3, filament("Rapido", "PETG"), 30);
        let found = |search: &str, material: Option<&str>| pages(&store, 50, search, material).concat();
        assert_eq!(found("rapido", None), [3, 1]);
        assert_eq!(found("ACME petg", None), [3, 2]);
        assert_eq!(found("überzug", None), [2]);
        // Spool 1, and the name with a 1 in it.
        assert_eq!(found("1", None), [2, 1]);
        assert_eq!(found("#3", None), [3]);
        assert_eq!(found("1", Some("PLA")), [1]);
        assert_eq!(found("", Some("PETG")), [3, 2]);
        assert_eq!(found("nothing", None), [] as [i64; 0]);
        assert_eq!(pages(&store, 1, "1", None), [[2], [1]]);
        assert_eq!(store.materials(false).unwrap(), ["PETG", "PLA"]);
        store.delete(1).unwrap();
        assert_eq!(store.materials(false).unwrap(), ["PETG"]);
    }

    #[test]
    fn each_library_filament_has_its_spools_colors() {
        let store = store("spools-colors");
        let of = |library: Option<&str>, colors: &[u8]| Filament {
            library: library.map(str::to_string),
            colors: colors.to_vec(),
            ..filament("Red", "PLA")
        };
        assert!(store.colors().unwrap().is_empty());
        let first = used(&store, 1, of(Some("QFA01"), &[255, 0, 0]), 10);
        used(&store, 2, of(Some("QFA01"), &[0, 0, 255, 255, 0, 0]), 30);
        used(&store, 3, of(Some("QFA01"), &[0, 255, 0]), 20);
        used(&store, 4, of(Some("QFB02"), &[]), 5);
        // One that isn't in the library.
        used(&store, 5, of(None, &[1, 2, 3]), 40);
        let colors = store.colors().unwrap();
        assert_eq!(colors.keys().collect::<Vec<_>>(), ["QFA01", "QFB02"]);
        assert_eq!(colors["QFA01"], ["0000FF", "FF0000", "00FF00"]);
        assert!(colors["QFB02"].is_empty());
        // The two-color spool still has the deleted one's red.
        store.delete(first).unwrap();
        assert_eq!(store.colors().unwrap(), colors);
        store.delete(4).unwrap();
        assert_eq!(store.colors().unwrap().len(), 1);
    }

    #[test]
    fn a_file_from_before_gradients_keeps_its_spools_and_takes_a_gradient() {
        let store = store("spools-before-gradients");
        let earlier = SCHEMA.replace(",\n                       gradient INTEGER NOT NULL DEFAULT 0);", ");");
        assert_ne!(earlier, SCHEMA);
        fs::create_dir_all(store.path.parent().unwrap()).unwrap();
        let before = Connection::open(&store.path).unwrap();
        before.execute_batch(&earlier).unwrap();
        before
            .execute_batch(
                "INSERT INTO filament (id, name, material, colors) VALUES (1, 'Silk', 'PLA', X'000000A34342');
                 INSERT INTO spool (id, filament, last) VALUES (1, 1, 5);",
            )
            .unwrap();
        drop(before);
        let look = |store: &Store| store.spool(1).unwrap()["filament"].clone();
        assert_eq!(look(&store)["multi_color_hexes"], "000000,A34342");
        assert_eq!(look(&store)["multi_color_direction"], "coaxial");
        let blended = Filament {
            library: None,
            elsewhere: None,
            vendor: None,
            name: Some("Silk".into()),
            material: Some("PLA".into()),
            colors: vec![0, 0, 0, 0xA3, 0x43, 0x42],
            gradient: true,
        };
        let request = SlotRequest {
            slot: 1,
            action: Action::Filament,
            spool: Some(1),
            tag: None,
            filament: Some(blended),
        };
        store.slot(&request).unwrap();
        // And again from the file.
        let again = Store::new(store.path.clone());
        assert_eq!(look(&again)["multi_color_direction"], "longitudinal");
        assert_eq!(look(&again)["multi_color_hexes"], "000000,A34342");
    }

    #[test]
    fn a_file_that_cant_be_read_is_left_as_it_is() {
        let store = store("spools-damaged");
        fs::write(&store.path, vec![b'x'; 9000]).unwrap();
        assert!(matches!(store.spool(1), Err(Failed::Storage(_))));
        assert!(matches!(store.delete(1), Err(Failed::Storage(_))));
        assert!(store.forget_filament("QFJ00", None).is_ok());
        assert_eq!(fs::read(&store.path).unwrap(), vec![b'x'; 9000]);
        // Once it is gone, a new one is made without a restart.
        fs::remove_file(&store.path).unwrap();
        assert!(matches!(store.spool(1), Err(Failed::Unknown(1))));
        assert_eq!(used(&store, 1, filament("Red", "PLA"), 10), 1);
    }

    #[test]
    fn a_file_whose_making_was_cut_short_gets_its_tables() {
        let store = store("spools-empty");
        fs::write(&store.path, "").unwrap();
        assert_eq!(used(&store, 1, filament("Red", "PLA"), 10), 1);
    }

    #[test]
    fn another_opening_finds_every_spool() {
        let store = store("spools-reopen");
        used(&store, 1, filament("Red", "PLA"), 10);
        let again = Store::new(store.path.clone());
        assert_eq!(again.spool(1).unwrap(), store.spool(1).unwrap());
    }

    #[test]
    fn no_query_reads_every_spool_or_tag() {
        let store = store("spools-plans");
        let queries = [
            SPOOL,
            TAGGED,
            CHARGE,
            PAGE,
            NEXT_OF_FILAMENT,
            NUMBERED,
            MATERIALS,
            DROP_UNUSED_FILAMENT,
            SAME_FILAMENT,
            DROP_ELSEWHERE,
            shared::ME,
            shared::NEXT,
            shared::LOG_STATE,
            shared::LOG_ITEM,
            shared::LOG_PUT,
            shared::SHARED,
            shared::PARTS,
            shared::COUNTS,
            shared::PART,
            shared::CLAIM,
            shared::NUMBERED_THERE,
            shared::STARTED_ON,
            shared::NEXT_TAGS,
            shared::NEXT_SPOOLS,
            there::WHERE,
            there::PAGE,
            there::NEXT_OF_FILAMENT,
            there::ROW,
            there::OF_PRINTER,
        ];
        store
            .with(|connection, _| {
                for query in queries {
                    let mut statement = connection.prepare(&format!("EXPLAIN QUERY PLAN {query}"))?;
                    let parameters = vec![0i64; statement.parameter_count()];
                    let steps: Vec<String> = statement
                        .query_map(rusqlite::params_from_iter(parameters), |row| row.get(3))?
                        .collect::<Result<_, _>>()?;
                    for step in &steps {
                        let table = step.strip_prefix("SCAN ").and_then(|rest| rest.split(' ').next());
                        assert!(
                            matches!(table, None | Some("f" | "loose" | "sharing" | "run")),
                            "{query}\n{steps:#?}"
                        );
                        // Sorting would read every row first.
                        assert!(
                            query == MATERIALS || !step.contains("TEMP B-TREE"),
                            "{query}\n{steps:#?}"
                        );
                    }
                }
                Ok(())
            })
            .unwrap();
    }

    #[test]
    fn a_spool_takes_at_most_100_bytes() {
        const SPOOLS: i64 = 100_000;
        let store = store("spools-size");
        // Tags and last uses in no order, as they come, so the indexes' pages fill as they do on a printer.
        let mixed = |value: i64| (value as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        let bytes = store
            .change(|transaction, _| {
                for name in 0..500 {
                    filament_row(transaction, &filament(&format!("PLA Rapido {name}"), "PLA"))?;
                }
                let mut spool = transaction.prepare(
                    "INSERT INTO spool (filament, start, used, first, last) VALUES (?1, 1000000, ?2, ?3, ?4)",
                )?;
                let mut tag = transaction.prepare("INSERT INTO tag (uid, spool) VALUES (?1, ?2)")?;
                for id in 1..=SPOOLS {
                    let mix = mixed(id);
                    let first = 1_800_000_000 + (mix % 100_000_000) as i64;
                    spool.execute(params![
                        1 + (mix % 500) as i64,
                        (mix % 900_000) as i64,
                        first,
                        first + 5000
                    ])?;
                    tag.execute(params![&mix.to_be_bytes()[..7], id])?;
                }
                Ok(transaction.query_row(
                    "SELECT page_count * page_size FROM pragma_page_count, pragma_page_size",
                    [],
                    |row| row.get::<_, i64>(0),
                )?)
            })
            .unwrap();
        assert!(bytes / SPOOLS <= 100, "{} bytes a spool", bytes / SPOOLS);
    }
}
