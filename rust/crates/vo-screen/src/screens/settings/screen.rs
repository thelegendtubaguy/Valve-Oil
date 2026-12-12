//! Settings → Screen (mockups `SettingsScreen` and `settings-screen-saver`): the VO screen's brightness, sleep, and
//! screensaver, which app owns the touchscreen, and the printer's icon, name, and accent. Brightness, sleep, and the
//! screensaver are VO UI's Settings → Touchscreen values, the app
//! switch is its status-service switch, and the name and accent are VO UI's Settings → General ones. The icon is set
//! in VO UI only.

use super::{row, Act, Local};
use crate::data::i18n::Language;
use crate::data::state::State;
use crate::data::system::{BRIGHTNESS_MIN, SLEEP_CHOICES};
use crate::data::vo_status::screen_blocked_text;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::CONTENT;
use crate::screens::{Action, Look};
use crate::ui::frame::Ui;
use crate::ui::segments::{self, Segment};
use crate::ui::slider;
use crate::ui::step::Step;
use crate::ui::widgets::{self, ButtonKind, Label, CONTROL};

/// VO UI's suggested accents (`lib/identity.ts` `PALETTE`), in its order.
pub const PALETTE: [u32; 8] = [0xf0b158, 0xc94558, 0x30a6a6, 0x3f82cf, 0x8b5ec9, 0x3ea35f, 0xd161a2, 0x6f819b];
/// The check on the chosen swatch, as the mockup's `#1b1407`.
const CHECK: Color = Color::hex(0x1b1407);

/// The brightness slider's fraction for a percent from 50 to 100.
pub fn fraction(brightness: f64) -> f32 {
    ((brightness - BRIGHTNESS_MIN) / (100.0 - BRIGHTNESS_MIN)).clamp(0.0, 1.0) as f32
}

/// The percent a slider fraction picks, in VO UI's steps of 5.
pub fn brightness_at(fraction: f32) -> f64 {
    let v = BRIGHTNESS_MIN + fraction.clamp(0.0, 1.0) as f64 * (100.0 - BRIGHTNESS_MIN);
    ((v / 5.0).round() * 5.0).clamp(BRIGHTNESS_MIN, 100.0)
}

/// The part of Settings → Screen that scrolls.
pub fn viewport() -> Rect {
    CONTENT
}

/// How far the separate language row makes Settings → Screen overflow.
pub fn max_scroll(ui: &Ui<Action>, s: &State) -> f32 {
    overflow(content_height(ui, note(ui, s).as_deref()))
}

fn overflow(content: f32) -> f32 {
    (content - viewport().h).max(0.0)
}

/// Draw Settings → Screen clipped to its viewport, so off-screen controls cannot be tapped. The note under the app
/// choice and the overflow are worked out once a frame.
pub fn draw(ui: &mut Ui<Action>, s: &State, look: &Look, local: &Local) {
    let note = note(ui, s);
    let extra = overflow(content_height(ui, note.as_deref()));
    let scroll = local.screen_scroll.clamp(0.0, extra);
    let hits = ui.hit_count();
    draw_rows(ui, s, look, scroll, note.as_deref());
    crate::screens::files::mask(ui, viewport(), crate::screens::frame::RAIL, 800.0);
    if extra > 0.0 {
        let v = viewport();
        let height = v.h * v.h / (v.h + extra);
        let r = Rect::new(v.right() - 5.0, v.y + scroll / extra * (v.h - height), 3.0, height);
        ui.push(Step::Box { r, radius: 1.5, fill: ui.theme.ink_3, ring: None });
    }
    ui.clip_hits(hits, viewport());
}

fn note(ui: &Ui<Action>, s: &State) -> Option<String> {
    let u = &s.system.updates;
    let screen = u.status.as_ref().and_then(|st| st.screen.as_ref());
    let switching = u.screen_switching() || u.screen_request.is_some();
    // Under the app choice: the switch running, why it can't switch now, or the printer's refusal.
    let note = if switching {
        Some(ui.tr("Switching the touchscreen…").to_string())
    } else if !u.screen_error.is_empty() {
        Some(if u.screen_blocked_by.is_empty() {
            match s.language() {
                Language::English => format!("The touchscreen wasn't switched: {}", u.screen_error),
                Language::Russian => format!("Экран не переключён: {}", u.screen_error),
            }
        } else {
            screen_blocked_text(&u.screen_blocked_by, s.language())
        })
    } else {
        screen.filter(|sc| !sc.switch.allowed).map(|sc| screen_blocked_text(&sc.switch.blocked_by, s.language()))
    };
    note
}

