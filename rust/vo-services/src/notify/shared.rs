//! The destinations as paired printers share them (openspec/changes/archive/2026-12-27-pair-printers), for vo-peers alone.
//!
//! An address goes to a paired printer whole, which needs it to send its own messages. It is kept here only in files
//! the printer's user reads, and a question about two destinations has it masked, as every other answer to a UI. What
//! was last sent, and whether it worked, is this printer's own.

use std::path::Path;
use std::sync::Arc;

use serde_json::{json, Value};

use super::follow::Follower;
use super::store::{Destination, Store};
use super::{log, valid_name, valid_url, MAX_DESTINATIONS};
use crate::share::list::{Entry, List, Settled};
use crate::share::shelf::{self, Home};

/// The UUID a destination with this address was last shared under, by the file of what is shared.
pub fn was(path: &Path) -> impl Fn(&str) -> Option<String> {
    let last = shelf::read(path).map(|list| list.last()).unwrap_or_default();
    move |url| {
        let known = last.iter().find(|entry| entry.value["url"] == url);
        known.map(|entry| entry.id.clone())
    }
}

/// The destinations as printers share them.
fn entries(destinations: &[Destination]) -> Vec<Entry> {
    let entry = |destination: &Destination| Entry {
        id: destination.uuid.clone(),
        value: destination.shared(),
    };
    destinations.iter().map(entry).collect()
}

pub struct Destinations {
    pub store: Arc<Store>,
    pub follower: Arc<Follower>,
}

impl Home for Destinations {
    const KIND: &'static str = "notifications";
    const MOST: usize = MAX_DESTINATIONS;

    fn read(&self, list: &mut List) -> Option<(Vec<Entry>, bool)> {
        let (all, mark) = self.store.marked();
        Some((entries(&all), list.earlier(mark.as_deref())))
    }

    fn changed(&self, list: &mut List, _there: Option<&[Entry]>) {
        list.mark(self.store.marked().1.as_deref());
    }

    fn saved(&self, list: &mut List) {
        if let Some(mark) = list.to_mark(self.store.marked().1.as_deref()) {
            if let Err(error) = self.store.mark(&mark) {
                return log(&format!("Notification services couldn't be saved: {error}"));
            }
        }
        list.marked();
    }

    fn fits(&self, value: &Value) -> bool {
        Destination::from_shared(0, "", value)
            .is_some_and(|destination| valid_name(&destination.name) && valid_url(&destination.url))
    }

    fn alike(&self, one: &Value, other: &Value) -> bool {
        one["url"] == other["url"]
    }

    fn replace(&self, now: &[Entry], settled: &Settled) -> Result<bool, String> {
        let replaced = self.store.change(|all| {
            if entries(all) != now {
                return false;
            }
            let mut last = all.iter().map(|destination| destination.id).max().unwrap_or(0);
            let next = settled.list.iter().filter_map(|(at, entry)| {
                let id = at.map_or_else(
                    || {
                        last += 1;
                        last
                    },
                    |at| all[at].id,
                );
                Destination::from_shared(id, &entry.id, &entry.value)
            });
            *all = next.collect();
            true
        });
        self.follower.wanted_changed();
        replaced.map_err(|error| format!("Notification services couldn't be saved: {error}"))
    }

    fn shown(&self, entry: &Entry) -> Value {
        let shown = Destination::from_shared(0, &entry.id, &entry.value).map(|destination| destination.shown());
        let mut shown = shown.unwrap_or_default();
        shown["id"] = json!(entry.id);
        shown
    }
}
