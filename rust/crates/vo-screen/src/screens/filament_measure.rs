//! Settings → Calibration → Filament: measures the loaded filament's pressure advance and max flow at the waste chute
//! with Valve Oil's Klipper module `vo_pressure_curve`, and says whether prints use the pressure advance it measured or
//! the print file's.
//! Valve Oil UI's Tune → Filament does the same with the same charts (`super::measure_charts`), and also lists every
//! measured filament, which has no room here.

use super::frame::content;
use super::measure_charts as charts;
use super::qbox::parts::{self, pill_width};
use super::settings::Act as SettingsAct;
use super::Action;
use crate::data::commands::Call;
use crate::data::hotends;
use crate::data::measured::{self, Advance, MaxFlow, OBJECT};
use crate::data::qbox;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};
use serde_json::Value;

/// The nozzle temperatures the module measures at, and − and +'s step.
const TEMP: (i64, i64) = (170, 350);
const TEMP_STEP: i64 = 5;

/// The page, whether it shows, and what the operator chose on it. Klipper keeps the measurement and the results.
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct MeasureView {
    pub open: bool,
    /// The temperature chosen with − and +, for the filament with this ID.
    pub temp: Option<(String, i64)>,
    /// Stop was touched, until the next measurement.
    pub stopping: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Act {
    /// Open the page from Calibration.
    Open,
    /// − (false) or + (true) on the nozzle temperature.
    Step(bool),
    /// Ask before measuring or removing.
    Ask(Ask),
    /// The question answered.
    Confirm(Ask),
    Stop,
}

/// What a measurement finds.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Advance,
    Flow,
}

impl Kind {
    fn of(name: &str) -> Option<Kind> {
        match name {
            "advance" => Some(Kind::Advance),
            "flow" => Some(Kind::Flow),
            _ => None,
        }
    }

    fn title(self) -> &'static str {
        match self {
            Kind::Advance => "Pressure advance",
            Kind::Flow => "Max flow",
        }
    }
}

/// What a confirmation asks.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ask {
    Measure(Kind),
    Remove,
}

/// The loaded filament.
#[derive(Clone, Debug, PartialEq)]
pub struct Loaded {
    pub id: String,
    pub name: String,
    /// The temperature the module offers.
    pub temp: Option<i64>,
    pub advance: Option<Advance>,
    pub flow: Option<MaxFlow>,
    /// What names its results to the module, once it has any.
    pub key: Option<String>,
}

pub fn loaded(s: &State) -> Option<Loaded> {
    let filament = s.printer.get(OBJECT, "filament");
    let id = filament["id"].as_str().filter(|id| !id.is_empty())?;
    Some(Loaded {
        id: id.to_string(),
        name: filament["name"].as_str().unwrap_or(id).to_string(),
        temp: filament["temp"].as_i64(),
        advance: measured::advance(&s.printer, id),
        flow: measured::max_flow(&s.printer, id),
        key: measured::key(&s.printer, id),
    })
}

pub fn supported(s: &State) -> bool {
    s.printer.get(OBJECT, "supported").as_bool() == Some(true)
}

/// Calibration offers the page where the printer can measure, or has results to show and remove.
pub fn available(s: &State) -> bool {
    measured::known(&s.printer)
}

/// A measurement runs, started here or anywhere else.
pub fn running(s: &State) -> bool {
    s.connected && s.printer.get(OBJECT, "running").as_bool() == Some(true)
}

/// The nozzle temperature to measure at.
pub fn temp(s: &State, view: &MeasureView, filament: &Loaded) -> i64 {
    match &view.temp {
        Some((id, temp)) if *id == filament.id => *temp,
        _ => filament.temp.unwrap_or(220),
    }
    .clamp(TEMP.0, highest(s))
}

fn highest(s: &State) -> i64 {
    let max = s.printer.settings.get("extruder").and_then(|e| e["max_temp"].as_f64());
    max.map_or(TEMP.1, |max| (max as i64).clamp(TEMP.0, TEMP.1))
}

