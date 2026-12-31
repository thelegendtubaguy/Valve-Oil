//! The charts of what was measured of a filament (`data::measured`), as VO UI's `CurveChart` and `ForceChart` draw them:
//! the pressure curve beside the straight line one pressure advance value gives, with a dot at the flow being printed,
//! and the force on the nozzle at each flow up to the printer's limit.

use super::Action;
use crate::data::measured::{single, Curve, Force};
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, BOLD, SEMIBOLD};
use std::rc::Rc;

/// The labels at a chart's left, above it, and below it.
const LEFT: f32 = 32.0;
const ABOVE: f32 = 20.0;
const BELOW: f32 = 34.0;
const SMALL: f32 = 12.5;

/// Round steps for an axis from 0 to `top`, about `count` of them.
fn ticks(top: f64, count: f64) -> Vec<f64> {
    if top <= 0.0 {
        return vec![0.0];
    }
    let raw = top / count;
    let unit = 10f64.powf(raw.log10().floor());
    let step = [1.0, 2.0, 5.0, 10.0].map(|k| k * unit).into_iter().find(|s| *s >= raw).unwrap_or(raw);
    (0..=(top / step + 1e-6) as usize).map(|i| i as f64 * step).collect()
}

/// A chart's plot: where 0 to `top` across and 0 to `most` up fall in `r`.
#[derive(Clone, Copy)]
struct Plot {
    r: Rect,
    top: f64,
    most: f64,
}

impl Plot {
    fn x(&self, flow: f64) -> f32 {
        self.r.x + (flow / self.top) as f32 * self.r.w
    }

    fn y(&self, value: f64) -> f32 {
        self.r.bottom() - (value / self.most) as f32 * self.r.h
    }

    /// The names of both axes, the grid, and the numbers along them.
    fn axes(&self, ui: &mut Ui<Action>, (name, y): (&str, f32), up: &[(f64, String)]) {
        let (line, ink_3) = (ui.theme.line, ui.theme.ink_3);
        let style = TextStyle::new(SMALL, 400);
        let left = self.r.x - LEFT;
        widgets::text_fit(ui, left, y, lh(SMALL), name, style, ink_3, self.r.w + LEFT);
        for (value, label) in up {
            let y = self.y(*value).round();
            widgets::rounded(ui, Rect::new(self.r.x, y, self.r.w, 1.0), 0.0, line);
            widgets::text_right(ui, self.r.x - 6.0, y - lh(SMALL) / 2.0, lh(SMALL), label, style, ink_3);
        }
        for flow in ticks(self.top, (self.r.w as f64 / 70.0).max(3.0)) {
            let label = crate::data::gcode::number(flow);
            let x = self.x(flow) - ui.measure(&label, &style) / 2.0;
            widgets::text(ui, x, self.r.bottom() + 3.0, lh(SMALL), &label, style, ink_3);
        }
        let name = ui.tr("Flow (mm³/s)");
        let x = self.r.center_x() - ui.measure(name, &style) / 2.0;
        widgets::text(ui, x, self.r.bottom() + 18.0, lh(SMALL), name, style, ink_3);
    }

    /// Points along the curve between two flows, closer together at the start where it bends.
    fn along(&self, curve: &Curve, from: f64, to: f64) -> Vec<(f32, f32)> {
        const N: usize = 40;
        let at = |i: usize| self.top * (i as f64 / N as f64).powi(2);
        let between = (0..=N).map(at).filter(|f| *f > from && *f < to);
        let flows = std::iter::once(from).chain(between).chain(std::iter::once(to));
        let mut points: Vec<(f32, f32)> = Vec::with_capacity(N + 2);
        for point in flows.map(|f| (self.x(f), self.y(curve.extra(f)))) {
            // Points on top of each other make a spike where the line joins them.
            if points.last().is_none_or(|last| (point.0 - last.0).hypot(point.1 - last.1) >= 2.0) {
                points.push(point);
            }
        }
        points
    }

