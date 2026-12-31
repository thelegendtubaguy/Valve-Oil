//! Settings → Printer: Valve Oil's printer settings VO UI shows in its Settings, saved on the printer with `SAVE_VARIABLE`
//! as VO UI saves them, under the names of VO UI's pages: Alerts, Camera and timelapse, Filament and Box, Hardware, and
//! Printing. VO UI gives each a page of its own, and here they are headings on one tab, as the tabs fill the top bar. The
//! camera's only card is a way to the timelapse's settings. Motors off when idle, and the auxiliary fan's speed while the
//! chamber heats, are rows of choices, drawn as Screen's Sleep when idle, as is what a Box slot runout does, with a Box.
//! The load alert's tune opens a list, as VO UI's `<select>`, with Play beside it, and its light is a switch, as is the
//! light when a print finishes. Skew correction opens a list of Off and the skew profiles, which VO UI's Tune → Skew adds,
//! once there is one. The bed mesh's area and probe points (`vo_bed_mesh_grid`) are a card of their own, each X and Y a
//! value that opens the number keypad. Polar cooler attached is a switch on printers with the cooler's pin, as is
//! Quiet Z motors while printing on the Max 4, the filament cutter's cuts are counted with Blade replaced beside them,
//! and the fitted hotend and measuring new filaments during prints show on those that measure. Quiet hours are a card
//! of their own: the switch and, while it's on, the start and end hours each opening a grid of the day's hours, the
//! print speed and exhaust fan limit as − value +, and the lights and beeper switches. As in VO UI, a row that does
//! nothing while a switch is off shows once that switch is on.

use super::super::{filament_measure, hotend};
use super::{open_button, row, row_height, stepper, Act, Choose, MeshKeypad};
use crate::data::box_model::{runout_mode, RunoutMode};
use crate::data::control;
use crate::data::files;
use crate::data::gcode;
use crate::data::i18n::{plural, Language};
use crate::data::lights::CASELIGHT_PIN;
use crate::data::measured;
use crate::data::mesh_grid::{self, Field, Grid};
use crate::data::printer::Printer;
use crate::data::qbox;
use crate::data::skew;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::{content, RAIL};
use crate::screens::scroll;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::keypad::{self, KeypadLook};
use crate::ui::picker::{self, Choice};
use crate::ui::step::Step;
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, CONTROL, SEMIBOLD};

/// `vo_motors_off_minutes`' choices (`MOTORS_OFF_MINUTES` in VO UI's `state/vo-settings.ts`); 0 is never.
pub const MOTORS_OFF_CHOICES: [u32; 5] = [0, 5, 10, 30, 60];
const MOTORS_OFF_DEFAULT: u32 = 5;

/// The saved minutes as VO UI reads them: one of the choices, or the default for anything else.
pub fn motors_off_minutes(p: &Printer) -> u32 {
    let v = p.variable("vo_motors_off_minutes");
    let n = v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()));
    MOTORS_OFF_CHOICES.into_iter().find(|m| n == Some(*m as f64)).unwrap_or(MOTORS_OFF_DEFAULT)
}

/// `vo_chamber_heat_aux_fan`'s speeds in % (`CHAMBER_HEAT_AUX_FAN` in VO UI's `state/vo-settings.ts`); 0 is off.
pub const CHAMBER_AUX_FAN_CHOICES: [u32; 5] = [0, 25, 50, 75, 100];
const CHAMBER_AUX_FAN_DEFAULT: u32 = 50;

/// The saved speed as VO UI reads it: one of the choices, or the default for anything else.
pub fn chamber_aux_fan(p: &Printer) -> u32 {
    let v = p.variable("vo_chamber_heat_aux_fan");
    let n = v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse().ok()));
    CHAMBER_AUX_FAN_CHOICES.into_iter().find(|m| n == Some(*m as f64)).unwrap_or(CHAMBER_AUX_FAN_DEFAULT)
}

/// The chamber's auxiliary fan row shows with a chamber heater and an auxiliary fan (VO UI's `when`).
fn chamber_aux_fan_row(p: &Printer) -> bool {
    p.has("heater_generic chamber") && p.has("fan_generic auxiliary_cooling_fan")
}

/// `vo_load_alert_tune`'s choices (`LOAD_ALERT_TUNES` in VO UI's `state/vo-settings.ts`) with VO UI's names.
pub const TUNES: [(&str, &str); 7] = [
    ("fanfare", "Fanfare"),
    ("chime", "Chime"),
    ("cuckoo", "Cuckoo"),
    ("arcade", "Arcade"),
    ("robot", "Robot"),
    ("waltz", "Waltz"),
    ("off", "Off"),
];
const TUNE_DEFAULT: &str = "fanfare";

/// The saved tune as VO UI reads it: one of the choices, or the default for anything else.
pub fn tune(p: &Printer) -> &'static str {
    let v = p.variable("vo_load_alert_tune");
    let saved = v.as_str().map(|s| s.trim().to_lowercase());
    TUNES.iter().map(|(id, _)| *id).find(|id| saved.as_deref() == Some(*id)).unwrap_or(TUNE_DEFAULT)
}

/// A saved switch as VO UI reads one: `default` while unsaved.
fn switch(p: &Printer, name: &str, default: bool) -> bool {
    match p.variable(name) {
        serde_json::Value::Null => default,
        serde_json::Value::String(s) => {
            ["1", "true", "yes", "on", "enable", "enabled"].contains(&s.trim().to_lowercase().as_str())
        }
        serde_json::Value::Bool(b) => *b,
        v => v.as_f64().is_some_and(|n| n != 0.0),
    }
}

/// Whether the load alert lights the RGB light: on unless saved off.
pub fn alert_light(p: &Printer) -> bool {
    switch(p, "vo_load_alert_light", true)
}

/// Whether the RGB light breathes when a print finishes: on unless saved off.
pub fn finish_light(p: &Printer) -> bool {
    switch(p, "vo_finish_light", true)
}

/// The finished print light's row shows with `vo_finish_light` and the RGB light (VO UI's `when`).
fn finish_light_row(p: &Printer) -> bool {
    p.has("vo_finish_light") && p.has("neopixel RGB")
}

/// Whether prints measure their Z offset first: off unless saved on.
pub fn measure_z_offset(p: &Printer) -> bool {
    switch(p, MEASURE_Z_OFFSET, false)
}

/// Whether print start pauses when it can't measure the Z offset: on unless saved off.
pub fn measure_z_offset_pause(p: &Printer) -> bool {
    switch(p, "vo_measure_z_offset_pause", true)
}

/// Valve Oil's Z offset measurement, whose card shows only with it.
const MEASURE_Z_OFFSET: &str = "vo_measure_z_offset";
const MEASURE_Z_OFFSET_TITLE: &str = "Measure Z offset before each print";
const MEASURE_Z_OFFSET_SUB: &str = "Needs Valve Oil's start G-code in your slicer.";
const MEASURE_Z_OFFSET_PAUSE_TITLE: &str = "Pause if the Z offset can't be measured";

/// Whether prints measure a filament the first time they use it: off unless saved on.
pub fn measure_new_filaments(p: &Printer) -> bool {
    switch(p, "vo_measure_new_filaments", false)
}
const HOTEND_TITLE: &str = "Hotend";
const MEASURE_NEW_FILAMENTS_TITLE: &str = "Measure new filaments during prints";
const MEASURE_NEW_FILAMENTS_SUB: &str = "Adds about 12 minutes the first time a print uses one.";

const FINISH_LIGHT_TITLE: &str = "Breathe the RGB light when a print finishes";

/// Valve Oil's quiet hours module, whose card shows only with it.
pub const QUIET_HOURS: &str = "vo_quiet_hours";
/// `vo_quiet_hours_start` and `vo_quiet_hours_end` while unsaved.
const QUIET_HOURS_DEFAULT: [u32; 2] = [22, 8];
const QUIET_LIGHTS: &str = "vo_quiet_hours_lights";
const QUIET_BEEPER: &str = "vo_quiet_hours_beeper";

/// Whether quiet hours are on: off unless saved on.
pub fn quiet_hours_on(p: &Printer) -> bool {
    switch(p, QUIET_HOURS, false)
}

/// A saved hour as VO UI's `voWindowValue` reads it: a whole number from 0 to 23, else `default`.
fn hour(v: &serde_json::Value, default: u32) -> u32 {
    let n = match v {
        serde_json::Value::Number(n) => n.as_f64(),
        serde_json::Value::String(s) if !s.trim().is_empty() => s.trim().parse::<f64>().ok(),
        _ => None,
    };
    n.filter(|n| n.fract() == 0.0 && (0.0..=23.0).contains(n)).map_or(default, |n| n as u32)
}

/// Quiet hours' saved start and end hours.
pub fn quiet_window(p: &Printer) -> [u32; 2] {
    let [start, end] = QUIET_HOURS_DEFAULT;
    [hour(p.variable("vo_quiet_hours_start"), start), hour(p.variable("vo_quiet_hours_end"), end)]
}