pub fn step(s: &State, view: &mut MeasureView, up: bool) {
    let Some(filament) = loaded(s) else { return };
    let now = temp(s, view, &filament);
    let next = if up { now + TEMP_STEP } else { now - TEMP_STEP };
    view.temp = Some((filament.id, next.clamp(TEMP.0, highest(s))));
}

/// Why nothing can start now. The app checks again before it sends anything.
pub fn blocked(s: &State) -> Option<&'static str> {
    if !s.connected {
        return Some("Moonraker is offline.");
    }
    if !s.printer.ready() {
        return Some("Wait for Klipper to be ready.");
    }
    if s.printer.job_active() {
        return Some("Finish or cancel the print before calibration.");
    }
    if s.printer.text("idle_timeout", "state").eq_ignore_ascii_case("printing") {
        return Some("Wait for the current printer operation to finish.");
    }
    None
}

/// The command that clears what was measured of the filament with this ID in the library with the fitted hotend, once
/// there is something and nothing prints, runs, or measures.
pub fn removal(s: &State, id: &str) -> Option<Call> {
    if blocked(s).is_some() || running(s) {
        return None;
    }
    let key = measured::key(&s.printer, id)?;
    let hotend = s.printer.get(OBJECT, "hotend").as_str().map_or(String::new(), |id| format!(" HOTEND={id}"));
    Some(Call::gcode(format!("VO_PRESSURE_CURVE_REMOVE FILAMENT={key}{hotend}")))
}

/// The command an answered question sends.
pub fn call(s: &State, view: &MeasureView, ask: Ask) -> Option<Call> {
    let filament = loaded(s)?;
    if ask == Ask::Remove {
        return removal(s, &filament.id);
    }
    if blocked(s).is_some() || running(s) {
        return None;
    }
    let script = match ask {
        Ask::Measure(kind) if supported(s) => {
            let command = match kind {
                Kind::Advance => "VO_PRESSURE_CURVE_CALIBRATE",
                Kind::Flow => "VO_MAX_FLOW_CALIBRATE",
            };
            format!("{command} TEMP={}", temp(s, view, &filament))
        }
        _ => return None,
    };
    Some(Call::gcode(script))
}

/// The confirmation: question, what happens, and the button that does it.
pub fn question(s: &State, view: &MeasureView, ask: Ask) -> (String, String, &'static str) {
    let language = s.language();
    let tr = |text: &'static str| crate::data::i18n::text(language, text);
    let filament = loaded(s);
    let (name, temp) = filament.as_ref().map_or((String::new(), 0), |f| (f.name.clone(), temp(s, view, f)));
    match ask {
        Ask::Measure(kind) => (
            tr("Measure {name}?").replace("{name}", &name),
            tr(match kind {
                Kind::Advance => "The printer homes X and Y, heats the nozzle to {temp} °C, and extrudes about 2 g of filament down the waste chute. This takes about 7 minutes.",
                Kind::Flow => "The printer homes X and Y, heats the nozzle to {temp} °C, and extrudes about 2 g of filament down the waste chute. This takes about 5 minutes.",
            })
            .replace("{temp}", &temp.to_string()),
            "Measure",
        ),
        Ask::Remove => (
            tr("Remove {name}?").replace("{name}", &{
                let hotend = hotends::fitted(&s.printer, language).map(|h| h.label(language));
                [Some(name), hotend].into_iter().flatten().collect::<Vec<_>>().join(" · ")
            }),
            filament.map_or(String::new(), |f| {
                let advance = f.advance.map(|_| {
                    tr("Prints with this filament use pressure advance from the print file until you measure it again.")
                });
                let flow = f.flow.filter(|flow| !flow.least).map(|_| {
                    tr("Prints with this filament aren't slowed to its max flow until you measure it again.")
                });
                advance.into_iter().chain(flow).collect::<Vec<_>>().join(" ")
            }),
            "Remove",
        ),
    }
}

fn action(a: Act) -> Action {
    Action::FilamentMeasure(a)
}

// ---- drawing ---------------------------------------------------------------------------------------------------------

/// The loaded filament's card, and the gaps between the cards and inside them.
const TOP: f32 = 88.0;
const GAP: f32 = 10.0;
const PAD: f32 = 14.0;
/// − 245 °C + at the right of the loaded filament.
const SIDE: f32 = 212.0;
const BUTTON_H: f32 = 48.0;

