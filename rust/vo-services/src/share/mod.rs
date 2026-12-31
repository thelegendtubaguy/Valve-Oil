//! What paired printers share of one kind of item, such as filaments or spools (openspec/changes/archive/2026-12-27-pair-printers): the
//! log of its changes and the loopback calls vo-peers gives and takes them by.
//!
//! Each owner of a kind keeps one log, in its own database ([`sqlite`]) or file ([`memory`]), with one row for an item:
//! its last change. The change made last wins, by `order` and then by the printer that made it, and never by a clock.
//! The rows are numbered in the order they were stored, whoever made them, so a printer that asks for what follows the
//! last number it has gets everything new, also what this printer has from a third.
//!
//! An owner changes its items and the log in one transaction. Its value may also have parts that add up rather than
//! replace each other, such as what each printer used from a spool. So it sees every change that arrives, also one
//! that lost, and says whether it stored anything new, which is then passed on.

pub mod list;
pub mod memory;
pub mod shelf;
pub mod sqlite;

use std::cmp::Reverse;
use std::collections::HashMap;
use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;

use serde_json::{json, Value};
use vo_common::{jobs, paths};
use vo_http::{websocket, Reply, Request};
use vo_moonraker::http::Client;

const PREFIX: &str = "/share/v1/";
/// The most changes in one answer, and about how many bytes.
pub const MOST_CHANGES: usize = 200;
const MOST_BYTES: usize = 256 * 1024;
const MAX_BODY: usize = 1024 * 1024;
/// The longest ID and the highest order taken.
const MAX_ID: usize = 100;
const MAX_ORDER: i64 = 1 << 53;
/// How far above the last order a run of the log starts at most. A change made after an earlier copy of a database was
/// put back then doesn't get the order of one made before, which another printer may still have.
const GAP: u64 = 1 << 20;
/// This printer's UUID, the group's printers, and what is shared, which vo-peers writes.
pub const GROUP: &str = "/home/qidi/printer_data/valve_oil/group.json";
/// Where vo-peers hears of a change made on this printer, to tell the others at once.
const PEERS: &str = "http://127.0.0.1:7140";

/// One item's last change, as printers send it.
#[derive(Clone, Debug, PartialEq)]
pub struct Change {
    pub id: String,
    pub order: i64,
    /// The printer that made it.
    pub by: String,
    pub deleted: bool,
    pub value: Value,
}

impl Change {
    /// A change as sent, or None for one that can't be right.
    pub fn parse(change: &Value) -> Option<Change> {
        let id = change["id"].as_str().filter(|id| (1..=MAX_ID).contains(&id.len()))?;
        let change = Change {
            id: id.to_string(),
            order: change["order"]
                .as_i64()
                .filter(|order| (0..=MAX_ORDER).contains(order))?,
            by: change["by"].as_str().filter(|by| is_uuid(by))?.to_string(),
            deleted: change["deleted"].as_bool()?,
            value: change["value"].clone(),
        };
        // The higher ID always gives way, so joins can't go in a circle.
        joined(&change.value)
            .is_none_or(|stays| stays < change.id.as_str())
            .then_some(change)
    }
}

/// The item that stays when `value` is a join.
pub fn joined(value: &Value) -> Option<&str> {
    value.get("joined")?.as_str()
}

/// An item's row in the log.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Item {
    /// Its place in the log.
    pub n: i64,
    pub id: String,
    pub order: i64,
    /// The printer that made the last change, None for this one.
    pub by: Option<String>,
    pub deleted: bool,
    /// The value, or None when the owner makes it from its own tables ([`Log::page`]'s `value`). A join is always here.
    pub value: Option<Value>,
    /// The owner's own name for the item on this printer, such as a filament's `QFJ00`.
    pub local: Option<String>,
    /// Whether the owner still has to take the change over.
    pub waits: bool,
}

