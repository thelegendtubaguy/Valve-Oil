//! The printer as Klipper reports it through Moonraker: object status merged from subscription updates, the objects
//! Klipper has (heaters, fans, and tools come from these, never from a printer model), and the last ten minutes of
//! each heater's temperature.

use super::i18n::Language;
use crate::gfx::hash::{FxBuild, FxHashMap};
use crate::ui::widgets::SparkMemo;
use serde_json::{json, Map, Value};
use std::cell::OnceCell;
use std::collections::{HashMap, VecDeque};

/// Samples kept per heater: ten minutes at Moonraker's one a second.
pub const HISTORY: usize = 600;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Klippy {
    #[default]
    Unknown,
    Startup,
    Ready,
    Shutdown,
    Error,
    /// Moonraker is up but not connected to Klipper.
    Disconnected,
}

impl Klippy {
    pub fn parse(s: &str) -> Klippy {
        match s {
            "ready" => Klippy::Ready,
            "startup" => Klippy::Startup,
            "shutdown" => Klippy::Shutdown,
            "error" => Klippy::Error,
            "disconnected" => Klippy::Disconnected,
            _ => Klippy::Unknown,
        }
    }
}

/// One heater's (or sensor's) recent temperatures and targets, a sample a second.
#[derive(Debug, Default)]
pub struct TempLog {
    /// The sample number of `temps[0]`, counted on the printer's shared sample clock.
    pub first: u64,
    pub temps: VecDeque<f32>,
    pub targets: VecDeque<f32>,
    /// The sparkline last recorded from these samples, kept until a sample it shows arrives. A log replaced by
    /// Moonraker's temperature store starts without one.
    pub spark: SparkMemo,
}

impl TempLog {
    pub(crate) fn push(&mut self, temp: f32, target: f32) {
        self.temps.push_back(temp);
        self.targets.push_back(target);
        while self.temps.len() > HISTORY {
            self.temps.pop_front();
            self.targets.pop_front();
            self.first += 1;
        }
    }
}

/// A heater the screens show: its Klipper object, VO UI's name for it, and its chart color (`--series-n`).
#[derive(Clone, Debug, PartialEq)]
pub struct Heater {
    pub object: String,
    pub name: String,
    pub series: usize,
}

/// Klipper's state as Moonraker reports it.
#[derive(Debug, Default)]
pub struct Printer {
    pub klippy: Klippy,
    pub klippy_message: String,
    /// Klipper hasn't yet answered this connection's subscription since it connected or Klipper started again: the
    /// status is the last one read, which screens still show but nothing acts on ([`Printer::ready`]).
    pub unanswered: bool,
    pub objects: Vec<String>,
    /// Object name to its fields, merged from every update. Keyed with FxHash: a frame looks objects up hundreds of
    /// times, and the names come from Klipper, not from anyone the screen must guard against.
    pub status: FxHashMap<String, Value>,
    /// Heater object to its recent temperatures.
    pub logs: HashMap<String, TempLog>,
    /// Samples taken so far on the shared clock.
    pub clock: u64,
    /// The extruder's last speed above 0 in mm/s, which a travel move or retraction keeps, so what shows the flow being
    /// printed doesn't blink out many times a second.
    pub extruding: f64,
    /// `configfile.settings` for the sections the screens read (lower-case names).
    pub settings: Map<String, Value>,
    /// Objects (and their fields, or null for all) a screen on show needs besides [`SUBSCRIBE`], such as the
    /// toolhead's position while Objects shows it.
    pub extra: Map<String, Value>,
    /// Control's Move tab or a lubrication job is showing, so the toolhead's position is subscribed.
    pub watch_moves: bool,
    /// Files is showing with a network share set up, so `idle_timeout` says whether the share can copy.
    pub watch_share: bool,
    /// Calibration is showing, so `idle_timeout` says whether another G-code operation runs.
    pub watch_calibration: bool,
    /// The screen sleeps: only what wakes it, what standby acts on, and what the screensaver shows is subscribed.
    pub asleep: Option<Asleep>,
    /// The print queue as read from `status`, until Klipper reports a change to it ([`super::print_queue::queue`]).
    pub(super) queue: OnceCell<Option<super::print_queue::Queue>>,
    /// `objects` as a set, for [`Printer::has`].
    names: std::collections::HashSet<String, FxBuild>,
}

/// What a sleeping screen still reads from Klipper, by the screensaver it shows.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Asleep {
    /// The heaters and the print's state: Clock, and the screensavers that show nothing of the printer (Off, Gallery,
    /// Stats, Rain, Image), which keep the charts' samples going.
    Readings,
    /// [`Asleep::Readings`] and whether the Box is busy, for Logo's status line.
    Status,
    /// Everything the screen reads awake but a page's extras, for Spools.
    Boxes,
}

