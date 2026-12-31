//! The filaments paired printers share (openspec/changes/archive/2026-12-27-pair-printers/design.md, "Identity" and "Filaments"): the
//! operator's own, and their edits of Valve Oil's.
//!
//! The log ([`crate::share`]) has the last change of each, whoever made it, and passes it on at once. `operator`, which
//! Klipper and the UIs read, follows it when it may ([`settle`]): not while a print runs or is paused, and not while a
//! filament with the same name is there. An item that differs from `operator` for one of those reasons `waits`.
//!
//! An own filament's UUID says what it is, and its ID is this printer's own. An edit goes by the shipped ID, which is
//! the same everywhere, and has a UUID behind it, so two printers that edited one filament before they met are noticed.
//! Only one edit of a filament can be in a library, as only one filament with a name can. The operator then says which
//! ([`questions`]).

use std::collections::{BTreeSet, HashMap, HashSet};

use rusqlite::{params, Connection, Error, Transaction};
use serde_json::{json, Map, Value};

use super::library::{self, allocate, entry_text, in_use, Filament, Refusal};
use crate::share::sqlite::{self, stored, Rows};
use crate::share::{self, root, Arrival, Change, Item, Log, Refused, Table, Verdict};

pub const KIND: &str = "filaments";
const SCHEMA: &str = include_str!("shared.sql");
const SHIPPED: &str = "shipped:";
/// The longest ID or name of a tag that is kept.
const MAX_TAG_TEXT: usize = 400;

/// Make the tables in a library from before they were there. Answers whether it did.
pub fn prepare(transaction: &Transaction) -> Result<bool, Error> {
    if sqlite::exists(transaction)? {
        return Ok(false);
    }
    sqlite::create(transaction)?;
    transaction.execute_batch(SCHEMA)?;
    Ok(true)
}

/// The shipped ID an edit is of, None for an own filament.
fn edit_of(item: &str) -> Option<&str> {
    item.strip_prefix(SHIPPED)?.split(':').next()
}

fn is_item(id: &str) -> bool {
    match id.strip_prefix(SHIPPED) {
        Some(edit) => edit
            .split_once(':')
            .is_some_and(|(id, uuid)| library::is_filament_id(id) && share::uuid_bytes(uuid).is_some()),
        None => share::uuid_bytes(id).is_some(),
    }
}

/// A row of `operator`, without the shipped filaments kept there.
struct Row {
    id: String,
    origin: String,
    name: String,
    entry: String,
    base: Option<String>,
}

fn operator(connection: &Connection) -> Result<Vec<Row>, Error> {
    connection
        .prepare("SELECT id, origin, name, entry, base_hash FROM operator")?
        .query_map([], |row| {
            Ok(Row {
                id: row.get(0)?,
                origin: row.get(1)?,
                name: row.get(2)?,
                entry: row.get(3)?,
                base: row.get(4)?,
            })
        })?
        .collect()
}

impl Row {
    /// The row as printers share it, without this printer's ID. An edit also has the hash of the shipped values it was
    /// made from. None for an entry no reader could use.
    fn value(&self) -> Option<Value> {
        let mut entry: Map<String, Value> = serde_json::from_str(&self.entry).ok()?;
        entry.shift_remove("filament_id");
        let mut value = json!({"name": self.name, "entry": entry});
        if self.origin == "edited" {
            value["base"] = json!(self.base);
        }
        Some(value)
    }
}

/// The name and values of a filament that isn't deleted or joined, None when no reader could use them.
fn filament(item: &Item) -> Option<(&str, &Map<String, Value>)> {
    let value = item.value.as_ref().filter(|_| !item.deleted)?;
    let name = value["name"].as_str().filter(|name| !name.trim().is_empty())?;
    let entry = value["entry"].as_object()?;
    library::nozzle_max(entry).map(|_| (name, entry))
}

fn same(one: &Item, other: &Item) -> bool {
    filament(one).is_some() && filament(one) == filament(other)
}

