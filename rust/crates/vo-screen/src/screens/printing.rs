//! Printing (mockup `printing`, approved 2026-12-06, with Objects from `print-objects` B, chosen 2026-12-16): the print's
//! title with Objects beside it when the file defines objects; the slicer's picture filling up as the print rises beside
//! the percentage, layer, and time left; tiles for speed, flow, filament used, and fans; Pause, Tune, and Cancel; and a
//! column with each heater's reading, power, and last ten minutes. Touching a heater opens the chart of all of them.
//! While the print is paused on its own, a card in place of the tiles says why and what to do. Another shows while the
//! print measures a new filament.

use super::frame::content;
use super::print_flow::{objects, PrintAction, PrintView};
use super::{filament_measure, plate, Action};
use crate::data::box_model;
use crate::data::format;
use crate::data::job::{FileMeta, Job, JobState};
use crate::data::measured;
use crate::data::print_queue;
use crate::data::printer::{trend, Heater, Trend};
use crate::data::qbox::{self, EXTERNAL_SLOT};
use crate::data::queue_text;
use crate::data::state::State;
use crate::data::thumbs;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::{baseline, TextStyle};
use crate::ui::frame::Ui;
use crate::ui::step::Step;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};
use serde_json::Value;

pub(super) const GAP: f32 = 12.0;
/// The temperatures' column.
pub(super) const COLUMN: f32 = 232.0;
const THUMB: f32 = 144.0;
/// The live tiles' height: 8 padding, the label's line, the value's 25, the line under it, 8.
const TILES: f32 = 78.0;
/// The print's title and the line under it.
const TITLE: f32 = 21.0;
const SUB: f32 = 15.0;
/// The title block's height, a line of each.
pub(super) const TITLE_H: f32 = TITLE * 1.5 + SUB * 1.5;
/// The live tiles' label, a size up from the section label.
const TILE_LABEL: TextStyle = TextStyle::new(12.5, BOLD).tracking(0.07);
/// The tiles' label at VO UI's size, for a translation too long for the tile at the VO screen's.
fn small_label() -> TextStyle {
    TextStyle { size: widgets::vo_ui_size(TILE_LABEL.size), ..TILE_LABEL }
}
/// The text in the live tiles under the value, the layer and time left, and the buttons.
const SMALL: f32 = 14.0;
const LINE: f32 = 18.0;
const BUTTON: f32 = 17.0;
/// Filament diameter when Klipper's configuration doesn't say.
const FILAMENT_DIAMETER: f64 = 1.75;

pub fn draw(ui: &mut Ui<Action>, s: &State, job: &Job, view: &PrintView) {
    let (card, column) = content().split_right(COLUMN, GAP);
    print_card(ui, card, s, job, view);
    heater_column(ui, column, s);
}

/// That the running print's spool may not last, in VO UI's words, and in fewer for where those don't fit.
fn short_spool(s: &State) -> Option<[String; 2]> {
    let queue = print_queue::queue(&s.printer).unwrap_or_default();
    let needs = print_queue::queue_needs(s, &queue, |file| s.queue_meta(file), None).running?;
    let short = needs.short.first()?;
    let slot = qbox::slot_label(short.slot);
    let brief = queue_text::text(s.language(), "short.row", &[("slot", &slot)]);
    Some([print_queue::short_text(short, 1, s.language()), brief])
}

/// Whether the line under the title fits `width` at the size [`widgets::text_fit`] goes down to.
fn sub_fits(ui: &Ui<Action>, text: &str, width: f32) -> bool {
    ui.measure(text, &TextStyle::new(widgets::vo_ui_size(SUB), SEMIBOLD)) <= width
}

/// The mockups' `PrintTitle` at the top of `inner`, [`TITLE_H`] tall: the file, what it prints with, or that its spool may
/// not last, and the feeding spool
/// (`right` keeps that much room at the right for something else instead of the spool).
pub fn title(ui: &mut Ui<Action>, inner: Rect, s: &State, job: &Job, right: Option<f32>) {
    title_beside(ui, inner, s, job, right, 0.0);
}

