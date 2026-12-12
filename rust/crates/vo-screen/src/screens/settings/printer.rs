//! Settings → Printer: Valve Oil's printer settings VO UI shows in its Settings → Printer, saved on the printer with
//! `SAVE_VARIABLE` as VO UI saves them, and a way to the timelapse's settings (VO UI's Settings → Timelapse). Motors off
//! when idle is a row of choices, drawn as Screen's Sleep when idle. The load alert's tune opens a list, as VO UI's
//! `<select>`, with Play beside it, and its light is a switch. Continuing after a Box runout is a switch, with a Box.

use super::{open_button, row, Act, Choose};
use crate::data::printer::{Klippy, Printer};
use crate::data::qbox;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::picker::{self, Choice};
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

/// `vo_load_alert_tune`'s choices (`LOAD_ALERT_TUNES` in VO UI's `state/vo-settings.ts`) with VO UI's names.
pub const TUNES: [(&str, &str); 7] = [
    ("knock", "Knock"),
    ("heartbeat", "Heartbeat"),
    ("morse", "Morse"),
    ("clave", "Clave"),
    ("sonar", "Sonar"),
    ("bounce", "Bounce"),
    ("off", "Off"),
];
const TUNE_DEFAULT: &str = "knock";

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

/// Whether a Box slot runout continues by itself from a slot of the same filament type: off unless saved on.
pub fn runout_auto_continue(p: &Printer) -> bool {
    switch(p, "vo_box_runout_auto_continue", false)
}

/// The runout row shows with `vo_box_runout_continue` and a Box (VO UI's `when`).
fn runout_row(p: &Printer) -> bool {
    p.has("vo_box_runout_continue") && qbox::box_count(p) > 0
}

const RUNOUT_TITLE: &str = "Continue after a runout";
const RUNOUT_SUB: &str = "From another slot of the same filament type, in any color";

/// The load alert's rows show (VO UI's `when`): the tune with `vo_load_alert`, the light also with the RGB light.
fn alert_rows(p: &Printer) -> (bool, bool) {
    let tune = p.has("vo_load_alert");
    (tune, tune && p.has("neopixel RGB"))
}

const ROW: f32 = 61.0;
const GAP: f32 = 12.0;

fn control_row_height(ui: &Ui<Action>, width: f32, title: &'static str, controls: f32) -> f32 {
    let needed = ui.measure(ui.tr(title), &TextStyle::new(16.0, SEMIBOLD)) + controls + GAP;
    ROW + if needed > width - 32.0 { lh(16.0) + 6.0 } else { 0.0 }
}

