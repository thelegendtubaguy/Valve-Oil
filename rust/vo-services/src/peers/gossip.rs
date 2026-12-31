//! Who of the group is there, and news, by SWIM gossip through the `foca` library.
//!
//! Each printer asks one other, by turns, whether it's there. When no answer comes, it has three more ask, and tells
//! the others only then that the printer may be gone. That one has time to say it isn't before it counts as away. What
//! a printer sends for this doesn't grow with the group.
//!
//! News rides on the same packets: what a printer is, what it does, how far its logs go, and its alerts ([`Topic`]).
//! There is one piece of news for each topic and printer, and a newer one takes its place. Nothing secret is news, and
//! no change to a shared item.
//!
//! This holds no thread, socket, or clock. [`Gossip::packet`] takes a packet that arrived, [`Gossip::turn`] does what
//! is due, and [`Gossip::take_out`] gives the packets to send. The list of printers in `printers.json` says who belongs
//! ([`Gossip::set_members`]). A packet that isn't from one of them, and what one says of another printer that isn't,
//! never reaches `foca`.
//!
//! A printer is known by its ID and by a number that goes up at each start and each time it comes back after it counted
//! as away ([`Name`]). An address isn't part of it, so a new one changes nothing here.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::num::{NonZeroU8, NonZeroUsize};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use bytes::{Buf, BufMut};
use foca::{
    BroadcastHandler, Codec, Config, Foca, Header, Identity, Invalidates, Member, Message, Notification,
    PeriodicParams, Runtime, State, Timer,
};
use rand::rngs::SmallRng;
use rand::SeedableRng;
use ring::digest;
use serde_json::{json, Map, Value};
use vo_common::clock;

use super::seal::{hex, Id};

/// How often a printer asks another whether it's there, in seconds.
const PROBE: f64 = 10.0;
/// How long that one has before others are asked to try.
const PROBE_ANSWER: f64 = 4.0;
/// How long a printer that didn't answer anyone has to say it's there, before it counts as away.
const SUSPECTED: f64 = 30.0;
const ASKED_TO_TRY: NonZeroUsize = NonZeroUsize::new(3).unwrap();
/// How often news and who came and went is passed on while there is any, in seconds, to one printer each time.
const PASS_ON: f64 = 5.0;
/// The least time between two rounds in which a printer tells three others something urgent itself.
const TELL: f64 = 2.0;
/// How often a printer that is away is tried again, in seconds, and the first time after a start or a new list.
const TRY_AGAIN: f64 = 60.0;
const TRY_FIRST: f64 = 5.0;
const TRIED: usize = 2;
/// How long one counts as away before it's forgotten and starts as a new one, in seconds.
const FORGET: f64 = 24.0 * 3600.0;
/// The largest packet, far above what a TCP connection sends at once anyway.
pub const MAX_PACKET: usize = 16 * 1024;
/// The largest piece of news.
const MAX_NEWS: usize = 8 * 1024;
/// How many others' logs a printer reads.
pub const FOLLOWED: usize = 3;

/// A printer in the gossip.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Name {
    pub id: Id,
    pub run: u64,
}

impl Identity for Name {
    type Addr = Id;

    fn renew(&self) -> Option<Name> {
        Some(Name {
            run: self.run.checked_add(1)?,
            ..*self
        })
    }

    fn addr(&self) -> Id {
        self.id
    }

    fn win_addr_conflict(&self, other: &Name) -> bool {
        self.run > other.run
    }
}

/// A packet that isn't one, or news that isn't.
#[derive(Debug)]
pub struct Odd;

impl fmt::Display for Odd {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "it can't be read")
    }
}

impl std::error::Error for Odd {}

/// How packets are written.
struct Wire;

const NAME: usize = 24;
const MEMBER: usize = NAME + 3;

fn read_name(from: &mut impl Buf) -> Result<Name, Odd> {
    if from.remaining() < NAME {
        return Err(Odd);
    }
    let mut id = [0u8; 16];
    from.copy_to_slice(&mut id);
    Ok(Name {
        id: Id(id),
        run: from.get_u64(),
    })
}