/// The top bar: Back, the page's name, and the hotend that's measured with.
pub fn title(ui: &mut Ui<Action>, s: &State, r: Rect) {
    let ink = ui.theme.ink;
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    let label = Label::new("", 16.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, Action::Settings(SettingsAct::Back), true);
    let (x, style) = (back.right() + 8.0, TextStyle::new(19.0, BOLD));
    widgets::text(ui, x, r.center_y() - lh(19.0) / 2.0, lh(19.0), ui.tr("Filament"), style, ink);
    super::hotend::entry(ui, s, r.right(), r.center_y());
}

fn stage(s: &State) -> &'static str {
    match s.printer.text(OBJECT, "stage") {
        "homing" => "Homing…",
        "heating" => "Heating the nozzle",
        "settling" => "Priming",
        "analyzing" => "Working out the result",
        "finishing" => "Finishing",
        _ => "Measuring",
    }
}

/// Wrapped lines from `y`, and where they end.
fn lines(ui: &mut Ui<Action>, at: (f32, f32, f32), text: &str, style: TextStyle, color: Color, most: usize) -> f32 {
    let ((x, mut y, w), height) = (at, lh(style.size));
    for line in widgets::wrap(ui, text, &style, w, most) {
        widgets::text(ui, x, y, height, &line, style, color);
        y += height;
    }
    y
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &MeasureView) {
    let (warn, warn_tint) = (ui.theme.warn, ui.theme.warn_tint);
    let (top, mut rest) = content().split_top(TOP, GAP);
    let running = running(s);
    let filament = loaded(s);
    let blocked = blocked(s);
    let can = supported(s) && blocked.is_none() && !running;
    hero(ui, s, view, top, filament.as_ref(), can);
    if running {
        return draw_running(ui, s, view, rest);
    }
    let Some(filament) = filament else { return };
    let result = s.printer.get(OBJECT, "result");
    let problem = result["problem"].as_str().filter(|_| result["filament"].as_str() == Some(&filament.id));
    if let Some(text) = blocked.map(|why| ui.tr(why)).or(problem) {
        let style = TextStyle::new(14.0, SEMIBOLD);
        let count = widgets::wrap(ui, text, &style, rest.w - 2.0 * PAD, 4).len() as f32;
        let (notice, below) = rest.split_top(count * lh(style.size) + 14.0, GAP);
        widgets::rounded(ui, notice, 10.0, warn_tint);
        lines(ui, (notice.x + PAD, notice.y + 7.0, notice.w - 2.0 * PAD), text, style, warn, 4);
        rest = below;
    }
    let (left, right) = rest.split_left((rest.w - GAP) / 2.0, GAP);
    advance_card(ui, s, left, filament.advance.as_ref(), can);
    flow_card(ui, right, filament.flow.as_ref(), can);
}

