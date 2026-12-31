//! Past prints for Prints' History tab, from Moonraker's history as VO UI's History page reads it
//! (`ui/src/state/history.ts`, `components/history/logic.ts`): the list, newest first and as far as the operator
//! scrolled, with only what a row and a print's page show, and the file's slicer data only for the print that is open.

use super::history_text;
use super::i18n::Language;
use super::job::FileMeta;
use super::{format, qbox, schedule};
use crate::gfx::color::Color;
use crate::screens::files::LIST_THUMB;
use crate::screens::print_setup::THUMB;
use crate::ui::widgets::Tone;
use serde_json::Value;

/// Jobs read at a time, as many as VO UI shows on a page.
pub const PAGE: usize = 25;
/// The most read at once when the list is read again.
pub const AGAIN_MOST: usize = 100;

/// A past print, about 300 B.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Past {
    pub job_id: String,
    pub filename: String,
    /// Moonraker's status: completed, cancelled, error, in_progress, klippy_shutdown, ...
    pub status: String,
    pub start_time: f64,
    pub end_time: Option<f64>,
    pub print_duration: f64,
    pub total_duration: f64,
    /// Millimetres.
    pub filament_used: f64,
    /// Moonraker's `exists`: the file printed is still in the G-code folder, unchanged since.
    pub exists: bool,
    /// The row's picture, under the G-code folder.
    pub picture: Option<String>,
}

impl Past {
    /// One job as `server.history.list`, `server.history.get_job`, and `notify_history_changed` carry it. A
    /// notification may leave `exists` out, and the job it carries is for a file being printed, which exists.
    pub fn parse(job: &Value) -> Option<Past> {
        let num = |key: &str| job[key].as_f64().filter(|n| n.is_finite());
        let filename = job["filename"].as_str().unwrap_or("").to_string();
        let meta = FileMeta::parse(&filename, &job["metadata"]);
        Some(Past {
            job_id: job["job_id"].as_str().filter(|id| !id.is_empty())?.to_string(),
            status: job["status"].as_str().unwrap_or("").to_string(),
            start_time: num("start_time").unwrap_or(0.0),
            end_time: num("end_time").filter(|end| *end > 0.0),
            print_duration: num("print_duration").unwrap_or(0.0),
            total_duration: num("total_duration").unwrap_or(0.0),
            filament_used: num("filament_used").unwrap_or(0.0),
            exists: job["exists"].as_bool().unwrap_or(true),
            picture: picture(&meta, LIST_THUMB),
            filename,
        })
    }

    pub fn running(&self) -> bool {
        matches!(self.status.as_str(), "in_progress" | "printing")
    }

    /// The file to print again: the one printed, still in the G-code folder. QIDI's power-loss copy outside it isn't
    /// one to start, as on Home.
    pub fn printable(&self) -> bool {
        self.exists && !self.filename.is_empty() && !self.filename.starts_with('/')
    }

    /// `statusLabel`.
    pub fn status_text(&self, language: Language) -> String {
        let status = if self.running() { "in_progress" } else { &self.status };
        history_text::find(language, &format!("history.status.{status}"), &[]).unwrap_or_else(|| {
            let text = status.replace('_', " ");
            let mut letters = text.chars();
            letters.next().map_or(String::new(), |first| first.to_uppercase().chain(letters).collect())
        })
    }

    /// `statusTone`.
    pub fn tone(&self) -> Tone {
        match self.status.as_str() {
            "completed" => Tone::Good,
            "in_progress" | "printing" => Tone::Accent,
            "cancelled" => Tone::Muted,
            "interrupted" | "klippy_shutdown" | "klippy_disconnect" => Tone::Warn,
            _ => Tone::Bad,
        }
    }
}

fn picture(meta: &FileMeta, size: u32) -> Option<String> {
    meta.thumbnail_for(size).map(|thumb| meta.thumbnail_path(thumb))
}

/// How a line of the file's slicer data reads.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Length,
    Weight,
    Mm,
    Temp,
    Duration,
    Time,
    Size,
    Text,
    /// Names by filament, separated by `;`, each said once.
    List,
    Colors,
}

