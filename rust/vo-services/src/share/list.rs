//! A small list of items that is kept somewhere else, notification services in their file and temperature presets in
//! Moonraker's database, shared through a log in a file of its own ([`memory`](super::memory)).
//!
//! The log holds every item the printers share. The list holds those this printer can have, and an earlier release or
//! Fluidd may change it without the log knowing. So [`List::noticed`] compares it with what it last held, takes the
//! differences as this printer's changes, and [`List::settled`] works out what it should hold. An item that isn't in
//! the list for any other reason, such as one that looks like another until the operator answers, is no deletion.
//!
//! The owner saves a `List` before it replaces the list and again after, so a stop in between neither repeats nor
//! loses a change.
//!
//! A list can also be an earlier copy that was put back, or be lost. What it differs in then isn't what the operator
//! did, and would delete or undo others' changes on every printer. So each list has a mark beside it, another one after
//! every change, and one with a mark that isn't known here ([`List::earlier`]) only gives items nobody has.

use std::collections::BTreeMap;
use std::convert::Infallible;
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::{jobs, paths};
use vo_moonraker::http::moonraker;

use super::memory::Rows;
use super::{outdated, question, root, uuid, Arrival, Ask, Change, Item, Log, Refused, Table, Verdict, GROUP};
use crate::addons;

/// The items the operator said are two although they look the same, in the value printers send.
const APART: &str = "apart";

/// An item of the list, by its UUID.
#[derive(Clone, Debug, PartialEq)]
pub struct Entry {
    pub id: String,
    pub value: Value,
}

/// What the owner says of its items.
pub struct Rules<'a> {
    /// Whether two look like the same one to the operator.
    pub alike: &'a dyn Fn(&Value, &Value) -> bool,
    /// Whether this printer can have it.
    pub fits: &'a dyn Fn(&Value) -> bool,
    /// The most the list holds.
    pub most: usize,
}

/// An item from another printer that looks like one in the list.
#[derive(Clone, Debug, PartialEq)]
pub struct Question {
    /// Its own ([`question`]), for the two as they are here.
    pub id: String,
    pub mine: Entry,
    pub theirs: Entry,
    /// The printer that changed it last.
    pub printer: String,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Settled {
    /// What the list should hold, each with its place in the list as it is.
    pub list: Vec<(Option<usize>, Entry)>,
    pub questions: Vec<Question>,
    /// Items there is no room for.
    pub over: Vec<Entry>,
    /// How many items of the list this adds, changes, or takes off.
    pub changes: usize,
}

type Held = BTreeMap<String, Value>;

#[derive(Clone, Debug, Default, PartialEq)]
pub struct List {
    rows: Rows,
    /// What the list held when it was last compared.
    held: Held,
    /// What it may hold instead, as it was being replaced or a page may write back what it had.
    maybe: Option<Held>,
    /// What the kind was last shared under ([`since`]).
    since: String,
    /// What the owner keeps with it.
    pub own: Map<String, Value>,
}

fn done<T>(result: Result<T, Infallible>) -> T {
    match result {
        Ok(value) => value,
        Err(never) => match never {},
    }
}

fn held(list: &[Entry]) -> Held {
    list.iter()
        .map(|entry| (entry.id.clone(), entry.value.clone()))
        .collect()
}

/// The owner's value and the items it isn't, from the value printers send.
fn parted(value: &Value) -> (Value, Vec<String>) {
    let mut value = value.clone();
    let apart = value.as_object_mut().and_then(|fields| fields.shift_remove(APART));
    let apart = apart.iter().filter_map(Value::as_array).flatten();
    (value, apart.filter_map(Value::as_str).map(str::to_string).collect())
}

fn with_apart(value: &Value, apart: &[String]) -> Value {
    let mut value = value.clone();
    if !apart.is_empty() {
        value[APART] = json!(apart);
    }
    value
}

/// The UUID vo-peers gave this turn of sharing `kind`, which changes when the switch is turned on again and when the
/// printer is paired again.
pub fn since(kind: &str) -> String {
    let group = jobs::read_json(&paths::host(GROUP), 1024 * 1024).unwrap_or_default();
    group["since"][kind].as_str().unwrap_or("").to_string()
}

/// Whether changes from other printers can be taken over now: Moonraker answers, and no print runs or is paused.
pub fn idle() -> bool {
    let state = moonraker().get_json(addons::MOONRAKER_PRINT_STATS, Duration::from_secs(2));
    state.is_ok_and(|answer| {
        let status = &answer["result"]["status"];
        status["print_stats"]["state"].is_string() && !addons::busy_state(status)
    })
}

/// A question as both UIs read it, with both items as `shown` gives them.
pub fn asked(question: &Question, shown: &dyn Fn(&Entry) -> Value) -> Value {
    json!({"id": question.id, "mine": shown(&question.mine), "theirs": shown(&question.theirs),
           "same": question.mine.value == question.theirs.value, "printer": question.printer})
}

impl List {
    /// The list's side as saved, or a new one when it can't be read.
    pub fn parse(saved: &Value) -> List {
        let held = |name: &str| -> Option<Held> {
            let items = saved[name].as_object()?;
            Some(items.iter().map(|(id, value)| (id.clone(), value.clone())).collect())
        };
        List {
            rows: Rows::parse(&saved["log"]),
            held: held("held").unwrap_or_default(),
            maybe: held("maybe"),
            since: saved["since"].as_str().unwrap_or("").to_string(),
            own: saved["own"].as_object().cloned().unwrap_or_default(),
        }
    }