    /// The color under the curve, fading towards the bottom, and the curve itself, dotted past what was measured.
    fn curve(&self, ui: &mut Ui<Action>, curve: &Curve, width: f32) {
        let (accent, ink) = (ui.theme.accent, ui.theme.accent_ink);
        let whole = self.along(curve, 0.0, self.top);
        ui.push(Step::Fade { points: Rc::from(whole), floor: self.r.bottom(), color: accent.with_alpha(0.42) });
        let measured = curve.highest.min(self.top);
        let points = Rc::from(self.along(curve, 0.0, measured));
        ui.push(Step::Polyline { points, color: ink, width, dash: None });
        if measured < self.top {
            let points = Rc::from(self.along(curve, measured, self.top));
            ui.push(Step::Polyline { points, color: ink, width: 2.0, dash: Some((2.0, 5.0)) });
        }
    }

    /// The flow being printed, on the curve.
    fn now(&self, ui: &mut Ui<Action>, curve: &Curve, now: Option<f64>) {
        let Some(flow) = now.filter(|f| *f > 0.0).map(|f| f.min(self.top)) else { return };
        let (accent, surface) = (ui.theme.accent, ui.theme.surface);
        let (cx, cy) = (self.x(flow), self.y(curve.extra(flow)));
        ui.push(Step::Circle { cx, cy, r: 10.0, fill: Some(accent.with_alpha(0.3)), stroke: None });
        ui.push(Step::Circle { cx, cy, r: 5.5, fill: Some(accent), stroke: Some((surface, 2.0, None)) });
    }
}

/// A filament's pressure curve in `r`, with one pressure advance value's line dashed beside it, what was measured as
/// dots, and the flow being printed.
pub fn curve(ui: &mut Ui<Action>, r: Rect, curve: &Curve, advance: Option<f64>, now: Option<f64>) {
    let (ink_2, accent_ink, surface) = (ui.theme.ink_2, ui.theme.accent_ink, ui.theme.surface);
    let top = curve.top();
    let inner = Rect::new(r.x + LEFT, r.y + ABOVE, r.w - LEFT - 6.0, r.h - ABOVE - BELOW);
    let plot = Plot { r: inner, top, most: curve.extra(top) * 1.08 };
    let up: Vec<_> = ticks(plot.most, 3.0).into_iter().map(|v| (v, crate::data::gcode::number(v))).collect();
    plot.axes(ui, (ui.tr("Filament pushed ahead (mm)"), r.y), &up);
    plot.curve(ui, curve, 3.0);
    if let Some(advance) = advance.filter(|a| *a > 0.0) {
        // One value's line leaves the plot at its right or its top.
        let end = top.min(top * plot.most / single(advance, top));
        let points = [(plot.x(0.0), plot.y(0.0)), (plot.x(end), plot.y(single(advance, end)))];
        ui.push(Step::Polyline { points: Rc::from(points), color: ink_2, width: 1.5, dash: Some((6.0, 4.0)) });
        let (label, style) = (format!("PA {advance:.3}"), TextStyle::new(SMALL, SEMIBOLD));
        let x = plot.x(end) - ui.measure(&label, &style) - 4.0;
        let y = plot.y(single(advance, (x - inner.x) as f64 / inner.w as f64 * top)) + 3.0;
        // Under its line, where there's room for it.
        if y + lh(SMALL) < inner.bottom() {
            widgets::text(ui, x, y, lh(SMALL), &label, style, ink_2);
        }
    }
    for (flow, extra) in curve.points.iter().filter(|(flow, _)| *flow <= top) {
        let (cx, cy) = (plot.x(*flow), plot.y(*extra));
        ui.push(Step::Circle { cx, cy, r: 4.0, fill: Some(accent_ink), stroke: Some((surface, 2.0, None)) });
    }
    plot.now(ui, curve, now);
}

/// The curve alone across `r`, with the flow being printed on it.
pub fn spark(ui: &mut Ui<Action>, r: Rect, curve: &Curve, now: Option<f64>) {
    let top = curve.top();
    let inner = Rect::new(r.x, r.y + 10.0, r.w, r.h - 10.0);
    let plot = Plot { r: inner, top, most: curve.extra(top) };
    plot.curve(ui, curve, 2.5);
    plot.now(ui, curve, now);
}

