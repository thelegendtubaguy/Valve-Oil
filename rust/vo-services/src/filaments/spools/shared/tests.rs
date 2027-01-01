use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

use rusqlite::Connection;

use super::super::store::{Action, Page, SlotRequest, Store, Use};
use super::*;
use crate::filaments::library::tests::temp;
use crate::share::Ask;

const NAMES: [&str; 4] = ["Max 4", "Plus 5", "Smart 5", "Q2"];
const TAG: &[u8] = &[4, 0xAA, 0xBB, 0xCC];

fn printer_uuid(number: usize) -> String {
    format!("{number:08x}-0000-4000-8000-000000000000")
}

fn group(number: usize) -> Group {
    let mut group = Group::default();
    group.me = printer_uuid(number);
    for (number, name) in NAMES.iter().enumerate() {
        group.names.insert(printer_uuid(number), name.to_string());
    }
    group
}

/// A printer's filament library: what every printer knows each of its IDs as.
#[derive(Clone, Default)]
struct Known(Arc<Mutex<BTreeMap<String, String>>>);

impl Known {
    fn set(&self, library: &str, shared: &str) {
        self.0.lock().unwrap().insert(library.into(), shared.into());
    }
}

impl Filaments for Known {
    fn shared_id(&self, library: &str) -> Option<String> {
        self.0.lock().unwrap().get(library).cloned()
    }

    fn library_id(&self, shared: &str) -> Option<String> {
        let known = self.0.lock().unwrap();
        let found = known.iter().find(|(_, id)| *id == shared);
        found.map(|(library, _)| library.clone())
    }
}

struct Printer {
    number: usize,
    path: std::path::PathBuf,
    store: Store,
    group: Arc<Mutex<Group>>,
    filaments: Known,
    /// The log and place each other printer has read this one's to.
    read: BTreeMap<usize, (String, i64)>,
}

impl Printer {
    fn new(test: &str, number: usize) -> Printer {
        let path = temp(&format!("{test}-{number}")).join("spools.db");
        let group = Arc::new(Mutex::new(group(number)));
        Printer {
            number,
            store: Printer::open(&path, &group),
            path,
            group,
            filaments: Known::default(),
            read: BTreeMap::new(),
        }
    }

    fn open(path: &std::path::Path, group: &Arc<Mutex<Group>>) -> Store {
        let group = Arc::clone(group);
        Store::in_group(path.to_path_buf(), move || group.lock().unwrap().clone())
    }

    fn restart(&mut self) {
        self.store = Printer::open(&self.path, &self.group);
    }

    fn slot(&self, action: Action, id: Option<i64>, tag: Option<&[u8]>, filament: Option<Filament>) -> Option<Value> {
        let request = SlotRequest {
            slot: 0,
            action,
            spool: id,
            tag: tag.map(<[u8]>::to_vec),
            filament,
        };
        self.store.slot(&request).unwrap()
    }

    /// A new spool with a tag.
    fn start(&self, tag: &[u8]) -> i64 {
        number_of(&self.slot(Action::New, None, Some(tag), Some(red())).unwrap())
    }

    fn find(&self, tag: &[u8]) -> Option<Value> {
        self.slot(Action::Find, None, Some(tag), None)
    }

    fn charge(&self, id: i64, grams: i64, now: i64) {
        self.store.charge(id, Use::Weight(grams * 1000), now).unwrap();
    }

    fn weigh(&self, id: i64, start: Option<i64>, left: Option<i64>) {
        let milligrams = |grams: Option<i64>| grams.map(|grams| grams * 1000);
        self.store.weigh(id, milligrams(start), milligrams(left)).unwrap();
    }

    fn ask(&self, log: &str, after: i64, limit: usize) -> Value {
        let ask = Ask {
            log: log.into(),
            after,
            limit: Some(limit),
        };
        self.store.changes(&ask, &self.filaments).unwrap()
    }

    fn take(&self, changes: &[Change]) -> i64 {
        self.store.take(changes, &self.filaments).unwrap()["taken"]
            .as_i64()
            .unwrap()
    }

    /// Every shared spool as others get it.
    fn all(&self) -> BTreeMap<String, Value> {
        let mut all = BTreeMap::new();
        let (mut log, mut after) = (String::new(), 0);
        loop {
            let page = self.ask(&log, after, 200);
            for change in page["changes"].as_array().unwrap() {
                all.insert(change["id"].as_str().unwrap().to_string(), change.clone());
            }
            if page["more"] == json!(false) {
                return all;
            }
            (log, after) = (page["log"].as_str().unwrap().into(), page["last"].as_i64().unwrap());
        }
    }

    fn execute(&self, sql: &str) -> usize {
        Connection::open(&self.path).unwrap().execute(sql, []).unwrap()
    }
}

