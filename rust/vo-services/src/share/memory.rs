//! A log for an owner that keeps a small JSON file. The owner saves [`Rows::saved`] in the same file as its items, so
//! an item and its order are replaced together, and changes a clone it drops when the file can't be saved.

use std::convert::Infallible;

use serde_json::{json, Value};

use super::{uuid, Item, State, Table};

/// How many numberings are kept. A printer that last asked in an earlier one starts over.
const RUNS: usize = 100;

#[derive(Clone, Debug, PartialEq)]
pub struct Rows {
    runs: Vec<(String, i64)>,
    order: i64,
    /// By number.
    pub items: Vec<Item>,
}

impl Default for Rows {
    fn default() -> Rows {
        Rows {
            runs: vec![(uuid(), 0)],
            order: 0,
            items: Vec::new(),
        }
    }
}

impl Rows {
    /// The log as saved, or a new one when there is none that can be read.
    pub fn parse(saved: &Value) -> Rows {
        let parsed = || {
            let runs = saved["runs"].as_array()?.iter();
            let rows = Rows {
                runs: runs
                    .map(|run| Some((run[0].as_str()?.to_string(), run[1].as_i64()?)))
                    .collect::<Option<_>>()?,
                order: saved["order"].as_i64()?,
                items: saved["items"].as_array()?.iter().map(item).collect::<Option<_>>()?,
            };
            (!rows.runs.is_empty()).then_some(rows)
        };
        parsed().unwrap_or_default()
    }

    pub fn saved(&self) -> Value {
        let items = self.items.iter().map(|item| {
            json!({"n": item.n, "id": item.id, "order": item.order, "by": item.by, "deleted": item.deleted,
                   "value": item.value, "local": item.local, "waits": item.waits})
        });
        json!({"runs": self.runs, "order": self.order, "items": items.collect::<Vec<_>>()})
    }
}

fn item(saved: &Value) -> Option<Item> {
    let text = |name: &str| saved[name].as_str().map(str::to_string);
    Some(Item {
        n: saved["n"].as_i64()?,
        id: text("id")?,
        order: saved["order"].as_i64()?,
        by: text("by"),
        deleted: saved["deleted"].as_bool()?,
        value: Some(saved["value"].clone()).filter(|value| !value.is_null()),
        local: text("local"),
        waits: saved["waits"].as_bool()?,
    })
}

impl Table for Rows {
    type Error = Infallible;

    fn state(&self) -> Result<State, Infallible> {
        Ok(State {
            log: self.runs.last().map(|(log, _)| log.clone()).unwrap_or_default(),
            last: self.items.last().map_or(0, |item| item.n),
            order: self.order,
        })
    }

    fn runs(&self) -> Result<Vec<(String, i64)>, Infallible> {
        Ok(self.runs.clone())
    }

    fn begin(&mut self, state: &State) -> Result<(), Infallible> {
        self.runs.push((state.log.clone(), state.last));
        self.runs.drain(..self.runs.len().saturating_sub(RUNS));
        self.order = state.order;
        Ok(())
    }

    fn get(&self, id: &str) -> Result<Option<Item>, Infallible> {
        Ok(self.items.iter().find(|item| item.id == id).cloned())
    }

    fn after(&self, n: i64, limit: usize) -> Result<Vec<Item>, Infallible> {
        let after = self.items.iter().filter(|item| item.n > n);
        Ok(after.take(limit).cloned().collect())
    }

    fn put(&mut self, item: &Item, order: i64) -> Result<(), Infallible> {
        self.items.retain(|kept| kept.id != item.id);
        self.items.push(item.clone());
        self.order = order;
        Ok(())
    }
}
