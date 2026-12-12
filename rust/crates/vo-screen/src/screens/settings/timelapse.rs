//! Settings → Printer's Timelapse page: moonraker-timelapse's settings as VO UI's Settings → Timelapse shows them, its
//! three cards as tabs in the top bar (Capture, Parking, Render), each setting a row with VO UI's control at touch
//! size: a switch, − and + for a number, the mode's two choices, or a list for the camera and the park position. A
//! tab with more rows than fit scrolls a row at a time when dragged. Each change is saved at once with
//! `machine.timelapse.post_settings`, as VO UI saves it, and a setting the printer's `moonraker.conf` sets is shown
//! but locked.

use super::{open_button, row, stepper, Act, Choose, TimelapsePage};
use crate::data::state::State;
use crate::data::timelapse::{self, Group, Kind, Row, MODES, PARK_POSITIONS};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::picker::{self, Choice};
use crate::ui::segments::{self, Segment};
use crate::ui::step::Step;
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

/// A row's height.
pub const ROW: f32 = 56.0;

const GROUPS: [(Group, &str); 3] =
    [(Group::Capture, "Capture"), (Group::Parking, "Parking"), (Group::Render, "Render")];

const LOCKED: &str = "Managed by your Moonraker configuration";

/// The rows' card, where dragging scrolls it.
pub fn list_rect() -> Rect {
    CONTENT
}

/// The rows that fit.
pub fn rows_shown() -> usize {
    (list_rect().h / ROW).floor() as usize
}

/// The first row that can be shown at the top, for a tab of `count` rows.
pub fn last_top(count: usize) -> usize {
    count.saturating_sub(rows_shown())
}

/// The top bar on the page: back, its name, and the tabs.
pub fn title(ui: &mut Ui<Action>, r: Rect, page: &TimelapsePage) {
    let ink = ui.theme.ink;
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    let label = Label::new("", 15.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, Action::Settings(Act::Back), true);
    let x = back.right() + 8.0;
    widgets::text(ui, x, r.center_y() - lh(18.0) / 2.0, lh(18.0), ui.tr("Timelapse"), TextStyle::new(18.0, BOLD), ink);
    let tabs: Vec<Segment<Action>> = GROUPS
        .iter()
        .map(|(group, name)| Segment {
            label: Label::new(ui.tr(name), 15.0),
            on: page.group == *group,
            action: Action::Settings(Act::TimelapseGroup(*group)),
            enabled: true,
        })
        .collect();
    let w = segments::width(ui, &tabs, 16.0);
    segments::segments(ui, r.right() - w, r.center_y() - 22.0, 38.0, 16.0, tabs);
}

pub fn draw(ui: &mut Ui<Action>, s: &State, page: &TimelapsePage) {
    let tl = &s.timelapse;
    let c = list_rect();
    if tl.settings.is_none() {
        let card = Rect::new(c.x, c.y, c.w, ROW);
        widgets::card(ui, card);
        let text = if tl.failed {
            ui.tr("The timelapse settings couldn't be read.")
        } else {
            ui.tr("Reading the timelapse settings…")
        };
        let ink_2 = ui.theme.ink_2;
        widgets::text(
            ui,
            card.x + 16.0,
            card.center_y() - lh(16.0) / 2.0,
            lh(16.0),
            text,
            TextStyle::new(16.0, 400),
            ink_2,
        );
        return;
    }
    let rows = tl.rows(page.group);
    let shown = rows_shown();
    let top = page.top.min(last_top(rows.len()));
    let count = rows.len().saturating_sub(top).min(shown);
    let card = Rect::new(c.x, c.y, c.w, count as f32 * ROW);
    widgets::card(ui, card);
    let scrolls = rows.len() > shown;
    // Room at the right for the scroll bar when the tab scrolls.
    let w = if scrolls { c.w - 12.0 } else { c.w };
    for (i, r) in rows.iter().skip(top).take(shown).enumerate() {
        let at = Rect::new(c.x, c.y + i as f32 * ROW, w, ROW);
        setting(ui, s, r, at, i == 0);
    }
    if scrolls {
        let t = ui.theme;
        let track = Rect::new(c.right() - 10.0, card.y + 8.0, 4.0, card.h - 16.0);
        ui.push(Step::Box { r: track, radius: 2.0, fill: t.inset, ring: None });
        let h = track.h * shown as f32 / rows.len() as f32;
        let y = track.y + (track.h - h) * top as f32 / last_top(rows.len()).max(1) as f32;
        ui.push(Step::Box { r: Rect::new(track.x, y, track.w, h), radius: 2.0, fill: t.ink_3, ring: None });
    }
}

