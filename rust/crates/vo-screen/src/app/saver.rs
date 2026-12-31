//! The app's side of the screensavers: reading what they show when the screen goes to sleep or the screensaver page
//! opens (Moonraker's history and totals, the prints' pictures, the last print's G-code, and the operator's picture for
//! Image), turning the backlight
//! off for Off, and drawing each one small for the screensaver page. Clock has its own animation deadline; the other
//! moving screensavers draw with the once-a-second sample.

use super::{App, Event, Req};
use crate::data::saver::{self, Part, Photos, Rain};
use crate::data::system::Saver;
use crate::gfx::image::Image;
use crate::screens::saver as draw;
use crate::screens::settings::saver as page;
use crate::screens::settings::Pane;
use crate::screens::Tab;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::rc::Rc;
use std::time::{Duration, Instant};

/// What the screensavers ask Moonraker.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum SaverReq {
    /// Recent jobs, for the Gallery.
    Gallery,
    Totals,
    /// The first job, for "since".
    First,
    /// The last week's jobs.
    Week,
}

/// What a screensaver thread read.
pub enum Loaded {
    Picture(String, Option<Image>),
    Rain(Option<Rain>),
    /// The Gallery's prints' timelapse pictures, found for the whole list at once.
    Photos(Photos),
    /// The Image screensaver's picture, None when it didn't decode, and the file it was read from.
    Image(saver::Stamp, Option<Image>),
}

impl SaverReq {
    fn part(self) -> Part {
        match self {
            SaverReq::Gallery => Part::Gallery,
            SaverReq::Totals | SaverReq::First | SaverReq::Week => Part::Stats,
        }
    }
}

/// The data is read again when it's older than this.
const REFRESH: f64 = 10.0 * 60.0;

impl App {
    pub(super) fn clock_tick(&mut self, now: Instant) {
        if self.view.standby && draw::shown(&self.state) == Saver::Clock {
            if self.clock_frame_at.is_none_or(|at| now >= at) {
                self.state.now = crate::data::format::now();
                self.dirty = true;
                self.clock_frame_at = Some(now + Duration::from_secs_f64(1.0 / draw::CLOCK_FPS));
            }
        } else {
            self.clock_frame_at = None;
        }
    }

    /// Reads what the chosen screensaver shows, or with `all` what every one does (the screensaver page draws them
    /// all), unless it was read in the last [`REFRESH`] or is being read.
    pub(super) fn saver_load(&mut self, all: bool) {
        self.saver_image_look();
        let now = self.state.now;
        let chosen = Part::of(self.state.system.prefs.screensaver);
        for part in Part::ALL {
            let data = &self.state.saver;
            let i = part as usize;
            if !(all || chosen == Some(part))
                || data.waiting[i] > 0
                || data.read_at[i].is_some_and(|at| now - at < REFRESH)
            {
                continue;
            }
            match part {
                Part::Gallery => {
                    self.saver_ask(
                        "server.history.list",
                        json!({"limit": saver::HISTORY_READ, "order": "desc"}),
                        SaverReq::Gallery,
                    );
                }
                Part::Stats => {
                    self.saver_ask("server.history.totals", Value::Null, SaverReq::Totals);
                    self.saver_ask("server.history.list", json!({"limit": 1, "order": "asc"}), SaverReq::First);
                    let week = json!({"limit": 500, "order": "asc", "since": now - 8.0 * 86400.0});
                    self.saver_ask("server.history.list", week, SaverReq::Week);
                }
                Part::Rain => self.saver_rain(),
            }
        }
        self.saver_pictures();
    }

    fn saver_ask(&mut self, method: &str, params: Value, r: SaverReq) {
        if !self.state.connected {
            return;
        }
        self.state.saver.waiting[r.part() as usize] += 1;
        self.request(method, params, Req::Saver(r));
    }

    /// A screensaver request Moonraker refused: asked again the next time it's wanted.
    pub(super) fn saver_refused(&mut self, r: SaverReq) {
        let waiting = &mut self.state.saver.waiting[r.part() as usize];
        *waiting = waiting.saturating_sub(1);
    }

