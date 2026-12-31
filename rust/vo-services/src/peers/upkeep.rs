//! What a paired printer does by itself: the gossip, telling the others what is new here, and reading their logs.
//!
//! [`Service::turn`] does what is due, for one thread that sleeps until the next thing is. Whatever takes time, such as
//! asking another printer or a service of this one, is a [`Job`] for a few others ([`Service::work`]). Their number
//! doesn't depend on the group's, and while this printer isn't paired there is nothing due and no job.
//!
//! A printer reads the logs of a kind from [`gossip::follows`]' printers, at once when one of them says that its log
//! grew, and once a minute whatever it hears. That minute's question also compares the news and the list of printers,
//! so nothing depends on the gossip reaching everyone.

use std::collections::{BTreeMap, BTreeSet, VecDeque};
use std::net::Ipv4Addr;
use std::time::Instant;

use serde_json::{json, Map, Value};
use vo_common::random::hex;
use vo_common::{clock, lock, tz};

use super::carry::{self, Mark, Read};
use super::gossip::{follows, Gossip, Topic, FOLLOWED};
use super::link::{self, Peer, MAX_ALERTS, WAIT, WAIT_SHORT};
use super::own::Own;
use super::seal::Id;
use super::stats::{self, Printed};
use super::web::Error;
use super::{log, Inner, Kind, Service, ALERTS_WAIT, NOTIFY_SERVICE};

/// How often the followed printers' logs are read whatever was heard, in seconds, and the least time between two reads.
const READ: f64 = 60.0;
const READ_GAP: f64 = 1.0;
/// How often this printer's own services are asked, in seconds, and the least time between two times.
const LOOK: f64 = 60.0;
const LOOK_GAP: f64 = 2.0;
/// How often this printer looks what it's doing, in seconds, and how often its progress alone is news.
const DOING: f64 = 10.0;
const PROGRESS: f64 = 30.0;
/// The pages read before another printer's turn, so a long first sharing holds up nothing else.
const PAGES: usize = 20;
/// The jobs of its history this printer's Moonraker is asked for at once.
const JOBS: usize = 50;
/// The most packets waiting to be sent. Past it the oldest are dropped, which the gossip makes up for.
const MAX_PACKETS: usize = 64;
/// The time between two times the last contact is saved, in seconds.
const SAVE_SEEN: u64 = 3600;
/// After an answer about alerts that came at once, and after none, in seconds.
const ALERTS_GAP: f64 = 1.0;
const ALERTS_GAP_AWAY: f64 = 10.0;

/// Something that waits for another printer or service.
#[derive(Clone, Debug, PartialEq)]
pub enum Job {
    /// Send the pages what changed.
    Show,
    /// See what this printer is doing, and try those again that didn't answer.
    Doing,
    /// Make this printer's statistics from its history ([`super::stats`]).
    History,
    /// Ask this printer's services what is new, and tell the others: about every kind, or those that changed.
    Look { all: bool },
    /// Read the followed printers' logs: all of them asked first, or those that said they grew.
    Read { all: bool },
    /// Compare the list of printers with another one's.
    List(Id),
    /// Find a printer at another address.
    Find(Id),
    /// Tell a printer that it isn't paired any more.
    Unpaired { to: Id, address: Ipv4Addr, removal: Value },
    /// Print here what another printer's queue has ([`super::queue`]).
    Take,
    /// Tell other printers what became of the copies taken from them.
    Words,
}

impl Job {
    /// Whether the two are never done at once.
    fn like(&self, other: &Job) -> bool {
        matches!(
            (self, other),
            (Job::Read { .. }, Job::Read { .. }) | (Job::Look { .. }, Job::Look { .. })
        ) || self == other
    }
}

/// What waits to be done.
#[derive(Default)]
pub struct Work {
    jobs: VecDeque<Job>,
    running: Vec<Job>,
    packets: VecDeque<(Id, Vec<u8>)>,
    /// When what is done by the clock is due.
    look: Option<Instant>,
    look_all: Option<Instant>,
    doing: Option<Instant>,
    read: Option<Instant>,
    read_all: Option<Instant>,
    /// When the services were last asked and the logs last read.
    looked: Option<Instant>,
    was_read: Option<Instant>,
    /// The kinds that changed since the services were asked about them.
    changed: BTreeSet<Kind>,
    /// When this printer's history may be read, if it has prints that the statistics lack.
    history: Option<Instant>,
}