fn red() -> Filament {
    Filament {
        vendor: Some("Acme".into()),
        name: Some("Red".into()),
        material: Some("PLA".into()),
        colors: vec![255, 0, 0],
        ..Filament::default()
    }
}

fn number_of(spool: &Value) -> i64 {
    spool["id"].as_i64().unwrap()
}

fn weights(spool: &Value) -> (f64, Option<f64>) {
    (
        spool["used_weight"].as_f64().unwrap(),
        spool["remaining_weight"].as_f64(),
    )
}

fn changes_of(page: &Value) -> Vec<Change> {
    let changes = page["changes"].as_array().unwrap();
    changes.iter().map(|change| Change::parse(change).unwrap()).collect()
}

/// `to` takes what it hasn't had from `from`, as vo-peers does. Returns how many changes were sent.
fn send(from: &mut Printer, to: &Printer) -> usize {
    let (mut log, mut after) = from.read.get(&to.number).cloned().unwrap_or_default();
    let mut sent = 0;
    loop {
        let page = from.ask(&log, after, 5);
        let changes = changes_of(&page);
        sent += changes.len();
        to.take(&changes);
        (log, after) = (page["log"].as_str().unwrap().into(), page["last"].as_i64().unwrap());
        if page["more"] == json!(false) {
            from.read.insert(to.number, (log, after));
            return sent;
        }
    }
}

/// Until nobody has anything new.
fn meet(printers: &mut [Printer]) {
    for _ in 0..20 {
        let mut sent = 0;
        for from in 0..printers.len() {
            for to in 0..printers.len() {
                if from != to {
                    let [one, other] = printers.get_disjoint_mut([from, to]).unwrap();
                    sent += send(one, other);
                }
            }
        }
        if sent == 0 {
            return;
        }
    }
    panic!("the printers never stop sending");
}

fn printers<const N: usize>(test: &str) -> [Printer; N] {
    std::array::from_fn(|number| Printer::new(test, number))
}

fn same_on_all(printers: &[Printer]) {
    let all = |printer: &Printer| {
        let mut all = printer.all();
        // Of two deletions of one spool, or of two spools with one tag, each printer keeps the one it had first.
        for change in all.values_mut().filter(|change| change["deleted"] == json!(true)) {
            change["order"].take();
            change["by"].take();
            change["value"].as_object_mut().unwrap().remove("tags");
        }
        all
    };
    let first = all(&printers[0]);
    for printer in &printers[1..] {
        let name = NAMES[printer.number];
        let other = all(printer);
        assert_eq!(other.len(), first.len(), "{name}");
        for (id, change) in &first {
            assert_eq!(&other[id], change, "{name}");
        }
    }
}

#[test]
fn a_spool_goes_on_with_its_count_on_another_printer() {
    let mut two: [Printer; 2] = printers("moves");
    two[1].start(&[9; 7]);
    two[1].start(&[8; 7]);
    let id = two[0].start(TAG);
    two[0].weigh(id, Some(1000), None);
    two[0].charge(id, 300, 100);
    meet(&mut two);
    let there = two[1].find(TAG).unwrap();
    assert_eq!(weights(&there), (300.0, Some(700.0)));
    // Its own number there, and where it was started.
    assert_eq!(number_of(&there), 3);
    let started = json!({"id": printer_uuid(0), "name": "Max 4", "spool": 1});
    assert_eq!(there["started_on"], started);
    assert!(two[0].store.spool(1).unwrap().get("started_on").is_none());
    two[1].charge(3, 50, 200);
    meet(&mut two);
    for (printer, id) in [(0, 1), (1, 3)] {
        assert_eq!(weights(&two[printer].store.spool(id).unwrap()), (350.0, Some(650.0)));
    }
    same_on_all(&two);
    // A search finds it by either number, once.
    let found = |text: &str| -> Vec<i64> {
        let page = Page {
            limit: 1,
            before: None,
            search: text.into(),
            material: None,
            there: false,
        };
        let (mut spools, next) = two[1].store.page(&page).unwrap();
        if next.is_some() {
            spools.extend(two[1].store.page(&Page { before: next, ..page }).unwrap().0);
        }
        spools.iter().map(number_of).collect()
    };
    assert_eq!(found("#3"), [3]);
    assert_eq!(found("1"), [3, 1]);
    assert_eq!(
        two[1]
            .store
            .page(&Page {
                limit: 9,
                before: None,
                search: String::new(),
                material: None,
                there: false,
            })
            .unwrap()
            .0[0]["started_on"],
        started
    );
}