    pub fn saved(&self) -> Value {
        let map = |held: &Held| -> Value { held.clone().into_iter().collect::<Map<_, _>>().into() };
        json!({"log": self.rows.saved(), "held": map(&self.held), "maybe": self.maybe.as_ref().map(map),
               "since": self.since, "own": self.own})
    }

    /// Whether a list with this mark is an earlier copy, a new one, or one a release without marks wrote.
    pub fn earlier(&self, mark: Option<&str>) -> bool {
        let known = ["mark", "last_mark"].map(|name| self.own.get(name).and_then(Value::as_str));
        known[0].is_some() && !known.contains(&mark)
    }

    /// Give the list another mark. The one it has now stays known until [`List::marked`].
    pub fn mark(&mut self, now: Option<&str>) {
        self.own.insert("last_mark".into(), json!(now));
        self.own.insert("mark".into(), json!(uuid()));
    }

    /// The mark to put beside the list, when that isn't the one there.
    pub fn to_mark(&self, now: Option<&str>) -> Option<String> {
        let mark = self.own.get("mark").and_then(Value::as_str);
        mark.filter(|mark| Some(*mark) != now).map(str::to_string)
    }

    /// The list has its mark.
    pub fn marked(&mut self) {
        if let Some(mark) = self.own.get("mark").cloned() {
            self.own.insert("last_mark".into(), mark);
        }
    }

    /// The items the list last held, by their IDs.
    pub fn last(&self) -> Vec<Entry> {
        let entry = |(id, value): (&String, &Value)| Entry {
            id: id.clone(),
            value: value.clone(),
        };
        self.held.iter().map(entry).collect()
    }

    /// The item an ID is now, with its value and the items it isn't; None without one or when it was deleted.
    fn item(&self, id: &str) -> Option<(Item, Value, Vec<String>)> {
        let item = done(self.rows.get(&done(root(&self.rows, id))))?;
        let (value, apart) = parted(item.value.as_ref().filter(|_| !item.deleted)?);
        // One of them may have become another item since.
        let apart = apart.iter().map(|id| done(root(&self.rows, id))).collect();
        Some((item, value, apart))
    }

    fn change(&mut self, log: &Log, id: &str, value: Option<Value>) {
        let mut item = Item::new(id, value);
        item.deleted = item.value.is_none();
        done(log.change(&mut self.rows, item));
    }