/// Bring `due` forward to now, or to `gap` seconds after `last`.
fn soon(due: &mut Option<Instant>, last: Option<Instant>, gap: f64, now: Instant) {
    let at = last.map_or(now, |last| (last + clock::seconds(gap)).max(now));
    *due = Some(due.map_or(at, |due| due.min(at)));
}

impl Work {
    pub fn add(&mut self, job: Job) {
        if !self.jobs.contains(&job) {
            self.jobs.push_back(job);
        }
    }

    /// Ask the services about every kind at once.
    pub fn look_soon(&mut self, now: Instant) {
        soon(&mut self.look_all, self.looked, LOOK_GAP, now);
    }

    /// The same about one kind. The look at all of them stays due when it was, so what nobody told of is found.
    pub fn look_at(&mut self, kind: Kind, now: Instant) {
        self.changed.insert(kind);
        soon(&mut self.look, self.looked, LOOK_GAP, now);
    }

    /// The kinds a look that begins now asks about. One that changes from now on gets another look.
    fn kinds_to_look_at(&mut self, all: bool) -> BTreeSet<Kind> {
        let changed = std::mem::take(&mut self.changed);
        if !all {
            return changed;
        }
        self.look = None;
        Kind::CARRIED.into()
    }

    pub fn read_soon(&mut self, all: bool, now: Instant) {
        let due = if all { &mut self.read_all } else { &mut self.read };
        soon(due, self.was_read, READ_GAP, now);
    }

    /// See what this printer is doing at once.
    pub fn doing_soon(&mut self, now: Instant) {
        self.doing = self.doing.map(|due| due.min(now));
    }

    /// Nothing is due any more. What was asked for by an operator is still done.
    pub fn stop(&mut self) {
        let mut jobs = std::mem::take(&mut self.jobs);
        jobs.retain(|job| matches!(job, Job::Unpaired { .. } | Job::Show | Job::Take));
        *self = Work {
            jobs,
            running: std::mem::take(&mut self.running),
            ..Work::default()
        };
    }

    fn is_busy(&self, job: &Job) -> bool {
        self.jobs.iter().chain(&self.running).any(|other| other.like(job))
    }

    /// Hand on what is due, and return when the next is.
    fn turn(&mut self, now: Instant) -> Option<Instant> {
        let mut next: Option<Instant> = None;
        for (job, every) in [
            (Job::Look { all: true }, LOOK),
            (Job::Look { all: false }, LOOK),
            (Job::Doing, DOING),
            (Job::Read { all: true }, READ),
            (Job::Read { all: false }, READ),
        ] {
            // One that is still at it wakes this thread when it's done.
            if self.is_busy(&job) {
                continue;
            }
            let due = match job {
                Job::Look { all: true } => &mut self.look_all,
                Job::Look { all: false } => &mut self.look,
                Job::Doing => &mut self.doing,
                Job::Read { all: true } => &mut self.read_all,
                _ => &mut self.read,
            };
            let Some(at) = *due else {
                continue;
            };
            if at > now {
                next = Some(next.map_or(at, |next| next.min(at)));
                continue;
            }
            let again = now + clock::seconds(every);
            *due = (!matches!(job, Job::Read { all: false } | Job::Look { all: false })).then_some(again);
            match job {
                Job::Look { .. } => self.looked = Some(now),
                Job::Doing => {}
                _ => self.was_read = Some(now),
            }
            next = Some(next.map_or(again, |next| next.min(again)));
            self.jobs.push_back(job);
        }
        next
    }

    fn take_job(&mut self) -> Option<Job> {
        let at = self
            .jobs
            .iter()
            .position(|job| !self.running.iter().any(|other| other.like(job)))?;
        let job = self.jobs.remove(at)?;
        self.running.push(job.clone());
        Some(job)
    }

    fn done(&mut self, job: &Job) {
        if let Some(at) = self.running.iter().position(|other| other == job) {
            self.running.swap_remove(at);
        }
    }

    fn add_packet(&mut self, to: Id, packet: Vec<u8>) {
        if self.packets.len() >= MAX_PACKETS {
            self.packets.pop_front();
        }
        self.packets.push_back((to, packet));
    }

