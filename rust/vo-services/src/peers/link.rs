//! What paired printers say to each other, all of it sealed ([`super::seal`]) in `POST /peer/v1/message`.
//!
//! | Call | For |
//! |---|---|
//! | `gossip` | packets of [`super::gossip`]. The answer has those meant for the sender |
//! | `sync` | how far the logs go, and which news and list of printers the other one has, and who is there |
//! | `news` | the news a printer lacks |
//! | `members` | the list of printers, compared and joined on both |
//! | `changes` | a page of a kind's changes ([`super::carry`]) |
//! | `unpair` | a removal, told at once to the printer it is about |
//! | `queue...` | the prints queued on a printer, and taking one ([`super::queue`]) |
//! | `here` | nothing but whether the printer is at an address |
//!
//! An answer that opens with the pair's key is what shows that the right printer is at an address. A printer goes to
//! the address where that last happened, and to others it heard of only when nothing answers there. Another one takes
//! its place when the key checks out there and the printer itself, inside a sealed answer, says it has that address. So
//! a device that passes messages on unread never gets a browser's requests.
//!
//! Two printers that have no key yet agree on one first ([`super::meet`]).

use std::collections::{BTreeMap, BTreeSet};
use std::net::Ipv4Addr;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::random::{hex, unhex};
use vo_common::{clock, lock};
use vo_http::{Reply, Request};

use super::carry::Mark;
use super::gossip::Topic;
use super::group::{self, Entry, Merged};
use super::meet::{self, Asking};
use super::queue;
use super::release::Answered;
use super::seal::{self, Head, Id, Incoming, Outgoing, Secret, Use, HEAD};
use super::upkeep::Job;
use super::web::{allowed, Error};
use super::{log, own, protocols, Inner, Kind, Protocols, Refusal, Service};

/// How long a printer may take to answer, with its own services asked meanwhile.
pub const WAIT: Duration = Duration::from_secs(25);
/// The same for what it answers by itself.
pub const WAIT_SHORT: Duration = Duration::from_secs(8);
/// How many calls in a row fail before a printer counts as not answering.
const FAILS: u32 = 3;
/// The addresses remembered for a printer besides the saved one.
const MAX_ADDRESSES: usize = 4;
/// The least time between two tries to agree on a key with one printer, and between two to find where it is, in seconds.
const AGREE_GAP: f64 = 10.0;
const FIND_GAP: f64 = 10.0;
const SOUGHT: usize = 4;
/// The same for a printer that answers where it says it isn't, as behind another router.
const MOVED_GAP: f64 = 600.0;
/// How long a check of a printer's address serves a browser, in seconds, and how long a browser waits for one that
/// another of its requests began.
const CHECK_SERVES: f64 = 30.0;
const CHECK_WAIT: f64 = 10.0;
const MAX_MESSAGE: usize = 1024 * 1024;
pub const MAX_ALERTS: usize = 4;
const MAX_ALERT_TEXT: usize = 400;

/// What a printer last said of itself.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Told {
    /// It said what it is and shares.
    said: bool,
    pub kinds: Protocols,
    share: BTreeSet<Kind>,
    addresses: Vec<Ipv4Addr>,
    /// Its list of printers, as [`group::Group::digest`] makes it.
    pub list: String,
    /// Its releases, as [`super::release::known`] has them.
    pub release: Value,
    pub state: Option<&'static str>,
    pub progress: Option<f64>,
    pub color: Option<String>,
    /// How many prints its queue has, as [`queue::brief`] makes it, or null.
    pub queue: Value,
    pub heads: BTreeMap<Kind, Mark>,
    pub alerts: Vec<Value>,
}

impl Told {
    fn hear(&mut self, topic: Topic, value: &Value) {
        match topic {
            Topic::About => {
                self.said = true;
                self.kinds = protocols(&value["kinds"]);
                let share = value["share"].as_array().into_iter().flatten();
                self.share = share.filter_map(Value::as_str).filter_map(Kind::from_name).collect();
                self.addresses = addresses(&value["addresses"]);
                self.list = group::text(&value["list"]);
                self.release = value["release"].clone();
            }
            Topic::Doing => {
                let state = value["state"].as_str();
                self.state = ["printing", "paused", "klipper", "idle"]
                    .into_iter()
                    .find(|known| state == Some(known));
                self.progress = value["progress"].as_f64().map(|progress| progress.clamp(0.0, 1.0));
                self.color = value["color"].as_str().and_then(own::color_from);
                self.queue = queue::told(&value["queue"]);
            }
            // Those that `sync` alone carries in a large group stay as it said.
            Topic::Logs => self.heads.extend(heads(value)),
            Topic::Alerts => {
                let alerts = value.as_array().into_iter().flatten();
                self.alerts = alerts.filter_map(alert).take(MAX_ALERTS).collect();
            }
        }
    }
}

