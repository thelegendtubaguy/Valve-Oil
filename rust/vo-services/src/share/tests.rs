use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Debug;

use rusqlite::Connection;

use super::memory::Rows as Memory;
use super::sqlite::{self, Rows as Sqlite};
use super::*;

/// UUIDs in order: `id(1) < id(2)`.
fn id(number: u32) -> String {
    format!("{number:08x}-0000-4000-8000-000000000000")
}

fn printer(number: u32) -> String {
    id(0xf000_0000 + number)
}

fn change(item: u32, order: i64, by: u32, value: Value) -> Change {
    Change {
        id: id(item),
        order,
        by: printer(by),
        deleted: false,
        value,
    }
}

/// A printer's log, and an owner whose values have `parts` that add up.
struct Side<T> {
    me: String,
    log: Log,
    table: T,
    parts: RefCell<BTreeMap<String, BTreeSet<String>>>,
}

impl<T: Table> Side<T>
where
    T::Error: Debug,
{
    fn new(me: u32, table: T) -> Side<T> {
        Side {
            me: printer(me),
            log: Log::default(),
            table,
            parts: RefCell::default(),
        }
    }

    fn take(&mut self, change: &Change) -> bool {
        let parts = &self.parts;
        self.log
            .take(&mut self.table, &self.me, change, &mut |_, arrival| {
                Ok(owner(parts, arrival))
            })
            .unwrap()
    }

    fn join(&mut self, one: u32, other: u32) {
        let parts = &self.parts;
        self.log
            .join(&mut self.table, &self.me, &id(one), &id(other), &mut |_, arrival| {
                Ok(owner(parts, arrival))
            })
            .unwrap();
    }

    fn change(&mut self, item: u32, value: Value) {
        let mut row = self.table.get(&id(item)).unwrap().unwrap_or(Item::new(&id(item), None));
        row.value = Some(value);
        self.log.change(&mut self.table, row).unwrap();
    }

    fn page(&self, log: &str, after: i64, limit: usize) -> Value {
        let ask = Ask {
            log: log.into(),
            after,
            limit: Some(limit).filter(|limit| *limit > 0),
        };
        let value = &mut |item: &Item| {
            let mut value = item.value.clone().unwrap();
            if let Some(parts) = self.parts.borrow().get(&item.id) {
                value["parts"] = json!(parts);
            }
            Ok(value)
        };
        self.log.page(&self.table, &self.me, &ask, value).unwrap()
    }

    /// Everything, as (item, order, by, value), without its place in the log.
    fn all(&self) -> Vec<Change> {
        let mut all = changes(&self.page("", 0, 0));
        all.sort_by(|one, other| one.id.cmp(&other.id));
        all
    }

    fn give_all<U: Table>(&self, to: &mut Side<U>) -> usize
    where
        U::Error: Debug,
    {
        changes(&self.page("", 0, 0))
            .iter()
            .filter(|change| to.take(change))
            .count()
    }
}

fn owner(parts: &RefCell<BTreeMap<String, BTreeSet<String>>>, arrival: &Arrival) -> bool {
    let mut parts = parts.borrow_mut();
    let mut arrived: Vec<String> = arrival.change.value["parts"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|part| part.as_str().unwrap().to_string())
        .collect();
    if arrival.stays != arrival.change.id {
        arrived.extend(parts.remove(&arrival.change.id).unwrap_or_default());
    }
    if arrived.is_empty() {
        return false;
    }
    let kept = parts.entry(arrival.stays.to_string()).or_default();
    let before = kept.len();
    kept.extend(arrived);
    kept.len() > before
}

fn changes(page: &Value) -> Vec<Change> {
    let changes = page["changes"].as_array().unwrap().iter();
    changes.map(|change| Change::parse(change).unwrap()).collect()
}

fn database() -> Connection {
    let connection = Connection::open_in_memory().unwrap();
    assert!(!sqlite::exists(&connection).unwrap());
    sqlite::create(&connection).unwrap();
    assert!(sqlite::exists(&connection).unwrap());
    connection
}

/// Run a test on both kinds of log.
macro_rules! both {
    ($run:ident) => {
        let (one, other) = (database(), database());
        $run(Side::new(1, Sqlite(&one)), Side::new(2, Sqlite(&other)));
        $run(Side::new(1, Memory::default()), Side::new(2, Memory::default()));
    };
}