/// Keep a pair of ID and name for an item. Answers whether it's a new one.
fn keep_name(connection: &Connection, item: &str, id: &str, name: &str, own: bool) -> Result<bool, Error> {
    let new = connection
        .prepare_cached("INSERT OR IGNORE INTO filament_name (item, id, name, own) VALUES (?1, ?2, ?3, ?4)")?
        .execute(params![stored(item), id, name, own])?;
    if new == 0 && own {
        connection
            .prepare_cached("UPDATE filament_name SET own = 1 WHERE item = ?1 AND id = ?2 AND name = ?3 AND own = 0")?
            .execute(params![stored(item), id, name])?;
    }
    Ok(new > 0)
}

fn names(connection: &Connection, item: &str) -> Result<Vec<(String, String, bool)>, Error> {
    connection
        .prepare_cached("SELECT id, name, own FROM filament_name WHERE item = ?1")?
        .query_map([stored(item)], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))?
        .collect()
}

/// An item's value for other printers, with every ID and name it has had.
pub fn value(connection: &Connection, item: &Item) -> Result<Value, Error> {
    let mut value = item.value.clone().unwrap_or_else(|| json!({}));
    if item.joined().is_none() {
        let names = names(connection, &item.id)?;
        value["names"] = names.into_iter().map(|(id, name, _)| json!([id, name])).collect();
    }
    Ok(value)
}

/// What a change that arrives brings besides the item itself.
fn arrived(connection: &Connection, item: &mut Item, arrival: &Arrival) -> Result<bool, Error> {
    let mut added = false;
    for pair in arrival.change.value["names"].as_array().into_iter().flatten() {
        if let (Some(id), Some(name)) = (pair[0].as_str(), pair[1].as_str()) {
            if id.len().max(name.len()) <= MAX_TAG_TEXT {
                added |= keep_name(connection, arrival.stays, id, name, false)?;
            }
        }
    }
    if arrival.stays != item.id {
        for (id, name, own) in names(connection, &item.id)? {
            added |= keep_name(connection, arrival.stays, &id, &name, own)?;
        }
        connection.execute("DELETE FROM filament_name WHERE item = ?1", [stored(&item.id)])?;
    }
    if arrival.newer {
        if let Some(Value::Object(value)) = &mut item.value {
            value.shift_remove("names");
        }
        item.waits = item.local.is_some() || (!item.deleted && item.joined().is_none());
    }
    Ok(added)
}

/// Take changes from another printer into the log. Answers how many brought something new.
pub fn take(transaction: &Transaction, log: &Log, me: &str, changes: &[Change]) -> Result<usize, Error> {
    let mut taken = 0;
    for change in changes.iter().filter(|change| is_item(&change.id)) {
        let owner = &mut |item: &mut Item, arrival: &Arrival| arrived(transaction, item, arrival);
        taken += usize::from(log.take(&mut Rows(transaction), me, change, owner)?);
    }
    Ok(taken)
}

fn join(transaction: &Transaction, log: &Log, me: &str, one: &str, other: &str) -> Result<(), Error> {
    let owner = &mut |item: &mut Item, arrival: &Arrival| arrived(transaction, item, arrival);
    log.join(&mut Rows(transaction), me, one, other, owner)
}

/// Bring the log up to what `operator` has: a filament added, changed, or deleted here, by this release or an earlier
/// one, and at the update every filament there. `saved` is the ID the operator just saved, whose values then win over
/// a change that waits. A deletion is one for the others only while filaments are `shared`.
pub fn record(transaction: &Transaction, log: &Log, shared: bool, saved: Option<&str>) -> Result<(), Error> {
    let mut rows = Rows(transaction);
    for mut item in rows.local("")? {
        item.local = None;
        item.waits = false;
        if item.deleted || item.joined().is_some() {
            rows.settle(&item)?;
        } else {
            item.value = Some(json!({}));
            item.deleted = true;
            if shared {
                log.change(&mut rows, item)?;
            } else {
                log.delete_unshared(&mut rows, item)?;
            }
        }
    }
    for row in operator(transaction)? {
        let Some(value) = row.value().filter(|_| row.origin != "retired") else {
            continue;
        };
        let known = rows.local(&row.id)?.pop();
        let mut item = known.clone().unwrap_or_else(|| {
            let id = match row.origin.as_str() {
                "edited" => format!("{SHIPPED}{}:{}", row.id, share::uuid()),
                _ => share::uuid(),
            };
            Item {
                local: Some(row.id.clone()),
                ..Item::new(&id, None)
            }
        });
        let saved = saved == Some(&row.id);
        let stays = root(&rows, &item.id)?;
        let named = keep_name(transaction, &stays, &row.id, &row.name, true)?;
        if (item.waits && !saved) || item.value.as_ref() == Some(&value) && !item.deleted {
            // As it was, or changed elsewhere and not taken over yet.
            if named {
                log.again(&mut rows, &stays)?;
            }
            continue;
        }
        if stays != item.id {
            // Saved while a join waits: the change is the joined filament's.
            let Some(joined) = rows.get(&stays)? else { continue };
            item = Item { waits: true, ..joined };
        } else {
            item.waits = false;
        }
        item.deleted = false;
        item.value = Some(value);
        log.change(&mut rows, item)?;
    }
    Ok(())
}

