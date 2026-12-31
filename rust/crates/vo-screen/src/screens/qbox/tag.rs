//! Writing a slot's spool tag from its filament page (mockups `tag-write-ready` and `tag-write`), as VO UI's
//! `TagWriteDialog` writes it: a card over the page asks for the tag's format, QIDI or OpenSpool, starting on the last
//! one written; Write saves the slot with the picked filament and color, then `VO_BOX_RFID_WRITE` writes them to the
//! tag, while the card follows Valve Oil's write (`vo_box_rfid.job`) and says how it ended, in VO UI's words.

use super::BoxAction;
use crate::data::box_model::TagFormat;
use crate::data::printer::Printer;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};
use serde_json::Value;

/// Where a write is.
#[derive(Clone, Debug, PartialEq)]
pub enum Phase {
    /// The format is picked; nothing is sent yet.
    Ready,
    Running,
    Done,
    /// Failed, with the printer's message when the command itself failed.
    Failed(Option<String>),
}

/// A write started from the filament page.
#[derive(Clone, Debug, PartialEq)]
pub struct TagRun {
    pub slot: usize,
    /// The job number before this write; the write's job is a later one.
    pub after: u64,
    pub filament: String,
    pub color: Color,
    /// The Box turns the spool itself (nothing fed from the slot); else the operator turns it by hand.
    pub turns: bool,
    /// The format picked, or None while the card shows the last one written (`State::tag_format`).
    pub format: Option<TagFormat>,
    pub phase: Phase,
}

impl TagRun {
    /// The format the card shows: the one picked, else the last one written.
    pub fn format(&self, stored: TagFormat) -> TagFormat {
        self.format.unwrap_or(stored)
    }
}

/// How a write ended (`vo_box_rfid.job.result`).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct JobResult {
    pub written: bool,
    pub verified: bool,
    pub layout: String,
    pub reason: Option<String>,
    /// `openspool_tag`: the tag can't hold an OpenSpool record.
    pub refusal: Option<String>,
    /// For an OpenSpool write, the library filament the Box sets the slot to from the tag, None when none matches.
    pub reads_as: Option<String>,
}

/// `vo_box_rfid.job`, as far as the card reads it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Job {
    pub run: u64,
    pub action: String,
    pub test: bool,
    pub seconds: Option<f64>,
    pub elapsed: f64,
    pub turn: f64,
    pub turned: f64,
    pub lost: f64,
    pub result: Option<JobResult>,
}

pub fn job(p: &Printer) -> Option<Job> {
    let j = p.get("vo_box_rfid", "job");
    if !j.is_object() {
        return None;
    }
    let r = &j["result"];
    Some(Job {
        run: j["run"].as_u64().unwrap_or(0),
        action: j["action"].as_str().unwrap_or("").to_string(),
        test: j["test"].as_bool().unwrap_or(false),
        seconds: j["seconds"].as_f64(),
        elapsed: j["elapsed"].as_f64().unwrap_or(0.0),
        turn: j["turn"].as_f64().unwrap_or(0.0).abs(),
        turned: j["turned"].as_f64().unwrap_or(0.0),
        lost: j["lost"].as_f64().unwrap_or(0.0),
        result: r.is_object().then(|| JobResult {
            written: r["written"].as_bool().unwrap_or(false),
            verified: r["verified"].as_bool().unwrap_or(false),
            layout: r["layout"].as_str().unwrap_or("").to_string(),
            reason: r["reason"].as_str().map(String::from),
            refusal: r["refusal"].as_str().map(String::from),
            reads_as: r["reads_as"].as_str().map(String::from),
        }),
    })
}

/// This write's job, once the printer reports it.
fn mine(p: &Printer, run: &TagRun) -> Option<Job> {
    job(p).filter(|j| j.run > run.after && j.action == "write" && !j.test)
}

/// The filament the Box sets a slot to from the written tag: the one written, or for an OpenSpool tag the library's
/// match (None when none matches). Until the printer reports the result, the one written.
pub fn sets(p: &Printer, format: TagFormat, filament: &str, after: u64) -> Option<String> {
    if format != TagFormat::OpenSpool {
        return Some(filament.to_string());
    }
    match job(p).filter(|j| j.run > after && j.action == "write" && !j.test).and_then(|j| j.result) {
        Some(r) => r.reads_as,
        None => Some(filament.to_string()),
    }
}

