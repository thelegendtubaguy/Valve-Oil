//! The app's side of what's queued on paired printers (`screens::other_queues`). Their queues are read while a page shows
//! them, and again when one of them changes, and are let go after. Pictures are read one at a time, only for the prints on
//! the screen, since each comes from the other printer. A take is the pairing service's work: it says how far it is with
//! its state, and once Klipper has the print, Home shows it.

use super::peers::{fetch, picture, Call, Reply};
use super::App;
use crate::data::other_queues::{self, From, Picture};
use crate::data::peers::{Stage, Take};
use crate::data::print_queue;
use crate::data::qbox;
use crate::gfx::image::Image;
use crate::screens::other_queues as screen;
use crate::screens::print_setup::{self, Setup};
use crate::screens::queue::QueueAct;
use crate::screens::{Action, Tab};
use crate::ui::toast::Toast;
use serde_json::json;
use std::collections::HashSet;
use std::rc::Rc;
use std::time::{Duration, Instant};

/// How long after the queues couldn't be read they're asked for again.
const READ_AGAIN: Duration = Duration::from_secs(5);

#[derive(Default)]
pub(super) struct Work {
    /// The queues read or being read, as [`other_queues::revisions`] has them.
    asked: Vec<(String, String)>,
    /// The last read, whose answer counts.
    run: u64,
    reading: bool,
    failed_at: Option<Instant>,
    /// The picture being read, and those that couldn't be.
    picture: Option<Picture>,
    failed: HashSet<Picture>,
}

impl App {
    /// Before a frame: reads the queues the page is about to show and their pictures, and lets go of what it doesn't.
    pub(super) fn others_fetch(&mut self) {
        let peers = self.state.peers.as_ref().filter(|_| screen::shows(&self.state, &self.view));
        let want = peers.map(other_queues::revisions).unwrap_or_default();
        let rested = self.others.failed_at.is_none_or(|at| at.elapsed() >= READ_AGAIN);
        if want.is_empty() {
            if !self.others.asked.is_empty() {
                self.others = Work { run: self.others.run + 1, picture: self.others.picture.take(), ..Work::default() };
                self.state.others.queues = Vec::new();
            }
        } else if !self.others.reading && (want != self.others.asked || self.others.failed_at.is_some()) && rested {
            self.others.asked = want;
            self.others.reading = true;
            self.others.failed_at = None;
            self.others.failed.clear();
            self.others.run += 1;
            let run = self.others.run;
            self.peers_thread(move || Reply::Queues(run, fetch("v1/queue")), Reply::Queues(run, Err(String::new())));
        }
        self.others_pictures();
    }

    /// Keeps the pictures on the screen, and reads the next that isn't there.
    fn others_pictures(&mut self) {
        let want = screen::pictures(&self.state, &self.view);
        self.state.others.pictures.retain(|key, _| want.contains(key));
        if self.others.picture.is_some() {
            return;
        }
        let missing =
            |key: &Picture| !self.state.others.pictures.contains_key(key) && !self.others.failed.contains(key);
        let Some(key) = want.into_iter().find(missing) else { return };
        self.others.picture = Some(key.clone());
        let failed = Reply::Picture(key.clone(), None);
        self.peers_thread(
            move || {
                let image = picture(&key);
                Reply::Picture(key, image)
            },
            failed,
        );
    }

    pub(super) fn others_read(&mut self, run: u64, queues: Result<Vec<other_queues::OtherQueue>, String>) {
        if run != self.others.run {
            return;
        }
        self.others.reading = false;
        match queues {
            Ok(queues) => {
                self.state.others.queues = queues;
                // Home has the last print's picture smaller beside them.
                self.queue_fetch();
            }
            Err(_) => self.others.failed_at = Some(Instant::now()),
        }
    }

    pub(super) fn others_picture(&mut self, key: Picture, image: Option<Image>) {
        self.others.picture = None;
        match image {
            Some(image) => {
                self.state.others.pictures.insert(key, Rc::new(image));
            }
            None => {
                self.others.failed.insert(key);
            }
        }
    }

    /// The print options for another printer's print, from what its queue says of it.
    pub(super) fn print_here(&mut self, printer: &str, id: &str) {
        let found = other_queues::offered(&self.state).into_iter().find(|(p, _)| p.printer.id == printer);
        let from = found.and_then(|(p, prints)| {
            let print = prints.iter().find(|print| print.id == id)?.clone();
            Some(From { printer: printer.to_string(), name: p.printer.name.clone(), print })
        });
        let Some(from) = from else { return };
        let back = std::mem::replace(&mut self.view.tab, Tab::Files);
        self.leave_print_pages();
        let file = from.print.file.clone();
        self.view.setup = Some(Setup { from: back, other: Some(Rc::new(from)), ..Setup::new(&file) });
        self.ask_mesh_profiles();
    }

