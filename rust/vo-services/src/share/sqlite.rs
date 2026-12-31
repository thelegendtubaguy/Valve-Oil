//! A log in the owner's SQLite database, written in the owner's own transaction. A shared item takes about 100 bytes
//! without its value, as UUIDs are kept as 16 bytes.

use rusqlite::types::{Type, Value as Stored, ValueRef};
use rusqlite::{params, Connection, Error, OptionalExtension, Row};

use vo_common::random::{uuid_bytes, uuid_text};

use super::{uuid, Item, State, Table};

const SCHEMA: &str = "
CREATE TABLE share_log (run INTEGER PRIMARY KEY, log BLOB NOT NULL, began INTEGER NOT NULL, ord INTEGER NOT NULL);
CREATE TABLE share_item (n INTEGER PRIMARY KEY, id BLOB NOT NULL UNIQUE, ord INTEGER NOT NULL, by BLOB,
                         deleted INTEGER NOT NULL, value TEXT, local TEXT, waits INTEGER NOT NULL);
CREATE INDEX share_local ON share_item (local) WHERE local IS NOT NULL;
CREATE INDEX share_waits ON share_item (n) WHERE waits = 1;
";
/// How many numberings are kept. A printer that last asked in an earlier one starts over.
const RUNS: i64 = 100;
const ITEM: &str = "SELECT n, id, ord, by, deleted, value, local, waits FROM share_item WHERE ";

/// Make the log's tables in a database that has none.
pub fn create(connection: &Connection) -> Result<(), Error> {
    connection.execute_batch(SCHEMA)?;
    connection.execute(
        "INSERT INTO share_log (log, began, ord) VALUES (?1, 0, 0)",
        [stored(&uuid())],
    )?;
    Ok(())
}

/// Whether the database has them.
pub fn exists(connection: &Connection) -> Result<bool, Error> {
    connection.query_row(
        "SELECT EXISTS (SELECT 1 FROM sqlite_master WHERE name = 'share_item')",
        [],
        |row| row.get(0),
    )
}

/// The log in a database, also through a transaction on it.
pub struct Rows<'a>(pub &'a Connection);

impl Rows<'_> {
    /// The items this printer has under one of the owner's own names.
    pub fn local(&self, local: &str) -> Result<Vec<Item>, Error> {
        self.items("local = ?1", [local])
    }

    /// The items whose last change the owner still has to take over.
    pub fn waiting(&self) -> Result<Vec<Item>, Error> {
        self.items("waits = 1", [])
    }

    /// Change an item's `local` and `waits`, which are this printer's own and so no change to the others.
    pub fn settle(&self, item: &Item) -> Result<(), Error> {
        self.0
            .prepare_cached("UPDATE share_item SET local = ?2, waits = ?3 WHERE n = ?1")?
            .execute(params![item.n, item.local, item.waits])?;
        Ok(())
    }

    fn items(&self, condition: &str, values: impl rusqlite::Params) -> Result<Vec<Item>, Error> {
        self.0
            .prepare_cached(&format!("{ITEM}{condition}"))?
            .query_map(values, item)?
            .collect()
    }
}

/// An ID as stored, a UUID as its bytes.
pub fn stored(id: &str) -> Stored {
    uuid_bytes(id).map_or_else(|| Stored::Text(id.to_string()), |bytes| Stored::Blob(bytes.to_vec()))
}

/// The ID in a column.
pub fn id(row: &Row, column: usize) -> Result<String, Error> {
    match row.get_ref(column)? {
        ValueRef::Blob(bytes) => Ok(uuid_text(bytes)),
        other => Ok(other.as_str()?.to_string()),
    }
}

fn item(row: &Row) -> Result<Item, Error> {
    let by = match row.get_ref(3)? {
        ValueRef::Null => None,
        _ => Some(id(row, 3)?),
    };
    let value = row
        .get::<_, Option<String>>(5)?
        .map(|text| serde_json::from_str(&text))
        .transpose()
        .map_err(|error| Error::FromSqlConversionFailure(5, Type::Text, Box::new(error)))?;
    Ok(Item {
        n: row.get(0)?,
        id: id(row, 1)?,
        order: row.get(2)?,
        by,
        deleted: row.get(4)?,
        value,
        local: row.get(6)?,
        waits: row.get(7)?,
    })
}

impl Table for Rows<'_> {
    type Error = Error;

    fn state(&self) -> Result<State, Error> {
        let last = "SELECT log, ord, (SELECT COALESCE(MAX(n), 0) FROM share_item) FROM share_log ORDER BY run DESC";
        self.0.prepare_cached(last)?.query_row([], |row| {
            Ok(State {
                log: id(row, 0)?,
                order: row.get(1)?,
                last: row.get(2)?,
            })
        })
    }

    fn runs(&self) -> Result<Vec<(String, i64)>, Error> {
        self.0
            .prepare_cached("SELECT log, began FROM share_log ORDER BY run")?
            .query_map([], |row| Ok((id(row, 0)?, row.get(1)?)))?
            .collect()
    }

    fn begin(&mut self, state: &State) -> Result<(), Error> {
        self.0.execute(
            "INSERT INTO share_log (log, began, ord) VALUES (?1, ?2, ?3)",
            params![stored(&state.log), state.last, state.order],
        )?;
        self.0.execute(
            "DELETE FROM share_log WHERE run <= ?1",
            [self.0.last_insert_rowid() - RUNS],
        )?;
        Ok(())
    }

    fn get(&self, id: &str) -> Result<Option<Item>, Error> {
        self.0
            .prepare_cached(&format!("{ITEM}id = ?1"))?
            .query_row([stored(id)], item)
            .optional()
    }

    fn after(&self, n: i64, limit: usize) -> Result<Vec<Item>, Error> {
        self.items("n > ?1 ORDER BY n LIMIT ?2", params![n, limit as i64])
    }

    fn put(&mut self, item: &Item, order: i64) -> Result<(), Error> {
        self.0
            .prepare_cached(
                "INSERT INTO share_item (n, id, ord, by, deleted, value, local, waits) \
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8) ON CONFLICT (id) DO UPDATE SET n = excluded.n, \
                 ord = excluded.ord, by = excluded.by, deleted = excluded.deleted, value = excluded.value, \
                 local = excluded.local, waits = excluded.waits",
            )?
            .execute(params![
                item.n,
                stored(&item.id),
                item.order,
                item.by.as_deref().map(stored),
                item.deleted,
                item.value.as_ref().map(|value| value.to_string()),
                item.local,
                item.waits
            ])?;
        self.0
            .prepare_cached("UPDATE share_log SET ord = ?1 WHERE run = (SELECT MAX(run) FROM share_log)")?
            .execute([order])?;
        Ok(())
    }
}