fn content_height(ui: &Ui<Action>, note: Option<&str>) -> f32 {
    let app_h = super::row_height(ui, viewport().w, note, 55.0);
    52.0 + 52.0 + 52.0 + 52.0 + 54.0 + 1.0 + app_h + 10.0 + 56.0 + 56.0
}

fn draw_rows(ui: &mut Ui<Action>, s: &State, look: &Look, scroll: f32, note: Option<&str>) {
    let c = Rect::new(CONTENT.x, CONTENT.y - scroll, CONTENT.w, CONTENT.h);
    let u = &s.system.updates;
    let screen = u.status.as_ref().and_then(|st| st.screen.as_ref());
    let app_h = super::row_height(ui, c.w, note, 55.0);
    let top = Rect::new(c.x, c.y, c.w, 52.0 + 52.0 + 52.0 + 52.0 + 54.0 + 1.0 + app_h);
    widgets::card(ui, top);

    // Brightness: 170 wide, 44 tall, from 50 to 100 percent.
    let r = row(ui, Rect::new(top.x, top.y, top.w, 52.0), "Brightness", None, true);
    let track = Rect::new(r.right() - 170.0, r.center_y() - 22.0, 170.0, 44.0);
    let target = slider::target(track);
    slider::slider(ui, track, fraction(s.system.prefs.brightness), target, Action::Settings(Act::Brightness));

    // Language has its own full-width row, matching every other Screen setting.
    let r = row(ui, Rect::new(top.x, top.y + 52.0, top.w, 52.0), "Language", None, false);
    let languages = [Language::English, Language::Russian];
    let labels: Vec<&str> = languages.iter().map(|language| language.label(s.system.prefs.language)).collect();
    let style = TextStyle::new(16.0, CONTROL);
    let widths: Vec<f32> = labels.iter().map(|label| 32.0 + ui.measure(label, &style)).collect();
    let mut x = r.right() - widths.iter().sum::<f32>() - 6.0 * (widths.len() - 1) as f32;
    for ((language, label), width) in languages.into_iter().zip(labels).zip(widths) {
        let b = Rect::new(x, r.center_y() - 22.0, width, 44.0);
        let kind = if s.system.prefs.language == language { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(ui, b, kind, Label::new(label, 16.0), Action::Settings(Act::Language(language)), true);
        x += width + 6.0;
    }

    // Sleep when idle: Never, 5 m, 10 m, 30 m.
    let r = row(ui, Rect::new(top.x, top.y + 104.0, top.w, 52.0), "Sleep when idle", None, false);
    let labels: Vec<String> = SLEEP_CHOICES
        .iter()
        .map(|m| match (s.language(), *m) {
            (_, 0) => ui.tr("Never").to_string(),
            (Language::English, _) => format!("{m} m"),
            (Language::Russian, _) => format!("{m} мин"),
        })
        .collect();
    let widths: Vec<f32> = labels.iter().map(|l| 32.0 + ui.measure(l, &TextStyle::new(16.0, CONTROL))).collect();
    let mut x = r.right() - widths.iter().sum::<f32>() - 6.0 * (widths.len() - 1) as f32;
    for ((minutes, label), w) in SLEEP_CHOICES.iter().zip(&labels).zip(&widths) {
        let on = s.system.prefs.sleep_minutes == *minutes;
        let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
        let b = Rect::new(x, r.center_y() - 22.0, *w, 44.0);
        widgets::button(ui, b, kind, Label::new(label, 16.0), Action::Settings(Act::Sleep(*minutes)), true);
        x += w + 6.0;
    }

    // Sleep during prints: lets the screen enter standby while printing.
    let r = row(ui, Rect::new(top.x, top.y + 156.0, top.w, 52.0), "Sleep during prints", None, false);
    let on = s.system.prefs.sleep_during_print;
    let b = Rect::new(r.right() - 88.0, r.center_y() - 20.0, 88.0, 40.0);
    widgets::button(
        ui,
        b,
        if on { ButtonKind::On } else { ButtonKind::Plain },
        Label::new(ui.tr(if on { "On" } else { "Off" }), 15.0),
        Action::Settings(Act::SleepDuringPrint(!on)),
        true,
    );

    // Screensaver: the chosen one drawn small; the page of them opens from it.
    let r = row(ui, Rect::new(top.x, top.y + 208.0, top.w, 54.0), "Screensaver", None, false);
    super::saver::row_button(ui, s, r.right(), r.center_y());

    // Touchscreen app: the VO screen or QIDI's app, through the status service's switch.
    let r = row(ui, Rect::new(top.x, top.y + 262.0, top.w, app_h + 1.0), "Touchscreen app", note, false);
    let selected = screen.map_or("valve_oil", |sc| sc.selected.as_str());
    let off = u.screen_disabled() || screen.is_none_or(|sc| !sc.switch.allowed);
    let fallback = screen.is_some_and(|sc| sc.fallback);
    // Russian names QIDI's app "Экран QIDI" here, short enough to stay clear of the note's wrap width.
    let qidi = s.language().select("QIDI's app", "Экран QIDI");
    let choices = [("valve_oil", ui.tr("VO screen")), ("qidi", qidi)]
        .into_iter()
        .map(|(app, name)| Segment {
            label: Label::new(name, 15.0),
            // While QIDI's app stands in for the VO screen, choosing the VO screen again tries it again.
            on: selected == app && !(fallback && app == "valve_oil"),
            action: Action::Settings(Act::ScreenApp(app.to_string())),
            enabled: !off && (app != "valve_oil" || screen.is_some_and(|sc| sc.installed)),
        })
        .collect::<Vec<_>>();
    let w = segments::width(ui, &choices, 16.0);
    segments::segments(ui, r.right() - w, r.center_y() - 25.0, 44.0, 16.0, choices);

    // The printer: its icon (set in VO UI) beside its name, and its accent.
    let bottom = Rect::new(c.x, top.bottom() + 10.0, c.w, 56.0 + 56.0);
    widgets::card(ui, bottom);
    let r = row(ui, Rect::new(bottom.x, bottom.y, bottom.w, 56.0), "Printer name", None, true);
    let name = s.identity.title();
    let style = TextStyle::new(16.0, CONTROL);
    let w = (16.0 + ui.measure(name, &style).min(300.0) + 12.0 + 17.0 + 16.0).max(200.0);
    let b = Rect::new(r.right() - w, r.center_y() - 24.0, w, 48.0);
    name_button(ui, b, name);
    let tile = Rect::new(b.x - 8.0 - 48.0, r.center_y() - 24.0, 48.0, 48.0);
    let inset = ui.theme.inset;
    ui.push(Step::Box { r: tile, radius: 12.0, fill: inset, ring: None });
    if let Some(mark) = &look.mark {
        let (w, h) = (mark.width as f32, mark.height as f32);
        let (x, y) = ((tile.center_x() - w / 2.0).round(), (tile.center_y() - h / 2.0).round());
        let clip = Rect::new(x, y, w, h);
        ui.push(Step::Image { image: mark.clone(), x: x as i32, y: y as i32, clip, radii: [0.0; 4], opacity: 1.0 });
    }

    let r = row(ui, Rect::new(bottom.x, bottom.y + 56.0, bottom.w, 56.0), "Accent color", None, false);
    let mut x = r.right() - (8.0 * 44.0 + 7.0 * 6.0);
    let accent = s.identity.accent;
    for (i, hex) in PALETTE.iter().enumerate() {
        let color = Color::hex(*hex);
        let sw = Rect::new(x, r.center_y() - 22.0, 44.0, 44.0);
        let t = ui.theme;
        if accent == Some(color) {
            // `0 0 0 2px surface, 0 0 0 4px ink`.
            ui.push(Step::Box { r: sw.inset(-4.0), radius: 16.0, fill: t.ink, ring: None });
            ui.push(Step::Box { r: sw.inset(-2.0), radius: 14.0, fill: t.surface, ring: None });
        }
        ui.push(Step::Box { r: sw, radius: 12.0, fill: color, ring: None });
        if accent == Some(color) {
            ui.push(Step::Icon { icon: Icon::Check, x: sw.x + 12.0, y: sw.y + 12.0, size: 20.0, color: CHECK });
        }
        ui.hit(sw.inset(-3.0), Action::Settings(Act::Accent(i)));
        x += 50.0;
    }
}

/// The name as a `.btn` with the pencil at its right (`justify-between`).
fn name_button(ui: &mut Ui<Action>, b: Rect, name: &str) {
    let action = Action::Settings(Act::EditName);
    let t = ui.theme;
    let fill = if ui.is_pressed(&action) { t.hover_2 } else { t.inset };
    let (line_strong, ink, ink_3) = (t.line_strong, t.ink, t.ink_3);
    ui.push(Step::Box { r: b, radius: 10.0, fill, ring: Some(crate::ui::step::Ring::outset(line_strong, 1.0)) });
    let style = TextStyle::new(16.0, CONTROL);
    let lh = widgets::lh(16.0);
    widgets::text_fit(ui, b.x + 16.0, b.center_y() - lh / 2.0, lh, name, style, ink, b.w - 16.0 - 12.0 - 17.0 - 16.0);
    ui.push(Step::Icon {
        icon: Icon::Pencil,
        x: b.right() - 16.0 - 17.0,
        y: b.center_y() - 8.5,
        size: 17.0,
        color: ink_3,
    });
    ui.hit(b, action);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(language: Language, scroll: f32) -> crate::ui::frame::Frame<Action> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/settings-screen.json");
        let (mut s, _) = crate::fixture::load(&path).unwrap();
        s.system.prefs.language = language;
        let look = Look::new(&s.identity);
        let fonts = crate::gfx::text::Fonts::new();
        let mut ui = Ui::new(&fonts, &look.theme, None).language(language);
        draw(&mut ui, &s, &look, &Local { screen_scroll: scroll, ..Local::default() });
        ui.finish()
    }

    #[test]
    fn brightness_steps() {
        assert_eq!(brightness_at(0.0), 50.0);
        assert_eq!(brightness_at(1.0), 100.0);
        assert_eq!(brightness_at(0.7), 85.0);
        assert_eq!(fraction(85.0), 0.7);
        assert_eq!(fraction(10.0), 0.0);
    }

    #[test]
    fn the_language_buttons_leave_the_brightness_slider_free() {
        for language in [Language::English, Language::Russian] {
            let frame = frame(language, 0.0);
            let (track, _) = frame.hits.iter().find(|(_, a)| *a == Action::Settings(Act::Brightness)).unwrap();
            let mut x = track.x;
            while x < track.right() {
                assert_eq!(
                    frame.hit_at(x, track.center_y()),
                    Some(Action::Settings(Act::Brightness)),
                    "{language:?} at x {x}"
                );
                x += 4.0;
            }
            for language in [Language::English, Language::Russian] {
                assert!(frame.hits.iter().any(|(_, a)| *a == Action::Settings(Act::Language(language))));
            }
        }
    }

    #[test]
    fn language_is_a_full_row_below_brightness() {
        for language in [Language::English, Language::Russian] {
            let frame = frame(language, 0.0);
            let brightness = frame.hits.iter().find(|(_, a)| *a == Action::Settings(Act::Brightness)).unwrap().0;
            for language in [Language::English, Language::Russian] {
                let button =
                    frame.hits.iter().find(|(_, a)| *a == Action::Settings(Act::Language(language))).unwrap().0;
                assert!(button.y >= brightness.bottom(), "{language:?} overlaps the brightness row");
            }
        }
    }

    #[test]
    fn screen_scroll_keeps_every_control_reachable_and_clipped() {
        let top = frame(Language::English, 0.0);
        let bottom = frame(Language::English, f32::MAX);
        let expected = [
            Action::Settings(Act::Brightness),
            Action::Settings(Act::Language(Language::English)),
            Action::Settings(Act::Language(Language::Russian)),
            Action::Settings(Act::Sleep(0)),
            Action::Settings(Act::Sleep(5)),
            Action::Settings(Act::Sleep(10)),
            Action::Settings(Act::Sleep(30)),
            Action::Settings(Act::SleepDuringPrint(true)),
            Action::Settings(Act::SaverPicker(true)),
            Action::Settings(Act::EditName),
        ];
        for action in expected {
            assert!(
                [top.hits.as_slice(), bottom.hits.as_slice()].into_iter().flatten().any(|(_, a)| *a == action),
                "{action:?} is unreachable"
            );
        }
        for accent in 0..PALETTE.len() {
            assert!(bottom.hits.iter().any(|(_, a)| *a == Action::Settings(Act::Accent(accent))));
        }
        for frame in [&top, &bottom] {
            assert!(frame.hits.iter().all(|(r, _)| {
                r.x >= viewport().x
                    && r.right() <= viewport().right()
                    && r.y >= viewport().y
                    && r.bottom() <= viewport().bottom()
            }));
        }
    }
}
