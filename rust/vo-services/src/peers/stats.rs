//! What this printer and the paired ones printed by day, for the Printers page
//! (openspec/changes/paired-printers-overview/design.md, "Totals by day, made by the printer itself").
//!
//! Each printer has one item, under its own ID, and no other changes it. It is made again from the whole history after
//! a print ([`Service::read_history`](super::Service::read_history)), so a lost or damaged file is started anew without
//! harm. A printer that left the group keeps its item in the log, as the others may not have heard yet, and the page
//! leaves it out.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};

use serde_json::{json, Value};
use vo_common::{files, jobs};

use super::owner::{Answer, Owner};
use crate::share::memory::Rows;
use crate::share::{self, Change, Item, Log};

const MAX_FILE: u64 = 4 * 1024 * 1024;
const DAY: i64 = 24 * 3600;
/// The days given, today included.
pub const DAYS: i64 = 365;
const QUARTER: f64 = 900.0;
/// PLA's weight, in mg for each mm.
const PLA: f64 = 2.98;

/// The local day of a time, counted from 1970.
pub fn day(time: f64, offset: &mut dyn FnMut(i64) -> i64) -> i64 {
    let time = time.floor() as i64;
    (time + offset(time)).div_euclid(DAY)
}

/// The jobs of a history added up by day.
#[derive(Default)]
pub struct Printed {
    since: Option<i64>,
    /// Seconds, mm, mg, prints that finished, others, and the longest one's seconds.
    days: BTreeMap<i64, [f64; 6]>,
}

impl Printed {
    /// Add a job as Moonraker has it, and return its day. `offset` is the time zone's at a time, in seconds.
    pub fn add(&mut self, job: &Value, offset: &mut dyn FnMut(i64) -> i64) -> Option<i64> {
        let began = job["start_time"].as_f64()?;
        let first = day(began, offset);
        self.since = Some(self.since.map_or(first, |since| since.min(first)));
        if job["status"] == "in_progress" {
            return Some(first);
        }
        // The clock can be set during a print, so it began as long before its end as it took.
        let took = |end: f64| job["total_duration"].as_f64().unwrap_or(end - began).max(0.0);
        let (start, end) = job["end_time"]
            .as_f64()
            .map_or((began, began), |end| (end - took(end), end));
        let used = |name: &str| job[name].as_f64().unwrap_or(0.0).max(0.0);
        let (seconds, mm) = (used("print_duration"), used("filament_used"));
        let whole = |name: &str| job["metadata"][name].as_f64().filter(|whole| *whole > 0.0);
        let weight = match (whole("filament_weight_total"), whole("filament_total")) {
            (Some(g), Some(mm)) => 1000.0 * g / mm,
            _ => PLA,
        };
        // In parts of a quarter of an hour at most, each on the day of its middle.
        let parts = ((end - start) / QUARTER).ceil().max(1.0);
        for part in 0..parts as i64 {
            let middle = start + (part as f64 + 0.5) * (end - start) / parts;
            let sums = self.days.entry(day(middle, offset)).or_default();
            for (sum, all) in sums.iter_mut().zip([seconds, mm, mm * weight]) {
                *sum += all / parts;
            }
        }
        let last = day(end, offset);
        let [.., finished, other, longest] = self.days.entry(last).or_default();
        *(if job["status"] == "completed" { finished } else { other }) += 1.0;
        *longest = longest.max(seconds);
        Some(last)
    }

    /// `{"since", "days": "day,seconds,mm,mg,finished,other,longest;..."}`, all whole numbers. As text a year takes 14 KB
    /// in memory, and as JSON numbers it took 200.
    pub fn value(self, today: i64) -> Value {
        let days = self.days.into_iter();
        let days = days.filter(|(day, _)| (today - DAYS + 1..=today).contains(day));
        let days = days.map(|(day, sums)| {
            let sums = sums.map(|sum| (sum.round() as i64).to_string());
            format!("{day},{}", sums.join(","))
        });
        json!({"since": self.since.unwrap_or(today), "days": days.collect::<Vec<_>>().join(";")})
    }
}

fn value_of<'a>(rows: &'a Rows, id: &str) -> Option<&'a Value> {
    rows.items.iter().find(|item| item.id == id)?.value.as_ref()
}

pub struct Stats {
    path: PathBuf,
    /// The group's file, which has this printer's ID.
    group: PathBuf,
    log: Log,
    rows: Mutex<Rows>,
    unsaved: AtomicBool,
}

