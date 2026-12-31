//! moonraker-timelapse's settings (`machine.timelapse.*`) as VO UI's Settings shows them
//! (`ui/src/components/settings/Timelapse.tsx`): the same settings in the same three groups, with VO UI's labels, steps,
//! and limits, and the rows each shows only when another setting makes it matter. Settings the printer's
//! `moonraker.conf` sets are locked there and shown, but not changed.

use crate::data::i18n::{text, Language};
use serde_json::{json, Map, Value};

/// What the VO screen knows of the timelapse: its settings once read, and the cameras to take frames from.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Timelapse {
    /// Moonraker has the timelapse component.
    pub present: bool,
    /// The settings as `machine.timelapse.get_settings` gives them, None until read.
    pub settings: Option<Map<String, Value>>,
    /// The last read was refused.
    pub failed: bool,
    /// Moonraker's webcams (`server.webcams.list`), for the camera.
    pub cameras: Vec<Camera>,
}

/// A webcam frames can be taken from.
#[derive(Clone, Debug, PartialEq)]
pub struct Camera {
    pub name: String,
    /// What the setting saves: its uid, or its name when it has none.
    pub id: String,
    pub enabled: bool,
}

impl Timelapse {
    /// Takes `get_settings`' or `post_settings`' answer.
    pub fn set(&mut self, v: &Value) {
        if let Some(o) = v.as_object() {
            self.settings = Some(o.clone());
            self.failed = false;
        }
    }

    /// Takes a `notify_timelapse_event`'s `newsetting`, which carries the settings that changed.
    pub fn changed(&mut self, ev: &Value) -> bool {
        if ev["action"].as_str() != Some("newsetting") {
            return false;
        }
        let (Some(settings), Some(new)) = (self.settings.as_mut(), ev.as_object()) else { return false };
        for (k, v) in new.iter().filter(|(k, _)| *k != "action") {
            settings.insert(k.clone(), v.clone());
        }
        true
    }

    pub fn enabled(&self) -> bool {
        self.settings.as_ref().is_some_and(|s| s.get("enabled").and_then(Value::as_bool) == Some(true))
    }

    /// Takes `server.webcams.list`'s answer.
    pub fn set_cameras(&mut self, v: &Value) {
        self.cameras = v["webcams"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|c| {
                let name = c["name"].as_str()?.to_string();
                let id = c["uid"].as_str().map(String::from).unwrap_or_else(|| name.clone());
                Some(Camera { name, id, enabled: c["enabled"].as_bool().unwrap_or(true) })
            })
            .collect();
    }

    fn get(&self, key: &str) -> &Value {
        self.settings.as_ref().and_then(|s| s.get(key)).unwrap_or(&Value::Null)
    }

    /// A switch's value: on only when the setting is `true`, as VO UI reads it.
    pub fn on(&self, key: &str) -> bool {
        self.get(key).as_bool() == Some(true)
    }

