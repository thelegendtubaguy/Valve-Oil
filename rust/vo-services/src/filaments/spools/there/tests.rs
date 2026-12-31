use std::sync::{Arc, Mutex};
use std::time::Instant;

use super::super::store::{Action, Page, SlotRequest, Store, Use};
use super::*;
use crate::filaments::library::tests::temp;

fn printer_uuid(number: usize) -> String {
    format!("{number:08x}-0000-4000-8000-000000000000")
}

/// This printer, 0, in a group with those numbered up to `size`.
fn group_of(size: usize) -> Group {
    let mut group = Group::default();
    group.me = printer_uuid(0);
    group.names = (0..size)
        .map(|number| (printer_uuid(number), format!("Printer {number}")))
        .collect();
    group
}

struct NoFilaments;

impl Filaments for NoFilaments {
    fn shared_id(&self, library: &str) -> Option<String> {
        Some(format!("shipped:{library}"))
    }

    fn library_id(&self, shared: &str) -> Option<String> {
        shared.strip_prefix("shipped:").map(str::to_string)
    }
}

struct Printer {
    store: Store,
    group: Arc<Mutex<Group>>,
}

fn printer(test: &str, number: usize, size: usize) -> Printer {
    let mut own = group_of(size);
    own.me = printer_uuid(number);
    let group = Arc::new(Mutex::new(own));
    let of = Arc::clone(&group);
    let path = temp(&format!("{test}-{number}")).join("spools.db");
    Printer {
        store: Store::in_group(path, move || of.lock().unwrap().clone()),
        group,
    }
}

fn filament(name: &str) -> Filament {
    Filament {
        library: Some("QFL20".into()),
        vendor: Some("Polymaker".into()),
        name: Some(name.into()),
        material: Some("PLA".into()),
        colors: vec![1, 2, 3],
        ..Filament::default()
    }
}

impl Printer {
    fn start(&self, slot: i64, tag: Option<u8>, name: &str) -> i64 {
        let request = SlotRequest {
            slot,
            action: Action::New,
            spool: None,
            tag: tag.map(|tag| vec![tag; 7]),
            filament: Some(filament(name)),
        };
        self.store.slot(&request).unwrap().unwrap()["id"].as_i64().unwrap()
    }

    fn tell(&self, slots: &[(i64, i64)], now: i64) -> Value {
        let slots = slots.iter().copied().collect();
        self.store
            .slots_changes(&Ask::default(), Some(&slots), now, &NoFilaments)
            .unwrap()
    }

    fn take(&self, page: &Value) -> i64 {
        let changes = page["changes"].as_array().unwrap();
        let changes: Vec<Change> = changes.iter().map(|change| Change::parse(change).unwrap()).collect();
        self.store.slots_take(&changes, &NoFilaments).unwrap()["taken"]
            .as_i64()
            .unwrap()
    }

    fn page(&self, search: &str, limit: usize, before: Option<(i64, i64)>) -> (Vec<Value>, Option<(i64, i64)>) {
        let page = Page {
            limit,
            before,
            search: search.into(),
            material: None,
            there: true,
        };
        self.store.page(&page).unwrap()
    }

    /// Each spool's name and where it is.
    fn shown(&self) -> Vec<(String, Value)> {
        let (spools, _) = self.page("", 50, None);
        spools
            .iter()
            .map(|spool| {
                (
                    spool["filament"]["name"].as_str().unwrap().into(),
                    spool["loaded_on"].clone(),
                )
            })
            .collect()
    }
}

fn at(number: usize, slot: i64) -> Value {
    json!({"id": printer_uuid(number), "name": format!("Printer {number}"), "slot": slot})
}