/// What decides whether `operator` can take changes over.
pub struct Here<'a> {
    pub slots: &'a [(u32, String)],
    pub registry: &'a BTreeSet<String>,
}

/// Takes an ID off the spools, or gives them the second one in its place.
pub type Forget<'a> = dyn FnMut(&str, Option<&str>) -> Result<(), Refusal> + 'a;

/// Take over in `operator` what waits in the log and may be taken over now. `here` is None while a print runs or is
/// paused or the printer's state can't be read. `forget` is called before a filament is deleted.
/// Answers whether `operator` changed.
pub fn settle(
    transaction: &Transaction,
    log: &Log,
    me: &str,
    here: Option<&Here>,
    forget: &mut Forget,
) -> Result<bool, Refusal> {
    follow_joins(transaction, log, me)?;
    let Some(here) = here else {
        return Ok(false);
    };
    let rows = Rows(transaction);
    if rows.waiting()?.is_empty() {
        return Ok(false);
    }
    let removed = remove(transaction, here, forget)?;
    let applied = apply(transaction, log, here)?;
    Ok(removed || applied)
}

/// Give the item that stays the ID of one that was joined to it, so slots and spools with that ID have the joined
/// filament, and join two edits of one filament that are the same.
fn follow_joins(transaction: &Transaction, log: &Log, me: &str) -> Result<(), Error> {
    let rows = Rows(transaction);
    loop {
        for mut item in rows.waiting()?.into_iter().filter(|item| item.joined().is_some()) {
            let stays = rows.get(&root(&rows, &item.id)?)?;
            if let Some(mut stays) = stays.filter(|stays| stays.local.is_none()) {
                stays.local = item.local.take();
                (stays.waits, item.waits) = (true, false);
                rows.settle(&item)?;
                rows.settle(&stays)?;
            }
        }
        let twice = rows.waiting()?.into_iter().find_map(|item| {
            let held = rows.local(edit_of(&item.id)?).ok()?.pop()?;
            (held.id != item.id && edit_of(&held.id).is_some() && same(&held, &item)).then_some((held.id, item.id))
        });
        match twice {
            Some((one, other)) => join(transaction, log, me, &one, &other)?,
            None => return Ok(()),
        }
    }
}

/// Delete the filaments that were deleted elsewhere or joined to another one, unless a slot has them.
fn remove(transaction: &Transaction, here: &Here, forget: &mut Forget) -> Result<bool, Refusal> {
    let rows = Rows(transaction);
    let used = |id: &str| !in_use(here.slots, id).is_empty();
    let shipped = library::shipped(transaction)?;
    let mut removed = false;
    for mut item in rows.waiting()? {
        let Some(mut id) = item.local.clone().filter(|_| item.deleted || item.joined().is_some()) else {
            continue;
        };
        // Resetting an edit leaves the slot Valve Oil's own values.
        let stays_shipped = edit_of(&item.id).is_some() && shipped.contains_key(&id);
        if used(&id) && !stays_shipped {
            // Both filaments of a join were here. The one that stays takes the ID a slot has.
            let stays = rows.get(&root(&rows, &item.id)?)?;
            let other = stays.filter(|stays| stays.id != item.id && !stays.deleted);
            let Some((mut stays, other)) = other.and_then(|stays| {
                let id = stays.local.clone().filter(|id| !used(id))?;
                Some((stays, id))
            }) else {
                continue;
            };
            (stays.local, stays.waits) = (Some(id), true);
            rows.settle(&stays)?;
            id = other;
        }
        if !stays_shipped {
            let stays = rows.get(&root(&rows, &item.id)?)?;
            let now = stays.filter(|stays| stays.id != item.id && !stays.deleted);
            forget(&id, now.and_then(|stays| stays.local).as_deref())?;
        }
        (item.local, item.waits) = (None, false);
        rows.settle(&item)?;
        transaction.execute("DELETE FROM operator WHERE id = ?1", [&id])?;
        removed = true;
    }
    Ok(removed)
}

