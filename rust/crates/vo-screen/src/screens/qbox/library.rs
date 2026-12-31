//! A spool in the printer's own spool library: its count, its starting weight and what's left, and Delete, with New spool
//! and Choose a spool for a slot's. The list of spools, its search, and the keypad are the spool page's
//! ([`super::spool`]). VO UI's spool page (`components/spoolman/`) does the same.

use super::parts::{pill, pill_width};
use super::spool::{self, grams_ink, SpoolAct, SpoolPage};
use crate::data::hotends;
use crate::data::measured;
use crate::data::qbox::slot_label;
use crate::data::spool_library::{count, used};
use crate::data::spoolman::Spool;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::screens::measure_charts::{facts, pills};
use crate::screens::{filament_measure, settings, Action};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, REGULAR, SEMIBOLD};

/// What the spool page keeps for the printer's own library.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Own {
    /// The spools to choose the slot's from show, over its spool.
    pub choosing: bool,
    /// The spool Delete asks about.
    pub delete: Option<u64>,
    /// The filament whose measurements Clear asks about.
    pub clear: Option<String>,
    /// The keypad's weight is on its way. It stays open until the library has it.
    pub saving: bool,
}

pub const GAP: f32 = 12.0;
pub const HEAD_H: f32 = 104.0;
const ROW_H: f32 = 68.0;
const SHORT_ROW_H: f32 = 60.0;
const BUTTON_H: f32 = 56.0;