fn put_name(name: &Name, to: &mut Vec<u8>) {
    to.put_slice(&name.id.0);
    to.put_u64(name.run);
}

fn read_u8(from: &mut impl Buf) -> Result<u8, Odd> {
    from.try_get_u8().map_err(|_| Odd)
}

/// Write `text` whole or not at all.
fn put_whole(text: &[u8], mut to: impl BufMut) -> Result<(), Odd> {
    if to.remaining_mut() < text.len() {
        return Err(Odd);
    }
    to.put_slice(text);
    Ok(())
}

impl Codec<Name> for Wire {
    type Error = Odd;

    fn encode_header(&mut self, header: &Header<Name>, to: impl BufMut) -> Result<(), Odd> {
        let mut text = Vec::with_capacity(3 * NAME + 4);
        put_name(&header.src, &mut text);
        text.put_u16(header.src_incarnation);
        put_name(&header.dst, &mut text);
        let (kind, other, number) = match &header.message {
            Message::Ping(number) => (0, None, Some(number)),
            Message::Ack(number) => (1, None, Some(number)),
            Message::PingReq { target, probe_number } => (2, Some(target), Some(probe_number)),
            Message::IndirectPing { origin, probe_number } => (3, Some(origin), Some(probe_number)),
            Message::IndirectAck { target, probe_number } => (4, Some(target), Some(probe_number)),
            Message::ForwardedAck { origin, probe_number } => (5, Some(origin), Some(probe_number)),
            Message::Announce => (6, None, None),
            Message::Feed => (7, None, None),
            Message::Gossip => (8, None, None),
            Message::Broadcast => (9, None, None),
            Message::TurnUndead => (10, None, None),
        };
        text.put_u8(kind);
        if let Some(other) = other {
            put_name(other, &mut text);
        }
        if let Some(number) = number {
            text.put_u8(*number);
        }
        put_whole(&text, to)
    }

    fn decode_header(&mut self, mut from: impl Buf) -> Result<Header<Name>, Odd> {
        let src = read_name(&mut from)?;
        let src_incarnation = from.try_get_u16().map_err(|_| Odd)?;
        let dst = read_name(&mut from)?;
        let message = match read_u8(&mut from)? {
            0 => Message::Ping(read_u8(&mut from)?),
            1 => Message::Ack(read_u8(&mut from)?),
            kind @ 2..=5 => {
                let other = read_name(&mut from)?;
                let probe_number = read_u8(&mut from)?;
                match kind {
                    2 => Message::PingReq {
                        target: other,
                        probe_number,
                    },
                    3 => Message::IndirectPing {
                        origin: other,
                        probe_number,
                    },
                    4 => Message::IndirectAck {
                        target: other,
                        probe_number,
                    },
                    _ => Message::ForwardedAck {
                        origin: other,
                        probe_number,
                    },
                }
            }
            6 => Message::Announce,
            7 => Message::Feed,
            8 => Message::Gossip,
            9 => Message::Broadcast,
            10 => Message::TurnUndead,
            _ => return Err(Odd),
        };
        Ok(Header {
            src,
            src_incarnation,
            dst,
            message,
        })
    }

    fn encode_member(&mut self, member: &Member<Name>, to: impl BufMut) -> Result<(), Odd> {
        let mut text = Vec::with_capacity(MEMBER);
        put_name(member.id(), &mut text);
        text.put_u16(member.incarnation());
        text.put_u8(match member.state() {
            State::Alive => 0,
            State::Suspect => 1,
            State::Down => 2,
        });
        put_whole(&text, to)
    }

    fn decode_member(&mut self, mut from: impl Buf) -> Result<Member<Name>, Odd> {
        let name = read_name(&mut from)?;
        let incarnation = from.try_get_u16().map_err(|_| Odd)?;
        let state = match read_u8(&mut from)? {
            0 => State::Alive,
            1 => State::Suspect,
            2 => State::Down,
            _ => return Err(Odd),
        };
        Ok(Member::new(name, incarnation, state))
    }
}