#[test]
fn a_paired_printer_writes_a_spools_use_once_for_each_minutes_charge() {
    let mut all: [Printer; 3] = printers("writes");
    let spool = all[0].start(TAG);
    meet(&mut all);
    // Another connection sees each write another one made.
    let seen: Vec<Connection> = all
        .iter()
        .map(|printer| Connection::open(&printer.path).unwrap())
        .collect();
    let writes = || -> Vec<i64> {
        let version = |seen: &Connection| seen.query_row("PRAGMA data_version", [], |row| row.get(0));
        seen.iter().map(|seen| version(seen).unwrap()).collect()
    };
    for minute in 1..=5 {
        // Moonraker charges a spool once a minute. The change then comes from each printer that has it.
        let before = writes();
        all[0].charge(spool, 2, minute * 60);
        meet(&mut all);
        let after = writes();
        let made: Vec<i64> = after
            .iter()
            .zip(&before)
            .map(|(after, before)| after - before)
            .collect();
        assert_eq!(made, [1, 1, 1], "in minute {minute}");
        // Nothing is written while nothing is used, however often they ask.
        meet(&mut all);
        assert_eq!(writes(), after);
    }
    same_on_all(&all);
    assert_eq!(weights(&all[2].find(TAG).unwrap()).0, 10.0);
}

#[test]
fn use_while_apart_is_added_once_whatever_arrives_when() {
    let mut three: [Printer; 3] = printers("apart");
    let id = three[0].start(TAG);
    three[0].weigh(id, Some(1000), None);
    meet(&mut three);
    let there = number_of(&three[1].find(TAG).unwrap());
    let before = changes_of(&three[0].ask("", 0, 9));
    for (grams, now) in [(20, 100), (30, 160)] {
        three[0].charge(id, grams, now);
    }
    three[1].charge(there, 30, 130);
    let after = changes_of(&three[0].ask("", 0, 9));
    let others = changes_of(&three[1].ask("", 0, 9));
    let third = &three[2];
    assert_eq!(third.take(&after), 1);
    // The same again, and what was before it.
    assert_eq!(third.take(&after), 0);
    assert_eq!(third.take(&before), 0);
    assert_eq!(third.take(&others), 1);
    assert_eq!(third.take(&others), 0);
    assert_eq!(weights(&third.find(TAG).unwrap()), (80.0, Some(920.0)));
    // The first two hear of each other through the third alone.
    let [one, two, three] = &mut three;
    send(three, one);
    send(three, two);
    assert_eq!(weights(&one.store.spool(id).unwrap()), (80.0, Some(920.0)));
    assert_eq!(weights(&two.store.spool(there).unwrap()), (80.0, Some(920.0)));
}

#[test]
fn a_weight_set_on_either_printer_is_the_same_on_all() {
    let mut two: [Printer; 2] = printers("weigh");
    let id = two[0].start(TAG);
    two[0].charge(id, 100, 10);
    meet(&mut two);
    let there = number_of(&two[1].find(TAG).unwrap());
    assert_eq!(weights(&two[1].store.spool(there).unwrap()), (100.0, None));
    // Without a starting weight, what's left makes one with the use of both.
    two[1].charge(there, 50, 20);
    two[1].weigh(there, None, Some(600));
    meet(&mut two);
    assert_eq!(weights(&two[0].store.spool(id).unwrap()), (150.0, Some(600.0)));
    // More left than was counted, set on the one that didn't start it, while the other uses the spool.
    two[1].weigh(there, None, Some(700));
    assert_eq!(weights(&two[1].store.spool(there).unwrap()), (50.0, Some(700.0)));
    two[0].charge(id, 40, 30);
    meet(&mut two);
    for (printer, id) in [(0, id), (1, there)] {
        // The use the weight didn't know of comes off it.
        assert_eq!(weights(&two[printer].store.spool(id).unwrap()), (90.0, Some(660.0)));
    }
    // Both weigh it while apart, and one of the two stands on both, less what each used since.
    two[0].weigh(id, None, Some(500));
    two[1].weigh(there, Some(900), Some(400));
    two[1].charge(there, 10, 40);
    meet(&mut two);
    let left = weights(&two[0].store.spool(id).unwrap()).1;
    assert_eq!(weights(&two[1].store.spool(there).unwrap()).1, left);
    assert!(left == Some(490.0) || left == Some(390.0), "{left:?}");
    same_on_all(&two);
}

