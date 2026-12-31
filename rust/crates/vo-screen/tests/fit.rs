//! Every screen fits the panel's screen: 800x480, and 800x453 on the Q2's 480x272 panel. No line of text runs off its
//! bottom edge, and no touch target lies past it.
use std::path::{Path, PathBuf};
use vo_screen::data::i18n::Language;
use vo_screen::fixture;
use vo_screen::gfx::geom::{screen_height, IRect, Scale};
use vo_screen::screens::{self, Look};
use vo_screen::ui::frame::Renderer;
use vo_screen::ui::step::Step;

const LANGUAGES: [Language; 6] = [
    Language::English,
    Language::Russian,
    Language::Hungarian,
    Language::Chinese,
    Language::Japanese,
    Language::French,
];

fn fixtures() -> Vec<PathBuf> {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
    let mut paths: Vec<PathBuf> = std::fs::read_dir(dir)
        .expect("fixtures")
        .map(|e| e.expect("entry").path())
        .filter(|p| p.extension().is_some_and(|e| e == "json"))
        .collect();
    paths.sort();
    paths
}

/// What runs off the bottom of the screen in one fixture and language: a line of text that the edge cuts through, or
/// a touch target that reaches past it.
fn overflow(path: &Path, language: Language, renderer: &Renderer) -> Vec<String> {
    let (mut state, view) = fixture::load(path).expect("fixture");
    state.system.prefs.language = language;
    let look = Look::new(&state.identity);
    let frame = screens::build(&state, &look, &view, &renderer.fonts, None);
    let bottom = screen_height();
    let mut out = Vec::new();
    for (i, item) in frame.items.iter().enumerate() {
        if let Step::Text { text, .. } = &item.step {
            // Text bounds hold the glyphs' ink and a pixel more each way.
            let (top, end) = (item.bounds.y as f32 + 1.0, (item.bounds.y + item.bounds.h) as f32 - 1.0);
            // A scrolling list's line that its mask below the viewport cuts off there is scrolled, not cut by the edge.
            let edge = IRect::new(item.bounds.x, bottom as i32 - 1, item.bounds.w, 1);
            let hidden = frame.items[i + 1..].iter().any(|later| later.step.opaque_over(&edge));
            if top < bottom && end > bottom + 0.5 && !hidden {
                out.push(format!("text {text:?} {top}..{end}"));
            }
        }
    }
    for (r, _) in &frame.hits {
        if r.y < bottom && r.bottom() > bottom + 0.5 {
            out.push(format!("touch target {r:?}"));
        }
    }
    out
}

#[test]
fn every_screen_fits_the_panels_screen() {
    let mut failures = Vec::new();
    for scale in [Scale::of_800x480(), Scale::of_480x272()] {
        let renderer = Renderer::with_scale(scale);
        for path in fixtures() {
            for language in LANGUAGES {
                let name = path.file_stem().unwrap().to_string_lossy();
                for what in overflow(&path, language, &renderer) {
                    failures.push(format!("{name} {language:?} at {}: {what}", scale.h));
                }
            }
        }
    }
    assert!(failures.is_empty(), "{} past the bottom edge:\n{}", failures.len(), failures.join("\n"));
}