/// [`title`], keeping `beside` wide left of the spool for something else. Gives where that ends on the right.
fn title_beside(ui: &mut Ui<Action>, inner: Rect, s: &State, job: &Job, right: Option<f32>, beside: f32) -> f32 {
    let t = ui.theme;
    let (ink, ink_2, warn) = (t.ink, t.ink_2, t.warn);
    let meta = s.job_meta();
    let b = qbox::derive(&s.printer);
    let slot = b.loaded.and_then(|i| b.slot(i));
    let beside = if beside > 0.0 { beside + 12.0 } else { 0.0 };
    let text_w = inner.w - 12.0 - right.unwrap_or(46.0) - beside;
    widgets::text_fit(
        ui,
        inner.x,
        inner.y,
        lh(TITLE),
        &format::display_name(&job.filename),
        TextStyle::new(TITLE, BOLD),
        ink,
        text_w,
    );
    let kind = slot.and_then(|sl| sl.kind.clone()).or_else(|| meta.and_then(|m| m.filament_type.clone()));
    let from = slot.map(|sl| {
        if sl.index == EXTERNAL_SLOT {
            crate::data::i18n::text(s.language(), "the external spool").to_string()
        } else {
            format!("Box {} · {}", sl.index / 4 + 1, sl.label)
        }
    });
    let sub = match (kind, from) {
        (Some(k), Some(f)) => match s.language() {
            crate::data::i18n::Language::Hungarian => format!("{k} · {f}"),
            crate::data::i18n::Language::English => format!("{k} from {f}"),
            crate::data::i18n::Language::French => format!("{k} depuis {f}"),
            crate::data::i18n::Language::Russian => format!("{k}, источник: {f}"),
            crate::data::i18n::Language::Chinese => format!("{k} · 来自{f}"),
            crate::data::i18n::Language::Japanese => format!("{k} · {f} から"),
        },
        (Some(k), None) => k,
        (None, Some(f)) => match s.language() {
            crate::data::i18n::Language::Hungarian => format!("Forrás · {f}"),
            crate::data::i18n::Language::English => format!("From {f}"),
            crate::data::i18n::Language::French => format!("Depuis {f}"),
            crate::data::i18n::Language::Russian => format!("Источник: {f}"),
            crate::data::i18n::Language::Chinese => format!("来自 {f}"),
            crate::data::i18n::Language::Japanese => format!("{f} から"),
        },
        (None, None) => String::new(),
    };
    let (sub, weight, color) = match short_spool(s) {
        Some([full, brief]) => (if sub_fits(ui, &full, text_w) { full } else { brief }, SEMIBOLD, warn),
        None => (sub, 400, ink_2),
    };
    widgets::text_fit(ui, inner.x, inner.y + lh(TITLE), lh(SUB), &sub, TextStyle::new(SUB, weight), color, text_w);
    match slot.filter(|_| right.is_none()) {
        Some(sl) => {
            let left = s.loaded_spool(sl.index).and_then(|sp| sp.left()).map(|left| left as f32);
            widgets::spool_left(ui, (inner.right() - 23.0, inner.y + 23.0), 46.0, sl.color, sl.present, false, left);
            inner.right() - 46.0 - 12.0
        }
        None => inner.right(),
    }
}

/// Objects by the title (mockup `print-objects` B, VO UI's Objects chip on its print card), when the file defines
/// objects: how many, or how many are left of them once some are left out. Gives its label, empty where the short
/// spool's warning needs the room in `inner`, and its width, for [`title_beside`].
fn objects_width(ui: &Ui<Action>, s: &State, inner: Rect) -> Option<(f32, &'static str, String)> {
    let (count, left_out) = objects::count(&s.printer);
    if count == 0 {
        return None;
    }
    let n = match (s.language(), left_out) {
        (_, 0) => count.to_string(),
        (crate::data::i18n::Language::Hungarian, n) => format!("{} / {count}", count - n),
        (crate::data::i18n::Language::English, n) => format!("{} of {count}", count - n),
        (crate::data::i18n::Language::French, n) => format!("{} sur {count}", count - n),
        (crate::data::i18n::Language::Russian, n) => format!("{} из {count}", count - n),
        (crate::data::i18n::Language::Chinese, n) => format!("{} / {count}", count - n),
        (crate::data::i18n::Language::Japanese, n) => format!("{} / {count}", count - n),
    };
    let width = |label| 12.0 + 18.0 + 8.0 + widgets::runs_width(ui, &objects_runs(ui, label, &n)) + 12.0;
    let label = ui.tr("Objects");
    let room = inner.w - 12.0 - 46.0 - 12.0 - width(label);
    let label = if short_spool(s).is_some_and(|[_, brief]| !sub_fits(ui, &brief, room)) { "" } else { label };
    Some((width(label), label, n))
}

/// `label` and the count after it, as [`objects_button`] sets them.
fn objects_runs<'a>(ui: &Ui<Action>, label: &'a str, n: &'a str) -> [(&'a str, TextStyle, Color, f32); 2] {
    let style = TextStyle::new(16.0, CONTROL);
    [(label, style, ui.theme.ink, 0.0), (n, style, ui.theme.ink_3, if label.is_empty() { 0.0 } else { 6.0 })]
}

/// The Objects button, `w` wide and ending at `right`, level with the spool.
fn objects_button(ui: &mut Ui<Action>, inner: Rect, right: f32, w: f32, label: &str, n: &str) {
    let r = Rect::new(right - w, inner.y + 1.0, w, 44.0);
    let action = Action::Print(PrintAction::Objects);
    widgets::button(ui, r, ButtonKind::Plain, Label::new("", 16.0), action, true);
    let ink = ui.theme.ink;
    ui.push(Step::Icon { icon: Icon::Shapes, x: r.x + 12.0, y: r.center_y() - 9.0, size: 18.0, color: ink });
    let runs = objects_runs(ui, label, n);
    widgets::text_runs(ui, r.x + 12.0 + 18.0 + 8.0, baseline(r.y, r.h, 16.0), &runs);
}