/// Quiet hours' numbers, each a percentage stepped with − and +.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QuietNumber {
    /// `vo_quiet_hours_speed`: the share of a print's speed and acceleration.
    Speed,
    /// `vo_quiet_hours_exhaust`: the most the exhaust fan runs.
    Exhaust,
}

impl QuietNumber {
    pub fn variable(self) -> &'static str {
        match self {
            QuietNumber::Speed => "vo_quiet_hours_speed",
            QuietNumber::Exhaust => "vo_quiet_hours_exhaust",
        }
    }

    /// The least, the most, the step, and the default, as VO UI's `VO_SETTINGS` has them.
    fn range(self) -> (f64, f64, f64, f64) {
        match self {
            QuietNumber::Speed => (50.0, 100.0, 5.0, 75.0),
            QuietNumber::Exhaust => (0.0, 100.0, 10.0, 50.0),
        }
    }

    /// The saved number as VO UI reads it: kept in the range, or the default when it isn't a number.
    pub fn read(self, p: &Printer) -> f64 {
        let (min, max, _, default) = self.range();
        let v = p.variable(self.variable());
        let n = v.as_f64().or_else(|| v.as_str().and_then(|s| s.trim().parse::<f64>().ok()));
        n.filter(|n| n.is_finite()).map_or(default, |n| n.clamp(min, max))
    }

    /// The number − or + gives from `value`, as VO UI's `Stepper` steps it, or None at the end of the range.
    pub fn step(self, value: f64, up: bool) -> Option<f64> {
        let (min, max, step, _) = self.range();
        if (up && value >= max) || (!up && value <= min) {
            return None;
        }
        Some((value + if up { step } else { -step }).clamp(min, max))
    }
}

/// Quiet hours' rows, top to bottom, on this printer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum QuietRow {
    Switch,
    Hours,
    Speed,
    Exhaust,
    Lights,
    Beeper,
}

/// The rows Quiet hours shows (VO UI's `when` and `needs`): none without the module, only the switch while it's off, the
/// exhaust fan's with it, the lights' with the chamber light or the RGB light, and the beeper's with `vo_beeper`.
fn quiet_rows(p: &Printer) -> Vec<QuietRow> {
    if !p.has(QUIET_HOURS) {
        return Vec::new();
    }
    if !quiet_hours_on(p) {
        return vec![QuietRow::Switch];
    }
    let mut rows = vec![QuietRow::Switch, QuietRow::Hours, QuietRow::Speed];
    if p.has("fan_generic chamber_circulation_fan") {
        rows.push(QuietRow::Exhaust);
    }
    if p.has(CASELIGHT_PIN) || p.has("neopixel RGB") {
        rows.push(QuietRow::Lights);
    }
    if p.has("vo_beeper") {
        rows.push(QuietRow::Beeper);
    }
    rows
}

const QUIET_HOURS_TITLE: &str = "Quiet hours";
const QUIET_INVALID: &str = "Pick a different start and end hour.";

/// A row's title and the line under it.
fn quiet_title(row: QuietRow) -> (&'static str, Option<&'static str>) {
    match row {
        QuietRow::Switch => (QUIET_HOURS_TITLE, None),
        QuietRow::Hours => ("Hours", None),
        QuietRow::Speed => ("Print speed", Some("Prints run at this share of their speed and acceleration.")),
        QuietRow::Exhaust => ("Exhaust fan limit", None),
        QuietRow::Lights => ("Lights off", Some("Not during a print with timelapse on.")),
        QuietRow::Beeper => ("Beeper off", None),
    }
}

/// The hours shown: the unsaved pair picked equal, or the saved ones.
fn quiet_hours_shown(s: &State, draft: Option<[u32; 2]>) -> [u32; 2] {
    draft.unwrap_or_else(|| quiet_window(&s.printer))
}

/// The Hours row's title, which VO UI words apart from a length of time in Hungarian.
fn hours_title(ui: &Ui<Action>) -> &'static str {
    match ui.locale() {
        Language::Hungarian => "Időszak",
        Language::Chinese => "时段",
        Language::Japanese => "時間帯",
        _ => ui.tr("Hours"),
    }
}

/// The word between the start and end hours, VO UI's `window_to`.
fn hours_to(language: Language) -> &'static str {
    match language {
        Language::English => "to",
        Language::French => "à",
        Language::Hungarian => "–",
        Language::Russian => "до",
        Language::Chinese => "至",
        Language::Japanese => "〜",
    }
}

/// An hour on the printer's clock (`docs/settings.md#clock`), as VO UI's `fmtHour` shows it.
pub fn hour_label(s: &State, hour: u32) -> String {
    crate::data::format::hour(hour, s.twelve_hour, s.language())
}

/// The width of an hour's button, as [`open_button`] draws it.
fn hour_button_w(ui: &Ui<Action>, s: &State, hour: u32) -> f32 {
    16.0 + ui.measure(&hour_label(s, hour), &TextStyle::new(17.0, CONTROL)) + 10.0 + 18.0 + 12.0
}

/// The width of the start and end hours with the word between them.
fn hours_controls_w(ui: &Ui<Action>, s: &State, [start, end]: [u32; 2]) -> f32 {
    let to = ui.measure(hours_to(ui.locale()), &TextStyle::new(17.0, 400));
    hour_button_w(ui, s, start) + 10.0 + to + 10.0 + hour_button_w(ui, s, end)
}

/// The Hours row's line under its title: why the hours aren't saved, wrapped beside the hours.
fn hours_error(ui: &Ui<Action>, s: &State, hours: [u32; 2]) -> Vec<String> {
    if hours[0] != hours[1] {
        return Vec::new();
    }
    let width = viewport().w - 32.0 - hours_controls_w(ui, s, hours) - GAP;
    widgets::wrap(ui, ui.tr(QUIET_INVALID), &TextStyle::new(14.0, 400), width, 2)
}

fn quiet_row_height(ui: &Ui<Action>, s: &State, row: QuietRow, hours: [u32; 2]) -> f32 {
    match row {
        QuietRow::Hours => ROW.max(12.0 + lh(17.0) + hours_error(ui, s, hours).len() as f32 * lh(14.0)),
        _ => row_height(ui, viewport().w, quiet_title(row).1.map(|sub| ui.tr(sub)), ROW),
    }
}

fn quiet_card_height(ui: &Ui<Action>, s: &State, draft: Option<[u32; 2]>) -> f32 {
    let hours = quiet_hours_shown(s, draft);
    quiet_rows(&s.printer).into_iter().map(|row| quiet_row_height(ui, s, row, hours)).sum()
}

/// The Quiet hours card at `y`.
fn quiet_card(ui: &mut Ui<Action>, s: &State, draft: Option<[u32; 2]>, y: f32) {
    let c = viewport();
    let p = &s.printer;
    let ready = p.ready();
    let on = quiet_hours_on(p);
    let hours = quiet_hours_shown(s, draft);
    let card = Rect::new(c.x, y, c.w, quiet_card_height(ui, s, draft));
    widgets::card(ui, card);
    let mut top = y;
    for (i, kind) in quiet_rows(p).into_iter().enumerate() {
        let at = Rect::new(c.x, top, c.w, quiet_row_height(ui, s, kind, hours));
        let (title, sub) = quiet_title(kind);
        let sub = sub.map(|sub| ui.tr(sub));
        let switch_row = |ui: &mut Ui<Action>, name: &'static str, on: bool| {
            let r = row(ui, at, title, sub, i == 0);
            let (tx, ty) = (r.right() - toggle::WIDTH, r.center_y() - toggle::HEIGHT / 2.0);
            toggle::toggle(ui, tx, ty, on, at, Action::Settings(Act::QuietSwitch(name, !on)), ready);
        };
        match kind {
            QuietRow::Switch => switch_row(ui, QUIET_HOURS, on),
            QuietRow::Hours => hours_row(ui, s, at, hours, ready),
            QuietRow::Speed | QuietRow::Exhaust => {
                let n = if kind == QuietRow::Speed { QuietNumber::Speed } else { QuietNumber::Exhaust };
                let r = row(ui, at, title, sub, i == 0);
                let value = n.read(p);
                let act = |up| n.step(value, up).filter(|_| ready).map(|_| Action::Settings(Act::QuietStep(n, up)));
                let shown = format!("{}%", gcode::number(value));
                stepper(ui, r.right(), r.center_y(), &shown, act(false), act(true));
            }
            QuietRow::Lights => switch_row(ui, QUIET_LIGHTS, switch(p, QUIET_LIGHTS, true)),
            QuietRow::Beeper => switch_row(ui, QUIET_BEEPER, switch(p, QUIET_BEEPER, true)),
        }
        top = at.bottom();
    }
}