/// The slicer data an open print shows, by Moonraker's metadata field, with VO UI's label, in the order of VO UI's
/// dialog. The dialog's other fields, such as profile versions, stay in VO UI.
pub const DETAILS: [(&str, &str, Kind); 16] = [
    ("object_height", "files.columns.object_height", Kind::Length),
    ("first_layer_height", "files.columns.first_layer_height", Kind::Mm),
    ("layer_height", "files.columns.layer_height", Kind::Mm),
    ("filament_name", "files.columns.filament_name", Kind::List),
    ("filament_colors", "files.columns.filament_colors", Kind::Colors),
    ("filament_type", "files.columns.filament_type", Kind::List),
    ("filament_total", "files.columns.filament_total", Kind::Length),
    ("filament_weight_total", "files.columns.filament_weight_total", Kind::Weight),
    ("nozzle_diameter", "files.columns.nozzle_diameter", Kind::Mm),
    ("slicer", "files.columns.slicer", Kind::Text),
    ("estimated_time", "files.columns.estimated_time", Kind::Duration),
    ("first_layer_bed_temp", "history.columns.first_layer_bed_temp", Kind::Temp),
    ("first_layer_extr_temp", "history.columns.first_layer_extr_temp", Kind::Temp),
    ("chamber_temp", "files.columns.chamber_temp", Kind::Temp),
    ("modified", "files.columns.modified", Kind::Time),
    ("size", "files.columns.size", Kind::Size),
];

#[derive(Clone, Debug, PartialEq)]
pub enum Detail {
    Number(f64),
    Text(String),
    Colors(Vec<Color>),
}

/// An open print's slicer data.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Details {
    /// The page's picture, under the G-code folder.
    pub picture: Option<String>,
    /// Places in [`DETAILS`] and their values, only those the file has.
    pub lines: Vec<(usize, Detail)>,
}

impl Details {
    pub fn parse(job: &Value) -> Details {
        let meta = &job["metadata"];
        let lines = DETAILS.iter().enumerate();
        Details {
            picture: picture(&FileMeta::parse(job["filename"].as_str().unwrap_or(""), meta), THUMB),
            lines: lines.filter_map(|(i, (key, _, kind))| Some((i, detail(meta, key, *kind)?))).collect(),
        }
    }
}

fn detail(meta: &Value, key: &str, kind: Kind) -> Option<Detail> {
    let value = &meta[key];
    match kind {
        Kind::Colors => {
            let colors = colors(meta);
            (!colors.is_empty()).then_some(Detail::Colors(colors))
        }
        Kind::List => {
            let mut names: Vec<String> = Vec::new();
            let listed: Vec<String> = match value {
                // A list can come as JSON text, as `stringArray` reads it.
                Value::String(s) => {
                    serde_json::from_str(s).unwrap_or_else(|_| s.split(';').map(String::from).collect())
                }
                Value::Array(a) => a.iter().filter_map(Value::as_str).map(String::from).collect(),
                _ => return None,
            };
            for name in listed.iter().map(|name| name.trim().trim_matches('"')).filter(|name| !name.is_empty()) {
                if !names.iter().any(|n| n == name) {
                    names.push(name.to_string());
                }
            }
            (!names.is_empty()).then(|| Detail::Text(names.join(", ")))
        }
        Kind::Text => value.as_str().filter(|s| !s.trim().is_empty()).map(|s| Detail::Text(s.trim().to_string())),
        // QIDI's Moonraker gives some numbers as text ("layer_height": "0.25").
        _ => {
            value.as_f64().or_else(|| value.as_str()?.trim().parse().ok()).filter(|n| n.is_finite()).map(Detail::Number)
        }
    }
}