impl Item {
    pub fn new(id: &str, value: Option<Value>) -> Item {
        Item {
            id: id.to_string(),
            value,
            ..Item::default()
        }
    }

    pub fn joined(&self) -> Option<&str> {
        joined(self.value.as_ref()?)
    }

    /// The printer that made the last change.
    pub fn by<'a>(&'a self, me: &'a str) -> &'a str {
        self.by.as_deref().unwrap_or(me)
    }
}

/// Where a log is.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct State {
    /// The UUID of its numbering. See [`Log`].
    pub log: String,
    pub last: i64,
    /// The highest order seen.
    pub order: i64,
}

/// A log's rows, kept with the owner's own data.
pub trait Table {
    type Error;
    fn state(&self) -> Result<State, Self::Error>;
    /// The numbering's UUIDs, oldest first, each with the number it began after.
    fn runs(&self) -> Result<Vec<(String, i64)>, Self::Error>;
    /// Begin another numbering after `state.last`.
    fn begin(&mut self, state: &State) -> Result<(), Self::Error>;
    fn get(&self, id: &str) -> Result<Option<Item>, Self::Error>;
    /// The items after a number, in order.
    fn after(&self, n: i64, limit: usize) -> Result<Vec<Item>, Self::Error>;
    /// Store an item at its number in place of its last row, and `order` as the highest seen.
    fn put(&mut self, item: &Item, order: i64) -> Result<(), Self::Error>;
}

/// What another printer asks for.
#[derive(Clone, Debug, Default)]
pub struct Ask {
    pub log: String,
    pub after: i64,
    /// None for as many as fit. 0 asks only where the log is, which costs next to nothing.
    pub limit: Option<usize>,
}

/// A change that arrived, as the owner sees it.
pub struct Arrival<'a> {
    pub change: &'a Change,
    /// Whether it is the item's last change now. One that isn't can still have parts that add up.
    pub newer: bool,
    /// The item to add those to: this one, or the one it was joined to.
    pub stays: &'a str,
}

/// What an owner does with a change that arrives. See [`Log::take`].
pub type Taking<'a, E> = dyn FnMut(&mut Item, &Arrival) -> Result<bool, E> + 'a;

/// A log's writer, one for as long as the service runs.
///
/// A log's numbering has a UUID. After an earlier copy of the file is put back, the same numbers would go to other
/// changes, and a printer that had the first ones would never ask for the second. So the first change after a start,
/// or after the file isn't as this writer left it, begins a numbering with another UUID. The numbers go on, and one
/// from an earlier numbering counts up to where the next began.
#[derive(Default)]
pub struct Log {
    /// The numbering and the number this writer stored last.
    wrote: Mutex<Option<(String, i64)>>,
}

impl Log {
    fn wrote(&self) -> MutexGuard<'_, Option<(String, i64)>> {
        self.wrote.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The log's state, in a numbering of this writer's own.
    fn begun<T: Table>(&self, table: &mut T) -> Result<State, T::Error> {
        let mut state = table.state()?;
        let own = matches!(&*self.wrote(), Some((log, last)) if *log == state.log && *last <= state.last);
        if !own {
            state.log = uuid();
            state.order += (random() % GAP) as i64;
            table.begin(&state)?;
            *self.wrote() = Some((state.log.clone(), state.last));
        }
        Ok(state)
    }

    /// Store an item at the end of the log.
    fn put<T: Table>(&self, table: &mut T, state: &State, item: &mut Item) -> Result<(), T::Error> {
        item.n = state.last + 1;
        table.put(item, state.order.max(item.order))?;
        *self.wrote() = Some((state.log.clone(), item.n));
        Ok(())
    }

    /// Store a change made on this printer: the item with its new value, deletion, `local`, and `waits`.
    pub fn change<T: Table>(&self, table: &mut T, mut item: Item) -> Result<(), T::Error> {
        let state = self.begun(table)?;
        item.order = state.order + 1;
        item.by = None;
        self.put(table, &state, &mut item)
    }