    /// Matches the slots of another printer's print once the Box's filaments are known.
    pub(super) fn others_match(&mut self) {
        let Some(setup) = self.view.setup.as_mut().filter(|setup| !setup.matched) else { return };
        let Some(from) = setup.other.clone().filter(|_| !self.loading.contains("filament-list")) else { return };
        let held = qbox::derive(&self.state.printer);
        setup.mapping = if held.box_count > 0 { from.print.match_slots(&held.slots) } else { Default::default() };
        setup.matched = true;
    }

    /// The options' start button: the plate is clear, and the pairing service brings the print here and starts it.
    pub(super) fn take_start(&mut self) {
        let Some(setup) = self.view.setup.as_ref() else { return };
        let info = print_setup::info(&self.state, setup);
        let Some(from) = setup.other.as_ref().filter(|_| info.can_start) else { return };
        let plate = print_queue::queue(&self.state.printer).map(|q| q.plate).unwrap_or_default();
        let body = other_queues::take(from, print_setup::take_choices(&info, setup), &plate);
        if let Some(setup) = self.view.setup.as_mut() {
            setup.starting = true;
            setup.error = None;
        }
        self.peers_call(Call::Take, "POST", "v1/queue/take".into(), body);
    }

    /// The service didn't take it, and says why.
    pub(super) fn take_refused(&mut self, why: String) {
        match self.view.setup.as_mut().filter(|setup| setup.other.is_some()) {
            Some(setup) => {
                setup.starting = false;
                setup.error = Some(why);
                // The reason stands at the column's top.
                setup.scroll = 0.0;
            }
            None => self.toast(Toast::error(why, Instant::now())),
        }
    }

    pub(super) fn take_act(&mut self, act: &QueueAct) {
        let Some(take) = self.state.peers.as_ref().and_then(|peers| peers.take.clone()) else { return };
        if std::mem::replace(&mut self.view.queue.take_sent, true) {
            return;
        }
        if *act == QueueAct::StopTake {
            return self.peers_call(Call::TakeEnd, "POST", "v1/queue/cancel".into(), json!({}));
        }
        self.peers_call(Call::TakeEnd, "POST", "v1/queue/dismiss".into(), json!({}));
        if take.gone() && self.view.setup.as_ref().is_some_and(|setup| setup.other.is_some()) {
            self.act(Action::Files(crate::screens::files::FilesAction::Back));
        }
    }

    /// The service's state had another take than before.
    pub(super) fn take_changed(&mut self, before: Option<Take>) {
        let take = self.state.peers.as_ref().and_then(|peers| peers.take.clone());
        if take == before {
            return;
        }
        let stage = |take: &Option<Take>| take.as_ref().map(|take| take.stage);
        if stage(&take) != stage(&before) {
            self.view.queue.take_sent = false;
            if let Some(setup) = self.view.setup.as_mut().filter(|setup| setup.other.is_some()) {
                setup.starting = false;
            }
        }
        self.dirty |= matches!(self.view.tab, Tab::Home | Tab::Files) && !self.view.standby;
        // A print that started here first has Home, so its page keeps its buttons.
        let failed = take.filter(|take| take.stage == Stage::Failed && self.state.printer.job_active());
        if let Some(take) = failed.filter(|_| !self.view.standby) {
            self.toast(Toast::error(take.why(self.state.language()), Instant::now()));
        }
    }