/// The loaded filament with its spool, Remove once something was measured, and the temperature to measure at.
fn hero(ui: &mut Ui<Action>, s: &State, view: &MeasureView, r: Rect, filament: Option<&Loaded>, can: bool) {
    let t = ui.theme;
    let (surface, ink, ink_2, inset) = (t.surface, t.ink, t.ink_2, t.inset);
    widgets::card(ui, r);
    let Some(filament) = filament else {
        let style = TextStyle::new(17.0, SEMIBOLD);
        let y = r.center_y() - lh(17.0) / 2.0;
        lines(ui, (r.x + PAD, y, r.w - 2.0 * PAD), ui.tr("Load a filament to measure it."), style, ink_2, 1);
        return;
    };
    let b = qbox::derive(&s.printer);
    let slot = b.loaded.and_then(|i| b.slot(i));
    let mut x = r.x + PAD;
    if let Some(slot) = slot {
        // The card is lit in the filament's color from its spool's side.
        if let Some(color) = slot.look.first() {
            for i in 0..12 {
                let w = 90.0 + 26.0 * i as f32;
                let fill = color.with_alpha(0.022);
                ui.push(Step::Box { r: Rect::new(r.x, r.y, w, r.h), radius: 14.0, fill, ring: None });
            }
        }
        let left = s.loaded_spool(slot.index).and_then(|sp| sp.left()).map(|left| left as f32);
        let size = 58.0;
        widgets::spool_left(ui, (x + size / 2.0 + 2.0, r.center_y()), size, slot.look, slot.present, true, left);
        x += size + 18.0;
    }
    let mut right = r.right() - PAD;
    if can {
        let temp = temp(s, view, filament);
        let side = Rect::new(right - SIDE, r.center_y() - 27.0, SIDE, 54.0);
        let (less, more) = (side.split_left(54.0, 0.0).0, side.split_right(54.0, 0.0).1);
        widgets::button(ui, less, ButtonKind::Plain, Label::new("−", 24.0), action(Act::Step(false)), temp > TEMP.0);
        widgets::button(ui, more, ButtonKind::Plain, Label::new("+", 24.0), action(Act::Step(true)), temp < highest(s));
        let (value, style) = (format!("{temp} °C"), TextStyle::new(21.0, BOLD));
        let at = side.center_x() - ui.measure(&value, &style) / 2.0;
        widgets::text(ui, at, side.center_y() - lh(21.0) / 2.0, lh(21.0), &value, style, ink);
        right = side.x - GAP;
    }
    if can && filament.key.is_some() {
        let button = Rect::new(right - 54.0, r.center_y() - 27.0, 54.0, 54.0);
        let label = Label::new("", 16.0).icon(Icon::Trash, 20.0);
        widgets::button(ui, button, ButtonKind::Plain, label, action(Act::Ask(Ask::Remove)), true);
        right = button.x - GAP;
    }
    let (style, w) = (TextStyle::new(21.0, BOLD), right - x);
    let pill = slot.map(|slot| slot.label.clone());
    let pill_w = pill.as_ref().map_or(0.0, |l| pill_width(ui, l, 12.0) + 8.0);
    let label = ui.tr("Loaded filament");
    // A long name takes a second line in place of the label over it.
    if ui.measure(&filament.name, &style) + pill_w > w {
        let count = widgets::wrap(ui, &filament.name, &style, w, 2).len() as f32;
        lines(ui, (x, r.center_y() - count * lh(21.0) / 2.0, w), &filament.name, style, ink, 2);
        return;
    }
    let y = r.center_y() - (lh(12.5) + 4.0 + lh(21.0)) / 2.0;
    widgets::section_label(ui, x, y, label);
    let y = y + lh(12.5) + 4.0;
    let nw = widgets::text(ui, x, y, lh(21.0), &filament.name, style, ink);
    if let Some(label) = pill {
        let fill = inset.mix(surface, 0.2);
        parts::pill(ui, x + nw + 8.0, y + (lh(21.0) - lh(13.5) - 8.0) / 2.0, &label, 12.0, fill, ink);
    }
}

/// A measurement's card with its name at the top, and at the foot the temperature it was measured at and the button that
/// measures. Gives what's between them.
fn panel(ui: &mut Ui<Action>, r: Rect, kind: Kind, temp: Option<Option<i64>>, can: bool) -> Rect {
    let (ink, ink_2) = (ui.theme.ink, ui.theme.ink_2);
    widgets::card(ui, r);
    let mut inner = r.inset(PAD);
    widgets::text_fit(
        ui,
        inner.x,
        inner.y - 2.0,
        lh(17.0),
        ui.tr(kind.title()),
        TextStyle::new(17.0, BOLD),
        ink,
        inner.w,
    );
    inner = inner.split_top(lh(17.0), 0.0).1;
    let at = temp.flatten().map(|t| ui.tr("Measured at {temp} °C").replace("{temp}", &t.to_string()));
    if !can && at.is_none() {
        return inner;
    }
    let (body, foot) = inner.split_bottom(if can { BUTTON_H } else { lh(14.0) }, 8.0);
    let mut w = foot.w;
    if can {
        let (style, name) = match temp {
            Some(_) => (ButtonKind::Plain, "Measure again"),
            None => (ButtonKind::Primary, "Measure"),
        };
        let label = Label::new(ui.tr(name), 16.0);
        let button = foot.split_right((label.width(ui) + 32.0).max(120.0), 0.0).1;
        widgets::button(ui, button, style, label, action(Act::Ask(Ask::Measure(kind))), true);
        w = button.x - foot.x - 8.0;
    }
    if let Some(at) = at {
        // On one line at VO UI's size where it takes two at the VO screen's.
        let style = widgets::one_line(ui, &at, TextStyle::new(14.0, 400), w);
        let count = widgets::wrap(ui, &at, &style, w, 2).len() as f32;
        lines(ui, (foot.x, foot.center_y() - count * lh(style.size) / 2.0, w), &at, style, ink_2, 2);
    }
    body
}