/// A packet from `from` without what it says of printers that aren't in `members`, or None for one that isn't from it or
/// is about another that isn't in the list.
fn only_members(packet: &[u8], from: Id, members: &BTreeSet<Id>) -> Option<Vec<u8>> {
    let mut rest = packet;
    let header = Wire.decode_header(&mut rest).ok()?;
    if header.src.id != from {
        return None;
    }
    match &header.message {
        Message::PingReq { target: other, .. }
        | Message::IndirectPing { origin: other, .. }
        | Message::IndirectAck { target: other, .. }
        | Message::ForwardedAck { origin: other, .. }
            if !members.contains(&other.id) =>
        {
            return None;
        }
        _ => {}
    }
    if rest.len() < 2 || header.message == Message::Broadcast {
        return Some(packet.to_vec());
    }
    let mut kept = packet[..packet.len() - rest.len()].to_vec();
    let at = kept.len();
    let count = rest.get_u16();
    kept.put_u16(0);
    let mut left = 0u16;
    for _ in 0..count {
        let member = Wire.decode_member(&mut rest).ok()?;
        // One about the receiver tells it that it counts as away.
        if members.contains(&member.id().id) || member.id().id == header.dst.id {
            Wire.encode_member(&member, &mut kept).ok()?;
            left += 1;
        }
    }
    kept[at..at + 2].copy_from_slice(&left.to_be_bytes());
    kept.extend_from_slice(rest);
    Some(kept)
}

/// What news is about.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Topic {
    /// Its name, model, and release, what it shares, its addresses, and which list of printers it has.
    About,
    /// What it's doing.
    Doing,
    /// How far its logs go.
    Logs,
    Alerts,
}

impl Topic {
    const ALL: [Topic; 4] = [Topic::About, Topic::Doing, Topic::Logs, Topic::Alerts];

    fn name(self) -> &'static str {
        match self {
            Topic::About => "about",
            Topic::Doing => "doing",
            Topic::Logs => "logs",
            Topic::Alerts => "alerts",
        }
    }

    fn from_name(name: &str) -> Option<Topic> {
        Topic::ALL.into_iter().find(|topic| topic.name() == name)
    }

    /// Whether three others are told at once.
    fn urgent(self) -> bool {
        self != Topic::Doing
    }
}

/// Which of two pieces of news is newer: the printer's run, and a number that goes up within it.
type At = (u64, u64);

#[derive(Clone, Debug)]
struct Item {
    at: At,
    value: Value,
}

/// A piece of news as it is sent.
struct News {
    by: Id,
    topic: Topic,
    item: Item,
}

impl News {
    fn json(&self) -> Value {
        json!({"by": self.by.to_string(), "topic": self.topic.name(), "run": self.item.at.0, "n": self.item.at.1,
               "value": self.item.value})
    }

    fn parse(value: &Value) -> Option<News> {
        Some(News {
            by: Id::parse(value["by"].as_str()?)?,
            topic: Topic::from_name(value["topic"].as_str()?)?,
            item: Item {
                at: (value["run"].as_u64()?, value["n"].as_u64()?),
                value: value["value"].clone(),
            },
        })
    }
}

/// The last news of each printer.
struct Table {
    me: Id,
    members: BTreeSet<Id>,
    items: BTreeMap<(Id, Topic), Item>,
    /// What came since it was last asked for.
    fresh: BTreeSet<(Id, Topic)>,
    /// The highest run others have news of this printer from.
    own_run: u64,
}