    /// After each status: once a print runs or waits for the timelapse, another printer's print options have no use, and
    /// Home shows what started.
    pub(super) fn take_status(&mut self) {
        let p = &self.state.printer;
        let busy = p.job_active() || print_queue::queue(p).is_some_and(|q| q.waiting.is_some());
        if busy && self.view.setup.as_ref().is_some_and(|setup| setup.other.is_some()) {
            self.act(Action::Tab(Tab::Home));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use crate::data::qbox::EXTERNAL_SLOT;
    use crate::panel::touch::Gesture;
    use crate::screens::files::{FilesAction, FilesTab};
    use serde_json::Value;
    use std::path::Path;

    const GARAGE: &str = "5c1f7a52-0a51-4a47-9a3e-111111111111";

    fn load(name: &str) -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(Path::new(&format!("tests/fixtures/{name}.json"))).unwrap();
        (app.state, app.view) = (state, view);
        app
    }

    fn fixture(name: &str) -> Value {
        serde_json::from_str(&std::fs::read_to_string(format!("tests/fixtures/{name}.json")).unwrap()).unwrap()
    }

    /// The pairing service says `change` to its state in `name`.
    fn says(app: &mut App, name: &str, change: impl FnOnce(&mut Value)) {
        let mut peers = fixture(name)["peers"].clone();
        change(&mut peers);
        app.peers_state(Some(peers));
    }

    fn take(stage: &str, reason: &str) -> Value {
        json!({"name": "Garage Max 4", "file": "planter_ribbed.gcode", "stage": stage, "progress": 0.5, "reason": reason, "message": ""})
    }

    fn setup(app: &App) -> &Setup {
        app.view.setup.as_ref().unwrap()
    }

    /// The options for the first print, with the queues as the service answers them.
    fn options() -> App {
        let mut app = load("queue-others-only");
        app.act(Action::Queue(QueueAct::PrintHere(GARAGE.into(), "p1".into())));
        app.files_fetch();
        app
    }

    #[test]
    fn queues_are_read_while_a_page_shows_them_and_again_when_one_changes() {
        let mut app = load("queue-others-only");
        let answer = app.state.others.queues.clone();
        app.state.others.queues.clear();
        app.others_fetch();
        let run = app.others.run;
        assert!(app.others.reading);
        app.others_fetch();
        assert_eq!(app.others.run, run, "one read at a time");
        app.peers_reply(Reply::Queues(run, Ok(answer.clone())));
        app.others_fetch();
        assert_eq!((app.others.run, app.state.others.queues.len()), (run, 2));

        says(&mut app, "queue-others-only", |v| v["printers"][0]["progress"] = json!(0.9));
        app.others_fetch();
        assert_eq!(app.others.run, run, "its progress changes nothing in the queue");
        says(&mut app, "queue-others-only", |v| v["printers"][0]["queue"]["rev"] = json!("r2"));
        app.others_fetch();
        assert_eq!(app.others.run, run + 1);
        app.peers_reply(Reply::Queues(run, Ok(vec![])));
        assert_eq!(app.state.others.queues.len(), 2, "a late answer to the read before");
        app.peers_reply(Reply::Queues(run + 1, Err(String::new())));
        app.others_fetch();
        assert_eq!(app.others.run, run + 1, "not at once after it failed");
        app.others.failed_at = Instant::now().checked_sub(READ_AGAIN);
        app.others_fetch();
        assert_eq!(app.others.run, run + 2);

        app.act(Action::Files(FilesAction::Tab(FilesTab::Folders)));
        app.others_fetch();
        assert!(app.state.others.queues.is_empty() && app.state.others.pictures.is_empty());
        app.peers_reply(Reply::Queues(run + 2, Ok(answer)));
        assert!(app.state.others.queues.is_empty(), "its answer comes to a page that was left");
    }

    #[test]
    fn nothing_is_read_during_a_print_or_asleep_or_with_prints_of_its_own_on_home() {
        let reads = |app: &mut App| {
            app.state.others.queues.clear();
            app.others_fetch();
            std::mem::take(&mut app.others).reading
        };
        let mut app = load("home-others");
        assert!(reads(&mut app));
        app.view.standby = true;
        assert!(!reads(&mut app));
        app.view.standby = false;
        app.state.printer.merge(&json!({"print_stats": {"state": "paused"}}));
        assert!(!reads(&mut app));
        let mut app = load("queue-others");
        assert!(reads(&mut app));
        app.view.tab = Tab::Home;
        assert!(!reads(&mut app), "its own next print has the place");
    }

    #[test]
    fn only_the_pictures_on_the_screen_are_kept() {
        let mut app = load("queue-others");
        let shown = |app: &App| {
            let mut all: Vec<String> = app.state.others.pictures.keys().map(|(_, id, _)| id.clone()).collect();
            all.sort();
            all
        };
        app.others_fetch();
        assert_eq!(shown(&app), ["p1", "p2", "w1"]);
        let missing = ("x".to_string(), "p1".to_string(), 46);
        app.peers_reply(Reply::Picture(missing, None));
        app.act(Action::Queue(QueueAct::PrintHere(GARAGE.into(), "p1".into())));
        app.others_fetch();
        assert!(shown(&app).is_empty(), "the options draw it larger");
        assert_eq!(app.others.picture, Some((GARAGE.into(), "p1".into(), print_setup::THUMB)));
    }

    #[test]
    fn print_here_sends_the_slots_and_the_plates_word_once() {
        let mut app = options();
        assert_eq!((setup(&app).from, app.view.tab), (Tab::Files, Tab::Files));
        assert!(setup(&app).matched && setup(&app).mapping.is_empty(), "no green PLA is loaded");
        app.act(Action::Files(FilesAction::Start));
        assert_eq!(app.peers.sent, None, "the operator has to pick");
        app.act(Action::Files(FilesAction::Slot(0, 1)));
        app.act(Action::Files(FilesAction::PolarCooler(true)));
        app.act(Action::Files(FilesAction::Start));
        let body = json!({"printer": GARAGE, "id": "p1", "file": "planter_ribbed.gcode", "plate": "9f3a11c2", "slots": {"0": 1}, "mesh_profile": null, "polar_cooler": 1});
        assert_eq!(app.peers.sent.take(), Some(("v1/queue/take".into(), body)));
        app.act(Action::Files(FilesAction::Start));
        assert_eq!(app.peers.sent, None, "not twice");
        app.take_refused("Another print is being taken.".into());
        assert_eq!(
            (setup(&app).starting, setup(&app).error.as_deref()),
            (false, Some("Another print is being taken."))
        );
        app.act(Action::Files(FilesAction::External));
        app.act(Action::Files(FilesAction::Start));
        assert_eq!(app.peers.sent.take().unwrap().1["slots"], json!({"0": EXTERNAL_SLOT}));
    }

    #[test]
    fn with_the_box_off_every_tool_is_on_the_external_spool() {
        let mut app = options();
        let mut variables = app.state.printer.get("save_variables", "variables").clone();
        variables["enable_box"] = json!(0);
        app.state.printer.merge(&json!({"save_variables": {"variables": variables}}));
        app.act(Action::Files(FilesAction::Start));
        assert_eq!(app.peers.sent.take().unwrap().1["slots"], json!({"0": EXTERNAL_SLOT}));
    }

    #[test]
    fn a_take_covers_the_page_until_it_is_stopped() {
        let mut app = options();
        app.view.setup.as_mut().unwrap().starting = true;
        says(&mut app, "queue-others-only", |v| v["take"] = take("copying", ""));
        app.draw(Instant::now());
        assert!(!setup(&app).starting, "the card says how far it is");
        let on_card = |a: &Action| matches!(a, Action::Queue(QueueAct::StopTake));
        let (r, _) = *app.hits.iter().rev().find(|(_, a)| on_card(a)).unwrap();
        let start = app.hits.iter().find(|(_, a)| *a == Action::Files(FilesAction::Start));
        assert!(start.is_none(), "it can't be started again under the card");
        app.gesture(Gesture::Press(r.center_x(), r.center_y()));
        app.gesture(Gesture::Tap(r.center_x(), r.center_y()));
        assert_eq!(app.peers.sent.take(), Some(("v1/queue/cancel".into(), json!({}))));
        app.act(Action::Queue(QueueAct::StopTake));
        assert_eq!(app.peers.sent, None, "once");
        says(&mut app, "queue-others-only", |_| ());
        assert!(!app.view.queue.take_sent && app.view.setup.is_some(), "the options stay, to try again");
        assert!(screen::take_shown(&app.state, &app.view).is_none());
    }

    #[test]
    fn closing_a_failed_take_leaves_the_options_only_for_a_print_still_there() {
        for (reason, stays) in [("away", true), ("full", true), ("taken", false), ("changed", false)] {
            let mut app = options();
            says(&mut app, "queue-others-only", |v| v["take"] = take("failed", reason));
            app.act(Action::Queue(QueueAct::CloseTake));
            assert_eq!(app.peers.sent.take(), Some(("v1/queue/dismiss".into(), json!({}))));
            assert_eq!(app.view.setup.is_some(), stays, "{reason}");
            app.peers_reply(Reply::Done(Call::TakeEnd, Err(String::new())));
            assert!(!app.view.queue.take_sent && app.view.toast.is_some());
        }
    }

    #[test]
    fn home_shows_what_started_and_a_print_in_the_way_says_so() {
        let mut app = options();
        app.state.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        app.take_status();
        assert_eq!((app.view.tab, app.view.setup.is_none()), (Tab::Home, true));
        says(&mut app, "queue-others-only", |v| v["take"] = take("failed", "busy"));
        assert!(screen::take_shown(&app.state, &app.view).is_none(), "the print keeps its page");
        assert_eq!(app.view.toast.as_ref().unwrap().text, "Another print started here first.");

        // Home has the wait for the timelapse itself.
        let mut app = options();
        app.state.printer.merge(&json!({"vo_print_queue": {"waiting": {"file": "planter_ribbed.gcode"}}}));
        says(&mut app, "queue-others-only", |v| v["take"] = take("starting", ""));
        app.take_status();
        assert_eq!(app.view.tab, Tab::Home);
        assert!(screen::take_shown(&app.state, &app.view).is_none());
    }

    #[test]
    fn a_take_never_wakes_the_screen() {
        let mut app = load("home-others");
        app.view.standby = true;
        for (stage, reason) in [("copying", ""), ("failed", "away")] {
            says(&mut app, "home-others", |v| v["take"] = take(stage, reason));
            app.draw(Instant::now());
            assert!(app.view.standby && app.view.toast.is_none());
            assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::Queue(_))));
        }
        app.view.standby = false;
        assert!(screen::take_shown(&app.state, &app.view).is_some(), "a touch shows why");
    }
}