    /// A number's value, 0 when it isn't one, as VO UI's `Number(s[k]) || 0`.
    pub fn number(&self, key: &str) -> f64 {
        let v = self.get(key);
        let n = v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok())).unwrap_or(0.0);
        if n.is_finite() {
            n
        } else {
            0.0
        }
    }

    pub fn text(&self, key: &str) -> String {
        match self.get(key) {
            Value::String(s) => s.clone(),
            Value::Null => String::new(),
            v => v.to_string(),
        }
    }

    /// The printer's moonraker.conf sets it, so it can't be changed here.
    pub fn locked(&self, key: &str) -> bool {
        self.get("blockedsettings").as_array().is_some_and(|a| a.iter().any(|b| b.as_str() == Some(key)))
    }

    /// The camera's name as the row shows it: the webcam's, or the saved value, or "Default camera" when none is.
    pub fn camera_name(&self) -> String {
        let saved = self.text("camera");
        match self.cameras.iter().find(|c| c.id == saved) {
            Some(c) => c.name.clone(),
            None if saved.is_empty() => "Default camera".to_string(),
            None => saved,
        }
    }

    /// The tabs shown now: Parking only while Park Head is on, as VO UI shows its Toolhead parking card.
    pub fn groups(&self) -> Vec<Group> {
        [Capture, Parking, Render].into_iter().filter(|g| *g != Parking || self.on("parkhead")).collect()
    }

    /// The tab `asked` shows as: Capture in place of a tab no longer shown.
    pub fn group(&self, asked: Group) -> Group {
        if self.groups().contains(&asked) {
            asked
        } else {
            Capture
        }
    }

    /// The rows a group shows now.
    pub fn rows(&self, group: Group) -> Vec<&'static Row> {
        let shown = |r: &&Row| match r.key {
            "hyperlapse_cycle" => self.text("mode") == "hyperlapse",
            "parkpos" | "park_custom_pos_dz" | "park_travel_speed" | "park_time" | "fw_retract" => self.on("parkhead"),
            "park_custom_pos_x" | "park_custom_pos_y" => self.on("parkhead") && self.text("parkpos") == "custom",
            "park_retract_distance" | "park_retract_speed" | "park_extrude_distance" | "park_extrude_speed" => {
                self.on("parkhead") && !self.on("fw_retract")
            }
            "targetlength" | "variable_fps_min" | "variable_fps_max" => self.on("variable_fps"),
            "output_framerate" => !self.on("variable_fps"),
            _ => true,
        };
        ROWS.iter().filter(|r| r.group == group).filter(shown).collect()
    }
}

/// VO UI's three cards, the page's three tabs.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Default)]
pub enum Group {
    /// "Timelapse": on or off, the camera, when frames are taken, and whether the toolhead parks.
    #[default]
    Capture,
    /// "Toolhead parking", while Park Head is on.
    Parking,
    /// "Render settings".
    Render,
}

/// What a row changes.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Kind {
    Switch,
    /// VO UI's `Stepper`: − and + by `step`, held within `min` and `max`, shown with `digits` places.
    Number {
        step: f64,
        min: f64,
        max: f64,
        digits: usize,
        unit: &'static str,
    },
    /// Layer Macro or Hyperlapse.
    Mode,
    Camera,
    /// One of [`PARK_POSITIONS`].
    ParkPosition,
}

/// A setting: its key in moonraker-timelapse, its name as VO UI's English shows it, and what it is.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Row {
    pub key: &'static str,
    pub title: &'static str,
    pub group: Group,
    pub kind: Kind,
}

const fn num(step: f64, min: f64, digits: usize, unit: &'static str) -> Kind {
    Kind::Number { step, min, max: f64::INFINITY, digits, unit }
}

const fn row(key: &'static str, title: &'static str, group: Group, kind: Kind) -> Row {
    Row { key, title, group, kind }
}

use Group::{Capture, Parking, Render};