/// The page's spool, None when nothing has been counted for its slot, or why it can't be shown.
fn spool_of<'a>(s: &'a State, p: &SpoolPage) -> Result<Option<&'a Spool>, Option<&'a str>> {
    if !s.connected || !s.library.up || (p.slot.is_some() && s.slots().is_none()) {
        return Err(Some(""));
    }
    let Some(id) = p.current(s).filter(|id| !s.library.gone.contains(id)) else { return Ok(None) };
    match (spool::known(s, id), &s.library.error) {
        (Some(spool), _) => Ok(Some(spool)),
        (None, Some(error)) => Err(Some(error)),
        (None, None) => Err(None),
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, p: &SpoolPage) {
    let spool = match spool_of(s, p) {
        Ok(spool) => spool,
        Err(why) => return unavailable(ui, s, why),
    };
    let waiting = s.library.waiting.is_some();
    let (head, rest) = content().split_top(HEAD_H, GAP);
    header(ui, s, p, head, spool);
    let clear = filament(s, p, spool).0.filter(|id| filament_measure::removal(s, id).is_some());
    // The third row leaves the buttons their room on the Q2's shorter screen.
    let row_h = if clear.is_some() { SHORT_ROW_H } else { ROW_H };
    let n = if spool.is_some() { 2 } else { 0 } + usize::from(clear.is_some());
    if n > 0 {
        widgets::card(ui, rest.split_top(n as f32 * row_h, 0.0).0);
    }
    let mut rows = (0..n).map(|i| Rect::new(rest.x, rest.y + i as f32 * row_h, rest.w, row_h));
    if let (Some(sp), Some(first), Some(second)) = (spool, spool.and(rows.next()), spool.and(rows.next())) {
        weight(ui, s, first, "Starting weight", sp.initial_weight, SpoolAct::WeighStart(sp.id));
        weight(ui, s, second, "Left", sp.remaining_weight, SpoolAct::Weigh(sp.id));
    }
    if let (Some(id), Some(r)) = (clear, rows.next()) {
        let name = match (measured::advance(&s.printer, &id).is_some(), measured::max_flow(&s.printer, &id).is_some()) {
            (true, true) => "PA curve and max flow",
            (true, false) => "PA curve",
            _ => "Max flow",
        };
        let hotend = hotends::fitted(&s.printer, s.language()).map(|h| h.label(s.language()));
        let inner = settings::row(ui, r, name, hotend.as_deref(), n == 1);
        let label = Label::new(ui.tr("Clear"), 17.0);
        let w = label.width(ui).max(96.0);
        let button = Rect::new(inner.right() - w, inner.center_y() - 22.0, w, 44.0);
        widgets::button(ui, button, ButtonKind::Plain, label, SpoolAct::Clear(id).into(), true);
    }
    let mut buttons = Vec::new();
    // Both go through Klipper.
    if p.slot.is_some() && s.printer.ready() {
        buttons.push(("New spool", Icon::Plus, ButtonKind::Plain, SpoolAct::New));
        buttons.push(("Choose a spool", Icon::Disc3, ButtonKind::Plain, SpoolAct::ChooseAnother));
    }
    if let Some(sp) = spool {
        buttons.push(("Delete", Icon::Trash, ButtonKind::Danger, SpoolAct::Delete(sp.id)));
    }
    let mut row = rest.split_bottom(BUTTON_H, 0.0).1;
    // Delete alone keeps the place and size it has beside the others.
    if buttons.len() == 1 {
        row = row.split_right((row.w - 2.0 * GAP) / 3.0, 0.0).1;
    }
    let n = buttons.len() as f32;
    let w = (row.w - (n - 1.0) * GAP) / n;
    for (i, (name, icon, kind, act)) in buttons.into_iter().enumerate() {
        let r = Rect::new(row.x + i as f32 * (w + GAP), row.y, w, row.h);
        widgets::button(ui, r, kind, Label::new(ui.tr(name), 17.0).icon(icon, 19.0), act.into(), !waiting);
    }
}

/// The page's filament, by its ID in the filament library and its name: the spool's, or the slot's while nothing is
/// counted.
fn filament(s: &State, p: &SpoolPage, spool: Option<&Spool>) -> (Option<String>, Option<String>) {
    if let Some(sp) = spool {
        return (sp.filament_id.clone(), Some(sp.name.clone()));
    }
    let b = crate::data::box_model::derive(s);
    let Some(slot) = p.slot.and_then(|slot| b.slot(slot)) else { return (None, None) };
    (slot.filament_id.clone(), crate::data::box_model::filament_name(slot, s.language()))
}

/// The spool, or the slot's filament while nothing is counted, with the count at the right.
pub fn header(ui: &mut Ui<Action>, s: &State, p: &SpoolPage, r: Rect, spool: Option<&Spool>) {
    let t = ui.theme;
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let icon = Rect::new(inner.x, inner.y, inner.h, inner.h);
    let b = crate::data::box_model::derive(s);
    let slot = p.slot.and_then(|slot| b.slot(slot));
    let x = icon.right() + 16.0;
    // Nothing counted yet is a full spool with nothing used.
    let uncounted = slot.filter(|sl| sl.present).map(|sl| Spool { color: sl.color, ..Spool::default() });
    let counted = spool.or(uncounted.as_ref());
    spool::spool_icon(ui, icon.center_x(), icon.center_y(), icon.h, counted);
    let (name, sub) = match spool {
        Some(sp) => {
            let mut parts = vec![s.spool_number(sp)];
            parts.extend(sp.material.clone());
            parts.extend(sp.comment.clone());
            (sp.name.clone(), parts.join(" · "))
        }
        None => {
            let name = slot.and_then(|sl| crate::data::box_model::filament_name(sl, ui.locale()));
            (name.unwrap_or_else(|| ui.tr("Unknown filament").into()), String::new())
        }
    };
    let mut right = inner.right();
    if s.library.waiting.as_ref().is_some_and(|w| Some(w.slot) == p.slot) {
        let size = 24.0;
        let y = inner.center_y() - size / 2.0;
        ui.push(Step::Icon { icon: Icon::LoaderCircle, x: right - size, y, size, color: t.accent_ink });
        right -= size + 16.0;
    } else if let Some(sp) = counted {
        // With a weight, what's used goes under what's left.
        let (style, small) = (TextStyle::new(22.0, BOLD), TextStyle::new(15.0, REGULAR));
        let below = if sp.remaining_weight.is_some() { lh(15.0) } else { 0.0 };
        let y = inner.center_y() - (lh(22.0) + below) / 2.0;
        let mut left =
            widgets::text_right(ui, right, y, lh(22.0), &count(sp, s.language()), style, grams_ink(ui, sp, t.ink));
        if below > 0.0 {
            let text = used(sp, s.language());
            left = left.min(widgets::text_right(ui, right, y + lh(22.0), lh(15.0), &text, small, t.ink_2));
        }
        right = left - 16.0;
    }
    // The slot's own page has the slot in its title.
    let at = spool.filter(|_| p.slot.is_none()).and_then(|sp| s.slots()?.of(sp.id)).map(slot_label);
    let chip = at.as_ref().map_or(0.0, |at| pill_width(ui, at, 13.0) + 10.0);
    let below = if sub.is_empty() { 0.0 } else { lh(15.0) };
    let id = spool.map_or_else(|| slot?.filament_id.as_deref(), |sp| sp.filament_id.as_deref());
    let measured = facts(ui, s, id, true);
    let pills_h = if measured.is_empty() { 0.0 } else { 6.0 + 23.0 };
    let y = inner.center_y() - (lh(20.0) + below + pills_h) / 2.0;
    let w = widgets::text_fit(ui, x, y, lh(20.0), &name, TextStyle::new(20.0, BOLD), t.ink, right - x - chip);
    if let Some(at) = &at {
        pill(ui, x + w + 10.0, y + (lh(20.0) - lh(14.0) - 8.0) / 2.0, at, 13.0, t.inset, t.ink);
    }
    widgets::text_fit(ui, x, y + lh(20.0), lh(15.0), &sub, TextStyle::new(15.0, REGULAR), t.ink_2, right - x);
    pills(ui, (x, y + lh(20.0) + below + 6.0), right - x, &measured);
}

fn weight(ui: &mut Ui<Action>, s: &State, r: Rect, name: &'static str, grams: Option<f64>, act: SpoolAct) {
    let inner = settings::row(ui, r, name, None, name == "Starting weight");
    let value = grams.map_or_else(|| ui.tr("Not set").to_string(), |g| spool::grams(g, s.language()));
    ui.hit(r, act.clone().into());
    settings::open_button(ui, inner.right(), inner.center_y(), &value, act.into(), true);
}

/// The spool is still being read (`why` is None), or the library can't be reached or read.
fn unavailable(ui: &mut Ui<Action>, s: &State, why: Option<&str>) {
    let v = content();
    let title = if why.is_none() { "Loading…" } else { "The spool library isn't available." };
    let detail_style = TextStyle::new(15.0, REGULAR);
    let detail = widgets::wrap(ui, why.unwrap_or(""), &detail_style, v.w - 80.0, 3);
    let retry = why.is_some() && s.connected && s.library.up;
    let below = detail.len() as f32 * lh(15.0) + if retry { 16.0 + BUTTON_H } else { 0.0 };
    let line = Rect::new(v.x, v.center_y() - (lh(21.0) + below) / 2.0, v.w, lh(21.0));
    widgets::centered_label(ui, line, &Label::new(ui.tr(title), 21.0), SEMIBOLD, 0.0, ui.theme.ink);
    let mut y = line.bottom();
    for text in &detail {
        let w = ui.measure(text, &detail_style);
        widgets::text(ui, v.center_x() - w / 2.0, y, lh(15.0), text, detail_style, ui.theme.ink_2);
        y += lh(15.0);
    }
    if retry {
        let r = Rect::new(v.center_x() - 104.0, y + 16.0, 208.0, BUTTON_H);
        let label = Label::new(ui.tr("Try again"), 17.0).icon(Icon::RefreshCw, 18.0);
        widgets::button(ui, r, ButtonKind::Plain, label, SpoolAct::Refresh.into(), true);
    }
}

/// Clear's question. The measurements are the filament's, so every spool of it loses them.
pub fn ask_clear(ui: &mut Ui<Action>, s: &State, p: &SpoolPage) {
    let name = filament(s, p, spool_of(s, p).ok().flatten()).1.unwrap_or_default();
    let question = ui.tr("Clear the measurements?");
    let body = ui.tr("Prints with {name} on {hotend} go by the print file until you measure it again.");
    let hotend = hotends::fitted(&s.printer, s.language()).map_or(String::new(), |h| h.label(s.language()));
    let body = body.replace("{hotend}", &hotend).replace("{name}", &name);
    let (keep, act) = (Label::new(ui.tr("Cancel"), 17.0), Label::new(ui.tr("Clear"), 17.0));
    let (on_keep, on_act) = (SpoolAct::ClearAnswer(false).into(), SpoolAct::ClearAnswer(true).into());
    let screen = crate::screens::frame::screen();
    widgets::confirm_body(ui, screen, question, &body, keep, (act, ButtonKind::Danger), on_keep, on_act);
}

/// Delete's question, with the spool's name under it.
pub fn ask_delete(ui: &mut Ui<Action>, s: &State, id: u64) {
    use crate::data::i18n::Language;
    let spool = spool::known(s, id);
    let shared = spool.filter(|sp| sp.started_on.is_some()).map(|sp| s.spool_number(sp));
    let number = shared.clone().unwrap_or_else(|| format!("#{id}"));
    let question = match s.language() {
        Language::English => format!("Delete spool {number}?"),
        Language::French if shared.is_some() => format!("Supprimer la bobine {number} ?"),
        Language::French => format!("Supprimer la bobine n° {id} ?"),
        Language::Hungarian => format!("Törlöd a(z) {number} tekercset?"),
        Language::Russian => format!("Удалить катушку {number}?"),
        Language::Chinese => format!("删除料盘 {number}？"),
        Language::Japanese => format!("スプール {number} を削除しますか？"),
    };
    let (keep, act) = (Label::new(ui.tr("Cancel"), 17.0), Label::new(ui.tr("Delete"), 17.0));
    let screen = crate::screens::frame::screen();
    let act = (act, ButtonKind::Danger);
    let (on_keep, on_act) = (SpoolAct::DeleteAnswer(false).into(), SpoolAct::DeleteAnswer(true).into());
    let name = spool.map_or("", |sp| sp.name.as_str());
    widgets::confirm_body(ui, screen, &question, name, keep, act, on_keep, on_act);
}