fn control_row(ui: &mut Ui<Action>, card: Rect, title: &'static str) -> Rect {
    if card.h > ROW {
        row(ui, Rect::new(card.x, card.y, card.w, card.h - ROW + 12.0), title, None, true);
        Rect::new(card.x + 16.0, card.bottom() - ROW + 6.0, card.w - 32.0, ROW - 12.0)
    } else {
        row(ui, card, title, None, true)
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State) {
    let c = CONTENT;
    let enabled = s.printer.klippy == Klippy::Ready && s.printer.has("vo_motors_off");
    let chosen = motors_off_minutes(&s.printer);
    let labels: Vec<String> = MOTORS_OFF_CHOICES
        .iter()
        .map(|m| match (s.language(), *m) {
            (_, 0) => ui.tr("Never").to_string(),
            (crate::data::i18n::Language::English, _) => format!("{m} m"),
            (crate::data::i18n::Language::Russian, _) => format!("{m} мин"),
        })
        .collect();
    let widths: Vec<f32> = labels.iter().map(|l| 32.0 + ui.measure(l, &TextStyle::new(16.0, CONTROL))).collect();
    let controls_w = widths.iter().sum::<f32>() + 6.0 * (widths.len() - 1) as f32;
    let card = Rect::new(c.x, c.y, c.w, control_row_height(ui, c.w, "Motors off when idle", controls_w));
    widgets::card(ui, card);
    let r = control_row(ui, card, "Motors off when idle");
    let mut x = r.right() - controls_w;
    for ((minutes, label), w) in MOTORS_OFF_CHOICES.iter().zip(&labels).zip(&widths) {
        let kind = if *minutes == chosen { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(x, r.center_y() - 22.0, *w, 44.0);
        widgets::button(ui, b, kind, Label::new(label, 16.0), Action::Settings(Act::MotorsOff(*minutes)), enabled);
        x += w + 6.0;
    }
    let mut y = card.bottom() + GAP;

    let ready = s.printer.klippy == Klippy::Ready;
    if runout_row(&s.printer) {
        let sub = ui.tr(RUNOUT_SUB).to_string();
        let card = Rect::new(c.x, y, c.w, super::row_height(ui, c.w, Some(&sub), ROW));
        widgets::card(ui, card);
        let r = row(ui, card, RUNOUT_TITLE, Some(&sub), true);
        let on = runout_auto_continue(&s.printer);
        let (tx, ty) = (r.right() - toggle::WIDTH, r.center_y() - toggle::HEIGHT / 2.0);
        toggle::toggle(ui, tx, ty, on, card, Action::Settings(Act::RunoutAutoContinue(!on)), ready);
        y = card.bottom() + GAP;
    }

    let (has_tune, has_light) = alert_rows(&s.printer);
    if has_tune {
        let chosen = tune(&s.printer);
        let name = TUNES.iter().find(|(id, _)| *id == chosen).map_or("", |(_, n)| *n);
        let play_label = Label::new(ui.tr("Play"), 16.0).icon(Icon::Play, 16.0);
        let play_w = 32.0 + 16.0 + 8.0 + ui.measure(ui.tr("Play"), &TextStyle::new(16.0, CONTROL));
        let tune_w = 56.0 + ui.measure(ui.tr(name), &TextStyle::new(16.0, CONTROL));
        let height = control_row_height(ui, c.w, "External spool load tune", play_w + 8.0 + tune_w);
        let card = Rect::new(c.x, y, c.w, height + if has_light { ROW } else { 0.0 });
        widgets::card(ui, card);
        let r = control_row(ui, Rect::new(c.x, y, c.w, height), "External spool load tune");
        let play = Rect::new(r.right() - play_w, r.center_y() - 22.0, play_w, 44.0);
        let can_play = ready && chosen != "off";
        widgets::button(ui, play, ButtonKind::Plain, play_label, Action::Settings(Act::PlayTune), can_play);
        open_button(
            ui,
            play.x - 8.0,
            r.center_y(),
            ui.tr(name),
            Action::Settings(Act::Choose(Some(Choose::Tune))),
            ready,
        );
        if has_light {
            let at = Rect::new(c.x, y + height, c.w, ROW);
            let r = row(ui, at, "Light the RGB light while a load waits", None, false);
            let on = alert_light(&s.printer);
            let (tx, ty) = (r.right() - toggle::WIDTH, r.center_y() - toggle::HEIGHT / 2.0);
            toggle::toggle(ui, tx, ty, on, at, Action::Settings(Act::AlertLight(!on)), ready);
        }
        y = card.bottom() + GAP;
    }

    if s.timelapse.present {
        let card = Rect::new(c.x, y, c.w, ROW);
        widgets::card(ui, card);
        let r = row(ui, card, "Timelapse", None, true);
        let shown = match &s.timelapse.settings {
            Some(_) if s.timelapse.enabled() => ui.tr("On"),
            Some(_) => ui.tr("Off"),
            None => ui.tr("Settings"),
        };
        open_button(ui, r.right(), r.center_y(), shown, Action::Settings(Act::Timelapse), s.connected);
    }
}

/// The tune's list, over the pane.
pub fn choices(ui: &mut Ui<Action>, s: &State, choose: Option<Choose>) {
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
    let screen = Rect::new(0.0, 0.0, 800.0, 480.0);
    picker::picker(ui, screen, ui.tr("External spool load tune"), &list, Action::Settings(Act::Choose(None)));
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

    #[test]
    fn reads_the_load_alert_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "vo_load_alert"]}));
        assert_eq!((tune(&p), alert_light(&p)), ("knock", true), "unsaved");
        assert_eq!(alert_rows(&p), (true, false), "no RGB light");
        for (saved, shown) in
            [(json!("Sonar "), "sonar"), (json!("off"), "off"), (json!("loud"), "knock"), (json!(3), "knock")]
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
    fn reads_the_runout_switch_as_vo_ui_does() {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": ["save_variables", "vo_box_runout_continue"]}));
        assert!(!runout_auto_continue(&p), "off unsaved");
        assert!(!runout_row(&p), "no Box");
        for (saved, on) in [(json!(1), true), (json!(0), false), (json!("on"), true), (json!("no"), false)] {
            p.merge(&json!({"save_variables": {"variables": {"vo_box_runout_auto_continue": saved, "box_count": 1}}}));
            assert_eq!(runout_auto_continue(&p), on, "{saved}");
        }
        assert!(runout_row(&p));
        p.set_objects(&json!({"objects": ["save_variables"]}));
        assert!(!runout_row(&p), "no vo_box_runout_continue");
    }
}