impl Table {
    /// Keep news that is new. Returns whether it was.
    fn keep(&mut self, news: News) -> bool {
        if news.by == self.me {
            self.own_run = self.own_run.max(news.item.at.0);
            return false;
        }
        // Dropped rather than passed on, also the news of one that was removed while it was on its way.
        if !self.members.contains(&news.by) {
            return false;
        }
        let known = self.items.get(&(news.by, news.topic));
        if known.is_some_and(|known| known.at >= news.item.at) {
            return false;
        }
        self.fresh.insert((news.by, news.topic));
        self.items.insert((news.by, news.topic), news.item);
        true
    }
}

#[derive(Clone)]
struct Shared(Arc<Mutex<Table>>);

impl Shared {
    fn lock(&self) -> MutexGuard<'_, Table> {
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

pub struct Key(Id, Topic, At);

impl Invalidates for Key {
    fn invalidates(&self, other: &Key) -> bool {
        (self.0, self.1) == (other.0, other.1) && self.2 >= other.2
    }
}

impl BroadcastHandler<Name> for Shared {
    type Key = Key;
    type Error = Odd;

    fn receive_item(&mut self, data: &[u8], sender: Option<&Name>) -> Result<Option<Key>, Odd> {
        // News this release can't read is dropped, and what follows it in the packet is still taken.
        let news = (data.len() <= MAX_NEWS)
            .then(|| News::parse(&serde_json::from_slice(data).ok()?))
            .flatten();
        let Some(news) = news else {
            return Ok(None);
        };
        let key = Key(news.by, news.topic, news.item.at);
        Ok((sender.is_none() || self.lock().keep(news)).then_some(key))
    }
}

/// What `foca` wants done.
struct Effects<'a> {
    now: Instant,
    members: &'a BTreeSet<Id>,
    timers: &'a mut Timers,
    out: &'a mut Vec<(Id, Vec<u8>)>,
    run: &'a mut u64,
}

impl Runtime<Name> for Effects<'_> {
    fn notify(&mut self, notification: Notification<'_, Name>) {
        if let Notification::Rejoin(name) = notification {
            *self.run = name.run;
        }
    }

    fn send_to(&mut self, to: Name, data: &[u8]) {
        if self.members.contains(&to.id) {
            self.out.push((to.id, data.to_vec()));
        }
    }

    fn submit_after(&mut self, event: Timer<Name>, after: Duration) {
        self.timers.next += 1;
        self.timers.waiting.insert((self.now + after, self.timers.next), event);
    }
}

#[derive(Default)]
struct Timers {
    /// By when each is due, and in the order they were set.
    waiting: BTreeMap<(Instant, u64), Timer<Name>>,
    next: u64,
}

pub struct Gossip {
    foca: Foca<Name, Wire, SmallRng, Shared>,
    news: Shared,
    members: BTreeSet<Id>,
    timers: Timers,
    out: Vec<(Id, Vec<u8>)>,
    me: Id,
    run: u64,
    /// The number of this printer's last news, and the run it told all of it in.
    n: u64,
    told_in: u64,
    /// When the printers that never answered are tried again, the wait after that, and whose turn it is.
    try_at: Instant,
    try_wait: f64,
    tried: usize,
    /// When three others were last told something, and when they have to be again.
    told: Option<Instant>,
    tell: Option<Instant>,
}

fn periodic(seconds: f64, count: usize) -> Option<PeriodicParams> {
    Some(PeriodicParams {
        frequency: clock::seconds(seconds),
        num_members: NonZeroUsize::new(count)?,
    })
}

/// How often one piece of news is passed on by a printer, which grows with the logarithm of the group.
fn passes(members: usize) -> NonZeroU8 {
    let bits = usize::BITS - members.leading_zeros();
    NonZeroU8::new(bits as u8 + 2).unwrap_or(NonZeroU8::MIN)
}

fn config(members: usize) -> Config {
    Config {
        probe_period: clock::seconds(PROBE),
        probe_rtt: clock::seconds(PROBE_ANSWER),
        num_indirect_probes: ASKED_TO_TRY,
        max_transmissions: passes(members),
        suspect_to_down_after: clock::seconds(SUSPECTED),
        remove_down_after: Some(clock::seconds(FORGET)),
        max_packet_size: NonZeroUsize::new(MAX_PACKET).unwrap_or(NonZeroUsize::MIN),
        notify_down_members: true,
        periodic_announce: None,
        periodic_announce_to_down_members: periodic(TRY_AGAIN, 1),
        periodic_gossip: periodic(PASS_ON, 1),
    }
}