#[test]
fn a_tag_both_knew_is_one_spool_with_what_is_left_on_the_one_used_last() {
    let mut three: [Printer; 3] = printers("joined");
    let one = three[0].start(TAG);
    three[0].weigh(one, Some(1000), None);
    three[0].charge(one, 300, 100);
    let other = three[1].start(TAG);
    three[1].weigh(other, Some(750), None);
    three[1].charge(other, 50, 500);
    // The third gets each from its own printer before those two meet.
    let [first, second, third] = &mut three;
    send(first, third);
    send(second, third);
    assert_eq!(weights(&third.find(TAG).unwrap()), (350.0, Some(700.0)));
    meet(&mut three);
    for (printer, id) in [(0, one), (1, other)] {
        let spool = three[printer].store.spool(id).unwrap();
        assert_eq!(weights(&spool), (350.0, Some(700.0)));
        // It was started on both, so each shows its own number.
        assert!(spool.get("started_on").is_none());
        assert_eq!(number_of(&three[printer].find(TAG).unwrap()), id);
        assert_eq!(three[printer].all().len(), 1);
    }
    same_on_all(&three);
    // Each goes on counting its own.
    three[0].charge(one, 5, 600);
    three[1].charge(other, 6, 600);
    meet(&mut three);
    assert_eq!(weights(&three[2].find(TAG).unwrap()), (361.0, Some(689.0)));
    same_on_all(&three);
}

#[test]
fn two_spools_here_that_are_one_elsewhere_become_one_and_both_numbers_lead_to_it() {
    let mut two: [Printer; 2] = printers("two-here");
    let one = two[0].start(TAG);
    let crimson = Filament {
        name: Some("Crimson".into()),
        ..red()
    };
    let other = number_of(&two[0].slot(Action::New, None, Some(&[6; 7]), Some(crimson)).unwrap());
    two[0].weigh(one, Some(1000), None);
    two[0].charge(one, 100, 10);
    two[0].charge(other, 20, 50);
    let there = two[1].start(TAG);
    two[1].slot(Action::Give, Some(there), Some(&[6; 7]), None);
    two[1].charge(there, 3, 30);
    meet(&mut two);
    // The one used last stays, as the likeliest to be in a slot, and nothing of the other one's filament.
    let filaments: String = Connection::open(two[0].store.path())
        .unwrap()
        .query_row("SELECT group_concat(name) FROM filament", [], |row| row.get(0))
        .unwrap();
    assert_eq!(filaments, "Crimson");
    for id in [one, other] {
        let spool = two[0].store.spool(id).unwrap();
        assert_eq!((number_of(&spool), weights(&spool).0), (other, 123.0));
    }
    // A slot that still has the other number uses, weighs, and deletes the same spool.
    two[0].charge(one, 7, 60);
    two[0].weigh(one, Some(1000), None);
    meet(&mut two);
    assert_eq!(weights(&two[1].store.spool(there).unwrap()), (130.0, Some(870.0)));
    same_on_all(&two);
    two[0].store.delete(one).unwrap();
    meet(&mut two);
    assert!(two[0]
        .all()
        .values()
        .chain(two[1].all().values())
        .all(|change| change["deleted"] == json!(true)));
}

#[test]
fn a_tag_given_to_another_spool_on_purpose_joins_nothing() {
    let mut two: [Printer; 2] = printers("turns");
    let old = two[0].start(TAG);
    two[0].charge(old, 900, 10);
    meet(&mut two);
    assert_eq!(weights(&two[1].find(TAG).unwrap()).0, 900.0);
    let new = two[0].start(TAG);
    two[0].charge(new, 5, 20);
    meet(&mut two);
    assert_eq!(weights(&two[1].find(TAG).unwrap()).0, 5.0);
    assert_eq!(two[1].all().len(), 2);
    // Also once the first of them is deleted and what was sent before comes again.
    two[1].store.delete(1).unwrap();
    meet(&mut two);
    two[0].read.clear();
    two[1].read.clear();
    meet(&mut two);
    assert_eq!(weights(&two[0].find(TAG).unwrap()).0, 5.0);
    same_on_all(&two);
}

#[test]
fn a_deleted_spool_stays_deleted_though_another_printer_has_it_loaded() {
    let mut three: [Printer; 3] = printers("deleted");
    let id = three[0].start(TAG);
    three[0].charge(id, 10, 10);
    meet(&mut three);
    let there = number_of(&three[1].find(TAG).unwrap());
    three[0].store.delete(id).unwrap();
    // Used and weighed after that on the other, which hasn't heard.
    three[1].charge(there, 20, 20);
    three[1].weigh(there, Some(1000), None);
    three[1].weigh(there, Some(900), None);
    meet(&mut three);
    for printer in &three {
        assert!(matches!(printer.store.spool(1), Err(Failed::Unknown(1))));
        assert!(printer.find(TAG).is_none());
    }
    assert!(matches!(
        three[1].store.charge(there, Use::Weight(1), 30),
        Err(Failed::Unknown(_))
    ));
    // The tag's next spool is another one, and a printer that starts over gets no spool back.
    let next = three[1].start(TAG);
    assert_ne!(next, there);
    three[1].charge(next, 3, 40);
    for printer in &mut three {
        printer.read.clear();
        printer.restart();
    }
    meet(&mut three);
    for printer in &three {
        assert_eq!(weights(&printer.find(TAG).unwrap()).0, 3.0);
    }
    same_on_all(&three);
}