/// Objects subscribed in full whatever the printer has, when it has them.
const SUBSCRIBE: &[&str] = &[
    "webhooks",
    "print_stats",
    "extruder",
    "heater_bed",
    "save_variables",
    "filament_switch_sensor filament_switch_sensor",
    "vo_pause_timeout",
    "vo_start_stages",
    "vo_box_runout_continue",
    "vo_box_heat",
    // Settings → Printer's bed mesh area and probe points; it changes only when Klipper starts.
    super::mesh_grid::OBJECT,
    super::bed_dry::OBJECT,
    // Oiling the rods and greasing the screws, which changes with each move, a job done, and once one is due.
    super::lubricate::OBJECT,
    super::lights::CASELIGHT_PIN,
    super::control::POLAR_COOLER,
    super::lights::LIGHT_MACRO,
    crate::screens::probe_notice::OBJECT,
    "gcode_macro SET_PRINT_STATS_INFO",
    // The USB tag reader on the external spool: its name and last read, which change only when it's used.
    super::usb_tag_reader::OBJECT,
    // A print scheduled to start later and the notice of one that didn't, which Home shows; they change only when a
    // print is scheduled, starts, or is dropped.
    super::schedule::OBJECT,
    // The prints waiting for the build plate, which change when one is queued, starts, or its filament comes or goes, and
    // the timelapse the next one waits for.
    super::print_queue::OBJECT,
    // Settings → Printer's skew profiles, which change only when one is saved or chosen and as a print starts and ends.
    super::skew::OBJECT,
    // Settings → Printer's count of the filament cutter's cuts, which changes with each one.
    super::control::COLD_CUT,
];
/// Object types subscribed in full: every object whose name starts with one of these.
const SUBSCRIBE_TYPES: &[&str] = &["heater_generic ", "box_stepper ", "aht20_f "];
/// Object types subscribed to a few fields only: a fan's tachometer changes every second it runs, and only its speed
/// shows.
const SUBSCRIBE_TYPE_FIELDS: &[(&str, &[&str])] = &[("fan_generic ", &["speed"])];
/// Objects subscribed to a few fields only, because their other fields change all the time.
const SUBSCRIBE_FIELDS: &[(&str, &[&str])] = &[
    ("vo_step_loss_monitor", &["cancellation", "slipped_cycles"]),
    ("fan", &["speed"]),
    ("motion_report", &["live_velocity", "live_extruder_velocity"]),
    // What was measured of each filament, which prints, Tune, spools, and Filament's page show, and a measurement's
    // progress; the hotends it was measured with and the fitted one; and the print's max flow limit.
    (
        super::measured::OBJECT,
        &[
            "supported",
            "running",
            "kind",
            "stage",
            "progress",
            "steps",
            "result",
            "filament",
            "curves",
            "flows",
            "hotend",
            "hotends",
            "limit",
            "unlimited",
            "slowing",
        ],
    ),
    // The print's speed, flow, and Z offset, not the positions that change with every move.
    ("gcode_move", &["speed_factor", "extrude_factor", "homing_origin"]),
    // Whether Z is homed, for Tune's Z offset, not the position that changes with every move.
    ("toolhead", &["homed_axes"]),
    // Whether any motor is on, which shows the top bar's emergency stop.
    ("stepper_enable", &["steppers"]),
    // Whether a file prints and how far through it is, not the file position that changes with every line.
    ("virtual_sdcard", &["is_active", "progress"]),
    ("display_status", &["progress"]),
    ("exclude_object", &["objects", "excluded_objects"]),
    // The print start's question about the external spool, without the start's saved parameters.
    (crate::screens::print_flow::spool_choice::MACRO, &["pending"]),
    // The Box's slots' filament (flattened in `box`) and its warnings, not the controller's settings.
    ("multi_color_controller", &["box", "extra", "box_warning_info"]),
    // The running or paused Box flow (its steps, slot, purge or wipe, last error, and why it paused the print), a slot
    // move outside a flow, a tool change, and a slot that ran out, not the motion settings.
    (crate::data::box_model::MOTION, &["task", "busy", "tool_change", "feed_stopped", "run_out"]),
    // The tag write under way, the slots read from a tag, and the blank spool tags to ask about, not each reader's
    // last poll.
    ("vo_box_rfid", &["job", "slot_tags", "blank_tags"]),
    ("vo_load_alert", &["pause"]),
    // A PID calibration under way, which keeps the screen awake; it changes about twelve times in one.
    (crate::screens::bed_pid::OBJECT, &["heater", "progress"]),
    // Tune's notice while quiet hours slow the print, not whether they're active between prints.
    (crate::screens::print_flow::tune::QUIET_HOURS, &["slowing", "speed"]),
    // Tune's notice while the print is slowed for Klipper to read it, not the load figures, which change every second.
    (crate::screens::print_flow::tune::KLIPPER_HEALTH, &["print_slowing"]),
    // Valve Oil's setup warnings: Calibration's input shaper warning, and the Box tab's Boxes left out of box.cfg.
    // They change only when a warning comes or goes.
    ("vo_printer_warnings", &["warnings"]),
    // The slots a print uses, the slots being moved, and those waiting their turn, which offer no Eject.
    ("vo_box_spare_slots", &["print_slots", "moving", "queued"]),
    // Each Box slot's Spoolman spool, the slots whose new tag needs one, and the loaded slot.
    (super::spoolman::OBJECT, super::spoolman::FIELDS),
    // Klipper's by-hand bed screws helper, which opens Bed screws when it starts; it changes only while it runs.
    ("bed_screws", &["is_active", "state", "current_screw", "accepted_screws"]),
];
const BOX_EXTRAS: &str = "box_extras";
/// `box_extras`' hub sensor without its `boxes` list, which is resent whole whenever a Box's humidity or temperature
/// moves. The slots' filament comes from `multi_color_controller.box`; without that object `box_extras` is subscribed in
/// full.
const BOX_EXTRAS_FIELDS: &[&str] = &["b_endstop_state"];
/// What a heater the screen draws reads, and all a Box heater is read for (its power isn't shown).
const HEATER_FIELDS: &[&str] = &["temperature", "target"];
/// Objects subscribed while the screen sleeps, whatever it shows: what wakes it (a pause, the probe Z offset notice,
/// Klipper's by-hand bed screws helper),
/// what standby acts on (the lights, the print's file), what the Clock and the charts read, and what a touch shows first.
const ASLEEP: &[(&str, Option<&[&str]>)] = &[
    ("webhooks", None),
    ("print_stats", None),
    ("vo_start_stages", None),
    ("vo_step_loss_monitor", Some(&["cancellation"])),
    ("vo_pause_timeout", None),
    (crate::screens::probe_notice::OBJECT, None),
    (super::lights::CASELIGHT_PIN, None),
    (super::lights::LIGHT_MACRO, Some(&["effect"])),
    ("virtual_sdcard", Some(&["is_active", "progress"])),
    ("display_status", Some(&["progress"])),
    ("vo_load_alert", Some(&["pause"])),
    ("stepper_enable", Some(&["steppers"])),
    ("bed_screws", Some(&["is_active"])),
    // The build plate question is the first thing a touch shows, so the queue is current then, but for the timelapse's
    // progress, which changes every few seconds.
    (super::print_queue::OBJECT, Some(&["entries", "next", "last", "waiting", "error", "takes_over"])),
];
/// Configuration sections kept from `configfile.settings`: heater limits, the maximums QIDI advertises, the bed's size,
/// and its screws.
const SETTINGS: &[&str] = &[
    super::heaters::PROFILE,
    "extruder",
    "heater_bed",
    "stepper_x",
    "stepper_y",
    "bed_mesh",
    super::lights::CASELIGHT_PIN,
    "screws_tilt_adjust",
    "bed_screws",
];
/// Objects subscribed only while Control's Move tab or a lubrication job shows them, since the toolhead's position changes with every move.
/// `idle_timeout` says whether Klipper is busy, which a move without homing waits out.
const SUBSCRIBE_MOVES: &[(&str, &[&str])] =
    &[("toolhead", &["position", "homed_axes", "axis_minimum", "axis_maximum"]), ("idle_timeout", &["state"])];