/// The Hours row: its title, why the hours aren't saved when they're equal, and the start and end hours, each opening
/// the day's hours.
fn hours_row(ui: &mut Ui<Action>, s: &State, at: Rect, hours: [u32; 2], ready: bool) {
    let t = ui.theme;
    let (line, ink, ink_2, bad) = (t.line, t.ink, t.ink_2, t.bad);
    ui.push(Step::Box { r: Rect::new(at.x, at.y, at.w, 1.0), radius: 0.0, fill: line, ring: None });
    let inner = Rect::new(at.x, at.y + 1.0, at.w, at.h - 1.0).inset_xy(16.0, 6.0);
    let error = hours_error(ui, s, hours);
    let mut y = inner.center_y() - (lh(17.0) + error.len() as f32 * lh(14.0)) / 2.0;
    widgets::text(ui, inner.x, y, lh(17.0), hours_title(ui), TextStyle::new(17.0, SEMIBOLD), ink);
    y += lh(17.0);
    for l in &error {
        widgets::text(ui, inner.x, y, lh(14.0), l, TextStyle::new(14.0, 400), bad);
        y += lh(14.0);
    }
    let cy = inner.center_y();
    let pick = |end| Action::Settings(Act::Choose(Some(Choose::QuietHour(end))));
    let end = open_button(ui, inner.right(), cy, &hour_label(s, hours[1]), pick(1), ready);
    let to = hours_to(ui.locale());
    let style = TextStyle::new(17.0, 400);
    let to_x = end.x - 10.0 - ui.measure(to, &style);
    widgets::text(ui, to_x, cy - lh(17.0) / 2.0, lh(17.0), to, style, ink_2);
    open_button(ui, to_x - 10.0, cy, &hour_label(s, hours[0]), pick(0), ready);
}

/// Polar cooler attached shows on printers with the cooler's pin (VO UI's `when`).
fn polar_cooler_row(p: &Printer) -> bool {
    p.has(crate::data::control::POLAR_COOLER)
}

const POLAR_COOLER_TITLE: &str = "Polar cooler attached";

/// Whether the Max 4's Z motors stay in their quiet mode while it prints: on unless saved off.
pub fn quiet_z_motors(p: &Printer) -> bool {
    switch(p, "vo_quiet_z_motors", true)
}

/// The Z motors' row shows with QIDI's closed-loop X/Y drivers, which only the Max 4 has (VO UI's `when`).
fn quiet_z_motors_row(p: &Printer) -> bool {
    p.has("closed_loop x")
}

const QUIET_Z_MOTORS_TITLE: &str = "Quiet Z motors while printing";

const CUTTER_TITLE: &str = "Filament cutter";
const BLADE_REPLACED: &str = "Blade replaced";

/// How many cuts the blade in use made and since when, as VO UI's `CutterBlade` says it. None without a count.
fn cutter_text(s: &State) -> Option<String> {
    let cuts = control::cut_count(&s.printer)?;
    let language = s.language();
    let ago = |at| crate::data::format::ago(at, s.now, language);
    let (blade, total) = (cuts.blade, cuts.total);
    let made = match language {
        Language::English => format!("{blade} {}", if blade == 1 { "cut" } else { "cuts" }),
        Language::French => format!("{blade} {}", if blade < 2 { "coupe" } else { "coupes" }),
        Language::Russian => format!("{blade} {}", plural(blade, "рез", "реза", "резов")),
        Language::Hungarian => format!("{blade} vágás"),
        Language::Chinese => format!("已切割 {blade} 次"),
        Language::Japanese => format!("{blade} 回カット"),
    };
    let since = |at| match language {
        Language::English => format!("Counting started {}", ago(at)),
        Language::French => format!("Comptage commencé {}", ago(at)),
        Language::Russian => format!("Начало подсчёта: {}", ago(at)),
        Language::Hungarian => format!("Számlálás kezdete: {}", ago(at)),
        Language::Chinese => format!("开始计数：{}", ago(at)),
        Language::Japanese => format!("カウント開始: {}", ago(at)),
    };
    let replaced = |at| match language {
        Language::English => format!("Blade replaced {} · {total} in total", ago(at)),
        Language::French => format!("Lame remplacée {} · {total} au total", ago(at)),
        Language::Russian => format!("Замена лезвия: {} · Всего {total}", ago(at)),
        Language::Hungarian => format!("Pengecsere: {} · Összesen {total}", ago(at)),
        Language::Chinese => format!("刀片更换：{} · 共 {total} 次", ago(at)),
        Language::Japanese => format!("刃の交換: {} · 合計 {total} 回", ago(at)),
    };
    Some(match (cuts.replaced, cuts.since) {
        (Some(at), _) => format!("{made} · {}", replaced(at)),
        (None, _) if total == 0 => crate::data::i18n::text(language, "No cuts counted yet").to_string(),
        (None, Some(at)) => format!("{made} · {}", since(at)),
        (None, None) => made,
    })
}

fn cutter_row_height(ui: &Ui<Action>, text: &str) -> f32 {
    row_height(ui, viewport().w, Some(text), ROW)
}

/// The runout row shows with `vo_box_runout_continue` and a Box (VO UI's `when`).
fn runout_row(p: &Printer) -> bool {
    p.has("vo_box_runout_continue") && qbox::box_count(p) > 0
}

const RUNOUT_TITLE: &str = "When a spool runs out";

/// The load alert's rows show (VO UI's `when`): the tune with `vo_load_alert`, the light also with the RGB light.
fn alert_rows(p: &Printer) -> (bool, bool) {
    let tune = p.has("vo_load_alert");
    (tune, tune && p.has("neopixel RGB"))
}

const SKEW_TITLE: &str = "Skew correction";

/// The skew correction row's height, with room for what a running print keeps.
fn skew_row_height(ui: &Ui<Action>, s: &State) -> f32 {
    row_height(ui, viewport().w, skew::print_note(&s.printer, s.language()).as_deref(), ROW)
}

const ROW: f32 = 61.0;
const GAP: f32 = 12.0;

/// The bed mesh card's rows, by [`Field`].
const MESH_TITLES: [&str; 3] = ["Bed mesh minimum", "Bed mesh maximum", "Bed mesh probe points"];
const MESH_RESTART: &str = "Takes effect when Klipper next restarts.";
/// A value button's width, the X or Y before it and its gap, and the room under a row for its Reset.
const MESH_VALUE_W: f32 = 104.0;
const MESH_AXIS_GAP: f32 = 8.0;
const MESH_RESET_H: f32 = 48.0;

fn mesh_title(f: Field) -> &'static str {
    MESH_TITLES[f as usize]
}

/// A value as the card shows it: "15 mm", or a count, "7".
fn mesh_value(f: Field, v: f64) -> String {
    match f {
        Field::Count => gcode::number(v),
        _ => format!("{} mm", gcode::number(v)),
    }
}

/// Reset's label: printer.cfg's value, "15, 15 mm" or "7 × 7".
fn mesh_reset_label(language: Language, f: Field, [x, y]: [f64; 2]) -> String {
    let value = match f {
        Field::Count => format!("{} × {}", gcode::number(x), gcode::number(y)),
        _ => format!("{}, {} mm", gcode::number(x), gcode::number(y)),
    };
    match language {
        Language::Hungarian => format!("Vissza: {value}"),
        Language::English => format!("Reset to {value}"),
        Language::French => format!("Remettre à {value}"),
        Language::Russian => format!("Сбросить: {value}"),
        Language::Chinese => format!("重置为 {value}"),
        Language::Japanese => format!("{value} にリセット"),
    }
}

/// The keypad's entry as the value Set saves: a whole number in the range.
pub fn mesh_entry(grid: &Grid, k: &MeshKeypad) -> Option<f64> {
    let (low, high) = grid.range(k.field, k.axis);
    k.entry.parse::<u32>().ok().map(f64::from).filter(|v| (low..=high).contains(v))
}

/// The width of a row's X and Y values, with their letters and the gap between them.
fn mesh_controls_w(ui: &Ui<Action>) -> f32 {
    let letter = |l| ui.measure(l, &TextStyle::new(16.0, SEMIBOLD));
    letter("X") + letter("Y") + 2.0 * (MESH_AXIS_GAP + MESH_VALUE_W) + GAP
}

/// A field's row height: room under it for Reset while its value isn't printer.cfg's.
fn mesh_row_height(ui: &Ui<Action>, grid: &Grid, f: Field) -> f32 {
    control_row_height(ui, viewport().w, mesh_title(f), mesh_controls_w(ui))
        + if grid.differs(f) { MESH_RESET_H } else { 0.0 }
}

fn mesh_note_height() -> f32 {
    lh(14.0) + 24.0
}

fn mesh_card_height(ui: &Ui<Action>, grid: &Grid) -> f32 {
    Field::ALL.iter().map(|f| mesh_row_height(ui, grid, *f)).sum::<f32>() + mesh_note_height()
}