    /// The packets waiting for one printer, that of the oldest.
    fn take_packets(&mut self) -> Option<(Id, Vec<Vec<u8>>)> {
        let to = self.packets.front()?.0;
        let (its, others): (Vec<_>, Vec<_>) = std::mem::take(&mut self.packets)
            .into_iter()
            .partition(|(id, _)| *id == to);
        self.packets = others.into();
        Some((to, its.into_iter().map(|(_, packet)| packet).collect()))
    }
}

fn packets(packets: &[Vec<u8>]) -> Vec<String> {
    packets.iter().map(|packet| hex(packet)).collect()
}

/// The bytes of a list of packets, without those that aren't any.
fn read_packets(value: &Value) -> Vec<Vec<u8>> {
    let read = |packet: &Value| -> Option<Vec<u8>> {
        let digits = packet.as_str()?.as_bytes();
        let digit = |digit: u8| char::from(digit).to_digit(16);
        let pair = |pair: &[u8]| Some((digit(pair[0])? << 4 | digit(*pair.get(1)?)?) as u8);
        digits.chunks(2).map(pair).collect()
    };
    let list = value.as_array().into_iter().flatten().take(MAX_PACKETS);
    list.filter_map(read).collect()
}

fn named(heads: &BTreeMap<Kind, Mark>) -> Value {
    let named: Map<String, Value> = heads
        .iter()
        .map(|(kind, mark)| (kind.name().to_string(), mark.json()))
        .collect();
    Value::Object(named)
}

impl Service {
    // ---- The threads ----

    /// Do what is due whenever it is, for as long as the service runs.
    pub fn keep_up(&self) {
        let mut inner = lock(&self.inner);
        loop {
            let next = self.turn(&mut inner);
            let left = next.map(|at| at.saturating_duration_since(self.now()));
            inner = self.wait(inner, left);
        }
    }

    /// Do what is due, and return when the next is.
    pub fn turn(&self, inner: &mut Inner) -> Option<Instant> {
        let now = self.now();
        let mut next = inner.work.turn(now);
        if inner.pairings.watch() {
            inner.work.add(Job::Show);
            let at = now + clock::seconds(1.0);
            next = Some(next.map_or(at, |next| next.min(at)));
        }
        if let Some(gossip) = &mut inner.gossip {
            gossip.turn(now);
            self.settle(inner, now);
            let due = inner.gossip.as_ref().and_then(Gossip::due);
            next = [next, due].into_iter().flatten().min();
        }
        if !inner.work.jobs.is_empty() || !inner.work.packets.is_empty() {
            self.wake();
        }
        next
    }

    /// Do the jobs, or send the gossip's packets, as they come.
    pub fn work(&self, packets: bool) {
        loop {
            let mut inner = lock(&self.inner);
            if packets {
                if let Some((to, packets)) = inner.work.take_packets() {
                    drop(inner);
                    self.send_packets(to, &packets);
                    continue;
                }
            } else if let Some(job) = inner.work.take_job() {
                drop(inner);
                self.run(&job);
                continue;
            }
            drop(self.wait(inner, None));
        }
    }

    /// Do what is due and what waits, as the threads would. Returns whether there was any, and when the next is due.
    #[cfg(test)]
    pub fn step(&self) -> (bool, Option<Instant>) {
        let next = self.turn(&mut lock(&self.inner));
        let mut did = false;
        loop {
            let packets = lock(&self.inner).work.take_packets();
            let job = lock(&self.inner).work.take_job();
            if let Some((to, packets)) = &packets {
                self.send_packets(*to, packets);
            }
            if let Some(job) = &job {
                self.run(job);
            }
            if packets.is_none() && job.is_none() {
                return (did, next);
            }
            did = true;
        }
    }

    pub fn run(&self, job: &Job) {
        match job {
            // It takes minutes, which the other jobs don't wait for.
            Job::Take => {
                let service = self.handle();
                let go_on = move || service.go_on_with_take();
                #[cfg(test)]
                if self.web.net.is_some() {
                    go_on();
                    lock(&self.inner).work.done(job);
                    return;
                }
                std::thread::spawn(go_on);
            }
            Job::Words => self.say_words(),
            Job::Show => self.push(),
            Job::Doing => self.see_doing(),
            Job::History => {
                if self.read_history().is_none() {
                    lock(&self.inner).work.history = Some(self.now());
                }
            }
            Job::Look { all } => self.look(*all),
            Job::Read { all } => self.read_logs(*all),
            Job::List(id) => self.compare_lists(*id),
            Job::Find(id) => self.find(*id),
            Job::Unpaired { to, address, removal } => {
                let body = json!({"call": "unpair", "removed": removal});
                let _ = self.call_at(*to, *address, &body, WAIT_SHORT);
            }
        }
        lock(&self.inner).work.done(job);
        self.wake();
    }