/// The force on the nozzle at each flow in `r`, under the force the printer stops at. `held` is the max flow it found,
/// None while it measures: a flow over it didn't hold. Max flow is `columns`, and pressure advance's blocks are dots.
pub fn force(ui: &mut Ui<Action>, r: Rect, forces: &[Force], held: Option<f64>, columns: bool) {
    let t = ui.theme;
    let (accent, bad, surface, ink_2, on_accent) = (t.accent, t.bad, t.surface, t.ink_2, t.on_accent);
    let last = forces.iter().map(|f| f.flow).fold(0.0, f64::max);
    // While it measures, there's room for the flows to come.
    let top = match held {
        Some(_) => last + 2.0,
        None => (last + 2.0).max(if columns { 24.0 } else { 16.0 }),
    };
    let inner = Rect::new(r.x + LEFT, r.y + ABOVE + 12.0, r.w - LEFT - 6.0, r.h - ABOVE - 12.0 - BELOW);
    let plot = Plot { r: inner, top, most: 1.04 };
    let up = [(0.0, "0%".to_string()), (0.5, "50%".to_string())];
    plot.axes(ui, (ui.tr("Force on the nozzle"), r.y), &up);
    let w = (inner.w / top as f32 * 2.0 - 4.0).clamp(4.0, 24.0).floor();
    for one in forces {
        let share = one.force.clamp(0.0, plot.most);
        let (x, y) = (plot.x(one.flow), plot.y(share));
        if !columns {
            ui.push(Step::Circle { cx: x, cy: y, r: 5.0, fill: Some(accent), stroke: Some((surface, 2.0, None)) });
            continue;
        }
        let color = if held.is_some_and(|held| one.flow > held) { bad } else { accent };
        let fill = surface.mix(color, 0.35 + 0.65 * share.min(1.0) as f32);
        // On whole pixels, so its two boxes meet cleanly.
        let bar = Rect::new((x - w / 2.0).round(), y.round(), w, inner.bottom().round() - y.round());
        widgets::rounded(ui, bar, 4.0_f32.min(bar.h / 2.0), fill);
        if bar.h > 8.0 {
            // It stands on the axis, so only its top is round.
            widgets::rounded(ui, Rect::new(bar.x, bar.bottom() - 6.0, w, 6.0), 0.0, fill);
        }
        if held == Some(one.flow) && bar.h > 22.0 {
            let (label, style) = (crate::data::gcode::number(one.flow), TextStyle::new(SMALL, BOLD));
            let wide = ui.measure(&label, &style);
            if wide <= w {
                widgets::text(ui, bar.center_x() - wide / 2.0, bar.y + 4.0, lh(SMALL), &label, style, on_accent);
            }
        }
    }
    let y = plot.y(1.0);
    let points = Rc::from([(inner.x, y), (inner.right(), y)]);
    ui.push(Step::Polyline { points, color: ink_2, width: 1.5, dash: Some((6.0, 4.0)) });
    let (label, style) = (ui.tr("Force limit"), TextStyle::new(SMALL, SEMIBOLD));
    widgets::text_right(ui, inner.right(), y - lh(SMALL) - 2.0, lh(SMALL), label, style, ink_2);
}

/// Where a chart goes once there's a measurement: an axis with a curve or columns only hinted at.
pub fn ghost(ui: &mut Ui<Action>, r: Rect, columns: bool) {
    let (ink_3, line) = (ui.theme.ink_3, ui.theme.line_strong);
    let axis = [(r.x, r.y), (r.x, r.bottom()), (r.right(), r.bottom())];
    ui.push(Step::Polyline { points: Rc::from(axis), color: line, width: 1.5, dash: None });
    if columns {
        let step = r.w / 7.0;
        for i in 0..6 {
            let h = r.h * (0.18 + 0.13 * i as f32);
            let bar = Rect::new(r.x + step * (i as f32 + 0.6), r.bottom() - 1.0 - h, step * 0.6, h);
            widgets::rounded(ui, bar, 3.0, ink_3.with_alpha(0.18 + 0.05 * i as f32));
        }
        return;
    }
    let point = |i: usize| {
        let x = i as f32 / 24.0;
        (r.x + x * r.w * 0.96, r.bottom() - x.powf(0.55) * r.h * 0.86)
    };
    let points: Vec<_> = (0..=24).map(point).collect();
    ui.push(Step::Polyline { points: Rc::from(points), color: ink_3, width: 2.5, dash: Some((2.0, 6.0)) });
}