/// Objects subscribed only while Calibration shows: whether Klipper is busy or homed, a pending save, what says a
/// calibration is saved or needed (with `vo_printer_warnings`, subscribed always), the saved mesh profiles among them,
/// and Bed screws' results.
const SUBSCRIBE_CALIBRATION: &[(&str, &[&str])] = &[
    ("idle_timeout", &["state"]),
    ("toolhead", &["homed_axes"]),
    ("configfile", &["save_config_pending"]),
    ("vo_macro_status", &["input_shaper"]),
    ("vo_phase_correction", &["supported", "active", "phase", "motors"]),
    // Chopper tuning's step: whether it applies, each motor's state, and a session's motor, stage and progress.
    ("vo_chopper_tuning", &["supported", "phase", "stage", "motor", "progress", "motors"]),
    ("bed_mesh", &["profiles"]),
    // Bed screws' results, whether its check runs Z tilt, and what Z tilt measured on each pass.
    ("screws_tilt_adjust", &["results"]),
    ("z_tilt", &["applied", "retry_tolerance", "iterations"]),
];

/// Whether a heater object's history is kept: the heaters the screens list and chart.
fn is_heater(object: &str) -> bool {
    object == "extruder" || object == "heater_bed" || object.starts_with("heater_generic ")
}

/// Whether subscription `new` leaves out anything `old` has: an object, or a field of one. QIDI's Moonraker builds
/// Klipper's subscription from every client's with this one's previous entry still in it, so a subscription that
/// narrows is sent twice for Klipper to stop reporting what it left out.
pub fn narrows(old: &Value, new: &Value) -> bool {
    let (Some(old), Some(new)) = (old["objects"].as_object(), new["objects"].as_object()) else { return true };
    old.iter().any(|(name, fields)| match (fields, new.get(name)) {
        (_, None) => true,
        (_, Some(Value::Null)) => false,
        (Value::Null, Some(_)) => true,
        (Value::Array(had), Some(Value::Array(has))) => had.iter().any(|f| !has.contains(f)),
        _ => true,
    })
}

/// Two subscriptions to one object as one: None for nothing, null for every field.
fn join(a: Option<Value>, b: Option<Value>) -> Option<Value> {
    match (a, b) {
        (None, one) | (one, None) => one,
        (Some(Value::Array(mut a)), Some(Value::Array(b))) => {
            a.extend(b.into_iter().filter(|field| !a.contains(field)).collect::<Vec<_>>());
            Some(Value::Array(a))
        }
        _ => Some(Value::Null),
    }
}

/// Leaves only the subscribed fields of an object's status. False for an object that isn't subscribed.
fn keep(status: &mut Value, sent: Option<&Value>) -> bool {
    if let (Some(fields), Some(Value::Array(sent))) = (status.as_object_mut(), sent) {
        fields.retain(|field, _| sent.iter().any(|f| f == field));
    }
    sent.is_some()
}

impl Printer {
    /// The `printer.objects.subscribe` objects for what this printer has: what the screens read and nothing else, and
    /// while the screen sleeps, only what it reads asleep. Add an object here when a screen needs one; each subscribed
    /// field that changes costs a message.
    pub fn subscription(&self) -> Value {
        self.subscription_for(self.asleep)
    }

    /// [`Printer::subscription`] as the screen awake reads it, which Klipper's start reads its Box and variables from.
    pub fn awake_subscription(&self) -> Value {
        self.subscription_for(None)
    }

    fn subscription_for(&self, asleep: Option<Asleep>) -> Value {
        let mut objects = Map::new();
        let narrow = matches!(asleep, Some(Asleep::Readings | Asleep::Status));
        for name in &self.objects {
            let fields = if narrow {
                self.asleep_fields(name, asleep == Some(Asleep::Status))
            } else {
                self.awake_fields(name, asleep.is_none())
            };
            if let Some(fields) = fields {
                objects.insert(name.clone(), fields);
            }
        }
        if asleep.is_none() {
            for (name, fields) in &self.extra {
                if self.has(name) {
                    let joined = join(objects.remove(name), Some(fields.clone())).unwrap_or_default();
                    objects.insert(name.clone(), joined);
                }
            }
        }
        json!({ "objects": objects })
    }

    /// What of `name` the screen reads awake: None for nothing, null for every field. A page's own objects (Move's)
    /// only with `pages`.
    fn awake_fields(&self, name: &str, pages: bool) -> Option<Value> {
        let fields = self.fields(name, pages && self.watch_moves, pages && self.watch_calibration);
        if pages && self.watch_share && name == "idle_timeout" {
            return join(fields, Some(json!(["state"])));
        }
        fields
    }

    /// [`Printer::awake_fields`] with Move's or Calibration's own objects.
    fn fields(&self, name: &str, moves: bool, calibration: bool) -> Option<Value> {
        if box_heater_number(name).is_some() {
            return Some(json!(HEATER_FIELDS));
        }
        if name == BOX_EXTRAS && self.has("multi_color_controller") {
            return Some(json!(BOX_EXTRAS_FIELDS));
        }
        if SUBSCRIBE.contains(&name) || SUBSCRIBE_TYPES.iter().any(|t| name.starts_with(t)) || name == BOX_EXTRAS {
            return Some(Value::Null);
        }
        let named = |list: &[(&str, &[&str])]| list.iter().find(|(o, _)| *o == name).map(|(_, f)| json!(f));
        let fan = SUBSCRIBE_TYPE_FIELDS.iter().find(|(t, _)| name.starts_with(t)).map(|(_, f)| json!(f));
        let mut fields = join(fan, named(SUBSCRIBE_FIELDS));
        if moves {
            fields = join(fields, named(SUBSCRIBE_MOVES));
        }
        if calibration {
            fields = join(fields, named(SUBSCRIBE_CALIBRATION));
        }
        fields
    }

