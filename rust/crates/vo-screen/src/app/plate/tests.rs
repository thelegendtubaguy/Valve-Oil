use super::*;
use crate::app::{tests::app as home_app, Touch};
use crate::data::moonraker::Incoming;
use crate::data::print_queue::LAST;
use crate::screens;
use crate::screens::plate::PlateView;
use crate::screens::queue::QueueAct;
use crate::ui::frame::Frame;
use crate::ui::step::Step;
use std::path::Path;

/// The first and second queued prints of the fixtures.
const FIRST: &str = "a1b2c3d4";
const SECOND: &str = "b2c3d4e5";

fn fixture(name: &str) -> App {
    let mut a = home_app();
    (a.state, a.view) = crate::fixture::load(Path::new(&format!("tests/fixtures/{name}.json"))).unwrap();
    a
}

/// The fixture as the app has it once Klipper's status came in, with every file's metadata read.
fn app(name: &str) -> App {
    let mut a = fixture(name);
    a.queue_changed();
    a.after_status();
    a
}

fn status(a: &mut App, status: Value) {
    a.notify("notify_status_update", json!([status]));
}

fn queue_status(a: &mut App, fields: Value) {
    status(a, json!({ OBJECT: fields }));
}

fn frame(a: &App) -> Frame<Action> {
    screens::build(&a.state, &a.look, &a.view, &a.renderer.fonts, None)
}

fn offers(a: &App, action: impl Into<Action>) -> bool {
    let action = action.into();
    frame(a).hits.iter().any(|(_, hit)| *hit == action)
}

fn labels(a: &App) -> String {
    let text = |step| match step {
        Step::Text { text, .. } => Some(text),
        _ => None,
    };
    frame(a).items.into_iter().filter_map(|item| text(item.step)).collect::<Vec<_>>().join(" ")
}

fn page(a: &App) -> Option<plate::Page> {
    match pf::screen(&a.state, &a.view.print, &Job::read(&a.state.printer)) {
        Some(Screen::Plate(page)) => Some(page),
        _ => None,
    }
}

fn asks(a: &App) -> bool {
    page(a) == Some(plate::Page::Ask)
}

fn start(id: &str) -> PlateAct {
    PlateAct::Start(id.into())
}

fn sent(a: &App) -> usize {
    a.pending.values().filter(|r| matches!(r, Req::Plate(_))).count()
}

fn answer(a: &mut App, result: Result<Value, (i64, String)>) {
    let id = *a.pending.iter().find(|(_, r)| matches!(r, Req::Plate(_))).expect("an answer on its way").0;
    a.moonraker(Incoming::Reply { id, result });
}

fn metadata_asked(a: &App) -> Vec<String> {
    let name = |r: &Req| match r {
        Req::Meta(name) => Some(name.clone()),
        _ => None,
    };
    let mut files: Vec<String> = a.pending.values().filter_map(name).collect();
    files.sort();
    files
}

fn entries(files: &[&str]) -> Value {
    let entry = |(i, file): (usize, &&str)| json!({"id": format!("e{i}"), "file": file, "copies": 1, "slots": {}});
    Value::Array(files.iter().enumerate().map(entry).collect())
}

// ---- answers -----------------------------------------------------------------------------------------------------------

#[test]
fn a_start_is_sent_once_however_often_its_tapped() {
    let mut a = app("plate");
    assert!(asks(&a) && offers(&a, start(FIRST)) && offers(&a, start(LAST)));
    a.act(start(FIRST).into());
    assert_eq!(sent(&a), 1);
    assert!(!offers(&a, start(FIRST)) && !offers(&a, start(LAST)), "both answers wait");
    // A second tap may be on its way before the frame with the buttons off shows.
    a.act(start(FIRST).into());
    a.act(start(LAST).into());
    assert_eq!(sent(&a), 1);
}

#[test]
fn an_accepted_start_keeps_the_answers_off_until_the_print_shows() {
    let mut a = app("plate");
    a.act(start(FIRST).into());
    answer(&mut a, Ok(Value::Null));
    status(&mut a, json!({"extruder": {"temperature": 41.0}}));
    assert!(asks(&a) && !offers(&a, start(FIRST)));
    a.act(start(FIRST).into());
    assert_eq!(sent(&a), 0);
    status(&mut a, json!({"print_stats": {"state": "printing", "filename": "headphone_stand.gcode"}}));
    assert_eq!(page(&a), None);
    assert_eq!(a.view.print.plate, PlateView::default());
}