/// Where a measurement's chart goes once there is one.
fn unmeasured(ui: &mut Ui<Action>, r: Rect, kind: Kind, hint: Option<&str>) {
    let (ink, ink_2) = (ui.theme.ink, ui.theme.ink_2);
    let (style, small) = (TextStyle::new(16.0, SEMIBOLD), TextStyle::new(14.0, 400));
    // The title on one line at VO UI's size where it takes two at the VO screen's.
    let style = widgets::one_line(ui, ui.tr("Not measured with this hotend"), style, r.w - 24.0);
    let title = widgets::wrap(ui, ui.tr("Not measured with this hotend"), &style, r.w - 24.0, 2);
    let mut hint = hint.map_or(Vec::new(), |hint| widgets::wrap(ui, hint, &small, r.w - 24.0, 3));
    let mut chart = Rect::new(r.center_x() - 66.0, 0.0, 132.0, 62.0);
    let mut height = chart.h + 14.0 + title.len() as f32 * lh(style.size) + hint.len() as f32 * lh(14.0);
    if height + 16.0 > r.h {
        height -= hint.len() as f32 * lh(14.0);
        hint.clear();
    }
    // A lower chart where the card is still too short for it (the Q2's screen).
    if height + 8.0 > r.h {
        let lower = (chart.h - (height + 8.0 - r.h)).max(30.0);
        height -= chart.h - lower;
        chart.h = lower;
    }
    let mut y = r.center_y() - height / 2.0;
    charts::ghost(ui, Rect { y, ..chart }, kind == Kind::Flow);
    y += chart.h + 14.0;
    for (text, style, color) in title.iter().map(|l| (l, style, ink)).chain(hint.iter().map(|l| (l, small, ink_2))) {
        let x = r.center_x() - ui.measure(text, &style) / 2.0;
        widgets::text(ui, x, y, lh(style.size), text, style, color);
        y += lh(style.size);
    }
}

/// Pressure advance: whether prints use what was measured or the print file's, and the curve.
fn advance_card(ui: &mut Ui<Action>, s: &State, r: Rect, own: Option<&Advance>, can: bool) {
    let (accent_ink, ink_2) = (ui.theme.accent_ink, ui.theme.ink_2);
    let body = panel(ui, r, Kind::Advance, own.map(|a| a.temp), can);
    let Some(own) = own else {
        let hint = can.then(|| ui.tr("Measure each filament at the temperature you print it at."));
        return unmeasured(ui, body, Kind::Advance, hint);
    };
    let (line, color) = if measured::in_use(&s.printer).is_some() {
        ("Pressure advance in the print file is ignored.", accent_ink)
    } else {
        ("Pressure advance in the print file is used.", ink_2)
    };
    let y = lines(ui, (body.x, body.y, body.w), ui.tr(line), TextStyle::new(14.0, SEMIBOLD), color, 2) + 6.0;
    let chart = Rect::new(body.x, y, body.w, body.bottom() - y);
    let advance = s.printer.num("extruder", "pressure_advance");
    charts::curve(ui, chart, &own.curve, advance, measured::flow_now(s));
}

