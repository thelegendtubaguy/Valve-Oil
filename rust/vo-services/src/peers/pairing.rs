//! Pairing two printers that share nothing yet.
//!
//! 1. The asking printer makes an X25519 key for this pairing alone and sends its greeting and a hash of its public
//!    key ([`Asking::new`]).
//! 2. The asked printer answers with its greeting and a public key it just made ([`Asked::new`]).
//! 3. The asking printer sends its public key, which has to have that hash ([`Asked::finish`]).
//! 4. Both make the six digits from everything sent in these steps, and their key from the X25519 agreement and the
//!    same. Everything after that is sealed with the key.
//! 5. The asking printer asks for the outcome every second ([`Service::outcome`]). Each tells the other what the
//!    printers of its group are called and which kinds it shares, since both operators are asked about all of them.
//! 6. Once the asked printer's operator accepted, it answers with its list of printers, whose IDs and public keys
//!    nobody gets before. The asking printer sends its own, gets the list of both, and is in the group.
//!
//! So a device that asks to pair learns no more than a greeting says and, if it goes through with it, the names of the
//! other paired printers and which kinds this one shares.
//!
//! A device in between that puts its own keys in place gets two sets of digits that differ. It has to choose its key
//! for the asking printer while it knows only the hash of that printer's key, and its key for the asked printer before
//! it knows that one's. So it can't search for keys that make the digits the same, and has one chance in a million for
//! each pairing. It can start over with the asked printer while the asking one waits, so a printer takes a request
//! only every [`ASK_GAP`] seconds, about 60 in the time a pairing lasts.
//!
//! A request costs the asked printer one key and holds one place, whether or not it is finished, and nothing is written
//! to storage before its operator accepts.

use std::collections::BTreeSet;
use std::net::Ipv4Addr;
use std::time::{Duration, Instant};

use ring::agreement::{agree_ephemeral, EphemeralPrivateKey, UnparsedPublicKey, X25519};
use ring::digest;
use ring::rand::SystemRandom;
use serde_json::{json, Value};
use vo_common::random::{hex, unhex};
use vo_common::{clock, lock};

use super::find::Greeting;
use super::group::{self, Accepted, Entry, Group};
use super::link::common;
use super::seal::{self, derive, same, Head, Id, Secret, Use};
use super::web::{self, Error};
use super::{log, protocols, protocols_json, shared_kinds, Inner, Kind, Protocols, Refusal, Service, PROTOCOL};

/// How long the operator has to accept, in seconds.
const LASTS: f64 = 300.0;
/// How long a request may take to finish its three steps, in seconds.
const STEPS: f64 = 10.0;
/// The least time between two requests taken, in seconds.
pub const ASK_GAP: f64 = 5.0;
/// How long a declined device is ignored, in seconds.
const IGNORED: f64 = 600.0;
/// How often the asking printer asks for the outcome, in seconds.
const POLL: f64 = 1.0;
/// How long either printer may be silent before the other gives up, in seconds.
const SILENT: f64 = 30.0;
/// The most declined devices kept.
const MAX_IGNORED: usize = 64;
const WAIT: Duration = Duration::from_secs(10);

/// A printer in a pairing, which says no more of itself than its greeting.
#[derive(Clone, Debug, PartialEq)]
pub struct About {
    pub id: Id,
    pub name: String,
    pub model: String,
    pub version: String,
}

impl About {
    fn json(&self) -> Value {
        json!({"protocol": PROTOCOL, "id": self.id.to_string(), "name": self.name, "model": self.model,
               "version": self.version})
    }

    fn parse(value: &Value) -> Option<About> {
        if value["protocol"].as_u64() != Some(PROTOCOL) {
            return None;
        }
        Some(About {
            id: Id::parse(value["id"].as_str()?)?,
            name: group::text(&value["name"]),
            model: group::text(&value["model"]),
            version: group::text(&value["version"]),
        })
    }
}

/// How two printers that agreed go on.
#[derive(Clone)]
pub struct Agreed {
    pub them: About,
    pub digits: String,
    pub secret: Secret,
}

pub fn hash(label: &[u8], parts: &[&[u8]]) -> [u8; 32] {
    let mut context = digest::Context::new(&digest::SHA256);
    context.update(label);
    for part in parts {
        context.update(&(part.len() as u64).to_be_bytes());
        context.update(part);
    }
    let mut made = [0u8; 32];
    made.copy_from_slice(context.finish().as_ref());
    made
}

fn commitment(id: Id, public: &[u8]) -> [u8; 32] {
    hash(b"valve-oil peers 1 commitment", &[&id.0, public])
}

/// An X25519 key made for one agreement, and its public half.
pub fn key() -> (EphemeralPrivateKey, [u8; 32]) {
    let private = EphemeralPrivateKey::generate(&X25519, &SystemRandom::new()).expect("random numbers from the system");
    let public = private
        .compute_public_key()
        .expect("a public key for the key just made");
    let mut bytes = [0u8; 32];
    bytes.copy_from_slice(public.as_ref());
    (private, bytes)
}

/// The key and digits from what both printers saw. None for a public key that agrees on nothing.
fn agree(private: EphemeralPrivateKey, other: &[u8; 32], seen: [u8; 32], them: About) -> Option<Agreed> {
    let secret = agree_ephemeral(private, &UnparsedPublicKey::new(&X25519, other), |shared| {
        Secret::from(derive(shared, &seen, &[b"valve-oil peers 1 pair key"]))
    })
    .ok()?;
    let digits = hash(b"valve-oil peers 1 digits", &[&seen]);
    let number = digits[..8]
        .iter()
        .fold(0u64, |number, byte| number << 8 | u64::from(*byte));
    Some(Agreed {
        them,
        digits: format!("{:06}", number % 1_000_000),
        secret,
    })
}