    /// Store an item as deleted here while its kind isn't shared. When it is shared again, printers that have the item
    /// keep it, and this one gets it back, as in a first pairing.
    pub fn delete_unshared<T: Table>(&self, table: &mut T, mut item: Item) -> Result<(), T::Error> {
        let state = self.begun(table)?;
        (item.order, item.by, item.deleted) = (0, None, true);
        self.put(table, &state, &mut item)
    }

    /// Send an item again, whose value got parts that add up. It is no change, so it wins over none.
    pub fn again<T: Table>(&self, table: &mut T, id: &str) -> Result<(), T::Error> {
        let Some(mut item) = table.get(id)? else {
            return Ok(());
        };
        let state = self.begun(table)?;
        self.put(table, &state, &mut item)
    }

    /// Take a change from another printer, and answer whether anything was stored.
    ///
    /// `owner` gets the item as it will be stored, with the change's value when it is the newer one. It stores what is
    /// its own, may set the item's `value` to None, `local`, and `waits`, and answers whether it stored a part that
    /// adds up. It is called a second time when the change shows that two more items are one.
    pub fn take<T: Table>(
        &self,
        table: &mut T,
        me: &str,
        change: &Change,
        owner: &mut Taking<T::Error>,
    ) -> Result<bool, T::Error> {
        let known = table.get(&change.id)?;
        let to = joined(&change.value);
        let newer = known
            .as_ref()
            .is_none_or(|item| rank(to, change.order, &change.by) > rank(item.joined(), item.order, item.by(me)));
        let had = known.as_ref().and_then(Item::joined).map(str::to_string);
        let stays = match to.filter(|_| newer).or(had.as_deref()) {
            Some(id) => root(table, id)?,
            None => change.id.clone(),
        };
        let mut item = known.unwrap_or_else(|| Item::new(&change.id, None));
        if newer {
            item.order = change.order;
            item.by = (change.by != me).then(|| change.by.clone());
            item.deleted = change.deleted;
            item.value = Some(change.value.clone());
        }
        let arrival = Arrival {
            change,
            newer,
            stays: &stays,
        };
        let merged = owner(&mut item, &arrival)?;
        if newer {
            let state = self.begun(table)?;
            self.put(table, &state, &mut item)?;
        }
        if merged && !(newer && stays == change.id) {
            self.again(table, &stays)?;
        }
        // Joined to one item here and to another there, so those two are one as well.
        if let (Some(one), Some(other)) = (had, to) {
            self.join(table, me, &one, other, owner)?;
        }
        Ok(newer || merged)
    }

    /// Join two items for good. The higher ID gives way, so two printers that join them apart agree.
    pub fn join<T: Table>(
        &self,
        table: &mut T,
        me: &str,
        one: &str,
        other: &str,
        owner: &mut Taking<T::Error>,
    ) -> Result<(), T::Error> {
        let (one, other) = (root(table, one)?, root(table, other)?);
        if one == other {
            return Ok(());
        }
        let order = self.begun(table)?.order + 1;
        let change = Change {
            order,
            by: me.to_string(),
            deleted: false,
            value: json!({"joined": (&one).min(&other)}),
            id: one.max(other),
        };
        self.take(table, me, &change, owner).map(|_| ())
    }