/// Whether the Box turns the spool: matches `box_rfid.py`'s `_slot_empty` (QIDI counts the slot empty, neither
/// `slot_sync` nor `last_load_slot` names it, and its inlet sensor sees no filament).
pub fn turns(p: &Printer, slot: usize) -> bool {
    let name = format!("slot{slot}");
    let fed = p.variable(&name);
    if fed.as_f64().or_else(|| fed.as_str().and_then(|v| v.parse().ok())) != Some(0.0) {
        return false;
    }
    if p.variable("slot_sync").as_str() == Some(name.as_str())
        || p.variable("last_load_slot").as_str() == Some(name.as_str())
    {
        return false;
    }
    p.num(&format!("box_stepper {name}"), "runout_button") == Some(1.0)
}

/// `refusal`: why a tag wasn't written, in the operator's terms.
fn refusal(r: &JobResult, language: crate::data::i18n::Language) -> String {
    if r.refusal.as_deref() == Some("openspool_tag") {
        return language.text(OPENSPOOL_REFUSAL).into();
    }
    refusal_for(&r.layout, r.reason.as_deref(), language)
}

const OPENSPOOL_REFUSAL: &str =
    "This tag can’t hold an OpenSpool record. Use an NTAG215 or NTAG216 tag, or write it as QIDI.";
const OPENSPOOL_HINT: &str = "OpenSpool needs an NTAG215 or NTAG216 tag.";
const NO_MATCH: &str = "No filament in the library matches it, so the Box doesn’t set the slot from this tag.";

fn refusal_for(layout: &str, reason: Option<&str>, language: crate::data::i18n::Language) -> String {
    let brand = match layout {
        "anycubic" => Some("Anycubic"),
        "elegoo" => Some("Elegoo"),
        "creality" => Some("Creality"),
        "tigertag" => Some("TigerTag"),
        "opentag3d" => Some("OpenTag3D"),
        "snapmaker" => Some("Snapmaker"),
        _ => None,
    };
    if let Some(brand) = brand {
        return say!(language, "box.tag.refusal_brand", brand = brand);
    }
    match (layout, reason) {
        ("bambu", _) => say!(language, "box.tag.refusal_bambu").into(),
        ("locked", _) => say!(language, "box.tag.refusal_locked").into(),
        ("unsupported", _) => say!(language, "box.tag.refusal_unsupported").into(),
        (_, Some(reason)) => say!(language, "box.tag.refusal_reason", reason = reason),
        _ => say!(language, "box.tag.refusal_unknown").into(),
    }
}

/// How a failed write ended: (bold first sentence, the rest).
fn failure(
    p: &Printer,
    run: &TagRun,
    message: Option<&str>,
    language: crate::data::i18n::Language,
) -> (String, String) {
    match mine(p, run).and_then(|j| j.result) {
        Some(r) if !r.written => {
            (language.text("Tag not written.").into(), refusal(&r, language))
        }
        Some(r) if !r.verified => (
            language.text("Tag not written.").into(),
            language.text("The tag didn’t read back as written; it may have moved away mid-write.").into(),
        ),
        Some(_) => (String::new(), message.unwrap_or("").to_string()),
        None if message.is_none() || mine(p, run).is_some() => (
            language.text("No tag came past the reader.").into(),
            language.text("The Box reads a tag only on the side of the spool facing the reader. If the tag is on the other side, turn the spool over and try again.").into(),
        ),
        None => (String::new(), message.unwrap_or("").to_string()),
    }
}