/// Write the waiting filaments whose name and ID are free into `operator`.
fn apply(transaction: &Transaction, log: &Log, here: &Here) -> Result<bool, Refusal> {
    let mut rows = Rows(transaction);
    let shipped = library::shipped(transaction)?;
    let kept: HashMap<String, Row> = operator(transaction)?
        .into_iter()
        .map(|row| (row.id.clone(), row))
        .collect();
    let mut moving = Vec::new();
    let mut edited = HashSet::new();
    for item in rows.waiting()? {
        if filament(&item).is_none() {
            continue;
        }
        if let Some(id) = edit_of(&item.id).filter(|_| item.local.is_none()) {
            let free = match kept.get(id).map(|row| row.origin.as_str()) {
                Some("own") => false,
                // One that was deleted elsewhere and that a slot still has gives way.
                Some("edited") => rows.local(id)?.iter().all(|held| held.deleted),
                _ => true,
            };
            if !free || !edited.insert(id.to_string()) {
                continue;
            }
        }
        moving.push(item);
    }
    // The name goes to the filament that has an ID here already.
    moving.sort_by(|one, other| (one.local.is_none(), &one.id).cmp(&(other.local.is_none(), &other.id)));
    // A name is free when nothing else has it once all that move have moved. One that can't move keeps its old name.
    let place = |item: &Item| item.local.clone().or(edit_of(&item.id).map(str::to_string));
    loop {
        let places: HashSet<String> = moving.iter().filter_map(place).collect();
        let mut taken: HashSet<&str> = kept
            .values()
            .filter(|row| !places.contains(&row.id))
            .map(|row| row.name.as_str())
            .collect();
        // Valve Oil's filament with the name of an own one is left out of the library, so not while a slot has it.
        let used = here
            .slots
            .iter()
            .filter(|(_, id)| !kept.contains_key(id) && !places.contains(id));
        taken.extend(used.filter_map(|(_, id)| Some(shipped.get(id)?.name.as_str())));
        let blocked = moving
            .iter()
            .position(|item| filament(item).is_none_or(|(name, _)| !taken.insert(name)));
        match blocked {
            Some(at) => drop(moving.remove(at)),
            None => break,
        }
    }
    let mut changed = false;
    for mut item in moving {
        let id = match place(&item) {
            Some(id) => id,
            None => {
                let (merged, operator) = (library::merged(transaction)?, library::operator(transaction)?);
                let mut ids = library::taken_ids(&merged, &shipped, &operator, here.registry);
                ids.extend(here.slots.iter().map(|(_, id)| id.as_str()));
                match allocate(&ids) {
                    Some(id) => id,
                    None => continue,
                }
            }
        };
        changed |= write(
            transaction,
            &item,
            &id,
            shipped.get(&id).map(|shipped| shipped.position),
        )?;
        for mut held in rows.local(&id)?.into_iter().filter(|held| held.id != item.id) {
            (held.local, held.waits) = (None, false);
            rows.settle(&held)?;
        }
        (item.local, item.waits) = (Some(id.clone()), false);
        rows.settle(&item)?;
        let (name, _) = filament(&item).expect("only filaments move");
        if keep_name(transaction, &item.id, &id, name, true)? {
            log.again(&mut rows, &item.id)?;
        }
    }
    Ok(changed)
}