fn seen(ask: &[u8], answer: &[u8], public: &[u8; 32]) -> [u8; 32] {
    hash(b"valve-oil peers 1 pairing", &[ask, answer, public])
}

/// What the asking printer sends sealed.
enum Ask {
    Wait,
    Cancel,
    /// Its own list, for the asked printer that accepted.
    Join(Vec<Entry>),
}

/// The asking printer, until it has the other's answer.
pub struct Asking {
    private: EphemeralPrivateKey,
    public: [u8; 32],
    ask: Vec<u8>,
}

impl Asking {
    pub fn new(me: &About) -> Asking {
        let (private, public) = key();
        let mut ask = me.json();
        ask["commitment"] = json!(hex(&commitment(me.id, &public)));
        Asking {
            private,
            public,
            ask: ask.to_string().into_bytes(),
        }
    }

    /// The first step's body.
    pub fn ask(&self) -> &[u8] {
        &self.ask
    }

    /// The third step's body, and what was agreed on.
    pub fn finish(self, me: Id, answer: &[u8]) -> Option<(Vec<u8>, Agreed)> {
        let value: Value = serde_json::from_slice(answer).ok()?;
        let them = About::parse(&value)?;
        let other = unhex(value["key"].as_str()?)?;
        let seen = seen(&self.ask, answer, &self.public);
        let reveal = json!({"id": me.to_string(), "key": hex(&self.public)});
        let agreed = agree(self.private, &other, seen, them)?;
        Some((reveal.to_string().into_bytes(), agreed))
    }
}

/// The asked printer, until it has the other's key.
pub struct Asked {
    private: EphemeralPrivateKey,
    commitment: [u8; 32],
    ask: Vec<u8>,
    answer: Vec<u8>,
    pub them: About,
}

impl Asked {
    pub fn new(me: &About, ask: &[u8]) -> Option<Asked> {
        let value: Value = serde_json::from_slice(ask).ok()?;
        let them = About::parse(&value)?;
        let commitment = unhex(value["commitment"].as_str()?)?;
        let (private, public) = key();
        let mut answer = me.json();
        answer["key"] = json!(hex(&public));
        Some(Asked {
            private,
            commitment,
            ask: ask.to_vec(),
            answer: answer.to_string().into_bytes(),
            them,
        })
    }

    /// The second step's body.
    pub fn answer(&self) -> &[u8] {
        &self.answer
    }

    pub fn finish(self, reveal: &[u8]) -> Option<Agreed> {
        let value: Value = serde_json::from_slice(reveal).ok()?;
        let public: [u8; 32] = unhex(value["key"].as_str()?)?;
        if !same(&commitment(self.them.id, &public), &self.commitment) {
            return None;
        }
        agree(self.private, &public, seen(&self.ask, &self.answer, &public), self.them)
    }
}

/// What the other printer says sealed, for the question on this one.
#[derive(Default)]
struct Said {
    /// What the others in its group are called, which come with it.
    others: Vec<String>,
    /// The kinds it shares.
    share: Protocols,
}

impl Said {
    fn read(value: &Value) -> Said {
        Said {
            others: group::names(&value["others"]),
            share: protocols(&value["share"]),
        }
    }
}

/// A pairing the operators are asked about.
pub struct Pairing {
    /// This printer asked, at this address. None on the asked printer.
    pub asking: Option<Ipv4Addr>,
    pub agreed: Agreed,
    /// Where the asking printer is, as nginx saw it.
    from: Option<Ipv4Addr>,
    /// The asked printer shows nothing before the first sealed request, which only the printer it agreed with can make.
    pub shown: bool,
    /// Accepted here, and the other printer hasn't used its key yet.
    pub accepted: bool,
    until: Instant,
    /// The same as seconds since 1970.
    pub expires: u64,
    /// When the other printer last asked or answered.
    heard: Instant,
    said: Said,
}