    // ---- The gossip ----

    /// Send packets, and take those the answer has.
    pub fn send_packets(&self, to: Id, list: &[Vec<u8>]) {
        let body = json!({"call": "gossip", "packets": packets(list)});
        if let Ok(answer) = self.call(to, &body, WAIT_SHORT) {
            let now = self.now();
            let mut inner = lock(&self.inner);
            let inner = &mut *inner;
            if let Some(gossip) = &mut inner.gossip {
                for packet in read_packets(&answer["packets"]) {
                    gossip.packet(to, &packet, now);
                }
                self.settle(inner, now);
            }
            self.wake();
        }
    }

    /// Take packets of another printer, and give those for it.
    pub fn gossip_from(&self, from: Id, list: &Value) -> Vec<String> {
        let now = self.now();
        let mut inner = lock(&self.inner);
        let inner = &mut *inner;
        let Some(gossip) = &mut inner.gossip else {
            return Vec::new();
        };
        for packet in read_packets(list) {
            gossip.packet(from, &packet, now);
        }
        self.settle(inner, now);
        let waiting = std::mem::take(&mut inner.work.packets);
        let (its, others): (Vec<_>, Vec<_>) = waiting.into_iter().partition(|(to, _)| *to == from);
        inner.work.packets = others.into();
        self.wake();
        packets(&its.into_iter().map(|(_, packet)| packet).collect::<Vec<_>>())
    }

    /// Take over what the gossip has: packets to send, news, and who came and went.
    fn settle(&self, inner: &mut Inner, now: Instant) {
        let Some(gossip) = &mut inner.gossip else {
            return;
        };
        for (to, packet) in gossip.take_out() {
            inner.work.add_packet(to, packet);
        }
        let there = gossip.there();
        let run = gossip.run();
        let news: Vec<(Id, Topic, Value)> = gossip
            .take_fresh()
            .into_iter()
            .filter_map(|(by, topic)| Some((by, topic, gossip.told_of(by, topic)?)))
            .collect();
        let mut show = !news.is_empty();
        for (by, topic, value) in &news {
            let Some(peer) = inner.peers.get_mut(by) else {
                continue;
            };
            if peer.hear(*topic, value) {
                inner.work.read_soon(true, now);
                inner.work.look_soon(now);
            }
            match topic {
                Topic::Logs => inner.work.read_soon(false, now),
                Topic::About => {
                    inner.called(*by, value);
                    if inner.lists_differ(*by) {
                        inner.work.add(Job::List(*by));
                    }
                }
                _ => {}
            }
        }
        let mut gone = Vec::new();
        for (id, peer) in &mut inner.peers {
            if peer.there == there.contains(id) {
                continue;
            }
            show = true;
            match peer.there {
                true => {
                    peer.there = false;
                    gone.push((*id, peer.heard));
                }
                false => {
                    peer.came();
                    inner.work.read_soon(true, now);
                }
            }
        }
        if !gone.is_empty() {
            // Others may be read in its place.
            inner.work.read_soon(true, now);
        }
        let known = inner.book.known().map(|group| group.run);
        if !gone.is_empty() || known.is_some_and(|known| known != run) {
            let _ = inner.book.change(|group| {
                group.run = run;
                for (id, heard) in gone {
                    let ago = heard.map(|heard| now.saturating_duration_since(heard).as_secs());
                    if let (Some(member), Some(ago)) = (group.printer_mut(id), ago) {
                        member.seen = Some((clock::unix() as u64).saturating_sub(ago));
                    }
                }
            });
        }
        if show {
            inner.work.add(Job::Show);
        }
    }

    /// What `sync` answers: how far this printer's logs go, which news and list of printers it has, and who is there.
    pub fn synced(&self) -> Value {
        let inner = lock(&self.inner);
        let list = inner.book.known().map(super::group::Group::digest);
        let news = inner.gossip.as_ref().map(Gossip::digest);
        let there: Vec<String> = inner
            .gossip
            .iter()
            .flat_map(Gossip::there)
            .map(|id| id.to_string())
            .collect();
        json!({"heads": named(&inner.heads), "news": news, "list": list, "there": there})
    }

    // ---- What this printer tells ----