    /// A print finished: what was read of the history and the last print's file is out of date. A screen that sleeps
    /// through prints reads it again now, and any other the next time it sleeps.
    pub(super) fn saver_stale(&mut self) {
        self.state.saver.read_at = Default::default();
        if self.view.standby {
            self.saver_load(false);
        }
    }

    /// Requests lost with Moonraker's connection are asked again the next time they're wanted.
    pub(super) fn saver_requests_lost(&mut self) {
        self.state.saver.waiting[Part::Gallery as usize] = 0;
        self.state.saver.waiting[Part::Stats as usize] = 0;
    }

    pub(super) fn saver_reply(&mut self, r: SaverReq, v: Value) {
        self.saver_refused(r);
        let now = self.state.now;
        let data = &mut self.state.saver;
        data.read_at[r.part() as usize] = Some(now);
        match r {
            SaverReq::Gallery => {
                data.gallery = saver::gallery(&v);
                // What's wanted is worked out again from the new list.
                self.pictures_for = None;
                self.saver_pictures();
            }
            SaverReq::Totals => data.totals = saver::totals(&v),
            SaverReq::First => data.since = saver::first_start(&v),
            SaverReq::Week => data.week = Some(saver::week(&v, now)),
        }
        self.saver_changed();
    }

    pub(super) fn saver_loaded(&mut self, l: Loaded) {
        match l {
            Loaded::Picture(name, image) => {
                self.loading.remove(&format!("saver-picture:{name}"));
                // A picture no longer wanted when it comes, such as the Gallery's after a touch woke the screen, goes.
                if let Some(img) = image.filter(|_| self.pictures_wanted().contains(&name)) {
                    self.state.saver.pictures.insert(name, Rc::new(img));
                }
            }
            Loaded::Rain(rain) => {
                self.loading.remove("saver-rain");
                self.state.saver.waiting[Part::Rain as usize] = 0;
                // A file that couldn't be read is tried again the next time Rain is wanted.
                if rain.is_some() {
                    self.state.saver.read_at[Part::Rain as usize] = Some(self.state.now);
                }
                self.state.saver.rain = rain;
            }
            Loaded::Photos(photos) => {
                // Kept for the prints listed when they were looked for; a newer list's are looked for again.
                self.state.saver.photos.get_or_insert_with(Photos::new).extend(photos);
                return;
            }
            Loaded::Image(stamp, image) => {
                self.loading.remove("saver-image");
                // Kept only while wanted and still the file's; a file replaced meanwhile is read again.
                if !self.image_wanted() || self.state.saver.image_file != Some(stamp) {
                    return;
                }
                self.state.saver.image = Some((stamp, image.map(Rc::new)));
            }
        }
        self.saver_changed();
    }

    /// Looks at the Image screensaver's file again: when the screen sleeps or Settings → Screen opens, and when
    /// Moonraker says it changed.
    pub(super) fn saver_image_look(&mut self) {
        let Some(config) = self.roots.get("config") else { return };
        let file = saver::stamp(&config.join(saver::IMAGE_FILE));
        if file != self.state.saver.image_file {
            self.state.saver.image_file = file;
            self.saver_changed();
        }
    }

    /// Whether the Image screensaver's picture is wanted: while it shows, and while Settings draws it small.
    fn image_wanted(&self) -> bool {
        let chosen = self.state.system.prefs.screensaver == Saver::Image;
        (self.view.standby && chosen) || (self.previews_shown() && (self.view.settings.picker || chosen))
    }

    /// Reads the Image screensaver's picture on a thread of its own when it's wanted and not yet read from the file
    /// there now, and drops it when it isn't wanted.
    pub(super) fn saver_image(&mut self) {
        let wanted = self.image_wanted();
        let data = &mut self.state.saver;
        let Some(file) = data.image_file.filter(|_| wanted) else {
            data.image = None;
            return;
        };
        if data.image.as_ref().is_some_and(|(stamp, _)| *stamp == file) || self.loading.contains("saver-image") {
            return;
        }
        let Some(path) = self.roots.get("config").map(|c| c.join(saver::IMAGE_FILE)) else { return };
        self.loading.insert("saver-image".into());
        let tx = self.tx.clone();
        let spawned = std::thread::Builder::new().name("saver-image".into()).stack_size(256 * 1024).spawn(move || {
            let _ = tx.send(Event::Saver(Loaded::Image(file, saver::decode_image(&path))));
        });
        if spawned.is_err() {
            self.loading.remove("saver-image");
        }
    }

