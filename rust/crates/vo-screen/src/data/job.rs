//! The print: its state and progress as VO UI's `state/job.ts` reads them, the file's slicer metadata, and the last
//! finished print from Moonraker's history.

use super::printer::Printer;
use serde_json::Value;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JobState {
    Standby,
    Printing,
    Paused,
    Complete,
    Cancelled,
    Error,
}

impl JobState {
    pub fn parse(s: &str) -> JobState {
        match s {
            "printing" => JobState::Printing,
            "paused" => JobState::Paused,
            "complete" => JobState::Complete,
            "cancelled" => JobState::Cancelled,
            "error" => JobState::Error,
            _ => JobState::Standby,
        }
    }

    pub fn active(self) -> bool {
        matches!(self, JobState::Printing | JobState::Paused)
    }
}

/// `useJob`.
#[derive(Clone, Debug, PartialEq)]
pub struct Job {
    pub state: JobState,
    pub filename: String,
    pub print_duration: f64,
    pub total_duration: f64,
    /// Millimetres of filament used.
    pub filament_used: f64,
    pub current_layer: Option<u32>,
    pub total_layers: Option<u32>,
    pub file_progress: f64,
    pub display_progress: f64,
    pub speed_factor: f64,
    pub extrude_factor: f64,
}

impl Job {
    pub fn read(p: &Printer) -> Job {
        let layer = |field: &str| p.get("print_stats", "info").get(field).and_then(Value::as_u64).map(|v| v as u32);
        Job {
            state: JobState::parse(p.text("print_stats", "state")),
            filename: p.text("print_stats", "filename").to_string(),
            print_duration: p.num("print_stats", "print_duration").unwrap_or(0.0),
            total_duration: p.num("print_stats", "total_duration").unwrap_or(0.0),
            filament_used: p.num("print_stats", "filament_used").unwrap_or(0.0),
            current_layer: layer("current_layer"),
            total_layers: layer("total_layer"),
            file_progress: p.num("virtual_sdcard", "progress").unwrap_or(0.0),
            display_progress: p.num("display_status", "progress").unwrap_or(0.0),
            speed_factor: p.num("gcode_move", "speed_factor").unwrap_or(1.0),
            extrude_factor: p.num("gcode_move", "extrude_factor").unwrap_or(1.0),
        }
    }

    /// `jobProgress`: QIDI's M73 display progress when the slicer sends it, else the file position.
    pub fn progress(&self) -> f64 {
        if self.display_progress > 0.0 {
            self.display_progress
        } else {
            self.file_progress
        }
    }

    /// `remainingSeconds`: the slicer's estimate early on, blended into the file-based extrapolation by progress.
    pub fn remaining(&self, meta: Option<&FileMeta>) -> Option<f64> {
        let p = self.progress();
        let t = self.print_duration;
        let slicer = meta.and_then(|m| m.estimated_time).filter(|e| *e > 0.0).map(|e| (e - t).max(0.0));
        let file = (p > 0.02 && t > 60.0).then(|| t / p - t);
        match (slicer, file) {
            (None, file) => file,
            (slicer, None) => slicer,
            (Some(s), Some(f)) => {
                let w = ((p - 0.05) / 0.45).clamp(0.0, 1.0);
                Some(s * (1.0 - w) + f * w)
            }
        }
    }

    /// How far up the part the print is, 0 to 1: layers when the file reports them, else progress.
    pub fn height_fraction(&self) -> f64 {
        match (self.current_layer, self.total_layers) {
            (Some(c), Some(t)) if t > 0 => (c as f64 / t as f64).clamp(0.0, 1.0),
            _ => self.progress().clamp(0.0, 1.0),
        }
    }
}

/// A thumbnail the slicer put in the file.
#[derive(Clone, Debug, PartialEq)]
pub struct Thumbnail {
    pub width: u32,
    pub height: u32,
    /// Relative to the G-code file's folder.
    pub relative_path: String,
}

/// The slicer metadata Moonraker read from a file (`server.files.metadata`).
#[derive(Clone, Debug, PartialEq, Default)]
pub struct FileMeta {
    pub filename: String,
    pub estimated_time: Option<f64>,
    /// Millimetres.
    pub filament_total: Option<f64>,
    /// Grams.
    pub filament_weight_total: Option<f64>,
    /// Grams by tool, where Moonraker says them.
    pub filament_weights: Vec<Option<f64>>,
    pub layer_height: Option<f64>,
    /// The nozzle size it was sliced for, in mm.
    pub nozzle: Option<f64>,
    pub filament_type: Option<String>,
    pub thumbnails: Vec<Thumbnail>,
    /// The slicer that wrote the file ("OrcaSlicer").
    pub slicer: Option<String>,
    /// Each filament's type by its number in the slicer project, empty where unknown (`filament_type` split).
    pub filament_types: Vec<String>,
    /// Each filament's color by its number (`preset_colours`, else `filament_colors`, else `extruder_colors`).
    pub filament_colors: Vec<String>,
    /// The tools the print uses, when the file names them (`used_extruders`, else `referenced_tools`).
    pub tools: Vec<u32>,
    /// When the file was last written, as Moonraker gives it.
    pub modified: Option<f64>,
    /// What each plate of a `.3mf` with several prints, by its number (`vo_plates`). The rest is the first one's.
    pub plates: Vec<(u64, FileMeta)>,
    /// What they print together, for [`FileMeta::whole`].
    pub together: Option<Box<FileMeta>>,
}