    /// Tell the others what this printer is, what it shares, and how far its logs go, if any of it is new.
    fn tell(&self, inner: &mut Inner, now: Instant) {
        let own = self.own.last();
        let (Some(gossip), Some(group)) = (&mut inner.gossip, inner.book.known()) else {
            return;
        };
        let share: Vec<&str> = super::shared_kinds(group, &own).into_keys().map(Kind::name).collect();
        let addresses: Vec<String> = self.own.addresses().iter().map(Ipv4Addr::to_string).collect();
        let about = json!({"name": own.name, "model": own.model, "version": own.version, "share": share,
                           "kinds": super::protocols_json(&super::own_kinds()), "addresses": addresses, "list": group.digest(),
                           "release": inner.releases});
        gossip.publish(Topic::About, about, now);
        let mut heads = inner.heads.clone();
        if group.printers().count() > FOLLOWED {
            // Every printer hears of news, and in a large group some slot changes or print ends at any time. They go round
            // with what is read once a minute instead, which asks only a few printers.
            heads.retain(|kind, _| !matches!(kind, Kind::Slots | Kind::Stats));
        }
        gossip.publish(Topic::Logs, named(&heads), now);
        let alerts = if group.shares(Kind::Alerts) {
            &inner.alerts[..]
        } else {
            &[]
        };
        gossip.publish(Topic::Alerts, json!(alerts), now);
        self.settle(inner, now);
    }

    /// Tell the others what this printer is doing. A step of its progress alone waits a while.
    fn tell_doing(inner: &mut Inner, own: &Own, now: Instant) {
        if own.prints() {
            // Moonraker has a print's end a moment after Klipper says so, so not at the next look.
            inner.work.history = Some(now + clock::seconds(1.5 * DOING));
        } else if own.state.is_some() && inner.work.history.take_if(|due| *due <= now).is_some() {
            inner.work.add(Job::History);
        }
        let me = inner.book.known().map(|group| group.me);
        let (Some(gossip), Some(me)) = (&mut inner.gossip, me) else {
            return;
        };
        let queue = inner.book.known().filter(|group| group.shares(Kind::Queue));
        let queue = queue.map(|_| own.queue.clone());
        let doing = json!({"state": own.state, "progress": own.progress, "color": own.color, "queue": queue});
        let told = gossip.told_of(me, Topic::Doing).unwrap_or_default();
        let step =
            told["state"] == doing["state"] && told["color"] == doing["color"] && told["queue"] == doing["queue"];
        let recent = inner
            .doing_told
            .is_some_and(|at| now.saturating_duration_since(at) < clock::seconds(PROGRESS));
        if told == doing || step && recent {
            return;
        }
        inner.doing_told = Some(now);
        gossip.publish(Topic::Doing, doing, now);
    }

    fn see_doing(&self) {
        let own = self.own.read();
        let now = self.now();
        {
            let mut inner = lock(&self.inner);
            Self::tell_doing(&mut inner, &own, now);
            inner.seek(now);
            if inner.takes.has_words() {
                inner.work.add(Job::Words);
            }
        }
        self.wake();
        self.push();
    }

    /// Make this printer's statistics anew. None when that fails or a print comes first, for a later look.
    fn read_history(&self) -> Option<()> {
        let mut zone = tz::Local::new();
        let mut offset = |time: i64| zone.offset(time);
        let today = stats::day(clock::unix(), &mut offset);
        let mut printed = Printed::default();
        for start in (0..).step_by(JOBS) {
            if self.own.read().prints() {
                return None;
            }
            let answer = match self
                .own
                .get(&format!("/server/history/list?limit={JOBS}&start={start}&order=desc"))
            {
                // Moonraker keeps no history.
                Err(Error::Status(404, _)) => break,
                answer => answer.ok()?,
            };
            let jobs = answer["result"]["jobs"].as_array()?;
            let latest = jobs.iter().filter_map(|job| printed.add(job, &mut offset)).max();
            if jobs.len() < JOBS || latest.is_none_or(|latest| latest <= today - stats::DAYS) {
                break;
            }
        }
        if self.stats.keep(printed.value(today)) {
            self.changed(Kind::Stats);
        }
        Some(())
    }

