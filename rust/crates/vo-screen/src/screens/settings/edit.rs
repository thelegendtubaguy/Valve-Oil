//! The keyboard's screen (mockups `NameEdit` and `WifiJoin`): a back button and what's being edited in the top bar,
//! the field with the accent ring and a cursor, Show for a password, Save or Join, and the keyboard under them.

use super::{Act, Edit, Editing};
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::screens::Action;
use crate::ui::frame::Ui;
use crate::ui::keyboard;
use crate::ui::step::{Ring, Step};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, SEMIBOLD};

/// The top bar: back, and what's being edited (with the printer's refusal or the password's problem under it).
pub fn title(ui: &mut Ui<Action>, r: Rect, edit: &Edit) {
    let t = ui.theme;
    let (ink, bad) = (t.ink, t.bad);
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    widgets::button(
        ui,
        back,
        ButtonKind::Plain,
        Label::new(ui.tr(""), 16.0).icon(Icon::ArrowLeft, 20.0),
        Action::Settings(Act::Back),
        true,
    );
    let x = back.right() + 8.0;
    let w = r.right() - x;
    let heading = match &edit.what {
        Editing::Name => ui.tr("Printer name").to_string(),
        Editing::Address => ui.tr("Add by address").to_string(),
        Editing::ItemName { printer, .. } => match ui.locale() {
            crate::data::i18n::Language::English => format!("New name for {printer}'s"),
            crate::data::i18n::Language::French => format!("Nouveau nom pour celui de {printer}"),
            crate::data::i18n::Language::Hungarian => format!("Új név a másiknak ({printer})"),
            crate::data::i18n::Language::Russian => format!("Новое имя для элемента с {printer}"),
            crate::data::i18n::Language::Chinese => format!("{printer} 上那一项的新名称"),
            crate::data::i18n::Language::Japanese => format!("{printer} 側の新しい名前"),
        },
        Editing::Password { ssid } => match ui.locale() {
            crate::data::i18n::Language::Hungarian => format!("Kapcsolódás · {ssid}"),
            crate::data::i18n::Language::English => format!("Join {ssid}"),
            crate::data::i18n::Language::French => format!("Rejoindre {ssid}"),
            crate::data::i18n::Language::Russian => format!("Подключение к {ssid}"),
            crate::data::i18n::Language::Chinese => format!("加入 {ssid}"),
            crate::data::i18n::Language::Japanese => format!("{ssid} に接続"),
        },
    };
    if edit.message.is_empty() {
        widgets::text_fit(ui, x, r.center_y() - lh(19.0) / 2.0, lh(19.0), &heading, TextStyle::new(19.0, BOLD), ink, w);
    } else {
        let top = r.center_y() - (17.0 * 1.25 + lh(13.5)) / 2.0;
        widgets::text_fit(ui, x, top, 17.0 * 1.25, &heading, TextStyle::new(17.0, BOLD), ink, w);
        let style = TextStyle::new(13.5, 400);
        widgets::text_fit(ui, x, top + 17.0 * 1.25, lh(13.5), &edit.message, style, bad, w);
    }
}

/// What the field shows: the text, or a bullet for each character of a hidden password.
pub fn shown_text(edit: &Edit) -> String {
    match edit.what {
        Editing::Password { .. } if !edit.show => "•".repeat(edit.keys.text.chars().count()),
        _ => edit.keys.text.clone(),
    }
}

pub fn draw(ui: &mut Ui<Action>, s: &State, edit: &Edit) {
    let c = content();
    let t = ui.theme;
    let (inset, accent, accent_ink, ink, ink_3) = (t.inset, t.accent, t.accent_ink, t.ink, t.ink_3);
    let secret = matches!(edit.what, Editing::Password { .. });
    let label = ui.tr(match edit.what {
        Editing::Password { .. } => "Join",
        Editing::Address => "Pair",
        _ => "Save",
    });
    let done_w = (ui.measure(label, &TextStyle::new(17.0, widgets::CONTROL)) + 32.0).max(110.0);
    let field_row = Rect::new(c.x, c.y, c.w, 52.0);
    let done = Rect::new(field_row.right() - done_w, field_row.y, done_w, 52.0);
    let mut field_right = done.x - 8.0;
    if secret {
        let eye = Rect::new(field_right - 56.0, field_row.y, 56.0, 52.0);
        let icon = if edit.show { Icon::EyeOff } else { Icon::Eye };
        widgets::button(
            ui,
            eye,
            ButtonKind::Plain,
            Label::new(ui.tr(""), 16.0).icon(icon, 20.0),
            Action::Settings(Act::Eye),
            true,
        );
        field_right = eye.x - 8.0;
    }
    let field = Rect::new(field_row.x, field_row.y, field_right - field_row.x, 52.0);
    ui.push(Step::Box { r: field, radius: 12.0, fill: inset, ring: Some(Ring::inset(accent, 1.5)) });
    let style = TextStyle::new(21.0, SEMIBOLD);
    let room = field.w - 32.0 - 6.0;
    let mut text = shown_text(edit);
    // The end of a long text, where the cursor is.
    while !text.is_empty() && ui.measure(&text, &style) > room {
        text.remove(0);
    }
    let top = field.center_y() - lh(21.0) / 2.0;
    let w = widgets::text(ui, field.x + 16.0, top, lh(21.0), &text, style, ink);
    if text.is_empty() && edit.what == Editing::Name && !s.identity.model.is_empty() {
        // Without a name, the printer is called by its model, as VO UI's placeholder shows.
        widgets::text_fit(ui, field.x + 16.0 + 4.0, top, lh(21.0), &s.identity.model, style, ink_3, room);
    }
    ui.push(Step::Box {
        r: Rect::new(field.x + 16.0 + w + 1.0, field.center_y() - 12.0, 2.0, 24.0),
        radius: 1.0,
        fill: accent_ink,
        ring: None,
    });
    let pending = (s.system.network.join_pending && secret) || (s.peers_sending && edit.what == Editing::Address);
    widgets::button(ui, done, ButtonKind::Primary, Label::new(label, 17.0), Action::Settings(Act::Done), !pending);

    let keys = Rect::new(c.x, field_row.bottom() + 10.0, c.w, c.bottom() - field_row.bottom() - 10.0);
    keyboard::keyboard(ui, keys, &edit.keys, |k| Action::Settings(Act::Key(k)));
}