#[test]
fn an_accepted_start_that_never_shows_gives_the_answers_back() {
    let mut a = app("plate");
    a.act(start(FIRST).into());
    answer(&mut a, Ok(Value::Null));
    a.plate_status(Instant::now());
    assert!(!offers(&a, start(FIRST)));
    a.plate_status(Instant::now() + START_GRACE);
    assert!(offers(&a, start(FIRST)));
}

#[test]
fn a_refused_start_says_why_and_can_be_sent_again() {
    let mut a = app("plate");
    a.act(start(LAST).into());
    answer(&mut a, Err((400, "A print is running".into())));
    assert!(a.view.toast.as_ref().is_some_and(|t| t.text.contains("A print is running")));
    assert!(asks(&a) && offers(&a, start(LAST)));
    a.act(start(LAST).into());
    assert_eq!(sent(&a), 1);
}

#[test]
fn a_print_that_cant_start_offers_its_slots_and_the_next_that_can() {
    let mut a = app("plate-missing");
    assert!(!offers(&a, start(FIRST)));
    assert!(offers(&a, Action::Queue(QueueAct::Choose(FIRST.into()))) && offers(&a, start(SECOND)));
    a.act(start(FIRST).into());
    assert_eq!(sent(&a), 0);
    a.act(start(SECOND).into());
    assert_eq!(sent(&a), 1);

    let a = app("plate-again-missing");
    assert!(offers(&a, start(FIRST)) && !offers(&a, start(LAST)));

    let a = app("plate-none-ready");
    assert!(!frame(&a).hits.iter().any(|(_, hit)| matches!(hit, Action::Plate(PlateAct::Start(id)) if id != LAST)));
}

#[test]
fn no_answer_goes_to_a_printer_that_cant_take_it() {
    let mut a = app("plate");
    a.state.connected = false;
    a.act(start(FIRST).into());
    assert_eq!(sent(&a), 0);
    let mut a = app("plate");
    a.act(start("gone").into());
    assert_eq!(sent(&a), 0, "removed on the other UI meanwhile");
}

// ---- the wait for the timelapse ----------------------------------------------------------------------------------------

#[test]
fn a_wait_can_be_skipped_or_stopped_once_each() {
    let mut a = app("plate-video");
    assert_eq!(page(&a), Some(plate::Page::Video));
    assert!(offers(&a, PlateAct::SkipVideo) && offers(&a, PlateAct::StopWaiting));
    a.act(PlateAct::SkipVideo.into());
    a.act(PlateAct::SkipVideo.into());
    assert_eq!(sent(&a), 1);
    assert!(!offers(&a, PlateAct::SkipVideo));
    // The wait ends without the print: the question is back, with why.
    queue_status(&mut a, json!({"waiting": null, "error": "The file was deleted."}));
    assert!(asks(&a) && a.view.print.plate.sent.is_none());
    assert!(labels(&a).contains("deleted"), "{}", labels(&a));

    let mut a = app("plate-video");
    a.act(PlateAct::StopWaiting.into());
    a.act(PlateAct::StopWaiting.into());
    a.act(PlateAct::SkipVideo.into());
    assert_eq!(sent(&a), 1, "a stop isn't followed by a start");
}

#[test]
fn a_start_that_waits_for_the_timelapse_can_then_be_stopped() {
    let mut a = app("plate");
    a.act(start(FIRST).into());
    answer(&mut a, Ok(Value::Null));
    queue_status(&mut a, json!({"waiting": {"id": FIRST, "file": "headphone_stand.gcode"}, "saving": 10}));
    assert_eq!(page(&a), Some(plate::Page::Video));
    a.act(PlateAct::StopWaiting.into());
    assert_eq!(sent(&a), 1);
}

// ---- backups -----------------------------------------------------------------------------------------------------------

