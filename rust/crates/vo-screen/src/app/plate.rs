//! The app's side of the build plate question (`screens::plate`): sending its answers once each, following what the
//! printer makes of them, and keeping the queued files' metadata and the pictures Home needs.
//!
//! Metadata is read for every queued file and the last print, a few at a time and one while a print runs, and only
//! again once a file changes. It is let go when the file leaves the queue. Nothing is read while the screen sleeps.

use super::{App, Event, Req};
use crate::data::commands::Call;
use crate::data::files::decode_thumb;
use crate::data::job::{split_key, Job};
use crate::data::print_queue::{self, Queue, OBJECT};
use crate::gfx::image::Image;
use crate::screens::plate::{self, PlateAct, Sent};
use crate::screens::print_flow::{self as pf, Screen};
use crate::screens::qbox::backup_source;
use crate::screens::{scroll, Action, Tab};
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::collections::HashSet;
use std::rc::Rc;
use std::time::{Duration, Instant};

/// Metadata requests in flight at once, between prints and while one runs, as Files has them.
const META_AT_ONCE: usize = 4;
const META_AT_ONCE_PRINTING: usize = 1;
/// How long an accepted start keeps the answers off while the printer hasn't reported its print yet.
const START_GRACE: Duration = Duration::from_secs(5);

/// What a request of the question was for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reply {
    Start,
    /// Start without the video, or stop waiting for it.
    Wait,
}

/// A picture decoded on a worker.
pub struct Decoded {
    key: (String, u32),
    image: Option<Image>,
}

/// The queue's files and what's being read of them.
#[derive(Default)]
pub struct Work {
    /// The queued files, the last print's, and the one that waits.
    files: Vec<String>,
    /// Files that changed since their metadata was read.
    stale: HashSet<String>,
    decoding: Option<(String, u32)>,
    /// The picture under way is of a file that changed meanwhile.
    outdated: bool,
    failed: HashSet<(String, u32)>,
    /// Whether a print ran at the last status, since Home then needs other pictures.
    printing: bool,
}

/// Puts `to` first in the slot's saved order. The others stay after it, but for one Klipper wouldn't take now.
fn use_backup(slot: usize, to: usize, saved: &[usize], candidates: &[usize]) -> Call {
    let rest = saved.iter().filter(|n| **n != to && candidates.contains(n));
    let order: Vec<String> = std::iter::once(&to).chain(rest).map(usize::to_string).collect();
    Call::gcode(format!("VO_BOX_BACKUPS SLOT={slot} ORDER={}", order.join(",")))
}

impl App {
    pub(super) fn plate_act(&mut self, act: PlateAct) {
        match act {
            PlateAct::Ask => {
                self.act(Action::Tab(Tab::Home));
                self.view.print.plate.asked = true;
            }
            PlateAct::NotNow => {
                let ended = pf::file_loaded(&Job::read(&self.state.printer));
                let job = self.state.last_job.as_ref().map(|job| job.job_id.clone()).unwrap_or_default();
                let view = &mut self.view.print.plate;
                view.asked = false;
                view.backup = None;
                if ended {
                    view.put_off = Some(job);
                }
            }
            PlateAct::Start(id) => {
                let queue = print_queue::queue(&self.state.printer).unwrap_or_default();
                if !self.answers() || self.view.print.plate.sent.is_some() || !plate::offers(&queue, &id) {
                    return;
                }
                let call = print_queue::start(&id);
                self.view.print.plate.sent = Some(Sent::Start { id, answered: None });
                self.request(call.method, call.params, Req::Plate(Reply::Start));
            }
            PlateAct::SkipVideo | PlateAct::StopWaiting => {
                let (sent, call) = if act == PlateAct::SkipVideo {
                    (Sent::Skip, print_queue::start_without_video())
                } else {
                    (Sent::Stop, print_queue::stop_waiting())
                };
                let before = &self.view.print.plate.sent;
                let again = *before == Some(sent.clone()) || *before == Some(Sent::Stop);
                let waits = print_queue::queue(&self.state.printer).is_some_and(|q| q.waiting.is_some());
                if !self.answers() || again || !waits {
                    return;
                }
                self.view.print.plate.sent = Some(sent);
                self.request(call.method, call.params, Req::Plate(Reply::Wait));
            }
            PlateAct::Backup(slot) => {
                let view = &mut self.view.print.plate;
                view.backup = Some(slot);
                view.scroll = 0.0;
            }
            PlateAct::Back => self.view.print.plate.backup = None,
            PlateAct::UseBackup(slot, to) => {
                let Some(source) = backup_source(&self.state.printer, slot).filter(|_| self.answers()) else { return };
                if self.view.print.plate.backup.take() != Some(slot) || !source.candidates.contains(&to) {
                    return;
                }
                self.send(use_backup(slot, to, &source.order, &source.candidates));
            }
        }
    }