impl Stats {
    pub fn open(path: PathBuf, group: PathBuf) -> Arc<Stats> {
        let saved = jobs::read_json(&path, MAX_FILE).unwrap_or_default();
        Arc::new(Stats {
            path,
            group,
            log: Log::default(),
            rows: Mutex::new(Rows::parse(&saved)),
            unsaved: AtomicBool::new(false),
        })
    }

    fn rows(&self) -> MutexGuard<'_, Rows> {
        self.rows.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    fn me(&self) -> String {
        share::Group::read(&self.group).me
    }

    /// Keep what this printer printed. Returns whether it's new.
    pub fn keep(&self, value: Value) -> bool {
        let me = self.me();
        let mut rows = self.rows();
        let new = value_of(&rows, &me) != Some(&value);
        if new {
            let Ok(()) = self.log.change(&mut *rows, Item::new(&me, Some(value)));
        }
        self.unsaved.fetch_or(new, Ordering::Relaxed);
        new
    }

    /// Save what is new. That waits for the end of a print here, as the group's prints end at any time. What a power cut
    /// loses comes from the others again.
    pub fn save(&self) {
        if self.unsaved.swap(false, Ordering::Relaxed) {
            let saved = self.rows().saved().to_string();
            let done = files::replace(&self.path, saved.as_bytes(), 0o600);
            self.unsaved.fetch_or(done.is_err(), Ordering::Relaxed);
        }
    }

    /// What `GET stats` answers. The page leaves out a printer that isn't in the group any more.
    pub fn json(&self) -> Value {
        let rows = self.rows();
        let printers = rows.items.iter().filter_map(|item| {
            let value = item.value.as_ref()?;
            Some(json!({"id": item.id, "since": value["since"], "days": value["days"]}))
        });
        json!({"printers": printers.collect::<Vec<_>>()})
    }
}

impl Owner for Arc<Stats> {
    fn changes(&self, log: Option<&str>, after: u64, limit: usize) -> Answer {
        let ask = share::Ask {
            log: log.unwrap_or("").to_string(),
            after: i64::try_from(after).unwrap_or(i64::MAX),
            limit: Some(limit),
        };
        let value = &mut |item: &Item| Ok(item.value.clone().unwrap_or_default());
        let Ok(page) = self.log.page(&*self.rows(), &self.me(), &ask, value);
        Ok(page)
    }

    fn take(&self, _from: &str, changes: Value) -> Answer {
        let me = self.me();
        let mut rows = self.rows();
        let mine = value_of(&rows, &me).cloned();
        let mut taken = 0;
        for change in changes.as_array().into_iter().flatten().filter_map(Change::parse) {
            let Ok(new) = self.log.take(&mut *rows, &me, &change, &mut |_, _| Ok(false));
            taken += u64::from(new);
        }
        // This printer's own from before its file was lost. What was made since goes after it.
        if let Some(mine) = mine.filter(|mine| value_of(&rows, &me) != Some(mine)) {
            let Ok(()) = self.log.change(&mut *rows, Item::new(&me, Some(mine)));
        }
        self.unsaved.fetch_or(taken > 0, Ordering::Relaxed);
        Ok(json!({"taken": taken, "waiting": 0}))
    }
}

#[cfg(test)]
mod tests {
    use super::super::group::tests::folder;
    use super::*;

    const TODAY: i64 = 20_000;
    const HOUR: i64 = 3600;

    /// A time by its hour in the day, as UTC has them.
    fn at(day: i64, hour: i64) -> i64 {
        day * DAY + hour * HOUR
    }

    fn printed(jobs: &[Value], mut offset: fn(i64) -> i64) -> Value {
        let mut printed = Printed::default();
        for job in jobs {
            printed.add(job, &mut offset);
        }
        printed.value(TODAY)
    }

    #[test]
    fn a_print_over_midnight_is_shared_out_and_counts_on_the_day_it_ended() {
        // From 18:00 to 06:00 at UTC-6, with an hour's pause.
        let job = json!({"start_time": at(TODAY, 0) as f64, "end_time": at(TODAY, 12) as f64, "status": "completed",
                         "print_duration": 11 * HOUR, "filament_used": 20_000.5,
                         "metadata": {"filament_total": 10_000.0, "filament_weight_total": 25.0}});
        assert_eq!(
            printed(&[job], |_| -6 * HOUR),
            json!({"since": TODAY - 1, "days": "19999,19800,10000,25001,0,0,0;20000,19800,10000,25001,1,0,39600"})
        );
    }

