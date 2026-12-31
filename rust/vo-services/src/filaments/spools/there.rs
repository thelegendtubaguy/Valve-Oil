//! What is in the slots of paired printers, for the Spools page.
//!
//! Each printer has one item in a log of its own kind ([`KIND`]), its slots and the spool in each. The item changes only
//! when a slot gets or loses a spool, never as filament is used, and replaces the one before, so a group of any size
//! keeps one small row for each printer and nothing is left of spools that are gone. The log is
//! [`crate::share::sqlite`]'s, and what the page shows of it is in `there` ([`SCHEMA`]), found by index alone. Nothing
//! asks another printer when a page is opened.
//!
//! A spool with a tag or a weight is one all printers have ([`super::shared`]), so its slot only adds where it is. Any
//! other is known by its filament alone, and is gone from here once it leaves its slot.
//!
//! A printer that left the group keeps its item in the log, as the others may not have heard yet, and nothing of it
//! shows.

use std::collections::{BTreeMap, HashSet};

use rusqlite::{params, Connection, OptionalExtension};
use serde_json::{json, Map, Value};

use super::shared::{self, Filaments};
use super::store::{filament_row, Failed, Filament, Work, DROP_ELSEWHERE, DROP_UNUSED_FILAMENT};
use crate::share::sqlite::{self, stored, Rows};
use crate::share::{Ask, Change, Group, Item, Log, State, Table};

pub const KIND: &str = "slots";
pub const SCHEMA: &str = include_str!("there.sql");
/// The rows a printer has room for, more than any has slots.
const SLOTS: i64 = 32;

/// Where one of the spools every printer has is.
pub const WHERE: &str = "SELECT t.id, t.last FROM part p CROSS JOIN there t ON t.spool = p.uuid WHERE p.spool = ?1";
/// The latest of the spools that are only in a slot there, before a place in the list.
pub const PAGE: &str = "SELECT last, id FROM there WHERE filament IS NOT NULL AND (last, id) < (?1, ?2) \
     ORDER BY last DESC, id DESC LIMIT ?3";
pub const NEXT_OF_FILAMENT: &str = "SELECT last, id FROM there WHERE filament = ?1 AND (last, id) < (?2, ?3) \
     ORDER BY last DESC, id DESC LIMIT 1";
pub const ROW: &str = "SELECT t.id, f.id, f.library, f.vendor, f.name, f.material, f.colors, f.gradient FROM there t \
     CROSS JOIN filament f ON f.id = t.filament WHERE t.id = ?1";
pub const OF_PRINTER: &str = "SELECT filament FROM there WHERE id BETWEEN ?1 AND ?2 AND filament IS NOT NULL";

/// The printer's row and the slot of a row here.
fn place(id: i64) -> (i64, i64) {
    ((-id - 1) / SLOTS, (-id - 1) % SLOTS)
}

fn row(printer: i64, slot: i64) -> i64 {
    -(printer * SLOTS + slot) - 1
}

/// Make the log in a file that has none.
fn prepare(work: &Work) -> Result<(), Failed> {
    if !sqlite::exists(work)? {
        sqlite::create(work)?;
    }
    Ok(())
}

/// A printer's slots as the item has them, by slot.
type Slots = BTreeMap<i64, Value>;

fn slots_of(value: &Value) -> Slots {
    let slots = value["slots"].as_object().into_iter().flatten();
    slots
        .filter_map(|(slot, spool)| {
            let slot = slot.parse().ok().filter(|slot| (0..SLOTS).contains(slot))?;
            spool.is_object().then(|| (slot, spool.clone()))
        })
        .collect()
}

/// Store what is in this printer's slots now, when it isn't what was last told. `slots` has each one's spool.
pub fn told(
    work: &Work,
    log: &Log,
    me: &str,
    slots: &BTreeMap<i64, i64>,
    now: i64,
    filaments: &dyn Filaments,
) -> Result<(), Failed> {
    prepare(work)?;
    let before = Rows(work).get(me)?.and_then(|item| item.value).unwrap_or_default();
    let known = slots_of(&before);
    let mut value = Map::new();
    for (slot, id) in slots {
        let Some(mut spool) = shared::known_as(work, *id, filaments)? else {
            continue;
        };
        let same = known.get(slot).filter(|known| {
            let mut known = (*known).clone();
            known
                .as_object_mut()
                .is_some_and(|known| known.remove("since").is_some())
                && known == spool
        });
        spool["since"] = same.map_or(json!(now), |known| known["since"].clone());
        value.insert(slot.to_string(), spool);
    }
    let value = json!({ "slots": value });
    if value != before {
        log.change(&mut Rows(work), Item::new(me, Some(value)))?;
    }
    Ok(())
}