pub fn heads(value: &Value) -> BTreeMap<Kind, Mark> {
    Kind::CARRIED
        .iter()
        .filter_map(|kind| Some((*kind, Mark::parse(&value[kind.name()])?)))
        .collect()
}

fn addresses(value: &Value) -> Vec<Ipv4Addr> {
    let list = value.as_array().into_iter().flatten().take(16);
    list.filter_map(|address| address.as_str()?.parse().ok())
        .filter(|address| allowed(*address))
        .collect()
}

/// An alert as the pages can show it, and small enough for news.
pub fn alert(value: &Value) -> Option<Value> {
    let event = value["event"].as_str()?;
    let event = ["finished", "failed", "paused", "klipper"]
        .into_iter()
        .find(|known| event == *known)?;
    let message: String = value["message"]
        .as_str()
        .unwrap_or("")
        .chars()
        .filter(|character| *character == '\n' || !character.is_control())
        .take(MAX_ALERT_TEXT)
        .collect();
    Some(json!({"id": Id::parse(value["id"].as_str()?)?.to_string(), "event": event, "message": message}))
}

/// A paired printer as it is now, all in memory alone.
pub struct Peer {
    incoming: Incoming,
    outgoing: Outgoing,
    /// It is there as the gossip has it.
    pub there: bool,
    /// How many calls to it failed in a row.
    fails: u32,
    pub told: Told,
    /// Where else it may be, the last heard of first.
    addresses: Vec<Ipv4Addr>,
    /// When its key last checked out at the saved address.
    pub heard: Option<Instant>,
    /// A browser's request waits for that now.
    pub checking: bool,
    /// When the two last tried to agree on a key, and when it was last looked for at another address.
    agreed: Option<Instant>,
    sought: Option<Instant>,
    /// This printer's list and its own when they were last compared, so two that stay different aren't compared without
    /// end.
    compared: (String, String),
}

fn past(at: Option<Instant>, seconds: f64, now: Instant) -> bool {
    at.is_none_or(|at| now.saturating_duration_since(at) >= clock::seconds(seconds))
}

impl Peer {
    pub fn new() -> Peer {
        Peer {
            incoming: Incoming::new(),
            outgoing: Outgoing::default(),
            there: false,
            fails: 0,
            told: Told::default(),
            addresses: Vec::new(),
            heard: None,
            checking: false,
            agreed: None,
            sought: None,
            compared: Default::default(),
        }
    }

    /// It is there again as the gossip has it, so what failed before doesn't count.
    pub fn came(&mut self) {
        self.there = true;
        self.fails = 0;
    }

    pub fn online(&self) -> bool {
        self.there && self.fails < FAILS
    }

    /// Whether it shares `kind` in a way this printer knows, or true while it hasn't said.
    pub fn may_share(&self, kind: Kind) -> bool {
        !self.told.said || self.shares(kind)
    }

    /// Whether it shares `kind` in a way this printer knows.
    pub fn shares(&self, kind: Kind) -> bool {
        self.told.share.contains(&kind) && common(&super::own_kinds(), &self.told.kinds, kind)
    }

    /// Take news of it. Returns whether what it shares or its releases are others than before.
    pub fn hear(&mut self, topic: Topic, value: &Value) -> bool {
        let before = (self.told.share.clone(), self.told.release.clone());
        self.told.hear(topic, value);
        before != (self.told.share.clone(), self.told.release.clone())
    }

    /// The addresses it was heard of at, and then those it says it has.
    fn elsewhere(&self) -> Vec<Ipv4Addr> {
        let mut all = self.addresses.clone();
        all.extend(self.told.addresses.iter().take(MAX_ADDRESSES));
        let mut seen = BTreeSet::new();
        all.retain(|address| seen.insert(*address));
        all
    }

    fn may_be_at(&mut self, address: Ipv4Addr) {
        if allowed(address) && self.addresses.first() != Some(&address) {
            self.addresses.retain(|known| *known != address);
            self.addresses.insert(0, address);
            self.addresses.truncate(MAX_ADDRESSES);
        }
    }
}

/// Whether two printers have a protocol for `kind` in common.
pub fn common(ours: &Protocols, theirs: &Protocols, kind: Kind) -> bool {
    match (ours.get(&kind), theirs.get(&kind)) {
        (Some(ours), Some(theirs)) => ours.iter().any(|protocol| theirs.contains(protocol)),
        _ => false,
    }
}