/// The mockups' `PrintCard`.
fn print_card(ui: &mut Ui<Action>, r: Rect, s: &State, job: &Job, view: &PrintView) {
    let t = ui.theme;
    let (ink, ink_3) = (t.ink, t.ink_3);
    widgets::card(ui, r);
    let inner = r.inset(16.0);
    let meta = s.job_meta();
    match objects_width(ui, s, inner) {
        Some((w, label, n)) => {
            let right = title_beside(ui, inner, s, job, None, w);
            objects_button(ui, inner, right, w, label, &n);
        }
        None => title(ui, inner, s, job, None),
    }

    // The picture filling up, and the numbers beside it.
    // The title block: a line of 21 px text and a line of 15 px text.
    // The picture takes what the title, the tiles, and the buttons leave, up to 144 square.
    let thumb = (inner.h - TITLE_H - GAP - GAP - TILES - GAP - 52.0).clamp(100.0, THUMB);
    let pic = Rect::new(inner.x, inner.y + TITLE_H + GAP, thumb, thumb);
    thumb_fill(ui, pic, s, &job.filename, job.height_fraction() as f32);
    let nums = Rect::new(pic.right() + 16.0, pic.y, inner.right() - pic.right() - 16.0, thumb);
    // The 52 px figure's row is 52.47 tall with the 20 px % on its baseline; then the bar and two 26 px lines, closer
    // beside a smaller picture.
    let (gap, row) = if thumb < THUMB { (5.0, 24.0) } else { (8.0, 26.0) };
    let block = 52.47 + gap + 10.0 + gap + row + gap + row;
    let mut y = nums.y + (nums.h - block) / 2.0;
    let pct = format!("{:.0}", (job.progress() * 100.0).floor());
    let pct_w = widgets::text_runs(
        ui,
        nums.x,
        baseline(y, 52.0, 52.0),
        &[(&pct, TextStyle::new(52.0, BOLD), ink, 0.0), ("%", TextStyle::new(21.0, BOLD), ink_3, 6.0)],
    );
    advance_pill(ui, s, Rect::new(nums.x + pct_w, y, nums.w - pct_w, 52.47));
    y += 52.47 + gap;
    widgets::bar(ui, Rect::new(nums.x, y, nums.w, 10.0), job.progress() as f32);
    y += 10.0 + gap;
    let line = TextStyle::new(LINE, SEMIBOLD);
    let base = baseline(y, row, LINE);
    match (job.current_layer, job.total_layers) {
        (Some(c), Some(total)) if total > 0 => {
            let now = match s.language() {
                crate::data::i18n::Language::Hungarian => format!("{c}. réteg"),
                crate::data::i18n::Language::English => format!("Layer {c}"),
                crate::data::i18n::Language::French => format!("Couche {c}"),
                crate::data::i18n::Language::Russian => format!("Слой {c}"),
                crate::data::i18n::Language::Chinese => format!("第 {c} 层"),
                crate::data::i18n::Language::Japanese => format!("レイヤー {c}"),
            };
            let of = format!("/ {total}");
            widgets::text_runs(ui, nums.x, base, &[(&now, line, ink, 0.0), (&of, line, ink_3, 5.0)]);
        }
        _ => {
            let elapsed = format::duration(job.print_duration, s.language());
            widgets::text_runs(ui, nums.x, base, &[(&elapsed, line, ink, 0.0), (ui.tr("printed"), line, ink_3, 5.0)]);
        }
    }
    y += row + gap;
    let chinese = s.language() == crate::data::i18n::Language::Chinese;
    let japanese = s.language() == crate::data::i18n::Language::Japanese;
    let left = job.remaining(meta).map(|t| format::duration(t, s.language())).unwrap_or_else(|| "—".into());
    let left = if chinese {
        format!("剩余 {left}")
    } else if japanese {
        format!("残り {left}")
    } else {
        left
    };
    let left_label = if chinese || japanese { "" } else { ui.tr("left") };
    widgets::text_runs(ui, nums.x, baseline(y, row, LINE), &[(&left, line, ink, 0.0), (left_label, line, ink_3, 5.0)]);

    // The live tiles, or while paused, why the print paused on its own, or Klipper's message (VO UI's job card shows
    // it while not printing).
    let tiles = Rect::new(inner.x, pic.bottom() + GAP, inner.w, TILES);
    let message = s.printer.text("print_stats", "message").trim().to_string();
    let resuming = s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true);
    let paused = job.state == JobState::Paused && !resuming;
    if let Some(reason) = paused.then(|| pause_reason(s)).flatten() {
        pause_card(ui, tiles, &reason);
    } else if paused && !message.is_empty() {
        message_box(ui, tiles, &message, false);
    } else if !paused && filament_measure::running(s) {
        filament_measure::during_print(ui, tiles, s, view.skipping);
    } else {
        let values = live_tiles(s, job, meta);
        // Widths from the smaller sizes the tiles fall back to, so a long translation still fits.
        let minimum: Vec<f32> = values
            .iter()
            .map(|(k, _, _, sub)| {
                20.0 + ui.measure(&k.to_uppercase(), &small_label()).max(ui.measure(sub, &TextStyle::new(13.0, 400)))
            })
            .collect();
        let widths = widgets::row_widths(inner.w - 3.0 * 8.0, &minimum);
        let mut x = inner.x;
        for ((k, v, unit, sub), width) in values.iter().zip(widths) {
            live_tile(ui, Rect::new(x, tiles.y, width, tiles.h), k, v, unit, sub);
            x += width + 8.0;
        }
    }

    // Pause or Resume, Tune, Cancel, a size down where a translation wouldn't fit across its button.
    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    let ready = s.printer.ready();
    let buttons_at = |size: f32| {
        let mut buttons = Vec::with_capacity(3);
        buttons.extend(pause_control(ui, s, job, view, size));
        buttons.push((
            ButtonKind::Plain,
            Label::new(ui.tr("Tune"), size).icon(Icon::SlidersHorizontal, 20.0),
            Action::Tune,
            ready,
        ));
        buttons.push((
            ButtonKind::Danger,
            Label::new(crate::data::i18n::cancel_print(s.language()), size).icon(Icon::X, 20.0),
            Action::Cancel,
            ready,
        ));
        buttons
    };
    let buttons = buttons_at(BUTTON);
    let available = row.w - GAP * (buttons.len().saturating_sub(1)) as f32;
    let fits = buttons.iter().map(|(_, label, _, _)| label.width(ui)).sum::<f32>() <= available;
    let buttons = if fits { buttons } else { buttons_at(16.0) };
    widgets::button_row(ui, row, GAP, &buttons);
}

