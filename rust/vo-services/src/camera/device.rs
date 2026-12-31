//! What the camera can do, as `v4l2-ctl` lists it, which crowsnest needs too, and setting it.

use std::io;
use std::path::PathBuf;
use std::time::Duration;

use serde_json::{json, Value};
use vo_common::{command, paths};

const PROGRAM: &str = "/usr/bin/v4l2-ctl";
const TIMEOUT: Duration = Duration::from_secs(5);

/// The controls the page offers, by the name it knows them by, and the names kernels have given them.
const KNOWN: [(&str, &[&str]); 13] = [
    ("brightness", &["brightness"]),
    ("contrast", &["contrast"]),
    ("saturation", &["saturation"]),
    ("sharpness", &["sharpness"]),
    ("hue", &["hue"]),
    (
        "white_balance_auto",
        &["white_balance_temperature_auto", "white_balance_automatic"],
    ),
    ("white_balance", &["white_balance_temperature"]),
    ("exposure_auto", &["exposure_auto", "auto_exposure"]),
    ("exposure", &["exposure_absolute", "exposure_time_absolute"]),
    ("gain", &["gain"]),
    ("gamma", &["gamma"]),
    ("backlight", &["backlight_compensation"]),
    ("power_line", &["power_line_frequency"]),
];
/// A width and height, and the highest frame rate at it.
pub type Size = ((u32, u32), u32);

/// `exposure_auto`'s manual mode.
const MANUAL: i64 = 1;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Range,
    Switch,
    Choice,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Control {
    pub id: &'static str,
    /// The camera's own name for it.
    pub name: String,
    pub kind: Kind,
    pub min: i64,
    pub max: i64,
    pub step: i64,
    pub default: i64,
    pub value: i64,
    pub choices: Vec<i64>,
}

impl Control {
    pub fn json(&self) -> Value {
        let mut value = json!({"id": self.id, "value": self.value});
        match self.kind {
            Kind::Range => {
                value["kind"] = json!("range");
                value["min"] = json!(self.min);
                value["max"] = json!(self.max);
                value["step"] = json!(self.step);
            }
            Kind::Switch => {
                value["kind"] = json!("switch");
                value["value"] = json!(self.value != self.off());
            }
            Kind::Choice => {
                value["kind"] = json!("choice");
                value["choices"] = json!(self.choices);
            }
        }
        value
    }

    fn off(&self) -> i64 {
        if self.id == "exposure_auto" {
            MANUAL
        } else {
            0
        }
    }

    /// The camera's number for what the page asks for, or None for a value it doesn't take.
    pub fn asked(&self, value: &Value) -> Option<i64> {
        match (self.kind, value) {
            (Kind::Switch, Value::Bool(false)) => Some(self.off()),
            (Kind::Switch, Value::Bool(true)) => self
                .choices
                .iter()
                .copied()
                .find(|choice| *choice != self.off())
                .or(Some(1)),
            (Kind::Range, value) => value
                .as_i64()
                .filter(|n| (self.min..=self.max).contains(n) && (n - self.min) % self.step == 0),
            (Kind::Choice, value) => value.as_i64().filter(|n| self.choices.contains(n)),
            _ => None,
        }
    }
}

fn run(device: &str, args: &[&str]) -> io::Result<String> {
    let program: PathBuf = paths::host(PROGRAM);
    let output = command::run(&program, &[&["-d", device], args].concat(), TIMEOUT)?;
    // A camera that refuses one control's value still lists the rest.
    Ok(output.stdout)
}

pub fn controls(device: &str) -> io::Result<Vec<Control>> {
    Ok(parse_controls(&run(device, &["--list-ctrls-menus"])?))
}

/// Each size the camera sends as JPEG, the largest first, with its highest frame rate.
pub fn sizes(device: &str) -> io::Result<Vec<Size>> {
    Ok(parse_sizes(&run(device, &["--list-formats-ext"])?))
}

pub fn set(device: &str, values: &[(String, i64)]) -> io::Result<()> {
    for (name, value) in values {
        let program = paths::host(PROGRAM);
        let output = command::run(&program, &["-d", device, "-c", &format!("{name}={value}")], TIMEOUT)?;
        if !output.success() {
            return Err(io::Error::other(format!("the camera refused {name}={value}")));
        }
    }
    Ok(())
}