/// Why a call has no answer.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Failed {
    Away,
    /// It answered, and not with a key of the pair.
    Refused,
    /// It says that the two aren't paired any more.
    Removed,
}

fn entries(list: &[Entry]) -> Vec<Value> {
    list.iter().map(Entry::json).collect()
}

impl Inner {
    /// A printer may be at another address than the saved one. It's looked for there when it doesn't answer.
    pub fn may_be_at(&mut self, id: Id, address: Ipv4Addr, now: Instant) {
        let saved = self
            .book
            .known()
            .and_then(|group| group.printer(id))
            .and_then(|member| member.address);
        let Some(peer) = self.peers.get_mut(&id).filter(|_| saved != Some(address)) else {
            return;
        };
        peer.may_be_at(address);
        if (saved.is_none() || !peer.online()) && past(peer.sought, FIND_GAP, now) {
            peer.sought = Some(now);
            self.work.add(Job::Find(id));
        }
    }

    /// Try the printers again that are there as the gossip has it and that this one couldn't reach, a few at a time.
    pub fn seek(&mut self, now: Instant) {
        let lost = |(_, peer): &(&Id, &mut Peer)| peer.there && peer.fails > 0 && past(peer.sought, FIND_GAP, now);
        for (id, peer) in self.peers.iter_mut().filter(lost).take(SOUGHT) {
            peer.sought = Some(now);
            self.work.add(Job::Find(*id));
        }
    }

    /// Whether the two have another list of printers, and weren't compared since.
    pub fn lists_differ(&self, id: Id) -> bool {
        let Some(mine) = self.book.known().map(group::Group::digest) else {
            return false;
        };
        self.peers.get(&id).is_some_and(|peer| {
            let theirs = &peer.told.list;
            !theirs.is_empty() && *theirs != mine && peer.compared != (mine, theirs.clone())
        })
    }
}

impl Service {
    // ---- Asking another printer ----

    /// Ask a printer at its saved address, and then wherever else it may be.
    pub fn call(&self, id: Id, body: &Value, wait: Duration) -> Result<Value, Failed> {
        let saved = self.address(id);
        let mut why = Failed::Away;
        if let Some(address) = saved {
            match self.call_at(id, address, body, wait) {
                Ok(answer) => {
                    self.reached(id, address, &answer);
                    return Ok(answer);
                }
                Err(Failed::Removed) => return Err(Failed::Removed),
                Err(failed) => why = failed,
            }
        }
        if let Some(answer) = self.elsewhere(id, saved, body, wait) {
            return answer;
        }
        let mut inner = lock(&self.inner);
        let inner = &mut *inner;
        if let Some(peer) = inner.peers.get_mut(&id) {
            peer.fails = peer.fails.saturating_add(1);
            if peer.fails == FAILS {
                inner.work.add(Job::Show);
                self.wake();
            }
        }
        Err(why)
    }

    /// Ask a printer wherever it may be besides `saved`. None when it's nowhere.
    fn elsewhere(
        &self,
        id: Id,
        saved: Option<Ipv4Addr>,
        body: &Value,
        wait: Duration,
    ) -> Option<Result<Value, Failed>> {
        let others = lock(&self.inner).peers.get(&id)?.elsewhere();
        for address in others.into_iter().filter(|other| Some(*other) != saved) {
            match self.call_at(id, address, body, wait) {
                Ok(answer) if addresses(&answer["addresses"]).contains(&address) => {
                    if self.moved(id, address) {
                        self.reached(id, address, &answer);
                    }
                    return Some(Ok(answer));
                }
                Err(Failed::Removed) => return Some(Err(Failed::Removed)),
                // Tried again once it's heard of again, or while the printer says it has it.
                _ => {
                    if let Some(peer) = lock(&self.inner).peers.get_mut(&id) {
                        peer.addresses.retain(|known| *known != address);
                    }
                }
            }
        }
        None
    }

    fn moved(&self, id: Id, address: Ipv4Addr) -> bool {
        let kept = lock(&self.inner).book.change(|group| {
            if let Some(member) = group.printer_mut(id) {
                member.address = Some(address);
            }
        });
        match &kept {
            Ok(()) => log(&format!("{id} is at {address} now")),
            Err(why) => log(why),
        }
        kept.is_ok()
    }