#[test]
fn the_higher_order_wins_and_then_the_higher_printer() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, _: Side<T>) {
        assert!(one.take(&change(1, 5, 2, json!({"v": "a"}))));
        let state = one.table.state().unwrap();
        // The same again, a lower order, and the same order from a lower printer.
        assert!(!one.take(&change(1, 5, 2, json!({"v": "a"}))));
        assert!(!one.take(&change(1, 4, 9, json!({"v": "b"}))));
        assert!(!one.take(&change(1, 5, 1, json!({"v": "b"}))));
        assert_eq!(one.table.state().unwrap(), state);
        assert!(one.take(&change(1, 5, 3, json!({"v": "c"}))));
        assert_eq!(one.all()[0].value, json!({"v": "c"}));
        // A change made here comes after everything seen.
        one.change(1, json!({"v": "d"}));
        let kept = &one.all()[0];
        assert!(kept.order > 5 && kept.by == one.me && kept.value == json!({"v": "d"}));
        let before = kept.order;
        one.change(2, json!({}));
        assert_eq!(one.all()[1].order, before + 1);
        // A deletion is a change like any other, and is kept.
        let deleted = Change {
            deleted: true,
            ..change(1, before + 9, 2, json!({}))
        };
        assert!(one.take(&deleted));
        assert!(!one.take(&change(1, before + 8, 3, json!({"v": "late"}))));
        assert!(one.all()[0].deleted);
    }
    both!(run);
}

#[test]
fn pages_go_on_from_the_last_number_and_have_what_moved_meanwhile() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, mut two: Side<T>) {
        for item in 1..=5 {
            one.change(item, json!({"v": item}));
        }
        let page = one.page("", 0, 2);
        assert_eq!((page["last"].as_i64(), page["more"].as_bool()), (Some(2), Some(true)));
        changes(&page).iter().for_each(|change| assert!(two.take(change)));
        // The first item moves to the end, and the fourth too.
        one.change(1, json!({"v": "again"}));
        one.change(4, json!({"v": "again"}));
        let log = page["log"].as_str().unwrap();
        let page = one.page(log, 2, 2);
        assert_eq!(page["from"], 2);
        let items: Vec<String> = changes(&page).into_iter().map(|change| change.id).collect();
        assert_eq!(items, [id(3), id(5)]);
        changes(&page).iter().for_each(|change| assert!(two.take(change)));
        let page = one.page(log, page["last"].as_i64().unwrap(), 2);
        assert_eq!(page["more"], false);
        changes(&page).iter().for_each(|change| assert!(two.take(change)));
        assert_eq!(one.all(), two.all());
        // Nothing new, and what the other printer passes back stores nothing.
        let last = page["last"].as_i64().unwrap();
        assert!(changes(&one.page(log, last, 0)).is_empty());
        assert_eq!(two.give_all(&mut one), 0);
        // Another log, or a number past the end, starts over.
        assert_eq!(changes(&one.page(&id(9), last, 0)).len(), 5);
        assert_eq!(changes(&one.page(log, last + 1, 0)).len(), 5);
        assert_eq!(one.page(log, last + 1, 0)["from"], 0);
    }
    both!(run);
}

#[test]
fn asking_only_where_the_log_is_says_whether_it_went_on_or_started_over() {
    let mut one = Side::new(1, Memory::default());
    one.change(1, json!({}));
    one.change(2, json!({}));
    let log = one.table.state().unwrap().log;
    let place = |log: &str, after: i64| {
        let ask = Ask {
            log: log.into(),
            after,
            limit: Some(0),
        };
        let page = one
            .log
            .page(&one.table, &one.me, &ask, &mut |_| unreachable!())
            .unwrap();
        assert!(changes(&page).is_empty());
        (
            page["from"].as_i64().unwrap(),
            page["last"].as_i64().unwrap(),
            page["more"] == true,
        )
    };
    assert_eq!(place(&log, 1), (1, 2, true));
    assert_eq!(place(&log, 2), (2, 2, false));
    assert_eq!(place(&log, 3), (0, 2, true));
    assert_eq!(place(&id(9), 2), (0, 2, true));
}

#[test]
fn an_item_deleted_while_not_shared_comes_back_from_a_printer_that_has_it() {
    let mut one = Side::new(1, Memory::default());
    let mut two = Side::new(2, Memory::default());
    let mut three = Side::new(3, Memory::default());
    one.change(1, json!({"v": 1}));
    one.give_all(&mut two);
    let item = one.table.get(&id(1)).unwrap().unwrap();
    one.log.delete_unshared(&mut one.table, item).unwrap();
    assert!(one.all()[0].deleted);
    assert_eq!(one.give_all(&mut two), 0);
    one.give_all(&mut three);
    two.give_all(&mut one);
    two.give_all(&mut three);
    assert_eq!(one.all(), two.all());
    assert_eq!(three.all(), two.all());
    assert!(!two.all()[0].deleted);
}