    /// What of `name` a sleeping screen reads: [`ASLEEP`], the heaters' readings, and with `status` whether a Box slot
    /// moves.
    fn asleep_fields(&self, name: &str, status: bool) -> Option<Value> {
        if is_heater(name) {
            return Some(json!(HEATER_FIELDS));
        }
        if status && name == crate::data::box_model::MOTION {
            return Some(json!(["busy"]));
        }
        ASLEEP.iter().find(|(o, _)| *o == name).map(|(_, f)| f.map_or(Value::Null, |f| json!(f)))
    }

    /// Takes `configfile.settings`, keeping only the sections the screens read.
    pub fn set_settings(&mut self, settings: &Value) {
        let Some(all) = settings.as_object() else { return };
        self.settings = all
            .iter()
            .filter(|(k, _)| SETTINGS.contains(&k.as_str()) || k.starts_with("heater_generic "))
            .map(|(k, v)| (k.clone(), v.clone()))
            .collect();
    }

    /// Takes `printer.objects.list`'s answer.
    pub fn set_objects(&mut self, result: &Value) {
        self.objects = result["objects"]
            .as_array()
            .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
            .unwrap_or_default();
        self.names = self.objects.iter().cloned().collect();
        self.status.retain(|k, _| self.names.contains(k) || k == "webhooks");
    }

    /// [`Printer::merge_owned`] for a status written by hand, in a test or a fixture file, without what no page
    /// subscribes to, so a screen that reads a field missing from the lists above fails its test. The Boxes' filament is
    /// written in `box_extras.boxes` and comes in `multi_color_controller.box`, where a printer with that has it.
    pub fn merge(&mut self, status: &Value) {
        let mut status = status.as_object().cloned().unwrap_or_default();
        let boxes = status.get("box_extras").and_then(|extras| extras.get("boxes"));
        if let Some(mut flat) = boxes.filter(|_| self.has("multi_color_controller")).map(super::qbox::flattened) {
            let controller = status.entry("multi_color_controller").or_insert_with(|| json!({}));
            flat.extend(controller["box"].as_object().cloned().unwrap_or_default());
            controller["box"] = Value::Object(flat);
        }
        status.retain(|name, fields| {
            let page = crate::screens::print_flow::objects::subscription().into_iter().find(|(o, _)| *o == name);
            keep(fields, join(self.fields(name, true, true), page.map(|(_, f)| f)).as_ref())
        });
        self.merge_owned(Value::Object(status));
    }

    /// Drops from the status what the subscription for the page on show leaves out, for a state from a file.
    pub fn keep_subscribed(&mut self) {
        let sub = self.awake_subscription();
        self.status.retain(|name, fields| keep(fields, sub["objects"].get(name)));
    }

    /// Merges a status (`printer.objects.subscribe`'s `status`, or a `notify_status_update`'s first param), as
    /// [`vo_moonraker::status::merge_fields`] does: whole fields, but `multi_color_controller`'s changes merged in.
    pub fn merge_owned(&mut self, status: Value) {
        let Value::Object(objects) = status else { return };
        for (name, fields) in objects {
            let Value::Object(fields) = fields else { continue };
            if name == "motion_report" {
                let speed = fields.get("live_extruder_velocity").and_then(Value::as_f64);
                self.extruding = speed.filter(|speed| *speed > 0.0).unwrap_or(self.extruding);
            }
            if name == "webhooks" {
                if let Some(state) = fields.get("state").and_then(Value::as_str) {
                    self.klippy = Klippy::parse(state);
                }
                if let Some(message) = fields.get("state_message").and_then(Value::as_str) {
                    self.klippy_message = message.to_string();
                }
            }
            if name == super::print_queue::OBJECT {
                self.queue.take();
            }
            // Looked up first: the name is cloned only for an object not seen before.
            if let Some(target) = self.status.get_mut(&name).and_then(Value::as_object_mut) {
                vo_moonraker::status::merge_fields_owned(&name, target, fields);
                continue;
            }
            let entry = self.status.entry(name.clone()).or_insert_with(|| Value::Object(Map::new()));
            if let Some(target) = entry.as_object_mut() {
                vo_moonraker::status::merge_fields_owned(&name, target, fields);
            }
        }
    }

    /// One field of one object.
    pub fn get(&self, object: &str, field: &str) -> &Value {
        self.status.get(object).and_then(|o| o.get(field)).unwrap_or(&Value::Null)
    }

    /// Whether Klipper runs a heater on model predictive control now, as VO UI's MPC tag reads it.
    pub fn on_mpc(&self, object: &str) -> bool {
        self.get(object, "mpc").as_bool() == Some(true)
    }

    pub fn num(&self, object: &str, field: &str) -> Option<f64> {
        self.get(object, field).as_f64().filter(|v| v.is_finite())
    }

    pub fn text(&self, object: &str, field: &str) -> &str {
        self.get(object, field).as_str().unwrap_or("")
    }

    pub fn has(&self, object: &str) -> bool {
        // The set, unless `objects` was changed by hand since it was taken (tests do).
        if self.names.len() == self.objects.len() {
            self.names.contains(object)
        } else {
            self.objects.iter().any(|o| o == object)
        }
    }

    /// A saved variable (`save_variables.variables`).
    pub fn variable(&self, name: &str) -> &Value {
        self.status
            .get("save_variables")
            .and_then(|s| s.get("variables"))
            .and_then(|v| v.get(name))
            .unwrap_or(&Value::Null)
    }

    /// The heaters to show, as VO UI's `heaterObjects` orders them: the nozzle, the bed, then other heaters, Box
    /// heaters last. Box heaters belong to the Box and are left out with `with_box`.
    pub fn heaters(&self, with_box: bool) -> Vec<Heater> {
        let generic = self.objects.iter().filter(|o| o.starts_with("heater_generic "));
        let is_box = |o: &&String| box_heater_number(o).is_some();
        let ordered: Vec<&String> = self
            .objects
            .iter()
            .filter(|o| *o == "extruder" || *o == "heater_bed")
            .collect::<Vec<_>>()
            .into_iter()
            .chain(generic.clone().filter(|o| !is_box(o)))
            .chain(generic.filter(is_box))
            .collect();
        // extruder before heater_bed whatever order Klipper listed them in.
        let mut ordered = ordered;
        ordered.sort_by_key(|o| match o.as_str() {
            "extruder" => 0,
            "heater_bed" => 1,
            o if box_heater_number(o).is_some() => 3,
            _ => 2,
        });
        ordered
            .into_iter()
            .enumerate()
            .filter(|(_, o)| with_box || box_heater_number(o).is_none())
            .map(|(i, o)| Heater { object: o.clone(), name: heater_name(o), series: i % 8 + 1 })
            .collect()
    }