    /// The printer answered at its saved address.
    fn reached(&self, id: Id, address: Ipv4Addr, answer: &Value) {
        let now = self.now();
        let mut inner = lock(&self.inner);
        let inner = &mut *inner;
        let Some(peer) = inner.peers.get_mut(&id) else {
            return;
        };
        if peer.fails >= FAILS {
            inner.work.add(Job::Show);
            inner.work.read_soon(true, now);
            self.wake();
        }
        peer.fails = 0;
        peer.heard = Some(now);
        // Something may pass on what is sent there, unless there is a router in between.
        let its = addresses(&answer["addresses"]);
        if !its.is_empty() && !its.contains(&address) && past(peer.sought, MOVED_GAP, now) {
            peer.sought = Some(now);
            its.into_iter().for_each(|address| peer.may_be_at(address));
            inner.work.add(Job::Find(id));
            self.wake();
        }
    }

    /// See whether a printer is where it was or where else it may be.
    pub fn find(&self, id: Id) {
        let here = json!({"call": "here"});
        let saved = self.address(id);
        let answers = lock(&self.inner)
            .peers
            .get(&id)
            .is_some_and(|peer| peer.online() && peer.fails == 0);
        let _ = match answers {
            // Something answers with its key at an address it doesn't have.
            true if saved.is_some() => self.elsewhere(id, saved, &here, WAIT_SHORT),
            _ => Some(self.call(id, &here, WAIT_SHORT)),
        };
    }

    pub fn address(&self, id: Id) -> Option<Ipv4Addr> {
        lock(&self.inner).book.known()?.printer(id)?.address
    }

    /// Where a browser's requests for a printer go: its saved address, where its key checked out just now or a moment
    /// ago.
    pub fn checked_address(&self, id: Id) -> Option<Ipv4Addr> {
        self.checked_within(id, clock::seconds(CHECK_WAIT))
    }