    /// Whether Settings shows screensavers drawn small: the Screensaver row on Settings → Screen, or their page.
    fn previews_shown(&self) -> bool {
        let v = &self.view;
        v.tab == Tab::Settings
            && !v.standby
            && v.settings.edit.is_none()
            && (v.settings.picker || v.settings.pane == Pane::Screen)
    }

    /// New data: the screen shows it, and the screensaver page's drawings are checked again.
    fn saver_changed(&mut self) {
        self.dirty = true;
        if !self.previews_shown() {
            return;
        }
        // Checked once the replies that came together are in, not once for each; a check under way starts over.
        self.previews_todo.clear();
        if self.saver_previews_at.is_none() {
            self.saver_previews_at = Some(Instant::now() + Duration::from_millis(300));
        }
    }

    /// The Gallery's pictures to hold: the print showing and the next while the Gallery shows, and the print its small
    /// drawing shows while Settings shows that. Each is about 0.4 MB, so the rest aren't kept.
    fn pictures_wanted(&self) -> Vec<String> {
        let s = &self.state;
        let gallery = s.system.prefs.screensaver == Saver::Gallery;
        let mut items = Vec::new();
        if self.view.standby && gallery {
            items.extend([draw::slide_at(s, s.now), draw::next_slide(s, s.now)]);
        }
        if self.previews_shown() && (self.view.settings.picker || gallery) {
            items.push(draw::slide_at(s, self.previews_now.unwrap_or(s.now)));
        }
        let mut names: Vec<String> = items.into_iter().flatten().map(|g| g.filename.clone()).collect();
        names.dedup();
        names
    }

    /// Drops the Gallery's pictures that aren't wanted and reads those that are, one after another on one thread,
    /// when what's wanted changed: the screen slept or woke, Settings' drawings showed or went, or a print's turn came.
    pub(super) fn saver_pictures(&mut self) {
        // Awake and outside Settings' drawings, nothing is wanted: no list built each pass to say so.
        if !self.view.standby && !self.previews_shown() && self.pictures_for.as_ref().is_some_and(Vec::is_empty) {
            return;
        }
        let wanted = self.pictures_wanted();
        if self.pictures_for.as_ref() == Some(&wanted) {
            return;
        }
        self.state.saver.pictures.retain(|name, _| wanted.contains(name));
        self.pictures_for = Some(wanted.clone());
        let gcodes = self.roots.get("gcodes").cloned();
        let timelapse = self.roots.get("timelapse").cloned();
        let todo: Vec<_> = wanted
            .iter()
            .filter_map(|name| self.state.saver.gallery.iter().find(|g| &g.filename == name))
            .filter(|g| !self.state.saver.pictures.contains_key(&g.filename))
            .filter(|g| !self.loading.contains(&format!("saver-picture:{}", g.filename)))
            .cloned()
            .collect();
        if todo.is_empty() {
            return;
        }
        for g in &todo {
            self.loading.insert(format!("saver-picture:{}", g.filename));
        }
        let tx = self.tx.clone();
        // The timelapse folder is read once for the whole list, not with each slide.
        let photos = self.state.saver.photos.clone().unwrap_or_default();
        let gallery: Vec<(String, f64)> =
            self.state.saver.gallery.iter().map(|g| (g.filename.clone(), g.end_time)).collect();
        std::thread::Builder::new()
            .name("saver-pictures".into())
            .stack_size(512 * 1024)
            .spawn(move || {
                let mut photos = photos;
                let known = todo.iter().all(|g| photos.contains_key(&saver::photo_key(g)));
                if let (false, Some(dir)) = (known, timelapse.as_deref()) {
                    let prints: Vec<(&str, f64)> = gallery.iter().map(|(f, t)| (f.as_str(), *t)).collect();
                    let found = saver::timelapse_pictures(dir, &prints);
                    let found: Photos =
                        gallery.iter().zip(found).map(|((f, t), p)| ((f.clone(), t.to_bits()), p)).collect();
                    photos.extend(found.clone());
                    if tx.send(Event::Saver(Loaded::Photos(found))).is_err() {
                        return;
                    }
                }
                for g in todo {
                    let photo = photos.get(&saver::photo_key(&g)).cloned().flatten();
                    let image = saver::picture(gcodes.as_deref(), photo.as_deref(), &g);
                    if tx.send(Event::Saver(Loaded::Picture(g.filename, image))).is_err() {
                        return;
                    }
                }
            })
            .ok();
    }