/// Write an item into `operator` under an ID. Answers whether that changed anything.
fn write(transaction: &Transaction, item: &Item, id: &str, shipped: Option<i64>) -> Result<bool, Error> {
    let (name, values) = filament(item).expect("only filaments move");
    let mut entry = Map::from_iter([("filament_id".to_string(), json!(id))]);
    entry.extend(values.clone());
    let edit = edit_of(&item.id).is_some();
    let base = item.value.as_ref().and_then(|value| value["base"].as_str());
    let origin = if edit { "edited" } else { "own" };
    let kept = operator(transaction)?.into_iter().find(|row| row.id == id);
    if kept
        .as_ref()
        .is_some_and(|row| row.origin == origin && row.value() == item.value)
    {
        return Ok(false);
    }
    if kept.is_some() {
        transaction.execute(
            "UPDATE operator SET origin = ?2, name = ?3, entry = ?4, base_hash = ?5 WHERE id = ?1",
            params![id, origin, name, entry_text(&entry), base],
        )?;
        return Ok(true);
    }
    let next = "SELECT COALESCE(MAX(position), -1) + 1 FROM operator";
    let position = match shipped {
        Some(position) => position,
        None => transaction.query_row(next, [], |row| row.get(0))?,
    };
    transaction.execute(
        "INSERT INTO operator (id, origin, position, name, entry, base_hash) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
        params![id, origin, position, name, entry_text(&entry), base],
    )?;
    Ok(true)
}

/// Two filaments that can't both be in this printer's library until the operator says what they are.
struct Question {
    /// The ID of the one in it.
    mine: String,
    /// Its item, None for a filament Valve Oil no longer ships that is kept for a slot.
    item: Option<Item>,
    theirs: Item,
}

impl Question {
    fn id(&self, me: &str) -> String {
        share::question(&self.theirs, self.item.as_ref(), me)
    }

    /// Whether the two can be one filament.
    fn joins(&self) -> bool {
        let of = |item: &Item| edit_of(&item.id).map(str::to_string);
        self.item.as_ref().is_some_and(|item| of(item) == of(&self.theirs))
    }

    /// Whether both can be kept, which two edits of one filament can't.
    fn keeps(&self) -> bool {
        edit_of(&self.theirs.id) != Some(&self.mine)
    }
}

fn open_questions(connection: &Connection) -> Result<Vec<Question>, Error> {
    let rows = Rows(connection);
    let waiting = rows.waiting()?;
    if waiting.is_empty() {
        return Ok(Vec::new());
    }
    let kept = operator(connection)?;
    let mut questions = Vec::new();
    for theirs in waiting {
        let Some((name, _)) = filament(&theirs) else {
            continue;
        };
        for row in &kept {
            let same_edit = edit_of(&theirs.id) == Some(&row.id) && row.origin == "edited";
            let item = rows.local(&row.id)?.pop();
            let asked = match &item {
                // One that was deleted elsewhere only waits for its slot, and one that gets another name for the print.
                Some(item) => item.id != theirs.id && filament(item).is_some_and(|(held, _)| same_edit || held == name),
                None => row.origin == "retired" && row.name == name && edit_of(&theirs.id) != Some(&row.id),
            };
            if asked && (same_edit || row.name == name) {
                let mine = row.id.clone();
                questions.push(Question { mine, item, theirs });
                break;
            }
        }
    }
    Ok(questions)
}