/// Whose pressure advance prints, at the right of `r` where it fits: the filament's, measured on this printer, or the
/// print file's value. It opens Tune, as VO UI's chip does.
fn advance_pill(ui: &mut Ui<Action>, s: &State, r: Rect) {
    let t = ui.theme;
    let curve = measured::in_use(&s.printer).is_some();
    let text = match s.printer.num("extruder", "pressure_advance") {
        _ if curve => ui.tr("Measured PA").to_string(),
        Some(value) => format!("PA {value:.3}"),
        None => return,
    };
    let style = TextStyle::new(14.0, SEMIBOLD);
    let icon = if curve { 14.0 + 6.0 } else { 0.0 };
    let w = 10.0 + icon + ui.measure(&text, &style) + 10.0;
    if w + 4.0 > r.w {
        return;
    }
    let pill = Rect::new(r.right() - w, r.center_y() - 15.0, w, 30.0);
    let (fill, ink) = if curve { (t.accent_tint, t.accent_ink) } else { (t.inset, t.ink_2) };
    widgets::rounded(ui, pill, 15.0, fill);
    if curve {
        let y = pill.center_y() - 7.0;
        ui.push(Step::Icon { icon: Icon::Spline, x: pill.x + 10.0, y, size: 14.0, color: ink });
    }
    widgets::text(ui, pill.x + 10.0 + icon, pill.center_y() - lh(14.0) / 2.0, lh(14.0), &text, style, ink);
    if s.printer.ready() {
        ui.hit(pill.inset_xy(0.0, -8.0), Action::Tune);
    }
}

/// The mockups' `ThumbFill` in `pic`: the slicer's picture faded, filled in from the bottom up to `fraction` of the
/// part with an accent line at the edge until it's whole. The picture is the 150 px one, or the 120 px one in a smaller
/// `pic`, centred in it.
pub fn thumb_fill(ui: &mut Ui<Action>, pic: Rect, s: &State, filename: &str, fraction: f32) {
    let t = ui.theme;
    let (inset, accent) = (t.inset, t.accent);
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    let Some(thumb) = s.thumbs.get(filename) else { return };
    let (image, faded) = if pic.w < thumbs::SIZE as f32 - 8.0 {
        (&thumb.small, &thumb.small_faded)
    } else {
        (&thumb.image, &thumb.faded)
    };
    let (w, h) = (image.width as f32, image.height as f32);
    let (x, y) = ((pic.x + (pic.w - w) / 2.0).round(), (pic.y + (pic.h - h) / 2.0).round());
    let (ix, iy) = (x as i32, y as i32);
    if fraction >= 1.0 {
        ui.push(Step::Image { image: image.clone(), x: ix, y: iy, clip: pic, radii: [12.0; 4], opacity: 1.0 });
        return;
    }
    let edge = thumb.part.1 - fraction * (thumb.part.1 - thumb.part.0);
    let edge_y = (y + edge * h).round().clamp(pic.y, pic.bottom());
    ui.push(Step::Image { image: faded.clone(), x: ix, y: iy, clip: pic, radii: [12.0; 4], opacity: 1.0 });
    let lit = Rect::new(pic.x, edge_y, pic.w, pic.bottom() - edge_y);
    if lit.h > 0.0 {
        let top = if lit.y - pic.y < 12.0 { 12.0 } else { 0.0 };
        ui.push(Step::Image {
            image: image.clone(),
            x: ix,
            y: iy,
            clip: lit,
            radii: [top, top, 12.0, 12.0],
            opacity: 1.0,
        });
    }
    ui.push(Step::Box { r: Rect::new(pic.x + 8.0, edge_y, pic.w - 16.0, 2.0), radius: 1.0, fill: accent, ring: None });
}

