//! A Box slot ran out and its print has ended with the rest of its filament in the toolhead (`vo_box_motion.run_out`),
//! where the Box can't pull it back: a card over the content asks whether to purge it at the chute or leave it. Klipper
//! keeps the answer, so it closes here and in Valve Oil UI, and Purge the rest stays on the slot.

use super::blank_tag;
use super::{Action, View};
use crate::data::box_model as model;
use crate::data::i18n::Language;
use crate::data::printer::Klippy;
use crate::data::qbox::slot_label;
use crate::data::state::State;
use crate::gfx::icons::Icon;
use crate::ui::frame::Ui;
use crate::ui::widgets::{ButtonKind, Label};

pub const BODY: &str = "The rest of its filament is still in the toolhead, and the Box can’t pull it back. Purging pushes it out at the waste chute. That can take 15 minutes.";
pub const PURGE: &str = "Purge the rest";
pub const LEAVE: &str = "Leave it";

/// What a touch on the card asks.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Act {
    Purge(usize),
    Leave,
    /// Anywhere else on the card or under it.
    Covered,
}

/// The slot to ask about, while Klipper is ready and nothing else asks.
pub fn shown(s: &State, view: &View) -> Option<usize> {
    if !s.connected || s.printer.klippy != Klippy::Ready || view.standby || view.dialog.is_some() {
        return None;
    }
    let (slot, _) = model::run_out(&s.printer).filter(|(_, ask)| *ask)?;
    blank_tag::shown(s, view).is_none().then_some(slot)
}

pub fn title(slot: usize, language: Language) -> String {
    let label = slot_label(slot);
    match language {
        Language::English => format!("{label} ran out"),
        Language::Russian => format!("Филамент в {label} закончился"),
        Language::Hungarian => format!("Elfogyott a szál · {label}"),
        Language::Chinese => format!("{label} 的耗材已用完"),
        Language::Japanese => format!("{label} のフィラメントがなくなりました"),
        Language::French => format!("{label} est épuisé"),
    }
}

pub fn draw(ui: &mut Ui<Action>, slot: usize) {
    ui.hit(blank_tag::area(), Action::RunOut(Act::Covered));
    let title = title(slot, ui.locale());
    let (leave, purge) = (ui.tr(LEAVE), ui.tr(PURGE));
    blank_tag::card(
        ui,
        Icon::Droplets,
        &title,
        BODY,
        &[
            (ButtonKind::Plain, Label::new(leave, 16.0), Action::RunOut(Act::Leave), true),
            (ButtonKind::Primary, Label::new(purge, 16.0), Action::RunOut(Act::Purge(slot)), true),
        ],
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::screens::qbox::{act, BoxAction, Effect};
    use crate::screens::Dialog;
    use serde_json::json;
    use std::path::Path;

    fn load() -> (State, View) {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/box-run-out.json");
        crate::fixture::load(&path).unwrap()
    }

    #[test]
    fn asks_until_klipper_has_an_answer_and_keeps_the_button() {
        let (mut s, mut v) = load();
        assert_eq!(shown(&s, &v), Some(1));
        assert_eq!(shown(&s, &View { dialog: Some(Dialog::Estop), ..v.clone() }), None);
        for ask in [true, false] {
            s.printer.merge(&json!({"vo_box_motion": {"run_out": {"slot": 1, "ask": ask}}}));
            assert_eq!(shown(&s, &v).is_some(), ask);
            let b = model::derive(&s);
            let slot = b.slot(1).unwrap().clone();
            let purge = model::Shown { purge: true, ..Default::default() };
            assert_eq!(model::shown_buttons(&b, &slot), purge, "the slot is empty, and nothing pulls the rest back");
        }
        let effects = act(&mut v, &mut s, BoxAction::PurgeRest(1));
        assert!(matches!(&effects[..], [Effect::Box(BoxAction::PurgeRest(1), _)]), "{effects:?}");
        s.printer.merge(&json!({"vo_box_motion": {"run_out": null}}));
        assert_eq!(shown(&s, &v), None);
        assert!(act(&mut v, &mut s, BoxAction::PurgeRest(1)).is_empty());
    }

    #[test]
    fn a_new_spool_in_the_slot_adds_load() {
        let (mut s, _) = load();
        s.printer.merge(&json!({"box_stepper slot1": {"runout_button": 0}}));
        let b = model::derive(&s);
        let shown = model::shown_buttons(&b, b.slot(1).unwrap());
        assert_eq!(shown, model::Shown { load: true, purge: true, ..Default::default() });
        assert!(model::slot_actions(&b, b.slot(1).unwrap()).load);
        assert_eq!(model::rfid_hint(&b, Language::English), "Purge the rest of 1B to read the tag.");
    }

    #[test]
    fn the_purge_says_how_much_came_out() {
        let (mut s, _) = load();
        s.printer.merge(&json!({"vo_box_motion": {"run_out": {"slot": 1, "ask": false}, "task": {"flow_id": 14,
            "current_queue": ["BOX_PURGE"], "current_step": "BOX_PURGE", "active_slot": 1, "purged": 300.0}}}));
        assert_eq!(model::derive(&s).task_text.as_deref(), Some("Purging the rest, 300 mm so far"));
    }
}