impl FileMeta {
    pub fn parse(filename: &str, v: &Value) -> FileMeta {
        // QIDI's Moonraker gives some numbers as strings ("layer_height": "0.25").
        let num = |k: &str| {
            let field = v.get(k)?;
            field.as_f64().or_else(|| field.as_str()?.trim().parse().ok()).filter(|n: &f64| n.is_finite() && *n >= 0.0)
        };
        let filament_type = v.get("filament_type").and_then(|t| match t {
            Value::String(s) => Some(s.clone()),
            Value::Array(a) => a.first().and_then(Value::as_str).map(String::from),
            _ => None,
        });
        let thumbnails = v
            .get("thumbnails")
            .and_then(Value::as_array)
            .map(|a| {
                a.iter()
                    .filter_map(|t| {
                        Some(Thumbnail {
                            width: t.get("width")?.as_u64()? as u32,
                            height: t.get("height")?.as_u64()? as u32,
                            relative_path: t.get("relative_path")?.as_str()?.to_string(),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default();
        let present = |k: &str| v.get(k).filter(|x| !x.is_null());
        let list = |field: &Value| -> Vec<String> {
            match field {
                Value::String(s) => s.split(';').map(|x| x.trim().to_string()).collect(),
                Value::Array(a) => a.iter().map(|x| x.as_str().map_or_else(|| x.to_string(), String::from)).collect(),
                _ => Vec::new(),
            }
        };
        let filament_colors = ["preset_colours", "filament_colors", "extruder_colors"]
            .iter()
            .find_map(|k| present(k))
            .map(list)
            .unwrap_or_default();
        let mut tools: Vec<u32> = Vec::new();
        let listed = present("used_extruders").or_else(|| present("referenced_tools"));
        for t in listed.and_then(Value::as_array).into_iter().flatten().filter_map(Value::as_u64) {
            if !tools.contains(&(t as u32)) {
                tools.push(t as u32);
            }
        }
        let plates: Vec<(u64, FileMeta)> = present("vo_plates")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(|plate| {
                let index = plate["index"].as_u64()?;
                Some((index, FileMeta::parse(filename, &vo_common::plates::metadata_of(v, index)?)))
            })
            .collect();
        let mut meta = FileMeta {
            plates,
            together: None,
            modified: num("modified"),
            slicer: v.get("slicer").and_then(Value::as_str).map(str::trim).filter(|s| !s.is_empty()).map(String::from),
            filament_types: v.get("filament_type").map(list).unwrap_or_default(),
            filament_colors,
            tools,
            filename: filename.to_string(),
            estimated_time: num("estimated_time"),
            filament_total: num("filament_total"),
            filament_weight_total: num("filament_weight_total"),
            filament_weights: v["filament_weights"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|w| w.as_f64().filter(|g| g.is_finite() && *g >= 0.0))
                .collect(),
            layer_height: num("layer_height"),
            nozzle: num("nozzle_diameter"),
            // "PLA;PLA" from multi-filament projects reads as its first type.
            filament_type: filament_type
                .map(|t| t.split(';').next().unwrap_or("").trim().to_string())
                .filter(|t| !t.is_empty()),
            thumbnails,
        };
        if meta.plates.len() > 1 {
            meta.together = Some(Box::new(meta.all_plates()));
        }
        meta
    }

    /// What the plate Klipper's `print_stats.plateindex` names prints: the file's own metadata, but for a `.3mf` with
    /// several plates.
    pub fn plate(&self, index: &str) -> &FileMeta {
        let index = index.parse::<u64>().ok();
        self.plates.iter().find(|(i, _)| Some(*i) == index).map_or(self, |(_, plate)| plate)
    }

    /// `metaOfPlates`: what every plate of the file prints together, for a print of the whole file.
    pub fn whole(&self) -> &FileMeta {
        self.together.as_deref().unwrap_or(self)
    }

    fn all_plates(&self) -> FileMeta {
        let own = FileMeta { plates: Vec::new(), ..self.clone() };
        let plates = || self.plates.iter().map(|(_, plate)| plate);
        let sum = |field: fn(&FileMeta) -> Option<f64>| plates().map(field).sum::<Option<f64>>();
        let mut tools: Vec<u32> = plates().flat_map(|plate| plate.tools.iter().copied()).collect();
        tools.sort_unstable();
        tools.dedup();
        let most = plates().map(|plate| plate.filament_weights.len()).max().unwrap_or(0);
        let known = plates().all(|plate| !plate.filament_weights.is_empty());
        let grams = |tool: usize| plates().map(|p| p.filament_weights.get(tool).copied().unwrap_or(Some(0.0))).sum();
        FileMeta {
            estimated_time: sum(|plate| plate.estimated_time),
            filament_total: sum(|plate| plate.filament_total),
            filament_weight_total: sum(|plate| plate.filament_weight_total),
            tools,
            filament_weights: (0..if known { most } else { 0 }).map(grams).collect(),
            ..own
        }
    }

    /// The thumbnail best for drawing `size` pixels square: the smallest at least that big, else the largest.
    pub fn thumbnail_for(&self, size: u32) -> Option<&Thumbnail> {
        let big_enough =
            self.thumbnails.iter().filter(|t| t.width.min(t.height) >= size).min_by_key(|t| t.width * t.height);
        big_enough.or_else(|| self.thumbnails.iter().max_by_key(|t| t.width * t.height))
    }

    /// The thumbnail's path under the G-code folder. Moonraker gives it from the file's folder, except that QIDI's
    /// Moonraker gives a `.3mf`'s from the G-code folder itself (`.thumbs/USB/part.gcode/plate_1.png` for
    /// `USB/part.gcode.3mf`).
    pub fn thumbnail_path(&self, thumb: &Thumbnail) -> String {
        if self.filename.to_ascii_lowercase().ends_with(".3mf") {
            return thumb.relative_path.clone();
        }
        match self.filename.rsplit_once('/') {
            Some((dir, _)) => format!("{dir}/{}", thumb.relative_path),
            None => thumb.relative_path.clone(),
        }
    }
}

/// What a print of one plate is known by where its file's path is asked for, such as its picture's: the path, and the
/// plate behind a character no file name has. A file with one plate goes by its path alone.
pub fn print_key(file: &str, plate: Option<u64>) -> String {
    plate.map_or_else(|| file.to_string(), |plate| format!("{file}\0{plate}"))
}

/// The path and the plate in a [`print_key`], the plate as Klipper's `print_stats` says it, "" for none.
pub fn split_key(key: &str) -> (&str, &str) {
    key.split_once('\0').unwrap_or((key, ""))
}

/// A print in Moonraker's history.
#[derive(Clone, Debug, PartialEq)]
pub struct PastJob {
    /// Moonraker's job ID, for the power-loss resume's Discard.
    pub job_id: String,
    pub filename: String,
    /// Moonraker's status: completed, cancelled, error, klippy_shutdown, interrupted, ...
    pub status: String,
    pub end_time: Option<f64>,
    pub print_duration: f64,
    pub meta: FileMeta,
    /// Moonraker's `exists`: the file printed is still in the G-code folder, unchanged since. Its notifications
    /// leave it out, and a job they carry is for a file just printed, which exists.
    pub exists: bool,
}

impl PastJob {
    /// The newest job of `server.history.list`.
    pub fn from_history(result: &Value) -> Option<PastJob> {
        PastJob::from_job(result.get("jobs")?.as_array()?.first()?)
    }

    /// One job of Moonraker's history, as `server.history.list` and `notify_history_changed` carry it.
    pub fn from_job(job: &Value) -> Option<PastJob> {
        let filename = job.get("filename")?.as_str()?.to_string();
        let meta = job
            .get("metadata")
            .map(|m| FileMeta::parse(&filename, m))
            .unwrap_or_else(|| FileMeta { filename: filename.clone(), ..FileMeta::default() });
        Some(PastJob {
            job_id: job.get("job_id").and_then(Value::as_str).unwrap_or("").to_string(),
            status: job.get("status").and_then(Value::as_str).unwrap_or("").to_string(),
            end_time: job.get("end_time").and_then(Value::as_f64),
            print_duration: job.get("print_duration").and_then(Value::as_f64).unwrap_or(0.0),
            exists: job.get("exists").and_then(Value::as_bool).unwrap_or(true),
            filename,
            meta,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn remaining_blends_slicer_and_file() {
        let mut p = Printer::default();
        p.merge(&json!({"print_stats": {"state": "printing", "print_duration": 3600.0}, "virtual_sdcard": {"progress": 0.5}}));
        let job = Job::read(&p);
        let meta = FileMeta { estimated_time: Some(8000.0), ..FileMeta::default() };
        // Halfway: the weight is (0.5 - 0.05) / 0.45 = 1, all file-based (3600 left).
        assert!((job.remaining(Some(&meta)).unwrap() - 3600.0).abs() < 1e-6);
        assert!((job.remaining(None).unwrap() - 3600.0).abs() < 1e-6);
        p.merge(&json!({"virtual_sdcard": {"progress": 0.01}, "print_stats": {"print_duration": 30.0}}));
        assert_eq!(Job::read(&p).remaining(Some(&meta)), Some(7970.0));
        p.merge(&json!({"display_status": {"progress": 0.2}}));
        assert_eq!(Job::read(&p).progress(), 0.2);
    }

    #[test]
    fn metadata_and_thumbnails() {
        let meta = FileMeta::parse(
            "parts/stand.gcode",
            &json!({"estimated_time": 9000, "layer_height": "0.25", "filament_type": "PLA;PETG", "thumbnails": [
                {"width": 32, "height": 32, "relative_path": ".thumbs/stand-32x32.png"},
                {"width": 300, "height": 300, "relative_path": ".thumbs/stand-300x300.png"},
                {"width": 160, "height": 160, "relative_path": ".thumbs/stand-160x160.png"}
            ]}),
        );
        assert_eq!(meta.filament_type.as_deref(), Some("PLA"));
        assert_eq!(meta.layer_height, Some(0.25));
        let t = meta.thumbnail_for(150).unwrap();
        assert_eq!(t.width, 160);
        assert_eq!(meta.thumbnail_path(t), "parts/.thumbs/stand-160x160.png");
        assert_eq!(meta.thumbnail_for(500).unwrap().width, 300);
    }

    #[test]
    fn each_plate_of_a_3mf_has_its_own_numbers_and_picture() {
        let meta = FileMeta::parse(
            "USB/part.gcode.3mf",
            &json!({"estimated_time": 22680, "filament_total": 41250.0, "filament_type": "PETG;PLA", "used_extruders": [0],
                "filament_weights": [122.5],
                "thumbnails": [{"width": 512, "height": 512, "relative_path": ".thumbs/USB/part.gcode/plate_1.png"}],
                "vo_plates": [
                    {"index": 1, "estimated_time": 22680, "filament_total": 41250.0, "used_extruders": [0]},
                    {"index": 2, "estimated_time": 14040, "filament_total": 27500.0, "used_extruders": [1],
                     "filament_weights": null}]}),
        );
        let second = meta.plate("2");
        assert_eq!((second.estimated_time, second.filament_total), (Some(14040.0), Some(27500.0)));
        assert_eq!((&second.tools, &second.filament_weights), (&vec![1], &vec![]));
        assert_eq!(second.filament_types, ["PETG", "PLA"], "what the plates share");
        assert_eq!(second.thumbnail_path(&second.thumbnails[0]), ".thumbs/USB/part.gcode/plate_2.png");
        let whole = meta.whole();
        assert_eq!((whole.estimated_time, whole.filament_total), (Some(36720.0), Some(68750.0)));
        assert_eq!((&whole.tools, &whole.filament_weights), (&vec![0, 1], &vec![]), "one plate doesn't say its grams");
        assert_eq!(split_key(&print_key("a.gcode.3mf", Some(2))), ("a.gcode.3mf", "2"));
        assert_eq!(split_key(&print_key("a.gcode", None)), ("a.gcode", ""));
        for first in ["1", "", "7"] {
            assert_eq!(meta.plate(first).estimated_time, Some(22680.0), "{first:?}");
        }
    }

    #[test]
    fn a_3mf_thumbnail_is_under_the_gcode_folder_itself() {
        let meta = FileMeta::parse(
            "USB/part.gcode.3mf",
            &json!({"thumbnails": [{"width": 512, "height": 512, "relative_path": ".thumbs/USB/part.gcode/plate_1.png"}]}),
        );
        assert_eq!(meta.thumbnail_path(&meta.thumbnails[0]), ".thumbs/USB/part.gcode/plate_1.png");
    }

    #[test]
    fn last_job_from_history() {
        let job = PastJob::from_history(&json!({"count": 1, "jobs": [{"filename": "planter_ribbed.gcode", "status": "completed", "end_time": 100.0, "print_duration": 15120.0, "metadata": {"filament_weight_total": 38.2}}]})).unwrap();
        assert_eq!(job.status, "completed");
        assert_eq!(job.meta.filament_weight_total, Some(38.2));
        assert!(job.exists, "a job without Moonraker's exists is for a file that's there");
        let gone = PastJob::from_history(&json!({"jobs": [{"filename": "a.gcode", "exists": false}]})).unwrap();
        assert!(!gone.exists);
        assert!(PastJob::from_history(&json!({"jobs": []})).is_none());
    }
}