/// The card over the filament page.
pub fn draw(ui: &mut Ui<Action>, s: &State, run: &TagRun, can_write: bool) {
    let screen = crate::screens::frame::screen();
    let t = ui.theme;
    let (ink, ink_2, ink_3, accent_ink) = (t.ink, t.ink_2, t.ink_3, t.accent_ink);
    let p = &s.printer;
    let format = run.format(s.tag_format);
    widgets::dim(ui, screen);
    // A touch outside the card closes it, as VO UI's dialog closes; the write carries on, and one not started yet
    // goes back to the filament page.
    ui.hit(screen, BoxAction::TagClose.into());
    let body = TextStyle::new(16.0, 400);
    let inner_w = 500.0 - 40.0;
    let message: Vec<(String, TextStyle, crate::gfx::color::Color)> = match &run.phase {
        Phase::Ready => Vec::new(),
        Phase::Running => {
            let text = if run.turns {
                ui.tr("The Box turns the spool backward until its tag comes past the reader, about one turn at most.")
            } else {
                ui.tr("Filament is fed from this slot, so the Box can’t turn the spool. Turn it slowly backward by hand for up to a minute.")
            };
            vec![(text.to_string(), body, ink_2)]
        }
        Phase::Done => vec![
            (ui.tr("Tag written and checked.").into(), TextStyle::new(16.0, BOLD), t.good),
            (
                match sets(p, format, &run.filament, run.after) {
                    None => ui.tr(NO_MATCH).to_string(),
                    Some(name) => say!(ui.locale(), "screen.tag_sets_slot", name = name),
                },
                body,
                ink_2,
            ),
            (ui.tr("If the spool has a tag on the other side, flip it over before writing again.").into(), body, ink_2),
        ],
        Phase::Failed(m) => {
            let (lead, rest) = failure(p, run, m.as_deref(), ui.locale());
            let mut out = Vec::new();
            if !lead.is_empty() {
                out.push((lead, TextStyle::new(16.0, BOLD), t.bad));
            }
            out.push((rest, body, ink_2));
            out
        }
    };
    let lines: Vec<(String, TextStyle, crate::gfx::color::Color)> = message
        .iter()
        .flat_map(|(text, style, color)| {
            widgets::wrap(ui, text, style, inner_w, 4).into_iter().map(move |l| (l, *style, *color))
        })
        .collect();
    let running = run.phase == Phase::Running;
    let lost = running && mine(p, run).is_some_and(|j| j.lost > 0.0);
    let progress_h = if running { 12.0 + lh(14.0) + 4.0 + 8.0 } else { 0.0 } + if lost { 6.0 + lh(14.0) } else { 0.0 };
    // The format row keeps room for its OpenSpool line, so the card doesn't move as the format changes.
    let ready = run.phase == Phase::Ready;
    let ready_h = if ready { lh(12.5) + 6.0 + 52.0 + 6.0 + lh(15.0) } else { 0.0 };
    let h = 20.0 + 48.0 + 12.0 + lines.len() as f32 * lh(16.0) + ready_h + progress_h + 16.0 + 52.0 + 20.0;
    let card = screen.center(500.0, h);
    widgets::card(ui, card);
    ui.hit(card, Action::Dismiss);
    let inner = card.inset(20.0);
    let at = (inner.x + 24.0, inner.y + 24.0);
    widgets::spool_left(ui, at, 48.0, Some(run.color), true, running, s.slot_left(run.slot));
    let tx = inner.x + 48.0 + 12.0;
    let label = say!(
        ui.locale(),
        "screen.write_tag_box",
        n = run.slot / 4 + 1,
        label = crate::data::qbox::slot_label(run.slot)
    );
    widgets::section_label(ui, tx, inner.y + 4.0, &label);
    let name_style = TextStyle::new(20.0, BOLD);
    widgets::text_fit(
        ui,
        tx,
        inner.y + 4.0 + lh(12.5) + 2.0,
        lh(20.0),
        &run.filament,
        name_style,
        ink,
        inner.right() - tx,
    );
    let mut y = inner.y + 48.0 + 12.0;
    for (line, style, color) in &lines {
        widgets::text(ui, inner.x, y, lh(16.0), line, *style, *color);
        y += lh(16.0);
    }
    if ready {
        widgets::section_label(ui, inner.x, y, ui.tr("Tag format"));
        y += lh(12.5) + 6.0;
        let (left, right) = Rect::new(inner.x, y, inner.w, 52.0).split_left((inner.w - 8.0) / 2.0, 8.0);
        for (r, f) in [(left, TagFormat::Qidi), (right, TagFormat::OpenSpool)] {
            let kind = if f == format { ButtonKind::On } else { ButtonKind::Plain };
            widgets::button(ui, r, kind, Label::new(f.label(), 17.0), BoxAction::TagFormat(f).into(), true);
        }
        y += 52.0 + 6.0;
        if format == TagFormat::OpenSpool {
            let hint = ui.tr(OPENSPOOL_HINT);
            widgets::text_fit(ui, inner.x, y, lh(15.0), hint, TextStyle::new(15.0, 400), ink_3, inner.w);
        }
    }
    if run.phase == Phase::Running {
        y += 12.0;
        let j = mine(p, run);
        let (now, right, pct) = match &j {
            Some(j) if run.turns && j.turn > 0.0 => (
                ui.tr("Turning the spool to find its tag…"),
                say!(
                    ui.locale(),
                    "box.tag.turned",
                    turned = format_args!("{:.0}", j.turned),
                    total = format_args!("{:.0}", j.turn)
                ),
                j.turned / j.turn,
            ),
            Some(j) if !run.turns && j.seconds.is_some() => {
                let secs = j.seconds.unwrap_or(0.0);
                let left = (secs - j.elapsed).max(0.0).round();
                let right = say!(ui.locale(), "box.tag.left", s = format_args!("{left:.0}"));
                (ui.tr("Turn the spool slowly backward by hand…"), right, j.elapsed / secs.max(1.0))
            }
            _ if run.turns => (ui.tr("Turning the spool to find its tag…"), String::new(), 0.0),
            _ => (ui.tr("Turn the spool slowly backward by hand…"), String::new(), 0.0),
        };
        let small = TextStyle::new(14.0, SEMIBOLD);
        widgets::text(ui, inner.x, y, lh(14.0), now, small, accent_ink);
        widgets::text_right(ui, inner.right(), y, lh(14.0), &right, TextStyle::new(14.0, 400), ink_3);
        y += lh(14.0) + 4.0;
        widgets::bar(ui, Rect::new(inner.x, y, inner.w, 8.0), pct.clamp(0.0, 1.0) as f32);
        if lost {
            let text = ui.tr("The tag moved away before it could be written; trying again as it comes past.");
            widgets::text_fit(ui, inner.x, y + 8.0 + 6.0, lh(14.0), text, TextStyle::new(14.0, 400), ink_3, inner.w);
        }
    }
    let row = Rect::new(inner.x, inner.bottom() - 52.0, inner.w, 52.0);
    match &run.phase {
        Phase::Ready => {
            let (cancel, write) = row.split_left((row.w - 12.0) / 2.0, 12.0);
            widgets::button(
                ui,
                cancel,
                ButtonKind::Plain,
                Label::new(ui.tr("Cancel"), 17.0),
                BoxAction::TagClose.into(),
                true,
            );
            let label = Label::new(ui.tr("Write"), 17.0).icon(crate::gfx::icons::Icon::WriteTag, 18.0);
            widgets::button(ui, write, ButtonKind::Primary, label, BoxAction::TagStart.into(), can_write);
        }
        Phase::Running => widgets::button(
            ui,
            row,
            ButtonKind::Plain,
            Label::new(ui.tr("Hide"), 17.0),
            BoxAction::TagClose.into(),
            true,
        ),
        Phase::Done => {
            let (again, done) = row.split_left((row.w - 12.0) / 2.0, 12.0);
            widgets::button(
                ui,
                again,
                ButtonKind::Plain,
                Label::new(ui.tr("Write again"), 17.0),
                BoxAction::WriteTag.into(),
                can_write,
            );
            widgets::button(
                ui,
                done,
                ButtonKind::Primary,
                Label::new(ui.tr("Done"), 17.0),
                BoxAction::TagClose.into(),
                true,
            );
        }
        Phase::Failed(_) => {
            let (close, again) = row.split_left((row.w - 12.0) / 2.0, 12.0);
            widgets::button(
                ui,
                close,
                ButtonKind::Plain,
                Label::new(ui.tr("Close"), 17.0),
                BoxAction::TagClose.into(),
                true,
            );
            let label = Label::new(ui.tr("Try again"), 17.0);
            widgets::button(ui, again, ButtonKind::Primary, label, BoxAction::TagAgain.into(), true);
        }
    }
}