impl Gossip {
    /// Start as `me`, whose `run` is higher than at any start before. `seed` is for picking printers.
    pub fn new(me: Id, run: u64, seed: u64, now: Instant) -> Gossip {
        let news = Shared(Arc::new(Mutex::new(Table {
            me,
            members: BTreeSet::new(),
            items: BTreeMap::new(),
            fresh: BTreeSet::new(),
            own_run: 0,
        })));
        let name = Name { id: me, run };
        let rng = SmallRng::seed_from_u64(seed);
        Gossip {
            foca: Foca::with_custom_broadcast(name, config(1), rng, Wire, news.clone()),
            news,
            members: BTreeSet::new(),
            timers: Timers::default(),
            out: Vec::new(),
            me,
            run,
            n: 0,
            told_in: run,
            try_at: now,
            try_wait: TRY_FIRST,
            tried: 0,
            told: None,
            tell: None,
        }
    }

    /// The highest run used, which the next start has to be above.
    pub fn run(&self) -> u64 {
        self.run
    }

    fn with<T>(
        &mut self,
        now: Instant,
        act: impl FnOnce(&mut Foca<Name, Wire, SmallRng, Shared>, &mut Effects) -> T,
    ) -> T {
        let mut effects = Effects {
            now,
            members: &self.members,
            timers: &mut self.timers,
            out: &mut self.out,
            run: &mut self.run,
        };
        act(&mut self.foca, &mut effects)
    }

    /// The printers in the list now, without this one.
    pub fn set_members(&mut self, members: BTreeSet<Id>, now: Instant) {
        if members == self.members {
            return;
        }
        let gone: Vec<Member<Name>> = self
            .foca
            .iter_members()
            .filter(|member| !members.contains(&member.id().id))
            .map(|member| Member::down(*member.id()))
            .collect();
        self.members = members;
        {
            let mut news = self.news.lock();
            news.members = self.members.clone();
            news.items
                .retain(|(by, _), _| *by == self.me || self.members.contains(by));
            news.fresh.retain(|(by, _)| self.members.contains(by));
        }
        // It fails only for a number of members it was made without.
        let _ = self.foca.set_config(config(self.members.len()));
        // The others hear of a removal by the list, so it's no news here.
        let _ = self.with(now, |foca, effects| foca.apply_many(gone.into_iter(), false, effects));
        self.try_at = now;
        self.try_wait = TRY_FIRST;
    }

    /// The printers that are there.
    pub fn there(&self) -> BTreeSet<Id> {
        let there = self.foca.iter_members().map(|member| member.id().id);
        there.filter(|id| self.members.contains(id)).collect()
    }

    /// Take a packet that `from` sealed for this printer.
    pub fn packet(&mut self, from: Id, packet: &[u8], now: Instant) {
        if !self.members.contains(&from) {
            return;
        }
        if let Some(packet) = only_members(packet, from, &self.members) {
            // An error is a packet of no use, such as one for this printer's earlier run.
            let _ = self.with(now, |foca, effects| foca.handle_data(&packet, effects));
        }
        let outrun = self.news.lock().own_run;
        if outrun > self.run && outrun < u64::MAX {
            // Others have news from a later run, as after an earlier `printers.json` was put back. They'd take none of
            // now.
            self.run = outrun + 1;
            let (id, run) = (self.me, self.run);
            let _ = self.with(now, |foca, effects| foca.change_identity(Name { id, run }, effects));
        }
        self.tell_again(now);
    }

