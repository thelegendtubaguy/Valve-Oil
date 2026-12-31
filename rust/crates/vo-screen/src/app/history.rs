//! The app's side of Prints' History tab (`screens::history`): the list read from Moonraker a page at a time as it
//! scrolls and kept current by its history notices, the open print's slicer data, and Delete. All of it is dropped when
//! the operator leaves the tab, and answers that come after are too.

use super::files::Picture;
use super::{App, Req};
use crate::data::commands;
use crate::data::history::{Details, Fault, Past, AGAIN_MOST, PAGE};
use crate::screens::files::{FilesTab, LIST_THUMB};
use crate::screens::history::{self, HistoryAct, Item};
use crate::screens::print_setup::THUMB;
use crate::screens::Tab;
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::time::Instant;

/// What Moonraker answers a method of a component that isn't loaded.
const NO_METHOD: i64 = -32601;

pub enum PastReq {
    /// The newest jobs, so many at most, for the visit with this number.
    Begin(usize, u32),
    /// The jobs from the last one held, so many at most.
    More(usize, u32),
    /// An open print's slicer data, by its job ID.
    Job(String),
    Delete(String),
}

#[derive(Default)]
pub struct Work {
    /// The list is being read.
    reading: bool,
    /// The list changed in a way its notice doesn't say, or while it was read, so it's read again from the newest.
    again: bool,
    /// Counts the visits, so a list read for one that ended isn't taken.
    visit: u32,
}

impl App {
    fn history_shows(&self) -> bool {
        self.view.tab == Tab::Files && self.view.files.tab == FilesTab::History
    }

    /// Drops the list, when the operator leaves the tab.
    pub(super) fn history_drop(&mut self) {
        self.state.history = Default::default();
        self.view.history = Default::default();
        self.history = Work { visit: self.history.visit.wrapping_add(1), ..Work::default() };
    }

    /// Nothing is in flight any more, as after Moonraker reconnects. What shows stays until it's read again.
    pub(super) fn history_reset(&mut self) {
        self.history = Work { visit: self.history.visit.wrapping_add(1), again: true, reading: false };
        self.state.history.fault = None;
        if let Some(item) = self.view.history.item.as_mut() {
            item.asked = false;
            item.deleting = false;
        }
    }

    pub(super) fn history_act(&mut self, a: HistoryAct) {
        match a {
            HistoryAct::Open(id) => {
                let job = self.state.history.jobs.iter().find(|job| job.job_id == id);
                self.view.history.item = job.cloned().map(Item::new);
            }
            HistoryAct::Back => self.view.history.item = None,
            HistoryAct::Print(file) => self.open_setup(&file, None, Tab::Files),
            HistoryAct::Delete => self.view.history.item.iter_mut().for_each(|item| item.asking = true),
            HistoryAct::DeleteAnswer(delete) => {
                let Some(item) = self.view.history.item.as_mut().filter(|item| item.asking) else { return };
                item.asking = false;
                if delete {
                    item.deleting = true;
                    let id = item.job.job_id.clone();
                    let call = commands::delete_job(&id);
                    self.request(call.method, call.params, Req::Past(PastReq::Delete(id)));
                }
            }
            HistoryAct::Again => {
                self.state.history.fault = None;
                self.history.again = true;
            }
        }
    }

    /// Before a frame of the tab: asks for the jobs about to show and the open print's data, and for the pictures of
    /// what is on the screen.
    pub(super) fn history_fetch(&mut self) {
        let h = &self.state.history;
        if !self.history.reading && h.fault.is_none() {
            if !h.read || self.history.again {
                self.history.again = false;
                self.history_ask(0, h.jobs.len().clamp(PAGE, AGAIN_MOST), PastReq::Begin);
            } else if !h.end && history::near_end(&self.state, &self.view.history) {
                // From the last one held, which says whether the list is still where it was.
                self.history_ask(h.jobs.len().saturating_sub(1), PAGE + 1, PastReq::More);
            }
        }
        let mut pictures: Vec<Picture> = Vec::new();
        if let Some(item) = self.view.history.item.as_mut() {
            let picture = item.details.as_ref().and_then(|d| d.picture.clone()).filter(|_| item.job.exists);
            pictures.extend(picture.map(|p| (item.job.filename.clone(), THUMB, p)));
            if !std::mem::replace(&mut item.asked, true) {
                let id = item.job.job_id.clone();
                self.request("server.history.get_job", json!({ "uid": id }), Req::Past(PastReq::Job(id)));
            }
        } else {
            let rows = history::visible_jobs(&self.state, &self.view.history).iter().filter(|job| job.exists);
            pictures.extend(rows.filter_map(|job| Some((job.filename.clone(), LIST_THUMB, job.picture.clone()?))));
        }
        self.show_pictures(pictures);
    }