    /// Whether the printer can take an answer.
    fn answers(&self) -> bool {
        self.state.connected && self.state.printer.ready()
    }

    pub(super) fn plate_reply(&mut self, why: Reply, error: Option<&str>) {
        let sent = &mut self.view.print.plate.sent;
        match (why, error) {
            // The print, or its wait for the timelapse, shows with the next status.
            (Reply::Start, None) => {
                if let Some(Sent::Start { answered, .. }) = sent {
                    *answered = Some(Instant::now());
                }
            }
            (Reply::Wait, None) => {}
            (_, Some(message)) => {
                *sent = None;
                self.toast(Toast::error(message, Instant::now()));
            }
        }
        self.dirty = true;
    }

    /// After each status: what was answered here or elsewhere, or a print that started, moves the question on.
    pub(super) fn plate_status(&mut self, now: Instant) {
        let p = &self.state.printer;
        let printing = p.job_active();
        let waiting = !p.get(OBJECT, "waiting").is_null();
        let queued = p.get(OBJECT, "entries").as_array().is_some_and(|entries| !entries.is_empty());
        let view = &mut self.view.print.plate;
        let before = view.clone();
        let done = match &view.sent {
            Some(Sent::Start { answered, .. }) => {
                printing || waiting || answered.is_some_and(|at| now.duration_since(at) >= START_GRACE)
            }
            Some(Sent::Skip | Sent::Stop) => !waiting,
            None => false,
        };
        if done {
            view.sent = None;
        }
        if printing {
            view.put_off = None;
        }
        if printing || !queued {
            view.asked = false;
            view.backup = None;
        }
        self.dirty |= *view != before;
        if std::mem::replace(&mut self.queue_files.printing, printing) != printing {
            self.queue_fetch();
        }
    }

    /// Klipper stopped or the connection went, and with it any answer on its way.
    pub(super) fn plate_lost(&mut self) {
        let view = &mut self.view.print.plate;
        view.sent = None;
        view.asked = false;
        view.backup = None;
    }

    /// The screen woke: the question is the first thing it shows, whatever page it slept on.
    pub(super) fn plate_woke(&mut self) {
        let job = Job::read(&self.state.printer);
        if matches!(pf::screen(&self.state, &self.view.print, &job), Some(Screen::Plate(_))) {
            self.act(Action::Tab(Tab::Home));
        }
        self.queue_fetch();
    }

    pub(super) fn plate_press(&mut self) {
        let view = &mut self.view.print.plate;
        view.drag_from = view.scroll;
    }