#[test]
fn a_spool_without_tag_or_weight_shows_while_it_is_in_the_other_printers_slot() {
    let (here, there) = (printer("there-loose", 0, 2), printer("there-loose", 1, 2));
    let spool = there.start(0, None, "Loaded");
    assert_eq!(here.take(&there.tell(&[(0, spool)], 100)), 1);
    assert_eq!(here.shown(), [("Loaded".to_string(), at(1, 0))]);
    let (spools, _) = here.page("polymaker", 50, None);
    assert_eq!(spools.len(), 1);
    assert!(spools[0]["id"].as_i64().unwrap() < 0);
    assert_eq!(spools[0]["filament"]["external_id"], json!("QFL20"));
    // A list that doesn't ask, as to choose a slot's spool from, has none of it.
    let mine = Page {
        limit: 9,
        before: None,
        search: String::new(),
        material: None,
        there: false,
    };
    assert!(here.store.page(&mine).unwrap().0.is_empty());
    assert!(here.store.materials(false).unwrap().is_empty());
    assert_eq!(here.store.materials(true).unwrap(), ["PLA"]);
    // Taken out, nothing of it is left here.
    here.take(&there.tell(&[], 200));
    assert!(here.shown().is_empty());
    assert!(here.store.materials(true).unwrap().is_empty());
}

#[test]
fn use_sends_nothing_and_a_changed_slot_keeps_when_the_others_got_theirs() {
    let there = printer("there-quiet", 1, 2);
    let (one, two) = (there.start(0, None, "One"), there.start(1, None, "Two"));
    let first = there.tell(&[(0, one)], 100);
    there.store.charge(one, Use::Weight(5000), 150).unwrap();
    assert_eq!(there.tell(&[(0, one)], 200), first);
    let slots = there.tell(&[(0, one), (1, two)], 300)["changes"][0]["value"]["slots"].clone();
    assert_eq!((&slots["0"]["since"], &slots["1"]["since"]), (&json!(100), &json!(300)));
    // A file that is just being written says nothing about the slots.
    let page = there
        .store
        .slots_changes(&Ask::default(), None, 400, &NoFilaments)
        .unwrap();
    assert_eq!(page["changes"][0]["value"]["slots"], slots);
}