    /// Records one sample for every heater from the current status, as Moonraker's temperature store does each
    /// second.
    pub fn sample(&mut self) {
        self.clock += 1;
        let heaters: Vec<String> = self.heaters(true).into_iter().map(|h| h.object).collect();
        for object in heaters {
            let (Some(temp), target) = (self.num(&object, "temperature"), self.num(&object, "target").unwrap_or(0.0))
            else {
                continue;
            };
            let clock = self.clock;
            let log = self.logs.entry(object).or_insert_with(|| TempLog { first: clock, ..TempLog::default() });
            log.push(temp as f32, target as f32);
        }
    }

    /// Takes `server.temperature_store`'s answer as each heater's history so far, its last samples ending now.
    pub fn load_temperature_store(&mut self, result: &Value) {
        let Some(sensors) = result.as_object() else { return };
        let floats = |v: &Value| -> Vec<f32> {
            v.as_array().map(|a| a.iter().filter_map(Value::as_f64).map(|v| v as f32).collect()).unwrap_or_default()
        };
        // Only the heaters: the screens read no other sensor's history, and never sample one.
        let series: Vec<(String, Vec<f32>, Vec<f32>)> = sensors
            .iter()
            .filter(|(object, _)| is_heater(object))
            .map(|(object, s)| (object.clone(), floats(&s["temperatures"]), floats(&s["targets"])))
            .filter(|(_, temps, _)| !temps.is_empty())
            .collect();
        // The clock must reach back far enough for the longest history.
        let longest = series.iter().map(|(_, t, _)| t.len().min(HISTORY) as u64).max().unwrap_or(0);
        self.clock = self.clock.max(longest);
        for (object, temps, targets) in series {
            let keep = temps.len().min(HISTORY);
            let skip = temps.len() - keep;
            let mut log = TempLog { first: self.clock + 1 - keep as u64, ..TempLog::default() };
            for (i, t) in temps.iter().enumerate().skip(skip) {
                log.temps.push_back(*t);
                log.targets.push_back(targets.get(i).copied().unwrap_or(0.0));
            }
            self.logs.insert(object, log);
        }
    }

    /// A heater's highest allowed target from Klipper's configuration (`max_temp`), if known.
    pub fn max_temp(&self, object: &str) -> Option<f64> {
        let section = object.to_lowercase();
        self.settings.get(&section).and_then(|s| s.get("max_temp")).and_then(Value::as_f64)
    }

    /// Whether Klipper is ready and has answered this connection's subscription, so commands may act on its status
    /// (VO UI's `useKlippyReady`). Moonraker says Klipper is ready before that answer comes.
    pub fn ready(&self) -> bool {
        self.klippy == Klippy::Ready && !self.unanswered
    }

    /// Whether a print is printing or paused.
    pub fn job_active(&self) -> bool {
        matches!(self.text("print_stats", "state"), "printing" | "paused")
    }

    /// Whether a print is printing, not paused (VO UI's `usePrinting`).
    pub fn printing(&self) -> bool {
        self.text("print_stats", "state") == "printing"
    }
}

/// What a heater's temperature is doing (VO UI's `heaterTrend`).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Trend {
    /// Within 1.5° of its target.
    Holding,
    /// Moving toward its target, about this many seconds away.
    Eta(f64),
    /// Moving this many degrees a minute.
    Rate(f64),
    /// Moving less than 0.2° a minute.
    Steady,
}

/// The trend from samples a second apart, newest last: the last 5 averaged against the 5 half a minute before.
/// None until there are enough samples, or across a gap (Moonraker records 0 °C while Klipper restarts). A heater
/// that's off says nothing unless it's cooling at least 1° a minute, so one drifting a degree with the room stays quiet.
pub fn trend<'a, T>(temps: T, target: f64) -> Option<Trend>
where
    T: IntoIterator<Item = &'a f32>,
    T::IntoIter: DoubleEndedIterator + ExactSizeIterator,
{
    const AVG: usize = 5;
    const SPAN: usize = 30;
    let temps = temps.into_iter();
    if temps.len() < SPAN + AVG {
        return None;
    }
    // The last SPAN + AVG samples, oldest first, read where they are kept.
    let mut tail = [0.0f32; SPAN + AVG];
    for (slot, v) in tail.iter_mut().rev().zip(temps.rev()) {
        *slot = *v;
    }
    if tail.iter().any(|v| v.is_nan() || *v <= 0.0) {
        return None;
    }
    let mean = |a: &[f32]| a.iter().map(|v| *v as f64).sum::<f64>() / a.len() as f64;
    let now = mean(&tail[SPAN..]);
    let before = mean(&tail[..AVG]);
    let per_min = (now - before) * 60.0 / SPAN as f64;
    if target > 0.0 {
        let left = target - now;
        if left.abs() <= 1.5 {
            return Some(Trend::Holding);
        }
        if left * per_min > 0.5 {
            let seconds = left / per_min * 60.0;
            if seconds < 3600.0 {
                return Some(Trend::Eta(seconds));
            }
        }
    }
    if target <= 0.0 {
        return (per_min <= -1.0).then_some(Trend::Rate(per_min));
    }
    if per_min.abs() < 0.2 {
        return Some(Trend::Steady);
    }
    Some(Trend::Rate(per_min))
}

/// A rate as VO UI's Temperatures card writes it: "+0.4°/min", "−4.2°/min", "−12°/min".
pub fn rate_text(per_min: f64) -> String {
    let r = per_min.abs();
    let sign = if per_min > 0.0 { "+" } else { "−" };
    if r < 10.0 {
        format!("{sign}{r:.1}°/min")
    } else {
        format!("{sign}{r:.0}°/min")
    }
}