/// Pause, or while paused Resume, or "Resuming…" from the tap until Klipper's resume ends (VO UI's job card). None
/// while the external spool's load waits for filament, when the printer refuses a resume.
fn pause_control(
    ui: &Ui<Action>,
    s: &State,
    job: &Job,
    view: &PrintView,
    size: f32,
) -> Option<(ButtonKind, Label<'static>, Action, bool)> {
    let ready = s.printer.ready();
    let paused = job.state == JobState::Paused;
    let resuming =
        paused && (s.printer.get("vo_pause_timeout", "resuming").as_bool() == Some(true) || view.resume_sent.is_some());
    let (label, action, kind) = if resuming {
        (Label::new(ui.tr("Resuming…"), size).icon(Icon::LoaderCircle, 20.0), Action::Resume, ButtonKind::Primary)
    } else if paused && box_model::waiting_for_filament(&s.printer) {
        return None;
    } else if paused {
        (Label::new(ui.tr("Resume"), size).icon(Icon::Play, 20.0), Action::Resume, ButtonKind::Primary)
    } else {
        (Label::new(ui.tr("Pause"), size).icon(Icon::Pause, 20.0), Action::Pause, ButtonKind::Plain)
    };
    Some((kind, label, action, ready && !resuming))
}

/// Tune and Cancel side by side in `r`, 12 apart. Holding Cancel cancels at once; a tap asks first.
pub fn tune_cancel(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let ready = s.printer.ready();
    widgets::button_row(
        ui,
        r,
        GAP,
        &[
            (
                ButtonKind::Plain,
                Label::new(ui.tr("Tune"), 17.0).icon(Icon::SlidersHorizontal, 20.0),
                Action::Tune,
                ready,
            ),
            (
                ButtonKind::Danger,
                Label::new(crate::data::i18n::cancel_print(s.language()), 16.0).icon(Icon::X, 20.0),
                Action::Cancel,
                ready,
            ),
        ],
    );
}

/// Klipper's message in a warning box (red for an error), as many lines as fit.
pub fn message_box(ui: &mut Ui<Action>, r: Rect, message: &str, error: bool) {
    let t = ui.theme;
    let (fill, ink) = if error { (t.bad_tint, t.ink) } else { (t.warn_tint, t.ink) };
    ui.push(Step::Box { r, radius: 8.0, fill, ring: None });
    let inner = r.inset_xy(12.0, 8.0);
    let style = TextStyle::new(15.0, 400);
    let max = ((inner.h / lh(15.0)).floor() as usize).max(1);
    for (i, line) in widgets::wrap(ui, message, &style, inner.w, max).iter().enumerate() {
        widgets::text(ui, inner.x, inner.y + i as f32 * lh(15.0), lh(15.0), line, style, ink);
    }
}

/// Why the print paused on its own and what to do, as VO UI's pause card says it.
#[derive(Clone, Debug, PartialEq)]
pub struct PauseReason {
    pub title: &'static str,
    pub body: String,
    /// The Box's last error after a Box step failed, or why the Z offset wasn't measured.
    pub error: Option<String>,
}

/// `vo_load_alert`'s reason for a pause the operator didn't ask for, unless a screen of its own shows it (a Box slot
/// runout, the start's spool question). None for the operator's own pause. A Box that paused the print with no failed
/// step to retry says why itself, which goes first.
pub fn pause_reason(s: &State) -> Option<PauseReason> {
    if let Some(error) = box_model::pause_error(&s.printer) {
        let title = crate::data::i18n::text(s.language(), "The QIDI Box stopped");
        return Some(PauseReason { title, body: error, error: None });
    }
    let pause = s.printer.get("vo_load_alert", "pause");
    let step = pause.get("step").and_then(Value::as_str).unwrap_or("");
    let (title, body) = match pause.get("reason").and_then(Value::as_str)? {
        "external_runout" => (
            crate::data::i18n::text(s.language(), "The external spool ran out"),
            crate::data::i18n::text(
                s.language(),
                "Its filament ran out at the toolhead. Load the external spool, then resume.",
            )
            .to_string(),
        ),
        "reload_failed" => (
            crate::data::i18n::text(s.language(), "The Box couldn't reload"),
            crate::data::i18n::text(
                s.language(),
                "A Box slot ran out and the automatic reload didn't load another slot. Load a spool, then resume.",
            )
            .into(),
        ),
        "box_step" => {
            let step = box_model::failed_step_text(&s.printer, step, s.language());
            let error = box_model::error_text(&s.printer, &s.console);
            let body = match s.language() {
                crate::data::i18n::Language::Hungarian => format!("{step}. Javítsd a Box kártyán, majd folytasd."),
                crate::data::i18n::Language::English => format!("{step}. Fix it on the Box card, then resume."),
                crate::data::i18n::Language::French => {
                    format!("{step}. Corrigez-le depuis la carte de la Box, puis reprenez.")
                }
                crate::data::i18n::Language::Russian => {
                    format!("{step}. Устраните проблему на карточке Box и продолжите печать.")
                }
                crate::data::i18n::Language::Chinese => format!("{step}。请在 Box 卡上处理，然后继续。"),
                crate::data::i18n::Language::Japanese => format!("{step}。Box カードで対処してから再開してください。"),
            };
            return Some(PauseReason {
                title: crate::data::i18n::text(s.language(), "The QIDI Box stopped"),
                body,
                error,
            });
        }
        "step_loss" => (
            crate::data::i18n::text(s.language(), "A motor slipped"),
            crate::data::i18n::text(s.language(), "The toolhead may be off position. Resume homes X and Y first.")
                .into(),
        ),
        "z_offset" => (
            crate::data::i18n::text(s.language(), "The Z offset couldn't be measured"),
            crate::data::i18n::text(
                s.language(),
                "Resume prints with your saved Z offset, so check it first. To measure again, cancel and start over.",
            )
            .into(),
        ),
        "paused_by_print" => (
            crate::data::i18n::text(s.language(), "The print paused itself"),
            crate::data::i18n::text(
                s.language(),
                "The print file or a macro paused it, as for a filament change. Resume when you're ready.",
            )
            .into(),
        ),
        _ => return None,
    };
    let error = pause.get("error").and_then(Value::as_str).filter(|e| !e.is_empty()).map(String::from);
    Some(PauseReason { title, body, error })
}

