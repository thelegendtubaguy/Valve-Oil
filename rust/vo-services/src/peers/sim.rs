//! Whole groups in one process: a service for each printer, a network between them that loses some of what is sent, and
//! a clock that jumps to when the next thing is due. Everything that is picked comes from a seed, which a test that
//! fails prints.

use std::collections::{BTreeMap, BTreeSet};
use std::net::Ipv4Addr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex, Weak};
use std::time::{Duration, Instant};

use rand::rngs::SmallRng;
use rand::{RngExt, SeedableRng};
use serde_json::{json, Value};
use vo_common::lock;

use vo_common::random::hex;

use super::carry::tests::Numbers;
use super::carry::Carrier;
use super::gossip::Topic;
use super::group::tests::folder;
use super::group::{Book, Entry};
use super::link;
use super::owner::Owner;
use super::seal::{self, Id, Secret, Signer, Use};
use super::stats::Stats;
use super::web::{Body, Error, Net, Web};
use super::{Kind, Service};

#[path = "sim_queue.rs"]
mod queue;
#[path = "sim_stats.rs"]
mod stats;
use queue::Klipper;

/// The most seconds until all have a change made anywhere, and until all know who is there.
const REACHES: u64 = 60;

/// The network and the clock.
struct Wires {
    now: Mutex<Instant>,
    rng: Mutex<SmallRng>,
    /// The printer at each address that is on, and the part of the network it is in.
    at: Mutex<BTreeMap<Ipv4Addr, (Weak<Service>, u8)>>,
    /// One in so many requests or answers is lost. 0 for none.
    loses: Mutex<u32>,
    /// A printer loses its power at one of its requests or its Klipper's: which one, and whether after it was done.
    fuse: Mutex<Option<(Ipv4Addr, u32, bool)>>,
    /// The requests each address sent.
    sent: Mutex<BTreeMap<Ipv4Addr, u32>>,
    /// The history of each printer whose Moonraker answers, the first job first.
    history: Mutex<BTreeMap<Ipv4Addr, Vec<Value>>>,
}

struct Plug {
    wires: Arc<Wires>,
    address: Ipv4Addr,
}

impl Net for Plug {
    fn now(&self) -> Instant {
        *self.wires.now.lock().unwrap()
    }

    fn address(&self) -> Ipv4Addr {
        self.address
    }

    fn seed(&self) -> u64 {
        self.wires.rng.lock().unwrap().random()
    }

    fn post(&self, to: Ipv4Addr, path: &str, body: &[u8]) -> Result<Vec<u8>, Error> {
        let away = || Error::Away("lost".into());
        *self.wires.sent.lock().unwrap().entry(self.address).or_default() += 1;
        let service = {
            let at = self.wires.at.lock().unwrap();
            let (_, part) = at.get(&self.address).ok_or_else(away)?;
            let (service, other) = at.get(&to).ok_or_else(away)?;
            service.upgrade().filter(|_| part == other).ok_or_else(away)?
        };
        let loses = *self.wires.loses.lock().unwrap();
        let lost = || loses > 0 && self.wires.rng.lock().unwrap().random_range(0..loses) == 0;
        if lost() {
            return Err(away());
        }
        let answer = self.wires.burning(self.address, || {
            let asked = || service.asked(path, body, self.address);
            // The other printer may be the one that goes off.
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(asked)).unwrap_or_else(|_| {
                self.wires.at.lock().unwrap().remove(&to);
                Err(away())
            })
        });
        match lost() {
            true => Err(away()),
            false => answer,
        }
    }

    fn stream(&self, to: Ipv4Addr, path: &str, body: &[u8]) -> Result<Body, Error> {
        let mut answer = self.post(to, path, body)?;
        // The connection may end anywhere in it.
        let loses = *self.wires.loses.lock().unwrap();
        let mut rng = self.wires.rng.lock().unwrap();
        if loses > 0 && rng.random_range(0..loses) == 0 {
            let length = rng.random_range(0..answer.len());
            answer.truncate(length);
        }
        Ok(Body(Box::new(std::io::Cursor::new(answer))))
    }

    fn get_local(&self, url: &str) -> Result<Value, Error> {
        let history = self.wires.history.lock().unwrap();
        let jobs = history.get(&self.address);
        let (Some((_, query)), Some(jobs)) = (url.split_once("/server/history/list?limit=50&start="), jobs) else {
            return Err(Error::Away("nothing else runs in this test".into()));
        };
        let start: usize = query.split('&').next().unwrap().parse().unwrap();
        let page: Vec<&Value> = jobs.iter().skip(start).take(50).collect();
        Ok(json!({"result": {"count": page.len(), "jobs": page}}))
    }
}