/// The bed mesh card at `y`, its rows' values opening the keypad and Reset where a value isn't printer.cfg's, then
/// when the values take effect.
fn mesh_card(ui: &mut Ui<Action>, grid: &Grid, y: f32, enabled: bool) {
    let c = viewport();
    let card = Rect::new(c.x, y, c.w, mesh_card_height(ui, grid));
    widgets::card(ui, card);
    let t = ui.theme;
    let (ink_3, line) = (t.ink_3, t.line);
    let letter_style = TextStyle::new(16.0, SEMIBOLD);
    let mut top = y;
    for (i, f) in Field::ALL.into_iter().enumerate() {
        let h = mesh_row_height(ui, grid, f);
        let reset = grid.differs(f);
        let upper = Rect::new(c.x, top, c.w, h - if reset { MESH_RESET_H } else { 0.0 });
        let r = control_row(ui, upper, mesh_title(f));
        if i > 0 {
            ui.push(Step::Box { r: Rect::new(c.x, top, c.w, 1.0), radius: 0.0, fill: line, ring: None });
        }
        let mut x = r.right() - mesh_controls_w(ui);
        for (axis, letter) in ["X", "Y"].into_iter().enumerate() {
            let lw = ui.measure(letter, &letter_style);
            widgets::text(ui, x, r.center_y() - lh(16.0) / 2.0, lh(16.0), letter, letter_style, ink_3);
            x += lw + MESH_AXIS_GAP;
            let value = mesh_value(f, grid.value(f)[axis]);
            let b = Rect::new(x, r.center_y() - 22.0, MESH_VALUE_W, 44.0);
            let action = Action::Settings(Act::MeshOpen(f, axis));
            widgets::button(ui, b, ButtonKind::Plain, Label::new(&value, 17.0), action, enabled);
            x += MESH_VALUE_W + GAP;
        }
        if reset {
            let label = mesh_reset_label(ui.locale(), f, grid.configured(f));
            let label = Label::new(&label, 16.0).icon(Icon::RotateCcw, 16.0);
            let w = label.width(ui) + 32.0;
            let b = Rect::new(c.x + 16.0, upper.bottom() - 2.0, w, 40.0);
            widgets::button(ui, b, ButtonKind::Plain, label, Action::Settings(Act::MeshReset(f)), enabled);
        }
        top += h;
    }
    ui.push(Step::Box { r: Rect::new(c.x, top, c.w, 1.0), radius: 0.0, fill: line, ring: None });
    let note = ui.tr(MESH_RESTART);
    widgets::text_fit(ui, c.x + 16.0, top + 12.0, lh(14.0), note, TextStyle::new(14.0, 400), ink_3, c.w - 32.0);
}

/// The bed mesh keypad, over the pane.
pub fn mesh_keypad(ui: &mut Ui<Action>, s: &State, k: Option<&MeshKeypad>) {
    let (Some(k), Some(grid)) = (k, mesh_grid::read(&s.printer)) else { return };
    let (low, high) = grid.range(k.field, k.axis);
    let unit = if k.field == Field::Count { "" } else { " mm" };
    let range = match s.language() {
        Language::Hungarian => format!("{low}–{high}{unit}"),
        Language::English => format!("{low} to {high}{unit}"),
        Language::French => format!("{low} à {high}{unit}"),
        Language::Russian => format!("{low}–{high}{unit}"),
        Language::Chinese => format!("{low} 至 {high}{unit}"),
        Language::Japanese => format!("{low}〜{high}{unit}"),
    };
    let title = format!("{} {}", ui.tr(mesh_title(k.field)), ["X", "Y"][k.axis]);
    let value = k.entry.parse::<u32>().ok();
    let look = KeypadLook {
        hint: "",
        title: &title,
        range: &range,
        entry: &k.entry,
        selected: k.fresh,
        error: !k.fresh && value.is_some() && mesh_entry(&grid, k).is_none(),
        can_set: mesh_entry(&grid, k).is_some(),
        off: false,
    };
    let screen = crate::screens::frame::screen();
    keypad::keypad(ui, screen, &look, |key| Action::Settings(Act::MeshKey(key)));
}

fn control_row_height(ui: &Ui<Action>, width: f32, title: &'static str, controls: f32) -> f32 {
    let needed = ui.measure(ui.tr(title), &TextStyle::new(17.0, SEMIBOLD)) + controls + GAP;
    ROW + if needed > width - 32.0 { lh(17.0) + 6.0 } else { 0.0 }
}

fn control_row(ui: &mut Ui<Action>, card: Rect, title: &'static str) -> Rect {
    if card.h > ROW {
        row(ui, Rect::new(card.x, card.y, card.w, card.h - ROW + 12.0), title, None, true);
        Rect::new(card.x + 16.0, card.bottom() - ROW + 6.0, card.w - 32.0, ROW - 12.0)
    } else {
        row(ui, card, title, None, true)
    }
}

/// Each choice's value and label, and the width of its button.
fn choice_widths<T>(ui: &Ui<Action>, choices: &[(T, String)]) -> (Vec<f32>, f32) {
    let widths: Vec<f32> = choices.iter().map(|(_, l)| 32.0 + ui.measure(l, &TextStyle::new(17.0, CONTROL))).collect();
    let total = widths.iter().sum::<f32>() + 6.0 * (widths.len() - 1) as f32;
    (widths, total)
}

fn choice_row_height<T>(ui: &Ui<Action>, title: &'static str, choices: &[(T, String)]) -> f32 {
    control_row_height(ui, viewport().w, title, choice_widths(ui, choices).1)
}

/// A card titled `title` with a button for each choice at its right, the chosen one on.
fn choice_row<T: Copy + PartialEq>(
    ui: &mut Ui<Action>,
    y: f32,
    title: &'static str,
    choices: &[(T, String)],
    chosen: T,
    act: fn(T) -> Act,
    enabled: bool,
) {
    let c = viewport();
    let (widths, controls_w) = choice_widths(ui, choices);
    let card = Rect::new(c.x, y, c.w, control_row_height(ui, c.w, title, controls_w));
    widgets::card(ui, card);
    let r = control_row(ui, card, title);
    let mut x = r.right() - controls_w;
    for ((value, label), w) in choices.iter().zip(&widths) {
        let kind = if *value == chosen { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(x, r.center_y() - 22.0, *w, 44.0);
        widgets::button(ui, b, kind, Label::new(label, 17.0), Action::Settings(act(*value)), enabled);
        x += w + 6.0;
    }
}

const MOTORS_OFF_TITLE: &str = "Motors off when idle";
const CHAMBER_AUX_FAN_TITLE: &str = "Auxiliary fan while the chamber heats";
const TUNE_TITLE: &str = "External spool load tune";

fn motors_off_choices(ui: &Ui<Action>, s: &State) -> Vec<(u32, String)> {
    MOTORS_OFF_CHOICES
        .iter()
        .map(|m| {
            let label = match (s.language(), *m) {
                (_, 0) => ui.tr("Never").to_string(),
                (crate::data::i18n::Language::Hungarian, _) => format!("{m} p"),
                (crate::data::i18n::Language::English, _) => format!("{m} m"),
                (crate::data::i18n::Language::French, _) => format!("{m} min"),
                (crate::data::i18n::Language::Russian, _) => format!("{m} мин"),
                (crate::data::i18n::Language::Chinese, _) => format!("{m} 分钟"),
                (crate::data::i18n::Language::Japanese, _) => format!("{m} 分"),
            };
            (*m, label)
        })
        .collect()
}

fn runout_choices(ui: &Ui<Action>) -> Vec<(RunoutMode, String)> {
    RunoutMode::ALL
        .into_iter()
        .map(|m| {
            let label = match m {
                RunoutMode::Pause => "Pause",
                RunoutMode::Type => "Same type",
                RunoutMode::TypeColor => "Same type and color",
            };
            (m, ui.tr(label).to_string())
        })
        .collect()
}

fn chamber_aux_fan_choices(ui: &Ui<Action>) -> Vec<(u32, String)> {
    CHAMBER_AUX_FAN_CHOICES
        .iter()
        .map(|p| (*p, if *p == 0 { ui.tr("Off").to_string() } else { format!("{p}%") }))
        .collect()
}

/// The load alert's tune: its name, and the widths of Play and of the tune's button.
fn tune_widths(ui: &Ui<Action>, s: &State) -> (&'static str, f32, f32) {
    let chosen = tune(&s.printer);
    let name = TUNES.iter().find(|(id, _)| *id == chosen).map_or("", |(_, n)| *n);
    let play_w = 32.0 + 16.0 + 8.0 + ui.measure(ui.tr("Play"), &TextStyle::new(17.0, CONTROL));
    let tune_w = 56.0 + ui.measure(ui.tr(name), &TextStyle::new(17.0, CONTROL));
    (name, play_w, tune_w)
}

fn tune_row_height(ui: &Ui<Action>, s: &State) -> f32 {
    let (_, play_w, tune_w) = tune_widths(ui, s);
    control_row_height(ui, viewport().w, TUNE_TITLE, play_w + 8.0 + tune_w)
}

/// VO UI's Settings pages the cards are from, in the order they are here.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Section {
    Alerts,
    Camera,
    Filament,
    Hardware,
    Printing,
}