    fn history_ask(&mut self, start: usize, limit: usize, why: fn(usize, u32) -> PastReq) {
        self.history.reading = true;
        let params = json!({"limit": limit, "start": start, "order": "desc"});
        self.request("server.history.list", params, Req::Past(why(limit, self.history.visit)));
    }

    pub(super) fn history_reply(&mut self, r: PastReq, v: Value) {
        match r {
            PastReq::Begin(asked, visit) | PastReq::More(asked, visit) if visit == self.history.visit => {
                self.history.reading = false;
                // What changed meanwhile may not be in the answer.
                if self.history.again {
                    return;
                }
                match r {
                    PastReq::More(..) => self.history.again = !self.state.history.more(&v, asked),
                    _ => self.state.history.begin(&v, asked),
                }
            }
            PastReq::Begin(..) | PastReq::More(..) => {}
            PastReq::Job(id) => {
                let open = self.view.history.item.as_mut().filter(|item| item.job.job_id == id);
                if let (Some(item), Some(job)) = (open, Past::parse(&v["job"])) {
                    item.job = job;
                    item.details = Some(Details::parse(&v["job"]));
                }
            }
            PastReq::Delete(id) => self.history_deleted(&id),
        }
    }

    pub(super) fn history_refused(&mut self, r: PastReq, code: i64, message: &str) {
        match r {
            PastReq::Begin(_, visit) | PastReq::More(_, visit) if visit == self.history.visit => {
                self.history.reading = false;
                self.state.history = Default::default();
                self.state.history.fault = Some(match code {
                    NO_METHOD => Fault::NoComponent,
                    _ => Fault::Message(message.to_string()),
                });
            }
            // The page has what the list says of the print.
            PastReq::Begin(..) | PastReq::More(..) | PastReq::Job(_) => {}
            PastReq::Delete(id) => {
                self.view.history.item.iter_mut().filter(|i| i.job.job_id == id).for_each(|i| i.deleting = false);
                self.toast(Toast::error(message, Instant::now()));
            }
        }
    }

    /// A job left the history, here or as Moonraker says. It tells nobody of one deleted through it.
    fn history_deleted(&mut self, id: &str) {
        self.state.history.remove(id);
        self.view.history.item.take_if(|item| item.job.job_id == id);
        self.state.files.history.retain(|job| job.job_id != id);
        if self.state.last_job.as_ref().is_some_and(|job| job.job_id == id) {
            self.request("server.history.list", json!({"limit": 1, "order": "desc"}), Req::History);
        }
        // One read from before the job went may still have it.
        self.history.again |= self.history.reading;
    }

    /// Moonraker says the history changed.
    pub(super) fn history_changed(&mut self, params: &Value) {
        if !self.history_shows() {
            return;
        }
        self.history.again |= self.history.reading;
        let change = &params[0];
        match (change["action"].as_str(), Past::parse(&change["job"])) {
            (Some("added" | "finished"), Some(job)) => {
                let open = self.view.history.item.as_mut().filter(|item| item.job.job_id == job.job_id);
                open.into_iter().for_each(|item| item.job = job.clone());
                // The rows under the operator's finger stay where they are.
                if self.state.history.read && self.state.history.put(job) && self.view.history.scroll > 0.0 {
                    self.view.history.scroll += history::ROW_H;
                }
            }
            (Some("deleted"), Some(job)) => self.history_deleted(&job.job_id),
            _ => self.history.again = true,
        }
        self.dirty = true;
    }