/// Max flow: the number, whether prints are held to it, and the force at each flow that led to it.
fn flow_card(ui: &mut Ui<Action>, r: Rect, own: Option<&MaxFlow>, can: bool) {
    let (ink, ink_2, ink_3) = (ui.theme.ink, ui.theme.ink_2, ui.theme.ink_3);
    let body = panel(ui, r, Kind::Flow, own.map(|f| f.temp), can);
    let Some(own) = own else { return unmeasured(ui, body, Kind::Flow, None) };
    let hint = TextStyle::new(14.0, 400);
    let text = ui.tr(if own.least {
        "The hotend kept up with every flow tried, so prints aren't slowed."
    } else {
        "Faster parts of a print slow down to this flow."
    });
    let hint_h = widgets::wrap(ui, text, &hint, body.w, 3).len() as f32 * lh(14.0);
    let charted = !own.forces.is_empty();
    // The number stands at the title's right over its chart, and has the card to itself without one.
    let size = if charted { 32.0 } else { 56.0 };
    let number = own.number();
    let unit = (ui.tr("mm³/s"), TextStyle::new(17.0, SEMIBOLD), ink_3, 7.0);
    let runs = [(&*number, TextStyle::new(size, BOLD), ink, 0.0), unit];
    let (x, top) = if charted {
        (body.right() - widgets::runs_width(ui, &runs), r.y + 8.0)
    } else {
        (body.x, body.center_y() - (size * 1.1 + hint_h) / 2.0)
    };
    widgets::text_runs(ui, x, baseline(top, size * 1.1, size), &runs);
    let y = if charted { body.y + 6.0 } else { top + size * 1.1 };
    let y = lines(ui, (body.x, y, body.w), text, hint, ink_2, 3) + 6.0;
    if charted {
        let chart = Rect::new(body.x, y, body.w, body.bottom() - y);
        charts::force(ui, chart, &own.forces, Some(own.held), true);
    }
}

/// The measurement that runs: which one, its stage, how far it is, and Stop, over the forces as they come in.
fn draw_running(ui: &mut Ui<Action>, s: &State, view: &MeasureView, r: Rect) {
    let (accent_ink, ink, ink_3) = (ui.theme.accent_ink, ui.theme.ink, ui.theme.ink_3);
    widgets::card(ui, r);
    let inner = r.inset(PAD);
    let (head, chart) = inner.split_top(54.0, 12.0);
    let label = Label::new(ui.tr(if view.stopping { "Stopping…" } else { "Stop" }), 17.0);
    let button = head.split_right((label.width(ui) + 40.0).max(140.0), 0.0).1;
    widgets::button(ui, button, ButtonKind::Danger, label, action(Act::Stop), !view.stopping);
    let kind = Kind::of(s.printer.text(OBJECT, "kind"));
    let doing = doing(ui, s);
    let w = button.x - head.x - 16.0;
    let style = TextStyle::new(19.0, BOLD);
    // The nozzle's temperature now, and what it's heating to.
    let mut temp_w = 0.0;
    if let Some(now) = s.printer.num("extruder", "temperature") {
        let target = s.printer.num("extruder", "target").filter(|target| *target > 0.0);
        let (now, target) = (format!("{now:.0}°"), target.map_or(String::new(), |target| format!("→ {target:.0}°")));
        let runs = [(&*now, style, ink, 0.0), (&*target, style, ink_3, if target.is_empty() { 0.0 } else { 6.0 })];
        let wide = widgets::runs_width(ui, &runs);
        widgets::text_runs(ui, head.x + w - wide, baseline(head.y + 2.0, lh(19.0), 19.0), &runs);
        temp_w = wide + 14.0;
    }
    widgets::text_fit(ui, head.x, head.y + 2.0, lh(19.0), &doing, style, accent_ink, w - temp_w);
    widgets::bar(ui, Rect::new(head.x, head.bottom() - 14.0, w, 10.0), progress(s));
    let forces = measured::forces(s.printer.get(OBJECT, "steps"));
    charts::force(ui, chart, &forces, None, kind == Some(Kind::Flow));
}

/// The measurement and how far it is, "Pressure advance · Priming".
fn doing(ui: &Ui<Action>, s: &State) -> String {
    match Kind::of(s.printer.text(OBJECT, "kind")) {
        Some(kind) => format!("{} · {}", ui.tr(kind.title()), ui.tr(stage(s))),
        None => ui.tr(stage(s)).to_string(),
    }
}