/// The toast when a write ends after its card was closed, as VO UI's. FILAMENT is what the Box sets the slot to from
/// the tag ([`sets`]), None for an OpenSpool tag no library filament matches.
pub fn ended_toast(slot: usize, filament: Option<&str>, ok: bool, language: crate::data::i18n::Language) -> String {
    let label = crate::data::qbox::slot_label(slot);
    match filament {
        _ if !ok => say!(language, "box.tag.failed_toast", slot = label),
        Some(filament) => say!(language, "box.tag.written_toast", slot = label, filament = filament),
        None => say!(language, "box.tag.written_no_match_toast", slot = label),
    }
}

/// A fixture's tag card: `{"phase": "ready" | "running" | "done" | "failed", "message": "...", "format": "qidi" |
/// "openspool"}` with the job in the status.
pub fn from_fixture(v: &Value, slot: usize, filament: String, color: Color) -> Option<TagRun> {
    let phase = match v["phase"].as_str()? {
        "ready" => Phase::Ready,
        "done" => Phase::Done,
        "failed" => Phase::Failed(v["message"].as_str().map(String::from)),
        _ => Phase::Running,
    };
    Some(TagRun {
        slot,
        after: v["after"].as_u64().unwrap_or(0),
        filament,
        color,
        turns: v["turns"].as_bool().unwrap_or(false),
        format: v.get("format").map(TagFormat::from_value),
        phase,
    })
}