/// The filaments that look the same as one in this library, for `GET questions`.
pub fn questions(connection: &Connection, me: &str, slots: &[(u32, String)]) -> Result<Value, Refusal> {
    let open = open_questions(connection)?;
    if open.is_empty() {
        return Ok(json!({"questions": []}));
    }
    let (shipped, operator) = (library::shipped(connection)?, library::operator(connection)?);
    // As the log has them, since those are the values an answer takes.
    let show = |item: &Item, id: Option<&str>, slots: &[(u32, String)]| {
        let (name, values) = filament(item)?;
        let mut entry = values.clone();
        if let Some(id) = id {
            entry.insert("filament_id".into(), json!(id));
        }
        let shown = Filament {
            id: id.unwrap_or_default().to_string(),
            name: name.to_string(),
            entry,
            origin: if edit_of(&item.id).is_some() { "edited" } else { "own" }.to_string(),
        };
        let mut shown = library::item(shown, &shipped, &operator, slots);
        if id.is_none() {
            shown["id"] = Value::Null;
        }
        Some(shown)
    };
    let mut questions = Vec::new();
    for question in open {
        let theirs = &question.theirs;
        let mine = match &question.item {
            Some(item) => show(item, Some(&question.mine), slots),
            None => Some(library::filament(connection, slots, &question.mine)?),
        };
        let mut asked = json!({
            "id": question.id(me),
            "mine": mine,
            "theirs": show(theirs, edit_of(&theirs.id), &[]),
            "same": question.item.as_ref().is_some_and(|item| same(item, theirs)),
            "printer": theirs.by(me),
        });
        if !question.joins() {
            asked["join"] = json!(false);
        }
        questions.push(asked);
    }
    Ok(json!({ "questions": questions }))
}

/// Take the operator's answers, each to a question as it was before any of them.
pub fn answer(transaction: &Transaction, log: &Log, me: &str, answers: &[(String, Verdict)]) -> Result<(), Refused> {
    let mut rows = Rows(transaction);
    let mut open: HashMap<String, Question> = open_questions(transaction)
        .map_err(unsaved)?
        .into_iter()
        .map(|question| (question.id(me), question))
        .collect();
    for (id, verdict) in answers {
        let question = open.remove(id).ok_or_else(share::outdated)?;
        if let Verdict::Keep(name) = verdict {
            if !question.keeps() {
                return Err(Refused(400, "Only one edit of a filament can be kept.".into()));
            }
            let name = library::checked_name(name.as_ref().map(|name| json!(name)).as_ref())
                .map_err(|_| Refused(400, "Enter another name for the filament.".into()))?;
            if name_taken(transaction, &name)? {
                return Err(Refused(400, format!("Another filament has the name {name}.")));
            }
            let mut theirs = question.theirs;
            if let Some(value) = &mut theirs.value {
                value["name"] = json!(name);
            }
            log.change(&mut rows, theirs).map_err(unsaved)?;
            continue;
        }
        let joins = question.joins();
        let Some(mine) = question.item.filter(|_| joins) else {
            return Err(Refused(400, "These two can't be one filament.".into()));
        };
        let theirs = question.theirs;
        // The one here may have got another printer's values by an earlier one of these answers.
        let held = root(&rows, &mine.id).and_then(|id| rows.get(&id)).map_err(unsaved)?;
        join(transaction, log, me, &mine.id, &theirs.id).map_err(unsaved)?;
        let picked = match verdict {
            Verdict::JoinMine => held.and_then(|held| held.value),
            _ => theirs.value,
        };
        let stays = root(&rows, &mine.id).map_err(unsaved)?;
        if let Some(mut stays) = rows.get(&stays).map_err(unsaved)?.filter(|stays| stays.value != picked) {
            (stays.value, stays.waits) = (picked, true);
            log.change(&mut rows, stays).map_err(unsaved)?;
        }
    }
    Ok(())
}

fn name_taken(connection: &Connection, name: &str) -> Result<bool, Refused> {
    let shown = library::merged(connection).map_err(refused)?;
    let items = Rows(connection).after(0, i64::MAX as usize).map_err(unsaved)?;
    Ok(shown.iter().any(|filament| filament.name == name)
        || items
            .iter()
            .any(|item| filament(item).is_some_and(|(held, _)| held == name)))
}

pub fn unsaved(error: Error) -> Refused {
    Refused(500, format!("The filament library couldn't be read or saved: {error}"))
}

/// A refusal as the sharing calls answer it.
pub fn refused(refusal: Refusal) -> Refused {
    match refusal {
        Refusal::Unavailable(error) => Refused(500, format!("The filament library couldn't be read or saved: {error}")),
        other => Refused(
            400,
            other.answer().1["detail"].as_str().unwrap_or("Refused.").to_string(),
        ),
    }
}

#[cfg(test)]
mod tests;