    pub fn checked_within(&self, id: Id, wait: Duration) -> Option<Ipv4Addr> {
        let until = Instant::now() + wait;
        let mut inner = lock(&self.inner);
        loop {
            let now = self.now();
            let address = inner.book.known()?.printer(id)?.address;
            let peer = inner.peers.get_mut(&id).filter(|peer| peer.online())?;
            if address.is_some() && peer.fails == 0 && !past(peer.heard, CHECK_SERVES, now) {
                return address;
            }
            if !peer.checking {
                peer.checking = true;
                break;
            }
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return None;
            }
            inner = self.wait(inner, Some(left));
        }
        drop(inner);
        let answer = self.call(id, &json!({"call": "here"}), WAIT_SHORT);
        if let Some(peer) = lock(&self.inner).peers.get_mut(&id) {
            peer.checking = false;
        }
        self.wake();
        answer.ok()?;
        self.address(id)
    }

    /// Send `body` to the printer at `address`, and return its answer.
    pub fn call_at(&self, id: Id, address: Ipv4Addr, body: &Value, wait: Duration) -> Result<Value, Failed> {
        let post = |sealed: &[u8]| self.web.post(address, "message", sealed, wait);
        let sent = match self.send(id, Use::Message, body, post) {
            Err(Failed::Refused) if self.agree_on_key(id, address) => self.send(id, Use::Message, body, post),
            sent => sent,
        };
        let (answer, secret, me, salt) = sent?;
        let text = seal::open_answer(&secret, Use::Message, id, me, &salt, &answer).ok_or(Failed::Refused)?;
        let answer: Value = serde_json::from_slice(&text).map_err(|_| Failed::Refused)?;
        if let Some(removal) = Entry::parse(&answer["removed"]) {
            self.told_removed(id, removal);
            return Err(Failed::Removed);
        }
        Ok(answer)
    }

    /// Seal `body` with a key of the pair and hand it to `post`, with another key when the first is refused, and again
    /// when the printer says which number to use.
    fn send<T>(
        &self,
        id: Id,
        purpose: Use,
        body: &Value,
        post: impl Fn(&[u8]) -> Result<T, Error>,
    ) -> Result<(T, Secret, Id, [u8; seal::SALT]), Failed> {
        let (me, keys) = {
            let inner = lock(&self.inner);
            let group = inner.book.known().ok_or(Failed::Refused)?;
            (group.me, group.keys(id))
        };
        // For one that isn't in the group any more.
        let mut spare = Outgoing::default();
        for secret in keys {
            for _ in 0..3 {
                let mut text = body.clone();
                {
                    let mut inner = lock(&self.inner);
                    let peer = inner.peers.get_mut(&id);
                    let (number, count) = peer.map_or(&mut spare, |peer| &mut peer.outgoing).next();
                    text["number"] = json!(number.map(|number| hex(&number)));
                    text["count"] = json!(count);
                }
                let (sealed, salt) = seal::request(&secret, purpose, me, id, text.to_string().as_bytes());
                match post(&sealed) {
                    Ok(answer) => {
                        self.key_worked(id, &secret);
                        return Ok((answer, secret, me, salt));
                    }
                    Err(Error::Status(409, body)) => {
                        let number = seal::open_answer(&secret, purpose, id, me, &salt, &body)
                            .and_then(|text| serde_json::from_slice::<Value>(&text).ok())
                            .and_then(|answer| unhex(answer["number"].as_str()?))
                            .ok_or(Failed::Refused)?;
                        let mut inner = lock(&self.inner);
                        let peer = inner.peers.get_mut(&id);
                        peer.map_or(&mut spare, |peer| &mut peer.outgoing).renew(number);
                    }
                    Err(Error::Status(403, _)) => break,
                    Err(_) => return Err(Failed::Away),
                }
            }
        }
        Err(Failed::Refused)
    }

    /// Try a key that worked first from now on.
    fn key_worked(&self, id: Id, secret: &Secret) {
        let mut inner = lock(&self.inner);
        let group = inner.book.known();
        if group.is_some_and(|group| group.keys(id).first() != Some(secret)) {
            let _ = inner.book.change(|group| group.prefer(id, secret));
        }
    }

    /// Agree on a key with a printer whose public key is in the list. Returns whether there is one now.
    fn agree_on_key(&self, id: Id, address: Ipv4Addr) -> bool {
        let now = self.now();
        let (asking, signer, public) = {
            let mut inner = lock(&self.inner);
            let known = inner.book.known();
            let known = known.and_then(|group| Some((group.me, group.signer(), group.public(id)?)));
            let Some((me, signer, public)) = known else {
                return false;
            };
            if let Some(peer) = inner.peers.get_mut(&id) {
                if !past(peer.agreed, AGREE_GAP, now) {
                    return false;
                }
                peer.agreed = Some(now);
            }
            (Asking::new(me, &signer, id), signer, public)
        };
        let post = |path: &str, body: &Value| -> Option<Value> {
            let answer = self.web.post(address, path, body.to_string().as_bytes(), WAIT_SHORT);
            serde_json::from_slice(&answer.ok()?).ok()
        };
        let answer = post("key/ask", &asking.ask());
        if answer.is_none() {
            // Nothing there spent any time on it, and the printer may be at the next address.
            if let Some(peer) = lock(&self.inner).peers.get_mut(&id) {
                peer.agreed = None;
            }
        }
        let made = answer
            .and_then(|answer| asking.finish(&signer, public, &answer))
            .and_then(|(done, key)| post("key/done", &done).map(|_| key));
        let Some(key) = made else {
            return false;
        };
        let kept = lock(&self.inner).book.change(|group| group.learn(id, key));
        kept.is_ok()
    }

    /// Ask a printer for a release or a file, whose answer is read as it comes.
    pub fn request_stream(&self, id: Id, purpose: Use, path: &str, body: &Value, wait: Duration) -> Option<Answered> {
        // One that was just paired is there before its key checked out at an address.
        let address = self.address(id).or_else(|| self.checked_address(id))?;
        let post = |sealed: &[u8]| self.web.stream(address, path, sealed, wait);
        let (body, secret, to, salt) = self.send(id, purpose, body, post).ok()?;
        Some(Answered {
            body,
            secret,
            from: id,
            to,
            salt,
        })
    }

    /// Compare the lists of printers.
    pub fn compare_lists(&self, id: Id) {
        let own = self.own.last();
        let body = {
            let inner = lock(&self.inner);
            let Some(group) = inner.book.known().filter(|_| inner.lists_differ(id)) else {
                return;
            };
            json!({"call": "members", "printers": entries(&group.entries(&own.name, &own.model))})
        };
        let Ok(answer) = self.call(id, &body, WAIT_SHORT) else {
            return;
        };
        let Some(list) = Entry::list(&answer["printers"]) else {
            return;
        };
        if let Err(why) = self.merge(id, &list) {
            log(&why);
            return;
        }
        let mut inner = lock(&self.inner);
        let mine = inner.book.known().map(group::Group::digest);
        if let (Some(peer), Some(mine), Some(theirs)) = (inner.peers.get_mut(&id), mine, answer["list"].as_str()) {
            peer.told.list = theirs.to_string();
            peer.compared = (mine, theirs.to_string());
        }
    }

    /// Take a list of printers from another printer.
    fn merge(&self, from: Id, list: &[Entry]) -> Result<(), String> {
        let (merged, changed) = {
            let mut inner = lock(&self.inner);
            let by = inner
                .book
                .known()
                .and_then(|group| Some(group.printer(from)?.name.clone()));
            let (merged, changed) = inner.book.change(|group| {
                let before = group.digest();
                let merged = group.merge(from, list);
                (merged, group.digest() != before)
            })?;
            if merged.left {
                inner.pairings.ended = Some(("unpaired", by.unwrap_or_default()));
            }
            (merged, changed)
        };
        if merged.left {
            log("This printer was unpaired by another one");
        }
        if changed || merged.left {
            self.group_changed();
        }
        self.may_be_at(merged);
        Ok(())
    }

    /// Take the addresses a list had for printers.
    pub fn may_be_at(&self, merged: Merged) {
        let now = self.now();
        let mut inner = lock(&self.inner);
        for (id, address) in merged.addresses {
            inner.may_be_at(id, address, now);
        }
        drop(inner);
        self.wake();
    }

    /// A printer says, sealed, that the two aren't paired. It may no longer be in the group, so nothing else is taken.
    fn told_removed(&self, from: Id, removal: Entry) {
        let me = lock(&self.inner).book.known().map(|group| group.me);
        if !removal.removed || removal.id != from && Some(removal.id) != me {
            return;
        }
        if let Err(why) = self.merge(from, &[removal]) {
            log(&why);
        }
    }

    // ---- Answering another printer ----

    /// Open a sealed request, or give the answer it gets instead.
    fn open(&self, request: &mut Request, purpose: Use, limit: usize) -> Result<(Secret, Head, Value), Reply> {
        let refused = refusal;
        let head = request
            .body(HEAD)
            .ok()
            .and_then(|head| Head::read(&head))
            .ok_or_else(refused)?;
        let from = super::sent_from(request);
        let secrets = self.secrets(&head)?;
        let held = request.body(limit + 1).map_err(|_| refused())?;
        if held.len() > limit {
            return Err(Reply::json(413, &json!({"message": "The message is too long."})));
        }
        self.open_held(purpose, head, &secrets, &held, from)
            .map_err(|(status, body)| Reply::bytes(status, "application/octet-stream", body))
    }

    /// The keys a request may be sealed with. Nothing more of it is read when there is none.
    fn secrets(&self, head: &Head) -> Result<Vec<Secret>, Reply> {
        let mut inner = lock(&self.inner);
        let group = inner
            .book
            .group()
            .map_err(|why| Reply::json(503, &json!({"message": why})))?;
        let mut secrets = match head.to == group.me {
            true => group.keys(head.from),
            false => Vec::new(),
        };
        let accepted = group.accepted.as_ref();
        secrets.extend(
            accepted
                .filter(|accepted| accepted.id == head.from && head.to == group.me)
                .map(|accepted| accepted.key.clone()),
        );
        match secrets.is_empty() {
            true => Err(refusal()),
            false => Ok(secrets),
        }
    }

    /// Open what a request holds, or give the status and body it's answered with instead.
    fn open_held(
        &self,
        purpose: Use,
        head: Head,
        secrets: &[Secret],
        held: &[u8],
        from: Option<Ipv4Addr>,
    ) -> Result<(Secret, Head, Value), (u16, Vec<u8>)> {
        let refused = || (403, Vec::new());
        let (secret, text) = secrets
            .iter()
            .find_map(|secret| {
                let text = seal::open_request(secret, purpose, &head, held)?;
                Some((secret.clone(), text))
            })
            .ok_or_else(refused)?;
        let value: Value = serde_json::from_slice(&text).map_err(|_| refused())?;
        let accepted = lock(&self.inner).book.known().and_then(|group| group.accepted.clone());
        if let Some(accepted) = accepted.filter(|accepted| accepted.id == head.from && accepted.key == secret) {
            if accepted.joined.is_none() {
                return Err(refused());
            }
            self.confirm(head.from).map_err(|why| (503, why.into_bytes()))?;
        }
        let answer = |status: u16, value: Value| {
            let text = value.to_string();
            let sealed = seal::answer(&secret, purpose, head.to, head.from, &head.salt, text.as_bytes());
            (status, sealed)
        };
        let now = self.now();
        let mut inner = lock(&self.inner);
        if let Some(removal) = inner.book.known().and_then(|group| group.removal(head.from)) {
            return Err(answer(200, json!({"removed": removal.json()})));
        }
        let number = value["number"].as_str().and_then(unhex);
        let count = value["count"].as_u64().unwrap_or(0);
        let peer = inner.peers.get_mut(&head.from).ok_or_else(refused)?;
        if let Err(number) = peer.incoming.take(number, count) {
            return Err(answer(409, json!({"number": hex(&number)})));
        }
        if let Some(from) = from {
            inner.may_be_at(head.from, from, now);
        }
        drop(inner);
        self.key_worked(head.from, &secret);
        Ok((secret, head, value))
    }

    /// The printer accepted here has used its key, so it's in the group.
    fn confirm(&self, id: Id) -> Result<(), String> {
        let joined = {
            let mut inner = lock(&self.inner);
            let its = inner.pairings.now.as_ref().map(|now| &now.agreed.them);
            let version = its.filter(|them| them.id == id).map(|them| them.version.clone());
            let joined = inner.book.change(|group| {
                let accepted = group.accepted.take_if(|accepted| accepted.id == id)?;
                let merged = group.join(&accepted.joined?);
                group.pair(id, accepted.key);
                if let (Some(member), Some(version)) = (group.printer_mut(id), version) {
                    member.version = version;
                }
                Some(merged)
            })?;
            let Some(joined) = joined else {
                return Ok(());
            };
            inner
                .pairings
                .now
                .take_if(|now| now.asking.is_none() && now.agreed.them.id == id);
            joined
        };
        log(&format!("Paired with {id}"));
        self.group_changed();
        self.may_be_at(joined);
        Ok(())
    }

    /// `POST /peer/v1/message`.
    pub fn message(&self, request: &mut Request) -> Reply {
        let answered = self
            .open(request, Use::Message, MAX_MESSAGE)
            .and_then(|(secret, head, value)| {
                let answer = self.answer_sealed(&secret, &head, &value);
                answer.map_err(|why| Reply::json(500, &json!({"message": why})))
            });
        match answered {
            Ok(sealed) => Reply::bytes(200, "application/octet-stream", sealed),
            Err(reply) => reply,
        }
    }

    fn answer_sealed(&self, secret: &Secret, head: &Head, value: &Value) -> Result<Vec<u8>, String> {
        let mut answer = self.answer(head.from, value)?;
        let addresses = self.own.addresses();
        answer["addresses"] = json!(addresses.iter().map(Ipv4Addr::to_string).collect::<Vec<_>>());
        let text = answer.to_string();
        let to = (head.to, head.from);
        Ok(seal::answer(
            secret,
            Use::Message,
            to.0,
            to.1,
            &head.salt,
            text.as_bytes(),
        ))
    }

    /// `POST /peer/v1/release`.
    pub fn release_asked(&self, request: &mut Request) -> Reply {
        match self.open(request, Use::Release, 4096) {
            Ok((secret, head, value)) => self.send_release(&secret, &head, &value),
            Err(reply) => reply,
        }
    }

    /// `POST /peer/v1/file`.
    pub fn file_asked(&self, request: &mut Request) -> Reply {
        match self.open(request, Use::File, 4096) {
            Ok((secret, head, value)) => self.send_file(&secret, &head, &value),
            Err(reply) => reply,
        }
    }

    fn answer(&self, from: Id, value: &Value) -> Result<Value, String> {
        match value["call"].as_str() {
            Some("gossip") => Ok(json!({"packets": self.gossip_from(from, &value["packets"])})),
            Some("sync") => Ok(self.synced()),
            Some("news") => {
                let inner = lock(&self.inner);
                let items = inner.gossip.as_ref().map(|gossip| gossip.lacking(&value["have"]));
                Ok(json!({"items": items}))
            }
            Some("members") => {
                self.merge(from, &Entry::list(&value["printers"]).unwrap_or_default())?;
                let own = self.own.last();
                let mut inner = lock(&self.inner);
                let group = inner.book.group()?;
                Ok(json!({"printers": entries(&group.entries(&own.name, &own.model)), "list": group.digest()}))
            }
            Some("changes") => {
                let kind = value["kind"].as_str().and_then(Kind::from_name);
                // One that asks shares it itself, though this printer may not have heard so yet.
                let shared = |kind: &Kind| Kind::CARRIED.contains(kind) && self.sharing_with(*kind).contains(&from);
                let kind = kind.filter(shared);
                let page = kind.map(|kind| self.carrier.give(kind, Mark::parse(&value["after"])));
                Ok(json!({"page": page.and_then(Result::ok)}))
            }
            Some("unpair") => {
                if let Some(removal) = Entry::parse(&value["removed"]) {
                    self.merge(from, &[removal])?;
                }
                Ok(json!({}))
            }
            Some("here") => Ok(json!({})),
            Some("queue" | "queue_picture" | "queue_take" | "queue_commit" | "queue_end") => {
                Ok(self.answer_queue(from, value))
            }
            _ => Ok(json!({"unknown": true})),
        }
    }

    /// `POST /peer/v1/key/...`: agree on a key with a printer of the group, or one that was in it.
    pub fn agree(&self, path: &str, body: &[u8]) -> Reply {
        match self.agreed(path, body) {
            Some(answer) => Reply::json(200, &answer),
            None => refusal(),
        }
    }

    fn agreed(&self, path: &str, body: &[u8]) -> Option<Value> {
        let request: Value = serde_json::from_slice(body).ok()?;
        let now = self.now();
        let mut inner = lock(&self.inner);
        let group = inner.book.group().ok()?;
        let from = meet::from(&request, group.me)?;
        let (me, signer, public) = (group.me, group.signer(), group.public(from)?);
        if path == "key/ask" {
            return inner.meetings.answer(me, &signer, from, public, &request, now);
        }
        let key = inner.meetings.done(from, &request, now)?;
        inner.book.change(|group| group.learn(from, key)).ok()?;
        Some(json!({}))
    }

    /// Answer a request as nginx would pass it on.
    #[cfg(test)]
    pub fn asked(&self, path: &str, body: &[u8], from: Ipv4Addr) -> Result<Vec<u8>, Error> {
        let refused = |status: u16, body: Vec<u8>| Error::Status(status, body);
        assert!(body.len() <= MAX_MESSAGE);
        if path.starts_with("key/") {
            let answer = self.agreed(path, body);
            return answer
                .map(|answer| answer.to_string().into_bytes())
                .ok_or(refused(403, Vec::new()));
        }
        let purpose = if path == "file" { Use::File } else { Use::Message };
        assert!(matches!(path, "message" | "file"));
        let head = Head::read(body).ok_or(refused(403, Vec::new()))?;
        let secrets = self.secrets(&head).map_err(|_| refused(403, Vec::new()))?;
        match self.open_held(purpose, head, &secrets, &body[HEAD..], Some(from)) {
            Ok((secret, head, value)) if purpose == Use::File => {
                let (mut answer, body) = self.give_file(&secret, &head, &value);
                if let Some((mut body, length)) = body {
                    let start = answer.len() as u64;
                    let _ = std::io::Read::read_to_end(&mut body, &mut answer);
                    assert_eq!(answer.len() as u64, start + length);
                }
                Ok(answer)
            }
            Ok((secret, head, value)) => self
                .answer_sealed(&secret, &head, &value)
                .map_err(|why| refused(500, why.into_bytes())),
            // A former member is answered in 200.
            Err((200, body)) => Ok(body),
            Err((status, body)) => Err(refused(status, body)),
        }
    }

    // ---- The group ----

    /// Whether this printer and another both share `kind`, in a way both know.
    pub fn shares_with(&self, id: Id, kind: Kind) -> bool {
        self.shares(kind) && lock(&self.inner).peers.get(&id).is_some_and(|peer| peer.shares(kind))
    }

    /// The paired printers that share `kind`, and those that haven't said yet. None while this printer doesn't.
    pub fn sharing_with(&self, kind: Kind) -> Vec<Id> {
        let inner = lock(&self.inner);
        let Some(group) = inner.book.known().filter(|group| group.shares(kind)) else {
            return Vec::new();
        };
        group
            .printers()
            .map(|(id, _)| id)
            .filter(|id| inner.peers.get(id).is_none_or(|peer| peer.may_share(kind)))
            .collect()
    }

    /// Take a printer out of the group, or this one when `id` is its own.
    pub fn unpair(&self, id: Id) -> Result<(), Refusal> {
        let failed = |why| Refusal::new(500, why);
        let mut inner = lock(&self.inner);
        let group = inner.book.group().map_err(failed)?;
        let me = group.me;
        if id != me && group.printer(id).is_none() {
            return Err(Refusal::new(404, "That printer isn't paired any more."));
        }
        let told: Vec<(Id, Ipv4Addr)> = group
            .printers()
            .filter(|(other, _)| id == me || *other == id)
            .filter_map(|(other, member)| Some((other, member.address?)))
            .collect();
        let removal = inner
            .book
            .change(|group| {
                match id == me {
                    true => group.leave(0),
                    false => group.remove(id),
                }
                // What this printer tells one that isn't in the group with it any more.
                told.first().and_then(|(other, _)| group.removal(*other))
            })
            .map_err(failed)?;
        // One that doesn't answer hears of it when it talks to a printer of the group.
        for (to, address) in told {
            if let Some(removal) = &removal {
                inner.work.add(Job::Unpaired {
                    to,
                    address,
                    removal: removal.json(),
                });
            }
        }
        drop(inner);
        self.group_changed();
        log(&format!("{id} was unpaired here"));
        Ok(())
    }
}

fn refusal() -> Reply {
    Reply::json(403, &json!({"message": "This printer isn't paired with yours."}))
}

/// An alert of a paired printer as the pages get it.
pub fn shown(id: Id, name: String, alert: &Value) -> Value {
    json!({"id": alert["id"], "printer": id.to_string(), "name": name, "event": alert["event"],
           "message": alert["message"]})
}