    /// Dragging the backup page scrolls it.
    pub(super) fn plate_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        let Some(slot) = self.view.print.plate.backup else { return };
        if self.view.tab != Tab::Home || self.view.dialog.is_some() {
            return;
        }
        let ui =
            crate::ui::frame::Ui::new(&self.renderer.fonts, &self.look.theme, None).language(self.state.language());
        let most = plate::backup_overflow(&ui, &self.state, slot);
        let view = &mut self.view.print.plate;
        self.dirty |= scroll::pixels(&mut view.scroll, view.drag_from, from.1, to.1, most);
    }

    // ---- the queue's files ---------------------------------------------------------------------------------------------

    /// Klipper reported the queue: files that left it are let go, and new ones are read.
    pub(super) fn queue_changed(&mut self) {
        let queue = print_queue::queue(&self.state.printer).unwrap_or_default();
        let Queue { entries, last, waiting, .. } = queue;
        let mut files: Vec<String> = Vec::new();
        let waiting = waiting.map(|print| split_key(&print).0.to_string());
        for file in entries.iter().chain(&last).map(|e| e.file.clone()).chain(waiting) {
            if !files.contains(&file) {
                files.push(file);
            }
        }
        if files != self.queue_files.files {
            self.queue_files.stale.retain(|file| files.contains(file));
            self.queue_files.failed.retain(|(file, _)| files.contains(file));
            self.queue_files.files = files;
            self.keep_job_files();
        }
        self.queue_fetch();
    }

    /// Whether the queue needs this file's metadata.
    pub(super) fn queue_has(&self, file: &str) -> bool {
        self.queue_files.files.iter().any(|f| f == file)
    }

    /// Asks the metadata of the queued files that isn't there yet, and decodes the pictures Home needs.
    pub(super) fn queue_fetch(&mut self) {
        let wanted = plate::pictures(&self.state);
        self.state.queue_pictures.retain(|key, _| wanted.contains(key));
        if self.view.standby || !self.state.connected {
            return;
        }
        let at_once = if self.state.printer.job_active() { META_AT_ONCE_PRINTING } else { META_AT_ONCE };
        let mut room = at_once.saturating_sub(self.loading.iter().filter(|key| key.starts_with("meta:")).count());
        for file in self.queue_files.files.clone() {
            if room == 0 {
                break;
            }
            let known = self.state.meta.contains_key(&file) && !self.queue_files.stale.contains(&file);
            // One Moonraker refused waits for the file to change.
            if known || self.meta_refused.contains_key(&file) || !self.loading.insert(format!("meta:{file}")) {
                continue;
            }
            self.queue_files.stale.remove(&file);
            self.request("server.files.metadata", json!({ "filename": file }), Req::Meta(file));
            room -= 1;
        }
        self.queue_decode(&wanted);
    }

    /// Decodes the next picture wanted, one at a time.
    fn queue_decode(&mut self, wanted: &[(String, u32)]) {
        if self.queue_files.decoding.is_some() {
            return;
        }
        let Some(root) = self.roots.get("gcodes") else { return };
        let next = wanted.iter().find_map(|key| {
            if self.state.queue_pictures.contains_key(key) || self.queue_files.failed.contains(key) {
                return None;
            }
            let (path, plate) = split_key(&key.0);
            let meta = self.state.meta.get(path)?.plate(plate);
            let thumb = meta.thumbnail_for(key.1)?;
            Some((key.clone(), root.join(meta.thumbnail_path(thumb))))
        });
        let Some((key, path)) = next else { return };
        self.queue_files.decoding = Some(key.clone());
        self.queue_files.outdated = false;
        let tx = self.tx.clone();
        let started = std::thread::Builder::new().name("thumbnail".into()).stack_size(256 * 1024).spawn(move || {
            let image = decode_thumb(&path, key.1);
            let _ = tx.send(Event::QueuePicture(Decoded { key, image }));
        });
        if started.is_err() {
            self.queue_files.decoding = None;
        }
    }

    pub(super) fn queue_picture(&mut self, decoded: Decoded) {
        self.queue_files.decoding = None;
        if !std::mem::take(&mut self.queue_files.outdated) {
            match decoded.image {
                Some(image) => {
                    self.state.queue_pictures.insert(decoded.key, Rc::new(image));
                }
                None => {
                    self.queue_files.failed.insert(decoded.key);
                }
            }
            self.dirty = true;
        }
        self.queue_fetch();
    }

    /// Moonraker says a file or a folder changed: what the queue has of it is read again.
    pub(super) fn queue_file_changed(&mut self, params: &Value) {
        let mut touched = Vec::new();
        for key in ["item", "source_item"] {
            let item = &params[0][key];
            let Some(path) = item["path"].as_str().filter(|_| item["root"].as_str() == Some("gcodes")) else {
                continue;
            };
            let inside = format!("{path}/");
            touched.extend(self.queue_files.files.iter().filter(|f| *f == path || f.starts_with(&inside)).cloned());
        }
        if touched.is_empty() {
            return;
        }
        let hit = |key: &String| touched.iter().any(|file| file == split_key(key).0);
        self.meta_refused.retain(|file, _| !hit(file));
        self.queue_files.failed.retain(|(file, _)| !hit(file));
        self.queue_files.outdated |= self.queue_files.decoding.as_ref().is_some_and(|(file, _)| hit(file));
        self.state.queue_pictures.retain(|(file, _), _| !hit(file));
        self.queue_files.stale.extend(touched);
        self.queue_fetch();
    }

    /// Moonraker's connection went: files may change before it is back.
    pub(super) fn queue_unwatched(&mut self) {
        self.queue_files.stale = self.queue_files.files.iter().cloned().collect();
        self.queue_files.failed.clear();
    }
}

#[cfg(test)]
mod tests;