    #[test]
    fn a_day_whose_clock_changes_has_25_hours() {
        // From UTC-5 to UTC-6 at 02:00, in a print from midnight on for 30 hours.
        let offset = |time: i64| match time < at(TODAY - 1, 7) {
            true => -5 * HOUR,
            false => -6 * HOUR,
        };
        let job = json!({"start_time": at(TODAY - 1, 5), "end_time": at(TODAY - 1, 35), "status": "completed",
                         "print_duration": 30 * HOUR});
        assert_eq!(
            printed(&[job], offset)["days"],
            "19999,90000,0,0,0,0,0;20000,18000,0,0,1,0,108000"
        );
    }

    #[test]
    fn a_clock_that_is_set_during_a_print_moves_no_hours() {
        let job = |start: i64, end: i64| {
            json!({"start_time": start, "end_time": end, "total_duration": 5 * HOUR, "print_duration": 5 * HOUR,
                   "status": "completed"})
        };
        // Ten days behind at the start, then ahead of its end, and an end that hasn't come yet.
        let jobs = [
            job(at(TODAY - 10, 1), at(TODAY, 9)),
            job(at(TODAY, 20), at(TODAY, 12)),
            job(at(TODAY, 1), at(TODAY + 4000, 1)),
        ];
        assert_eq!(printed(&jobs, |_| 0)["days"], "20000,36000,0,0,2,0,18000");
    }

    #[test]
    fn what_a_job_lacks_is_made_up_for() {
        let job = |start: Value, end: Value, status: &str, seconds: Value, mm: Value, metadata: Value| {
            json!({"start_time": start, "end_time": end, "status": status, "print_duration": seconds,
                   "filament_used": mm, "metadata": metadata})
        };
        let none = || Value::Null;
        let jobs = [
            // Its day is too long ago, but it says since when prints are known.
            job(
                json!(at(TODAY - 365, 1)),
                json!(at(TODAY - 365, 2)),
                "completed",
                json!(HOUR),
                json!(9),
                none(),
            ),
            job(
                json!(at(TODAY - 364, 1)),
                json!(at(TODAY - 364, 2)),
                "completed",
                json!(HOUR),
                json!(1000),
                json!({}),
            ),
            job(
                json!(at(TODAY, 1)),
                json!(at(TODAY, 4)),
                "cancelled",
                json!(3 * HOUR),
                json!(1000),
                none(),
            ),
            // One that never ended, one that did nothing, one that runs, and one that isn't any.
            job(
                json!(at(TODAY, 5)),
                none(),
                "interrupted",
                json!(HOUR),
                none(),
                json!({"filament_total": 0, "filament_weight_total": 5}),
            ),
            job(
                json!(at(TODAY, 6)),
                json!(at(TODAY, 6)),
                "error",
                none(),
                none(),
                json!({"filament_total": null}),
            ),
            job(
                json!(at(TODAY, 7)),
                none(),
                "in_progress",
                json!(HOUR),
                json!(1000),
                none(),
            ),
            json!({}),
        ];
        assert_eq!(
            printed(&jobs, |_| 0),
            json!({"since": TODAY - 365, "days": "19636,3600,1000,2980,1,0,3600;20000,14400,1000,2980,0,3,10800"})
        );
        assert_eq!(printed(&[], |_| 0), json!({"since": TODAY, "days": ""}));
    }

    #[test]
    fn what_was_made_since_the_file_was_lost_goes_after_what_the_others_have() {
        let dir = folder("stats");
        let me = share::uuid();
        std::fs::write(dir.join("group.json"), json!({"id": me}).to_string()).unwrap();
        let stats = Stats::open(dir.join("print-stats.json"), dir.join("group.json"));
        let value = |hours: i64| json!({"since": 9, "days": format!("9,{0},0,0,1,0,{0}", hours * HOUR)});
        assert!(stats.keep(value(5)) && !stats.keep(value(5)));
        let before = json!([{"id": me, "order": 1_i64 << 40, "by": me, "deleted": false, "value": value(4)}]);
        assert_eq!(stats.take("", before).unwrap()["taken"], 1);
        let page = stats.changes(None, 0, 10).unwrap();
        assert_eq!(page["changes"][0]["value"], value(5));
        assert!(page["changes"][0]["order"].as_i64().unwrap() > 1 << 40);
        // The file has all of it.
        stats.save();
        let again = Stats::open(dir.join("print-stats.json"), dir.join("group.json"));
        assert_eq!(*again.rows(), *stats.rows());
    }
}