/// What was measured of a filament with the fitted hotend, for its row or page: "PA curve" and its max flow, or while
/// `missing`, that it has no curve for it. Each with whether it's the curve.
pub fn facts(ui: &Ui<Action>, s: &crate::data::state::State, id: Option<&str>, missing: bool) -> Vec<(String, bool)> {
    use crate::data::measured;
    let p = &s.printer;
    let Some(id) = id.filter(|_| measured::known(p)) else { return Vec::new() };
    let mut out = Vec::new();
    if measured::advance(p, id).is_some() {
        out.push((ui.tr("PA curve").to_string(), true));
    } else if missing {
        out.push((ui.tr("No PA curve for this hotend").to_string(), false));
    }
    if let Some(flow) = measured::max_flow(p, id) {
        out.push((format!("{} {}", flow.number(), ui.tr("mm³/s")), false));
    }
    out
}

/// [`facts`] as pills from (x, y), as many as fit in `w`.
pub fn pills(ui: &mut Ui<Action>, (mut x, y): (f32, f32), w: f32, facts: &[(String, bool)]) {
    let t = ui.theme;
    let end = x + w;
    for (text, curve) in facts {
        let style = TextStyle::new(13.5, SEMIBOLD);
        let wide = 20.0 + ui.measure(text, &style);
        if x + wide > end {
            break;
        }
        let r = Rect::new(x, y, wide, 23.0);
        let (fill, ink) = if *curve { (t.accent_tint, t.accent_ink) } else { (t.inset, t.ink_2) };
        let ring = (!curve).then(|| Ring::inset(t.line, 1.0));
        ui.push(Step::Box { r, radius: r.h / 2.0, fill, ring });
        widgets::text(ui, x + 10.0, r.center_y() - lh(13.5) / 2.0, lh(13.5), text, style, ink);
        x = r.right() + 6.0;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_axis_gets_round_numbers() {
        assert_eq!(ticks(0.46, 3.0), [0.0, 0.2, 0.4]);
        assert_eq!(ticks(20.0, 4.0), [0.0, 5.0, 10.0, 15.0, 20.0]);
        assert_eq!(ticks(0.0, 4.0), [0.0]);
    }

    #[test]
    fn a_filament_says_whether_this_printer_measured_it() {
        use crate::data::measured::OBJECT;
        use crate::gfx::{color::Theme, text::Fonts};
        use serde_json::json;
        let (fonts, theme) = (Fonts::new(), Theme::dark(None));
        let ui = Ui::new(&fonts, &theme, None);
        let mut s = crate::data::state::State::default();
        s.printer.set_objects(&json!({"objects": ["webhooks", OBJECT]}));
        assert!(facts(&ui, &s, Some("QFA00"), true).is_empty(), "a printer that can't measure says nothing");
        s.printer.merge(&json!({OBJECT: {"supported": true,
            "curves": [{"id": "QFA00", "key": "QFA00", "flow": [1, 2], "extra": [0.1, 0.2]}],
            "flows": [{"id": "QFA00", "key": "QFA00", "flow": 18, "least": true}]}}));
        let texts = |id, missing| facts(&ui, &s, id, missing).into_iter().map(|f| f.0).collect::<Vec<_>>();
        assert_eq!(texts(Some("QFA00"), true), ["PA curve", "≥ 18 mm³/s"]);
        assert_eq!(texts(Some("QFB01"), true), ["No PA curve for this hotend"]);
        assert!(texts(Some("QFB01"), false).is_empty() && texts(None, true).is_empty());
    }
}