/// `jobColors`: the file's filament colors, or QIDI's preset colors for the filaments it uses.
fn colors(meta: &Value) -> Vec<Color> {
    let list = |key: &str| meta[key].as_array().filter(|a| !a.is_empty());
    if let Some(own) = list("filament_colors") {
        return own.iter().filter_map(qbox::color).collect();
    }
    let Some(preset) = list("preset_colours") else { return Vec::new() };
    match meta["used_extruders"].as_array() {
        Some(used) => used.iter().filter_map(|i| qbox::color(preset.get(i.as_u64()? as usize)?)).collect(),
        None => preset.iter().filter_map(qbox::color).collect(),
    }
}

/// A line's value as VO UI words it (`cellText`). Colors are drawn instead.
pub fn detail_text(kind: Kind, value: &Detail, now: f64, twelve: bool, language: Language) -> String {
    let n = match value {
        Detail::Text(text) => return text.clone(),
        Detail::Colors(_) => return String::new(),
        Detail::Number(n) => *n,
    };
    match kind {
        Kind::Length => format::length(n, language),
        Kind::Weight => format::weight(n, language),
        Kind::Mm => format!("{n} {}", if language == Language::Russian { "мм" } else { "mm" }),
        Kind::Temp => format!("{n} °C"),
        Kind::Duration => format::duration(n, language),
        Kind::Time => schedule::past_text(n, now, twelve, language),
        Kind::Size => format::size(n.max(0.0) as u64),
        Kind::Text | Kind::List | Kind::Colors => n.to_string(),
    }
}

/// Why the list couldn't be read.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Fault {
    /// Moonraker's history component isn't loaded.
    NoComponent,
    /// Moonraker's own words.
    Message(String),
}

/// The list, held only while the tab shows.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct History {
    /// Newest first, as far as it was read.
    pub jobs: Vec<Past>,
    /// The first jobs were read.
    pub read: bool,
    /// The oldest job is among them.
    pub end: bool,
    pub fault: Option<Fault>,
}

impl History {
    /// Takes the newest jobs, `asked` of them at most, in place of any before.
    pub fn begin(&mut self, page: &Value, asked: usize) {
        let jobs = page["jobs"].as_array().map(Vec::as_slice).unwrap_or(&[]);
        self.jobs = jobs.iter().filter_map(Past::parse).collect();
        self.read = true;
        self.end = jobs.len() < asked;
    }

    /// Takes the jobs after those held, asked for from the last one held. False when that isn't the first of the
    /// answer: Moonraker tells nobody of a job another screen deleted, so the list has moved and is read again.
    pub fn more(&mut self, page: &Value, asked: usize) -> bool {
        let jobs = page["jobs"].as_array().map(Vec::as_slice).unwrap_or(&[]);
        let first = jobs.first().and_then(|job| job["job_id"].as_str());
        if first.is_none() || first != self.jobs.last().map(|job| job.job_id.as_str()) {
            return false;
        }
        self.jobs.extend(jobs[1..].iter().filter_map(Past::parse));
        self.end = jobs.len() < asked;
        true
    }

    /// A job Moonraker says was added or finished. True when it's new, and so first.
    pub fn put(&mut self, job: Past) -> bool {
        match self.jobs.iter_mut().find(|j| j.job_id == job.job_id) {
            Some(old) => *old = job,
            None => {
                self.jobs.insert(0, job);
                return true;
            }
        }
        false
    }