    /// Rain's lines, from the last print's file.
    fn saver_rain(&mut self) {
        let Some(job) = self.state.last_job.clone() else { return };
        let Some(root) = self.roots.get("gcodes") else { return };
        if !self.loading.insert("saver-rain".into()) {
            return;
        }
        self.state.saver.waiting[Part::Rain as usize] = 1;
        let path: PathBuf = root.join(&job.filename);
        let tx = self.tx.clone();
        std::thread::Builder::new()
            .name("saver-rain".into())
            .stack_size(256 * 1024)
            .spawn(move || {
                let _ = tx.send(Event::Saver(Loaded::Rain(saver::read_rain(&path, &job.filename))));
            })
            .ok();
    }

    /// Makes the screensaver drawings Settings shows whose frames changed, one a pass of the loop and never in the
    /// pass that takes a touch, so a tap's frame doesn't wait for them.
    pub(super) fn saver_tick(&mut self, now: Instant, touched: bool) {
        if !self.saver_previews_at.is_some_and(|at| now >= at) || touched {
            return;
        }
        if !self.previews_shown() {
            self.saver_previews_at = None;
            return;
        }
        if self.previews_todo.is_empty() {
            self.previews_todo = self.previews_wanted();
        }
        while let Some((saver, card, row)) = self.previews_todo.pop() {
            if self.saver_preview(saver, card, row) {
                break;
            }
        }
        self.saver_previews_at = (!self.previews_todo.is_empty()).then_some(now);
    }

    /// The drawings Settings shows, last first: every offered screensaver's card and row on the page of them, and the
    /// chosen one's row on Settings → Screen.
    fn previews_wanted(&self) -> Vec<(Saver, bool, bool)> {
        let chosen = self.state.system.prefs.screensaver;
        if !self.view.settings.picker {
            return vec![(chosen, false, true)];
        }
        let mut savers = page::offered(&self.state);
        savers.sort_by_key(|sv| *sv == chosen);
        savers.into_iter().map(|sv| (sv, true, true)).collect()
    }

    /// Makes `saver`'s drawings unless its frame is as when they were made. True when it drew.
    fn saver_preview(&mut self, saver: Saver, card: bool, row: bool) -> bool {
        let at = *self.previews_now.get_or_insert(self.state.now);
        let (frame, key) = page::record(&mut self.state, &self.look, &self.renderer.fonts, saver, at);
        let previews = &mut self.state.saver.previews;
        let old = previews.iter().position(|p| p.saver == saver).map(|i| previews.swap_remove(i));
        let old = old.filter(|p| p.key == key);
        let keep = |img: Option<&Rc<crate::gfx::image::Image>>| img.cloned();
        let (has_card, has_row) =
            (old.as_ref().and_then(|p| keep(p.card.as_ref())), old.as_ref().and_then(|p| keep(p.row.as_ref())));
        let (need_card, need_row) = (card && has_card.is_none(), row && has_row.is_none());
        let (made_card, made_row) = if need_card || need_row {
            page::make(&frame, key, need_card, need_row, &self.renderer.fonts, &self.renderer.icons)
        } else {
            (None, None)
        };
        self.state.saver.previews.push(page::Preview {
            saver,
            key,
            card: made_card.or(has_card),
            row: made_row.or(has_row),
        });
        if need_card || need_row {
            self.dirty = true;
        }
        need_card || need_row
    }

