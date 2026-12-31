//! Oiling the X and Y rods and greasing the Z screws: Valve Oil's Klipper module `vo_lubricate`, as VO UI reads it
//! (`ui/src/state/lubricate.ts`). `VO_LUBRICATE` gets the printer ready for a job and then makes its moves, one for each
//! command, and the status has the job, the move that runs and the one that comes next, what each has covered, and when
//! each was last done and is due. The wording is VO UI's own (`ui/src/i18n/locales/<language>/lubricate.json`), read as
//! `queue_text` reads the queue's.

use super::bed_dry;
use super::commands::Call;
use super::i18n::Language;
use super::printer::Printer;
use super::queue_text::{fill, flatten, form, Table};
use serde_json::{json, Value};
use std::cell::OnceCell;

/// The Klipper object.
pub const OBJECT: &str = "vo_lubricate";
/// The temperature from which a job says the nozzle or the bed is hot, in °C.
pub const HOT: f64 = 50.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Job {
    Rods,
    Screws,
}

pub const JOBS: [Job; 2] = [Job::Rods, Job::Screws];

impl Job {
    /// The job as `vo_lubricate` and the wording name it.
    pub fn name(self) -> &'static str {
        match self {
            Job::Rods => "rods",
            Job::Screws => "screws",
        }
    }

    pub fn parse(name: &str) -> Option<Job> {
        JOBS.into_iter().find(|job| job.name() == name)
    }

    /// The reminder's choices in days, but for never, which is 0.
    pub fn reminders(self) -> [u64; 3] {
        match self {
            Job::Rods => [14, 28, 60],
            Job::Screws => [30, 60, 90],
        }
    }

    /// The message at `key` for this job, such as `title`.
    pub fn text(self, language: Language, key: &str) -> String {
        text(language, &format!("{}.{key}", self.name()), &[])
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Move {
    Ready,
    Spread,
    Down,
    Up,
}

impl Move {
    fn parse(name: &str) -> Option<Move> {
        Some(match name {
            "ready" => Move::Ready,
            "spread" => Move::Spread,
            "down" => Move::Down,
            "up" => Move::Up,
            _ => return None,
        })
    }

    /// Its button's label.
    pub fn label(self, language: Language) -> String {
        let key = match self {
            Move::Ready => "get_ready",
            Move::Spread => "rods.spread",
            Move::Down => "screws.down",
            Move::Up => "screws.up",
        };
        text(language, key, &[])
    }
}

/// When a job was last done, in epoch seconds, how often it's due, and whether Undo takes the last date back.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Record {
    pub done: Option<f64>,
    pub days: u64,
    pub due: bool,
    pub undo: bool,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Status {
    /// The job a move runs for, or the printer is ready for.
    pub job: Option<Job>,
    pub moving: Option<Move>,
    pub stopping: bool,
    /// The move that comes next once the printer is ready.
    pub next: Option<Move>,
    /// What the job's moves have covered of X, Y, and Z.
    pub covered: [Option<(f64, f64)>; 3],
    pub rods: Record,
    pub screws: Record,
}

impl Status {
    pub fn record(&self, job: Job) -> Record {
        match job {
            Job::Rods => self.rods,
            Job::Screws => self.screws,
        }
    }

    /// The move a job offers now: getting ready, unless the printer is ready for it.
    pub fn next_move(&self, job: Job) -> Move {
        self.next.filter(|_| self.job == Some(job)).unwrap_or(Move::Ready)
    }

    /// What to show as covered on a job's picture, once its own moves run or are done. Getting ready moves the bed too,
    /// which greases nothing.
    pub fn film(&self, job: Job) -> [Option<(f64, f64)>; 3] {
        let own = self.job == Some(job) || self.record(job).undo;
        if own && self.moving != Some(Move::Ready) {
            self.covered
        } else {
            [None; 3]
        }
    }
}

fn read_record(v: &Value) -> Record {
    Record {
        done: v["done"].as_f64(),
        days: v["days"].as_u64().unwrap_or(0),
        due: v["due"] == true,
        undo: v["undo"] == true,
    }
}

/// `vo_lubricate`'s status, or None on a printer without it.
pub fn read(p: &Printer) -> Option<Status> {
    let v = p.status.get(OBJECT)?;
    let name = |field: &str| v[field].as_str();
    let range = |axis: &str| Some((v["covered"][axis][0].as_f64()?, v["covered"][axis][1].as_f64()?));
    Some(Status {
        job: name("job").and_then(Job::parse),
        moving: name("moving").and_then(Move::parse),
        stopping: v["stopping"] == true,
        next: name("next").and_then(Move::parse),
        covered: [range("x"), range("y"), range("z")],
        rods: read_record(&v["rods"]),
        screws: read_record(&v["screws"]),
    })
}

/// Whether the jobs are offered: between prints, and not while filament dries on the bed.
pub fn offered(p: &Printer) -> bool {
    p.status.contains_key(OBJECT) && !p.job_active() && !bed_dry::drying(p)
}

/// The job Home reminds of, the rods first.
pub fn due(p: &Printer) -> Option<(Job, Record)> {
    let status = read(p).filter(|_| offered(p))?;
    JOBS.into_iter().map(|job| (job, status.record(job))).find(|(_, record)| record.due)
}

/// `VO_LUBRICATE`: a job's next move.
pub fn run(job: Job, step: Move) -> Call {
    let step = match step {
        Move::Ready => "",
        Move::Spread => " MOVE=spread",
        Move::Down => " MOVE=down",
        Move::Up => " MOVE=up",
    };
    Call::gcode(format!("VO_LUBRICATE JOB={}{step}", job.name()))
}

/// Stop: Klipper's webhook, since the running move holds Klipper's G-code lock.
pub fn stop() -> Call {
    Call { method: "printer.vo_lubricate.stop", params: json!({}) }
}

/// A change to a job's record, as `VO_LUBRICATE_RECORD` takes it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Change {
    /// Already oiled, or already greased.
    Done,
    Undo,
    /// Not this time.
    Skip,
    /// How often to remind, in days, or 0 for never.
    Every(u64),
}

