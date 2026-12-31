//! The app's side of the hotend choice (`screens::hotend`).

use super::App;
use crate::data::hotends;
use crate::panel::touch::Gesture;
use crate::screens::hotend::{self, Act, Adding, HotendView};
use crate::screens::Dialog;

impl App {
    /// A drag while the choice shows scrolls its list, and nothing under it. Returns whether the choice took the gesture.
    pub(super) fn hotend_gesture(&mut self, g: &Gesture) -> bool {
        if !hotend::shown(&self.state, &self.view.hotend) || self.view.dialog.is_some() {
            return false;
        }
        match *g {
            Gesture::Press(..) => self.view.hotend.drag_from = Some(self.view.hotend.top),
            Gesture::Drag { from, to } => {
                self.dirty |= hotend::drag(&self.state, &mut self.view.hotend, from, to);
                self.dirty |= self.pressed.take().is_some();
                return true;
            }
            _ => {}
        }
        false
    }

    /// The choice ends with what it was opened over: another tab, or Klipper's own page.
    pub(super) fn hotend_tick(&mut self) {
        let view = &self.view.hotend;
        if view.open && (view.tab != self.view.tab || !hotend::shown(&self.state, view)) {
            self.view.hotend = HotendView::default();
            self.dirty = true;
        }
    }

    pub(super) fn hotend_act(&mut self, act: Act) {
        self.dirty = true;
        let free = hotends::free(&self.state);
        let view = &mut self.view.hotend;
        match act {
            Act::Open(size) if free => {
                let tab = self.view.tab;
                *view = HotendView { open: true, tab, offered: (size * 100.0).round() as u32, ..HotendView::default() };
            }
            Act::Close => *view = HotendView::default(),
            Act::Choose(id) if free => {
                *view = HotendView::default();
                if self.state.printer.text(crate::data::measured::OBJECT, "hotend") != id {
                    self.send(hotends::choose(&id));
                }
            }
            Act::Add(open) => view.adding = open.then(|| Adding::new("", view.offered)),
            Act::Key(key) => {
                if let Some(adding) = view.adding.as_mut() {
                    adding.keys.press(key);
                }
            }
            Act::Step(up) => {
                if let Some(adding) = view.adding.as_mut() {
                    adding.step(up);
                }
            }
            Act::Done if free => {
                if let Some(adding) = view.adding.take_if(|a| !a.keys.text.trim().is_empty()) {
                    *view = HotendView::default();
                    let (p, language) = (&self.state.printer, self.state.language());
                    self.send(hotends::add(p, language, &adding.keys.text, adding.size));
                }
            }
            Act::AskRemove(name) if hotends::remove(&self.state, &name).is_some() => {
                self.view.dialog = Some(Dialog::RemoveHotend(name));
            }
            Act::Remove(name) => {
                self.view.dialog = None;
                if let Some(call) = hotends::remove(&self.state, &name) {
                    self.send(call);
                }
            }
            Act::Open(_) | Act::Choose(_) | Act::Done | Act::AskRemove(_) | Act::Nothing => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::super::Req;
    use super::*;
    use crate::data::measured::OBJECT;
    use crate::screens::{Action, Tab};
    use crate::ui::keyboard::Key;
    use serde_json::json;
    use std::path::Path;
    use std::time::Instant;

    fn opened(fixture: &str) -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(&Path::new("tests/fixtures").join(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app.draw(Instant::now());
        app
    }

    fn sent(app: &App) -> usize {
        app.pending.values().filter(|r| matches!(r, Req::Action)).count()
    }

    fn act(app: &mut App, act: Act) {
        app.act(Action::Hotend(act));
        app.draw(Instant::now());
    }

    fn offered(app: &App, act: &Act) -> bool {
        app.hits.iter().any(|(_, a)| *a == Action::Hotend(act.clone()))
    }

    #[test]
    fn one_touch_chooses_and_closes() {
        for (id, sends) in [("bimetal-0.6", 1), ("bimetal-0.4", 0)] {
            let mut app = opened("hotend.json");
            act(&mut app, Act::Choose(id.into()));
            assert_eq!((sent(&app), app.view.hotend.open), (sends, false), "{id}");
        }
    }

    #[test]
    fn a_hotend_is_added_once_it_has_a_name() {
        let mut app = opened("hotend.json");
        act(&mut app, Act::Open(0.6));
        act(&mut app, Act::Add(true));
        assert!(!offered(&app, &Act::Done));
        act(&mut app, Act::Done);
        act(&mut app, Act::Key(Key::Space));
        act(&mut app, Act::Done);
        assert_eq!(sent(&app), 0);
        assert_eq!(app.view.hotend.adding.as_ref().unwrap().size, 60, "the file's nozzle size is offered");
        act(&mut app, Act::Key(Key::Char('x')));
        act(&mut app, Act::Step(false));
        assert_eq!(app.view.hotend.adding.as_ref().unwrap().size, 55);
        act(&mut app, Act::Done);
        assert_eq!((sent(&app), app.view.hotend.open), (1, false));
    }

    #[test]
    fn removing_asks_first_and_leaves_the_fitted_one() {
        let mut app = opened("hotend.json");
        let ask = Act::AskRemove("Maker HF".into());
        assert!(offered(&app, &ask) && !offered(&app, &Act::AskRemove("Bimetal".into())));
        act(&mut app, ask.clone());
        assert_eq!(sent(&app), 0);
        act(&mut app, Act::Remove("Maker HF".into()));
        assert_eq!((sent(&app), app.view.dialog.is_none(), app.view.hotend.open), (1, true, true));
        app.state.printer.merge(&json!({OBJECT: {"hotend": "own1"}}));
        app.draw(Instant::now());
        assert!(!offered(&app, &ask));
    }

    #[test]
    fn a_long_list_scrolls_and_nothing_under_it_does() {
        let mut app = opened("hotend-many.json");
        app.view.settings.pane_scroll = 0.0;
        for (to, top) in [(20.0, 2), (460.0, 0)] {
            app.gestured(Gesture::Press(300.0, 240.0));
            app.gestured(Gesture::Drag { from: (300.0, 240.0), to: (300.0, to) });
            app.gestured(Gesture::Release);
            assert_eq!(app.view.hotend.top, top);
        }
        assert_eq!((app.view.settings.pane_scroll, sent(&app)), (0.0, 0));
    }

    #[test]
    fn it_waits_for_a_measurement_and_leaves_with_klipper_or_the_page() {
        let mut app = opened("hotend.json");
        let choose = Act::Choose("bimetal-0.6".into());
        app.state.printer.merge(&json!({OBJECT: {"running": true}}));
        app.draw(Instant::now());
        assert!(!offered(&app, &choose) && offered(&app, &Act::Close));
        act(&mut app, choose.clone());
        assert_eq!((sent(&app), app.view.hotend.open), (0, true));
        app.act(Action::Tab(Tab::Home));
        assert!(!app.view.hotend.open);

        let mut app = opened("hotend.json");
        app.state.printer.klippy = crate::data::printer::Klippy::Shutdown;
        app.draw(Instant::now());
        assert!(!offered(&app, &choose));
        app.system_tick(Instant::now());
        app.state.printer.klippy = crate::data::printer::Klippy::Ready;
        app.draw(Instant::now());
        assert!(!app.view.hotend.open && !offered(&app, &choose), "it doesn't come back with Klipper");

        let mut app = opened("hotend.json");
        app.system_tick(Instant::now());
        assert!(app.view.hotend.open);
        app.view.tab = Tab::Home;
        app.system_tick(Instant::now());
        assert!(!app.view.hotend.open, "a print that starts shows Home");
    }
}