    pub fn remove(&mut self, id: &str) {
        self.jobs.retain(|job| job.job_id != id);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn job(id: usize) -> Value {
        json!({"job_id": format!("{id:06X}"), "filename": format!("part{id}.gcode"), "status": "completed", "start_time": id})
    }

    fn page(ids: impl Iterator<Item = usize>) -> Value {
        json!({"jobs": ids.map(job).collect::<Vec<_>>()})
    }

    fn ids(h: &History) -> Vec<String> {
        h.jobs.iter().map(|j| j.job_id.clone()).collect()
    }

    #[test]
    fn pages_join_at_the_last_job_held() {
        let mut h = History::default();
        h.begin(&page((6..=30).rev()), PAGE);
        assert!(h.read && !h.end && h.jobs.len() == PAGE);
        assert!(h.more(&page((1..=6).rev()), PAGE + 1));
        assert!(h.end && h.jobs.len() == 30);
        assert_eq!(h.jobs.last().unwrap().filename, "part1.gcode");
    }

    #[test]
    fn a_list_changed_elsewhere_isnt_joined() {
        let mut h = History::default();
        h.begin(&page((6..=30).rev()), PAGE);
        let before = ids(&h);
        // Another screen deleted a job, so every place moved up by one.
        assert!(!h.more(&page((1..=5).rev()), PAGE + 1));
        assert!(!h.more(&json!({"jobs": []}), PAGE + 1));
        assert_eq!(ids(&h), before);
    }

    #[test]
    fn a_finished_job_takes_its_own_place_and_a_new_one_comes_first() {
        let mut h = History::default();
        h.begin(&page((1..=3).rev()), PAGE);
        assert!(h.end);
        let mut done = job(3);
        done["status"] = json!("cancelled");
        assert!(!h.put(Past::parse(&done).unwrap()));
        assert_eq!((h.jobs.len(), h.jobs[0].status.as_str()), (3, "cancelled"));
        assert!(h.put(Past::parse(&job(4)).unwrap()));
        h.remove("000002");
        assert_eq!(ids(&h), ["000004", "000003", "000001"]);
    }

    #[test]
    fn a_job_reads_as_vo_ui_shows_it() {
        let past = Past::parse(&json!({
            "job_id": "0000A1", "filename": "USB/clip.gcode", "status": "klippy_shutdown", "start_time": 10.0,
            "end_time": null, "print_duration": 60.0, "exists": false,
            "metadata": {"thumbnails": [
                {"width": 48, "height": 48, "relative_path": ".thumbs/clip-48x48.png"},
                {"width": 300, "height": 300, "relative_path": ".thumbs/clip-300x300.png"}
            ]}
        }))
        .unwrap();
        assert_eq!(past.picture.as_deref(), Some("USB/.thumbs/clip-48x48.png"));
        assert_eq!((past.end_time, past.exists, past.printable()), (None, false, false));
        assert_eq!((past.status_text(Language::English).as_str(), past.tone()), ("Klippy shutdown", Tone::Warn));
        let other = Past { status: "gone_wrong".into(), ..Past::default() };
        assert_eq!((other.status_text(Language::French).as_str(), other.tone()), ("Gone wrong", Tone::Bad));
        assert!(Past::parse(&json!({"filename": "a.gcode"})).is_none(), "nothing to open or delete it by");
        let copy = Past { filename: "/home/qidi/printer_data/.cache/a.gcode".into(), exists: true, ..Past::default() };
        assert!(!copy.printable());
    }

    #[test]
    fn details_keep_only_what_the_file_says() {
        let d = Details::parse(&json!({"filename": "a.gcode", "metadata": {
            "layer_height": "0.25", "filament_type": "PLA;PETG;PLA", "filament_name": "[\"QIDI PLA\", \"QIDI PETG\"]",
            "preset_colours": ["#112233", "#445566", "#778899"], "used_extruders": [2, 0], "filament_total": 6210.4,
            "estimated_time": 3900, "slicer": "", "nozzle_diameter": null
        }}));
        let shown: Vec<(&str, String)> = d
            .lines
            .iter()
            .map(|(i, value)| (DETAILS[*i].0, detail_text(DETAILS[*i].2, value, 0.0, false, Language::English)))
            .collect();
        let want = [
            ("layer_height", "0.25 mm"),
            ("filament_name", "QIDI PLA, QIDI PETG"),
            ("filament_colors", ""),
            ("filament_type", "PLA, PETG"),
            ("filament_total", "6.21 m"),
            ("estimated_time", "1 h 05 m"),
        ];
        assert_eq!(shown, want.map(|(key, text)| (key, text.to_string())));
        assert_eq!(d.lines[2].1, Detail::Colors(vec![Color::hex(0x778899), Color::hex(0x112233)]));
        assert_eq!(d.picture, None);
    }
}