#[test]
fn a_deletion_reaches_a_spool_that_was_joined_to_it_elsewhere() {
    let mut three: [Printer; 3] = printers("joined-deleted");
    three[0].start(TAG);
    three[1].start(TAG);
    let [one, two, _] = &mut three;
    send(one, two);
    let id = number_of(&two.find(TAG).unwrap());
    two.store.delete(id).unwrap();
    meet(&mut three);
    for printer in &three {
        assert!(printer.find(TAG).is_none(), "{}", NAMES[printer.number]);
    }
    same_on_all(&three);
}

#[test]
fn an_earlier_library_put_back_gets_its_count_and_later_spools_again() {
    let mut two: [Printer; 2] = printers("restored");
    let id = two[0].start(TAG);
    two[0].weigh(id, Some(1000), None);
    two[0].charge(id, 100, 10);
    meet(&mut two);
    let copy = two[0].path.with_extension("copy");
    two[0].execute("PRAGMA user_version = 1");
    Connection::open(&two[0].path)
        .unwrap()
        .execute("VACUUM INTO ?1", [copy.to_str().unwrap()])
        .unwrap();
    two[0].charge(id, 50, 20);
    let later = two[0].start(&[7; 7]);
    two[0].charge(later, 70, 30);
    meet(&mut two);

    let test = two[0].path.with_file_name("restored.db");
    std::fs::copy(&copy, &test).unwrap();
    two[0].path = test;
    two[0].restart();
    // A new spool gets the number the later one had.
    let new = two[0].start(&[6; 7]);
    assert_eq!(new, later);
    two[0].charge(new, 6, 40);
    // The owner's log shows vo-peers that an earlier copy was put back, so it reads the other's from the start.
    let (log, last) = two[0].read[&1].clone();
    assert_eq!(two[0].ask(&log, last, 5)["from"], 0);
    two[1].read.clear();
    meet(&mut two);
    assert_eq!(weights(&two[0].store.spool(id).unwrap()), (150.0, Some(850.0)));
    assert_eq!(weights(&two[0].store.spool(new).unwrap()).0, 6.0);
    assert_eq!(weights(&two[0].find(&[7; 7]).unwrap()).0, 70.0);
    assert_eq!(weights(&two[1].find(&[6; 7]).unwrap()).0, 6.0);
    // From there on its count goes up again.
    two[0].charge(id, 5, 50);
    meet(&mut two);
    assert_eq!(weights(&two[1].find(TAG).unwrap()), (155.0, Some(845.0)));
    same_on_all(&two);
}

#[test]
fn a_library_from_before_the_sharing_put_back_counts_nothing_twice() {
    let mut two: [Printer; 2] = printers("restored-first");
    let id = two[0].start(TAG);
    two[0].charge(id, 100, 10);
    let copy = two[0].path.with_file_name("before.db");
    Connection::open(&two[0].path)
        .unwrap()
        .execute("VACUUM INTO ?1", [copy.to_str().unwrap()])
        .unwrap();
    meet(&mut two);
    two[0].charge(id, 50, 20);
    meet(&mut two);
    two[0].path = copy;
    two[0].read.clear();
    two[1].read.clear();
    two[0].restart();
    meet(&mut two);
    assert_eq!(weights(&two[0].store.spool(id).unwrap()).0, 150.0);
    two[0].charge(id, 7, 30);
    meet(&mut two);
    assert_eq!(weights(&two[1].find(TAG).unwrap()).0, 157.0);
    same_on_all(&two);
}

#[test]
fn a_filament_goes_by_what_every_printer_knows_it_as() {
    let mut three: [Printer; 3] = printers("filaments");
    let (shop, attic) = (printer_uuid(77), printer_uuid(78));
    // Two filaments with one ID, and the third printer lacks the first one.
    three[0].filaments.set("QFJ00", &shop);
    three[1].filaments.set("QFJ00", &attic);
    three[1].filaments.set("QFJ05", &shop);
    let filament = Filament {
        library: Some("QFJ00".into()),
        colors: vec![255, 0, 0, 0, 0, 255],
        gradient: true,
        ..red()
    };
    three[0].slot(Action::New, None, Some(TAG), Some(filament));
    // The same text without an ID is another filament.
    three[2].start(&[9; 7]);
    let [one, two, last] = &mut three;
    send(one, last);
    assert!(last.find(TAG).unwrap()["filament"].get("external_id").is_none());
    assert_eq!(last.find(TAG).unwrap()["filament"]["name"], "Red");
    // It still tells the next one which filament that is.
    send(last, two);
    assert_eq!(two.find(TAG).unwrap()["filament"]["external_id"], "QFJ05");
    assert_eq!(
        two.find(TAG).unwrap()["filament"]["multi_color_direction"],
        "longitudinal"
    );
    assert!(two.find(&[9; 7]).unwrap()["filament"].get("external_id").is_none());
    // The filament arrives later.
    last.filaments.set("QFJ02", &shop);
    last.take(&[]);
    assert_eq!(last.find(TAG).unwrap()["filament"]["external_id"], "QFJ02");
    assert!(last.find(&[9; 7]).unwrap()["filament"].get("external_id").is_none());
    meet(&mut three);
    // A slot's filament corrected on one is corrected on all.
    let blue = Filament {
        name: Some("Blue".into()),
        ..red()
    };
    let id = number_of(&three[1].find(TAG).unwrap());
    three[1].slot(Action::Filament, Some(id), None, Some(blue));
    meet(&mut three);
    assert_eq!(three[0].find(TAG).unwrap()["filament"]["name"], "Blue");
    same_on_all(&three);
}

