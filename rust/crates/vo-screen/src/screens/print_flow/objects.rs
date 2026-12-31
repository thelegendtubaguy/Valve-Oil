//! Objects (mockups `objects` and `objects-ask`, approved 2026-12-06): the plate from above with each object the
//! file defines, the one printing now in the accent, the others in green, those left out dashed in red, and the
//! toolhead with faint crosshairs. An object without an outline is a dot, and a name shows only where it fits inside
//! its outline, so names never cover other objects; beside it the list, each object with Leave out. Leaving one out
//! asks first, in one line, and sends VO UI's `EXCLUDE_OBJECT`.

use super::super::frame::content;
use super::super::{scroll, Action};
use super::{PrintAction, PrintView};
use crate::data::printer::Printer;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, ButtonKind, Label, BOLD, CONTROL};
use serde_json::Value;
use std::rc::Rc;

const GAP: f32 = 12.0;
const MAP: f32 = 376.0;
pub const ROW: f32 = 70.0;

/// The toolhead's fields Objects reads while it shows, and `exclude_object`'s current object.
pub fn subscription() -> [(&'static str, Value); 2] {
    [("toolhead", serde_json::json!(["position", "axis_minimum", "axis_maximum"])), ("exclude_object", Value::Null)]
}

/// An object the file defines.
#[derive(Clone, Debug, PartialEq)]
pub struct Part {
    pub name: String,
    pub center: Option<(f64, f64)>,
    pub polygon: Vec<(f64, f64)>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PartState {
    Now,
    Printing,
    LeftOut,
}

/// Whether any of `exclude_object`'s objects came without its outline. QIDI's Moonraker takes the outlines out of the
/// subscription (klippy_connection.py, the same on every printer) but not out of a query, which the app then asks.
pub fn outline_missing(objects: &Value) -> bool {
    objects.as_array().is_some_and(|a| a.iter().any(|o| o.get("polygon").is_none()))
}

fn point(v: &Value) -> Option<(f64, f64)> {
    Some((v.get(0)?.as_f64()?, v.get(1)?.as_f64()?))
}

fn polygon(o: &Value) -> Vec<(f64, f64)> {
    o.get("polygon").and_then(Value::as_array).map_or(Vec::new(), |a| a.iter().filter_map(point).collect())
}

/// `useExcludeObject` and `useOutlines`: the objects, with each one's state, and their outlines from `outlines`, the
/// objects as queried, where the subscription has none. The next print can define an object of the same name somewhere
/// else, so the center has to match too.
pub fn parts(p: &Printer, outlines: &Value) -> Vec<(Part, PartState)> {
    let queried = |i: usize, o: &Value| {
        let same = |q: &&Value| q.get("name") == o.get("name") && q.get("center") == o.get("center");
        // Klipper sorts both lists by name, so an object is nearly always at the same place in each.
        let found = outlines.get(i).filter(same).or_else(|| outlines.as_array()?.iter().find(same));
        found.map_or(Vec::new(), polygon)
    };
    let excluded: Vec<&str> = p
        .get("exclude_object", "excluded_objects")
        .as_array()
        .map_or(Vec::new(), |a| a.iter().filter_map(Value::as_str).collect());
    let current = p.text("exclude_object", "current_object");
    p.get("exclude_object", "objects")
        .as_array()
        .map(|a| {
            a.iter()
                .enumerate()
                .filter_map(|(i, o)| {
                    let name = o.get("name")?.as_str()?.to_string();
                    let polygon = if o.get("polygon").is_some() { polygon(o) } else { queried(i, o) };
                    let state = if excluded.contains(&name.as_str()) {
                        PartState::LeftOut
                    } else if name == current {
                        PartState::Now
                    } else {
                        PartState::Printing
                    };
                    Some((Part { center: o.get("center").and_then(point), name, polygon }, state))
                })
                .collect()
        })
        .unwrap_or_default()
}

/// Klipper's named objects, as [`parts`] reads them.
fn names(p: &Printer) -> impl Iterator<Item = &str> {
    p.get("exclude_object", "objects").as_array().into_iter().flatten().filter_map(|o| o.get("name")?.as_str())
}

/// How many objects the file defines, and how many are left out: what [`parts`] gives, counted without building
/// the parts and their outlines, since Tune and the page's checks ask for it every frame.
pub fn count(p: &Printer) -> (usize, usize) {
    let excluded = p.get("exclude_object", "excluded_objects").as_array();
    let left_out = |name: &str| excluded.is_some_and(|a| a.iter().any(|v| v.as_str() == Some(name)));
    names(p).fold((0, 0), |(all, out), name| (all + 1, out + usize::from(left_out(name))))
}

/// Whether the file defines any objects.
pub fn any(p: &Printer) -> bool {
    names(p).next().is_some()
}

/// `partLabel`: Klipper's object names as people read them.
pub fn label(name: &str) -> String {
    name.replace('_', " ")
}

/// The bed's corners (x0, y0, x1, y1) as VO UI's map takes them.
fn bed(p: &Printer) -> (f64, f64, f64, f64) {
    let axis = |field: &str, i: usize| p.get("toolhead", field).get(i).and_then(Value::as_f64);
    let setting =
        |stepper: &str, field: &str| p.settings.get(stepper).and_then(|s| s.get(field)).and_then(Value::as_f64);
    let x0 = axis("axis_minimum", 0).or_else(|| setting("stepper_x", "position_min")).unwrap_or(0.0);
    let y0 = axis("axis_minimum", 1).or_else(|| setting("stepper_y", "position_min")).unwrap_or(0.0);
    let x1 = axis("axis_maximum", 0).or_else(|| setting("stepper_x", "position_max")).unwrap_or(300.0);
    let y1 = axis("axis_maximum", 1).or_else(|| setting("stepper_y", "position_max")).unwrap_or(300.0);
    (x0.max(0.0), y0.max(0.0), x1, y1)
}

pub(crate) fn list_rows() -> scroll::Rows {
    scroll::Rows {
        area: Rect::new(content().x + MAP + 20.0 + GAP, content().y, content().w - MAP - 20.0 - GAP, content().h),
        height: ROW,
    }
}

fn color(ui: &Ui<Action>, state: PartState) -> Color {
    match state {
        PartState::Now => ui.theme.accent,
        PartState::Printing => ui.theme.good,
        PartState::LeftOut => ui.theme.bad,
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, view: &PrintView) {
    let p = &s.printer;
    let all = parts(p, &s.outlines);
    let map_card = Rect::new(content().x, content().y, MAP + 20.0, content().h);
    widgets::card(ui, map_card);
    let picked = match &view.overlay {
        Some(super::Overlay::LeaveOut(name)) => Some(name.as_str()),
        _ => None,
    };
    let toolhead = view.toolhead.map(|(at, _)| at);
    plate(ui, Rect::new(map_card.x + 10.0, map_card.y + 10.0, MAP, MAP), p, &all, picked, toolhead);
    list(ui, list_rows().area, &all, view.list_top, p.ready());
}

/// The mockup's `ObjectsMap`.
fn plate(
    ui: &mut Ui<Action>,
    m: Rect,
    p: &Printer,
    all: &[(Part, PartState)],
    picked: Option<&str>,
    toolhead: Option<(f64, f64)>,
) {
    let t = ui.theme;
    let (ink, inset, line) = (t.ink, t.inset, t.line);
    ui.push(Step::Box { r: m, radius: 12.0, fill: inset, ring: None });
    for i in 1..4 {
        let at = (MAP * i as f32 / 4.0).round();
        ui.push(Step::Box {
            r: Rect::new(m.x + at - 0.5, m.y + 8.0, 1.0, MAP - 16.0),
            radius: 0.0,
            fill: line,
            ring: None,
        });
        ui.push(Step::Box {
            r: Rect::new(m.x + 8.0, m.y + at - 0.5, MAP - 16.0, 1.0),
            radius: 0.0,
            fill: line,
            ring: None,
        });
    }
    // The bed in the square, 10 in from each edge, Y up.
    let (x0, y0, x1, y1) = bed(p);
    let span = (x1 - x0).max(y1 - y0).max(1.0);
    let scale = (MAP as f64 - 20.0) / span;
    let ox = m.x as f64 + 10.0 + ((span - (x1 - x0)) * scale) / 2.0;
    let oy = m.y as f64 + 10.0 + ((span - (y1 - y0)) * scale) / 2.0;
    let at = |(x, y): (f64, f64)| (((x - x0) * scale + ox) as f32, ((y1 - y) * scale + oy) as f32);
    let ready = p.ready();
    let touch = |ui: &mut Ui<Action>, r: Rect, part: &Part| {
        if ready {
            ui.hit(r, ask(&part.name));
        }
    };
    // The objects' centers, whose touch targets share the space between them.
    let centers: Vec<(f32, f32)> = all.iter().filter_map(|(p, _)| p.center.map(at)).collect();
    for (part, state) in all {
        let c = color(ui, *state);
        let gone = *state == PartState::LeftOut;
        let width = if picked == Some(part.name.as_str()) { 3.5 } else { 2.0 };
        if part.polygon.len() >= 3 {
            let points: Vec<(f32, f32)> = part.polygon.iter().map(|v| at(*v)).collect();
            let (mut lx, mut ly, mut hx, mut hy) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
            for (x, y) in &points {
                (lx, ly, hx, hy) = (lx.min(*x), ly.min(*y), hx.max(*x), hy.max(*y));
            }
            ui.push(Step::Polygon {
                points: Rc::from(points),
                fill: Some(c.with_alpha(if gone { 0.08 } else { 0.22 })),
                stroke: Some((c, width, gone.then_some((4.0, 4.0)))),
            });
            if !gone {
                let pad = 6.0;
                touch(ui, Rect::new(lx - pad, ly - pad, hx - lx + 2.0 * pad, hy - ly + 2.0 * pad), part);
            }
            let style = TextStyle::new(14.0, BOLD);
            let name = label(&part.name);
            let w = ui.measure(&name, &style);
            if w + 4.0 <= hx - lx && 20.0 <= hy - ly {
                let (x, y) = (((lx + hx - w) / 2.0).round(), ((ly + hy) / 2.0 + 5.0).round());
                ui.push(Step::Text { x, baseline: y, text: name, style, color: ink });
            }
        } else if let Some(center) = part.center {
            let dot = at(center);
            ui.push(Step::Circle { cx: dot.0, cy: dot.1, r: 6.0, fill: Some(c), stroke: None });
            if !gone {
                touch(ui, center_target(dot, (0.0, 0.0), &centers), part);
            }
        }
    }
    // Over the outlines' own targets, which overlap on a crowded plate.
    for (part, _) in all.iter().filter(|(p, state)| p.polygon.len() >= 3 && *state != PartState::LeftOut) {
        if let Some(center) = part.center.map(at) {
            let (mut rx, mut ry) = (0.0_f32, 0.0_f32);
            for (x, y) in part.polygon.iter().map(|v| at(*v)) {
                (rx, ry) = (rx.max((x - center.0).abs()), ry.max((y - center.1).abs()));
            }
            touch(ui, center_target(center, (rx, ry), &centers), part);
        }
    }
    // The toolhead: a ring and dot with crosshairs, on whole pixels, where the app last read it (once a second).
    let pos = p.get("toolhead", "position");
    let reported = pos.get(0).and_then(Value::as_f64).zip(pos.get(1).and_then(Value::as_f64));
    if let Some((x, y)) = toolhead.or(reported) {
        let (tx, ty) = at((x, y));
        let (tx, ty) = (tx.clamp(m.x + 8.0, m.right() - 8.0).round(), ty.clamp(m.y + 8.0, m.bottom() - 8.0).round());
        let hair = ink.with_alpha(0.35);
        let v = Rect::new(tx - 0.5, m.y + 8.0, 1.0, MAP - 16.0);
        let h = Rect::new(m.x + 8.0, ty - 0.5, MAP - 16.0, 1.0);
        ui.push(Step::Box { r: v, radius: 0.0, fill: hair, ring: None });
        ui.push(Step::Box { r: h, radius: 0.0, fill: hair, ring: None });
        ui.push(Step::Circle { cx: tx, cy: ty, r: 9.0, fill: None, stroke: Some((ink, 2.5, None)) });
        ui.push(Step::Circle { cx: tx, cy: ty, r: 3.5, fill: Some(ink), stroke: None });
    }
}

/// The touch target around an object's center: `reach` each way, how far its outline goes, or 20 px if that's more, and
/// no farther than halfway to each other object's center along the axis they are farther apart on, so a tap on an
/// object's middle never goes to a neighbour drawn after it.
fn center_target((x, y): (f32, f32), reach: (f32, f32), centers: &[(f32, f32)]) -> Rect {
    let (rx, ry) = (reach.0.max(20.0), reach.1.max(20.0));
    let (mut left, mut top, mut right, mut bottom) = (x - rx, y - ry, x + rx, y + ry);
    for (ox, oy) in centers {
        let (dx, dy) = (ox - x, oy - y);
        let (mx, my) = (x + dx / 2.0, y + dy / 2.0);
        if dx.abs() >= dy.abs() {
            if dx > 0.0 {
                right = right.min(mx);
            } else if dx < 0.0 {
                left = left.max(mx);
            }
        } else if dy > 0.0 {
            bottom = bottom.min(my);
        } else {
            top = top.max(my);
        }
    }
    Rect::new(left, top, right - left, bottom - top)
}

fn ask(name: &str) -> Action {
    Action::Print(PrintAction::Ask(name.to_string()))
}

/// The list: a 70 tall row per object from `top`, as many as fit.
fn list(ui: &mut Ui<Action>, r: Rect, all: &[(Part, PartState)], top: usize, ready: bool) {
    widgets::card(ui, r);
    let t = ui.theme;
    let (ink, ink_3, line) = (t.ink, t.ink_3, t.line);
    let shown = list_rows().shown();
    let top = top.min(list_rows().last_top(all.len()));
    for (i, (part, state)) in all.iter().skip(top).take(shown).enumerate() {
        let row = Rect::new(r.x, r.y + i as f32 * ROW, r.w, ROW);
        if i > 0 {
            ui.push(Step::Box { r: Rect::new(row.x, row.y, row.w, 1.0), radius: 0.0, fill: line, ring: None });
        }
        let inner = row.inset_xy(12.0, 0.0);
        let mid = row.center_y();
        let c = color(ui, *state);
        ui.push(Step::Box { r: Rect::new(inner.x, mid - 7.0, 14.0, 14.0), radius: 4.0, fill: c, ring: None });
        let gone = *state == PartState::LeftOut;
        let mut right = inner.right();
        if !gone {
            let style = TextStyle::new(16.0, CONTROL);
            let w = ui.measure(ui.tr("Leave out"), &style) + 24.0;
            let b = Rect::new(inner.right() - w, mid - 25.0, w, 50.0);
            widgets::button(ui, b, ButtonKind::Danger, Label::new(ui.tr("Leave out"), 16.0), ask(&part.name), ready);
            right = b.x - 10.0;
        }
        let x = inner.x + 14.0 + 10.0;
        let (name_h, sub_h) = (17.0 * 1.25, 14.0 * 1.25);
        let y = mid - (name_h + sub_h) / 2.0;
        let style = TextStyle::new(17.0, BOLD);
        let drawn =
            widgets::text_fit(ui, x, y, name_h, &label(&part.name), style, if gone { ink_3 } else { ink }, right - x);
        if gone {
            let strike = baseline(y, name_h, style.size) - style.size * 0.3;
            ui.push(Step::Box {
                r: Rect::new(x, strike.round() - 0.5, drawn, 1.5),
                radius: 0.0,
                fill: ink_3,
                ring: None,
            });
        }
        let sub = match state {
            PartState::Now => "Printing now",
            PartState::Printing => "Printing",
            PartState::LeftOut => "Left out",
        };
        widgets::text_fit(ui, x, y + name_h, sub_h, ui.tr(sub), TextStyle::new(14.0, 400), ink_3, right - x);
    }
}

/// The one-line question over the screen.
pub fn ask_dialog(ui: &mut Ui<Action>, screen: Rect, name: &str) {
    widgets::confirm(
        ui,
        screen,
        &match ui.locale() {
            crate::data::i18n::Language::Hungarian => format!("Kihagyod a nyomtatásból? {}", label(name)),
            crate::data::i18n::Language::English => format!("Leave {} out of the print?", label(name)),
            crate::data::i18n::Language::French => format!("Exclure {} de l’impression ?", label(name)),
            crate::data::i18n::Language::Russian => format!("Исключить {} из печати?", label(name)),
            crate::data::i18n::Language::Chinese => format!("将 {} 排除在打印之外吗？", label(name)),
            crate::data::i18n::Language::Japanese => format!("{} を印刷から除外しますか？", label(name)),
        },
        Label::new(ui.tr("Keep it"), 17.0),
        (Label::new(ui.tr("Leave out"), 17.0).icon(Icon::X, 20.0), ButtonKind::Danger),
        Action::Print(PrintAction::Close),
        Action::Print(PrintAction::LeaveOut(name.to_string())),
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn objects_and_their_states() {
        let mut p = Printer::default();
        p.merge(&json!({"exclude_object": {
            "objects": [
                {"name": "stand", "center": [195, 195], "polygon": [[150, 150], [240, 150], [240, 240], [150, 240]]},
                {"name": "clip_1", "polygon": [[80, 260], [130, 260], [130, 310]]},
                {"name": "clip_3", "center": [285, 105]}
            ],
            "excluded_objects": ["clip_3"],
            "current_object": "stand"
        }}));
        let all = parts(&p, &Value::Null);
        assert_eq!(
            all.iter().map(|(o, st)| (o.name.as_str(), *st)).collect::<Vec<_>>(),
            vec![("stand", PartState::Now), ("clip_1", PartState::Printing), ("clip_3", PartState::LeftOut)]
        );
        assert_eq!(count(&p), (3, 1));
        assert_eq!(label("clip_1"), "clip 1");
        assert_eq!(count(&Printer::default()), (0, 0));
        assert!(any(&p) && !any(&Printer::default()));
    }

    #[test]
    fn queried_outlines_go_to_the_same_object_in_the_same_place() {
        let square = json!([[0, 0], [10, 0], [10, 10]]);
        let mut p = Printer::default();
        p.merge(&json!({"exclude_object": {"objects": [
            {"name": "a", "center": [1, 2]}, {"name": "b", "center": [3, 4]}, {"name": "c", "center": [5, 6]}
        ]}}));
        // Of the print before: a stood somewhere else, and c isn't at the same place in the list.
        let outlines = json!([
            {"name": "a", "center": [9, 9], "polygon": square},
            {"name": "c", "center": [5, 6], "polygon": square}
        ]);
        let corners = |outlines: &Value| parts(&p, outlines).iter().map(|(o, _)| o.polygon.len()).collect::<Vec<_>>();
        assert_eq!(corners(&outlines), vec![0, 0, 3]);
        assert_eq!(corners(&Value::Null), vec![0, 0, 0]);
        assert!(outline_missing(p.get("exclude_object", "objects")));
        assert!(!outline_missing(&json!([{"name": "a", "polygon": []}])) && !outline_missing(&Value::Null));
    }

    #[test]
    fn the_count_is_the_parts() {
        let mut p = Printer::default();
        p.merge(&json!({"exclude_object": {
            "objects": [{"name": "a"}, {"center": [1, 2]}, {"name": "b"}, {"name": "c"}],
            "excluded_objects": ["b", "gone", "c"],
        }}));
        let all = parts(&p, &Value::Null);
        let out = all.iter().filter(|(_, st)| *st == PartState::LeftOut).count();
        assert_eq!(count(&p), (all.len(), out));
        assert_eq!(count(&p), (3, 2));
    }
}