/// The pairings of this printer now, all in memory alone.
#[derive(Default)]
pub struct Pairings {
    pub now: Option<Pairing>,
    /// This printer is asking another, which can take some seconds.
    busy: bool,
    asked: Option<(Asked, Option<Ipv4Addr>, Instant)>,
    last_ask: Option<Instant>,
    /// How pairings ended that the asking printer hasn't heard of yet.
    ends: Vec<(Id, Secret, &'static str, Instant)>,
    /// The devices declined, by ID and by address, and when.
    ignored: Vec<(Option<Id>, Option<Ipv4Addr>, Instant)>,
    /// Why the last one ended, for the UIs, until the next or until it's closed.
    pub ended: Option<(&'static str, String)>,
}

impl Pairings {
    fn ignores(&mut self, id: Id, address: Option<Ipv4Addr>) -> bool {
        self.ignored
            .retain(|(_, _, since)| since.elapsed() < clock::seconds(IGNORED));
        self.ignored
            .iter()
            .any(|(known, at, _)| *known == Some(id) || at.is_some() && *at == address)
    }

    fn ignore(&mut self, id: Id, address: Option<Ipv4Addr>) {
        if self.ignored.len() >= MAX_IGNORED {
            self.ignored.remove(0);
        }
        self.ignored.push((Some(id), address, Instant::now()));
    }

    /// End the pairing on the asked printer, and keep the outcome for the asking one.
    fn end(&mut self, outcome: &'static str) -> Option<Pairing> {
        let pairing = self.now.take()?;
        self.ends
            .retain(|(_, _, _, since)| since.elapsed() < clock::seconds(SILENT));
        if self.ends.len() >= 4 {
            self.ends.remove(0);
        }
        let agreed = &pairing.agreed;
        self.ends
            .push((agreed.them.id, agreed.secret.clone(), outcome, Instant::now()));
        Some(pairing)
    }

    /// The pairing going on now, for the UIs. `ours` is what this printer shares, and `models` are those of its group.
    pub fn shown(&self, ours: &Protocols, models: &BTreeSet<String>) -> Option<Value> {
        let now = self.now.as_ref().filter(|now| now.shown)?;
        let them = &now.agreed.them;
        let side = if now.asking.is_some() { "asking" } else { "asked" };
        let address = now.asking.or(now.from).map(|address| address.to_string());
        // The others of its group come without their models, and one of them may be of a model here.
        let queue = models.contains(&them.model) || !now.said.others.is_empty();
        let share = ours.keys().filter(|kind| common(ours, &now.said.share, **kind));
        let share = share.filter(|kind| kind.has_switch() && (**kind != Kind::Queue || queue));
        let share: Vec<&str> = share.map(|kind| kind.name()).collect();
        Some(json!({"side": side, "share": share,
                    "printer": {"id": them.id.to_string(), "name": called(them), "model": them.model,
                                "version": them.version, "address": address},
                    "group": now.said.others, "digits": now.agreed.digits, "expires": now.expires, "accepted": now.accepted}))
    }

    /// End a pairing nobody answered, or whose other printer went away. Returns whether one was going on.
    pub fn watch(&mut self) -> bool {
        let Some(now) = self.now.as_ref() else {
            return false;
        };
        if now.asking.is_some() {
            return true;
        }
        let name = called(&now.agreed.them);
        if now.until <= Instant::now() && !now.accepted {
            // The asking printer says why. Here the question goes away.
            self.end("timeout");
        } else if now.heard.elapsed() > clock::seconds(SILENT) {
            // One that was accepted and took its key before it went away is in the group when it's back
            // ([`Service::confirm`]). Without the key it asks again.
            let shown = now.shown;
            self.now = None;
            if shown {
                self.ended = Some(("unreachable", name));
            }
        }
        true
    }

    fn free(&self) -> bool {
        let half = self
            .asked
            .as_ref()
            .is_some_and(|(_, _, since)| since.elapsed() < clock::seconds(STEPS));
        !self.busy && self.now.is_none() && !half
    }
}

/// The name to call a printer by.
fn called(about: &About) -> String {
    match about.name.is_empty() {
        true => about.model.clone(),
        false => about.name.clone(),
    }
}

/// The printers in the list `about` sent are itself and those it said its group has.
fn as_named(about: Id, others: &[String], list: &[Entry]) -> bool {
    let listed = list.iter().filter(|entry| !entry.removed);
    let (its, rest): (Vec<_>, Vec<_>) = listed.partition(|entry| entry.id == about);
    let mut listed: Vec<&String> = rest.iter().map(|entry| &entry.name).collect();
    let mut named: Vec<&String> = others.iter().collect();
    listed.sort();
    named.sort();
    its.len() == 1 && listed == named
}

fn json(list: &[Entry]) -> Vec<Value> {
    list.iter().map(Entry::json).collect()
}

impl Inner {
    /// This printer as it asks and answers, and its group.
    fn about(&mut self, own: &super::own::Own) -> Result<(About, &Group), String> {
        let group = self.pairable()?;
        let about = About {
            id: group.me,
            name: own.name.clone(),
            model: own.model.clone(),
            version: own.version.clone(),
        };
        Ok((about, group))
    }

    /// The group, with an identity that another can take in.
    pub fn pairable(&mut self) -> Result<&Group, String> {
        if self.book.group()?.is_spent() {
            self.book.change(Group::renew_spent)?;
        }
        self.book.group()
    }
}

/// What the others of a group are called.
fn others(group: &Group) -> Vec<String> {
    group.printers().map(|(_, member)| member.name.clone()).collect()
}

impl Service {
    // ---- The asking printer ----

    /// Ask the printer at `address` to pair, and show the digits.
    pub fn ask_to_pair(&self, address: Ipv4Addr, wanted: Option<Id>) -> Result<(), Refusal> {
        {
            let mut inner = lock(&self.inner);
            if !inner.pairings.free() {
                return Err(Refusal::new(409, "This printer is being paired already."));
            }
            inner.pairings.busy = true;
            inner.pairings.ended = None;
        }
        let asked = self.agree_with(address, wanted);
        let mut inner = lock(&self.inner);
        inner.pairings.busy = false;
        let (agreed, me, said) = asked?;
        let name = called(&agreed.them);
        let now = Instant::now();
        inner.pairings.now = Some(Pairing {
            asking: Some(address),
            agreed: agreed.clone(),
            from: None,
            shown: true,
            accepted: false,
            until: now + clock::seconds(LASTS),
            expires: clock::unix() as u64 + clock::seconds(LASTS).as_secs(),
            heard: now,
            said,
        });
        drop(inner);
        self.keep_asked(Some(&name));
        log(&format!("Asked {address} to pair"));
        self.push();
        let service = self.handle();
        std::thread::spawn(move || service.follow_pairing(address, me, agreed));
        Ok(())
    }

    fn agree_with(&self, address: Ipv4Addr, wanted: Option<Id>) -> Result<(Agreed, Id, Said), Refusal> {
        let own = self.own.read();
        let none = || Refusal::new(502, format!("No Valve Oil printer that can pair answers at {address}."));
        let greeting: Greeting = Greeting::ask(&self.web, address)
            .map_err(|_| Refusal::new(502, format!("Nothing answers at {address}.")))?
            .ok_or_else(none)?;
        let name = match greeting.name.is_empty() {
            true => address.to_string(),
            false => greeting.name.clone(),
        };
        if wanted.is_some_and(|wanted| wanted != greeting.id) {
            return Err(Refusal::new(502, format!("Another printer answers at {address} now.")));
        }
        if !greeting.known {
            return Err(Refusal::new(
                409,
                format!("{name} has another Valve Oil release. Update both printers first."),
            ));
        }
        let me = {
            let mut inner = lock(&self.inner);
            let (me, group) = inner.about(&own).map_err(|why| Refusal::new(500, why))?;
            if greeting.id == me.id {
                return Err(Refusal::new(409, "That is this printer's own address."));
            }
            if group.printer(greeting.id).is_some() {
                return Err(Refusal::new(409, format!("{name} is paired already.")));
            }
            me
        };
        if !greeting.pair {
            return Err(Refusal::new(409, full()));
        }
        let asking = Asking::new(&me);
        let refused = |error: Error| match error {
            Error::Status(_, body) => {
                let said: Value = serde_json::from_slice(&body).unwrap_or_default();
                Refusal::new(
                    409,
                    match said["reason"].as_str() {
                        Some("busy") => format!("{name} is being paired already. Try again in a moment."),
                        Some("declined") => format!("{name} declined. It can be asked again after 10 minutes."),
                        Some("full") => full(),
                        _ => format!("{name} can't pair now."),
                    },
                )
            }
            Error::Away(_) => Refusal::new(502, format!("{name} stopped answering.")),
        };
        let answer = self
            .web
            .post(address, "pair/ask", asking.ask(), WAIT)
            .map_err(refused)?;
        let changed = || Refusal::new(502, "Something on the network changed what the printers sent.");
        let (reveal, agreed) = asking.finish(me.id, &answer).ok_or_else(changed)?;
        if agreed.them.id != greeting.id {
            return Err(changed());
        }
        self.web.post(address, "pair/key", &reveal, WAIT).map_err(refused)?;
        // Opens only when both printers saw the same bytes, so a change on the way ends here rather than with digits.
        match self.ask_outcome(address, me.id, &agreed, &Ask::Wait) {
            Ok(answer) if answer["state"] == "full" => Err(Refusal::new(409, full())),
            Ok(answer) => Ok((agreed, me.id, Said::read(&answer))),
            Err(Error::Status(200 | 403, _)) => Err(changed()),
            Err(_) => Err(refused(Error::Away(String::new()))),
        }
    }

    /// Ask the asked printer how its operator decided, or tell it what `ask` says.
    fn ask_outcome(&self, address: Ipv4Addr, me: Id, agreed: &Agreed, ask: &Ask) -> Result<Value, Error> {
        let mut text = json!({"cancel": matches!(ask, Ask::Cancel)});
        let own = self.own.last();
        if let Some(group) = lock(&self.inner).book.known() {
            text["others"] = json!(others(group));
            text["share"] = protocols_json(&shared_kinds(group, &own));
        }
        if let Ask::Join(list) = ask {
            text["printers"] = json!(json(list));
        }
        let text = text.to_string();
        let them = agreed.them.id;
        let (body, salt) = seal::request(&agreed.secret, Use::Pairing, me, them, text.as_bytes());
        let answer = self.web.post(address, "pair/result", &body, WAIT)?;
        seal::open_answer(&agreed.secret, Use::Pairing, them, me, &salt, &answer)
            .and_then(|text| serde_json::from_slice(&text).ok())
            .ok_or(Error::Status(200, Vec::new()))
    }

    /// Wait for the asked printer's operator.
    fn follow_pairing(&self, address: Ipv4Addr, me: Id, agreed: Agreed) {
        let reason = loop {
            std::thread::sleep(clock::seconds(POLL));
            let Some((until, heard)) = self.still_asking(&agreed) else {
                // Cancelled here.
                let _ = self.ask_outcome(address, me, &agreed, &Ask::Cancel);
                return;
            };
            match self.ask_outcome(address, me, &agreed, &Ask::Wait) {
                Ok(answer) => match answer["state"].as_str() {
                    Some("accepted") => match self.join(address, me, &agreed, &answer["printers"]) {
                        Ok(true) => return self.keep_asked(None),
                        // The next round asks again, or tells the other printer that it was cancelled here.
                        Ok(false) => {}
                        Err(reason) => break reason,
                    },
                    Some("declined") => break "declined",
                    Some("timeout") => break "timeout",
                    // One that filled up meanwhile isn't the group the operators were asked about either.
                    Some("changed" | "full") => break "changed",
                    // The asked printer decides, so its last moment counts here too.
                    _ if Instant::now() > until + clock::seconds(POLL * 5.0) => break "timeout",
                    _ => {
                        let mut inner = lock(&self.inner);
                        let now = inner.pairings.now.as_mut();
                        if let Some(now) = now.filter(|now| now.agreed.secret == agreed.secret) {
                            now.heard = Instant::now();
                            now.said = Said::read(&answer);
                        }
                        drop(inner);
                        self.push();
                    }
                },
                // It doesn't know the key any more.
                Err(Error::Status(403, _)) => break "restarted",
                Err(_) if heard.elapsed() > clock::seconds(SILENT) => break "unreachable",
                Err(_) => {}
            }
        };
        {
            let mut inner = lock(&self.inner);
            let mine = inner.pairings.now.take_if(|now| now.agreed.secret == agreed.secret);
            if mine.is_some() {
                inner.pairings.ended = Some((reason, called(&agreed.them)));
            }
        }
        log(&format!("Pairing with {address} ended: {reason}"));
        self.keep_asked(None);
        self.push();
    }

    /// When this pairing ends and the other printer was last heard, or None once it is over here.
    fn still_asking(&self, agreed: &Agreed) -> Option<(Instant, Instant)> {
        let inner = lock(&self.inner);
        let now = inner.pairings.now.as_ref();
        now.filter(|now| now.asking.is_some() && now.agreed.secret == agreed.secret)
            .map(|now| (now.until, now.heard))
    }

    /// The asked printer's operator accepted and it sent its list, so it gets this printer's, and this printer is in its
    /// group from here on. False when it was cancelled here meanwhile or has to be asked again, or why it can't be.
    fn join(&self, address: Ipv4Addr, me: Id, agreed: &Agreed, list: &Value) -> Result<bool, &'static str> {
        let them = agreed.them.id;
        let has = |list: &[Entry], id| list.iter().any(|entry| entry.id == id && !entry.removed);
        let theirs = Entry::list(list).filter(|list| has(list, them)).ok_or("changed")?;
        let mine = self.entries().map_err(|_| "unsaved")?;
        // It joins the two just the same.
        if Group::too_many(&Group::joined(&mine, &theirs, [me, them])) {
            return Err("changed");
        }
        let answer = match self.ask_outcome(address, me, agreed, &Ask::Join(mine)) {
            Ok(answer) if answer["state"] == "joined" => answer,
            Ok(answer) if answer["state"] == "waiting" => return Ok(false),
            Ok(_) => return Err("changed"),
            Err(_) => return Ok(false),
        };
        let entries = Entry::list(&answer["printers"])
            .filter(|list| has(list, them) && has(list, me))
            .ok_or("changed")?;
        let joined = {
            let mut inner = lock(&self.inner);
            let mine = inner.pairings.now.as_ref();
            if mine.is_none_or(|now| now.agreed.secret != agreed.secret) {
                return Ok(false);
            }
            let joined = inner.book.change(|group| {
                let merged = group.join(&entries);
                group.pair(them, agreed.secret.clone());
                if let Some(member) = group.printer_mut(them) {
                    // The key was checked here, with the digits.
                    member.address = Some(address);
                    member.version = agreed.them.version.clone();
                }
                merged
            });
            inner.pairings.now.take_if(|_| joined.is_ok());
            joined.map_err(|why| {
                log(&why);
                "unsaved"
            })?
        };
        log(&format!("Paired with {address}"));
        self.group_changed();
        self.may_be_at(joined);
        Ok(true)
    }

    /// Stop asking, or close why the last pairing ended.
    pub fn cancel_pairing(&self) {
        let mut inner = lock(&self.inner);
        inner.pairings.ended = None;
        let mine = inner.pairings.now.take_if(|now| now.asking.is_some());
        drop(inner);
        if mine.is_some() {
            self.keep_asked(None);
        }
    }

    // ---- The asked printer ----

    /// Answer a request to pair, or say why not with `reason`.
    pub fn asked_to_pair(&self, body: &[u8], from: Option<Ipv4Addr>) -> Result<Vec<u8>, &'static str> {
        let own = self.own.read();
        let mut inner = lock(&self.inner);
        let gap = |last: Instant| last.elapsed() < clock::seconds(ASK_GAP);
        if !inner.pairings.free() || inner.pairings.last_ask.is_some_and(gap) {
            return Err("busy");
        }
        let id = serde_json::from_slice::<Value>(body)
            .ok()
            .and_then(|ask| Id::parse(ask["id"].as_str()?))
            .ok_or("unknown")?;
        if inner.pairings.ignores(id, from) {
            return Err("declined");
        }
        inner.pairings.last_ask = Some(Instant::now());
        let (me, group) = inner.about(&own).map_err(|_| "unavailable")?;
        if id == me.id || group.printer(id).is_some() {
            return Err("paired");
        }
        if is_full(group, 1) {
            return Err("full");
        }
        let asked = Asked::new(&me, body).ok_or("unknown")?;
        let answer = asked.answer().to_vec();
        inner.pairings.asked = Some((asked, from, Instant::now()));
        Ok(answer)
    }