    /// In a new run, such as after this printer counted as away, tell what others dropped or missed meanwhile.
    fn tell_again(&mut self, now: Instant) {
        if self.told_in == self.run {
            return;
        }
        self.told_in = self.run;
        let own: Vec<(Topic, Value)> = {
            let news = self.news.lock();
            let mine = news.items.iter().filter(|((by, _), _)| *by == self.me);
            mine.map(|((_, topic), item)| (*topic, item.value.clone())).collect()
        };
        for (topic, value) in own {
            self.put(topic, value);
        }
        self.tell_soon(now);
    }

    fn tell_soon(&mut self, now: Instant) {
        let at = self.told.map_or(now, |told| (told + clock::seconds(TELL)).max(now));
        self.tell.get_or_insert(at);
    }

    /// Do what is due.
    pub fn turn(&mut self, now: Instant) {
        while let Some(entry) = self.timers.waiting.first_entry() {
            if entry.key().0 > now {
                break;
            }
            let event = entry.remove();
            // One that was meant for an earlier state is an error too, and the next goes on.
            let _ = self.with(now, |foca, effects| foca.handle_timer(event, effects));
        }
        if self.try_at <= now && !self.members.is_empty() {
            self.try_missing(now);
        }
        if self.tell.is_some_and(|at| at <= now) {
            self.tell = None;
            self.told = Some(now);
            let _ = self.with(now, |foca, effects| foca.broadcast(effects));
        }
    }

    /// Greet some of the printers in the list that nobody said are there. Those that were there and went away are tried
    /// by `foca`, for as long as there is anyone else.
    fn try_missing(&mut self, now: Instant) {
        let there = self.there();
        let known: BTreeSet<Id> = match there.is_empty() {
            true => BTreeSet::new(),
            false => self.foca.iter_membership_state().map(|member| member.id().id).collect(),
        };
        let missing: Vec<Id> = self.members.difference(&known).copied().collect();
        self.try_at = now + clock::seconds(self.try_wait);
        self.try_wait = (self.try_wait * 2.0).min(TRY_AGAIN);
        for step in 0..missing.len().min(TRIED) {
            let id = missing[(self.tried + step) % missing.len()];
            let _ = self.with(now, |foca, effects| foca.announce(Name { id, run: 0 }, effects));
        }
        self.tried = self.tried.wrapping_add(TRIED);
    }

    /// Greet printers another one says are there and this one hasn't heard of, a few at a time.
    pub fn greet(&mut self, others: &[Id], now: Instant) {
        let (me, there) = (self.me, self.there());
        let missing = others.iter().filter(|id| **id != me && !there.contains(id));
        for id in missing.copied().take(TRIED) {
            let _ = self.with(now, |foca, effects| foca.announce(Name { id, run: 0 }, effects));
        }
    }

    /// When [`Gossip::turn`] is due.
    pub fn due(&self) -> Option<Instant> {
        let timer = self.timers.waiting.keys().next().map(|(at, _)| *at);
        let tried = (!self.members.is_empty()).then_some(self.try_at);
        [timer, tried, self.tell].into_iter().flatten().min()
    }

    /// The packets to send now.
    pub fn take_out(&mut self) -> Vec<(Id, Vec<u8>)> {
        std::mem::take(&mut self.out)
    }

    // ---- News ----

    /// Tell the others, unless they know already.
    pub fn publish(&mut self, topic: Topic, value: Value, now: Instant) {
        if self.told_of(self.me, topic).as_ref() == Some(&value) {
            return;
        }
        self.put(topic, value);
        if topic.urgent() {
            self.tell_soon(now);
        }
    }

    fn put(&mut self, topic: Topic, value: Value) {
        self.n += 1;
        let item = Item {
            at: (self.run, self.n),
            value,
        };
        let news = News {
            by: self.me,
            topic,
            item: item.clone(),
        };
        self.news.lock().items.insert((self.me, topic), item);
        let _ = self.foca.add_broadcast(news.json().to_string().as_bytes());
    }

    /// The last news of a printer.
    pub fn told_of(&self, by: Id, topic: Topic) -> Option<Value> {
        self.news.lock().items.get(&(by, topic)).map(|item| item.value.clone())
    }