/// Every setting, in VO UI's order.
pub const ROWS: [Row; 28] = [
    row("enabled", "Enabled", Capture, Kind::Switch),
    row("camera", "Camera", Capture, Kind::Camera),
    row("mode", "Mode", Capture, Kind::Mode),
    row("hyperlapse_cycle", "Hyperlapse Cycle", Capture, num(1.0, 1.0, 0, "s")),
    row("stream_delay_compensation", "Delay Compensation", Capture, num(0.01, 0.0, 2, "s")),
    row("gcode_verbose", "Verbose Gcode", Capture, Kind::Switch),
    row("parkhead", "Park Head", Capture, Kind::Switch),
    row("parkpos", "Park Position", Parking, Kind::ParkPosition),
    row("park_custom_pos_x", "Park Position X", Parking, num(5.0, 0.0, 0, "mm")),
    row("park_custom_pos_y", "Park Position Y", Parking, num(5.0, 0.0, 0, "mm")),
    row("park_custom_pos_dz", "Park Position Z-Hop", Parking, num(0.1, 0.0, 1, "mm")),
    row("park_travel_speed", "Park Travel Speed", Parking, num(10.0, 1.0, 0, "mm/s")),
    row("park_time", "Park Time", Parking, num(0.1, 0.0, 1, "s")),
    row("fw_retract", "Use Firmware Retraction", Parking, Kind::Switch),
    row("park_retract_distance", "Park Retraction Distance", Parking, num(0.1, 0.0, 1, "mm")),
    row("park_retract_speed", "Park Retraction Speed", Parking, num(1.0, 1.0, 0, "mm/s")),
    row("park_extrude_distance", "Park Extrude Distance", Parking, num(0.1, 0.0, 1, "mm")),
    row("park_extrude_speed", "Park Extrude Speed", Parking, num(1.0, 1.0, 0, "mm/s")),
    row("autorender", "Auto Render", Render, Kind::Switch),
    row("variable_fps", "Variable FPS", Render, Kind::Switch),
    row("targetlength", "Target Length", Render, num(1.0, 1.0, 0, "s")),
    row("variable_fps_min", "Minimum Framerate", Render, num(1.0, 1.0, 0, "fps")),
    row("variable_fps_max", "Maximum Framerate", Render, num(1.0, 1.0, 0, "fps")),
    row("output_framerate", "Output Framerate", Render, num(1.0, 1.0, 0, "fps")),
    row(
        "constant_rate_factor",
        "Constant Rate Factor",
        Render,
        Kind::Number { step: 1.0, min: 0.0, max: 51.0, digits: 0, unit: "" },
    ),
    row("duplicatelastframe", "Duplicate last frames", Render, num(1.0, 0.0, 0, "")),
    row("previewimage", "Generate Thumbnail", Render, Kind::Switch),
    row("saveframes", "Save Frames", Render, Kind::Switch),
];

/// Park positions, with VO UI's names.
pub const PARK_POSITIONS: [(&str, &str); 8] = [
    ("front_left", "Front Left"),
    ("front_right", "Front Right"),
    ("center", "Center"),
    ("back_left", "Back Left"),
    ("back_right", "Back Right"),
    ("x_only", "Move X only"),
    ("y_only", "Move Y only"),
    ("custom", "Custom"),
];

/// The modes, with VO UI's names.
pub const MODES: [(&str, &str); 2] = [("layermacro", "Layer Macro"), ("hyperlapse", "Hyperlapse")];

/// The row for `key`.
pub fn find(key: &str) -> Option<&'static Row> {
    ROWS.iter().find(|r| r.key == key)
}

/// The value after − or + on a number row, as VO UI's `Stepper` makes it: rounded to four places (or its digits)
/// and held within the row's limits. None when it can't move that way.
pub fn step(kind: Kind, value: f64, up: bool) -> Option<f64> {
    let Kind::Number { step, min, max, digits, .. } = kind else { return None };
    if (!up && value <= min) || (up && value >= max) {
        return None;
    }
    let places = digits.max(4) as i32;
    let scale = 10f64.powi(places);
    let next = ((value + if up { step } else { -step }) * scale).round() / scale;
    Some(next.clamp(min, max))
}

/// The number as JSON, as VO UI's JavaScript sends it: whole numbers without a fraction.
pub fn json_number(v: f64) -> Value {
    if v.fract() == 0.0 && v.abs() < 1e15 {
        json!(v as i64)
    } else {
        json!(v)
    }
}