    /// Take the asking printer's key.
    pub fn asked_with_key(&self, body: &[u8]) -> Result<(), &'static str> {
        let mut inner = lock(&self.inner);
        let id = serde_json::from_slice::<Value>(body)
            .ok()
            .and_then(|reveal| Id::parse(reveal["id"].as_str()?))
            .ok_or("unknown")?;
        // Only the printer that asked can use its request up.
        let asked = inner.pairings.asked.take_if(|(asked, _, _)| asked.them.id == id);
        let (asked, from, since) = asked.ok_or("unknown")?;
        if since.elapsed() > clock::seconds(STEPS) || inner.pairings.now.is_some() {
            return Err("unknown");
        }
        let agreed = asked.finish(body).ok_or("changed")?;
        let now = Instant::now();
        inner.pairings.now = Some(Pairing {
            asking: None,
            agreed,
            from,
            shown: false,
            accepted: false,
            until: now + clock::seconds(LASTS),
            expires: clock::unix() as u64 + clock::seconds(LASTS).as_secs(),
            heard: now,
            said: Said::default(),
        });
        drop(inner);
        self.wake();
        Ok(())
    }

    /// Answer the asking printer's sealed request for the outcome; None when no pairing here made its key.
    pub fn outcome(&self, head: &Head, held: &[u8]) -> Option<Vec<u8>> {
        let own = self.own.last();
        let mut inner = lock(&self.inner);
        let group = inner.book.group().ok()?;
        let (me, names, share) = (group.me, others(group), shared_kinds(group, &own));
        let mine = group.entries(&own.name, &own.model);
        if head.to != me {
            return None;
        }
        let pairing = inner.pairings.now.as_ref().filter(|now| now.asking.is_none());
        let accepted = inner.book.known().and_then(|group| group.accepted.as_ref());
        let known: Vec<Secret> = pairing
            .filter(|now| now.agreed.them.id == head.from)
            .map(|now| now.agreed.secret.clone())
            .into_iter()
            // After a restart too.
            .chain(
                accepted
                    .filter(|made| made.id == head.from)
                    .map(|made| made.key.clone()),
            )
            .chain(
                inner
                    .pairings
                    .ends
                    .iter()
                    .filter(|(id, ..)| *id == head.from)
                    .map(|(_, secret, ..)| secret.clone()),
            )
            .collect();
        let (secret, text) = known
            .into_iter()
            .find_map(|secret| Some((secret.clone(), seal::open_request(&secret, Use::Pairing, head, held)?)))?;
        let ask: Value = serde_json::from_slice(&text).ok()?;
        let cancel = ask["cancel"] == true;
        let more = 1 + group::names(&ask["others"]).len();
        let full = inner.book.known().is_some_and(|group| is_full(group, more));
        let mut answer = json!({"state": "waiting"});
        let ended = inner.pairings.ends.iter().find(|(_, made, ..)| *made == secret);
        if let Some((_, _, outcome, _)) = ended {
            answer = json!({"state": outcome});
        } else if let Some(accepted) = inner
            .book
            .known()
            .and_then(|group| group.accepted.clone())
            .filter(|made| made.key == secret)
        {
            let list = Entry::list(&ask["printers"]);
            if cancel {
                let _ = inner.book.change(|group| group.accepted = None);
                inner.pairings.now = None;
            } else {
                answer = match list {
                    None => json!({"state": "accepted", "printers": json(&mine)}),
                    Some(theirs) => match inner.join_accepted(&accepted, &mine, &theirs) {
                        Ok(joined) => json!({"state": "joined", "printers": json(&joined)}),
                        Err(why) => json!({"state": why}),
                    },
                };
            }
        } else if let Some(now) = &mut inner.pairings.now {
            let said = Said::read(&ask);
            now.heard = Instant::now();
            if cancel {
                inner.pairings.now = None;
            } else if now.shown && now.said.others != said.others {
                // Its group changed since it asked, and the operator is shown the one it named.
                inner.pairings.end("changed");
            } else if full {
                inner.pairings.end("full");
                answer = json!({"state": "full"});
            } else {
                now.shown = true;
                now.said = said;
                answer["others"] = json!(names);
                answer["share"] = protocols_json(&share);
                inner.pairings.ended = None;
            }
        }
        drop(inner);
        self.push();
        Some(seal::answer(
            &secret,
            Use::Pairing,
            me,
            head.from,
            &head.salt,
            answer.to_string().as_bytes(),
        ))
    }

    /// The operator accepts the printer that asked and whose `digits` they saw. It is in the group once it has used its
    /// key.
    pub fn accept_pairing(&self, digits: &str) -> Result<(), Refusal> {
        let mut inner = lock(&self.inner);
        inner.book.group().map_err(|why| Refusal::new(500, why))?;
        let Some(now) = inner
            .pairings
            .now
            .as_ref()
            .filter(|now| now.asking.is_none() && now.shown)
        else {
            return Err(Refusal::new(409, "No printer is asking to pair any more."));
        };
        if now.agreed.digits != digits {
            let name = called(&now.agreed.them);
            return Err(Refusal::new(
                409,
                format!("{name} is asking to pair now. Compare the digits again."),
            ));
        }
        if now.accepted {
            return Ok(());
        }
        let accepted = Accepted {
            id: now.agreed.them.id,
            key: now.agreed.secret.clone(),
            others: now.said.others.clone(),
            joined: None,
        };
        let saved = inner.book.change(|group| group.accepted = Some(accepted));
        saved.map_err(|why| Refusal::new(500, why))?;
        if let Some(now) = &mut inner.pairings.now {
            now.accepted = true;
        }
        Ok(())
    }

    pub fn decline_pairing(&self) {
        let mut inner = lock(&self.inner);
        let asked = inner.pairings.now.as_ref();
        if asked.is_none_or(|now| now.asking.is_some() || now.accepted) {
            return;
        }
        if let Some(pairing) = inner.pairings.end("declined") {
            inner.pairings.ignore(pairing.agreed.them.id, pairing.from);
        }
    }
}