#[test]
fn only_tagged_spools_and_those_with_a_weight_are_shared() {
    let mut two: [Printer; 2] = printers("loose");
    let id = number_of(&two[0].slot(Action::Start, None, None, Some(red())).unwrap());
    two[0].charge(id, 20, 10);
    meet(&mut two);
    assert!(two[0].all().is_empty());
    two[0].weigh(id, Some(500), None);
    two[0].charge(id, 20, 20);
    meet(&mut two);
    assert_eq!(weights(&two[1].store.spool(1).unwrap()), (40.0, Some(460.0)));
    // Its tag comes later, on the other printer.
    two[1].slot(Action::Give, Some(1), Some(TAG), None);
    meet(&mut two);
    assert_eq!(number_of(&two[0].find(TAG).unwrap()), id);
    same_on_all(&two);
}

#[test]
fn nothing_is_kept_before_spools_are_shared_and_a_deletion_while_they_arent_is_this_printers_own() {
    let mut two: [Printer; 2] = printers("off");
    let id = two[0].start(TAG);
    two[0].charge(id, 10, 10);
    two[0].weigh(id, Some(1000), None);
    let other = two[0].start(&[5; 7]);
    two[0].store.delete(other).unwrap();
    let connection = Connection::open(&two[0].path).unwrap();
    for table in [
        "printer",
        "sharing",
        "run",
        "shared",
        "part",
        "counted",
        "turn",
        "elsewhere",
    ] {
        let rows: i64 = connection
            .query_row(&format!("SELECT COUNT(*) FROM {table}"), [], |row| row.get(0))
            .unwrap();
        assert_eq!(rows, 0, "{table}");
    }
    meet(&mut two);
    // Off here, the spool is used, and then deleted.
    let on = std::mem::take(&mut *two[0].group.lock().unwrap());
    two[0].charge(id, 10, 20);
    two[0].store.delete(id).unwrap();
    assert!(two[0].find(TAG).is_none());
    // On again, it comes back as the same spool, with what the other knows of it.
    *two[0].group.lock().unwrap() = on;
    for printer in &mut two {
        printer.read.clear();
    }
    meet(&mut two);
    let spool = two[0].find(TAG).unwrap();
    assert_eq!((number_of(&spool), weights(&spool)), (id, (10.0, Some(990.0))));
    assert!(spool.get("started_on").is_none());
    same_on_all(&two);
}

#[test]
fn a_printer_with_a_new_identity_counts_nothing_twice() {
    let mut two: [Printer; 2] = printers("identity");
    let id = two[0].start(TAG);
    two[0].charge(id, 100, 10);
    meet(&mut two);
    *two[0].group.lock().unwrap() = group(3);
    two[0].charge(id, 5, 20);
    meet(&mut two);
    assert_eq!(weights(&two[0].store.spool(id).unwrap()).0, 105.0);
    assert_eq!(weights(&two[1].find(TAG).unwrap()).0, 105.0);
    assert!(two[0].store.spool(id).unwrap().get("started_on").is_none());
    two[0].charge(id, 5, 30);
    meet(&mut two);
    assert_eq!(weights(&two[1].find(TAG).unwrap()).0, 110.0);
}