    /// The changes after the last one another printer has, with `value` giving the value of each. `from` is the number
    /// the answer follows, which is 0 for a printer that has to start over, and `last` the one to go on from.
    pub fn page<T: Table>(
        &self,
        table: &T,
        me: &str,
        ask: &Ask,
        value: &mut dyn FnMut(&Item) -> Result<Value, T::Error>,
    ) -> Result<Value, T::Error> {
        let state = table.state()?;
        let runs = table.runs()?;
        let from = runs
            .iter()
            .position(|(log, _)| *log == ask.log)
            .map(|at| runs.get(at + 1).map_or(state.last, |(_, began)| *began))
            .filter(|end| (0..=*end).contains(&ask.after))
            .map_or(0, |_| ask.after);
        if ask.limit == Some(0) {
            let more = state.last > from;
            return Ok(json!({"log": state.log, "changes": [], "last": state.last, "more": more, "from": from}));
        }
        let limit = ask.limit.map_or(MOST_CHANGES, |limit| limit.min(MOST_CHANGES));
        let mut items = table.after(from, limit + 1)?;
        let mut more = items.len() > limit;
        items.truncate(limit);
        let (mut last, mut bytes) = (from, 0);
        let mut changes = Vec::new();
        for item in &items {
            let change = json!({"id": item.id, "order": item.order, "by": item.by(me), "deleted": item.deleted,
                                "value": value(item)?});
            bytes += change.to_string().len();
            if bytes > MOST_BYTES && !changes.is_empty() {
                more = true;
                break;
            }
            last = item.n;
            changes.push(change);
        }
        Ok(json!({"log": state.log, "changes": changes, "last": last, "more": more, "from": from}))
    }
}

/// What makes one change win over another. A join wins over every other change, since it is for good, and of two joins
/// the one to the lower ID.
fn rank<'a>(joined: Option<&'a str>, order: i64, by: &'a str) -> (bool, Reverse<&'a str>, i64, &'a str) {
    (joined.is_some(), Reverse(joined.unwrap_or("")), order, by)
}

/// The item that `id` is now, after every join.
pub fn root<T: Table>(table: &T, id: &str) -> Result<String, T::Error> {
    let mut id = id.to_string();
    while let Some(stays) = table.get(&id)?.as_ref().and_then(Item::joined) {
        id = stays.to_string();
    }
    Ok(id)
}

/// What vo-peers last saved about this printer's group.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Group {
    /// This printer's UUID, empty until there is one, when nobody has asked for a change yet.
    pub me: String,
    /// The names of all printers in it by UUID, this one's too.
    pub names: HashMap<String, String>,
    /// The kinds this printer shares now, None while vo-peers doesn't say.
    shares: Option<Vec<String>>,
}

impl Group {
    /// Whether a deletion made now is one for the others too.
    pub fn shares(&self, kind: &str) -> bool {
        !self.me.is_empty()
            && self
                .shares
                .as_ref()
                .is_none_or(|kinds| kinds.iter().any(|shared| shared == kind))
    }

    pub fn read(path: &Path) -> Group {
        Group::parse(&jobs::read_json(path, 1024 * 1024).unwrap_or_default())
    }

    fn parse(saved: &Value) -> Group {
        let printer = |printer: &Value| {
            Some((
                printer["id"].as_str()?.to_string(),
                printer["name"].as_str()?.to_string(),
            ))
        };
        let others = saved["printers"].as_array();
        Group {
            me: saved["id"].as_str().unwrap_or("").to_string(),
            names: others
                .into_iter()
                .flatten()
                .chain([saved])
                .filter_map(printer)
                .collect(),
            shares: saved["since"].as_object().map(|since| since.keys().cloned().collect()),
        }
    }
}

pub fn group() -> Group {
    Group::read(&paths::host(GROUP))
}

/// Tell vo-peers that something of this kind changed here, without waiting for it. When it is away, the others hear of
/// the change within a minute.
pub fn news(kind: &str) {
    if group().names.len() < 2 {
        return;
    }
    let body = json!({ "kind": kind });
    let tell = move || {
        let peers = Client::new(&vo_common::net::local(PEERS));
        let _ = peers.post_json("/share/v1/news", Some(&body), Duration::from_secs(2));
    };
    let _ = std::thread::Builder::new().name("news".into()).spawn(tell);
}