impl Section {
    const ALL: [Section; 5] =
        [Section::Alerts, Section::Camera, Section::Filament, Section::Hardware, Section::Printing];

    fn title(self, ui: &Ui<Action>) -> &'static str {
        match self {
            Section::Alerts => ui.tr("Alerts"),
            Section::Camera => ui.tr("Camera and timelapse"),
            Section::Filament => ui.tr("Filament and Box"),
            Section::Hardware => ui.tr("Hardware"),
            // The act of printing, apart from Home's "Printing", which says a print runs.
            Section::Printing => match ui.locale() {
                Language::English => "Printing",
                Language::French => "Impression",
                Language::Hungarian => "Nyomtatás",
                Language::Russian => "Печать",
                Language::Chinese => "打印",
                Language::Japanese => "印刷",
            },
        }
    }

    fn cards(self) -> &'static [Card] {
        match self {
            Section::Alerts => &[Card::LoadAlert, Card::FinishLight, Card::QuietHours],
            Section::Camera => &[Card::Timelapse],
            Section::Filament => &[Card::Runout, Card::MeasureNewFilaments],
            Section::Hardware => {
                &[Card::Hotend, Card::PolarCooler, Card::QuietZMotors, Card::Cutter, Card::Skew, Card::BedMesh]
            }
            Section::Printing => &[Card::MeasureZOffset, Card::ChamberAuxFan, Card::MotorsOff],
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Card {
    LoadAlert,
    FinishLight,
    QuietHours,
    Timelapse,
    Runout,
    MeasureNewFilaments,
    Hotend,
    PolarCooler,
    QuietZMotors,
    Cutter,
    Skew,
    BedMesh,
    MeasureZOffset,
    ChamberAuxFan,
    MotorsOff,
}

/// Whether this printer has what the card sets (VO UI's `when`).
fn shows(s: &State, card: Card) -> bool {
    let p = &s.printer;
    match card {
        Card::LoadAlert => alert_rows(p).0,
        Card::FinishLight => finish_light_row(p),
        Card::QuietHours => p.has(QUIET_HOURS),
        Card::Timelapse => s.timelapse.present,
        Card::Runout => runout_row(p),
        Card::MeasureNewFilaments => measured::known(p) && filament_measure::supported(s),
        Card::Hotend => measured::known(p),
        Card::PolarCooler => polar_cooler_row(p),
        Card::QuietZMotors => quiet_z_motors_row(p),
        Card::Cutter => control::cut_count(p).is_some(),
        Card::Skew => !skew::profiles(p).is_empty(),
        Card::BedMesh => mesh_grid::read(p).is_some(),
        Card::MeasureZOffset => p.has(MEASURE_Z_OFFSET),
        Card::ChamberAuxFan => chamber_aux_fan_row(p),
        Card::MotorsOff => p.has("vo_motors_off"),
    }
}

/// The height of `card`, which this printer shows. `quiet` is Quiet hours' unsaved pair.
fn card_height(ui: &Ui<Action>, s: &State, card: Card, quiet: Option<[u32; 2]>) -> f32 {
    let p = &s.printer;
    match card {
        Card::LoadAlert => tune_row_height(ui, s) + if alert_rows(p).1 { ROW } else { 0.0 },
        Card::QuietHours => quiet_card_height(ui, s, quiet),
        Card::Runout => choice_row_height(ui, RUNOUT_TITLE, &runout_choices(ui)),
        Card::Cutter => cutter_text(s).map_or(ROW, |text| cutter_row_height(ui, &text)),
        Card::Skew => skew_row_height(ui, s),
        Card::BedMesh => mesh_grid::read(p).map_or(0.0, |grid| mesh_card_height(ui, &grid)),
        Card::MeasureZOffset => ROW * if measure_z_offset(p) { 2.0 } else { 1.0 },
        Card::ChamberAuxFan => choice_row_height(ui, CHAMBER_AUX_FAN_TITLE, &chamber_aux_fan_choices(ui)),
        Card::MotorsOff => choice_row_height(ui, MOTORS_OFF_TITLE, &motors_off_choices(ui, s)),
        Card::FinishLight
        | Card::Timelapse
        | Card::MeasureNewFilaments
        | Card::Hotend
        | Card::PolarCooler
        | Card::QuietZMotors => ROW,
    }
}

/// A heading's line with the space under it, and the space above one that follows a card, besides the gap.
const HEADING: f32 = 26.0;
const HEADING_ABOVE: f32 = 8.0;

/// What scrolls, each with its top from the first's: the headings of the sections with a card, and the cards with their
/// heights. Then the height of it all.
struct Layout {
    headings: Vec<(Section, f32)>,
    cards: Vec<(Card, f32, f32)>,
    height: f32,
}

fn layout(ui: &Ui<Action>, s: &State, quiet: Option<[u32; 2]>) -> Layout {
    let (mut headings, mut cards, mut y) = (Vec::new(), Vec::new(), 0.0);
    for section in Section::ALL {
        let shown: Vec<Card> = section.cards().iter().copied().filter(|card| shows(s, *card)).collect();
        if shown.is_empty() {
            continue;
        }
        if !headings.is_empty() {
            y += HEADING_ABOVE;
        }
        headings.push((section, y));
        y += HEADING;
        for card in shown {
            let h = card_height(ui, s, card, quiet);
            cards.push((card, y, h));
            y += h + GAP;
        }
    }
    Layout { headings, cards, height: (y - GAP).max(0.0) }
}

/// The part of Settings → Printer that scrolls.
pub fn viewport() -> Rect {
    content()
}

/// How far Settings → Printer's rows overflow its viewport.
pub fn max_scroll(ui: &Ui<Action>, s: &State, quiet: Option<[u32; 2]>) -> f32 {
    scroll::overflow(layout(ui, s, quiet).height, viewport().h)
}

/// Draw Settings → Printer scrolled by `scroll` and clipped to its viewport, so off-screen controls cannot be tapped.
/// `quiet` is Quiet hours' start and end picked equal and not saved.
pub fn draw(ui: &mut Ui<Action>, s: &State, scroll: f32, quiet: Option<[u32; 2]>) {
    let rows = layout(ui, s, quiet);
    let scroll = scroll.clamp(0.0, scroll::overflow(rows.height, viewport().h));
    let hits = ui.hit_count();
    draw_rows(ui, s, &rows, viewport().y - scroll, quiet, viewport());
    scroll::clip(ui, viewport(), hits, RAIL);
}

/// Draws the rows with the first at `top`, leaving out those wholly above or below `visible`.
fn draw_rows(ui: &mut Ui<Action>, s: &State, rows: &Layout, top: f32, quiet: Option<[u32; 2]>, visible: Rect) {
    // A card's ring is drawn a pixel outside it.
    let shows = |y: f32, h: f32| top + y + h + 2.0 > visible.y && top + y - 2.0 < visible.bottom();
    for (section, y) in rows.headings.iter().filter(|(_, y)| shows(*y, HEADING)) {
        let title = section.title(ui);
        widgets::section_label(ui, viewport().x + 4.0, top + y, title);
    }
    for (card, y, h) in rows.cards.iter().filter(|(_, y, h)| shows(*y, *h)) {
        draw_card(ui, s, *card, top + y, *h, quiet);
    }
}

/// A row in a card with a switch at its right, all of it the switch's touch target.
fn switch_row(ui: &mut Ui<Action>, s: &State, at: Rect, title: &'static str, sub: Option<&str>, on: bool, act: Act) {
    // These two are the second row of their card.
    let first = !matches!(act, Act::MeasureZOffsetPause(_) | Act::AlertLight(_));
    let r = row(ui, at, title, sub, first);
    let (tx, ty) = (r.right() - toggle::WIDTH, r.center_y() - toggle::HEIGHT / 2.0);
    toggle::toggle(ui, tx, ty, on, at, Action::Settings(act), s.printer.ready());
}

fn draw_card(ui: &mut Ui<Action>, s: &State, card: Card, y: f32, h: f32, quiet: Option<[u32; 2]>) {
    let c = viewport();
    let p = &s.printer;
    let ready = p.ready();
    let at = Rect::new(c.x, y, c.w, h);
    match card {
        Card::QuietHours => return quiet_card(ui, s, quiet, y),
        Card::Runout => {
            let modes = runout_choices(ui);
            return choice_row(ui, y, RUNOUT_TITLE, &modes, runout_mode(p), Act::BoxRunout, ready);
        }
        Card::ChamberAuxFan => {
            let speeds = chamber_aux_fan_choices(ui);
            return choice_row(ui, y, CHAMBER_AUX_FAN_TITLE, &speeds, chamber_aux_fan(p), Act::ChamberAuxFan, ready);
        }
        Card::MotorsOff => {
            let minutes = motors_off_choices(ui, s);
            return choice_row(ui, y, MOTORS_OFF_TITLE, &minutes, motors_off_minutes(p), Act::MotorsOff, ready);
        }
        Card::BedMesh => {
            if let Some(grid) = mesh_grid::read(p) {
                mesh_card(ui, &grid, y, ready);
            }
            return;
        }
        _ => widgets::card(ui, at),
    }
    match card {
        Card::LoadAlert => {
            let chosen = tune(p);
            let (name, play_w, _) = tune_widths(ui, s);
            let play_label = Label::new(ui.tr("Play"), 17.0).icon(Icon::Play, 16.0);
            let height = tune_row_height(ui, s);
            let r = control_row(ui, Rect::new(c.x, y, c.w, height), TUNE_TITLE);
            let play = Rect::new(r.right() - play_w, r.center_y() - 22.0, play_w, 44.0);
            let can_play = ready && chosen != "off";
            widgets::button(ui, play, ButtonKind::Plain, play_label, Action::Settings(Act::PlayTune), can_play);
            let open = Action::Settings(Act::Choose(Some(Choose::Tune)));
            open_button(ui, play.x - 8.0, r.center_y(), ui.tr(name), open, ready);
            if alert_rows(p).1 {
                let at = Rect::new(c.x, y + height, c.w, ROW);
                let on = alert_light(p);
                switch_row(ui, s, at, "Light the RGB light while a load waits", None, on, Act::AlertLight(!on));
            }
        }
        Card::FinishLight => {
            let on = finish_light(p);
            switch_row(ui, s, at, FINISH_LIGHT_TITLE, None, on, Act::FinishLight(!on));
        }
        Card::Timelapse => {
            let r = row(ui, at, "Timelapse", None, true);
            let shown = match &s.timelapse.settings {
                Some(_) if s.timelapse.enabled() => ui.tr("On"),
                Some(_) => ui.tr("Off"),
                None => ui.tr("Settings"),
            };
            open_button(ui, r.right(), r.center_y(), shown, Action::Settings(Act::Timelapse), s.connected);
        }
        Card::MeasureNewFilaments => {
            let on = measure_new_filaments(p);
            let sub = ui.tr(MEASURE_NEW_FILAMENTS_SUB);
            switch_row(ui, s, at, MEASURE_NEW_FILAMENTS_TITLE, Some(sub), on, Act::MeasureNewFilaments(!on));
        }
        Card::Hotend => {
            let r = row(ui, at, HOTEND_TITLE, None, true);
            hotend::entry(ui, s, r.right(), r.center_y());
        }
        Card::PolarCooler => {
            let on = files::polar_cooler_attached(p);
            switch_row(ui, s, at, POLAR_COOLER_TITLE, None, on, Act::PolarCoolerAttached(!on));
        }
        Card::QuietZMotors => {
            let on = quiet_z_motors(p);
            switch_row(ui, s, at, QUIET_Z_MOTORS_TITLE, None, on, Act::QuietZMotors(!on));
        }
        Card::Cutter => {
            let r = row(ui, at, CUTTER_TITLE, cutter_text(s).as_deref(), true);
            // A blade that hasn't cut has nothing to start again.
            if control::cut_count(p).is_some_and(|cuts| cuts.blade > 0) {
                let label = Label::new(ui.tr(BLADE_REPLACED), 17.0);
                let w = label.width(ui) + 32.0;
                let b = Rect::new(r.right() - w, r.center_y() - 22.0, w, 44.0);
                widgets::button(ui, b, ButtonKind::Plain, label, Action::Settings(Act::BladeReplaced), ready);
            }
        }
        Card::Skew => {
            let note = skew::print_note(p, s.language());
            let r = row(ui, at, SKEW_TITLE, note.as_deref(), true);
            let shown = match skew::chosen(p) {
                "" => ui.tr("Off"),
                name => name,
            };
            let open = Action::Settings(Act::Choose(Some(Choose::Skew)));
            open_button(ui, r.right(), r.center_y(), shown, open, ready);
        }
        Card::MeasureZOffset => {
            let on = measure_z_offset(p);
            let sub = ui.tr(MEASURE_Z_OFFSET_SUB);
            let first = Rect::new(c.x, y, c.w, ROW);
            switch_row(ui, s, first, MEASURE_Z_OFFSET_TITLE, Some(sub), on, Act::MeasureZOffset(!on));
            if on {
                let at = Rect::new(c.x, y + ROW, c.w, ROW);
                let pause = measure_z_offset_pause(p);
                switch_row(ui, s, at, MEASURE_Z_OFFSET_PAUSE_TITLE, None, pause, Act::MeasureZOffsetPause(!pause));
            }
        }
        _ => {}
    }
}

/// The tune's list, the skew profiles, or the day's hours for Quiet hours' start or end, over the pane.
pub fn choices(ui: &mut Ui<Action>, s: &State, choose: Option<Choose>, quiet: Option<[u32; 2]>) {
    if let Some(Choose::QuietHour(end)) = choose {
        quiet_hour_picker(ui, s, end.min(1), quiet);
        return;
    }
    if choose == Some(Choose::Skew) {
        skew_picker(ui, s);
        return;
    }
    if choose != Some(Choose::Tune) {
        return;
    }
    let chosen = tune(&s.printer);
    let list: Vec<Choice<Action>> = TUNES
        .iter()
        .map(|(id, name)| Choice {
            label: ui.tr(name),
            action: Action::Settings(Act::Tune(id.to_string())),
            chosen: *id == chosen,
        })
        .collect();
    let screen = crate::screens::frame::screen();
    picker::picker(ui, screen, ui.tr("External spool load tune"), &list, Action::Settings(Act::Choose(None)));
}

/// Off and the skew profiles, six to a column.
fn skew_picker(ui: &mut Ui<Action>, s: &State) {
    let chosen = skew::chosen(&s.printer);
    let list: Vec<Choice<Action>> = std::iter::once("")
        .chain(skew::profiles(&s.printer))
        .map(|name| Choice {
            label: if name.is_empty() { ui.tr("Off") } else { name },
            action: Action::Settings(Act::Skew(name.to_string())),
            chosen: name == chosen,
        })
        .collect();
    let screen = crate::screens::frame::screen();
    let cols = list.len().div_ceil(6).max(2);
    picker::grid(ui, screen, ui.tr(SKEW_TITLE), &list, cols, Action::Settings(Act::Choose(None)));
}

/// The day's hours for Quiet hours' start (0) or end (1), six to a row, the one shown now chosen.
fn quiet_hour_picker(ui: &mut Ui<Action>, s: &State, end: usize, quiet: Option<[u32; 2]>) {
    let shown = quiet_hours_shown(s, quiet)[end];
    let labels: Vec<String> = (0..24).map(|h| hour_label(s, h)).collect();
    let list: Vec<Choice<Action>> = labels
        .iter()
        .zip(0u32..)
        .map(|(label, h)| Choice { label, action: Action::Settings(Act::QuietHour(end, h)), chosen: h == shown })
        .collect();
    let title = ui.tr(if end == 0 { "Start hour" } else { "End hour" });
    let screen = crate::screens::frame::screen();
    picker::grid(ui, screen, title, &list, 6, Action::Settings(Act::Choose(None)));
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn reads_the_saved_minutes_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables"]}));
        assert_eq!(motors_off_minutes(&p), 5, "unsaved");
        for (saved, shown) in [(json!(30), 30), (json!(0), 0), (json!(60.0), 60), (json!(15), 5), (json!("soon"), 5)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_motors_off_minutes": saved}}}));
            assert_eq!(motors_off_minutes(&p), shown, "{saved}");
        }
    }

    fn frame(language: crate::data::i18n::Language, scroll: f32) -> crate::ui::frame::Frame<Action> {
        frame_of("settings-printer.json", language, scroll)
    }

    fn frame_of(name: &str, language: Language, scroll: f32) -> crate::ui::frame::Frame<Action> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name);
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        s.system.prefs.language = language;
        let look = crate::screens::Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        let mut ui = Ui::new(&fonts, &look.theme, None).language(language);
        draw(&mut ui, &s, scroll, v.settings.quiet_hours);
        ui.finish()
    }

    #[test]
    fn reads_quiet_hours_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", QUIET_HOURS]}));
        assert!(!quiet_hours_on(&p), "unsaved");
        assert_eq!(quiet_window(&p), [22, 8], "unsaved");
        assert_eq!((QuietNumber::Speed.read(&p), QuietNumber::Exhaust.read(&p)), (75.0, 50.0), "unsaved");
        assert_eq!((switch(&p, QUIET_LIGHTS, true), switch(&p, QUIET_BEEPER, true)), (true, true), "unsaved");
        for (saved, shown) in [
            (json!(0), 0),
            (json!(23), 23),
            (json!(6.0), 6),
            (json!(" 7 "), 7),
            (json!(6.5), 22),
            (json!(24), 22),
            (json!(-1), 22),
            (json!(""), 22),
            (json!(true), 22),
            (json!("late"), 22),
        ] {
            p.merge(&json!({"save_variables": {"variables": {"vo_quiet_hours_start": saved}}}));
            assert_eq!(quiet_window(&p)[0], shown, "{saved}");
        }
        for (saved, speed, exhaust) in
            [(json!(80), 80.0, 80.0), (json!(20), 50.0, 20.0), (json!(150), 100.0, 100.0), (json!("x"), 75.0, 50.0)]
        {
            p.merge(&json!({"save_variables": {"variables": {
                "vo_quiet_hours_speed": saved, "vo_quiet_hours_exhaust": saved}}}));
            assert_eq!((QuietNumber::Speed.read(&p), QuietNumber::Exhaust.read(&p)), (speed, exhaust), "{saved}");
        }
        p.merge(&json!({"save_variables": {"variables": {"vo_quiet_hours": 1}}}));
        assert!(quiet_hours_on(&p));
        assert_eq!(QuietNumber::Speed.step(100.0, true), None);
        assert_eq!(QuietNumber::Speed.step(100.0, false), Some(95.0));
        assert_eq!(QuietNumber::Speed.step(52.0, false), Some(50.0));
        assert_eq!(QuietNumber::Speed.step(50.0, false), None);
        assert_eq!(QuietNumber::Exhaust.step(0.0, true), Some(10.0));
        assert_eq!(QuietNumber::Exhaust.step(0.0, false), None);
    }

    #[test]
    fn quiet_hours_rows_follow_the_printers_hardware() {
        use QuietRow::*;
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "fan_generic chamber_circulation_fan", "vo_beeper"]}));
        assert!(quiet_rows(&p).is_empty(), "no module");
        p.set_objects(&json!({"objects": ["save_variables", QUIET_HOURS, "neopixel RGB", "vo_beeper"]}));
        assert_eq!(quiet_rows(&p), [Switch], "off");
        p.merge(&json!({"save_variables": {"variables": {"vo_quiet_hours": 1}}}));
        p.set_objects(&json!({"objects": ["save_variables", QUIET_HOURS]}));
        assert_eq!(quiet_rows(&p), [Switch, Hours, Speed]);
        p.set_objects(&json!({"objects": ["save_variables", QUIET_HOURS, "neopixel RGB", "vo_beeper"]}));
        assert_eq!(quiet_rows(&p), [Switch, Hours, Speed, Lights, Beeper]);
        p.set_objects(
            &json!({"objects": ["save_variables", QUIET_HOURS, "output_pin caselight", "fan_generic chamber_circulation_fan"]}),
        );
        assert_eq!(quiet_rows(&p), [Switch, Hours, Speed, Exhaust, Lights]);
    }

    #[test]
    fn quiet_hours_controls_are_reachable_and_only_the_switch_shows_while_off() {
        for name in ["settings-printer-quiet-hours.json", "settings-printer-quiet-hours-off-12-hour.json"] {
            for language in [
                Language::English,
                Language::Russian,
                Language::Hungarian,
                Language::Chinese,
                Language::Japanese,
                Language::French,
            ] {
                let (top, bottom) = (frame_of(name, language, 0.0), frame_of(name, language, f32::MAX));
                let hits: Vec<&Action> = top.hits.iter().chain(&bottom.hits).map(|(_, a)| a).collect();
                let on = name == "settings-printer-quiet-hours.json";
                let switch = Action::Settings(Act::QuietSwitch(QUIET_HOURS, !on));
                assert!(hits.contains(&&switch), "{name} {language:?}: the switch is unreachable");
                for action in [
                    Act::Choose(Some(Choose::QuietHour(0))),
                    Act::Choose(Some(Choose::QuietHour(1))),
                    Act::QuietStep(QuietNumber::Speed, false),
                    Act::QuietStep(QuietNumber::Speed, true),
                    Act::QuietStep(QuietNumber::Exhaust, true),
                    Act::QuietSwitch(QUIET_LIGHTS, true),
                    Act::QuietSwitch(QUIET_BEEPER, false),
                ] {
                    let action = Action::Settings(action);
                    assert_eq!(hits.contains(&&action), on, "{name} {language:?}: {action:?}");
                }
            }
        }
    }

    #[test]
    fn the_cutters_cuts_are_worded_as_vo_ui_words_them() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        let (now, day) = (s.now, 86400.0);
        let mut text = |cuts: serde_json::Value| {
            s.printer.merge(&json!({"vo_cold_cut": {"cuts": cuts}}));
            cutter_text(&s)
        };
        assert_eq!(text(json!(null)), None);
        let none = json!({"total": 0, "blade": 0, "since": null, "replaced": null});
        assert_eq!(text(none).unwrap(), "No cuts counted yet");
        let first = json!({"total": 1, "blade": 1, "since": now - 3.0 * day, "replaced": null});
        assert_eq!(text(first).unwrap(), "1 cut · Counting started 3 days ago");
        let replaced = json!({"total": 453, "blade": 41, "since": now - 90.0 * day, "replaced": now - 3.0 * day});
        assert_eq!(text(replaced).unwrap(), "41 cuts · Blade replaced 3 days ago · 453 in total");
    }

    #[test]
    fn hours_show_on_the_printers_clock_and_equal_hours_say_why() {
        let path =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer-quiet-hours.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        assert_eq!((hour_label(&s, 23), hour_label(&s, 7)), ("23:00".into(), "07:00".into()));
        s.twelve_hour = true;
        assert_eq!((hour_label(&s, 23), hour_label(&s, 7)), ("11 PM".into(), "7 AM".into()));
        let look = crate::screens::Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        let ui = Ui::new(&fonts, &look.theme, None);
        assert!(hours_error(&ui, &s, [23, 7]).is_empty());
        assert_eq!(hours_error(&ui, &s, [7, 7]), [QUIET_INVALID]);
        assert_eq!(quiet_hours_shown(&s, Some([7, 7])), [7, 7]);
        assert_eq!(quiet_hours_shown(&s, None), [23, 7]);
    }

    /// The page from top to bottom, half a viewport at a time.
    fn frames(language: Language) -> Vec<crate::ui::frame::Frame<Action>> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer.json");
        let (mut s, v) = crate::fixture::load(&path).unwrap();
        s.system.prefs.language = language;
        let look = crate::screens::Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        let ui = Ui::new(&fonts, &look.theme, None).language(language);
        let half = viewport().h / 2.0;
        let steps = (max_scroll(&ui, &s, v.settings.quiet_hours) / half).ceil() as usize;
        (0..=steps).map(|i| frame(language, i as f32 * half)).collect()
    }

    #[test]
    fn printer_scroll_keeps_every_control_reachable_and_clipped() {
        use crate::data::i18n::Language;
        for language in [
            Language::English,
            Language::Russian,
            Language::Hungarian,
            Language::Chinese,
            Language::Japanese,
            Language::French,
        ] {
            let frames = frames(language);
            let mut expected: Vec<Action> =
                MOTORS_OFF_CHOICES.iter().map(|m| Action::Settings(Act::MotorsOff(*m))).collect();
            expected.extend(CHAMBER_AUX_FAN_CHOICES.iter().map(|p| Action::Settings(Act::ChamberAuxFan(*p))));
            for f in Field::ALL {
                expected.extend([0, 1].map(|axis| Action::Settings(Act::MeshOpen(f, axis))));
            }
            expected.push(Action::Settings(Act::MeshReset(Field::Count)));
            expected.push(Action::Settings(Act::MeasureZOffset(true)));
            expected.push(Action::Settings(Act::MeasureNewFilaments(true)));
            expected.push(Action::Settings(Act::PolarCoolerAttached(false)));
            expected.push(Action::Settings(Act::QuietZMotors(false)));
            expected.push(Action::Settings(Act::BladeReplaced));
            expected.extend(RunoutMode::ALL.map(|m| Action::Settings(Act::BoxRunout(m))));
            expected.extend([
                Action::Settings(Act::PlayTune),
                Action::Settings(Act::Choose(Some(Choose::Tune))),
                Action::Settings(Act::AlertLight(false)),
                Action::Settings(Act::FinishLight(false)),
                Action::Settings(Act::Timelapse),
            ]);
            for action in expected {
                assert!(
                    frames.iter().flat_map(|f| &f.hits).any(|(_, a)| *a == action),
                    "{language:?}: {action:?} is unreachable"
                );
            }
            for frame in &frames {
                assert!(frame.hits.iter().all(|(r, _)| {
                    r.x >= viewport().x
                        && r.right() <= viewport().right()
                        && r.y >= viewport().y
                        && r.bottom() <= viewport().bottom()
                }));
            }
        }
    }

    #[test]
    fn pausing_without_a_z_offset_shows_only_while_it_is_measured() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        let look = crate::screens::Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        for on in [false, true] {
            s.printer.merge(&json!({"save_variables": {"variables": {"vo_measure_z_offset": on as u8}}}));
            let mut ui = Ui::new(&fonts, &look.theme, None);
            draw(&mut ui, &s, f32::MAX, None);
            let pause = Action::Settings(Act::MeasureZOffsetPause(false));
            assert_eq!(ui.finish().hits.iter().any(|(_, a)| *a == pause), on, "{on}");
        }
    }

    #[test]
    fn a_heading_shows_only_over_a_card() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        let look = crate::screens::Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        let ui = Ui::new(&fonts, &look.theme, None);
        let headings =
            |s: &State| layout(&ui, s, None).headings.into_iter().map(|(section, _)| section).collect::<Vec<_>>();
        assert_eq!(headings(&s), Section::ALL);
        s.printer.set_objects(&json!({"objects": ["save_variables", "vo_motors_off"]}));
        s.timelapse.present = false;
        assert_eq!(headings(&s), [Section::Printing]);
    }

    #[test]
    fn skew_correction_shows_once_there_is_a_profile() {
        let open = Action::Settings(Act::Choose(Some(Choose::Skew)));
        let shows = |name| frame_of(name, Language::English, 0.0).hits.iter().any(|(_, a)| *a == open);
        assert!(shows("settings-printer-skew.json"));
        assert!(!shows("settings-printer-skew-none.json"));
    }

    #[test]
    fn the_bed_mesh_offers_reset_only_where_a_value_isnt_printer_cfgs() {
        for language in [crate::data::i18n::Language::English, crate::data::i18n::Language::Russian] {
            let (top, bottom) = (frame(language, 0.0), frame(language, f32::MAX));
            let hits: Vec<_> = top.hits.iter().chain(&bottom.hits).collect();
            let resets: Vec<_> = Field::ALL
                .into_iter()
                .filter(|f| hits.iter().any(|(_, a)| *a == Action::Settings(Act::MeshReset(*f))))
                .collect();
            assert_eq!(resets, [Field::Count], "{language:?}");
        }
        assert_eq!(mesh_reset_label(Language::English, Field::Count, [9.0, 9.0]), "Reset to 9 × 9");
        assert_eq!(mesh_reset_label(Language::English, Field::Min, [15.0, 15.5]), "Reset to 15, 15.5 mm");
        assert_eq!(mesh_reset_label(Language::Russian, Field::Max, [375.0, 375.0]), "Сбросить: 375, 375 mm");
    }

    #[test]
    fn the_bed_mesh_keypad_takes_whole_numbers_in_range() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", mesh_grid::OBJECT]}));
        p.merge(&json!({mesh_grid::OBJECT: {"mesh_min": [15, 15], "mesh_max": [375, 375], "probe_count": [9, 9],
                                            "probe_count_limits": [4, 11], "min_span": 20.0}}));
        let grid = mesh_grid::read(&p).unwrap();
        let k = |field, entry: &str| MeshKeypad { field, axis: 0, entry: entry.into(), fresh: false };
        assert_eq!(mesh_entry(&grid, &k(Field::Min, "355")), Some(355.0));
        assert_eq!(mesh_entry(&grid, &k(Field::Min, "356")), None, "under 20 mm from the maximum");
        assert_eq!(mesh_entry(&grid, &k(Field::Min, "14")), None, "off printer.cfg's area");
        assert_eq!(mesh_entry(&grid, &k(Field::Count, "11")), Some(11.0));
        assert_eq!(mesh_entry(&grid, &k(Field::Count, "3")), None);
        assert_eq!(mesh_entry(&grid, &k(Field::Count, "")), None);
    }

    #[test]
    fn reads_the_chamber_aux_fan_speed_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(
            &json!({"objects": ["save_variables", "heater_generic chamber", "fan_generic auxiliary_cooling_fan"]}),
        );
        assert_eq!(chamber_aux_fan(&p), 50, "unsaved");
        assert!(chamber_aux_fan_row(&p));
        for (saved, shown) in
            [(json!(0), 0), (json!(100.0), 100), (json!("25"), 25), (json!(40), 50), (json!("fast"), 50)]
        {
            p.merge(&json!({"save_variables": {"variables": {"vo_chamber_heat_aux_fan": saved}}}));
            assert_eq!(chamber_aux_fan(&p), shown, "{saved}");
        }
        p.set_objects(&json!({"objects": ["save_variables", "fan_generic auxiliary_cooling_fan"]}));
        assert!(!chamber_aux_fan_row(&p), "no chamber heater");
    }

    #[test]
    fn reads_the_load_alert_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "vo_load_alert"]}));
        assert_eq!((tune(&p), alert_light(&p)), ("fanfare", true), "unsaved");
        assert_eq!(alert_rows(&p), (true, false), "no RGB light");
        for (saved, shown) in
            [(json!("Robot "), "robot"), (json!("off"), "off"), (json!("loud"), "fanfare"), (json!(3), "fanfare")]
        {
            p.merge(&json!({"save_variables": {"variables": {"vo_load_alert_tune": saved}}}));
            assert_eq!(tune(&p), shown, "{saved}");
        }
        for (saved, on) in [(json!(0), false), (json!(1), true), (json!("off"), false), (json!("yes"), true)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_load_alert_light": saved}}}));
            assert_eq!(alert_light(&p), on, "{saved}");
        }
        p.set_objects(&json!({"objects": ["vo_load_alert", "neopixel RGB"]}));
        assert_eq!(alert_rows(&p), (true, true));
        p.set_objects(&json!({"objects": ["neopixel RGB"]}));
        assert_eq!(alert_rows(&p), (false, false));
    }

    #[test]
    fn reads_the_finish_light_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "vo_finish_light"]}));
        assert!(finish_light(&p), "unsaved");
        assert!(!finish_light_row(&p), "no RGB light");
        for (saved, on) in [(json!(0), false), (json!(1), true), (json!("off"), false), (json!("yes"), true)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_finish_light": saved}}}));
            assert_eq!(finish_light(&p), on, "{saved}");
        }
        p.set_objects(&json!({"objects": ["vo_finish_light", "neopixel RGB"]}));
        assert!(finish_light_row(&p));
        p.set_objects(&json!({"objects": ["neopixel RGB"]}));
        assert!(!finish_light_row(&p), "no module");
    }

    #[test]
    fn reads_the_quiet_z_motors_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables"]}));
        assert!(!quiet_z_motors_row(&p), "not a Max 4");
        p.set_objects(&json!({"objects": ["save_variables", "closed_loop x"]}));
        assert!(quiet_z_motors_row(&p));
        assert!(quiet_z_motors(&p), "unsaved");
        for (saved, on) in [(json!(0), false), (json!(1), true)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_quiet_z_motors": saved}}}));
            assert_eq!(quiet_z_motors(&p), on, "{saved}");
        }
    }

    #[test]
    fn reads_the_runout_setting_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "vo_box_runout_continue"]}));
        assert_eq!(runout_mode(&p), RunoutMode::Pause, "nothing saved or reported");
        assert!(!runout_row(&p), "no Box");
        p.merge(&json!({"vo_box_runout_continue": {"mode": "type"}}));
        assert_eq!(runout_mode(&p), RunoutMode::Type, "in use while unsaved");
        for (saved, shown) in [
            (json!(" Type_Color "), RunoutMode::TypeColor),
            (json!("pause"), RunoutMode::Pause),
            (json!("type"), RunoutMode::Type),
            (json!("later"), RunoutMode::Type),
            (json!(1), RunoutMode::Type),
        ] {
            p.merge(&json!({"save_variables": {"variables": {"vo_box_runout": saved, "box_count": 1}}}));
            assert_eq!(runout_mode(&p), shown, "{saved}");
        }
        assert!(runout_row(&p));
        p.set_objects(&json!({"objects": ["save_variables"]}));
        assert!(!runout_row(&p), "no vo_box_runout_continue");
    }

    #[test]
    fn rows_off_the_screen_are_left_out_and_nothing_on_it_changes() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-printer.json");
        let (s, _) = crate::fixture::load(&path).unwrap();
        let (fonts, theme) = (crate::gfx::text::Fonts::new(), crate::gfx::color::Theme::dark(None));
        let v = viewport();
        let everything = Rect::new(0.0, -10_000.0, 800.0, 20_000.0);
        let drawn = |scroll: f32, visible: Rect| {
            let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None);
            let rows = layout(&ui, &s, None);
            draw_rows(&mut ui, &s, &rows, v.y - scroll, None, visible);
            ui.clip_hits(0, v);
            ui.finish()
        };
        let area = crate::gfx::geom::IRect::new(v.x as i32, v.y as i32, v.w as i32, v.h as i32);
        let max = max_scroll(&Ui::new(&fonts, &theme, None), &s, None);
        let mut left_out = 0;
        for scroll in (0..=max as usize).step_by(7) {
            let (all, shown) = (drawn(scroll as f32, everything), drawn(scroll as f32, v));
            assert_eq!(all.hits, shown.hits, "at {scroll}");
            left_out += all.items.len() - shown.items.len();
            let on_screen = |frame: crate::ui::frame::Frame<Action>| {
                let items = frame.items.into_iter().filter(|item| item.bounds.intersects(&area));
                items.map(|item| format!("{:?}", item.step)).collect::<Vec<_>>()
            };
            assert_eq!(on_screen(all), on_screen(shown), "at {scroll}");
        }
        assert!(left_out > 0);
    }
}