impl Inner {
    /// Join the list of the printer accepted here with this one's, and keep both until it has used its key. Or why the
    /// pairing ends.
    fn join_accepted(
        &mut self,
        accepted: &Accepted,
        mine: &[Entry],
        theirs: &[Entry],
    ) -> Result<Vec<Entry>, &'static str> {
        let me = self.book.known().ok_or("changed")?.me;
        let joined = Group::joined(mine, theirs, [me, accepted.id]);
        if !as_named(accepted.id, &accepted.others, theirs) || Group::too_many(&joined) {
            let _ = self.book.change(|group| group.accepted = None);
            self.pairings.now = None;
            return Err("changed");
        }
        let kept = Accepted {
            joined: Some(joined.clone()),
            ..accepted.clone()
        };
        let saved = self.book.change(|group| group.accepted = Some(kept));
        // Asked again until it can be saved.
        saved.map_err(|_| "waiting")?;
        Ok(joined)
    }
}

/// Whether a group has no room for `more` printers.
fn is_full(group: &Group, more: usize) -> bool {
    group.printers().count() + 1 + more > group::MAX_PRINTERS
}

fn full() -> String {
    format!("A group holds at most {} printers.", group::MAX_PRINTERS)
}

/// The address in what an operator typed, off the service's lock, since a name is looked up.
pub fn address(text: &str) -> Result<Ipv4Addr, Refusal> {
    web::typed(text).map_err(|why| Refusal::new(400, why))
}