impl Wires {
    /// Do something a printer does, unless its power goes off before or after it.
    fn burning<T>(&self, address: Ipv4Addr, act: impl FnOnce() -> T) -> T {
        let ends = {
            let mut fuse = self.fuse.lock().unwrap();
            match &mut *fuse {
                Some((at, left, after)) if *at == address => {
                    let ends = (*left == 0).then_some(*after);
                    *left = left.saturating_sub(1);
                    if ends.is_some() {
                        *fuse = None;
                    }
                    ends
                }
                _ => None,
            }
        };
        if ends == Some(false) {
            std::panic::resume_unwind(Box::new("off"));
        }
        let done = act();
        if ends == Some(true) {
            std::panic::resume_unwind(Box::new("off"));
        }
        done
    }
}

struct Printer {
    id: Id,
    sign: Secret,
    address: Ipv4Addr,
    folder: PathBuf,
    owner: Arc<Numbers>,
    klipper: Arc<Klipper>,
    service: Option<Arc<Service>>,
}

struct World {
    seed: u64,
    wires: Arc<Wires>,
    printers: Vec<Printer>,
    next_item: u64,
}

impl Drop for World {
    fn drop(&mut self) {
        if std::thread::panicking() {
            eprintln!("The seed was {}.", self.seed);
        }
    }
}

impl World {
    /// `size` printers that are paired and on. Only those next to each other have a key, as after pairing one by one.
    fn new(name: &str, size: usize, seed: u64) -> World {
        let mut rng = SmallRng::seed_from_u64(seed);
        let printers = (0..size)
            .map(|number| Printer {
                id: Id(rng.random()),
                sign: Secret::from(rng.random()),
                address: Ipv4Addr::new(192, 168, 1, 10 + number as u8),
                folder: folder(&format!("sim-{name}-{size}-{seed}-{number}")),
                owner: Arc::default(),
                klipper: Arc::default(),
                service: None,
            })
            .collect();
        let mut world = World {
            seed,
            wires: Arc::new(Wires {
                now: Mutex::new(Instant::now()),
                rng: Mutex::new(rng),
                at: Mutex::default(),
                loses: Mutex::new(50),
                fuse: Mutex::default(),
                sent: Mutex::default(),
                history: Mutex::default(),
            }),
            printers,
            next_item: 0,
        };
        for number in 0..size {
            world.pair(number, 0..size);
            world.start(number);
        }
        world
    }

    fn random(&self, below: usize) -> usize {
        self.wires.rng.lock().unwrap().random_range(0..below)
    }

    /// Write a printer's list.
    fn pair(&self, number: usize, with: std::ops::Range<usize>) {
        let me = &self.printers[number];
        let key = |other: usize| hex(&seal::derive(&[number.min(other) as u8], b"", &[b"test"]));
        let others = with.filter(|other| *other != number).map(|other| {
            let its = &self.printers[other];
            let keys = if other.abs_diff(number) == 1 { vec![key(other)] } else { vec![] };
            json!({"id": its.id.to_string(), "count": 1, "removed": false, "public": hex(&Signer::new(&its.sign).public()),
                   "keys": keys, "name": format!("Printer {other}"), "model": "max4", "version": "", "seen": null,
                   "address": its.address.to_string()})
        });
        let others: Vec<Value> = others.collect();
        let list = json!({"id": me.id.to_string(), "count": 1, "sign": me.sign.text(), "run": 0,
                          "share": {}, "since": {}, "printers": others, "former": [],
                          "accepted": null, "dismissed": []});
        std::fs::write(me.folder.join("printers.json"), list.to_string()).unwrap();
    }