/// The Box number of a Box heater (`heater_generic heater_box1`), as VO UI's `boxHeaterNumber`.
pub fn box_heater_number(object: &str) -> Option<u32> {
    object.strip_prefix("heater_generic heater_box")?.parse().ok()
}

/// VO UI's name for a heater object (`app.heaters` and `prettyName`).
pub fn heater_name(object: &str) -> String {
    match object {
        "extruder" => "Nozzle".into(),
        "heater_bed" => "Bed".into(),
        o => match box_heater_number(o) {
            Some(n) => format!("Box {n}"),
            None => pretty_name(o),
        },
    }
}

/// The selected-language label for a built-in heater. Unknown Klipper object names remain external data.
pub fn heater_label(object: &str, language: Language) -> String {
    match object {
        "extruder" => language.text("Nozzle").into(),
        "heater_bed" => language.text("Bed").into(),
        "heater_generic chamber" => language.text("Chamber").into(),
        _ => heater_name(object),
    }
}

/// `prettyName`: the object's name without its type, in title case; QIDI's chamber is "Chamber".
pub fn pretty_name(object: &str) -> String {
    let name = object.split_once(' ').map_or(object, |(_, n)| n);
    if name.eq_ignore_ascii_case("chamber") {
        return "Chamber".into();
    }
    let mut out = String::with_capacity(name.len());
    let mut start = true;
    for c in name.replace('_', " ").chars() {
        if start && c.is_alphanumeric() {
            out.extend(c.to_uppercase());
        } else {
            out.push(c);
        }
        start = !c.is_alphanumeric();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn max4() -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "heater_generic heater_box1", "extruder", "heater_bed", "heater_generic chamber", "fan_generic auxiliary_cooling_fan", "motion_report", "gcode_move", "virtual_sdcard", "box_stepper slot0", "gcode_macro T0", "toolhead", "stepper_enable", "idle_timeout"]}));
        p
    }

    #[test]
    fn printer_warnings_are_read_on_every_page() {
        // Calibration's input shaper warning, and the Box tab's Boxes left out of box.cfg.
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "vo_printer_warnings"]}));
        assert_eq!(p.subscription()["objects"]["vo_printer_warnings"], json!(["warnings"]));
    }

    #[test]
    fn a_scheduled_print_is_read_awake_only() {
        // Home shows the scheduled print and its notice; a sleeping screen shows neither.
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["webhooks", "print_stats", crate::data::schedule::OBJECT]}));
        assert_eq!(p.subscription()["objects"][crate::data::schedule::OBJECT], Value::Null);
        assert!(p.subscription()["objects"].as_object().unwrap().contains_key(crate::data::schedule::OBJECT));
        for asleep in [Asleep::Readings, Asleep::Status] {
            p.asleep = Some(asleep);
            assert!(!p.subscription()["objects"].as_object().unwrap().contains_key(crate::data::schedule::OBJECT));
        }
    }

    #[test]
    fn a_sleeping_screen_follows_the_queue_but_not_the_timelapses_progress() {
        let mut p = Printer::default();
        let queue = crate::data::print_queue::OBJECT;
        p.set_objects(&json!({"objects": ["webhooks", "print_stats", queue]}));
        assert_eq!(p.subscription()["objects"][queue], Value::Null);
        p.asleep = Some(Asleep::Readings);
        let fields = p.subscription()["objects"][queue].clone();
        assert_eq!(fields, json!(["entries", "next", "last", "waiting", "error", "takes_over"]));
    }

    #[test]
    fn heaters_come_from_klipper_in_vo_ui_order() {
        let p = max4();
        let names: Vec<(String, usize)> = p.heaters(false).into_iter().map(|h| (h.name, h.series)).collect();
        assert_eq!(names, vec![("Nozzle".into(), 1), ("Bed".into(), 2), ("Chamber".into(), 3)]);
        assert_eq!(p.heaters(true).last().unwrap().name, "Box 1");
        let mut plus5 = Printer::default();
        plus5.set_objects(&json!({"objects": ["extruder", "heater_bed"]}));
        assert_eq!(plus5.heaters(false).len(), 2, "no chamber heater, no chamber tile");
    }

    #[test]
    fn subscribes_only_what_screens_read() {
        let sub = max4().subscription();
        let objects = sub["objects"].as_object().unwrap();
        assert!(objects.contains_key("extruder") && objects.contains_key("heater_generic chamber"));
        assert!(objects.contains_key("box_stepper slot0") && objects.contains_key("fan_generic auxiliary_cooling_fan"));
        assert_eq!(objects["motion_report"], json!(["live_velocity", "live_extruder_velocity"]));
        assert_eq!(objects["gcode_move"], json!(["speed_factor", "extrude_factor", "homing_origin"]));
        assert_eq!(objects["virtual_sdcard"], json!(["is_active", "progress"]));
        assert!(!objects.contains_key("gcode_macro T0"));
        assert_eq!(objects["toolhead"], json!(["homed_axes"]), "not the position");
        assert_eq!(objects["stepper_enable"], json!(["steppers"]), "for the emergency stop");
        assert!(!objects.contains_key("idle_timeout"));
        assert!(!objects.contains_key("print_stats"), "only objects the printer has");
        let mut moving = max4();
        moving.watch_moves = true;
        let sub = moving.subscription();
        assert_eq!(sub["objects"]["toolhead"], json!(["homed_axes", "position", "axis_minimum", "axis_maximum"]));
        assert_eq!(sub["objects"]["idle_timeout"], json!(["state"]));
        let mut calibrating = max4();
        calibrating.watch_calibration = true;
        assert_eq!(calibrating.subscription()["objects"]["idle_timeout"], json!(["state"]));
    }

    #[test]
    fn box_extras_without_its_boxes_list_when_the_controller_carries_them() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["box_extras", "multi_color_controller"]}));
        let sub = p.subscription();
        assert_eq!(sub["objects"]["box_extras"], json!(["b_endstop_state"]));
        assert!(sub["objects"]["multi_color_controller"].as_array().is_some_and(|f| f.contains(&json!("box"))));
        p.set_objects(&json!({"objects": ["box_extras"]}));
        assert_eq!(p.subscription()["objects"]["box_extras"], Value::Null);
    }

    #[test]
    fn keeps_heater_settings_only() {
        let mut p = max4();
        p.set_settings(&json!({"extruder": {"max_temp": 375}, "heater_generic chamber": {"max_temp": 68}, "stepper_x": {}, "extruder_stepper x": {}}));
        let kept: Vec<&String> = p.settings.keys().collect();
        assert_eq!(kept, ["extruder", "heater_generic chamber", "stepper_x"]);
        assert_eq!(p.max_temp("extruder"), Some(375.0));
    }

    #[test]
    fn a_status_written_by_hand_loses_what_no_page_subscribes_to() {
        let mut p = max4();
        p.merge(&json!({"toolhead": {"homed_axes": "xy", "position": [1, 2], "print_time": 3.0}, "mcu": {"load": 1}}));
        assert_eq!(p.status["toolhead"], json!({"homed_axes": "xy", "position": [1, 2]}), "Move and Objects read it");
        assert!(!p.status.contains_key("mcu"));
        p.keep_subscribed();
        assert_eq!(p.status["toolhead"], json!({"homed_axes": "xy"}), "not with another page on show");
    }

    #[test]
    fn page_objects_join_the_subscription_while_shown() {
        let mut p = max4();
        p.set_objects(&json!({"objects": ["exclude_object", "toolhead", "extruder"]}));
        let sub = p.subscription();
        assert_eq!(sub["objects"]["exclude_object"], json!(["objects", "excluded_objects"]));
        assert_eq!(sub["objects"]["toolhead"], json!(["homed_axes"]));
        p.extra.insert("toolhead".into(), json!(["position"]));
        p.extra.insert("exclude_object".into(), Value::Null);
        let sub = p.subscription();
        assert_eq!(sub["objects"]["toolhead"], json!(["homed_axes", "position"]));
        assert_eq!(sub["objects"]["exclude_object"], Value::Null);
    }

    #[test]
    fn keeps_only_the_settings_screens_read() {
        let mut p = max4();
        let profile = json!({"variable_advertised_bed_max_temp": "120"});
        p.set_settings(&json!({"gcode_macro _vo_printer": profile, "gcode_macro PRINT_START": {}}));
        assert_eq!(crate::data::heaters::advertised_max(&p.settings, "heater_bed"), Some(120.0));
        assert!(!p.settings.contains_key("gcode_macro PRINT_START"));
        p.set_settings(&json!({"extruder": {"max_temp": 370}, "heater_generic chamber": {"max_temp": 70}, "printer": {"kinematics": "corexy"}}));
        assert_eq!(p.max_temp("extruder"), Some(370.0));
        assert_eq!(p.max_temp("heater_generic chamber"), Some(70.0));
        assert!(!p.settings.contains_key("printer"));
    }

    #[test]
    fn merges_fields() {
        let mut p = max4();
        p.merge(&json!({"extruder": {"temperature": 41.0, "target": 0.0}, "webhooks": {"state": "ready", "state_message": "Printer is ready"}}));
        p.merge(&json!({"extruder": {"temperature": 42.5}}));
        assert_eq!(p.num("extruder", "temperature"), Some(42.5));
        assert_eq!(p.num("extruder", "target"), Some(0.0));
        assert_eq!(p.klippy, Klippy::Ready);
        p.merge(&json!({"webhooks": {"state": "shutdown", "state_message": "MCU 'mcu' shutdown: Timer too close"}}));
        assert_eq!(p.klippy, Klippy::Shutdown);
        assert!(p.klippy_message.contains("Timer too close"));
    }

    #[test]
    fn box_controller_updates_keep_the_nested_keys_they_leave_out() {
        // The Max 4 sends `box` with only the changed keys once a second (box0_aht20_temp and the like).
        let mut p = max4();
        p.merge(&json!({"multi_color_controller": {"box": {"b_endstop_state": 0, "last_load_slot": "slot4", "box0_aht20_temp": 25.7}}}));
        p.merge(&json!({"multi_color_controller": {"box": {"box0_aht20_temp": 25.76}}}));
        let b = p.get("multi_color_controller", "box");
        assert_eq!(b["b_endstop_state"], json!(0));
        assert_eq!(b["box0_aht20_temp"], json!(25.76));
        // A level further down, as `extra.filament_info`.
        p.merge(
            &json!({"multi_color_controller": {"extra": {"filament_info": {"filament_id": "QFA00", "min_temp": 190}}}}),
        );
        p.merge(&json!({"multi_color_controller": {"extra": {"filament_info": {"min_temp": 200}}}}));
        assert_eq!(
            p.get("multi_color_controller", "extra")["filament_info"],
            json!({"filament_id": "QFA00", "min_temp": 200})
        );
        // Other objects' fields still arrive whole.
        p.merge(&json!({"box_extras": {"buffer": {"photo0": true, "photo1": false}}}));
        p.merge(&json!({"box_extras": {"buffer": {"photo0": false}}}));
        assert_eq!(p.get("box_extras", "buffer"), &json!({"photo0": false}));
    }

    #[test]
    fn history_loads_then_grows_a_sample_a_second() {
        let mut p = max4();
        let temps: Vec<f64> = (0..1200).map(|i| 20.0 + i as f64 / 100.0).collect();
        p.load_temperature_store(&json!({"extruder": {"temperatures": temps, "targets": vec![0.0; 1200]}}));
        let log = &p.logs["extruder"];
        assert_eq!(log.temps.len(), HISTORY);
        assert_eq!(*log.temps.back().unwrap(), 31.99);
        assert_eq!(log.first + log.temps.len() as u64, p.clock + 1);
        p.merge(&json!({"extruder": {"temperature": 50.0, "target": 0.0}}));
        p.sample();
        let log = &p.logs["extruder"];
        assert_eq!(log.temps.len(), HISTORY);
        assert_eq!(*log.temps.back().unwrap(), 50.0);
        assert_eq!(log.first + log.temps.len() as u64, p.clock + 1);
    }

    #[test]
    fn the_temperature_store_keeps_the_heaters_only() {
        let mut p = max4();
        let series = json!({"temperatures": [20.0, 21.0], "targets": [0.0, 0.0]});
        p.load_temperature_store(&json!({
            "extruder": series, "heater_generic chamber": series, "temperature_sensor mcu_temp": series, "aht20_f box": series
        }));
        let mut kept: Vec<&str> = p.logs.keys().map(String::as_str).collect();
        kept.sort();
        assert_eq!(kept, ["extruder", "heater_generic chamber"]);
    }

    #[test]
    fn the_box_flow_and_the_boxs_fields_are_subscribed() {
        let mut p = max4();
        p.set_objects(
            &json!({"objects": ["vo_box_motion", "multi_color_controller", "box_extras", "fan", "vo_box_rfid"]}),
        );
        let sub = p.subscription();
        assert_eq!(sub["objects"]["vo_box_motion"], json!(["task", "busy", "tool_change", "feed_stopped", "run_out"]));
        assert_eq!(sub["objects"]["multi_color_controller"], json!(["box", "extra", "box_warning_info"]));
        assert_eq!(sub["objects"]["box_extras"], json!(["b_endstop_state"]));
        assert_eq!(sub["objects"]["fan"], json!(["speed"]));
        assert_eq!(sub["objects"]["vo_box_rfid"], json!(["job", "slot_tags", "blank_tags"]));
        let measured = crate::data::measured::OBJECT;
        p.set_objects(&json!({"objects": ["vo_box_spare_slots", measured]}));
        let fields = p.subscription()["objects"][measured].clone();
        for field in ["curves", "flows", "hotend", "hotends", "limit", "unlimited", "slowing"] {
            assert!(fields.as_array().unwrap().contains(&json!(field)), "{field}");
        }
        assert_eq!(p.subscription()["objects"]["vo_box_spare_slots"], json!(["print_slots", "moving", "queued"]));
    }

    #[test]
    fn a_sleeping_screen_subscribes_what_its_screensaver_shows() {
        let mut p = max4();
        let mut objects = p.objects.clone();
        objects
            .extend(["print_stats", "box_extras", "multi_color_controller", "vo_box_motion", "fan"].map(String::from));
        p.set_objects(&json!({ "objects": objects }));
        let awake = p.subscription();
        p.asleep = Some(Asleep::Readings);
        let readings = p.subscription();
        let names = |v: &Value| {
            let mut names: Vec<String> = v["objects"].as_object().unwrap().keys().cloned().collect();
            names.sort();
            names
        };
        assert_eq!(
            names(&readings),
            [
                "extruder",
                "heater_bed",
                "heater_generic chamber",
                "heater_generic heater_box1",
                "print_stats",
                "stepper_enable",
                "virtual_sdcard",
                "webhooks"
            ]
        );
        assert_eq!(readings["objects"]["extruder"], json!(["temperature", "target"]));
        p.asleep = Some(Asleep::Status);
        assert_eq!(p.subscription()["objects"]["vo_box_motion"], json!(["busy"]));
        assert!(p.subscription()["objects"].get("box_extras").is_none());
        p.asleep = Some(Asleep::Boxes);
        let boxes = p.subscription();
        assert!(boxes["objects"].get("multi_color_controller").is_some());
        assert_eq!(boxes, awake, "Spools reads all the screen does but a page's own objects");
        assert!(narrows(&awake, &readings) && !narrows(&readings, &awake) && !narrows(&awake, &awake));
        p.extra = Map::from_iter([("toolhead".to_string(), json!(["position"]))]);
        p.asleep = None;
        let objects_page = p.subscription();
        p.asleep = Some(Asleep::Boxes);
        assert!(narrows(&objects_page, &p.subscription()));
    }

    #[test]
    fn trends() {
        let flat = vec![26.0f32; 40];
        assert_eq!(trend(&flat, 0.0), None);
        assert_eq!(trend(&[60.0; 40], 60.0), Some(Trend::Holding));
        assert_eq!(trend(&[100.0; 40], 250.0), Some(Trend::Steady));
        // An off nozzle drifting with the room (+0.8° a minute, then −0.8°) says nothing.
        let drift: Vec<f32> = (0..40).map(|i| 26.0 + i as f32 * 0.8 / 60.0).collect();
        assert_eq!(trend(&drift, 0.0), None);
        let drift: Vec<f32> = (0..40).map(|i| 28.0 - i as f32 * 0.8 / 60.0).collect();
        assert_eq!(trend(&drift, 0.0), None);
        assert_eq!(trend(&flat[..20], 0.0), None);
        let cooling: Vec<f32> = (0..40).map(|i| 60.0 - i as f32 * 0.07).collect();
        match trend(&cooling, 0.0) {
            Some(Trend::Rate(r)) => assert!((r + 4.2).abs() < 0.01, "{r}"),
            other => panic!("{other:?}"),
        }
        assert_eq!(rate_text(-4.2), "−4.2°/min");
        assert_eq!(rate_text(12.4), "+12°/min");
        let heating: Vec<f32> = (0..40).map(|i| 100.0 + i as f32).collect();
        assert!(matches!(trend(&heating, 250.0), Some(Trend::Eta(_))));
        assert_eq!(trend(&[249.5; 40], 250.0), Some(Trend::Holding));
        let mut gap = flat.clone();
        gap[20] = 0.0;
        assert_eq!(trend(&gap, 0.0), None);
        // Read from a log's ring buffer where it wraps, as the screens read it, the trend is the same.
        let mut ring: VecDeque<f32> = (0..600).map(|i| 300.0 - i as f32 * 0.07).collect();
        for i in 0..250 {
            ring.pop_front();
            ring.push_back(258.0 - i as f32 * 0.07);
        }
        assert!(ring.as_slices().1.len() >= 40, "the last samples are split from the first");
        let copied: Vec<f32> = ring.iter().copied().collect();
        assert_eq!(trend(&ring, 0.0), trend(&copied, 0.0));
        assert!(matches!(trend(&ring, 0.0), Some(Trend::Rate(_))));
    }

    #[test]
    fn pretty_names() {
        assert_eq!(pretty_name("heater_generic chamber"), "Chamber");
        assert_eq!(pretty_name("fan_generic auxiliary_cooling_fan"), "Auxiliary Cooling Fan");
        assert_eq!(heater_name("heater_generic heater_box2"), "Box 2");
        assert_eq!(heater_label("heater_generic chamber", Language::Russian), "Камера");
        assert_eq!(heater_label("heater_generic settings", Language::Russian), "Settings");
    }
}