    /// Ask this printer's own services what is new: about every kind, and what this printer is, or about the kinds that
    /// changed. A spool changes about once a minute for each printer of the group that prints.
    fn look(&self, all: bool) {
        let kinds = lock(&self.inner).work.kinds_to_look_at(all);
        let own = all.then(|| (self.own.read(), self.look_at_releases()));
        for kind in &kinds {
            let head = self.shares(*kind).then(|| self.carrier.look(*kind));
            // Kept at once, as a change read from another printer may bring the next one meanwhile.
            let mut inner = lock(&self.inner);
            let heads = &mut inner.heads;
            match head {
                Some(Ok(mark)) => heads.insert(*kind, mark),
                // What was known of one that's away stays until it's back.
                Some(Err(why)) if why.status != 409 => None,
                _ => heads.remove(kind),
            };
        }
        let now = self.now();
        {
            let mut inner = lock(&self.inner);
            let inner = &mut *inner;
            if let Some((own, releases)) = &own {
                inner.book.called(&own.name);
                inner.releases = releases.clone();
                inner.save_seen(now);
            }
            self.tell(inner, now);
            if let Some((own, _)) = &own {
                Self::tell_doing(inner, own, now);
            }
        }
        self.wake();
        self.ask_questions(&kinds);
        if let Some((own, _)) = &own {
            self.carrier.save_later();
            if !own.prints() {
                self.stats.save();
            }
        }
        self.push();
    }

    /// After the group or what it shares changed.
    pub fn group_changed(&self) {
        let now = self.now();
        let (ids, since) = {
            let mut inner = lock(&self.inner);
            let inner = &mut *inner;
            let Some(group) = inner.book.known() else {
                return;
            };
            let (me, mut run) = (group.me, group.run);
            let ids: BTreeSet<Id> = group.printers().map(|(id, _)| id).collect();
            let since = group.since().clone();
            inner.peers.retain(|id, _| ids.contains(id));
            for id in &ids {
                inner.peers.entry(*id).or_insert_with(Peer::new);
            }
            if ids.is_empty() {
                inner.gossip = None;
                inner.work.stop();
                inner.questions.clear();
                inner.not_shared.clear();
                inner.heads.clear();
                inner.doing_told = None;
            } else {
                if inner.gossip.is_none() {
                    // Past any before, also when an earlier file was put back, unless the clock is wrong too.
                    run = (clock::unix() as u64).max(run.saturating_add(1));
                    if let Err(why) = inner.book.change(|group| group.run = run) {
                        log(&why);
                    }
                    inner.gossip = Some(Gossip::new(me, run, self.seed(), now));
                    inner.work.history = Some(now);
                }
                if let Some(gossip) = &mut inner.gossip {
                    gossip.set_members(ids.clone(), now);
                }
                inner.work.look_soon(now);
                inner.work.read_soon(true, now);
                inner.work.doing.get_or_insert(now);
                self.tell(inner, now);
            }
            (ids, since)
        };
        self.carrier.keep_only(&ids);
        self.carrier.shared_since(&since);
        self.wake();
        self.push();
    }

    // ---- Reading logs ----

    /// The printers whose logs of each kind this one reads.
    fn followed(&self) -> Vec<(Kind, Vec<Id>)> {
        let shared: Vec<Kind> = Kind::CARRIED.into_iter().filter(|kind| self.shares(*kind)).collect();
        let inner = lock(&self.inner);
        let Some(me) = inner.book.known().map(|group| group.me) else {
            return Vec::new();
        };
        let sharing = |kind: Kind| -> BTreeSet<Id> {
            let there = inner
                .peers
                .iter()
                .filter(|(_, peer)| peer.online() && peer.shares(kind));
            there.map(|(id, _)| *id).collect()
        };
        shared
            .into_iter()
            .map(|kind| (kind, follows(me, &sharing(kind))))
            .collect()
    }

    fn read_logs(&self, all: bool) {
        if all {
            let mut asked: BTreeSet<Id> = {
                let inner = lock(&self.inner);
                let there = inner.peers.iter().filter(|(_, peer)| peer.online());
                let there = there.map(|(id, _)| *id).collect();
                let me = inner.book.known().map(|group| group.me);
                me.map(|me| follows(me, &there))
                    .unwrap_or_default()
                    .into_iter()
                    .collect()
            };
            asked.extend(self.followed().into_iter().flat_map(|(_, ids)| ids));
            // What one had more of is likely what the others have more of.
            let mut news = true;
            for id in asked {
                news &= !self.sync(id, news);
            }
        }
        let (mut new, mut more) = (Vec::new(), false);
        for (kind, from) in self.followed() {
            let read = self.read_kind(kind, from);
            new.extend(read.0.then_some(kind));
            more |= read.1;
        }
        let now = self.now();
        let mut inner = lock(&self.inner);
        if !new.is_empty() {
            inner.work.add(Job::Show);
        }
        // Its log was looked at as it was taken, so only questions are left to ask for.
        for kind in new.into_iter().filter(|kind| kind.has_questions()) {
            inner.work.look_at(kind, now);
        }
        if more {
            inner.work.read_soon(false, now);
        }
        drop(inner);
        self.wake();
    }