    /// Take the list's differences from what it held as this printer's changes. When the kind is shared anew an item
    /// that is gone is no deletion, and in a list put back from an earlier copy only an item nobody knows is new.
    pub fn noticed(
        &mut self,
        log: &Log,
        me: &str,
        list: &[Entry],
        alike: &dyn Fn(&Value, &Value) -> bool,
        since: &str,
        put_back: bool,
    ) {
        let anew = self.since != since;
        let now = held(list);
        let as_before = |list: &List, id: &str| {
            let now = now.get(id);
            now == list.held.get(id) || list.maybe.as_ref().is_some_and(|maybe| now == maybe.get(id))
        };
        for (at, entry) in list.iter().enumerate() {
            let id = done(root(&self.rows, &entry.id));
            if done(self.rows.get(&id)).is_none() {
                // Two that were here together are two.
                let others = list[..at].iter().filter(|other| alike(&other.value, &entry.value));
                let apart: Vec<String> = others.map(|other| other.id.clone()).collect();
                // In the lowest order, as when the log was lost and another printer has the item with later changes.
                let first = Change {
                    id,
                    order: 0,
                    by: me.to_string(),
                    deleted: false,
                    value: with_apart(&entry.value, &apart),
                };
                self.take(log, me, &[first]);
            } else if !put_back && !as_before(self, &entry.id) {
                let known = self.item(&id);
                if known.as_ref().is_none_or(|(_, value, _)| *value != entry.value) {
                    let apart = known.map(|(_, _, apart)| apart).unwrap_or_default();
                    self.change(log, &id, Some(with_apart(&entry.value, &apart)));
                }
            }
        }
        if !anew && !put_back {
            let gone: Vec<String> = self.held.keys().filter(|id| !now.contains_key(*id)).cloned().collect();
            for id in gone {
                let stays = done(root(&self.rows, &id));
                if !as_before(self, &id) && !now.contains_key(&stays) && self.item(&stays).is_some() {
                    self.change(log, &stays, None);
                }
            }
        }
        self.held = now;
        self.maybe = None;
        self.since = since.to_string();
    }

    /// What the list should hold after the others' changes.
    pub fn settled(&self, me: &str, list: &[Entry], rules: &Rules) -> Settled {
        let mut settled = Settled::default();
        let mut apart: Vec<Vec<String>> = Vec::new();
        for (at, entry) in list.iter().enumerate() {
            let known = self.item(&entry.id);
            let kept = known.filter(|(item, value, _)| {
                // Two of the list that are one now.
                !settled.list.iter().any(|(_, kept)| kept.id == item.id)
                    && (*value == entry.value || (rules.fits)(value))
            });
            let Some((item, value, not)) = kept else {
                settled.changes += 1;
                continue;
            };
            let new = Entry { id: item.id, value };
            settled.changes += usize::from(new != *entry);
            settled.list.push((Some(at), new));
            apart.push(not);
        }
        let mut arriving = Vec::new();
        for item in &self.rows.items {
            let Some((item, value, not)) = self.item(&item.id).filter(|(now, ..)| now.id == item.id) else {
                continue;
            };
            if settled.list.iter().any(|(_, kept)| kept.id == item.id) || !(rules.fits)(&value) {
                continue;
            }
            let theirs = Entry {
                id: item.id.clone(),
                value,
            };
            let mine = settled.list.iter().zip(&apart).find(|((_, mine), mine_not)| {
                (rules.alike)(&mine.value, &theirs.value) && !not.contains(&mine.id) && !mine_not.contains(&theirs.id)
            });
            match mine {
                Some(((_, mine), _)) => settled.questions.push(Question {
                    id: question(&item, self.item(&mine.id).map(|(mine, ..)| mine).as_ref(), me),
                    mine: mine.clone(),
                    theirs,
                    printer: item.by(me).to_string(),
                }),
                None => {
                    arriving.push(theirs.clone());
                    settled.list.push((None, theirs));
                    apart.push(not);
                }
            }
        }
        if !arriving.is_empty() && settled.list.len() > rules.most {
            // Each printer keeps its own.
            settled.list.retain(|(at, _)| at.is_some());
            settled.questions.retain(|question| !arriving.contains(&question.mine));
            settled.over = arriving;
        } else {
            settled.changes += arriving.len();
        }
        settled
    }

    /// Before the list is replaced: it holds what it did or `next`.
    pub fn replacing(&mut self, next: &[Entry]) {
        self.maybe = Some(held(next));
    }