#[test]
fn the_group_says_what_is_shared() {
    let group = json!({"id": printer(1), "name": "Max 4", "printers": [{"id": printer(2), "name": "Plus 5"}]});
    let named = Group::parse(&group);
    assert_eq!((named.me.as_str(), named.names.len()), (printer(1).as_str(), 2));
    assert!(named.shares("filaments"));
    let mut some = group.clone();
    some["since"] = json!({"spools": id(1)});
    assert!(!Group::parse(&some).shares("filaments") && Group::parse(&some).shares("spools"));
    assert!(!Group::parse(&Value::Null).shares("filaments"));
}

#[test]
fn a_page_has_a_limit_in_bytes_and_at_least_one_change() {
    let mut one = Side::new(1, Memory::default());
    for item in 1..=3 {
        one.change(item, json!({"v": "x".repeat(200_000)}));
    }
    one.change(4, json!({"v": "x".repeat(300_000)}));
    let (mut after, mut pages) = (0, 0);
    loop {
        let page = one.page(&one.table.state().unwrap().log, after, 0);
        assert_eq!(changes(&page).len(), 1);
        after = page["last"].as_i64().unwrap();
        pages += 1;
        if page["more"] == false {
            break;
        }
    }
    assert_eq!(pages, 4);
}

#[test]
fn an_earlier_copy_put_back_is_noticed_also_after_more_changes() {
    for restarted in [false, true] {
        let mut one = Side::new(1, Memory::default());
        let mut two = Side::new(2, Memory::default());
        one.change(1, json!({"v": 1}));
        let copy = one.table.clone();
        one.change(1, json!({"v": 2}));
        one.change(2, json!({"v": 2}));
        one.give_all(&mut two);
        let page = one.page("", 0, 0);
        let (log, last) = (page["log"].as_str().unwrap(), page["last"].as_i64().unwrap());
        one.table = copy;
        if restarted {
            one.log = Log::default();
        }
        // Past the end at first, and then as far as before with other changes.
        assert_eq!(one.page(log, last, 0)["from"], 0);
        for item in 3..=6 {
            one.change(item, json!({"v": item}));
        }
        let page = one.page(log, last, 0);
        assert_eq!(page["from"], 0, "restarted {restarted}");
        assert_ne!(page["log"], log);
        // No change made now has the order of one the other printer has from before.
        assert!(one.all()[1..]
            .iter()
            .all(|new| two.all().iter().all(|old| new.order != old.order)));
        changes(&page).iter().for_each(|change| {
            two.take(change);
        });
        two.give_all(&mut one);
        assert_eq!(one.all(), two.all());
        assert_eq!(one.all().len(), 6);
        assert_eq!(one.all()[0].value, json!({"v": 2}));
    }
}

#[test]
fn a_restart_goes_on_where_another_printer_was() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, _: Side<T>) {
        one.change(1, json!({}));
        one.change(2, json!({}));
        let page = one.page("", 0, 0);
        one.log = Log::default();
        one.change(3, json!({}));
        let page = one.page(page["log"].as_str().unwrap(), page["last"].as_i64().unwrap(), 0);
        assert_eq!(changes(&page).len(), 1);
        assert_eq!(changes(&page)[0].id, id(3));
    }
    both!(run);
}

#[test]
fn joins_are_for_good_and_followed() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, mut two: Side<T>) {
        for item in 1..=4 {
            one.change(item, json!({"v": item}));
        }
        one.give_all(&mut two);
        // The same pair apart, in either order.
        one.join(4, 3);
        two.join(3, 4);
        assert_eq!(root(&one.table, &id(4)).unwrap(), id(3));
        assert_eq!(root(&two.table, &id(4)).unwrap(), id(3));
        // A chain.
        one.join(4, 2);
        assert_eq!(root(&one.table, &id(4)).unwrap(), id(2));
        // A later change of the item that gave way, by a printer that didn't know, doesn't take it back.
        assert!(!one.take(&change(4, MAX_ORDER, 3, json!({"v": "late"}))));
        assert!(!one.take(&Change {
            deleted: true,
            ..change(4, MAX_ORDER, 3, json!({}))
        }));
        one.give_all(&mut two);
        two.give_all(&mut one);
        assert_eq!(one.all(), two.all());
        assert_eq!(root(&two.table, &id(4)).unwrap(), id(2));
        // Joining again changes nothing.
        let state = one.table.state().unwrap();
        one.join(3, 4);
        assert_eq!(one.table.state().unwrap(), state);
    }
    both!(run);
}