    /// Settings' screensaver drawings are checked after this pass's frame: the page or the Screensaver row came into
    /// view, or the chosen screensaver changed.
    pub(super) fn saver_previews(&mut self) {
        self.previews_now.get_or_insert(self.state.now);
        self.previews_todo.clear();
        self.saver_previews_at = Some(Instant::now());
    }

    /// Settings no longer shows screensavers drawn small: they go, as Files drops its listing.
    pub(super) fn saver_previews_drop(&mut self) {
        self.previews_todo.clear();
        self.saver_previews_at = None;
        self.previews_now = None;
        self.state.saver.previews = Vec::new();
        if !self.view.standby {
            self.renderer.icons.stills.borrow_mut().clear();
        }
    }

    /// The backlight percent now: off while Off shows, else the operator's brightness.
    pub(super) fn backlight_target(&self) -> f64 {
        if self.view.standby && self.state.system.prefs.screensaver == Saver::Off {
            0.0
        } else {
            crate::panel::backlight::percent(Some(self.state.system.prefs.brightness))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::moonraker::Moonraker;
    use crate::screens::settings::Act;
    use crate::screens::Action;
    use crate::ui::frame::MemoryPanel;
    use std::path::Path;
    use std::sync::mpsc;

    fn app(fixture: &str) -> App {
        let (tx, _rx) = mpsc::channel();
        let mr =
            Moonraker::start(PathBuf::from("/nonexistent/vo-screen-saver-test.sock"), tx.clone(), Event::Moonraker);
        let mut app = App::new(Box::new(MemoryPanel::new(800, 480)), mr, tx, Instant::now());
        let (state, view) = crate::fixture::load(Path::new(fixture)).unwrap();
        app.state = state;
        app.view = view;
        app.state.saver.previews.clear();
        app
    }

    /// The loop's work after its frame, as `run` does it.
    fn pass(app: &mut App, touched: bool) {
        app.draw_if_due(Instant::now());
        app.touched = touched;
        app.system_tick(Instant::now());
    }

    fn made(app: &App) -> Vec<(Saver, bool, bool)> {
        let mut v: Vec<_> =
            app.state.saver.previews.iter().map(|p| (p.saver, p.card.is_some(), p.row.is_some())).collect();
        v.sort_by_key(|(s, _, _)| s.id());
        v
    }

    #[test]
    fn clock_frames_have_their_own_deadline_and_stop_after_wake() {
        let mut app = app("tests/fixtures/standby.json");
        let now = Instant::now();
        let sample = app.sampler.due();
        app.dirty = false;
        app.clock_tick(now);
        assert!(app.dirty);
        assert_eq!(app.clock_frame_at, Some(now + Duration::from_millis(250)));
        assert!(app.wake_at() <= now + Duration::from_millis(250));
        app.dirty = false;
        app.clock_tick(now + Duration::from_millis(249));
        assert!(!app.dirty);
        app.clock_tick(now + Duration::from_millis(250));
        assert!(app.dirty);
        assert_eq!(app.sampler.due(), sample, "animation does not accelerate printer samples");
        app.handle(Event::Touch(crate::panel::touch::Touch::Down(400.0, 240.0), now));
        assert!(!app.view.standby);
        app.clock_tick(now);
        assert_eq!(app.clock_frame_at, None);
        app.view.standby = true;
        app.state.system.prefs.screensaver = Saver::Logo;
        app.clock_tick(now);
        assert_eq!(app.clock_frame_at, None, "other screensavers keep their existing cadence");
    }

    #[test]
    fn a_tap_onto_settings_draws_before_the_screensaver_row() {
        let mut app = app("tests/fixtures/home.json");
        app.state.system.prefs.screensaver = Saver::Logo;
        pass(&mut app, false);
        app.act(Action::Tab(Tab::Settings));
        pass(&mut app, true);
        assert!(app.state.saver.previews.is_empty(), "nothing is drawn small in the pass that took the tap");
        pass(&mut app, false);
        assert_eq!(made(&app), [(Saver::Logo, false, true)], "then the chosen one's row only");
        // Leaving Settings drops it.
        app.act(Action::Tab(Tab::Home));
        pass(&mut app, true);
        assert!(app.state.saver.previews.is_empty());
    }

    #[test]
    fn the_page_makes_one_drawing_a_pass_and_only_what_changed() {
        let mut app = app("tests/fixtures/settings-screensaver.json");
        app.view.settings.picker = false;
        pass(&mut app, false);
        app.settings_act(Act::SaverPicker(true));
        let offered = page::offered(&app.state).len();
        let mut passes = 0;
        while app.saver_previews_at.is_some() {
            let before = app.state.saver.previews.iter().filter(|p| p.card.is_some()).count();
            pass(&mut app, false);
            let after = app.state.saver.previews.iter().filter(|p| p.card.is_some()).count();
            assert!(after <= before + 1, "at most one drawing a pass");
            passes += 1;
            assert!(passes <= offered + 1);
        }
        assert_eq!(made(&app).len(), offered);
        assert!(made(&app).iter().all(|(_, card, row)| *card && *row));
        // New data that changes only the Stats screensaver remakes only it.
        let keys: Vec<(Saver, u64)> = app.state.saver.previews.iter().map(|p| (p.saver, p.key)).collect();
        let ids = |app: &App| -> Vec<(Saver, u64)> {
            app.state.saver.previews.iter().map(|p| (p.saver, p.card.as_ref().unwrap().id)).collect()
        };
        let before = ids(&app);
        app.saver_reply(SaverReq::Totals, serde_json::json!({"job_totals": {"total_jobs": 999, "total_print_time": 7200.0, "total_filament_used": 1.0e6}}));
        app.saver_previews_at = Some(Instant::now());
        while app.saver_previews_at.is_some() {
            pass(&mut app, false);
        }
        let after = ids(&app);
        let changed: Vec<Saver> = before.iter().filter(|b| !after.contains(b)).map(|(s, _)| *s).collect();
        assert_eq!(changed, [Saver::Stats], "{keys:?}");
    }

    #[test]
    fn the_gallery_holds_the_print_showing_and_the_next_only_while_it_shows() {
        let mut app = app("tests/fixtures/saver-gallery.json");
        app.state.saver.pictures.clear();
        app.pictures_for = None;
        let wanted = app.pictures_wanted();
        let gallery = &app.state.saver.gallery;
        assert!(gallery.len() >= 2);
        assert_eq!(wanted.len(), 2, "{wanted:?}");
        assert_eq!(wanted[0], draw::slide_at(&app.state, app.state.now).unwrap().filename);
        // Awake, nothing is wanted, and what was read goes.
        app.view.standby = false;
        let img = Rc::new(Image::from_bgra(1, 1, 1, vec![0, 0, 0, 255]));
        app.state.saver.pictures.insert(wanted[0].clone(), img);
        app.saver_pictures();
        assert!(app.state.saver.pictures.is_empty());
        // A picture that comes after the screen woke isn't kept.
        app.saver_loaded(Loaded::Picture(wanted[1].clone(), Some(Image::from_bgra(2, 1, 1, vec![0, 0, 0, 255]))));
        assert!(app.state.saver.pictures.is_empty());
    }

    #[test]
    fn the_image_is_read_while_it_shows_and_goes_on_waking() {
        let mut app = app("tests/fixtures/saver-image.json");
        let fixtures = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures");
        let dir = std::env::temp_dir().join(format!("vo-saver-app-image-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        app.roots.insert("config".into(), dir.clone());
        app.state.saver = Default::default();
        // No picture: nothing to read, the clock shows, and the page doesn't offer it.
        app.saver_load(false);
        assert_eq!(app.state.saver.image_file, None);
        assert_eq!(draw::shown(&app.state), Saver::Clock);
        assert!(!page::offered(&app.state).contains(&Saver::Image));
        // VO UI saves one: Moonraker's notice has the screen look again, and it's read while it shows.
        std::fs::copy(fixtures.join("saver-image.jpg"), dir.join(saver::IMAGE_FILE)).unwrap();
        app.notify(
            "notify_filelist_changed",
            json!([{"action": "create_file", "item": {"root": "config", "path": saver::IMAGE_FILE}}]),
        );
        let file = app.state.saver.image_file.expect("the file is seen");
        assert!(page::offered(&app.state).contains(&Saver::Image));
        app.saver_image();
        assert!(app.loading.contains("saver-image"));
        // A picture read from the file before it was replaced isn't kept.
        let stale = (file.0 + 1, file.1);
        app.saver_loaded(Loaded::Image(stale, Some(Image::from_bgra(3, 1, 1, vec![0, 0, 0, 255]))));
        assert!(app.state.saver.image.is_none());
        app.saver_loaded(Loaded::Image(file, saver::decode_image(&dir.join(saver::IMAGE_FILE))));
        assert!(app.state.saver.image().is_some());
        assert_eq!(draw::shown(&app.state), Saver::Image);
        // Awake, it's dropped.
        app.view.standby = false;
        app.saver_image();
        assert!(app.state.saver.image.is_none());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn moonrakers_load_reports_dont_reach_the_loop() {
        assert!(App::handles("notify_status_update") && App::handles("notify_gcode_response"));
        assert!(!App::handles("notify_proc_stat_update"));
    }

    fn saver_asked(app: &App) -> Vec<SaverReq> {
        let mut asked: Vec<SaverReq> =
            app.pending.values().filter_map(|r| if let Req::Saver(r) = r { Some(*r) } else { None }).collect();
        asked.sort_by_key(|r| *r as u8);
        asked
    }

    #[test]
    fn a_print_that_ends_while_the_screen_sleeps_is_read() {
        let mut app = app("tests/fixtures/saver-stats.json");
        app.state.connected = true;
        app.view.standby = true;
        app.state.system.prefs.screensaver = Saver::Stats;
        app.state.saver.read_at = [Some(app.state.now); Part::COUNT];
        let job = json!({"filename": "a.gcode", "job_id": "1", "status": "completed", "end_time": 1.0, "metadata": {}});
        app.notify("notify_history_changed", json!([{"action": "added", "job": job}]));
        assert!(saver_asked(&app).is_empty(), "a print that starts changes nothing yet");
        app.notify("notify_history_changed", json!([{"action": "finished", "job": job}]));
        assert_eq!(saver_asked(&app), [SaverReq::Totals, SaverReq::First, SaverReq::Week]);
        // Awake, it's read the next time the screen sleeps.
        app.pending.clear();
        app.state.saver.waiting = Default::default();
        app.view.standby = false;
        app.state.saver.read_at = [Some(app.state.now); Part::COUNT];
        app.notify("notify_history_changed", json!([{"action": "finished", "job": job}]));
        assert!(saver_asked(&app).is_empty());
        app.saver_load(false);
        assert_eq!(saver_asked(&app).len(), 3);
    }

    #[test]
    fn a_screensaver_reads_only_what_it_shows_and_is_fresh_once_answered() {
        let mut app = app("tests/fixtures/home.json");
        app.state.connected = true;
        app.state.system.prefs.screensaver = Saver::Clock;
        app.saver_load(false);
        assert!(saver_asked(&app).is_empty(), "the Clock reads no history");
        app.state.system.prefs.screensaver = Saver::Stats;
        app.saver_load(false);
        assert_eq!(saver_asked(&app), [SaverReq::Totals, SaverReq::First, SaverReq::Week]);
        app.saver_load(false);
        assert_eq!(saver_asked(&app).len(), 3, "not asked again while waiting");
        // Refused, it's asked again; answered, it isn't for ten minutes.
        app.pending.clear();
        app.saver_refused(SaverReq::Totals);
        app.saver_refused(SaverReq::First);
        app.saver_refused(SaverReq::Week);
        app.saver_load(false);
        assert_eq!(saver_asked(&app).len(), 3);
        app.pending.clear();
        app.saver_reply(SaverReq::Totals, json!({"job_totals": {}}));
        app.saver_reply(SaverReq::First, json!({"jobs": []}));
        app.saver_reply(SaverReq::Week, json!({"jobs": []}));
        app.saver_load(false);
        assert!(saver_asked(&app).is_empty());
        app.saver_load(true);
        assert_eq!(saver_asked(&app), [SaverReq::Gallery], "the picker reads the rest");
    }
}