    /// After it was.
    pub fn replaced(&mut self, next: &[Entry]) {
        self.held = held(next);
        self.maybe = None;
    }

    /// Take `earlier` for no change either, as a page that still had it wrote it back.
    pub fn written_back(&mut self, earlier: &[Entry]) {
        self.maybe = Some(held(earlier));
    }

    /// Take changes from another printer, and answer how many were new.
    pub fn take(&mut self, log: &Log, me: &str, changes: &[Change]) -> usize {
        let owner = &mut |_: &mut Item, _: &Arrival| Ok(false);
        let new = changes
            .iter()
            .filter(|change| done(log.take(&mut self.rows, me, change, owner)));
        new.count()
    }

    pub fn page(&self, log: &Log, me: &str, ask: &Ask) -> Value {
        let value = &mut |item: &Item| Ok(item.value.clone().unwrap_or_default());
        done(log.page(&self.rows, me, ask, value))
    }

    /// Where this printer's log is, as `POST changes` answers it.
    pub fn place(&self) -> (String, i64) {
        let state = done(self.rows.state());
        (state.log, state.last)
    }

    /// Take the operator's answers to `questions`, by their IDs, or none of them when one is [`outdated`].
    pub fn answer(
        &mut self,
        log: &Log,
        me: &str,
        questions: &[Question],
        answers: &[(String, Verdict)],
    ) -> Result<(), Refused> {
        let mut open: BTreeMap<&str, &Question> = questions
            .iter()
            .map(|question| (question.id.as_str(), question))
            .collect();
        let answers: Option<Vec<(&Question, &Verdict)>> = answers
            .iter()
            .map(|(id, verdict)| Some((open.remove(id.as_str())?, verdict)))
            .collect();
        for (question, verdict) in answers.ok_or_else(outdated)? {
            let (mine, theirs) = (&question.mine, &question.theirs);
            // The one here may have got another printer's values by an earlier one of these answers.
            let held = self.item(&mine.id).map(|(_, value, _)| value);
            let value = match verdict {
                Verdict::Keep(_) => {
                    if let Some((item, value, mut apart)) = self.item(&theirs.id) {
                        apart.push(mine.id.clone());
                        self.change(log, &item.id, Some(with_apart(&value, &apart)));
                    }
                    continue;
                }
                Verdict::JoinMine => held.as_ref().unwrap_or(&mine.value),
                Verdict::JoinTheirs => &theirs.value,
            };
            let mut apart = Vec::new();
            for one in [mine, theirs] {
                apart.extend(self.item(&one.id).map(|(_, _, apart)| apart).unwrap_or_default());
            }
            let owner = &mut |_: &mut Item, _: &Arrival| Ok(false);
            done(log.join(&mut self.rows, me, &mine.id, &theirs.id, owner));
            let stays = done(root(&self.rows, &mine.id));
            if self.item(&stays).is_none_or(|(_, now, _)| now != *value) {
                self.change(log, &stays, Some(with_apart(value, &apart)));
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A printer with a list, whose items are the same to the operator when they have one name.
    struct Printer {
        me: String,
        log: Log,
        shared: List,
        list: Vec<Entry>,
        since: &'static str,
        /// What of an item this printer can't have.
        lacks: &'static str,
        most: usize,
    }

    fn uuid_of(number: usize) -> String {
        format!("{number:08}-0000-4000-8000-000000000000")
    }

    fn item(number: usize, name: &str, heat: i64) -> Entry {
        Entry {
            id: uuid_of(number),
            value: json!({"name": name, "heat": heat}),
        }
    }

    fn alike(one: &Value, other: &Value) -> bool {
        one["name"] == other["name"]
    }

    impl Printer {
        fn new(me: usize, list: Vec<Entry>) -> Printer {
            Printer {
                me: uuid_of(90_000_000 + me),
                log: Log::default(),
                shared: List::default(),
                list,
                since: "one",
                lacks: "",
                most: 100,
            }
        }

        fn settled(&self) -> Settled {
            let rules = Rules {
                alike: &alike,
                fits: &|value| self.lacks.is_empty() || value[self.lacks].is_null(),
                most: self.most,
            };
            self.shared.settled(&self.me, &self.list, &rules)
        }

        fn notice(&mut self) {
            self.shared
                .noticed(&self.log, &self.me, &self.list, &alike, self.since, false);
        }

        /// A look at the list while nothing prints.
        fn look(&mut self) -> Settled {
            self.notice();
            let settled = self.settled();
            let next: Vec<Entry> = settled.list.iter().map(|(_, entry)| entry.clone()).collect();
            self.shared.replacing(&next);
            self.list.clone_from(&next);
            self.shared.replaced(&next);
            settled
        }

        /// Take what `other` has, as over the network and through the file.
        fn ask(&mut self, other: &mut Printer) -> usize {
            other.notice();
            self.notice();
            let page = other.shared.page(&other.log, &other.me, &Ask::default());
            let changes: Vec<Change> = page["changes"]
                .as_array()
                .unwrap()
                .iter()
                .map(|change| Change::parse(change).unwrap())
                .collect();
            let taken = self.shared.take(&self.log, &self.me, &changes);
            self.shared = List::parse(&serde_json::from_str(&self.shared.saved().to_string()).unwrap());
            taken
        }

        fn restart(&mut self) {
            self.log = Log::default();
        }

        fn names(&self) -> Vec<(&str, i64)> {
            self.list
                .iter()
                .map(|entry| {
                    (
                        entry.value["name"].as_str().unwrap(),
                        entry.value["heat"].as_i64().unwrap(),
                    )
                })
                .collect()
        }

        fn answer(&mut self, verdict: Verdict) {
            let questions = self.settled().questions;
            let answers: Vec<_> = questions
                .iter()
                .map(|question| (question.id.clone(), verdict.clone()))
                .collect();
            self.shared.answer(&self.log, &self.me, &questions, &answers).unwrap();
        }
    }

    /// Exchange until nothing is new.
    fn meet(printers: &mut [Printer]) {
        for _ in 0..printers.len() + 2 {
            for to in 0..printers.len() {
                for from in 0..printers.len() {
                    if to != from {
                        let (low, high) = printers.split_at_mut(to.max(from));
                        let (low, high) = (&mut low[to.min(from)], &mut high[0]);
                        let (to, from) = if to < from { (low, high) } else { (high, low) };
                        to.ask(from);
                        to.look();
                    }
                }
            }
        }
    }

    fn pair(one: Vec<Entry>, other: Vec<Entry>) -> [Printer; 2] {
        let mut both = [Printer::new(1, one), Printer::new(2, other)];
        meet(&mut both);
        both
    }

    #[test]
    fn additions_edits_and_deletions_reach_the_other_printer_once() {
        let mut both = pair(vec![item(1, "PLA", 220)], vec![item(2, "PETG", 250)]);
        assert_eq!(both[0].names(), [("PLA", 220), ("PETG", 250)]);
        assert_eq!(
            both[1].names(),
            [("PETG", 250), ("PLA", 220)],
            "an arriving one goes last"
        );
        both[0].list[1].value["name"] = json!("Shop PETG");
        both[0].list.remove(0);
        both[1].restart();
        meet(&mut both);
        for printer in &mut both {
            assert_eq!(printer.names(), [("Shop PETG", 250)]);
            assert_eq!(printer.list[0].id, uuid_of(2));
        }
        let [one, other] = &mut both;
        assert_eq!(one.ask(other), 0);
    }

    #[test]
    fn a_stop_around_the_lists_replacement_neither_repeats_nor_loses_a_change() {
        for replaced in [false, true] {
            let [mut one, mut other] = pair(vec![item(1, "PLA", 220), item(2, "ABS", 270)], vec![]);
            other.list[0].value["heat"] = json!(230);
            other.list.remove(1);
            other.list.push(item(3, "TPU", 230));
            one.ask(&mut other);
            let next: Vec<Entry> = one.settled().list.into_iter().map(|(_, entry)| entry).collect();
            one.shared.replacing(&next);
            if replaced {
                one.list = next;
            }
            one.restart();
            let place = one.shared.place();
            one.notice();
            assert_eq!(one.shared.place(), place, "no change of this printer's");
            assert_eq!(one.look().questions, []);
            assert_eq!(one.names(), [("PLA", 230), ("TPU", 230)]);
        }
    }

    #[test]
    fn what_waits_isnt_undone_by_the_list_as_it_still_is() {
        let [mut one, mut other] = pair(vec![item(1, "PLA", 220), item(2, "ABS", 270)], vec![]);
        other.list[0].value["heat"] = json!(230);
        one.ask(&mut other);
        assert_eq!(one.settled().changes, 1);
        // During the print the operator edits another preset, and then this one, which is the later change.
        one.list[1].value["heat"] = json!(275);
        one.notice();
        assert_eq!(one.settled().changes, 1);
        one.list[0].value["heat"] = json!(240);
        let mut both = [one, other];
        meet(&mut both);
        for printer in &both {
            assert_eq!(printer.names(), [("PLA", 240), ("ABS", 275)]);
        }
    }

    #[test]
    fn items_that_look_the_same_are_asked_about_and_joined_or_kept() {
        for (verdict, heat) in [(Verdict::JoinMine, 220), (Verdict::JoinTheirs, 215)] {
            // The lower ID stays, whichever printer has it.
            for (mine, theirs) in [(1, 2), (2, 1)] {
                let mut both = pair(
                    vec![item(mine, "PLA", 220)],
                    vec![item(theirs, "PLA", 215), item(5, "ABS", 270)],
                );
                assert_eq!(
                    both[0].names(),
                    [("PLA", 220), ("ABS", 270)],
                    "the rest is shared meanwhile"
                );
                assert_eq!(both[1].names(), [("PLA", 215), ("ABS", 270)]);
                let question = both[0].settled().questions.remove(0);
                assert_eq!(question.printer, both[1].me);
                assert_eq!(both[1].settled().questions.len(), 1);
                both[0].answer(verdict.clone());
                meet(&mut both);
                for printer in &both {
                    assert_eq!(printer.names(), [("PLA", heat), ("ABS", 270)]);
                    assert_eq!(printer.list[0].id, uuid_of(1));
                    assert_eq!(printer.settled().questions, []);
                }
            }
        }
        let mut both = pair(vec![item(1, "PLA", 220)], vec![item(2, "PLA", 215)]);
        both[0].answer(Verdict::Keep(None));
        meet(&mut both);
        for printer in &both {
            assert_eq!(printer.list.len(), 2);
            assert_eq!(printer.settled().questions, []);
            assert!(printer.list.iter().all(|entry| entry.value.get(APART).is_none()));
        }
        // A third printer isn't asked either.
        let [one, other] = both;
        let mut three = [one, other, Printer::new(3, vec![])];
        meet(&mut three);
        assert_eq!(three[2].list.len(), 2);
    }

    #[test]
    fn a_pair_joined_apart_is_one_item_also_on_a_printer_that_was_off() {
        let [one, other] = pair(vec![item(1, "PLA", 220)], vec![item(2, "PLA", 215)]);
        let mut three = [one, other, Printer::new(3, vec![item(3, "PLA", 210)])];
        meet(&mut three);
        three[0].answer(Verdict::JoinMine);
        three[1].answer(Verdict::JoinMine);
        meet(&mut three);
        if !three[2].settled().questions.is_empty() {
            three[2].answer(Verdict::JoinMine);
            meet(&mut three);
        }
        for printer in &three {
            assert_eq!(printer.list.len(), 1);
            assert_eq!(printer.list[0].id, uuid_of(1));
            assert_eq!(printer.names(), three[0].names());
        }
    }

    #[test]
    fn an_answer_is_only_for_the_values_that_were_asked_about() {
        for theirs_changes in [false, true] {
            let mut both = pair(
                vec![item(1, "PLA", 220), item(2, "ABS", 270)],
                vec![item(3, "PLA", 215), item(4, "ABS", 265)],
            );
            let ids: Vec<String> = both[0]
                .settled()
                .questions
                .into_iter()
                .map(|question| question.id)
                .collect();
            assert_eq!(ids.len(), 2);
            let changed = usize::from(theirs_changes);
            both[changed].list[0].value["heat"] = json!(230);
            meet(&mut both);
            let one = &mut both[0];
            let (questions, before) = (one.settled().questions, one.shared.clone());
            let answer = |one: &mut Printer, ids: &[&String]| {
                let answers: Vec<_> = ids.iter().map(|id| (id.to_string(), Verdict::JoinTheirs)).collect();
                one.shared.answer(&one.log, &one.me, &questions, &answers)
            };
            // The other question is as it was, and isn't answered either.
            assert_eq!(answer(one, &[&ids[1], &ids[0]]).unwrap_err().0, 409);
            assert_eq!(answer(one, &[&ids[1], &ids[1]]).unwrap_err().0, 409);
            assert_eq!(one.shared, before);
            answer(one, &[&ids[1]]).unwrap();
            assert_eq!(one.settled().questions.len(), 1);
        }
    }

    #[test]
    fn answers_about_one_item_in_one_call_add_up() {
        for last in [Verdict::JoinMine, Verdict::Keep(None)] {
            let mut one = Printer::new(1, vec![item(5, "PLA", 220)]);
            for (number, heat) in [(2, 215), (3, 210)] {
                one.ask(&mut Printer::new(number, vec![item(number, "PLA", heat)]));
            }
            let questions = one.settled().questions;
            let answers: Vec<_> = questions
                .iter()
                .map(|question| question.id.clone())
                .zip([Verdict::JoinTheirs, last.clone()])
                .collect();
            one.shared.answer(&one.log, &one.me, &questions, &answers).unwrap();
            assert_eq!(one.look().questions, []);
            let kept = if last == Verdict::JoinMine {
                &[("PLA", 215)][..]
            } else {
                &[("PLA", 215), ("PLA", 210)]
            };
            assert_eq!(one.names(), kept);
        }
    }

    #[test]
    fn an_earlier_list_whose_log_is_lost_undoes_nothing_on_the_others() {
        // A log goes on from a random place after a start, so an order alone could win or lose by chance.
        for _ in 0..60 {
            let mut both = pair(vec![item(1, "PLA", 220), item(2, "ABS", 270)], vec![]);
            let earlier = both[0].list.clone();
            both[1].list[0].value["heat"] = json!(230);
            both[1].list.remove(1);
            both[1].list.push(item(3, "TPU", 230));
            meet(&mut both);
            both[0].shared = List::default();
            both[0].list = earlier;
            both[0].restart();
            meet(&mut both);
            for printer in &both {
                assert_eq!(printer.names(), [("PLA", 230), ("TPU", 230)]);
            }
        }
    }

    #[test]
    fn two_of_one_printer_with_one_name_are_two() {
        let both = pair(vec![item(1, "PLA", 220), item(2, "PLA", 215)], vec![]);
        assert_eq!(both[1].names(), [("PLA", 220), ("PLA", 215)]);
    }

    #[test]
    fn one_that_doesnt_fit_is_passed_on_and_arrives_once_it_does() {
        let mut chamber = item(1, "ABS", 270);
        chamber.value["chamber"] = json!(60);
        let mut without = Printer::new(2, vec![]);
        without.lacks = "chamber";
        let mut three = [Printer::new(1, vec![chamber]), without, Printer::new(3, vec![])];
        // Only through the one that can't use it.
        for (to, from) in [(1, 0), (2, 1)] {
            let (low, high) = three.split_at_mut(to);
            high[0].ask(&mut low[from]);
            high[0].look();
        }
        assert!(three[1].list.is_empty());
        assert_eq!(three[2].names(), [("ABS", 270)]);
        three[2].list[0].value.as_object_mut().unwrap().shift_remove("chamber");
        meet(&mut three);
        assert_eq!(three[1].names(), [("ABS", 270)]);
        // Changed so that it doesn't fit again, it leaves this printer and no other.
        three[0].list[0].value["chamber"] = json!(65);
        meet(&mut three);
        assert!(three[1].list.is_empty());
        assert_eq!(three[2].list.len(), 1);
    }

    #[test]
    fn more_than_the_printers_hold_leaves_each_with_its_own() {
        let services = |from: usize| (from..from + 6).map(|n| item(n, &format!("Service {n}"), 0)).collect();
        let mut both = [Printer::new(1, services(1)), Printer::new(2, services(11))];
        both[0].most = 10;
        both[1].most = 10;
        meet(&mut both);
        for printer in &both {
            assert_eq!(printer.list.len(), 6);
            assert_eq!(printer.settled().over.len(), 6);
            assert_eq!(printer.settled().changes, 0);
        }
        both[0].list.truncate(4);
        meet(&mut both);
        for printer in &both {
            assert_eq!(printer.list.len(), 10);
            assert_eq!(printer.settled().over, []);
        }
    }

    #[test]
    fn turned_on_again_nothing_deleted_meanwhile_is_deleted_elsewhere() {
        let mut both = pair(vec![item(1, "PLA", 220), item(2, "ABS", 270)], vec![]);
        both[1].list.remove(0);
        both[1].list[0].value["heat"] = json!(280);
        both[1].since = "two";
        meet(&mut both);
        for printer in &both {
            let mut names = printer.names();
            names.sort_unstable();
            assert_eq!(names, [("ABS", 280), ("PLA", 220)]);
        }
    }

    #[test]
    fn a_list_put_back_from_an_earlier_copy_takes_the_others_changes_again() {
        let [mut one, mut other] = pair(vec![item(1, "PLA", 220), item(2, "ABS", 270)], vec![]);
        let copy = one.list.clone();
        one.list[0].value["heat"] = json!(230);
        one.list.remove(1);
        one.list.push(item(3, "TPU", 230));
        one.look();
        other.ask(&mut one);
        one.list = copy;
        one.list.push(item(4, "PC", 280));
        one.shared.noticed(&one.log, &one.me, &one.list, &alike, "one", true);
        let mut both = [one, other];
        meet(&mut both);
        for printer in &both {
            let mut names = printer.names();
            names.sort_unstable();
            assert_eq!(names, [("PC", 280), ("PLA", 230), ("TPU", 230)]);
        }
    }

    #[test]
    fn random_changes_end_the_same_everywhere() {
        // A small generator, so a failure repeats.
        let mut state = 7_u64;
        let mut next = move |below: usize| {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            (state >> 33) as usize % below
        };
        let mut printers: Vec<Printer> = (1..5).map(|me| Printer::new(me, vec![])).collect();
        for number in 0..240 {
            let at = next(4);
            let printer = &mut printers[at];
            let count = printer.list.len();
            match next(6) {
                0 | 1 => {
                    let name = format!("Name {}", next(4));
                    printer.list.push(item(number, &name, next(9) as i64));
                }
                2 if count > 0 => printer.list[next(count)].value["heat"] = json!(next(99)),
                3 if count > 0 => {
                    printer.list.remove(next(count));
                }
                4 => printer.restart(),
                _ => {
                    if !printer.settled().questions.is_empty() {
                        let verdict = [Verdict::JoinMine, Verdict::JoinTheirs, Verdict::Keep(None)][next(3)].clone();
                        printer.notice();
                        printer.answer(verdict);
                    }
                }
            }
            let from = next(4);
            if from != at {
                let (low, high) = printers.split_at_mut(at.max(from));
                let (low, high) = (&mut low[at.min(from)], &mut high[0]);
                let (to, from) = if at < from { (low, high) } else { (high, low) };
                to.ask(from);
                if next(3) > 0 {
                    to.look();
                }
            }
        }
        meet(&mut printers);
        for _ in 0..20 {
            let Some(asking) = printers
                .iter_mut()
                .find(|printer| !printer.settled().questions.is_empty())
            else {
                break;
            };
            asking.answer(Verdict::JoinMine);
            meet(&mut printers);
        }
        let lists: Vec<Held> = printers.iter().map(|printer| held(&printer.list)).collect();
        assert!(!lists[0].is_empty());
        for list in &lists[1..] {
            assert_eq!(*list, lists[0]);
        }
    }
}