#[cfg(test)]
thread_local! {
    /// Where this thread's random numbers go on from, so a test with random steps can be run again as it was.
    pub static SEED: std::cell::Cell<Option<u64>> = const { std::cell::Cell::new(None) };
}

/// The next number of the generator splitmix64.
#[cfg(test)]
pub fn seeded(seed: &std::cell::Cell<Option<u64>>) -> Option<u64> {
    let state = seed.get()?.wrapping_add(0x9e37_79b9_7f4a_7c15);
    seed.set(Some(state));
    let mixed = (state ^ state >> 30).wrapping_mul(0xbf58_476d_1ce4_e5b9);
    let mixed = (mixed ^ mixed >> 27).wrapping_mul(0x94d0_49bb_1331_11eb);
    Some(mixed ^ mixed >> 31)
}

fn random_bytes<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    #[cfg(test)]
    if let Some(first) = SEED.with(seeded) {
        for (at, chunk) in bytes.chunks_mut(8).enumerate() {
            let number = if at == 0 { first } else { SEED.with(seeded).unwrap() };
            chunk.copy_from_slice(&number.to_le_bytes()[..chunk.len()]);
        }
        return bytes;
    }
    File::open("/dev/urandom")
        .and_then(|mut random| random.read_exact(&mut bytes))
        .expect("/dev/urandom");
    bytes
}

fn random() -> u64 {
    u64::from_ne_bytes(random_bytes())
}

/// A new random UUID (version 4).
pub fn uuid() -> String {
    let mut bytes: [u8; 16] = random_bytes();
    bytes[6] = bytes[6] & 0x0f | 0x40;
    bytes[8] = bytes[8] & 0x3f | 0x80;
    uuid_text(&bytes)
}

fn uuid_text(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(36);
    for (at, byte) in bytes.iter().enumerate() {
        if matches!(at, 4 | 6 | 8 | 10) {
            text.push('-');
        }
        text.push_str(&format!("{byte:02x}"));
    }
    text
}

/// A UUID's 16 bytes, None for any other text, also one with capitals, so a UUID has one form.
pub fn uuid_bytes(text: &str) -> Option<Vec<u8>> {
    let digits: Vec<u8> = text.bytes().filter(|byte| *byte != b'-').collect();
    if text.len() != 36 || digits.len() != 32 {
        return None;
    }
    let bytes: Vec<u8> = digits
        .chunks_exact(2)
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok())
        .collect::<Option<_>>()?;
    (uuid_text(&bytes) == text).then_some(bytes)
}

fn is_uuid(text: &str) -> bool {
    uuid_bytes(text).is_some()
}

/// Why a call was refused: the status and the message.
#[derive(Debug)]
pub struct Refused(pub u16, pub String);

pub type Answer = Result<Value, Refused>;

/// What the operator answered to a question.
#[derive(Clone, Debug, PartialEq)]
pub enum Verdict {
    /// They are the same, with this printer's values.
    JoinMine,
    /// They are the same, with the other printer's values.
    JoinTheirs,
    /// They are two, and the other one gets this name when one is given.
    Keep(Option<String>),
}

/// A question's ID: the item it asks about, and the change of it and of the one here that it shows. So two printers'
/// changes of one item are two questions, and an answer is never for values that came after it was asked.
pub fn question(theirs: &Item, mine: Option<&Item>, me: &str) -> String {
    let change = |item: &Item| format!("@{}-{}", item.order, item.by(me));
    format!(
        "{}{}{}",
        theirs.id,
        change(theirs),
        mine.map(change).unwrap_or_default()
    )
}

/// The refusal of an answer to a question that changed or is gone.
pub fn outdated() -> Refused {
    Refused(409, "These items have changed since. Check them again.".into())
}