#[test]
fn a_spool_all_printers_have_is_listed_once_with_where_it_is() {
    let (here, there) = (printer("there-tagged", 0, 2), printer("there-tagged", 1, 2));
    let spool = there.start(3, Some(7), "Tagged");
    let slots = there.tell(&[(3, spool)], 100);
    // Its slot arrives before the spool does.
    here.take(&slots);
    assert!(here.shown().is_empty());
    let spools = there.store.changes(&Ask::default(), &NoFilaments).unwrap();
    let spools: Vec<Change> = spools["changes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| Change::parse(c).unwrap())
        .collect();
    here.store.take(&spools, &NoFilaments).unwrap();
    assert_eq!(here.shown(), [("Tagged".to_string(), at(1, 3))]);
}

#[test]
fn a_printer_that_leaves_takes_its_slots_along_and_brings_them_back() {
    let (here, there) = (printer("there-group", 0, 2), printer("there-group", 1, 2));
    let spool = there.start(0, None, "Loaded");
    here.take(&there.tell(&[(0, spool)], 100));
    *here.group.lock().unwrap() = group_of(1);
    assert!(here.shown().is_empty());
    // It came back, and the next call from vo-peers finds what the log still has.
    *here.group.lock().unwrap() = group_of(2);
    here.tell(&[], 200);
    assert_eq!(here.shown(), [("Loaded".to_string(), at(1, 0))]);
    // Heard of before the list of printers has it.
    let late = printer("there-group", 2, 3);
    let spool = late.start(1, None, "Late");
    let page = late.tell(&[(1, spool)], 300);
    here.take(&page);
    assert_eq!(here.shown().len(), 1);
    *here.group.lock().unwrap() = group_of(3);
    here.tell(&[], 400);
    assert_eq!(here.shown()[0], ("Late".to_string(), at(2, 1)));
}

#[test]
fn slots_that_cant_be_read_are_left_out() {
    let here = printer("there-odd", 0, 3);
    let change = |number: usize, value: Value| json!({"id": printer_uuid(number), "order": 5, "by": printer_uuid(number), "deleted": false, "value": value});
    let page = json!({"changes": [
        change(1, json!({"slots": 3})),
        change(1, json!({"slots": {"0": {"spool": "x"}, "99": {"filament": {"name": "Far"}}, "1": 4, "2": {"filament": {}},
                                   "3": {"filament": {"name": 5}}, "4": {"filament": {"name": "Good"}, "since": "x"}}})),
    ]});
    assert_eq!(here.take(&page), 1);
    assert_eq!(here.shown(), [("Good".to_string(), at(1, 4))]);
}

/// 5000 printers with 4 slots each, two of them with a spool all printers have.
#[test]
fn thousands_of_printers_cost_little_to_keep_and_nothing_more_to_show() {
    const PRINTERS: usize = 5000;
    let here = printer("there-many", 0, PRINTERS);
    let change = |number: usize, since: usize| {
        let slots = json!({
            "0": {"filament": {"name": format!("Color {}", number % 300), "vendor": "Acme", "material": "PLA", "colors": ["102030"]}, "since": since},
            "1": {"filament": {"name": format!("Tough {}", number % 200), "vendor": "Acme", "material": "PETG", "colors": ["405060"]}, "since": since + 1},
            "2": {"spool": printer_uuid(100_000 + number), "since": since},
            "3": {"spool": printer_uuid(200_000 + number), "since": since}});
        Change {
            id: printer_uuid(number),
            order: since as i64,
            by: printer_uuid(number),
            deleted: false,
            value: json!({"slots": slots}),
        }
    };
    let changes: Vec<Change> = (1..PRINTERS).map(|number| change(number, 1000 + number)).collect();
    let timed = |what: &str, work: &mut dyn FnMut()| {
        let begun = Instant::now();
        work();
        let took = begun.elapsed().as_secs_f64() * 1000.0;
        println!("{what}: {took:.1} ms");
    };
    timed("the first 200 of the group", &mut || {
        drop(here.store.slots_take(&changes[..200], &NoFilaments).unwrap())
    });
    timed("the other 4799", &mut || {
        for page in changes[200..].chunks(200) {
            here.store.slots_take(page, &NoFilaments).unwrap();
        }
    });
    timed("one change", &mut || {
        drop(here.store.slots_take(&[change(7, 9000)], &NoFilaments).unwrap())
    });
    let mut told = Value::Null;
    timed("asked for everything, the first 200", &mut || told = here.tell(&[], 1));
    let mut ask = Ask {
        log: told["log"].as_str().unwrap().into(),
        after: 0,
        limit: Some(0),
    };
    let end = here.store.slots_changes(&ask, None, 2, &NoFilaments).unwrap();
    ask.after = end["last"].as_i64().unwrap();
    ask.limit = None;
    timed("asked for changes, none", &mut || {
        let answer = here
            .store
            .slots_changes(&ask, Some(&BTreeMap::new()), 2, &NoFilaments)
            .unwrap();
        assert_eq!(answer["changes"], json!([]));
    });
    timed("a page", &mut || assert_eq!(here.page("", 50, None).0.len(), 50));
    timed("the same page again", &mut || {
        assert_eq!(here.page("", 50, None).0.len(), 50)
    });
    timed("a search", &mut || {
        assert_eq!(here.page("tough 17", 50, None).0.len(), 50)
    });
    // Every one is there once, newest first, however the pages are cut.
    let (mut before, mut all) = (None, Vec::new());
    loop {
        let (spools, next) = here.page("", 200, before);
        all.extend(spools.iter().map(|spool| spool["id"].as_i64().unwrap()));
        before = next;
        if next.is_none() {
            break;
        }
    }
    assert_eq!(all.len(), 2 * (PRINTERS - 1));
    assert_eq!(all.iter().collect::<HashSet<_>>().len(), all.len());
    let bytes: i64 = rusqlite::Connection::open(here.store.path())
        .unwrap()
        .query_row(
            "SELECT page_count * page_size FROM pragma_page_count, pragma_page_size",
            [],
            |row| row.get(0),
        )
        .unwrap();
    println!("{} bytes a printer", bytes / PRINTERS as i64);
    assert!(
        bytes / (PRINTERS as i64) < 1500,
        "{} bytes a printer",
        bytes / PRINTERS as i64
    );
}