    /// Ask a printer how far its logs go, and take the list of printers it has more of and, with `news`, the news.
    /// Returns whether there was news to take.
    fn sync(&self, id: Id, news: bool) -> bool {
        let Ok(answer) = self.call(id, &json!({"call": "sync"}), WAIT_SHORT) else {
            return false;
        };
        let now = self.now();
        let have = {
            let mut inner = lock(&self.inner);
            let inner = &mut *inner;
            let Some(peer) = inner.peers.get_mut(&id) else {
                return false;
            };
            peer.told.heads = link::heads(&answer["heads"]);
            peer.told.list = super::group::text(&answer["list"]);
            if inner.lists_differ(id) {
                inner.work.add(Job::List(id));
            }
            let Some(gossip) = &mut inner.gossip else {
                return false;
            };
            let there = answer["there"].as_array().into_iter().flatten();
            let there: Vec<Id> = there.filter_map(|id| Id::parse(id.as_str()?)).collect();
            gossip.greet(&there, now);
            let differs = news && answer["news"].as_str() != Some(gossip.digest().as_str());
            let have = differs.then(|| gossip.have());
            self.settle(inner, now);
            have
        };
        self.wake();
        let Some(have) = have else {
            return false;
        };
        if let Ok(answer) = self.call(id, &json!({"call": "news", "have": have}), WAIT_SHORT) {
            let now = self.now();
            let mut inner = lock(&self.inner);
            if let Some(gossip) = &mut inner.gossip {
                gossip.learn(&answer["items"]);
                self.settle(&mut inner, now);
            }
        }
        true
    }

    /// Read what this printer hasn't of a kind, and give it to the owner. Returns whether any of it was new, and
    /// whether there is more to read.
    fn read_kind(&self, kind: Kind, from: Vec<Id>) -> (bool, bool) {
        let behind = |id: &Id| {
            let head = lock(&self.inner).peers.get(id)?.told.heads.get(&kind).cloned();
            head.filter(|head| self.carrier.read(*id, kind).as_ref() != Some(head))
        };
        let mut from: Vec<Id> = from.into_iter().filter(|id| behind(id).is_some()).collect();
        let (mut new, mut missed) = (false, false);
        for _ in 0..PAGES {
            if from.is_empty() {
                return (new, missed);
            }
            let mut pages = Vec::new();
            for printer in std::mem::take(&mut from) {
                if !self.shares_with(printer, kind) {
                    continue;
                }
                let before = self.carrier.read(printer, kind);
                let after = before.as_ref().map(Mark::json);
                let ask = json!({"call": "changes", "kind": kind.name(), "after": after});
                let answer = self.call(printer, &ask, WAIT);
                // Asked again soon, until it counts as away.
                missed |= answer.is_err();
                let Some(page) = answer.ok().and_then(|answer| carry::page(&answer["page"])) else {
                    continue;
                };
                if page.more {
                    from.push(printer);
                } else if let Some(peer) = lock(&self.inner).peers.get_mut(&printer) {
                    // Read up to here, whatever it said before.
                    peer.told.heads.insert(kind, page.mark.clone());
                }
                pages.push(Read { printer, before, page });
            }
            if pages.is_empty() {
                return (new, missed);
            }
            match self.carrier.take(kind, pages) {
                Ok(true) => {
                    new = true;
                    self.tell_log(kind);
                }
                Ok(false) => {}
                Err(why) => {
                    // 409 is a kind that isn't kept here now, and 503 a service that's away. All are tried again.
                    if why.status == 500 {
                        log(&format!("Couldn't take shared {}: {}", kind.name(), why.message));
                    }
                    return (new, false);
                }
            }
        }
        (new, true)
    }