#[test]
fn a_backup_goes_first_in_the_saved_order() {
    let script =
        |to, saved: &[usize], candidates: &[usize]| use_backup(2, to, saved, candidates).params["script"].clone();
    assert_eq!(script(3, &[], &[3, 4]), "VO_BOX_BACKUPS SLOT=2 ORDER=3");
    assert_eq!(script(4, &[3], &[3, 4]), "VO_BOX_BACKUPS SLOT=2 ORDER=4,3");
    assert_eq!(script(4, &[3, 4, 5], &[3, 4]), "VO_BOX_BACKUPS SLOT=2 ORDER=4,3", "5 can't be a backup now");
}

#[test]
fn the_backup_page_closes_with_its_choice_and_when_it_has_no_use() {
    let mut a = app("plate-backups");
    assert_eq!(page(&a), Some(plate::Page::Backup(2)));
    let before = a.pending.len();
    a.act(PlateAct::UseBackup(2, 0).into());
    assert_eq!(a.pending.len(), before, "1A is no backup for 1C");

    let mut a = app("plate-backups");
    let before = a.pending.len();
    a.act(PlateAct::UseBackup(2, 3).into());
    a.act(PlateAct::UseBackup(2, 3).into());
    assert_eq!(a.pending.len(), before + 1);
    assert!(asks(&a));

    let mut a = app("plate-backups");
    a.act(PlateAct::Back.into());
    assert!(asks(&a) && offers(&a, PlateAct::Backup(2)));
    a.act(PlateAct::Backup(2).into());
    status(&mut a, json!({"vo_box_runout_continue": {"backup_editable": false}}));
    assert!(asks(&a) && !offers(&a, PlateAct::Backup(2)), "Klipper doesn't take a backup now");
}

#[test]
fn a_spool_put_in_while_the_backup_page_is_open_shows() {
    let mut a = app("plate-backups-none");
    let used = |a: &App| frame(a).hits.iter().any(|(_, hit)| matches!(hit, Action::Plate(PlateAct::UseBackup(2, 3))));
    assert!(!used(&a));
    let mut candidates = a.state.printer.get("vo_box_runout_continue", "backup_candidates").clone();
    candidates["2"] = json!([3]);
    status(&mut a, json!({"vo_box_runout_continue": {"backup_candidates": candidates}}));
    assert!(used(&a));
}

// ---- when it shows -----------------------------------------------------------------------------------------------------

#[test]
fn an_answer_or_a_change_elsewhere_moves_the_question_on() {
    // Started on VO UI.
    let mut a = app("plate");
    status(&mut a, json!({"print_stats": {"state": "printing", "filename": "headphone_stand.gcode"}}));
    assert_eq!(page(&a), None);

    // Emptied on VO UI: the print that ended is back.
    let mut a = app("plate");
    queue_status(&mut a, json!({"entries": [], "next": null}));
    assert_eq!(page(&a), None);
    assert_eq!(pf::screen(&a.state, &a.view.print, &Job::read(&a.state.printer)), Some(Screen::Finished));

    // Opened from Home, then emptied and filled again: it isn't open any more.
    let mut a = app("home-next");
    a.act(PlateAct::Ask.into());
    assert!(asks(&a));
    queue_status(&mut a, json!({"entries": []}));
    queue_status(&mut a, json!({"entries": entries(&["wall_hook.gcode"]), "next": "e0"}));
    assert_eq!(page(&a), None);
}

#[test]
fn a_lost_connection_or_klipper_takes_the_answer_with_it() {
    for lost in ["notify_klippy_shutdown", "notify_klippy_disconnected"] {
        let mut a = app("plate");
        a.act(start(FIRST).into());
        a.notify(lost, json!([]));
        assert!(a.view.print.plate.sent.is_none() && page(&a).is_none(), "{lost}");
    }
    let mut a = app("plate");
    a.act(start(FIRST).into());
    a.moonraker(Incoming::Disconnected);
    assert!(a.view.print.plate.sent.is_none() && page(&a).is_none());
}