pub fn record(job: Job, change: Change) -> Call {
    let change = match change {
        Change::Done => String::new(),
        Change::Undo => " UNDO=1".into(),
        Change::Skip => " SKIP=1".into(),
        Change::Every(days) => format!(" EVERY={days}"),
    };
    Call::gcode(format!("VO_LUBRICATE_RECORD JOB={}{change}", job.name()))
}

fn source(language: Language) -> &'static str {
    match language {
        Language::English => include_str!("../../../../../ui/src/i18n/locales/en/lubricate.json"),
        Language::Russian => include_str!("../../../../../ui/src/i18n/locales/ru/lubricate.json"),
        Language::Hungarian => include_str!("../../../../../ui/src/i18n/locales/hu/lubricate.json"),
        Language::Chinese => include_str!("../../../../../ui/src/i18n/locales/zh/lubricate.json"),
        Language::Japanese => include_str!("../../../../../ui/src/i18n/locales/ja/lubricate.json"),
        Language::French => include_str!("../../../../../ui/src/i18n/locales/fr/lubricate.json"),
    }
}

thread_local! {
    static TABLES: [OnceCell<Table>; 6] = const { [const { OnceCell::new() }; 6] };
}

fn with<R>(language: Language, read: impl FnOnce(&Table) -> R) -> R {
    TABLES.with(|tables| {
        read(tables[language as usize].get_or_init(|| {
            let mut table = Table::new();
            flatten(serde_json::from_str(source(language)).unwrap_or_default(), "", &mut table);
            table
        }))
    })
}

/// The message at `key`, with its `{{values}}` from `vars`. A key that isn't there shows itself, as in VO UI.
pub fn text(language: Language, key: &str, vars: &[(&str, &str)]) -> String {
    with(language, |table| fill(table.get(key).map_or(key, String::as_str), vars))
}

fn plural(language: Language, key: &str, count: u64) -> String {
    with(language, |table| {
        let of = |form: &str| table.get(&format!("{key}_{form}"));
        let message = of(form(language, count)).or_else(|| of("other"));
        fill(message.map_or(key, String::as_str), &[("count", &count.to_string())])
    })
}

/// How long ago a job was done: today, in days up to two weeks, then in weeks.
fn age(done: f64, now: f64, language: Language) -> String {
    let days = ((now - done) / 86400.0).floor().max(0.0);
    match days as u64 {
        0 => text(language, "age.today", &[]),
        days if days < 14 => plural(language, "age.days", days),
        _ => plural(language, "age.weeks", (days / 7.0).round() as u64),
    }
}

/// When a job was last done, for the job and Control's tab.
pub fn last_done(job: Job, record: &Record, now: f64, language: Language) -> String {
    match record.done {
        Some(done) => text(language, &format!("{}.last", job.name()), &[("age", &age(done, now, language))]),
        None => text(language, "no_date", &[]),
    }
}

/// Home's line for a due job.
pub fn due_text(job: Job, record: &Record, now: f64, language: Language) -> String {
    match record.done {
        Some(done) => text(language, &format!("{}.home", job.name()), &[("age", &age(done, now, language))]),
        None => job.text(language, "due"),
    }
}

/// How often a job's reminder comes.
pub fn every(days: u64, language: Language) -> String {
    match days {
        0 => super::i18n::text(language, "Never").into(),
        days if days % 7 == 0 => plural(language, "every_weeks", days / 7),
        days => plural(language, "every_months", (days as f64 / 30.0).round() as u64),
    }
}