fn progress(s: &State) -> f32 {
    s.printer.num(OBJECT, "progress").unwrap_or(0.0).clamp(0.0, 1.0) as f32
}

/// A print's own measurement of a filament it loads for the first time (`vo_measure_new_filaments`), in place of
/// Printing's tiles, with Skip. VO UI's Home shows the same.
pub fn during_print(ui: &mut Ui<Action>, r: Rect, s: &State, skipping: bool) {
    let (inset, ink, ink_2) = (ui.theme.inset, ui.theme.ink, ui.theme.ink_2);
    ui.push(Step::Box { r, radius: 10.0, fill: inset, ring: None });
    let label = Label::new(ui.tr("Skip"), 17.0).icon(Icon::SkipForward, 18.0);
    let inner = r.inset(12.0);
    let button = inner.split_right((label.width(ui) + 32.0).max(120.0), 0.0).1;
    widgets::button(ui, button, ButtonKind::Plain, label, action(Act::Stop), !skipping);
    let w = button.x - inner.x - 14.0;
    let name = s.printer.get(OBJECT, "filament")["name"].as_str().unwrap_or("").to_string();
    let title = ui.tr("Measuring {name}").replace("{name}", &name);
    let y = inner.y - 5.0;
    widgets::text_fit(ui, inner.x, y, lh(16.0), &title, TextStyle::new(16.0, BOLD), ink, w);
    let doing = doing(ui, s);
    widgets::text_fit(ui, inner.x, y + lh(16.0), lh(14.0), &doing, TextStyle::new(14.0, 400), ink_2, w);
    track(ui, Rect::new(inner.x, inner.bottom() - 6.0, w, 8.0), s);
}

/// How far the measurement is, on an inset card.
fn track(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let (line, accent) = (ui.theme.line_strong, ui.theme.accent);
    ui.push(Step::Box { r, radius: r.h / 2.0, fill: line, ring: None });
    let w = (r.w * progress(s)).round();
    if w > 0.0 {
        ui.push(Step::Box { r: Rect::new(r.x, r.y, w, r.h), radius: r.h / 2.0, fill: accent, ring: None });
    }
}

/// The same at print start, where the stage list names the filament: how far it is over Skip.
pub fn during_start(ui: &mut Ui<Action>, r: Rect, s: &State, skipping: bool) {
    let label = Label::new(ui.tr("Skip"), 17.0).icon(Icon::SkipForward, 18.0);
    widgets::bar(ui, Rect::new(r.x, r.y, r.w, 8.0), progress(s));
    let button = r.split_bottom(52.0, 0.0).1;
    widgets::button(ui, button, ButtonKind::Plain, label, action(Act::Stop), !skipping);
}

/// Calibration's way in, beside Bed screws at the foot of its page.
pub fn entry(ui: &mut Ui<Action>, x: f32, bottom: f32) {
    let label = Label::new(ui.tr("Filament"), 16.0);
    let r = Rect::new(x, bottom - 48.0, label.width(ui) + 32.0, 48.0);
    widgets::button(ui, r, ButtonKind::Plain, label, action(Act::Open), true);
}