#[cfg(test)]
mod tests {
    use super::super::own_kinds;
    use super::*;

    fn about(name: &str) -> About {
        About {
            id: Id::new(),
            name: name.into(),
            model: "max4".into(),
            version: "26.12.30.1".into(),
        }
    }

    #[test]
    fn both_printers_show_the_same_digits_and_have_the_same_key() {
        let (one, two) = (about("Max 4"), about("Plus 5"));
        let asking = Asking::new(&one);
        let asked = Asked::new(&two, asking.ask()).unwrap();
        assert_eq!(asked.them, one);
        let answer = asked.answer().to_vec();
        let (reveal, first) = asking.finish(one.id, &answer).unwrap();
        let second = asked.finish(&reveal).unwrap();
        assert_eq!(first.them, two);
        assert_eq!(first.digits, second.digits);
        assert_eq!(first.digits.len(), 6);
        assert_eq!(first.secret, second.secret);
        // Neither key goes over the network.
        for sent in [&answer, &reveal] {
            assert!(!String::from_utf8_lossy(sent).contains(&first.secret.text()));
        }
    }

    #[test]
    fn a_device_in_between_makes_the_digits_differ() {
        let (one, two) = (about("Max 4"), about("Plus 5"));
        let mut same = 0;
        for _ in 0..20 {
            let asking = Asking::new(&one);
            // It asks the Plus 5 as the Max 4, and answers the Max 4 as the Plus 5, each with a key of its own.
            let as_one = Asking::new(&one);
            let asked = Asked::new(&two, as_one.ask()).unwrap();
            let as_two = Asked::new(&two, asking.ask()).unwrap();
            let (_, first) = asking.finish(one.id, as_two.answer()).unwrap();
            let (reveal, _) = as_one.finish(one.id, asked.answer()).unwrap();
            let second = asked.finish(&reveal).unwrap();
            assert_ne!(first.secret, second.secret);
            same += usize::from(first.digits == second.digits);
        }
        assert_eq!(same, 0);
    }