#[test]
fn not_now_lasts_until_another_print_ends() {
    let mut a = app("plate");
    let before = a.pending.len();
    a.act(PlateAct::NotNow.into());
    assert_eq!(a.pending.len(), before, "it's only for this screen");
    assert_eq!(pf::screen(&a.state, &a.view.print, &Job::read(&a.state.printer)), None, "Home, not Finished");
    assert!(offers(&a, PlateAct::Ask) && offers(&a, start(FIRST)));
    queue_status(&mut a, json!({"next": SECOND}));
    assert_eq!(page(&a), None);

    // Home's next print opens it again, and Not now closes it again.
    a.act(PlateAct::Ask.into());
    assert!(asks(&a));
    a.act(PlateAct::NotNow.into());
    assert_eq!(page(&a), None);

    status(&mut a, json!({"print_stats": {"state": "printing", "filename": "wall_hook.gcode"}}));
    status(&mut a, json!({"print_stats": {"state": "cancelled"}}));
    assert!(asks(&a));
}

#[test]
fn a_print_that_ended_while_disconnected_asks_again() {
    let mut a = app("plate");
    a.act(PlateAct::NotNow.into());
    let mut job = a.state.last_job.clone().unwrap();
    job.job_id = "0000A4".into();
    a.last_job(Some(job));
    assert!(asks(&a));
}

#[test]
fn what_matters_more_comes_before_the_question() {
    // A stopped Klipper has its own page.
    let mut a = app("plate");
    a.state.printer.klippy = crate::data::printer::Klippy::Shutdown;
    assert_eq!(page(&a), None);
    assert!(!offers(&a, start(FIRST)));

    // An interrupted print that can be resumed, then discarded.
    let mut a = app("plate");
    let job = a.state.last_job.as_mut().unwrap();
    job.status = "interrupted".into();
    let id = job.job_id.clone();
    a.state.power_loss.layer = Some((id.clone(), Some(20)));
    assert_eq!(page(&a), None);
    a.state.power_loss.handled.push(id);
    assert!(asks(&a));

    // A bed drying filament.
    let mut a = app("plate");
    let drying = json!({"temperature": 80.0, "end_time": a.state.now + 3600.0});
    a.state.printer.merge(&json!({ "vo_bed_dry": drying }));
    assert_eq!(page(&a), None);
    a.state.printer.merge(&json!({"vo_bed_dry": {"temperature": null, "end_time": null}}));
    assert!(asks(&a));
}

#[test]
fn a_print_cancelled_for_a_motor_slip_says_so_before_the_question() {
    let mut a = app("plate-cancelled");
    let slip = json!({"filename": "planter_ribbed.gcode", "motor": "x", "cycles": 9, "belt_mm": 7.0,
        "slipped": a.state.now - 60.0, "started": a.state.now - 600.0, "cancelled": a.state.now - 58.0});
    a.state.printer.merge(&json!({"vo_step_loss_monitor": {"cancellation": slip}}));
    let shown = pf::screen(&a.state, &a.view.print, &Job::read(&a.state.printer));
    assert!(matches!(shown, Some(Screen::StepLoss(..))), "{shown:?}");
}

#[test]
fn the_strip_and_homes_next_print_open_the_queue() {
    assert!(offers(&app("printing-next"), Action::Queue(QueueAct::Show)));
    assert!(offers(&app("home-next"), Action::Queue(QueueAct::Show)));
    assert!(
        !offers(&app("printing"), Action::Queue(QueueAct::Show))
            && !offers(&app("home"), Action::Queue(QueueAct::Show))
    );
}

// ---- sleep -------------------------------------------------------------------------------------------------------------

#[test]
fn a_question_lets_the_screen_sleep_and_is_what_the_first_touch_shows() {
    let mut a = app("printing-next");
    a.view.tab = Tab::Spools;
    a.view.standby = true;
    status(&mut a, json!({"print_stats": {"state": "complete"}}));
    let now = Instant::now();
    a.system_tick(now);
    assert!(a.view.standby, "it doesn't wake the screen");
    assert_eq!(a.view.tab, Tab::Spools);
    assert!(a.wake(&Touch::Down(400.0, 240.0), now), "the touch only wakes it");
    assert!(!a.view.standby && a.view.tab == Tab::Home && asks(&a));
    assert_eq!(sent(&a), 0);
}

#[test]
fn waking_with_nothing_to_ask_keeps_the_page() {
    let mut a = app("printing-next");
    a.view.tab = Tab::Spools;
    a.view.standby = true;
    assert!(a.wake(&Touch::Down(400.0, 240.0), Instant::now()));
    assert_eq!(a.view.tab, Tab::Spools);
}