/// What the release before did on the file, which knows none of the shared tables: a charge and a weight as it stored
/// them, and its own check for a file without tables.
#[test]
fn the_release_before_works_on_the_file_and_what_it_counted_is_shared_afterwards() {
    let mut two: [Printer; 2] = printers("earlier-release");
    let id = two[0].start(TAG);
    two[0].weigh(id, Some(1000), None);
    two[0].charge(id, 100, 10);
    meet(&mut two);
    two[1].charge(1, 200, 20);
    meet(&mut two);
    two[0].execute("UPDATE spool SET used = used + 30000, first = COALESCE(first, 30), last = 30 WHERE id = 1");
    let read =
        "SELECT s.id, s.start, s.used, s.first, s.last, f.id, f.library, f.vendor, f.name, f.material, f.colors \
         FROM spool s CROSS JOIN filament f ON f.id = s.filament WHERE s.id = 1";
    let connection = Connection::open(&two[0].path).unwrap();
    let row = connection.query_row(read, [], |row| Ok((row.get(1)?, row.get(2)?)));
    // It shows what both printers used.
    assert_eq!(row.unwrap(), (1_000_000, 330_000));
    two[0].restart();
    two[0].charge(id, 1, 40);
    meet(&mut two);
    assert_eq!(weights(&two[1].store.spool(1).unwrap()), (331.0, Some(669.0)));
    // Weighed there with more left than was counted.
    two[0].execute("UPDATE spool SET start = 1000000, used = 100000 WHERE id = 1");
    two[0].charge(id, 1, 50);
    two[0].weigh(id, Some(1000), None);
    meet(&mut two);
    assert_eq!(weights(&two[1].store.spool(1).unwrap()), (101.0, Some(899.0)));
    // And the other way, this release opens a file from before it.
    let earlier = temp("before-sharing").join("spools.db");
    let connection = Connection::open(&earlier).unwrap();
    connection.execute_batch(include_str!("../schema.sql")).unwrap();
    connection
        .execute_batch("INSERT INTO filament (vendor, colors) VALUES ('Acme', x''); INSERT INTO spool (filament, last) VALUES (1, 0);")
        .unwrap();
    assert_eq!(number_of(&Store::new(earlier).spool(1).unwrap()), 1);
}

#[test]
fn one_change_sends_one_spool_and_a_first_sharing_is_numbered_in_pages() {
    let mut two: [Printer; 2] = printers("pages");
    let ids: Vec<i64> = (0..23u8).map(|tag| two[0].start(&[tag; 7])).collect();
    for slot in 0..3 {
        let id = number_of(&two[0].slot(Action::Start, None, None, Some(red())).unwrap());
        two[0].weigh(id, Some(1000 + slot), None);
    }
    two[0].restart();
    // One is charged on its way, before it has its turn, and one after the page it was in.
    let first = two[0].ask("", 0, 4);
    assert_eq!(
        (first["changes"].as_array().unwrap().len(), &first["more"]),
        (4, &json!(true))
    );
    two[0].charge(ids[20], 9, 10);
    two[0].charge(ids[0], 9, 10);
    meet(&mut two);
    assert_eq!(two[1].all().len(), 26);
    same_on_all(&two);
    for id in [ids[0], ids[20]] {
        assert_eq!(weights(&two[1].find(&[id as u8 - 1; 7]).unwrap()).0, 9.0);
    }
    let [one, other] = &mut two;
    one.charge(ids[5], 1, 20);
    assert_eq!(send(one, other), 1);
    one.weigh(ids[6], Some(1000), None);
    assert_eq!(send(one, other), 1);
    // The other passes on what it took, and nothing comes of that.
    assert_eq!(send(other, one), 2);
    assert_eq!(send(one, other), 0);
    // Only where the log is.
    let (log, last) = one.read[&1].clone();
    let end = one.ask(&log, last, 0);
    assert_eq!(
        (&end["changes"], &end["last"], &end["more"]),
        (&json!([]), &json!(last), &json!(false))
    );
}

#[test]
fn a_change_that_cant_be_read_is_left_out() {
    let mut two: [Printer; 2] = printers("unreadable");
    two[0].start(TAG);
    two[0].start(&[5; 7]);
    let good = changes_of(&two[0].ask("", 0, 9));
    let broken: Vec<Change> = [
        json!(null),
        json!({"parts": {}}),
        json!({"parts": {(good[0].id.clone()): {"from": ["x", 1], "used": {}}}}),
        json!({"parts": {(good[0].id.clone()): {"from": [printer_uuid(0), 1], "used": {(printer_uuid(0)): [-5, 1]}}}}),
    ]
    .into_iter()
    .map(|value| Change {
        value,
        ..good[0].clone()
    })
    .chain([good[1].clone()])
    .collect();
    assert_eq!(two[1].take(&broken), 1);
    meet(&mut two);
    same_on_all(&two);
}

/// A repeatable random number below `below`.
fn random(state: &mut u64, below: usize) -> usize {
    *state = state
        .wrapping_mul(6_364_136_223_846_793_005)
        .wrapping_add(1_442_695_040_888_963_407);
    (*state >> 33) as usize % below
}

