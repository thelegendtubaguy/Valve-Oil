//! Settings → Printer's Timelapse page: moonraker-timelapse's settings as VO UI's Settings → Timelapse shows them, its
//! cards as tabs in the top bar (Capture, Parking while Park Head is on, and Render), each setting a row with VO UI's control at touch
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
use crate::screens::frame::content;
use crate::screens::{scroll, Action};
use crate::ui::frame::Ui;
use crate::ui::picker::{self, Choice};
use crate::ui::segments::{self, Segment};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL};

/// A row's height.
pub const ROW: f32 = 56.0;

const GROUPS: [(Group, &str); 3] =
    [(Group::Capture, "Capture"), (Group::Parking, "Parking"), (Group::Render, "Render")];

const LOCKED: &str = "Managed by your Moonraker configuration";

pub(crate) fn list() -> scroll::Rows {
    scroll::Rows { area: content(), height: ROW }
}

/// The top bar on the page: back, its name, and the tabs.
pub fn title(ui: &mut Ui<Action>, s: &State, r: Rect, page: &TimelapsePage) {
    let ink = ui.theme.ink;
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    let label = Label::new("", 16.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, Action::Settings(Act::Back), true);
    let x = back.right() + 8.0;
    widgets::text(ui, x, r.center_y() - lh(19.0) / 2.0, lh(19.0), ui.tr("Timelapse"), TextStyle::new(19.0, BOLD), ink);
    let (shown, on) = (s.timelapse.groups(), s.timelapse.group(page.group));
    let tabs: Vec<Segment<Action>> = GROUPS
        .iter()
        .filter(|(group, _)| shown.contains(group))
        .map(|(group, name)| Segment {
            label: Label::new(ui.tr(name), 16.0),
            on: on == *group,
            action: Action::Settings(Act::TimelapseGroup(*group)),
            enabled: true,
        })
        .collect();
    let w = segments::width(ui, &tabs, 16.0);
    segments::segments(ui, r.right() - w, r.center_y() - 22.0, 38.0, 16.0, tabs);
}

pub fn draw(ui: &mut Ui<Action>, s: &State, page: &TimelapsePage) {
    let tl = &s.timelapse;
    let c = list().area;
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
            card.center_y() - lh(17.0) / 2.0,
            lh(17.0),
            text,
            TextStyle::new(17.0, 400),
            ink_2,
        );
        return;
    }
    let rows = tl.rows(tl.group(page.group));
    let shown = list().shown();
    let top = page.top.min(list().last_top(rows.len()));
    let count = rows.len().saturating_sub(top).min(shown);
    let card = Rect::new(c.x, c.y, c.w, count as f32 * ROW);
    widgets::card(ui, card);
    for (i, r) in rows.iter().skip(top).take(shown).enumerate() {
        let at = Rect::new(c.x, c.y + i as f32 * ROW, c.w, ROW);
        setting(ui, s, r, at, i == 0);
    }
    if top + shown < rows.len() {
        widgets::fade_bottom(ui, card, card.bottom());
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
            let style = TextStyle::new(17.0, CONTROL);
            let widths: Vec<f32> = MODES.iter().map(|(_, name)| 32.0 + ui.measure(ui.tr(name), &style)).collect();
            let mut x = right - widths.iter().sum::<f32>() - 6.0;
            for ((id, name), w) in MODES.iter().zip(&widths) {
                let kind = if mode == *id { ButtonKind::On } else { ButtonKind::Plain };
                let b = Rect::new(x, cy - 22.0, *w, 44.0);
                let act = Action::Settings(Act::TimelapseChoice(r.key, id.to_string()));
                widgets::button(ui, b, kind, Label::new(ui.tr(name), 17.0), act, enabled);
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
    let screen = crate::screens::frame::screen();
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