/// The pause card in the warning color: the reason, what to do, and the printer's error, centred in `r`.
fn pause_card(ui: &mut Ui<Action>, r: Rect, reason: &PauseReason) {
    let t = ui.theme;
    ui.push(Step::Box { r, radius: 8.0, fill: t.warn_tint, ring: None });
    let inner = r.inset_xy(12.0, 7.0);
    // At VO UI's sizes where the reason needs more lines than the card has at the VO screen's.
    let lay_out = |title: f32, size: f32| {
        let (title_h, line_h) = (title * 1.25, size * 1.25);
        let room = (((inner.h - title_h) / line_h).floor() as usize).max(1);
        let error = reason.error.as_ref().filter(|_| room > 1);
        let room = room - error.is_some() as usize;
        let body = widgets::wrap(ui, &reason.body, &TextStyle::new(size, 400), inner.w, room + 1);
        (title, size, error, body.len() <= room)
    };
    let (title, size, error, _) = match lay_out(15.0, 13.5) {
        fits @ (.., true) => fits,
        _ => lay_out(14.0, 12.0),
    };
    let (title_h, line_h, style) = (title * 1.25, size * 1.25, TextStyle::new(size, 400));
    let room = (((inner.h - title_h) / line_h).floor() as usize).max(1);
    let body = widgets::wrap(ui, &reason.body, &style, inner.w, room - error.is_some() as usize);
    let lines = body.len() + error.is_some() as usize;
    let mut y = inner.center_y() - (title_h + lines as f32 * line_h) / 2.0;
    widgets::text_fit(ui, inner.x, y, title_h, reason.title, TextStyle::new(title, BOLD), t.warn, inner.w);
    y += title_h;
    for line in &body {
        widgets::text(ui, inner.x, y, line_h, line, style, t.ink);
        y += line_h;
    }
    if let Some(e) = error {
        widgets::text_fit(ui, inner.x, y, line_h, e, style, t.ink_2, inner.w);
    }
}

/// The four tiles: (label, value, unit, line under it).
fn live_tiles(s: &State, job: &Job, meta: Option<&FileMeta>) -> [(String, String, String, String); 4] {
    let p = &s.printer;
    let speed = p.num("motion_report", "live_velocity").unwrap_or(0.0);
    let diameter = p
        .settings
        .get("extruder")
        .and_then(|e| e.get("filament_diameter"))
        .and_then(|v| v.as_f64())
        .unwrap_or(FILAMENT_DIAMETER);
    let area = std::f64::consts::PI * (diameter / 2.0).powi(2);
    let flow = p.num("motion_report", "live_extruder_velocity").unwrap_or(0.0).max(0.0) * area;
    let used = format!("{:.1}", job.filament_used / 1000.0);
    let of = meta.and_then(|m| m.filament_total).map_or(String::new(), |total| match s.language() {
        crate::data::i18n::Language::Hungarian => format!("/ {:.0} m", total / 1000.0),
        crate::data::i18n::Language::English => format!("of {:.0} m", total / 1000.0),
        crate::data::i18n::Language::French => format!("sur {:.0} m", total / 1000.0),
        crate::data::i18n::Language::Russian => format!("из {:.0} м", total / 1000.0),
        crate::data::i18n::Language::Chinese => format!("共 {:.0} m", total / 1000.0),
        crate::data::i18n::Language::Japanese => format!("/ {:.0} m", total / 1000.0),
    });
    let part = if p.has("fan") { "fan" } else { "fan_generic cooling_fan" };
    let fan = p.num(part, "speed").map_or("—".to_string(), |v| format!("{:.0}", v * 100.0));
    let aux = p
        .num("fan_generic auxiliary_cooling_fan", "speed")
        .map_or(String::new(), |v| format!("{} {:.0}%", crate::data::i18n::text(s.language(), "Aux fan"), v * 100.0));
    [
        (
            crate::data::i18n::text(s.language(), "Speed").into(),
            format!("{speed:.0}"),
            String::new(),
            crate::data::i18n::text(s.language(), "mm/s").into(),
        ),
        (
            crate::data::i18n::text(s.language(), "Flow").into(),
            format!("{flow:.1}"),
            String::new(),
            crate::data::i18n::text(s.language(), "mm³/s").into(),
        ),
        (
            crate::data::i18n::text(s.language(), "Filament").into(),
            used,
            crate::data::i18n::text(s.language(), "m").into(),
            of,
        ),
        (crate::data::i18n::text(s.language(), "Part fan").into(), fan, "%".into(), aux),
    ]
}