/// The service that owns a kind.
pub trait Owner {
    /// The changes another printer doesn't have yet, from [`Log::page`].
    fn changes(&self, ask: &Ask) -> Answer;
    /// Take changes from a printer: `{"taken", "waiting", "log", "last"}`, the last two as [`Log::page`] has them.
    fn take(&self, from: &str, changes: &[Change]) -> Answer;
    /// The items that look the same: `{"questions": [...]}`.
    fn questions(&self) -> Answer {
        Ok(json!({"questions": []}))
    }
    /// Take the operator's answers by question ID ([`question`]), and answer the questions left. When one of them is
    /// [`outdated`], none is taken.
    fn answer(&self, _answers: &[(String, Verdict)]) -> Answer {
        Err(Refused(404, "Nothing is asked about these.".into()))
    }
}

/// Whether a path is a sharing call.
pub fn is_route(path: &str) -> bool {
    path.starts_with(PREFIX)
}

/// Answer a call sent to the service's own loopback `address`. Nginx passes the service's public prefix to the same
/// port, so any other `Host` is refused.
pub fn serve<'a>(mut request: Request, address: &str, owner: impl FnOnce(&str) -> Option<&'a dyn Owner>) {
    let host = request.header("Host").unwrap_or("");
    let answer = if host != address || !websocket::same_origin(request.header("Origin").unwrap_or(""), host) {
        Err(Refused(403, "Only this printer's own services ask here.".into()))
    } else {
        call(&mut request, owner)
    };
    request.respond(match answer {
        Ok(body) => Reply::json(200, &body),
        Err(Refused(status, message)) => Reply::json(status, &json!({ "message": message })),
    });
}

fn call<'a>(request: &mut Request, owner: impl FnOnce(&str) -> Option<&'a dyn Owner>) -> Answer {
    let missing = || Refused(404, "Not found.".into());
    let bad = || Refused(400, "The call can't be read.".into());
    let path = request.path().strip_prefix(PREFIX).unwrap_or("").to_string();
    let (kind, name) = path.split_once('/').ok_or_else(missing)?;
    let owner = owner(kind).ok_or_else(missing)?;
    match (request.method(), name) {
        ("GET", "changes") => owner.changes(&ask(request.query().unwrap_or("")).ok_or_else(bad)?),
        ("GET", "questions") => owner.questions(),
        ("POST", "changes" | "questions") => {
            let body = request.body(MAX_BODY).unwrap_or_default();
            let body: Value = serde_json::from_slice(&body).map_err(|_| bad())?;
            if name == "questions" {
                let answers = body["answers"].as_array().ok_or_else(bad)?;
                let answers: Option<Vec<_>> = answers.iter().map(verdict).collect();
                return owner.answer(&answers.ok_or_else(bad)?);
            }
            let from = body["from"].as_str().filter(|from| is_uuid(from)).ok_or_else(bad)?;
            let changes = body["changes"].as_array().ok_or_else(bad)?;
            // One that can't be right is left out, as the ones after it would never arrive otherwise.
            let changes: Vec<Change> = changes.iter().filter_map(Change::parse).collect();
            owner.take(from, &changes)
        }
        _ => Err(missing()),
    }
}

fn ask(query: &str) -> Option<Ask> {
    let mut ask = Ask::default();
    for (name, value) in query.split('&').filter_map(|pair| pair.split_once('=')) {
        match name {
            "log" => ask.log = value.to_string(),
            "after" => ask.after = value.parse().ok()?,
            "limit" => ask.limit = Some(value.parse().ok()?),
            _ => {}
        }
    }
    Some(ask)
}

fn verdict(answer: &Value) -> Option<(String, Verdict)> {
    let verdict = match (answer["join"].as_str(), answer["keep"].as_bool()) {
        (Some("mine"), None) => Verdict::JoinMine,
        (Some("theirs"), None) => Verdict::JoinTheirs,
        (None, Some(true)) => Verdict::Keep(answer["name"].as_str().map(str::to_string)),
        _ => return None,
    };
    Some((answer["id"].as_str()?.to_string(), verdict))
}

#[cfg(test)]
mod tests;