#[test]
fn files_queued_while_the_screen_sleeps_are_read_when_it_wakes() {
    let mut a = app("home");
    meta_reply(&mut a, "planter_ribbed.gcode");
    a.view.standby = true;
    queue_status(&mut a, json!({"entries": entries(&["a.gcode", "b.gcode"])}));
    assert!(metadata_asked(&a).is_empty());
    a.wake(&Touch::Down(400.0, 240.0), Instant::now());
    assert_eq!(metadata_asked(&a), ["a.gcode", "b.gcode"]);
}

// ---- the queue's files -------------------------------------------------------------------------------------------------

fn meta_reply(a: &mut App, file: &str) {
    let id = *a.pending.iter().find(|(_, r)| matches!(r, Req::Meta(name) if name == file)).expect(file).0;
    a.moonraker(Incoming::Reply { id, result: Ok(json!({"estimated_time": 60})) });
}

#[test]
fn queued_files_are_read_a_few_at_a_time_and_let_go_with_the_queue() {
    let files = ["a.gcode", "b.gcode", "c.gcode", "d.gcode", "e.gcode", "f.gcode"];
    let mut a = app("home");
    // Home reads the last print's file by itself.
    meta_reply(&mut a, "planter_ribbed.gcode");
    queue_status(&mut a, json!({ "entries": entries(&files) }));
    assert_eq!(metadata_asked(&a), files[..META_AT_ONCE]);
    for file in files {
        meta_reply(&mut a, file);
    }
    assert!(metadata_asked(&a).is_empty() && files.iter().all(|f| a.state.queue_meta(f).is_some()));
    queue_status(&mut a, json!({ "entries": entries(&files) }));
    assert!(metadata_asked(&a).is_empty(), "read once");
    queue_status(&mut a, json!({ "entries": entries(&files[4..]) }));
    assert!(!a.state.meta.contains_key("a.gcode") && a.state.meta.contains_key("f.gcode"));
}

#[test]
fn queued_files_are_read_one_at_a_time_while_a_print_runs() {
    let mut a = app("printing-next");
    queue_status(&mut a, json!({"entries": entries(&["a.gcode", "b.gcode"])}));
    assert_eq!(metadata_asked(&a), ["a.gcode"]);
    meta_reply(&mut a, "a.gcode");
    assert_eq!(metadata_asked(&a), ["b.gcode"]);
}

#[test]
fn a_changed_file_is_read_again() {
    let mut a = app("plate");
    assert!(metadata_asked(&a).is_empty());
    let change = |path: &str| json!([{"action": "modify_file", "item": {"root": "gcodes", "path": path}}]);
    a.notify("notify_filelist_changed", change("other.gcode"));
    assert!(metadata_asked(&a).is_empty());
    a.notify("notify_filelist_changed", change("parts/cable_clip.gcode"));
    assert_eq!(metadata_asked(&a), ["parts/cable_clip.gcode"]);
    assert!(a.state.queue_meta("parts/cable_clip.gcode").is_some(), "what was read shows meanwhile");
    meta_reply(&mut a, "parts/cable_clip.gcode");
    // A folder's change counts for the files in it.
    a.notify("notify_filelist_changed", change("parts"));
    assert_eq!(metadata_asked(&a), ["parts/cable_clip.gcode"]);
}

#[test]
fn only_the_pictures_home_needs_are_kept() {
    let mut a = app("plate");
    let keys: Vec<_> = plate::pictures(&a.state);
    assert!(keys.iter().any(|(file, _)| file == "headphone_stand.gcode") && keys.len() <= 2, "{keys:?}");
    status(&mut a, json!({"print_stats": {"state": "printing", "filename": "headphone_stand.gcode"}}));
    queue_status(&mut a, json!({"entries": entries(&["wall_hook.gcode", "parts/cable_clip.gcode"])}));
    let strip = plate::pictures(&a.state);
    assert_eq!(strip.len(), 1);
    assert_eq!(strip[0].0, "wall_hook.gcode");
    assert!(a.state.queue_pictures.keys().all(|key| strip.contains(key)));
}