    fn start(&mut self, number: usize) {
        let printer = &mut self.printers[number];
        let mut web = Web::new();
        web.net = Some(Arc::new(Plug {
            wires: Arc::clone(&self.wires),
            address: printer.address,
        }));
        let stats = Stats::open(
            printer.folder.join("print-stats.json"),
            printer.folder.join("group.json"),
        );
        let owners: [(Kind, Box<dyn Owner>); 2] = [
            (Kind::Filaments, Box::new(Arc::clone(&printer.owner))),
            (Kind::Stats, Box::new(Arc::clone(&stats))),
        ];
        let service = Service::build(
            web,
            Book::with(
                printer.folder.join("printers.json"),
                printer.folder.join("group.json"),
                |path, text, _| std::fs::write(path, text),
            ),
            Carrier::new(printer.folder.join("read.json"), BTreeMap::from(owners)),
            stats,
            Box::new(queue::Plugged {
                klipper: Arc::clone(&printer.klipper),
                wires: Arc::clone(&self.wires),
                address: printer.address,
                folder: printer.folder.clone(),
            }),
            super::queue::Takes::open(printer.folder.join("takes.json")),
        );
        service.own.set_model("max4");
        let at = (Arc::downgrade(&service), 0);
        self.wires.at.lock().unwrap().insert(printer.address, at);
        service.group_changed();
        service.resume_take();
        printer.service = Some(service);
    }

    fn stop(&mut self, number: usize) {
        self.wires.at.lock().unwrap().remove(&self.printers[number].address);
        self.printers[number].service = None;
    }

    fn service(&self, number: usize) -> &Arc<Service> {
        self.printers[number].service.as_ref().unwrap()
    }

    fn on(&self) -> Vec<usize> {
        (0..self.printers.len())
            .filter(|number| self.printers[*number].service.is_some())
            .collect()
    }

    /// Let time pass until `done`, for `most` seconds at most. Returns whether it was, after how many seconds.
    fn until(&self, most: u64, done: impl Fn(&World) -> bool) -> (bool, f64) {
        let start = *self.wires.now.lock().unwrap();
        let end = start + Duration::from_secs(most);
        loop {
            let mut on = self.on();
            let turn = self.random(on.len());
            on.rotate_left(turn);
            let mut next = end;
            let mut quiet = true;
            for number in on {
                let (did, due) = self.service(number).step();
                quiet &= !did;
                next = next.min(due.unwrap_or(end));
            }
            let mut now = self.wires.now.lock().unwrap();
            let passed = now.duration_since(start).as_secs_f64();
            if quiet {
                if *now >= end {
                    drop(now);
                    return (done(self), passed);
                }
                *now = next.max(*now + Duration::from_millis(1)).min(end);
            }
            drop(now);
            if done(self) {
                return (true, passed);
            }
        }
    }

    fn pass(&self, seconds: u64) {
        self.until(seconds, |_| false);
    }

    /// A change made on a printer.
    fn change(&mut self, number: usize) -> u64 {
        self.next_item += 1;
        self.printers[number].owner.add(self.next_item);
        if let Some(service) = &self.printers[number].service {
            service.changed(Kind::Filaments);
        }
        self.next_item
    }

    fn have(&self, item: u64) -> bool {
        self.on()
            .iter()
            .all(|number| self.printers[*number].owner.items().contains(&item))
    }

    fn reaches_all(&self, item: u64) {
        let (reached, _) = self.until(REACHES, |world| world.have(item));
        assert!(
            reached,
            "change {item} isn't everywhere after {REACHES} s\n{}",
            self.shown()
        );
    }

    /// The printers one shows as there.
    fn there(&self, number: usize) -> BTreeSet<usize> {
        let inner = lock(&self.service(number).inner);
        let online = |id: Id| inner.peers.get(&id).is_some_and(|peer| peer.online());
        (0..self.printers.len())
            .filter(|other| online(self.printers[*other].id))
            .collect()
    }

    /// What each printer has and shows, for a test that fails.
    fn shown(&self) -> String {
        let line = |number: usize| {
            let inner = lock(&self.service(number).inner);
            let gossip = inner.gossip.as_ref().map(|gossip| gossip.there().len());
            let list = inner.book.known().unwrap().printers().count();
            let lacks: Vec<usize> = self
                .on()
                .into_iter()
                .filter(|other| {
                    let peer = inner.peers.get(&self.printers[*other].id);
                    *other != number && !peer.is_some_and(|peer| peer.online())
                })
                .collect();
            let items = self.printers[number].owner.items();
            let told: BTreeMap<usize, u64> = self
                .on()
                .into_iter()
                .filter_map(|other| {
                    let heads = &inner.peers.get(&self.printers[other].id)?.told.heads;
                    Some((other, heads.get(&Kind::Filaments)?.last))
                })
                .collect();
            format!("{number}: {list} listed, {gossip:?} there, lacks {lacks:?}, items {items:?}, told {told:?}\n")
        };
        self.on().into_iter().map(line).collect()
    }