    /// What came since this was last asked.
    pub fn take_fresh(&mut self) -> BTreeSet<(Id, Topic)> {
        std::mem::take(&mut self.news.lock().fresh)
    }

    /// The same text on printers with the same news.
    pub fn digest(&self) -> String {
        let news = self.news.lock();
        let mut context = digest::Context::new(&digest::SHA256);
        for ((by, topic), item) in &news.items {
            context.update(&by.0);
            context.update(topic.name().as_bytes());
            context.update(&item.at.0.to_be_bytes());
            context.update(&item.at.1.to_be_bytes());
        }
        hex(&context.finish().as_ref()[..8])
    }

    /// Which news this printer has: `{"<printer>": {"<topic>": [run, n]}}`.
    pub fn have(&self) -> Value {
        let news = self.news.lock();
        let mut have = Map::new();
        for ((by, topic), item) in &news.items {
            let of = have.entry(by.to_string()).or_insert_with(|| json!({}));
            of[topic.name()] = json!([item.at.0, item.at.1]);
        }
        Value::Object(have)
    }

    /// The news a printer with `have` lacks, at most as much as a message holds.
    pub fn lacking(&self, have: &Value) -> Vec<Value> {
        let news = self.news.lock();
        let mut left = MAX_PACKET * 16;
        let mut lacking = Vec::new();
        for ((by, topic), item) in &news.items {
            let known = &have[by.to_string()][topic.name()];
            let known = known[0].as_u64().zip(known[1].as_u64());
            if known.is_some_and(|known| known >= item.at) {
                continue;
            }
            let value = News {
                by: *by,
                topic: *topic,
                item: item.clone(),
            }
            .json();
            let Some(rest) = left.checked_sub(value.to_string().len()) else {
                break;
            };
            left = rest;
            lacking.push(value);
        }
        lacking
    }

    /// Take the news another printer had more of.
    pub fn learn(&mut self, items: &Value) {
        let mut news = self.news.lock();
        for item in items.as_array().into_iter().flatten() {
            if let Some(item) = News::parse(item) {
                news.keep(item);
            }
        }
    }
}