/// The mockups' `LiveTile`.
fn live_tile(ui: &mut Ui<Action>, r: Rect, k: &str, v: &str, unit: &str, sub: &str) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset) = (t.ink, t.ink_2, t.ink_3, t.inset);
    ui.push(Step::Box { r, radius: 12.0, fill: inset, ring: None });
    let inner = r.inset_xy(10.0, 8.0);
    // The label a size down where a translation wouldn't fit.
    let label = k.to_uppercase();
    let style = if ui.measure(&label, &TILE_LABEL) <= inner.w { TILE_LABEL } else { small_label() };
    widgets::text(ui, inner.x, inner.y, lh(TILE_LABEL.size), &label, style, ink_3);
    let y = inner.y + lh(TILE_LABEL.size);
    let runs = [
        (v, TextStyle::new(21.0, BOLD), ink, 0.0),
        (unit, TextStyle::new(SMALL, 400), ink_3, if unit.is_empty() { 0.0 } else { 4.0 }),
    ];
    widgets::text_runs(ui, inner.x, baseline(y, 25.0, 21.0), &runs);
    let small = if ui.measure(sub, &TextStyle::new(SMALL, 400)) <= inner.w { SMALL } else { 13.0 };
    widgets::text_fit(ui, inner.x, y + 25.0, SMALL * 1.25, sub, TextStyle::new(small, 400), ink_2, inner.w);
}

/// The mockups' `ColSpark`: one card per heater, and the next queued print under them.
pub fn heater_column(ui: &mut Ui<Action>, r: Rect, s: &State) {
    let list: Vec<Heater> = s.printer.heaters(false).into_iter().take(4).collect();
    if list.is_empty() {
        return;
    }
    let queue = plate::waiting_prints(s);
    let (r, gap) = match &queue {
        Some(queue) => {
            let (cards, strip) = r.split_bottom(plate::STRIP, 10.0);
            plate::strip(ui, s, queue, strip);
            (cards, 10.0)
        }
        None => (r, GAP),
    };
    let n = list.len() as f32;
    let h = (r.h - gap * (n - 1.0)) / n;
    for (i, heater) in list.iter().enumerate() {
        spark_row(ui, Rect::new(r.x, r.y + i as f32 * (h + gap), r.w, h), s, heater);
    }
}