    /// Every printer that is on shows those that are on, and no other.
    fn agree(&self) -> bool {
        let on: BTreeSet<usize> = self.on().into_iter().collect();
        on.iter().all(|number| {
            let mut there = self.there(*number);
            there.insert(*number);
            there == on
        })
    }

    fn all_agree(&self, most: u64) {
        let (agree, _) = self.until(most, World::agree);
        assert!(agree, "they don't agree after {most} s\n{}", self.shown());
    }

    /// The most requests any printer sends in a minute, with `news` twice in each.
    fn requests(&self, minutes: u32, news: impl Fn()) -> u32 {
        self.wires.sent.lock().unwrap().clear();
        for _ in 0..minutes * 2 {
            news();
            self.pass(30);
        }
        let sent = self.wires.sent.lock().unwrap();
        sent.values().max().copied().unwrap_or(0).div_ceil(minutes)
    }
}

fn seeds(test: impl Fn(u64)) {
    (1..=3).for_each(test);
}

#[test]
fn a_change_made_anywhere_reaches_all_within_a_minute() {
    seeds(|seed| {
        for size in [2, 3, 5, 16] {
            let mut world = World::new("change", size, seed);
            world.all_agree(REACHES);
            for _ in 0..4 {
                let wait = world.random(40) as u64;
                world.pass(wait);
                let number = world.random(size);
                let item = world.change(number);
                world.reaches_all(item);
            }
        }
    });
}

#[test]
fn a_printer_that_goes_away_and_one_that_restarts_come_back() {
    seeds(|seed| {
        let mut world = World::new("away", 16, seed);
        world.all_agree(REACHES);
        let gone = world.random(16);
        world.stop(gone);
        world.all_agree(4 * 60);
        // What was made while it was off, there and here.
        let there = world.change((gone + 5) % 16);
        world.reaches_all(there);
        world.pass(600);
        let here = world.change(gone);
        // It comes back at another address.
        world.printers[gone].address = Ipv4Addr::new(192, 168, 1, 200);
        world.start(gone);
        world.reaches_all(there);
        world.reaches_all(here);
        world.all_agree(REACHES);

        // One that starts again at once isn't missed by anyone, and what came just before isn't lost.
        let again = (gone + 1) % 16;
        let item = world.change(again);
        world.pass(1);
        world.stop(again);
        world.start(again);
        world.reaches_all(item);
        world.all_agree(REACHES);
    });
}

#[test]
fn a_group_cut_in_two_joins_again() {
    seeds(|seed| {
        let mut world = World::new("cut", 16, seed);
        world.all_agree(REACHES);
        let cut = 1 + world.random(15);
        let addresses: Vec<Ipv4Addr> = world.printers.iter().map(|printer| printer.address).collect();
        let part = |world: &World, of: fn(usize, usize) -> u8| {
            let mut at = world.wires.at.lock().unwrap();
            for (number, address) in addresses.iter().enumerate() {
                at.get_mut(address).unwrap().1 = of(number, cut);
            }
        };
        part(&world, |number, cut| u8::from(number < cut));
        world.pass(600);
        let one = BTreeSet::from_iter(0..cut);
        for number in 0..16 {
            let mut there = world.there(number);
            there.insert(number);
            assert_eq!(one.contains(&number), there == one, "{number} shows {there:?}");
        }
        let items = [world.change(0), world.change(15)];
        world.pass(60);
        assert!(!world.have(items[0]) && !world.have(items[1]));
        part(&world, |_, _| 0);
        for item in items {
            world.reaches_all(item);
        }
        world.all_agree(REACHES);
    });
}