/// Whose logs `me` reads, of the printers that are there: all in a small group, else [`FOLLOWED`].
///
/// One is the next in the order of the IDs, so a change goes round the whole group whoever the others are. The rest
/// are those with the highest hash of both IDs, which makes the way short, and stay the same while they are there.
pub fn follows(me: Id, there: &BTreeSet<Id>) -> Vec<Id> {
    let others: Vec<Id> = there.iter().copied().filter(|id| *id != me).collect();
    if others.len() <= FOLLOWED {
        return others;
    }
    let next = others.iter().copied().find(|id| *id > me).unwrap_or(others[0]);
    let rank = |other: &Id| {
        let hash = digest::digest(&digest::SHA256, &[me.0, other.0].concat());
        hash.as_ref().to_vec()
    };
    let mut rest: Vec<(Vec<u8>, Id)> = others
        .into_iter()
        .filter(|id| *id != next)
        .map(|id| (rank(&id), id))
        .collect();
    rest.sort();
    let rest = rest.into_iter().rev().take(FOLLOWED - 1).map(|(_, id)| id);
    std::iter::once(next).chain(rest).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn id(number: u8) -> Id {
        Id([number; 16])
    }

    #[test]
    fn a_change_goes_round_whoever_is_there_and_who_is_read_stays() {
        for size in 2..=60usize {
            let mut there: BTreeSet<Id> = (0..size).map(|_| Id::new()).collect();
            let reads: BTreeMap<Id, Vec<Id>> = there.iter().map(|me| (*me, follows(*me, &there))).collect();
            for (me, read) in &reads {
                assert!(!read.contains(me) && read.len() == FOLLOWED.min(size - 1));
            }
            // Everyone gets what one printer has within a few rounds.
            for source in &there {
                let mut has = BTreeSet::from([*source]);
                let mut rounds = 0;
                while has.len() < size {
                    let got: Vec<Id> = reads
                        .iter()
                        .filter(|(_, read)| read.iter().any(|other| has.contains(other)))
                        .map(|(me, _)| *me)
                        .collect();
                    has.extend(got);
                    rounds += 1;
                    assert!(rounds <= 14, "{size} printers");
                }
            }
            let gone = *there.iter().next().unwrap();
            there.remove(&gone);
            for me in &there {
                let now = follows(*me, &there);
                let kept = reads[me].iter().filter(|other| now.contains(other)).count();
                assert!(kept + 1 >= reads[me].len(), "more than the one that went was replaced");
            }
        }
    }

    #[test]
    fn a_packet_is_only_its_senders_and_about_members() {
        let members = BTreeSet::from([id(1), id(2)]);
        let name = |number| Name { id: id(number), run: 7 };
        let mut packet = Vec::new();
        let header = |src: u8, message| Header {
            src: name(src),
            src_incarnation: 3,
            dst: name(9),
            message,
        };
        Wire.encode_header(&header(1, Message::Gossip), &mut packet).unwrap();
        packet.put_u16(3);
        for (number, state) in [(2, State::Suspect), (5, State::Alive), (9, State::Down)] {
            Wire.encode_member(&Member::new(name(number), 4, state), &mut packet)
                .unwrap();
        }
        packet.extend_from_slice(b"news");
        let kept = only_members(&packet, id(1), &members).unwrap();
        let mut rest = &kept[..];
        assert_eq!(Wire.decode_header(&mut rest).unwrap(), header(1, Message::Gossip));
        assert_eq!(rest.get_u16(), 2);
        assert_eq!(*Wire.decode_member(&mut rest).unwrap().id(), name(2));
        assert_eq!(
            Wire.decode_member(&mut rest).unwrap(),
            Member::new(name(9), 4, State::Down)
        );
        assert_eq!(rest, b"news");
        // Passed off as another member's, or cut.
        assert!(only_members(&packet, id(2), &members).is_none());
        assert!(only_members(&packet[..packet.len() - 10], id(1), &members).is_none());
        for length in 0..51 {
            assert!(only_members(&packet[..length], id(1), &members).is_none(), "{length}");
        }
        // Asked to reach a printer that isn't one of the group.
        let mut asked = Vec::new();
        let ask = Message::PingReq {
            target: name(5),
            probe_number: 1,
        };
        Wire.encode_header(&header(1, ask), &mut asked).unwrap();
        assert!(only_members(&asked, id(1), &members).is_none());
    }

    #[test]
    fn newer_news_takes_the_place_of_older_and_a_strangers_is_dropped() {
        let now = Instant::now();
        let mut one = Gossip::new(id(1), 5, 1, now);
        one.set_members(BTreeSet::from([id(2)]), now);
        let news = |by: u8, run: u64, n: u64, value: Value| {
            let item = Item { at: (run, n), value };
            News {
                by: id(by),
                topic: Topic::Doing,
                item,
            }
            .json()
        };
        one.learn(&json!([
            news(2, 3, 9, json!("a")),
            news(2, 3, 8, json!("b")),
            news(3, 1, 1, json!("c")),
            5
        ]));
        assert_eq!(one.told_of(id(2), Topic::Doing), Some(json!("a")));
        assert_eq!(one.told_of(id(3), Topic::Doing), None);
        // After a restart the numbers start again, in a later run.
        one.learn(&json!([news(2, 4, 1, json!("d"))]));
        assert_eq!(one.told_of(id(2), Topic::Doing), Some(json!("d")));
        assert_eq!(one.take_fresh(), BTreeSet::from([(id(2), Topic::Doing)]));
        assert!(one.lacking(&one.have()).is_empty());
        one.set_members(BTreeSet::new(), now);
        assert_eq!(one.told_of(id(2), Topic::Doing), None);
    }
}