#[test]
fn an_item_joined_to_two_others_apart_makes_them_one() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, mut two: Side<T>) {
        for item in 1..=3 {
            one.change(item, json!({"v": item}));
        }
        one.give_all(&mut two);
        one.join(3, 2);
        two.join(3, 1);
        for _ in 0..3 {
            one.give_all(&mut two);
            two.give_all(&mut one);
        }
        assert_eq!(one.all(), two.all());
        for item in 2..=3 {
            assert_eq!(root(&one.table, &id(item)).unwrap(), id(1));
        }
    }
    both!(run);
}

#[test]
fn a_join_can_come_before_its_items() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, _: Side<T>) {
        assert!(one.take(&change(7, 9, 2, json!({"joined": id(6)}))));
        assert_eq!(root(&one.table, &id(7)).unwrap(), id(6));
        // The parts of the item that gave way go to the one that stays.
        assert!(!one.take(&change(7, 3, 2, json!({"v": 7}))));
        assert!(one.take(&change(7, 3, 2, json!({"v": 7, "parts": ["old"]}))));
        assert!(one.take(&change(6, 4, 2, json!({"v": 6, "parts": ["new"]}))));
        let stays = &one.all()[0];
        assert_eq!(stays.value, json!({"v": 6, "parts": ["new", "old"]}));
    }
    both!(run);
}

#[test]
fn parts_that_add_up_are_passed_on_whatever_the_order() {
    fn run<T: Table<Error: Debug>>(mut one: Side<T>, _: Side<T>) {
        one.take(&change(1, 9, 2, json!({"v": 1, "parts": ["a"]})));
        one.change(2, json!({}));
        let page = one.page("", 0, 0);
        // An older change with a part this printer lacks.
        assert!(one.take(&change(1, 3, 3, json!({"v": 0, "parts": ["b"]}))));
        let next = one.page(page["log"].as_str().unwrap(), page["last"].as_i64().unwrap(), 0);
        assert_eq!(changes(&next), [change(1, 9, 2, json!({"v": 1, "parts": ["a", "b"]}))]);
        assert!(!one.take(&change(1, 3, 3, json!({"v": 0, "parts": ["b"]}))));
    }
    both!(run);
}

#[test]
fn a_log_in_a_file_comes_back_as_saved() {
    let mut one = Side::new(1, Memory::default());
    one.change(1, json!({"v": 1}));
    one.take(&change(2, 7, 2, json!({"v": 2})));
    one.join(1, 2);
    let saved = serde_json::from_str(&one.table.saved().to_string()).unwrap();
    assert_eq!(Memory::parse(&saved), one.table);
    assert!(Memory::parse(&Value::Null).items.is_empty());
}

#[test]
fn a_change_that_cant_be_right_is_left_out() {
    let good = json!({"id": id(5), "order": 1, "by": printer(1), "deleted": false, "value": {}});
    assert!(Change::parse(&good).is_some());
    let with = |name: &str, value: Value| {
        let mut change = good.clone();
        change[name] = value;
        Change::parse(&change)
    };
    assert!(with("id", json!("shipped:QFB01")).is_some());
    assert!(with("value", json!({"joined": id(4)})).is_some());
    for (name, value) in [
        ("id", json!("")),
        ("order", json!(-1)),
        ("order", json!(MAX_ORDER + 1)),
        ("by", json!("someone")),
        ("deleted", json!(1)),
        // A join to itself or to a higher ID could go in a circle.
        ("value", json!({"joined": id(5)})),
        ("value", json!({"joined": id(6)})),
    ] {
        assert!(with(name, value.clone()).is_none(), "{name} {value}");
    }
}

#[test]
fn uuids_are_random_and_have_one_form() {
    let made = uuid();
    assert_ne!(made, uuid());
    assert_eq!(uuid_text(&uuid_bytes(&made).unwrap()), made);
    assert!(made.as_bytes()[14] == b'4' && b"89ab".contains(&made.as_bytes()[19]));
    for other in [
        "",
        "shipped:QFB01",
        &made.to_uppercase(),
        &made.replace('-', ""),
        &made[1..],
    ] {
        assert!(uuid_bytes(other).is_none(), "{other}");
    }
}

#[test]
fn a_shared_item_takes_little_room() {
    let connection = database();
    let mut side = Side::new(1, Sqlite(&connection));
    let transaction = connection.unchecked_transaction().unwrap();
    for number in 0..20_000 {
        let item = Item {
            local: Some(number.to_string()),
            ..Item::new(&uuid(), None)
        };
        side.log.change(&mut side.table, item).unwrap();
    }
    transaction.commit().unwrap();
    let pages: i64 = connection.query_row("PRAGMA page_count", [], |row| row.get(0)).unwrap();
    let size: i64 = connection.query_row("PRAGMA page_size", [], |row| row.get(0)).unwrap();
    assert!(pages * size / 20_000 < 105, "{}", pages * size / 20_000);
}