    /// Moonraker says a file changed: whether a past print's file is still there is read again.
    pub(super) fn history_files_changed(&mut self, params: &Value) {
        if !self.history_shows() {
            return;
        }
        let changed: Vec<&str> = ["item", "source_item"]
            .iter()
            .map(|key| &params[0][key])
            .filter(|item| item["root"] == "gcodes")
            .filter_map(|item| item["path"].as_str())
            .collect();
        let touched = |job: &Past| {
            let inside = |path: &&str| job.filename.strip_prefix(*path).is_some_and(|rest| rest.starts_with('/'));
            changed.iter().any(|path| job.filename == *path || inside(path))
        };
        if self.state.history.jobs.iter().any(touched) {
            self.history.again = true;
            self.dirty = true;
        }
        if let Some(item) = self.view.history.item.as_mut().filter(|item| touched(&item.job)) {
            item.asked = false;
            self.dirty = true;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::app::Event;
    use crate::data::moonraker::{Incoming, Moonraker};
    use crate::screens::files::FilesAction;
    use crate::screens::Action;
    use crate::ui::frame::MemoryPanel;
    use std::path::{Path, PathBuf};
    use std::sync::mpsc;

    fn app(fixture: &str) -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-history-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(&Path::new("tests/fixtures").join(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app
    }

    /// History just opened from Files.
    fn opened() -> App {
        let mut app = app("files-list.json");
        app.act(Action::Files(FilesAction::Tab(FilesTab::History)));
        app.files_fetch();
        app
    }

    fn job(id: usize) -> Value {
        json!({"job_id": format!("{id:06X}"), "filename": format!("part{id}.gcode"), "status": "completed",
               "start_time": id, "exists": true, "metadata": {}})
    }

    fn page(ids: impl Iterator<Item = usize>) -> Value {
        json!({"jobs": ids.map(job).collect::<Vec<_>>()})
    }

    /// The request waiting that `is` says is the one, by its ID.
    fn waiting(app: &App, is: impl Fn(&PastReq) -> bool) -> Vec<u64> {
        app.pending.iter().filter(|(_, r)| matches!(r, Req::Past(r) if is(r))).map(|(id, _)| *id).collect()
    }

    fn list_asked(app: &App) -> Vec<u64> {
        waiting(app, |r| matches!(r, PastReq::Begin(..) | PastReq::More(..)))
    }

    fn answer(app: &mut App, id: u64, result: Result<Value, (i64, String)>) {
        app.moonraker(Incoming::Reply { id, result });
        app.files_fetch();
    }

    fn answer_list(app: &mut App, v: Value) {
        let asked = list_asked(app);
        assert_eq!(asked.len(), 1, "one page at a time");
        answer(app, asked[0], Ok(v));
    }

    fn ids(app: &App) -> Vec<usize> {
        app.state.history.jobs.iter().map(|j| usize::from_str_radix(&j.job_id, 16).unwrap()).collect()
    }

    #[test]
    fn older_jobs_are_read_as_the_list_scrolls() {
        let mut app = opened();
        answer_list(&mut app, page((36..=60).rev()));
        assert!(list_asked(&app).is_empty(), "the rest waits for the operator to scroll");
        app.view.history.scroll = history::max_scroll(&app.state);
        app.files_fetch();
        assert_eq!(waiting(&app, |r| matches!(r, PastReq::More(26, _))).len(), 1);
        answer_list(&mut app, page((11..=36).rev()));
        assert_eq!(ids(&app), (11..=60).rev().collect::<Vec<_>>());
    }

    #[test]
    fn a_list_that_moved_is_read_again() {
        let mut app = opened();
        answer_list(&mut app, page((36..=60).rev()));
        app.view.history.scroll = history::max_scroll(&app.state);
        app.files_fetch();
        // VO UI deleted a job meanwhile, which Moonraker says to nobody.
        answer_list(&mut app, page((10..=35).rev()));
        assert_eq!(waiting(&app, |r| matches!(r, PastReq::Begin(25, _))).len(), 1);
    }

    #[test]
    fn a_new_print_shows_without_moving_what_is_read() {
        let mut app = opened();
        answer_list(&mut app, page((1..=20).rev()));
        app.view.history.scroll = 132.0;
        app.history_changed(&json!([{"action": "added", "job": job(21)}]));
        assert_eq!((ids(&app)[0], app.view.history.scroll), (21, 132.0 + history::ROW_H));
        let mut done = job(21);
        done["status"] = json!("cancelled");
        app.history_changed(&json!([{"action": "finished", "job": done}]));
        assert_eq!((app.state.history.jobs.len(), app.state.history.jobs[0].status.as_str()), (21, "cancelled"));
        assert_eq!(app.view.history.scroll, 132.0 + history::ROW_H);
        app.history_changed(&json!([{"action": "changed"}]));
        app.files_fetch();
        assert_eq!(list_asked(&app).len(), 1, "a change that names no job reads the list again");
    }

    #[test]
    fn a_change_during_a_read_reads_again() {
        let mut app = opened();
        app.history_changed(&json!([{"action": "added", "job": job(4)}]));
        answer_list(&mut app, page((1..=3).rev()));
        assert!(ids(&app).is_empty(), "the answer may be from before it");
        answer_list(&mut app, page((1..=4).rev()));
        assert_eq!(ids(&app), [4, 3, 2, 1]);
        assert!(list_asked(&app).is_empty() && app.state.history.end);
    }

    #[test]
    fn leaving_the_tab_drops_the_list_and_late_answers() {
        for leave in [Action::Files(FilesAction::Tab(FilesTab::Folders)), Action::Tab(Tab::Home)] {
            let mut app = opened();
            let asked = list_asked(&app)[0];
            app.act(leave);
            app.moonraker(Incoming::Reply { id: asked, result: Ok(page(1..=3)) });
            assert_eq!(app.state.history, Default::default());
            app.act(Action::Tab(Tab::Files));
            app.act(Action::Files(FilesAction::Tab(FilesTab::History)));
            app.files_fetch();
            assert_eq!(list_asked(&app).len(), 1);
        }
    }

    #[test]
    fn a_list_that_cant_be_read_waits_for_try_again() {
        let mut app = opened();
        let id = list_asked(&app)[0];
        answer(&mut app, id, Err((500, "Database busy".into())));
        assert_eq!(app.state.history.fault, Some(Fault::Message("Database busy".into())));
        assert!(list_asked(&app).is_empty(), "it isn't asked for over and over");
        app.act(Action::History(HistoryAct::Again));
        app.files_fetch();
        let id = list_asked(&app)[0];
        answer(&mut app, id, Err((NO_METHOD, "Method not found".into())));
        assert_eq!(app.state.history.fault, Some(Fault::NoComponent));
    }

    #[test]
    fn a_reconnect_reads_it_again_and_keeps_what_shows() {
        let mut app = opened();
        answer_list(&mut app, page((1..=3).rev()));
        app.act(Action::History(HistoryAct::Open("000002".into())));
        app.files_fetch();
        app.files_reset();
        app.pending.clear();
        assert_eq!(ids(&app), [3, 2, 1]);
        app.files_fetch();
        assert_eq!((list_asked(&app).len(), waiting(&app, |r| matches!(r, PastReq::Job(_))).len()), (1, 1));
    }

    #[test]
    fn a_print_opens_with_its_files_data_and_prints_again() {
        let mut app = opened();
        answer_list(&mut app, page((1..=3).rev()));
        app.act(Action::History(HistoryAct::Open("000002".into())));
        app.files_fetch();
        app.files_fetch();
        let asked = waiting(&app, |r| matches!(r, PastReq::Job(id) if id == "000002"));
        assert_eq!(asked.len(), 1);
        let mut whole = job(2);
        whole["metadata"] = json!({"layer_height": 0.2});
        answer(&mut app, asked[0], Ok(json!({ "job": whole })));
        assert_eq!(history::shown(&app.view).unwrap().details.as_ref().unwrap().lines.len(), 1);
        app.act(Action::History(HistoryAct::Print("part2.gcode".into())));
        assert_eq!(app.view.setup.as_ref().unwrap().filename, "part2.gcode");
        app.act(Action::Files(FilesAction::Back));
        assert_eq!(history::shown(&app.view).unwrap().job.job_id, "000002", "back to the print");
    }

    #[test]
    fn delete_asks_then_takes_the_print_out() {
        let mut app = opened();
        answer_list(&mut app, page((1..=3).rev()));
        app.act(Action::History(HistoryAct::Open("000002".into())));
        app.act(Action::History(HistoryAct::Delete));
        app.act(Action::History(HistoryAct::DeleteAnswer(false)));
        let deletes = |app: &App| waiting(app, |r| matches!(r, PastReq::Delete(_)));
        assert!(deletes(&app).is_empty() && history::shown(&app.view).is_some());
        app.act(Action::History(HistoryAct::Delete));
        app.act(Action::History(HistoryAct::DeleteAnswer(true)));
        let id = deletes(&app)[0];
        answer(&mut app, id, Err((500, "Database busy".into())));
        assert!(!history::shown(&app.view).unwrap().deleting);
        assert_eq!(app.view.toast.as_ref().unwrap().text, "Database busy");
        app.act(Action::History(HistoryAct::Delete));
        app.act(Action::History(HistoryAct::DeleteAnswer(true)));
        let id = deletes(&app)[0];
        answer(&mut app, id, Ok(json!({"deleted_jobs": ["000002"]})));
        assert_eq!(ids(&app), [3, 1]);
        assert!(history::shown(&app.view).is_none());
    }

    #[test]
    fn a_past_prints_file_that_changed_is_looked_at_again() {
        let mut app = opened();
        answer_list(&mut app, page((1..=3).rev()));
        let change = |path: &str| json!([{"action": "delete_file", "item": {"root": "gcodes", "path": path}}]);
        app.history_files_changed(&change("part22.gcode"));
        app.files_fetch();
        assert!(list_asked(&app).is_empty());
        app.history_files_changed(&change("part2.gcode"));
        app.files_fetch();
        assert_eq!(list_asked(&app).len(), 1);
    }
}