#[test]
fn a_member_removed_while_its_messages_are_under_way_stays_out() {
    seeds(|seed| {
        let mut world = World::new("removed", 16, seed);
        world.all_agree(REACHES);
        let gone = world.random(16);
        let by = (gone + 3) % 16;
        // It has news and a change of its own, which some have and pass on, and its packets wait to be sent.
        let item = world.change(gone);
        world.service(gone).step();
        let id = world.printers[gone].id;
        world.service(by).unpair(id).unwrap();
        let out = |world: &World| {
            (0..16).filter(|number| *number != gone).all(|number| {
                let inner = lock(&world.service(number).inner);
                let gossip = inner.gossip.as_ref().unwrap();
                inner.book.known().unwrap().printer(id).is_none()
                    && !inner.peers.contains_key(&id)
                    && !gossip.there().contains(&id)
                    && gossip.have()[id.to_string()].is_null()
            }) && !lock(&world.service(gone).inner).book.known().unwrap().is_paired()
        };
        assert!(world.until(REACHES, out).0, "it isn't out everywhere");
        // Nothing brings it back.
        for _ in 0..30 {
            world.pass(20);
            assert!(out(&world));
        }
        // What it stored later stays there, and the others go on.
        let later = world.change(gone);
        let other = world.change(by);
        world.pass(120);
        for number in (0..16).filter(|number| *number != gone) {
            let items = world.printers[number].owner.items();
            assert!(!items.contains(&later) && items.contains(&other));
        }
        assert!(world.printers[gone].owner.items().contains(&item));
    });
}

#[test]
fn a_member_removed_while_it_is_off_leaves_when_it_is_back() {
    seeds(|seed| {
        let mut world = World::new("off", 16, seed);
        world.all_agree(REACHES);
        let gone = world.random(16);
        world.stop(gone);
        let id = world.printers[gone].id;
        world.service((gone + 1) % 16).unpair(id).unwrap();
        world.pass(600);
        // Printers it never talked to as well as those it did.
        world.start(gone);
        let left = |world: &World| !lock(&world.service(gone).inner).book.known().unwrap().is_paired();
        assert!(world.until(REACHES, left).0);
        assert_eq!(
            lock(&world.service(gone).inner).pairings.ended.as_ref().unwrap().0,
            "unpaired"
        );
    });
}

