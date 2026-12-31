//! A spool of a Spoolman server, opened on the Spools tab: what's left on it, which can be set, where it is, and when it
//! was used. Everything else about it is changed in Spoolman. VO UI's `ServerSpoolPage` does the same.

use super::library::{header, GAP, HEAD_H};
use super::spool::{self, SpoolAct, SpoolPage};
use crate::data::format;
use crate::data::spoolman::Spool;
use crate::data::state::State;
use crate::gfx::geom::Rect;
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::screens::{settings, Action};
use crate::ui::frame::Ui;
use crate::ui::widgets::{self, lh, REGULAR};

const ROW_H: f32 = 60.0;

pub fn draw(ui: &mut Ui<Action>, s: &State, p: &SpoolPage, sp: &Spool) {
    let (head, rest) = content().split_top(HEAD_H, GAP);
    header(ui, s, p, head, Some(sp));
    let language = s.language();
    let used = |at: Option<f64>| at.map(|at| format::ago(at, s.now, language));
    let never = ui.tr("Never used").to_string();
    let (left, of) = spool::amounts(sp, language);
    let left = [Some(left), of].into_iter().flatten().collect::<Vec<_>>().join(" ");
    let mut rows = vec![("Left", left)];
    rows.extend(sp.location.clone().map(|at| ("Location", at)));
    rows.extend(used(sp.first_used).map(|at| ("First used", at)));
    rows.push(("Last used", used(sp.last_used).unwrap_or(never)));
    widgets::card(ui, rest.split_top(rows.len() as f32 * ROW_H, 0.0).0);
    for (i, (name, value)) in rows.iter().enumerate() {
        let r = Rect::new(rest.x, rest.y + i as f32 * ROW_H, rest.w, ROW_H);
        let inner = settings::row(ui, r, name, None, i == 0);
        // Without Spoolman what was last read shows, and Spoolman takes what's left only with a starting weight.
        if i == 0 && sp.weighable() && s.connected {
            ui.hit(r, SpoolAct::Weigh(sp.id).into());
            settings::open_button(ui, inner.right(), inner.center_y(), value, SpoolAct::Weigh(sp.id).into(), true);
            continue;
        }
        let style = TextStyle::new(17.0, REGULAR);
        let text = ui.fit(value, &style, inner.w * 0.6);
        let y = inner.center_y() - lh(17.0) / 2.0;
        widgets::text_right(ui, inner.right(), y, lh(17.0), &text, style, ui.theme.ink_2);
    }
}