/// A number as its row shows it, with the row's places and unit in `language`.
pub fn shown(kind: Kind, value: f64, language: Language) -> String {
    match kind {
        Kind::Number { digits, unit: "", .. } => format!("{value:.digits$}"),
        Kind::Number { digits, unit, .. } => format!("{value:.digits$} {}", text(language, unit)),
        _ => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn with(v: Value) -> Timelapse {
        let mut t = Timelapse::default();
        t.set(&v);
        t
    }

    fn keys(t: &Timelapse, g: Group) -> Vec<&'static str> {
        t.rows(g).iter().map(|r| r.key).collect()
    }

    #[test]
    fn shows_the_rows_vo_ui_shows() {
        let t = with(json!({"mode": "layermacro", "parkhead": false, "variable_fps": false}));
        assert_eq!(
            keys(&t, Capture),
            ["enabled", "camera", "mode", "stream_delay_compensation", "gcode_verbose", "parkhead"]
        );
        assert_eq!(keys(&t, Parking), Vec::<&str>::new());
        assert_eq!(t.groups(), [Capture, Render], "no Parking tab with Park Head off");
        assert_eq!(t.group(Parking), Capture);
        assert_eq!(
            keys(&t, Render),
            [
                "autorender",
                "variable_fps",
                "output_framerate",
                "constant_rate_factor",
                "duplicatelastframe",
                "previewimage",
                "saveframes"
            ]
        );
        let t = with(
            json!({"mode": "hyperlapse", "parkhead": true, "parkpos": "custom", "fw_retract": false, "variable_fps": true}),
        );
        assert!(keys(&t, Capture).contains(&"hyperlapse_cycle"));
        assert_eq!(keys(&t, Parking).len(), 11);
        assert_eq!(t.groups(), [Capture, Parking, Render]);
        assert_eq!(t.group(Parking), Parking);
        assert_eq!(
            keys(&t, Render),
            [
                "autorender",
                "variable_fps",
                "targetlength",
                "variable_fps_min",
                "variable_fps_max",
                "constant_rate_factor",
                "duplicatelastframe",
                "previewimage",
                "saveframes"
            ]
        );
        let t = with(json!({"parkhead": true, "parkpos": "back_left", "fw_retract": true}));
        assert_eq!(
            keys(&t, Parking),
            ["parkpos", "park_custom_pos_dz", "park_travel_speed", "park_time", "fw_retract"]
        );
    }

    #[test]
    fn steps_as_vo_ui_steppers_do() {
        let delay = find("stream_delay_compensation").unwrap().kind;
        assert_eq!(step(delay, 0.05, true), Some(0.06));
        assert_eq!(step(delay, 0.0, false), None, "at its minimum");
        let crf = find("constant_rate_factor").unwrap().kind;
        assert_eq!(step(crf, 51.0, true), None, "at its maximum");
        assert_eq!(step(crf, 23.0, false), Some(22.0));
        let hop = find("park_custom_pos_dz").unwrap().kind;
        assert_eq!(step(hop, 0.3, true), Some(0.4));
        assert_eq!(step(find("enabled").unwrap().kind, 1.0, true), None);
        assert_eq!(json_number(30.0), json!(30));
        assert_eq!(json_number(0.06), json!(0.06));
        assert_eq!(shown(hop, 0.4, Language::English), "0.4 mm");
        assert_eq!(shown(hop, 0.4, Language::Russian), "0.4 мм");
        assert_eq!(shown(crf, 23.0, Language::English), "23");
    }

    #[test]
    fn reads_settings_as_vo_ui_does() {
        let mut t = with(json!({
            "enabled": true, "camera": "cam-uid", "park_time": "0.5", "output_framerate": null,
            "blockedsettings": ["parkhead"]
        }));
        assert!(t.enabled() && t.locked("parkhead") && !t.locked("enabled"));
        assert_eq!(t.number("park_time"), 0.5);
        assert_eq!(t.number("output_framerate"), 0.0);
        assert_eq!(t.camera_name(), "cam-uid", "a camera that isn't listed shows what's saved");
        t.set_cameras(&json!({"webcams": [{"name": "Chamber", "uid": "cam-uid", "enabled": true}, {"name": "Old"}]}));
        assert_eq!(t.camera_name(), "Chamber");
        assert_eq!(t.cameras[1].id, "Old");
        assert!(t.changed(&json!({"action": "newsetting", "enabled": false})));
        assert!(!t.enabled());
        assert!(!t.changed(&json!({"action": "newframe", "frame": "1"})));
        assert_eq!(with(json!({"camera": ""})).camera_name(), "Default camera");
    }

    #[test]
    fn all_owned_setting_labels_have_russian_copy() {
        for label in ROWS
            .iter()
            .map(|row| row.title)
            .chain(PARK_POSITIONS.iter().map(|(_, label)| *label))
            .chain(MODES.iter().map(|(_, label)| *label))
            .chain(ROWS.iter().filter_map(|row| match row.kind {
                Kind::Number { unit, .. } if !unit.is_empty() => Some(unit),
                _ => None,
            }))
        {
            assert_ne!(text(Language::Russian, label), label, "{label}");
        }
    }
}
