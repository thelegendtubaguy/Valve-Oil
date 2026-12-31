//! Home says why a print paused and offers Resume for every reason VO UI words, wherever the print paused.
use serde_json::{json, Value};
use std::path::Path;
use vo_screen::fixture;
use vo_screen::screens::{self, Action, Look};
use vo_screen::ui::frame::Renderer;
use vo_screen::ui::step::Step;

const VO_UI: &str = include_str!("../../../../ui/src/state/pause-reason.ts");
const VO_UI_TEXT: &str = include_str!("../../../../ui/src/i18n/locales/en/home.json");

/// VO UI's `CARD_REASONS`.
fn reasons() -> Vec<&'static str> {
    let list = VO_UI.split("CARD_REASONS = [").nth(1).and_then(|s| s.split(']').next()).expect("CARD_REASONS");
    let reasons: Vec<&str> = list.split('\'').skip(1).step_by(2).collect();
    assert!(reasons.contains(&"z_offset"), "{reasons:?}");
    reasons
}

/// Home's text and whether it has Resume, for a print paused for `reason` in the state `fixture` holds.
fn home(fixture: &str, reason: &str, error: &str, renderer: &Renderer) -> (Vec<String>, bool) {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(fixture);
    let (mut state, view) = fixture::load(&path).expect("fixture");
    let step = if reason == "box_step" { "BOX_LOAD" } else { "" };
    state.printer.merge(&json!({
        "print_stats": {"state": "paused"},
        "vo_pause_timeout": {"resuming": false},
        "vo_load_alert": {"waiting": false, "pause": {"reason": reason, "step": step, "error": error, "since": 1.0}},
    }));
    let frame = screens::build(&state, &Look::new(&state.identity), &view, &renderer.fonts, None);
    let text = frame.items.iter().filter_map(|item| match &item.step {
        Step::Text { text, .. } => Some(text.to_string()),
        _ => None,
    });
    (text.collect(), frame.hits.iter().any(|(_, action)| matches!(action, Action::Resume)))
}

#[test]
fn every_reason_shows_with_resume() {
    let renderer = Renderer::default();
    let words: Value = serde_json::from_str(VO_UI_TEXT).expect("home.json");
    for fixture in ["printing.json", "print-start.json"] {
        for reason in reasons() {
            let title = words["pause_reason"][reason]["title"].as_str().expect("VO UI's title");
            let (text, resume) = home(fixture, reason, "", &renderer);
            assert!(text.iter().any(|t| t == title), "{fixture}, {reason}: no {title:?} in {text:?}");
            assert!(resume, "{fixture}, {reason}: no Resume");
        }
    }
}

#[test]
fn an_unmeasured_z_offset_says_why() {
    let why = "The plate has no free spot for the test line.";
    let (text, _) = home("print-start.json", "z_offset", why, &Renderer::default());
    assert!(text.iter().any(|t| t == why), "{text:?}");
}