    /// Tell the others how far this printer's log of `kind` goes now.
    fn tell_log(&self, kind: Kind) {
        let Ok(mark) = self.carrier.head(kind) else {
            return;
        };
        let now = self.now();
        let mut inner = lock(&self.inner);
        inner.heads.insert(kind, mark);
        self.tell(&mut inner, now);
        drop(inner);
        self.wake();
    }

    // ---- Alerts ----

    /// Ask vo-notify what holds on this printer, for as long as a paired printer wants to know. It answers once
    /// something changed.
    pub fn follow_alerts(&self) {
        let mut since = String::new();
        loop {
            {
                let mut inner = lock(&self.inner);
                loop {
                    let shares = inner.book.known().is_some_and(|group| group.shares(Kind::Alerts));
                    if shares && inner.peers.values().any(|peer| peer.shares(Kind::Alerts)) {
                        break;
                    }
                    inner.alerts.clear();
                    since.clear();
                    inner = self.wait(inner, None);
                }
            }
            let asked = Instant::now();
            let answer = self.own_alerts(&since);
            let token = answer.as_ref().and_then(|answer| answer["state"].as_str());
            let known = token.is_some_and(|token| token == since);
            match (&answer, token) {
                (Some(answer), Some(token)) if !known => {
                    since = token.to_string();
                    let list = answer["alerts"].as_array().into_iter().flatten();
                    let alerts: Vec<Value> = list.filter_map(link::alert).take(MAX_ALERTS).collect();
                    let now = self.now();
                    let mut inner = lock(&self.inner);
                    inner.alerts = alerts;
                    self.tell(&mut inner, now);
                    drop(inner);
                    self.wake();
                }
                // Nothing new, which took it a while to say.
                (Some(_), Some(_)) if asked.elapsed() >= clock::seconds(ALERTS_GAP) => {}
                (Some(_), Some(_)) => std::thread::sleep(clock::seconds(ALERTS_GAP)),
                _ => std::thread::sleep(clock::seconds(ALERTS_GAP_AWAY)),
            }
        }
    }

    /// What [`Service::follow_alerts`] asks, None without an answer.
    fn own_alerts(&self, since: &str) -> Option<Value> {
        let token = |character: char| character.is_ascii_alphanumeric() || "-._".contains(character);
        let since = match !since.is_empty() && since.chars().all(token) {
            true => format!("?since={since}"),
            false => String::new(),
        };
        let url = format!(
            "http://{}/share/v1/alerts{since}",
            vo_common::net::local(NOTIFY_SERVICE)
        );
        self.web.get_local(&url, &[], ALERTS_WAIT).ok()
    }
}

impl Inner {
    /// Keep what a printer calls itself.
    fn called(&mut self, id: Id, about: &Value) {
        let [name, model, version] = ["name", "model", "version"].map(|field| super::group::text(&about[field]));
        let Some(member) = self.book.known().and_then(|group| group.printer(id)) else {
            return;
        };
        let known = [&member.name, &member.model, &member.version];
        let new = |(told, known): (&String, &String)| !told.is_empty() && told != known;
        if ![&name, &model, &version].into_iter().zip(known).any(new) {
            return;
        }
        let _ = self.book.change(|group| {
            let Some(member) = group.printer_mut(id) else {
                return;
            };
            for (told, known) in [
                (name, &mut member.name),
                (model, &mut member.model),
                (version, &mut member.version),
            ] {
                if !told.is_empty() {
                    *known = told;
                }
            }
        });
    }

    /// Save now and then when the printers that are there were, for after a restart.
    fn save_seen(&mut self, now: Instant) {
        let time = clock::unix() as u64;
        let Some(group) = self.book.known() else {
            return;
        };
        let old = |seen: Option<u64>| seen.is_none_or(|seen| time.saturating_sub(seen) > SAVE_SEEN);
        let heard: Vec<(Id, u64)> = group
            .printers()
            .filter_map(|(id, _)| {
                let peer = self.peers.get(&id).filter(|peer| peer.online())?;
                Some((
                    id,
                    time.saturating_sub(now.saturating_duration_since(peer.heard?).as_secs()),
                ))
            })
            .collect();
        let due = |(id, seen): &(Id, u64)| old(group.printer(*id).and_then(|member| member.seen)) && !old(Some(*seen));
        if heard.iter().any(due) {
            let _ = self.book.change(|group| {
                for (id, seen) in heard {
                    if let Some(member) = group.printer_mut(id) {
                        member.seen = Some(seen);
                    }
                }
            });
        }
    }
}