fn parse_controls(text: &str) -> Vec<Control> {
    let mut found: Vec<Control> = Vec::new();
    let mut last = false;
    for line in text.lines() {
        if let Some((head, rest)) = line.split_once(" : ").or_else(|| line.split_once("): ")) {
            last = false;
            let mut words = head.split_whitespace();
            let (Some(name), kind) = (words.next(), head) else {
                continue;
            };
            let Some((id, _)) = KNOWN.iter().find(|(_, names)| names.contains(&name)) else {
                continue;
            };
            let number = |key: &str| {
                rest.split_whitespace()
                    .find_map(|word| word.strip_prefix(key)?.strip_prefix('=')?.parse::<i64>().ok())
            };
            let Some(value) = number("value") else { continue };
            let kind = if kind.contains("(bool") {
                Kind::Switch
            } else if kind.contains("(menu") {
                Kind::Choice
            } else {
                Kind::Range
            };
            found.push(Control {
                id,
                name: name.to_string(),
                kind,
                min: number("min").unwrap_or(0),
                max: number("max").unwrap_or(1),
                // Some cameras say 0.
                step: number("step").unwrap_or(1).max(1),
                default: number("default").unwrap_or(value),
                value,
                choices: Vec::new(),
            });
            last = kind == Kind::Choice;
        } else if last {
            let choice = line
                .trim()
                .split_once(':')
                .and_then(|(number, _)| number.trim().parse().ok());
            if let (Some(choice), Some(control)) = (choice, found.last_mut()) {
                control.choices.push(choice);
            }
        }
    }
    // Automatic exposure is a switch between manual and the camera's own way, where it has both.
    let manual = match found.iter_mut().find(|control| control.id == "exposure_auto") {
        Some(control) if control.choices.contains(&MANUAL) && control.choices.len() > 1 => {
            control.kind = Kind::Switch;
            true
        }
        _ => false,
    };
    found.retain(|control| match control.id {
        "exposure_auto" | "exposure" => manual,
        _ => control.kind != Kind::Range || control.max > control.min,
    });
    found.sort_by_key(|control| KNOWN.iter().position(|(id, _)| *id == control.id));
    found
}

fn parse_sizes(text: &str) -> Vec<Size> {
    let (mut sizes, mut jpeg) = (Vec::<Size>::new(), false);
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            jpeg = line.contains("'MJPG'") || line.contains("'JPEG'");
        } else if !jpeg {
            continue;
        } else if let Some(size) = line.strip_prefix("Size: Discrete ") {
            let size = size
                .split_once('x')
                .and_then(|(w, h)| Some((w.trim().parse().ok()?, h.trim().parse().ok()?)));
            if let Some(size) = size {
                sizes.push((size, 0));
            }
        } else if let (Some((_, rate)), Some(last)) = (line.split_once('('), sizes.last_mut()) {
            let fps = rate
                .split_whitespace()
                .next()
                .and_then(|rate| rate.parse::<f64>().ok())
                .unwrap_or(0.0);
            last.1 = last.1.max(fps.round() as u32);
        }
    }
    sizes.retain(|(_, fps)| *fps > 0);
    sizes.sort_by_key(|((width, height), _)| std::cmp::Reverse(width * height));
    sizes.dedup_by_key(|(size, _)| *size);
    sizes
}

#[cfg(test)]
mod tests {
    use super::*;

    /// As each printer's camera lists them.
    const MAX4: &str = include_str!("testdata/max4.txt");
    const PLUS5: &str = include_str!("testdata/plus5.txt");
    const SMART5: &str = include_str!("testdata/smart5.txt");

    fn ids(text: &str) -> Vec<&'static str> {
        parse_controls(text).iter().map(|control| control.id).collect()
    }

    #[test]
    fn each_printers_camera_offers_what_it_has() {
        let common = [
            "brightness",
            "contrast",
            "saturation",
            "sharpness",
            "hue",
            "white_balance_auto",
            "white_balance",
        ];
        let of = |rest: &[&'static str]| [&common[..], rest].concat();
        assert_eq!(
            ids(MAX4),
            of(&["exposure_auto", "exposure", "gain", "gamma", "backlight", "power_line"])
        );
        assert_eq!(
            ids(PLUS5),
            of(&["exposure_auto", "exposure", "gamma", "backlight", "power_line"])
        );
        // Its only exposure mode is automatic.
        assert_eq!(ids(SMART5), of(&["gain", "gamma", "backlight", "power_line"]));
        assert_eq!(parse_sizes(MAX4)[0], ((1920, 1080), 25));
        assert_eq!(parse_sizes(MAX4).len(), 11);
        assert_eq!(parse_sizes(PLUS5), [((1280, 720), 30), ((640, 480), 30)]);
        assert_eq!(parse_sizes(SMART5), [((1280, 720), 30), ((640, 480), 30)]);
    }

    #[test]
    fn a_value_the_camera_doesnt_take_is_refused() {
        let controls = parse_controls(MAX4);
        let control = |id: &str| controls.iter().find(|control| control.id == id).unwrap();
        assert_eq!(control("brightness").asked(&json!(-128)), Some(-128));
        for wrong in [json!(128), json!("1"), json!(1.5), json!(true)] {
            assert_eq!(control("brightness").asked(&wrong), None, "{wrong}");
        }
        assert_eq!(control("exposure_auto").asked(&json!(true)), Some(3));
        assert_eq!(control("exposure_auto").asked(&json!(false)), Some(1));
        assert_eq!(control("white_balance_auto").asked(&json!(true)), Some(1));
        assert_eq!(control("power_line").asked(&json!(2)), Some(2));
        assert_eq!(control("power_line").asked(&json!(3)), None);
        assert_eq!(
            control("exposure_auto").json(),
            json!({"id": "exposure_auto", "kind": "switch", "value": true})
        );
    }
}