    #[test]
    fn anything_changed_on_the_way_is_noticed() {
        let (one, two) = (about("Max 4"), about("Plus 5"));
        // Another name for the printer that asks.
        let asking = Asking::new(&one);
        let ask = String::from_utf8(asking.ask().to_vec())
            .unwrap()
            .replace("Max 4", "Max 5");
        let asked = Asked::new(&two, ask.as_bytes()).unwrap();
        let (reveal, first) = asking.finish(one.id, asked.answer()).unwrap();
        let second = asked.finish(&reveal).unwrap();
        assert_ne!(first.secret, second.secret);
        assert_ne!(first.digits, second.digits);
        // A key that isn't the one the hash was of.
        let (asking, other) = (Asking::new(&one), Asking::new(&one));
        let asked = Asked::new(&two, asking.ask()).unwrap();
        let (reveal, _) = other.finish(one.id, asked.answer()).unwrap();
        assert!(asked.finish(&reveal).is_none());
        // A key that agrees on the same secret with every other.
        let asked = Asked::new(&two, Asking::new(&one).ask()).unwrap();
        let mut answer: Value = serde_json::from_slice(asked.answer()).unwrap();
        answer["key"] = json!("00".repeat(32));
        assert!(Asking::new(&one)
            .finish(one.id, answer.to_string().as_bytes())
            .is_none());
    }

    /// A printer that is paired with two others.
    fn paired(name: &str) -> (std::sync::Arc<Service>, Vec<Entry>) {
        use super::super::{carry::Carrier, web::Web};
        let dir = group::tests::folder(name);
        let mut book = group::Book::open(dir.join("printers.json"), dir.join("group.json"));
        let others: Vec<Entry> = ["Plus 5", "Smart 5"]
            .map(|name| Entry {
                id: Id::new(),
                count: 1,
                removed: false,
                public: vo_common::random::random(),
                name: name.into(),
                model: "plus5".into(),
                address: Some(Ipv4Addr::new(192, 168, 1, 77)),
            })
            .into();
        book.change(|group| group.join(&others)).unwrap();
        let carrier = Carrier::new(dir.join("read.json"), Default::default());
        let stats = super::super::Stats::open(dir.join("print-stats.json"), dir.join("group.json"));
        let desk = Box::new(super::super::queue::Moonraker::new(Web::new()));
        let takes = super::super::queue::Takes::open(dir.join("takes.json"));
        (Service::build(Web::new(), book, carrier, stats, desk, takes), others)
    }