/// Four printers do anything in any order, with links that come and go and restarts, and end with the same spools.
#[test]
fn whatever_happens_all_printers_end_with_the_same_spools() {
    for seed in 0..6u64 {
        let mut state = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) + 1;
        let mut four: [Printer; 4] = printers(&format!("random-{seed}"));
        // A weight set before the first sharing makes the count what was used by that weight.
        let counts = seed % 3 != 0;
        for printer in four.iter().filter(|_| counts) {
            printer.ask("", 0, 0);
        }
        let mut used = 0;
        for step in 0..120 {
            let at = random(&mut state, 4);
            let tag = [random(&mut state, 5) as u8 + 1; 7];
            // Each printer's clock is off by its own amount.
            let now = 1000 + step + 10_000 * (at as i64);
            let printer = &mut four[at];
            let loaded = printer.find(&tag).map(|spool| number_of(&spool));
            match (random(&mut state, 12), loaded) {
                (0..=4, Some(id)) => {
                    printer.charge(id, 3, now);
                    used += 3;
                }
                (0..=4, None) => drop(printer.start(&tag)),
                (5, _) if seed % 2 == 0 => drop(printer.start(&tag)),
                (6, Some(id)) => printer.weigh(id, Some(1000), Some(500 + step)),
                (7, Some(id)) if seed % 3 == 0 => printer.store.delete(id).unwrap(),
                (8, _) => printer.restart(),
                _ => {
                    let to = (at + 1 + random(&mut state, 3)) % 4;
                    let [one, other] = four.get_disjoint_mut([at, to]).unwrap();
                    send(one, other);
                }
            }
        }
        meet(&mut four);
        same_on_all(&four);
        if counts {
            // Every gram is in one count, once.
            let counted: i64 = four[0]
                .all()
                .values()
                .flat_map(|change| change["value"]["parts"].as_object().unwrap().values())
                .flat_map(|part| part["used"].as_object().unwrap().values())
                .map(|count| count[0].as_i64().unwrap())
                .sum();
            assert_eq!(counted, used * 1000, "seed {seed}");
        }
        // What the UIs show is what the counts make.
        for tag in 1..=5u8 {
            let shown: Vec<_> = four
                .iter()
                .map(|printer| printer.find(&[tag; 7]).map(|spool| weights(&spool)))
                .collect();
            assert!(shown.iter().all(|one| *one == shown[0]), "seed {seed} {shown:?}");
        }
    }
}

#[test]
fn a_shared_spool_takes_at_most_250_bytes() {
    const SPOOLS: i64 = 20_000;
    let one = Printer::new("size", 0);
    drop(one.store.spool(0));
    let mut connection = Connection::open(&one.path).unwrap();
    // Tags and last uses in no order, as they come.
    let mixed = |value: i64| (value as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
    let transaction = connection.transaction().unwrap();
    {
        let mut filament = transaction
            .prepare("INSERT INTO filament (vendor, name, material, colors) VALUES ('Acme', ?1, 'PLA', x'FF0000')")
            .unwrap();
        for name in 0..500 {
            filament.execute([format!("PLA Rapido {name}")]).unwrap();
        }
        let mut spool = transaction
            .prepare("INSERT INTO spool (filament, start, used, first, last) VALUES (?1, 1000000, ?2, ?3, ?4)")
            .unwrap();
        let mut tag = transaction
            .prepare("INSERT INTO tag (uid, spool) VALUES (?1, ?2)")
            .unwrap();
        for id in 1..=SPOOLS {
            let mix = mixed(id);
            let first = 1_800_000_000 + (mix % 100_000_000) as i64;
            spool
                .execute([1 + (mix % 500) as i64, 1 + (mix % 900_000) as i64, first, first + 5000])
                .unwrap();
            tag.execute(params![&mix.to_be_bytes()[..7], id]).unwrap();
        }
    }
    transaction.commit().unwrap();
    // Half of the spools were used on one more printer.
    let all = one.all();
    let used = all.values().map(|change| Change::parse(change).unwrap());
    let used: Vec<Change> = used
        .filter(|change| change.id.as_bytes()[0].is_multiple_of(2))
        .map(|mut change| {
            let id = change.id.clone();
            change.value["parts"][&id]["used"][printer_uuid(1)] = json!([345_678, 1_800_000_000]);
            change
        })
        .collect();
    for changes in used.chunks(200) {
        assert_eq!(one.take(changes), changes.len() as i64);
    }
    let size = "SELECT page_count * page_size FROM pragma_page_count, pragma_page_size";
    let bytes: i64 = connection.query_row(size, [], |row| row.get(0)).unwrap();
    let shared: i64 = connection
        .query_row("SELECT COUNT(*) FROM shared", [], |row| row.get(0))
        .unwrap();
    assert_eq!(shared, SPOOLS);
    println!("{} bytes a shared spool", bytes / SPOOLS);
    assert!(bytes / SPOOLS <= 250, "{} bytes a spool", bytes / SPOOLS);
}