/// One setting's row.
fn setting(ui: &mut Ui<Action>, s: &State, r: &'static Row, at: Rect, first: bool) {
    let tl = &s.timelapse;
    let locked = tl.locked(r.key);
    let enabled = s.connected && !locked;
    let inner = row(ui, at, r.title, locked.then_some(ui.tr(LOCKED)), first);
    let (right, cy) = (inner.right(), inner.center_y());
    match r.kind {
        Kind::Switch => {
            let on = tl.on(r.key);
            let (x, y) = (right - toggle::WIDTH, cy - toggle::HEIGHT / 2.0);
            toggle::toggle(ui, x, y, on, at, Action::Settings(Act::TimelapseSwitch(r.key, !on)), enabled);
        }
        Kind::Number { .. } => {
            let value = tl.number(r.key);
            let act = |up| {
                timelapse::step(r.kind, value, up)
                    .filter(|_| enabled)
                    .map(|_| Action::Settings(Act::TimelapseStep(r.key, up)))
            };
            stepper(ui, right, cy, &timelapse::shown(r.kind, value, s.language()), act(false), act(true));
        }
        Kind::Mode => {
            let mode = tl.text(r.key);
            let style = TextStyle::new(16.0, CONTROL);
            let widths: Vec<f32> = MODES.iter().map(|(_, name)| 32.0 + ui.measure(ui.tr(name), &style)).collect();
            let mut x = right - widths.iter().sum::<f32>() - 6.0;
            for ((id, name), w) in MODES.iter().zip(&widths) {
                let kind = if mode == *id { ButtonKind::On } else { ButtonKind::Plain };
                let b = Rect::new(x, cy - 22.0, *w, 44.0);
                let act = Action::Settings(Act::TimelapseChoice(r.key, id.to_string()));
                widgets::button(ui, b, kind, Label::new(ui.tr(name), 16.0), act, enabled);
                x += w + 6.0;
            }
        }
        Kind::Camera => {
            let act = Action::Settings(Act::Choose(Some(Choose::Camera)));
            let name = if tl.text(r.key).is_empty() { ui.tr("Default camera").to_string() } else { tl.camera_name() };
            open_button(ui, right, cy, &name, act, enabled);
        }
        Kind::ParkPosition => {
            let pos = tl.text(r.key);
            let act = Action::Settings(Act::Choose(Some(Choose::ParkPosition)));
            if let Some((_, name)) = PARK_POSITIONS.iter().find(|(id, _)| *id == pos) {
                open_button(ui, right, cy, ui.tr(name), act, enabled);
            } else {
                open_button(ui, right, cy, &pos, act, enabled);
            }
        }
    }
}

/// The camera's or the park position's list, over the page.
pub fn choices(ui: &mut Ui<Action>, s: &State, choose: Option<Choose>) {
    let tl = &s.timelapse;
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    let close = Action::Settings(Act::Choose(None));
    match choose {
        Some(Choose::Camera) => {
            let saved = tl.text("camera");
            let mut list: Vec<Choice<Action>> = Vec::new();
            // VO UI lists the saved camera first when no webcam has it, and every enabled webcam.
            let missing = !tl.cameras.iter().any(|c| c.id == saved);
            let name = if saved.is_empty() { ui.tr("Default camera").to_string() } else { tl.camera_name() };
            if missing {
                let act = Action::Settings(Act::TimelapseChoice("camera", saved.clone()));
                list.push(Choice { label: &name, action: act, chosen: true });
            }
            for c in tl.cameras.iter().filter(|c| c.enabled) {
                let act = Action::Settings(Act::TimelapseChoice("camera", c.id.clone()));
                list.push(Choice { label: &c.name, action: act, chosen: c.id == saved });
            }
            picker::picker(ui, screen, ui.tr("Camera"), &list, close);
        }
        Some(Choose::ParkPosition) => {
            let pos = tl.text("parkpos");
            let list: Vec<Choice<Action>> = PARK_POSITIONS
                .iter()
                .map(|(id, name)| Choice {
                    label: ui.tr(name),
                    action: Action::Settings(Act::TimelapseChoice("parkpos", id.to_string())),
                    chosen: *id == pos,
                })
                .collect();
            picker::picker(ui, screen, ui.tr("Park Position"), &list, close);
        }
        _ => {}
    }
}