/// From a state file's `view.filament_measure`: `{"open": true, "stopping": false}`.
pub fn from_fixture(v: &Value) -> MeasureView {
    MeasureView {
        open: v["open"].as_bool().unwrap_or(false),
        temp: None,
        stopping: v["stopping"].as_bool().unwrap_or(false),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state(status: Value) -> State {
        let mut s = State { connected: true, ..State::default() };
        s.printer.set_objects(&json!({"objects": ["webhooks", "print_stats", "idle_timeout", "extruder", OBJECT]}));
        s.printer.set_settings(&json!({"extruder": {"max_temp": 300}}));
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}, "idle_timeout": {"state": "Idle"}}));
        s.printer.merge(&json!({OBJECT: {"supported": true, "running": false, "filament": {"id": "QFA00", "name": "QIDI PLA Basic", "temp": 210}, "curves": []}}));
        s.printer.merge(&status);
        s
    }

    fn script(s: &State, view: &MeasureView, ask: Ask) -> Option<String> {
        Some(call(s, view, ask)?.params["script"].as_str()?.to_string())
    }

    #[test]
    fn removing_names_the_hotend_whose_results_go() {
        let s = state(json!({OBJECT: {"hotend": "bimetal-0.6", "hotends": [
            {"id": "bimetal-0.6", "type": "bimetal", "name": "Bimetal", "size": 0.6, "own": false}]}}));
        let (question, _, _) = question(&s, &MeasureView::default(), Ask::Remove);
        assert_eq!(question, "Remove QIDI PLA Basic · Bimetal 0.6 mm?");
    }

    #[test]
    fn it_measures_at_the_offered_or_the_chosen_temperature() {
        let s = state(json!({}));
        let mut view = MeasureView::default();
        assert_eq!(
            script(&s, &view, Ask::Measure(Kind::Advance)).as_deref(),
            Some("VO_PRESSURE_CURVE_CALIBRATE TEMP=210")
        );
        step(&s, &mut view, true);
        assert_eq!(
            script(&s, &view, Ask::Measure(Kind::Advance)).as_deref(),
            Some("VO_PRESSURE_CURVE_CALIBRATE TEMP=215")
        );
        assert_eq!(script(&s, &view, Ask::Measure(Kind::Flow)).as_deref(), Some("VO_MAX_FLOW_CALIBRATE TEMP=215"));
        // Another filament starts at its own temperature, and none is hotter than the nozzle takes.
        let s = state(json!({OBJECT: {"filament": {"id": "QFR01", "name": "PEEK", "temp": 390}}}));
        assert_eq!(
            script(&s, &view, Ask::Measure(Kind::Advance)).as_deref(),
            Some("VO_PRESSURE_CURVE_CALIBRATE TEMP=300")
        );
    }

    #[test]
    fn it_removes_the_loaded_filaments_result() {
        let s = state(json!({}));
        assert_eq!(script(&s, &MeasureView::default(), Ask::Remove), None);
        let s = state(
            json!({OBJECT: {"curves": [{"id": "QFA00", "key": "QFX02", "name": "QIDI PLA Basic", "temp": 220, "flow": [1, 2], "extra": [0.1, 0.2]}]}}),
        );
        assert_eq!(
            script(&s, &MeasureView::default(), Ask::Remove).as_deref(),
            Some("VO_PRESSURE_CURVE_REMOVE FILAMENT=QFX02")
        );
        assert!(!question(&s, &MeasureView::default(), Ask::Remove).1.is_empty());
        // A max flow alone can be removed too, and no print changes when none was held to it.
        let s = state(
            json!({OBJECT: {"flows": [{"id": "QFA00", "key": "QFA00", "temp": 220, "flow": 22, "least": true}]}}),
        );
        assert_eq!(
            script(&s, &MeasureView::default(), Ask::Remove).as_deref(),
            Some("VO_PRESSURE_CURVE_REMOVE FILAMENT=QFA00")
        );
        assert_eq!(question(&s, &MeasureView::default(), Ask::Remove).1, "");
        let s = state(json!({OBJECT: {"flows": [{"id": "QFA00", "key": "QFA00", "temp": 220, "flow": 22}]}}));
        assert!(question(&s, &MeasureView::default(), Ask::Remove).1.contains("max flow"));
    }

    #[test]
    fn nothing_starts_during_a_print_or_a_measurement_or_without_the_firmware() {
        for status in [
            json!({"print_stats": {"state": "paused"}}),
            json!({"idle_timeout": {"state": "Printing"}}),
            json!({OBJECT: {"running": true}}),
            json!({OBJECT: {"supported": false}}),
            json!({OBJECT: {"filament": null}}),
        ] {
            assert_eq!(
                script(&state(status.clone()), &MeasureView::default(), Ask::Measure(Kind::Advance)),
                None,
                "{status}"
            );
        }
    }

    #[test]
    fn calibration_offers_it_where_the_printer_can_measure_or_has_a_result() {
        assert!(available(&state(json!({}))));
        assert!(!available(&state(json!({OBJECT: {"supported": false}}))));
        assert!(available(&state(
            json!({OBJECT: {"supported": false, "curves": [{"id": "QFA00", "key": "QFA00", "temp": 220}]}})
        )));
    }
}