    /// What another device gets for `text` sealed as the asking printer.
    fn result(service: &Service, me: Id, agreed: &Agreed, text: &Value) -> Value {
        let them = agreed.them.id;
        let (body, salt) = seal::request(&agreed.secret, Use::Pairing, me, them, text.to_string().as_bytes());
        let answer = service
            .outcome(&Head::read(&body).unwrap(), &body[seal::HEAD..])
            .unwrap();
        let text = seal::open_answer(&agreed.secret, Use::Pairing, them, me, &salt, &answer).unwrap();
        serde_json::from_slice(&text).unwrap()
    }

    #[test]
    fn a_device_that_asks_learns_who_the_others_are_only_once_it_is_accepted() {
        let (service, others) = paired("ask");
        let me = about("Q2");
        let asking = Asking::new(&me);
        let answer = service.asked_to_pair(asking.ask(), None).unwrap();
        // No more than the greeting, and the key for this.
        let sent: Value = serde_json::from_slice(&answer).unwrap();
        let mut fields: Vec<&String> = sent.as_object().unwrap().keys().collect();
        fields.sort();
        assert_eq!(fields, ["id", "key", "model", "name", "protocol", "version"]);
        let (reveal, agreed) = asking.finish(me.id, &answer).unwrap();
        service.asked_with_key(&reveal).unwrap();
        assert!(lock(&service.inner)
            .pairings
            .shown(&own_kinds(), &BTreeSet::new())
            .is_none());
        // The names and what is shared, sealed, and nothing else, also when it sends a list before its time.
        let list = json!([{"id": me.id.to_string(), "count": 1, "removed": false, "public": "07".repeat(32), "name": "Q2",
                           "model": "q2", "address": null}]);
        for ask in [json!({"others": []}), json!({"others": [], "printers": list})] {
            let mut waiting = result(&service, me.id, &agreed, &ask);
            waiting["others"].as_array_mut().unwrap().sort_by_key(Value::to_string);
            let share = protocols_json(&own_kinds());
            assert_eq!(
                waiting,
                json!({"state": "waiting", "others": ["Plus 5", "Smart 5"], "share": share})
            );
        }
        // The operator accepts what they saw, and nothing that took its place.
        let shown = lock(&service.inner)
            .pairings
            .shown(&own_kinds(), &BTreeSet::new())
            .unwrap();
        assert_eq!(shown["digits"], json!(agreed.digits));
        // It hasn't said that it shares anything.
        assert_eq!(shown["share"], json!([]));
        let said = json!({"others": [], "share": {"filaments": [1, 2], "presets": [], "alerts": [9], "later": [1]}});
        result(&service, me.id, &agreed, &said);
        let shown = lock(&service.inner)
            .pairings
            .shown(&own_kinds(), &BTreeSet::new())
            .unwrap();
        assert_eq!(shown["share"], json!(["filaments"]));
        let other = if agreed.digits == "000000" { "000001" } else { "000000" };
        let refused = service.accept_pairing(other).unwrap_err();
        assert!(refused.message.contains("Q2 is asking to pair now"));
        assert_eq!(
            result(&service, me.id, &agreed, &json!({"others": []}))["state"],
            "waiting"
        );
        service.accept_pairing(&agreed.digits).unwrap();
        let accepted = result(&service, me.id, &agreed, &json!({"others": []}));
        assert_eq!(
            (&accepted["state"], accepted["printers"].as_array().unwrap().len()),
            (&json!("accepted"), 3)
        );
        // It isn't in the group before it has sent its own list, which has to be the one the operator was asked about.
        assert_eq!(lock(&service.inner).book.known().unwrap().printers().count(), 2);
        let joined = result(&service, me.id, &agreed, &json!({"others": [], "printers": list}));
        assert_eq!(
            (&joined["state"], joined["printers"].as_array().unwrap().len()),
            (&json!("joined"), 4)
        );
        let mut more = list.clone();
        more.as_array_mut().unwrap().push(others[0].json());
        more[1]["id"] = json!(Id::new().to_string());
        let changed = result(&service, me.id, &agreed, &json!({"others": [], "printers": more}));
        assert_eq!(changed, json!({"state": "changed"}));
        assert!(lock(&service.inner).book.known().unwrap().accepted.is_none());
    }

    #[test]
    fn a_group_without_room_for_all_of_the_other_is_full() {
        let (service, _) = paired("full");
        let me = about("Q2");
        let asking = Asking::new(&me);
        let answer = service.asked_to_pair(asking.ask(), None).unwrap();
        let (reveal, agreed) = asking.finish(me.id, &answer).unwrap();
        service.asked_with_key(&reveal).unwrap();
        // 3 printers here and 14 there.
        let ask = json!({"others": vec!["Max 4"; 13]});
        assert_eq!(result(&service, me.id, &agreed, &ask), json!({"state": "full"}));
        assert!(lock(&service.inner)
            .pairings
            .shown(&own_kinds(), &BTreeSet::new())
            .is_none());
        assert!(service.accept_pairing(&agreed.digits).is_err());
    }

    #[test]
    fn a_request_that_isnt_one_is_refused() {
        let me = about("Plus 5");
        let good: Value = serde_json::from_slice(Asking::new(&about("Max 4")).ask()).unwrap();
        for (field, value) in [("protocol", json!(2)), ("id", json!("x")), ("commitment", json!("00"))] {
            let mut ask = good.clone();
            ask[field] = value;
            assert!(Asked::new(&me, ask.to_string().as_bytes()).is_none(), "{field}");
        }
        for body in [&b""[..], b"{", b"[]", b"null", &[0xff; 40]] {
            assert!(Asked::new(&me, body).is_none());
        }
    }
}