/// Take another printer's slots, returning whether they were new.
pub fn take(work: &Work, log: &Log, group: &Group, change: &Change, filaments: &dyn Filaments) -> Result<bool, Failed> {
    prepare(work)?;
    if change.deleted || !change.value["slots"].is_object() || crate::share::uuid_bytes(&change.id).is_none() {
        return Err(Failed::Bad(format!(
            "The slots of printer {} can't be read.",
            change.id
        )));
    }
    // Only the item's own, as a join means nothing here.
    let change = Change {
        value: json!({"slots": change.value["slots"]}),
        ..change.clone()
    };
    let new = log.take(&mut Rows(work), &group.me, &change, &mut |_, _| Ok(false))?;
    if new && change.id != group.me && group.names.contains_key(&change.id) {
        show(work, &change.id, &change.value, filaments)?;
    }
    Ok(new)
}

/// The slots another printer hasn't had.
pub fn page(work: &Work, log: &Log, me: &str, ask: &Ask) -> Result<Value, Failed> {
    let mut value = |item: &Item| Ok(item.value.clone().unwrap_or_default());
    Ok(log.page(&Rows(work), me, ask, &mut value)?)
}

pub fn state(work: &Work) -> Result<State, Failed> {
    Ok(Rows(work).state()?)
}

/// Put a printer's slots where the page finds them, in place of what it had.
fn show(work: &Work, id: &str, value: &Value, filaments: &dyn Filaments) -> Result<(), Failed> {
    let printer = shared::printer(work, id)?;
    hide(work, printer)?;
    for (slot, spool) in slots_of(value) {
        let since = shared::whole(&spool["since"]).unwrap_or(0);
        let (uuid, filament) = match spool["spool"].as_str() {
            Some(uuid) if crate::share::uuid_bytes(uuid).is_some() => (Some(stored(uuid)), None),
            Some(_) => continue,
            None => {
                let Some(filament) = shared::filament_of(&spool["filament"], filaments) else {
                    continue;
                };
                if filament == Filament::default() {
                    continue;
                }
                (None, Some(filament_row(work, &filament)?))
            }
        };
        work.prepare_cached("INSERT INTO there (id, spool, filament, last) VALUES (?1, ?2, ?3, ?4)")?
            .execute(params![row(printer, slot), uuid, filament, since])?;
    }
    Ok(())
}

fn hide(work: &Work, printer: i64) -> Result<(), Failed> {
    let (first, last) = (row(printer, SLOTS - 1), row(printer, 0));
    let filaments: Vec<i64> = work
        .prepare_cached(OF_PRINTER)?
        .query_map([first, last], |row| row.get(0))?
        .collect::<Result<_, _>>()?;
    work.prepare_cached("DELETE FROM there WHERE id BETWEEN ?1 AND ?2")?
        .execute([first, last])?;
    for filament in filaments {
        work.execute(DROP_UNUSED_FILAMENT, [filament])?;
        work.execute(DROP_ELSEWHERE, [filament])?;
    }
    Ok(())
}

/// After printers came or went: show the slots of those in the group, and no others'. Without the `filaments`, those of
/// a printer that came wait until the next call that has them.
pub fn follow(work: &Work, group: &Group, filaments: Option<&dyn Filaments>) -> Result<(), Failed> {
    prepare(work)?;
    let mut shown: HashSet<i64> = HashSet::new();
    // Each printer's first row leads past its others.
    let mut next = 0;
    while let Some(id) = work
        .prepare_cached("SELECT id FROM there WHERE id < ?1 ORDER BY id DESC LIMIT 1")?
        .query_row([next], |row| row.get::<_, i64>(0))
        .optional()?
    {
        let (printer, _) = place(id);
        shown.insert(printer);
        next = row(printer, SLOTS - 1);
    }
    let shares = group.shares(super::KIND);
    for id in group.names.keys().filter(|id| shares && **id != group.me) {
        if shared::printer_row(work, id)?.is_some_and(|printer| shown.remove(&printer)) {
            continue;
        }
        let Some(filaments) = filaments else {
            continue;
        };
        if let Some(value) = Rows(work).get(id)?.and_then(|item| item.value) {
            show(work, id, &value, filaments)?;
        }
    }
    for printer in shown {
        hide(work, printer)?;
    }
    Ok(())
}

/// The printer and slot of a row here, as the page has them.
pub fn loaded(connection: &Connection, id: i64) -> Result<Value, rusqlite::Error> {
    let (printer, slot) = place(id);
    let mut loaded = json!({"id": shared::printer_id(connection, printer)?, "slot": slot});
    let name: Option<String> = connection
        .prepare_cached("SELECT name FROM printer WHERE id = ?1")?
        .query_row([printer], |row| row.get(0))?;
    if let Some(name) = name {
        loaded["name"] = json!(name);
    }
    Ok(loaded)
}

/// Where a spool every printer has is, None when it's in no other printer's slot. Of several, the last to get it.
pub fn of_spool(connection: &Connection, spool: i64) -> Result<Option<Value>, rusqlite::Error> {
    let mut statement = connection.prepare_cached(WHERE)?;
    let mut rows = statement.query([spool])?;
    let mut latest: Option<(i64, i64)> = None;
    while let Some(row) = rows.next()? {
        latest = latest.max(Some((row.get(1)?, row.get(0)?)));
    }
    latest.map(|(_, id)| loaded(connection, id)).transpose()
}

#[cfg(test)]
mod tests;