/// The mockups' `SparkRow`.
fn spark_row(ui: &mut Ui<Action>, r: Rect, s: &State, h: &Heater) {
    let t = ui.theme;
    let (ink, ink_2, ink_3, inset, accent, color) = (t.ink, t.ink_2, t.ink_3, t.inset, t.accent, t.series(h.series));
    widgets::card(ui, r);
    ui.hit(r, Action::Temps);
    let inner = r.inset(12.0);
    let p = &s.printer;
    let temp = p.num(&h.object, "temperature");
    let target = p.num(&h.object, "target").unwrap_or(0.0);
    let power = p.num(&h.object, "power");
    // Three rows spread top to bottom: the 22.5 px name row, the 31.6 px reading row, and the 30 px sparkline.
    let free = (inner.h - 22.5 - 31.6 - 30.0).max(0.0) / 2.0;

    widgets::swatch(ui, inner.x, inner.y + 1.5, color);
    widgets::text(
        ui,
        inner.x + 12.0,
        inner.y,
        lh(15.0),
        &crate::data::printer::heater_label(&h.object, s.language()),
        TextStyle::new(15.0, SEMIBOLD),
        ink_2,
    );
    if let Some(power) = power.filter(|_| target > 0.0) {
        let bar = Rect::new(inner.right() - 30.0, inner.y + 9.0, 30.0, 4.0);
        ui.push(Step::Box { r: bar, radius: 2.0, fill: inset, ring: None });
        let w = (30.0 * power.clamp(0.0, 1.0) as f32).round();
        if w > 0.0 {
            ui.push(Step::Box { r: Rect::new(bar.x, bar.y, w, 4.0), radius: 0.0, fill: accent, ring: None });
        }
        let text = format!("{:.0}%", power * 100.0);
        widgets::text_right(
            ui,
            bar.x - 6.0,
            inner.y + (22.5 - lh(14.0)) / 2.0,
            lh(14.0),
            &text,
            TextStyle::new(14.0, SEMIBOLD),
            ink_2,
        );
    }

    let row_y = inner.y + 22.5 + free;
    let base = baseline(row_y, 30.0, 30.0);
    let reading = temp.map_or("—".to_string(), |v| format!("{v:.0}°"));
    let aim = if target > 0.0 { format!("→ {target:.0}") } else { ui.tr("Off").to_string() };
    let reading_w = widgets::text_runs(
        ui,
        inner.x,
        base,
        &[(&reading, TextStyle::new(30.0, BOLD), ink, 0.0), (&aim, TextStyle::new(15.0, SEMIBOLD), ink_2, 8.0)],
    );
    let log = p.logs.get(&h.object);
    let doing = match log.and_then(|l| trend(&l.temps, target)) {
        Some(Trend::Holding) => ui.tr("Holding").to_string(),
        Some(Trend::Eta(secs)) => format::duration(secs, s.language()),
        Some(Trend::Rate(r)) => crate::data::printer::rate_text(r),
        Some(Trend::Steady) => ui.tr("Steady").to_string(),
        None => String::new(),
    };
    let style = TextStyle::new(14.0, 400);
    let w = ui.measure(&doing, &style);
    // A longer translation that would run into the reading is left out.
    if reading_w + 8.0 + w <= inner.w {
        ui.push_text(inner.right() - w, base, doing, style, ink_3, w);
    }
    if let Some(log) = log {
        let spark = Rect::new(inner.x, inner.bottom() - 30.0, inner.w, 30.0);
        widgets::spark(ui, spark, log, color, (target > 0.0).then_some(target as f32), 10.0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_spool_that_may_not_last_is_said_unless_several_slots_feed_the_print() {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/printing-short-spool.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        let [full, brief] = short_spool(&s).unwrap();
        assert_eq!(full, "1B may run out. 41 g left, needs 65 g.");
        assert_eq!(brief, "1B may run out");
        s.printer.merge(&json!({"display_status": {"progress": 0.8}, "virtual_sdcard": {"progress": 0.8}}));
        assert_eq!(short_spool(&s), None, "the rest of the print needs 24 g");
        s.printer.merge(&json!({"display_status": {"progress": 0.1}, "virtual_sdcard": {"progress": 0.1},
            "save_variables": {"variables": {"box_count": 1, "enable_box": 1, "value_t0": "slot1", "value_t1": "slot2"}}}));
        assert!(short_spool(&s).is_some());
        let file = "headphone_stand.gcode";
        let two = json!({"used_extruders": [0, 1], "filament_type": "PLA;PLA", "filament_weights": [100, 22]});
        s.meta.insert(file.into(), FileMeta::parse(file, &two));
        assert_eq!(short_spool(&s), None);
    }

    #[test]
    fn pause_reasons_read_as_vo_ui_says_them() {
        let mut s = State::default();
        s.printer.merge(&json!({"vo_load_alert": {"waiting": false, "pause": null}}));
        assert_eq!(pause_reason(&s), None, "the operator's own pause");
        for screen in ["box_runout", "no_slot", "tangled", "spool_choice"] {
            s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": screen, "step": "", "since": 1.0}}}));
            assert_eq!(pause_reason(&s), None, "{screen} has a screen of its own");
        }
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "external_runout", "step": "", "since": 1.0}}}));
        assert_eq!(pause_reason(&s).unwrap().title, "The external spool ran out");
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "z_offset", "step": "",
            "error": "The test line is uneven.", "since": 1.0}}}));
        let r = pause_reason(&s).unwrap();
        assert_eq!(r.title, "The Z offset couldn't be measured");
        assert_eq!(r.error.as_deref(), Some("The test line is uneven."));
        s.console = vec!["!! Code:QDE_004_006; Message:Extruder loading failure.".into()];
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "box_step", "step": "EXT_CUT", "since": 1.0}}}));
        let r = pause_reason(&s).unwrap();
        assert_eq!(r.body, "Cutting filament failed. Fix it on the Box card, then resume.");
        assert_eq!(r.error.as_deref(), Some("Extruder loading failure. (QDE_004_006)"));
        s.printer.merge(&json!({"vo_load_alert": {"pause": {"reason": "box_step", "step": "BOX_NEW", "since": 1.0}}}));
        assert_eq!(pause_reason(&s).unwrap().body, "Step BOX_NEW. Fix it on the Box card, then resume.");
        // The Box stopped with no step to retry: its own reason, in place of the print pausing itself.
        let why = json!({"code": "QDE_004_017", "message": "Pull it out of the toolhead, then resume."});
        s.printer.merge(&json!({"print_stats": {"state": "paused"},
            "vo_load_alert": {"pause": {"reason": "paused_by_print", "step": "", "since": 1.0}},
            "vo_box_motion": {"task": {"is_paused": false, "error": null, "pause_error": why}}}));
        let r = pause_reason(&s).unwrap();
        assert_eq!(r.title, "The QIDI Box stopped");
        assert_eq!((r.body.as_str(), r.error), ("Pull it out of the toolhead, then resume. (QDE_004_017)", None));
        s.printer.merge(&json!({"vo_box_motion": {"task": {"is_paused": false, "error": why, "pause_error": null}}}));
        assert_eq!(pause_reason(&s).unwrap().title, "The print paused itself", "an old error isn't why");
    }
}