/// What a job says while the nozzle or the bed is hot, where hands are about to go.
pub fn hot_text(p: &Printer, language: Language) -> Option<String> {
    let says: Vec<String> = [("extruder", "hot_nozzle"), ("heater_bed", "hot_bed")]
        .into_iter()
        .filter_map(|(heater, key)| {
            let temp = p.num(heater, "temperature").map(f64::round).filter(|temp| *temp >= HOT)?;
            Some(text(language, key, &[("temp", &format!("{temp:.0}"))]))
        })
        .collect();
    (!says.is_empty()).then(|| says.join(" "))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn printer(status: Value) -> Printer {
        let mut p = Printer::default();
        p.merge(&json!({"print_stats": {"state": "standby"}, OBJECT: status}));
        p
    }

    #[test]
    fn the_next_move_is_getting_ready_unless_the_printer_is_ready_for_that_job() {
        let status = read(&printer(json!({"job": "screws", "moving": null, "next": "down"}))).unwrap();
        assert_eq!(status.next_move(Job::Screws), Move::Down);
        assert_eq!(status.next_move(Job::Rods), Move::Ready);
        assert!(read(&Printer::default()).is_none());
    }

    #[test]
    fn the_rods_come_first_when_both_are_due_and_nothing_is_during_a_print() {
        let mut p = printer(json!({"rods": {"due": true, "days": 28}, "screws": {"due": true, "days": 90}}));
        assert_eq!(due(&p).unwrap().0, Job::Rods);
        p.merge(&json!({OBJECT: {"rods": {"due": false, "days": 28}}}));
        assert_eq!(due(&p).unwrap().0, Job::Screws);
        p.merge(&json!({"print_stats": {"state": "paused"}}));
        assert_eq!(due(&p), None);
        p.merge(&json!({"print_stats": {"state": "complete"}}));
        assert!(due(&p).is_some());
        p.merge(&json!({"vo_bed_dry": {"end_time": 1.0}}));
        assert_eq!(due(&p), None);
    }

    #[test]
    fn what_was_covered_shows_for_its_own_job_and_not_while_getting_ready() {
        let covered = json!({"x": [0.0, 100.0], "y": null, "z": null});
        let shown = |job: Value, moving: Value, undo: bool| {
            let v = json!({"job": job, "moving": moving, "covered": covered.clone(), "rods": {"undo": undo}});
            read(&printer(v)).unwrap().film(Job::Rods)[0]
        };
        assert_eq!(shown(json!("rods"), json!("spread"), false), Some((0.0, 100.0)));
        assert_eq!(shown(json!("rods"), json!("ready"), false), None);
        assert_eq!(shown(json!("screws"), json!("down"), false), None);
        assert_eq!(shown(json!(null), json!(null), true), Some((0.0, 100.0)), "kept while Undo is offered");
    }

    #[test]
    fn commands_match_vo_ui() {
        assert_eq!(run(Job::Rods, Move::Ready), Call::gcode("VO_LUBRICATE JOB=rods".into()));
        assert_eq!(run(Job::Screws, Move::Up), Call::gcode("VO_LUBRICATE JOB=screws MOVE=up".into()));
        assert_eq!(record(Job::Rods, Change::Done), Call::gcode("VO_LUBRICATE_RECORD JOB=rods".into()));
        assert_eq!(record(Job::Rods, Change::Every(0)), Call::gcode("VO_LUBRICATE_RECORD JOB=rods EVERY=0".into()));
        assert_eq!(stop().method, "printer.vo_lubricate.stop");
    }

    #[test]
    fn the_wording_is_vo_uis() {
        let day = 86400.0;
        let done = |days: f64| Record { done: Some(1000.0 * day - days * day), ..Record::default() };
        let said = |days: f64, language| last_done(Job::Rods, &done(days), 1000.0 * day, language);
        let en = Language::English;
        assert_eq!(said(0.5, en), "Last oiled today");
        assert_eq!(said(-3.0, en), "Last oiled today", "a clock set back");
        assert_eq!(said(1.0, en), "Last oiled 1 day ago");
        assert_eq!(said(13.0, en), "Last oiled 13 days ago");
        assert_eq!(said(35.0, en), "Last oiled 5 weeks ago");
        assert_eq!(last_done(Job::Screws, &Record::default(), 0.0, en), "No date recorded");
        assert_eq!(due_text(Job::Rods, &Record::default(), 0.0, en), "The rods may need oil");
        assert_eq!(
            (every(28, en), every(90, en), every(0, en)),
            ("Every 4 weeks".into(), "Every 3 months".into(), "Never".into())
        );
        assert_eq!(every(28, Language::Russian), "Каждые 4 недели");
        for language in
            [Language::Russian, Language::French, Language::Hungarian, Language::Chinese, Language::Japanese]
        {
            for key in ["tab", "get_ready", "plate_yes", "hands", "reminder", "undo", "rods.spread", "screws.how"] {
                assert_ne!(text(language, key, &[]), key, "{language:?}");
            }
        }
    }
}