#[test]
fn a_stranger_gets_nothing_and_changes_nothing() {
    let mut world = World::new("stranger", 5, 1);
    world.all_agree(REACHES);
    // It knows everything but the printers' keys, and lists itself and them as a group.
    let (id, sign) = (Id::new(), Secret::new());
    world.printers.push(Printer {
        id,
        sign,
        address: Ipv4Addr::new(192, 168, 1, 99),
        folder: folder("sim-stranger"),
        owner: Arc::default(),
        klipper: Arc::default(),
        service: None,
    });
    world.pair(5, 0..5);
    world.start(5);
    let secret = world.change(0);
    let own = world.change(5);
    world.pass(300);
    for number in 0..5 {
        assert_eq!(world.there(number).len(), 4);
        let inner = lock(&world.service(number).inner);
        assert!(inner.gossip.as_ref().unwrap().have()[id.to_string()].is_null());
        assert!(!world.printers[number].owner.items().contains(&own));
    }
    assert!(world.there(5).is_empty());
    assert!(!world.printers[5].owner.items().contains(&secret));
    // It sends what a member sent once more, and as another.
    let (to, from) = (world.printers[1].id, world.printers[0].id);
    let key = lock(&world.service(0).inner).book.known().unwrap().keys(to)[0].clone();
    let (body, _) = seal::request(&key, Use::Message, from, to, br#"{"call": "news", "have": {}}"#);
    let at = Ipv4Addr::new(192, 168, 1, 99);
    // Without a number the printer handed out, a message with the right key isn't taken either.
    for _ in 0..2 {
        assert!(matches!(
            world.service(1).asked("message", &body, at),
            Err(Error::Status(409, _))
        ));
    }
    let (body, _) = seal::request(&Secret::new(), Use::Message, from, to, br#"{"call": "sync"}"#);
    assert!(matches!(
        world.service(1).asked("message", &body, at),
        Err(Error::Status(403, _))
    ));
    // A member passes on what it says of a stranger, which goes nowhere.
    let news = json!([{"by": id.to_string(), "topic": "doing", "run": 9, "n": 9, "value": {"state": "printing"}}]);
    lock(&world.service(1).inner).gossip.as_mut().unwrap().learn(&news);
    world.pass(120);
    assert!((0..5).all(|number| world.there(number).len() == 4));
}

#[test]
fn a_printers_requests_dont_grow_with_the_group() {
    seeds(|seed| {
        let of = |size: usize| {
            let world = World::new("requests", size, seed);
            *world.wires.loses.lock().unwrap() = 0;
            world.all_agree(REACHES);
            world.pass(600);
            let idle = world.requests(10, || ());
            // All print, and tell of their progress as often as they do.
            let printing = world.requests(10, || {
                for number in 0..size {
                    let mut inner = lock(&world.service(number).inner);
                    let progress = world.random(100);
                    let doing = json!({"state": "printing", "progress": progress as f64 / 100.0});
                    let now = *world.wires.now.lock().unwrap();
                    inner.gossip.as_mut().unwrap().publish(Topic::Doing, doing, now);
                }
            });
            // Moonraker charges the spool of each printer that prints once a minute, and the change goes to all.
            let item = std::cell::Cell::new(1_000_000);
            let charging = world.requests(10, || {
                for number in 0..size {
                    if world.random(2) == 0 {
                        item.set(item.get() + 1);
                        world.printers[number].owner.add(item.get());
                        world.service(number).changed(Kind::Filaments);
                    }
                }
            });
            (idle, printing, charging)
        };
        let (few, many) = (of(5), of(16));
        assert!(
            many.0 <= few.0,
            "{many:?} a minute in a group of 16, {few:?} in one of 5"
        );
        // The pace of the probes and the gossip and one question to each of 3 others, however much there is to tell.
        assert!(few.0 <= 10 && few.1 <= 23 && many.1 <= 23, "{few:?} {many:?} a minute");
        // Every printer reads each charge and passes it on, so this grows with how many print, though more slowly.
        assert!(few.2 <= 45 && many.2 <= 80, "{few:?} {many:?} a minute");
    });
}

#[test]
fn a_change_asks_about_its_own_kind_alone_and_one_nobody_told_of_is_found_within_the_minute() {
    let mut world = World::new("kinds", 2, 1);
    *world.wires.loses.lock().unwrap() = 0;
    world.all_agree(REACHES);
    world.pass(120);
    let looks = |world: &World| {
        let looks = &world.printers[0].owner.looks;
        looks.load(std::sync::atomic::Ordering::SeqCst)
    };
    let before = looks(&world);
    world.change(0);
    world.pass(3);
    assert!(looks(&world) > before);
    // The call that told of this one was lost, and another kind changes more often than every minute.
    world.next_item += 1;
    let item = world.next_item;
    world.printers[0].owner.add(item);
    let before = looks(&world);
    for _ in 0..13 {
        world.service(0).changed(Kind::Stats);
        world.pass(5);
    }
    assert!(world.have(item), "{}", world.shown());
    assert!(looks(&world) - before <= 2);
}

#[test]
fn a_new_member_is_known_to_all_though_one_is_off() {
    let mut world = World::new("new", 6, 4);
    // 5 joins 0 alone, while 3 is off.
    for number in 0..6 {
        world.stop(number);
    }
    for number in 0..5 {
        world.pair(number, 0..5);
        world.start(number);
    }
    world.all_agree(REACHES);
    world.stop(3);
    world.pass(300);
    let key = Secret::new();
    let mut entries: Vec<Entry> = {
        let inner = lock(&world.service(0).inner);
        inner.book.known().unwrap().entries("Printer 0", "max4")
    };
    entries[0].address = Some(world.printers[0].address);
    entries.push(Entry {
        id: world.printers[5].id,
        count: 1,
        removed: false,
        public: Signer::new(&world.printers[5].sign).public(),
        name: "Printer 5".into(),
        model: "max4".into(),
        address: Some(world.printers[5].address),
    });
    world.pair(5, 5..6);
    world.start(5);
    for (number, other) in [(0, 5), (5, 0)] {
        let id = world.printers[other].id;
        let service = world.service(number);
        let mut inner = lock(&service.inner);
        let joined = inner.book.change(|group| {
            let merged = group.join(&entries);
            group.pair(id, key.clone());
            merged
        });
        drop(inner);
        service.group_changed();
        service.may_be_at(joined.unwrap());
    }
    let item = world.change(5);
    world.reaches_all(item);
    world.all_agree(REACHES);
    world.start(3);
    world.reaches_all(item);
    world.all_agree(REACHES);
}

#[test]
fn a_removed_printer_cant_come_back_through_one_that_hasnt_heard() {
    seeds(|seed| {
        let mut world = World::new("undo", 5, seed);
        world.all_agree(REACHES);
        let id = world.printers[4].id;
        // 1 to 3 are off while 0 removes 4, which stays on, hears nothing of it, and finds them first.
        (1..4).for_each(|number| world.stop(number));
        world.service(0).unpair(id).unwrap();
        world.stop(0);
        (1..4).for_each(|number| world.start(number));
        let public = Signer::new(&world.printers[4].sign).public();
        for count in [2, 9, u64::MAX] {
            let raised = json!([{"id": id.to_string(), "count": count, "removed": false, "public": hex(&public),
                                 "name": "Printer 4", "model": "max4", "address": null}]);
            for number in 1..4 {
                let to = world.printers[number].id;
                let body = json!({"call": "members", "printers": raised});
                *world.wires.loses.lock().unwrap() = 0;
                assert!(world.service(4).call(to, &body, link::WAIT).is_ok());
            }
        }
        *world.wires.loses.lock().unwrap() = 50;
        world.pass(60);
        world.start(0);
        let out = |world: &World| {
            let listed = |number: usize| {
                lock(&world.service(number).inner)
                    .book
                    .known()
                    .unwrap()
                    .printer(id)
                    .is_some()
            };
            !(0..4).any(listed) && !lock(&world.service(4).inner).book.known().unwrap().is_paired()
        };
        assert!(world.until(REACHES * 2, out).0, "it isn't out\n{}", world.shown());
        for _ in 0..10 {
            world.pass(60);
            assert!(out(&world));
        }
    });
}

#[test]
fn printers_that_share_a_kind_in_different_ways_leave_it_until_both_can() {
    let mut world = World::new("releases", 2, 1);
    world.all_agree(REACHES);
    let before = world.change(0);
    world.reaches_all(before);
    let (me, other) = (world.printers[0].id, world.printers[1].id);
    // 1 says it shares filaments in a way 0 doesn't know, as after an update.
    let say = |world: &World, protocols: Value| {
        let mut kinds = super::protocols_json(&super::own_kinds());
        kinds["filaments"] = protocols;
        let share: Vec<&str> = Kind::ALL.iter().map(|kind| kind.name()).collect();
        let about = json!({"name": "Printer 1", "kinds": kinds, "share": share, "addresses": []});
        lock(&world.service(0).inner)
            .peers
            .get_mut(&other)
            .unwrap()
            .hear(Topic::About, &about);
        world.service(0).state()["printers"][0]["update_needed"].clone()
    };
    let needed = say(&world, json!([2]));
    assert_eq!(needed, json!({"kinds": ["filaments"], "printer": me.to_string()}));
    assert_eq!(say(&world, json!([0]))["printer"], json!(other.to_string()));
    let service = Arc::clone(world.service(0));
    assert!(!service.shares_with(other, Kind::Filaments) && service.shares_with(other, Kind::Presets));
    // Nothing of it crosses, whichever printer asks, and both keep what they have.
    let (here, there) = (world.change(0), world.change(1));
    // Printer 1 says again what it is after a minute. News of a change takes seconds.
    world.pass(50);
    let items = |world: &World, number: usize| world.printers[number].owner.items();
    assert_eq!(
        (items(&world, 0), items(&world, 1)),
        (vec![before, here], vec![before, there])
    );
    // Once both know a way, all of it does.
    assert_eq!(say(&world, json!([1, 2])), Value::Null);
    world.reaches_all(here);
    world.reaches_all(there);
}

#[test]
fn a_browser_waits_only_so_long_for_an_address_being_checked() {
    let world = World::new("checked", 2, 1);
    world.all_agree(REACHES);
    let (service, other) = (world.service(0), world.printers[1].id);
    assert_eq!(service.checked_address(other), Some(world.printers[1].address));
    // Another request checks it, and that one never ends.
    let mut inner = lock(&service.inner);
    let peer = inner.peers.get_mut(&other).unwrap();
    (peer.checking, peer.heard) = (true, None);
    drop(inner);
    let began = Instant::now();
    assert_eq!(service.checked_within(other, Duration::from_millis(50)), None);
    assert!(began.elapsed() < Duration::from_secs(5));
}
