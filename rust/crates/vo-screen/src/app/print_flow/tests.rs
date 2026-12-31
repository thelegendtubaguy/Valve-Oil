use super::*;
use crate::app::{tests::app, Event, Touch};
use crate::data::i18n::Language;
use crate::screens::{self, Tab};
use crate::ui::frame::{Frame, MemoryPanel, Renderer};
use crate::ui::step::Step;
use serde_json::json;
use std::{path::Path, time::Duration};

fn runout() -> App {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/runout.json")).unwrap();
    a.state.system.prefs.language = Language::Russian;
    let p = &mut a.state.printer;
    let mut vars = p.get("save_variables", "variables").clone();
    vars["box_count"] = json!(2);
    // T1 printed from 1D when it ran out.
    vars["value_t1"] = json!("slot3");
    p.merge(&json!({"save_variables":{"variables":vars},"vo_box_runout_continue":{"runout_slot":3,"choices":[0,1,2,3,4,16]}}));
    a.after_status();
    a
}
fn frame(a: &App) -> Frame<Action> {
    screens::build(&a.state, &a.look, &a.view, &a.renderer.fonts, None)
}
fn labels(a: &App) -> String {
    frame(a)
        .items
        .into_iter()
        .filter_map(|item| match item.step {
            Step::Text { text, .. } => Some(text),
            _ => None,
        })
        .collect::<Vec<_>>()
        .join(" ")
}
fn tap(a: &mut App, action: PrintAction) {
    let action = Action::Print(action);
    let f = frame(a);
    let rect = f.hits.iter().find(|(_, hit)| *hit == action).unwrap().0;
    let (x, y) = (rect.center_x(), rect.center_y());
    assert_eq!(f.hit_at(x, y), Some(action));
    a.draw(Instant::now());
    for touch in [Touch::Down(x, y), Touch::Up(x, y)] {
        a.handle(Event::Touch(touch, Instant::now()));
    }
    assert!(a.draw_if_due(Instant::now()));
}
fn requests(a: &App) -> usize {
    a.pending.values().filter(|r| matches!(r, Req::Print(_))).count()
}

#[test]
fn ordinary_external_pause_keeps_its_resume_button() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/printing-paused-external.json")).unwrap();
    a.state.system.prefs.language = Language::Russian;
    assert!(labels(&a).contains("Филамент на внешней катушке закончился"));
    assert!(frame(&a).hits.iter().any(|(_, act)| *act == Action::Resume));
    a.act(Action::Resume);
    assert!(a.view.print.resume_sent.is_some());
    assert_eq!(a.view.print.recovery, Default::default());
}

#[test]
fn resume_waits_for_the_external_spools_load() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/printing-paused-external.json")).unwrap();
    let offers = |a: &App, action: Action| frame(a).hits.iter().any(|(_, act)| *act == action);
    for step in ["EXT_BITE", "EXT_LOAD"] {
        let task = json!({"flow_id":6,"current_queue":[step,"EXT_WIPE"],"current_step":step,"is_paused":true});
        a.state.printer.merge(&json!({"vo_box_motion":{"task":task}}));
        assert!(!offers(&a, Action::Resume) && offers(&a, Action::Tune) && offers(&a, Action::Cancel), "{step}");
    }
    let idle = json!({"flow_id":null,"current_queue":[],"current_step":"","is_paused":false});
    a.state.printer.merge(&json!({"vo_box_motion":{"task":idle}}));
    assert!(offers(&a, Action::Resume));
}

#[test]
fn runout_first_frame_and_delayed_reply() {
    let mut a = runout();
    let first = labels(&a);
    assert!(first.contains("Выбрать катушку") && first.contains("Загрузить и продолжить"), "{first}");
    for label in ["Рекомендуется", "Новая катушка", "Внешняя катушка"] {
        assert!(first.contains(label), "{first}");
    }
    // 1D is offered as a new spool, so retrying it would show it twice.
    assert!(!first.contains("Повторить попытку"), "{first}");
    tap(&mut a, PrintAction::SpoolPage(1));
    assert_eq!(requests(&a), 0);
    tap(&mut a, PrintAction::Continue(4));
    let waiting = labels(&a);
    assert!(waiting.contains("2A") && waiting.contains("Ждём ответа принтера"), "{waiting}");
    for action in [Action::Tune, Action::Cancel, Action::Stop] {
        assert!(a.hits.iter().any(|(_, hit)| *hit == action));
    }
    assert!(!a
        .hits
        .iter()
        .any(|(_, hit)| matches!(hit, Action::Print(PrintAction::Continue(_) | PrintAction::RetryRunout))));
    a.print_act(PrintAction::Continue(3));
    a.resume();
    assert_eq!(requests(&a), 1);
    let id = *a.pending.iter().find(|(_, r)| matches!(r, Req::Print(_))).unwrap().0;
    a.moonraker(crate::data::moonraker::Incoming::Reply { id, result: Ok(Value::Null) });
    // The printer's status may still bring the work; until then the card keeps waiting.
    assert_eq!(waiting, labels(&a));
    let answered = a.view.print.recovery.pending.unwrap().answered.unwrap();
    assert!(a.view.print.due().is_some_and(|due| due <= answered + runout::ANSWER_GRACE));
    a.print_tick(answered + runout::ANSWER_GRACE);
    // Answered with no work reported and still paused: the choices come back.
    let back = labels(&a);
    assert!(back.contains("Выбрать катушку") && !back.contains("не подтвердил"), "{back}");
    a.print_act(PrintAction::Continue(4));
    assert_eq!(requests(&a), 1);
}

#[test]
fn unanswered_runout_request_gives_the_choices_back() {
    let mut a = runout();
    tap(&mut a, PrintAction::SpoolPage(1));
    tap(&mut a, PrintAction::Continue(4));
    let at = a.view.print.recovery.pending.unwrap().at;
    assert!(a.view.print.due().is_some_and(|due| due <= at + BUSY_AT_MOST));
    a.print_tick(at + BUSY_AT_MOST);
    let warned = labels(&a);
    assert!(warned.contains("не подтвердил запрос") && warned.contains("2A"), "{warned}");
    assert!(a.view.print.due().is_none());
    // The choices work again, and nothing is sent until the operator taps.
    assert_eq!(requests(&a), 1);
    assert!(frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(PrintAction::Continue(4))));
    // A late refusal still says why.
    a.print_reply(Reply::Runout(at), Some("Late failure"));
    let late = labels(&a);
    assert!(late.contains("Late failure") && !late.contains("не подтвердил"), "{late}");
    tap(&mut a, PrintAction::Continue(4));
    assert_eq!(requests(&a), 2);
}

#[test]
fn runout_choices_stay_through_a_disconnect_with_nothing_sent() {
    let mut a = runout();
    a.moonraker(crate::data::moonraker::Incoming::Disconnected);
    let offline = labels(&a);
    assert!(offline.contains("Выбрать катушку") && !offline.contains("не подтвердил"), "{offline}");
    a.print_act(PrintAction::Continue(4));
    assert_eq!(requests(&a), 0);
    a.state.connected = true;
    a.reply(
        Req::Subscribe,
        json!({"status":{"vo_box_runout_continue":{"runout":true,"runout_slot":3,"choices":[3,16]}}}),
    );
    assert!(labels(&a).contains("Выбрать катушку"));
    assert_eq!(requests(&a), 0);
}

#[test]
fn a_refused_resubscribe_keeps_the_request_in_flight() {
    let mut a = runout();
    tap(&mut a, PrintAction::SpoolPage(1));
    tap(&mut a, PrintAction::Continue(4));
    a.klippy_lost();
    a.reply(
        Req::Subscribe,
        json!({"status":{"vo_box_runout_continue":{"runout":true,"runout_slot":3,"choices":[3,4,16]}}}),
    );
    assert!(a.view.print.recovery.pending.is_some_and(|q| q.slot == 4));
    assert!(labels(&a).contains("Ждём ответа принтера"));
    a.print_act(PrintAction::Continue(3));
    assert_eq!(requests(&a), 1);
    // A lost connection forgets the request, so the status after it decides.
    a.moonraker(crate::data::moonraker::Incoming::Disconnected);
    a.state.connected = true;
    a.reply(
        Req::Subscribe,
        json!({"status":{"vo_box_runout_continue":{"runout":true,"runout_slot":3,"choices":[3,4,16]}}}),
    );
    assert!(a.view.print.recovery.pending.is_none());
    assert!(labels(&a).contains("Выбрать катушку"));
}

#[test]
fn same_error_again_after_an_answer_gives_the_choices_back() {
    let mut a = runout();
    let status = |a: &mut App, v: Value| a.notify("notify_status_update", json!([v, 0]));
    status(&mut a, json!({"vo_box_runout_continue":{"error":"The external spool didn't load"}}));
    tap(&mut a, PrintAction::Continue(16));
    let at = a.view.print.recovery.pending.unwrap().at;
    a.print_reply(Reply::Runout(at), None);
    // `continuing` came and went between two status batches, leaving the same error.
    status(&mut a, json!({"extruder":{"temperature":200}}));
    let answered = a.view.print.recovery.pending.unwrap().answered.unwrap();
    a.print_tick(answered + runout::ANSWER_GRACE);
    let back = labels(&a);
    assert!(back.contains("The external spool didn't load") && !back.contains("Ждём"), "{back}");
}

#[test]
fn external_runout_keeps_the_hub_note_and_resume_asks_for_no_load() {
    let mut a = runout();
    let status = |a: &mut App, v: Value| a.notify("notify_status_update", json!([v, 0]));
    status(&mut a, json!({"vo_box_runout_continue":{"runout_slot":16,"choices":[0,1],"error":"Load failed"}}));
    let card = labels(&a);
    assert!(card.contains("Load failed") && card.contains("Подача через хаб Box"), "{card}");
    tap(&mut a, PrintAction::RetryRunout);
    let waiting = labels(&a);
    assert!(waiting.contains("Ждём ответа принтера") && !waiting.contains("Вставьте"), "{waiting}");
    status(&mut a, json!({"vo_pause_timeout":{"resuming":true}}));
    let live = labels(&a);
    assert!(live.contains("Возобновление печати") && !live.contains("Вставьте"), "{live}");
}

#[test]
fn runout_only_shows_the_reported_step_for_the_selected_slot() {
    let mut a = runout();
    tap(&mut a, PrintAction::Continue(3));
    assert!(labels(&a).contains("1D"));
    let status = |a: &mut App, v: Value| a.notify("notify_status_update", json!([v, 0]));
    status(
        &mut a,
        json!({"vo_box_runout_continue":{"continuing":3},"vo_pause_timeout":{"resuming":true},
        "vo_box_motion":{"task":{"current_queue":["BOX_HEAT","BOX_LOAD"],"current_step":"BOX_HEAT","active_slot":0}},"extruder":{"temperature":116,"target":245}}),
    );
    assert!(!labels(&a).contains("Нагрев сопла"));
    status(
        &mut a,
        json!({"vo_box_motion":{"task":{"current_queue":["BOX_HEAT","BOX_LOAD"],"current_step":"BOX_HEAT","active_slot":3}}}),
    );
    let hot = labels(&a);
    assert!(hot.contains("116 / 245 °C") && hot.contains("Нагрев сопла") && !hot.contains("Вставьте"), "{hot}");
    status(
        &mut a,
        json!({"vo_box_motion":{"task":{"current_queue":["BOX_HEAT","BOX_LOAD"],"current_step":"BOX_LOAD","active_slot":3}}}),
    );
    assert!(labels(&a).contains("Загрузка"));
    status(
        &mut a,
        json!({"vo_box_runout_continue":{"continuing":-1,"error":"Load failed"},"vo_pause_timeout":{"resuming":false}}),
    );
    assert!(labels(&a).contains("Load failed"));
    tap(&mut a, PrintAction::Continue(16));
    assert!(labels(&a).contains("Вставьте филамент после нагрева сопла"));
    let at = a.view.print.recovery.pending.unwrap().at;
    a.print_reply(Reply::Runout(at), Some("Rejected"));
    assert!(labels(&a).contains("Rejected"));
    // 1D holds filament the printer doesn't offer, so Resume may still help.
    status(&mut a, json!({"vo_box_runout_continue":{"choices":[0,1,2,4,16]}}));
    tap(&mut a, PrintAction::RetryRunout);
    a.print_reply(Reply::Runout(at), Some("Late"));
    assert!(labels(&a).contains("Ждём ответа принтера"));
    status(&mut a, json!({"vo_pause_timeout":{"resuming":true}}));
    assert!(labels(&a).contains("Возобновление печати"));
    status(&mut a, json!({"print_stats":{"state":"printing"}}));
    assert_eq!(a.view.print.recovery, Default::default());
    assert!(!labels(&a).contains("Возобновление печати"));
}

#[test]
fn runout_animation_only_damages_the_indicator() {
    for (w, h) in [(800, 480), (480, 272)] {
        let mut a = runout();
        tap(&mut a, PrintAction::Continue(0));
        use crate::gfx::geom::Scale;
        let scale = if w == 800 { Scale::of_800x480() } else { Scale::of_480x272() };
        let mut renderer = Renderer::with_scale(scale);
        let mut panel = MemoryPanel::new(w, h);
        let bg = a.look.theme.page;
        let due = a.sampler.due();
        a.print_tick(Instant::now());
        renderer.draw(frame(&a).items, bg, &mut panel);
        let at = a.view.print.due().unwrap();
        a.print_tick(at);
        let stats = renderer.draw(frame(&a).items, bg, &mut panel);
        assert!(stats.pixels > 0 && stats.pixels < 160 * 160, "{stats:?}");
        let mut full = MemoryPanel::new(w, h);
        Renderer::with_scale(scale).draw(frame(&a).items, bg, &mut full);
        assert!(panel.bgra == full.bgra);
        assert_eq!(due, a.sampler.due());
        a.view.standby = true;
        a.print_tick(at);
        assert!(a.view.print.recovery.frame_at.is_none());
        a.view.standby = false;
        a.view.tab = Tab::Files;
        a.print_tick(at + Duration::from_secs(1));
        assert!(a.view.print.recovery.frame_at.is_none());
    }
}

#[test]
fn only_the_external_spool_offered_points_to_it() {
    let mut a = runout();
    a.state.system.prefs.language = Language::English;
    a.notify("notify_status_update", json!([{"vo_box_runout_continue":{"choices":[16],"suggested":-1}}, 0]));
    let card = labels(&a);
    assert!(card.contains("continue from the external spool.") && card.contains("External spool"), "{card}");
}

#[test]
fn try_again_shows_only_when_it_can_help() {
    let mut a = runout();
    a.state.system.prefs.language = Language::English;
    let status = |a: &mut App, v: Value| a.notify("notify_status_update", json!([v, 0]));
    // 1D is listed as a new spool.
    assert!(!labels(&a).contains("Try 1D again"));
    // 1D has filament the printer doesn't offer.
    status(&mut a, json!({"vo_box_runout_continue":{"choices":[0,1,16]}}));
    assert!(labels(&a).contains("Try 1D again"));
    // Nothing at 1D's inlet.
    status(&mut a, json!({"box_stepper slot3":{"runout_button":1}}));
    assert!(!labels(&a).contains("Try 1D again"));
    assert!(!frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(PrintAction::RetryRunout)));
}

fn tangled() -> App {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/runout-tangled.json")).unwrap();
    a.after_status();
    a
}

/// The running tool prints from `slot`, loaded at the toolhead, as after a Box load during the pause.
fn tool_moved_to(a: &mut App, slot: &str) {
    let mut vars = a.state.printer.get("save_variables", "variables").clone();
    vars["value_t1"] = json!(slot);
    vars["slot_sync"] = json!(slot);
    a.notify("notify_status_update", json!([{"save_variables": {"variables": vars}}, 0]));
}

#[test]
fn a_tangle_says_the_box_couldnt_feed_and_continuing_unloads_it_first() {
    let mut a = tangled();
    let card = labels(&a);
    for text in [
        "Paused · The Box couldn't feed 1B",
        "Its spool may be tangled or stuck. Continue from a PLA slot in any color.",
        "Continuing unloads 1B first.",
        "Free 1B's filament, then Resume carries on from it.",
        "Resume print",
    ] {
        assert!(card.contains(text), "{text}: {card}");
    }
    assert!(!card.contains("External spool") && !card.contains("Try 1B again"), "{card}");
    a.state.system.prefs.language = Language::Russian;
    let card = labels(&a);
    for text in [
        "Пауза · Box не смог подать 1B",
        "Перед продолжением 1B будет выгружен.",
        "Освободите филамент 1B, и «Продолжить» продолжит печать с него.",
        "Продолжить печать",
    ] {
        assert!(card.contains(text), "{text}: {card}");
    }
    tap(&mut a, PrintAction::Continue(3));
    assert!(a.view.print.recovery.pending.is_some_and(|q| q.slot == 3 && q.load));
}

#[test]
fn a_tangle_with_no_material_reuses_the_any_material_hint() {
    let mut a = tangled();
    a.notify("notify_status_update", json!([{"vo_box_runout_continue": {"family": ""}}, 0]));
    let card = labels(&a);
    assert!(card.contains("Check the material first") && !card.contains("tangled or stuck"), "{card}");
    assert!(card.contains("Continuing unloads 1B first."), "{card}");
}

#[test]
fn a_tangle_resumes_from_the_tangled_slot() {
    let mut a = tangled();
    tap(&mut a, PrintAction::RetryRunout);
    assert!(a.view.print.recovery.pending.is_some_and(|q| q.slot == 1 && !q.load));
}

#[test]
fn resume_says_and_resumes_from_the_slot_the_tool_now_prints_from() {
    for tangle in [false, true] {
        let mut a = tangled();
        if !tangle {
            let status = json!({"vo_box_runout_continue": {"cause": "runout", "tangled": [], "choices": [0, 3, 16]},
                "box_stepper slot1": {"runout_button": 1}});
            a.notify("notify_status_update", json!([status, 0]));
            assert!(!labels(&a).contains("Try 1B again"), "nothing at 1B's inlet");
        }
        tool_moved_to(&mut a, "slot3");
        let card = labels(&a);
        assert!(card.contains("Resume carries on from 1D.") && card.contains("Resume print"), "{card}");
        assert!(!card.contains("Free 1B's filament") && !card.contains("Try 1B again"), "{card}");
        tap(&mut a, PrintAction::RetryRunout);
        assert!(a.view.print.recovery.pending.is_some_and(|q| q.slot == 3 && !q.load));
        a.notify("notify_status_update", json!([{"vo_pause_timeout": {"resuming": true}}, 0]));
        let live = labels(&a);
        assert!(live.contains("Resuming print") && live.contains("1D"), "{live}");
    }
}

#[test]
fn resume_shows_for_another_slot_only_while_its_loaded() {
    let mut a = runout();
    a.state.system.prefs.language = Language::English;
    // 1D is offered as a new spool, so Try 1D again doesn't show.
    assert!(!frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(PrintAction::RetryRunout)));
    let mut vars = a.state.printer.get("save_variables", "variables").clone();
    vars["value_t1"] = json!("slot0");
    vars["slot_sync"] = json!("slot2");
    a.notify("notify_status_update", json!([{"save_variables": {"variables": vars.clone()}}, 0]));
    assert!(!labels(&a).contains("Resume carries on"), "1A isn't loaded at the toolhead");
    vars["slot_sync"] = json!("slot0");
    a.notify("notify_status_update", json!([{"save_variables": {"variables": vars}}, 0]));
    assert!(labels(&a).contains("Resume carries on from 1A."));
}

/// A slip at print start that the monitor cancelled, with print_stats in `state` and `filename` loaded.
fn slipped(state: &str, filename: &str, cancelled: Option<f64>) -> App {
    let mut a = app();
    a.state.system.prefs.language = Language::English;
    a.state.printer.merge(&json!({
        "print_stats": {"state": state, "filename": filename},
        "vo_step_loss_monitor": {"slipped_cycles": {"x": 9}, "cancellation": {
            "filename": "part.gcode", "motor": "x", "cycles": 9, "belt_mm": 7.0,
            "slipped": 1000.0, "started": 990.0, "cancelled": cancelled}},
    }));
    a.state.last_job = crate::data::job::PastJob::from_job(
        &json!({"filename": "part.gcode", "status": "cancelled", "end_time": 1001.0}),
    );
    a.after_status();
    a
}
fn actions(a: &App) -> usize {
    a.pending.values().filter(|r| matches!(r, Req::Action)).count()
}

#[test]
fn step_loss_result_home_resets_the_file_qidis_cancel_leaves() {
    let mut a = slipped("cancelled", "part.gcode", Some(1001.0));
    let result = labels(&a);
    assert!(result.contains("Print cancelled automatically") && result.contains("X motor lost steps"), "{result}");
    tap(&mut a, PrintAction::Slip(1000.0, pf::SlipPage::Details));
    assert!(labels(&a).contains("Missed step cycles: 9"));
    tap(&mut a, PrintAction::Slip(1000.0, pf::SlipPage::Result));
    let sent = actions(&a);
    tap(&mut a, PrintAction::Slip(1000.0, pf::SlipPage::Home));
    assert_eq!(actions(&a), sent + 1, "Home sends the reset Done would have");
    // The reset clears the file and the report stays, so Home marks the job.
    a.state.printer.merge(&json!({"print_stats": {"state": "standby", "filename": ""}}));
    a.after_status();
    let job = Job::read(&a.state.printer);
    assert_eq!(pf::screen(&a.state, &a.view.print, &job), None);
    assert!(labels(&a).contains("Auto-cancelled"));
}

#[test]
fn step_loss_result_home_after_the_reset_sends_nothing() {
    let mut a = slipped("standby", "", Some(1001.0));
    let sent = actions(&a);
    tap(&mut a, PrintAction::Slip(1000.0, pf::SlipPage::Home));
    assert_eq!(actions(&a), sent);
    assert!(labels(&a).contains("Auto-cancelled"));
}

#[test]
fn step_loss_cancel_in_progress_offers_no_buttons() {
    let a = slipped("printing", "part.gcode", None);
    let shown = labels(&a);
    assert!(
        shown.contains("Cancelling print automatically") && shown.contains("Wait for the printer to stop"),
        "{shown}"
    );
    assert!(!frame(&a).hits.iter().any(|(_, hit)| matches!(hit, Action::Print(PrintAction::Slip(..)))));
}

#[test]
fn step_loss_report_only_for_the_state_it_belongs_to() {
    // A report the monitor hasn't marked cancelled, with the print over, and one marked cancelled while a print runs.
    for (state, cancelled) in [("cancelled", None), ("standby", None), ("printing", Some(1001.0))] {
        let a = slipped(state, "part.gcode", cancelled);
        assert_eq!(crate::screens::print_flow::finished::Slip::read(&a.state), None, "{state}");
        assert!(!labels(&a).contains("Auto-cancelled"), "{state}");
    }
    // An operator's cancel of another file keeps its plain label.
    let mut a = slipped("standby", "", Some(1001.0));
    a.state.last_job = crate::data::job::PastJob::from_job(
        &json!({"filename": "other.gcode", "status": "cancelled", "end_time": 1001.0}),
    );
    tap(&mut a, PrintAction::Slip(1000.0, pf::SlipPage::Home));
    let shown = labels(&a);
    assert!(shown.contains("Cancelled") && !shown.contains("Auto-cancelled"), "{shown}");
}

#[test]
fn objects_by_the_print_title_opens_objects() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/printing-objects.json")).unwrap();
    let home = labels(&a);
    assert!(home.contains("Objects") && home.contains("3 of 4"), "{home}");
    tap(&mut a, PrintAction::Objects);
    assert_eq!(a.view.print.page, Page::Objects);
    assert!(labels(&a).contains("Leave out"));
    tap(&mut a, PrintAction::Back);
    assert_eq!(a.view.print.page, Page::Main);

    // A file without objects has no Objects button.
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/printing.json")).unwrap();
    assert!(!frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(PrintAction::Objects)));
}

/// QIDI's Moonraker leaves the outlines out of the subscription (issue #935), so Objects queries them.
#[test]
fn objects_reads_the_outlines_the_subscription_lacks() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/objects-dots.json")).unwrap();
    let asked = |a: &App| a.pending.values().filter(|r| matches!(r, Req::Outlines)).count();
    let shapes = |a: &App| frame(a).items.iter().filter(|i| matches!(i.step, Step::Polygon { .. })).count();
    let page = a.view.print.page;
    a.view.print.page = Page::Main;
    a.print_tick(Instant::now());
    assert_eq!(asked(&a), 0, "only while Objects shows");

    a.view.print.page = page;
    a.print_tick(Instant::now());
    a.print_tick(Instant::now());
    assert_eq!((asked(&a), shapes(&a)), (1, 0));

    let mut objects = a.state.printer.get("exclude_object", "objects").clone();
    let count = objects.as_array().unwrap().len();
    for o in objects.as_array_mut().unwrap() {
        let (x, y) = (o["center"][0].as_f64().unwrap(), o["center"][1].as_f64().unwrap());
        o["polygon"] = json!([[x - 4.0, y - 4.0], [x + 4.0, y - 4.0], [x + 4.0, y + 4.0], [x - 4.0, y + 4.0]]);
    }
    a.pending.clear();
    a.reply(Req::Outlines, json!({"status": {"exclude_object": {"objects": objects}}}));
    a.print_tick(Instant::now());
    assert_eq!((asked(&a), shapes(&a)), (0, count));

    // Another object defined, as the file's start is read.
    let mut more = a.state.printer.get("exclude_object", "objects").clone();
    more.as_array_mut().unwrap().push(json!({"name": "Z", "center": [50, 50]}));
    a.state.printer.merge(&json!({"exclude_object": {"objects": more}}));
    a.print_tick(Instant::now());
    assert_eq!((asked(&a), shapes(&a)), (1, count));
}

#[test]
fn heater_keypad_opens_from_the_chart_and_goes_back_to_it() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/temps-chart.json")).unwrap();
    tap(&mut a, PrintAction::Keypad("extruder".into()));
    assert!(matches!(&a.view.print.overlay, Some(Overlay::Keypad { heater, .. }) if heater == "extruder"));
    a.act(Action::Print(PrintAction::Key(Key::Cancel)));
    assert_eq!(a.view.print.overlay, Some(Overlay::Temps));
}

#[test]
fn pressure_advance_steps_by_a_thousandth() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/tune.json")).unwrap();
    tap(&mut a, PrintAction::Step(Knob::PressureAdvance, true));
    assert_eq!(pf::shown(&a.state, &a.view.print, &Knob::PressureAdvance), 0.033);
    let p = &a.state.printer;
    assert_eq!(
        pf::command(p, &Knob::PressureAdvance, 0.033, 0.032).as_deref(),
        Some("SET_PRESSURE_ADVANCE ADVANCE=0.033")
    );
    assert_eq!(pf::command(p, &Knob::PressureAdvance, 0.032, 0.032), None);
    a.state.printer.merge(&json!({"extruder": {"pressure_advance": 0.0}}));
    a.view.print.pending.clear();
    assert_eq!(pf::next(&a.state, &a.view.print, &Knob::PressureAdvance, false), None, "not below 0");
}

#[test]
fn a_tool_with_no_slot_offers_box_slots_and_never_resume() {
    // Resuming one shut Klipper down (issue #903).
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/runout-no-slot.json")).unwrap();
    a.after_status();
    for slot in [4, 16] {
        a.notify("notify_status_update", json!([{"vo_box_runout_continue": {"runout_slot": slot}}, 0]));
        let card = labels(&a);
        for text in ["Paused · T4 has no Box slot", "Choose a spool", "The file has PLA for T4", "1A", "1D"] {
            assert!(card.contains(text), "{text}: {card}");
        }
        assert!(!card.contains("Resume") && !card.contains("again") && !card.contains("External spool"), "{card}");
        assert!(!frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(PrintAction::RetryRunout)));
    }
    a.state.system.prefs.language = Language::Russian;
    let card = labels(&a);
    assert!(card.contains("Пауза · Для T4 нет слота Box") && card.contains("В файле для T4 указан PLA"), "{card}");
    tap(&mut a, PrintAction::Continue(3));
    assert!(a.view.print.recovery.pending.is_some_and(|q| q.slot == 3 && q.load));
}

/// A print measures a new filament itself, at its start and at a filament change, and Skip ends either.
#[test]
fn skip_ends_a_prints_measurement_and_is_ready_for_the_next() {
    use crate::screens::filament_measure::Act;
    for (fixture, paused) in
        [("printing-measuring.json", false), ("print-start-measuring.json", false), ("printing-measuring.json", true)]
    {
        let mut a = app();
        (a.state, a.view) = crate::fixture::load(&Path::new("tests/fixtures").join(fixture)).unwrap();
        let skip = Action::FilamentMeasure(Act::Stop);
        let offers = |a: &App| frame(a).hits.iter().any(|(_, act)| *act == skip);
        if paused {
            a.state.printer.merge(&json!({"print_stats": {"state": "paused"}}));
            assert!(!offers(&a), "the pause's own card has its place");
            continue;
        }
        assert!(offers(&a) && labels(&a).contains("Measuring QIDI PLA Matte"), "{fixture}");
        a.act(skip.clone());
        assert_eq!(a.pending.values().filter(|r| matches!(r, Req::Action)).count(), 1);
        assert!(!offers(&a), "once is enough");
        a.print_tick(Instant::now());
        assert!(!offers(&a), "until it ends");
        for running in [false, true] {
            a.state.printer.merge(&json!({"vo_pressure_curve": {"running": running}}));
            a.print_tick(Instant::now());
            assert_eq!(offers(&a), running, "{fixture}");
        }
    }
}

#[test]
fn nothing_on_the_print_pages_sends_before_klipper_is_ready() {
    use pf::PauseEdit;
    let tune =
        [PrintAction::Step(Knob::Speed, true), PrintAction::Step(Knob::ZOffset, false), PrintAction::PolarCooler];
    let pages = [
        ("tune-polar-cooler", tune.to_vec()),
        ("temps-chart", vec![PrintAction::Step(Knob::Heater("extruder".into()), true)]),
        ("temps-keypad", vec![PrintAction::Key(Key::Off)]),
        ("pause-at-layer", vec![PrintAction::Pause(PauseEdit::Accept)]),
        ("objects-ask", vec![PrintAction::LeaveOut("clip_1".into())]),
    ];
    for (name, page_actions) in pages {
        let mut a = app();
        (a.state, a.view) = crate::fixture::load(&Path::new("tests/fixtures").join(format!("{name}.json"))).unwrap();
        // The keypad's heater is on, so Off has something to turn off.
        a.state.printer.merge(&json!({"heater_generic chamber": {"target": 45.0}}));
        let now = Instant::now();
        a.state.printer.unanswered = true;
        let (sent, before) = (actions(&a), a.view.print.clone());
        // The keypad's keys and the question stay as they are, and a touch on them does nothing.
        let drawn = matches!(name, "tune-polar-cooler" | "temps-chart" | "pause-at-layer");
        for action in &page_actions {
            assert!(
                !drawn || !frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(action.clone())),
                "{action:?}"
            );
            a.print_act(action.clone());
            assert_eq!(a.view.print, before, "{action:?} leaves the page as it was");
        }
        a.print_tick(now + Duration::from_secs(1));
        assert_eq!(actions(&a), sent, "{name}");
        a.state.printer.unanswered = false;
        for action in page_actions {
            assert!(
                !drawn || frame(&a).hits.iter().any(|(_, hit)| *hit == Action::Print(action.clone())),
                "{action:?}"
            );
            a.print_act(action);
        }
        a.print_tick(Instant::now() + pf::SETTLE_TAPS);
        assert!(actions(&a) > sent, "{name}");
    }
}

#[test]
fn objects_cant_be_left_out_before_klipper_is_ready() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/objects.json")).unwrap();
    let asks = |a: &App| frame(a).hits.iter().any(|(_, hit)| matches!(hit, Action::Print(PrintAction::Ask(_))));
    assert!(asks(&a));
    a.state.printer.unanswered = true;
    assert!(!asks(&a));
}

#[test]
fn taps_waiting_as_klipper_goes_away_are_forgotten() {
    let mut a = app();
    (a.state, a.view) = crate::fixture::load(Path::new("tests/fixtures/tune.json")).unwrap();
    let was = pf::shown(&a.state, &a.view.print, &Knob::ZOffset);
    a.print_act(PrintAction::Step(Knob::ZOffset, true));
    assert_ne!(pf::shown(&a.state, &a.view.print, &Knob::ZOffset), was);
    a.state.printer.unanswered = true;
    a.dirty = false;
    let (sent, now) = (actions(&a), Instant::now());
    a.print_tick(now);
    assert!(a.dirty && a.view.print.pending.is_empty());
    assert_eq!(pf::shown(&a.state, &a.view.print, &Knob::ZOffset), was);
    a.state.printer.unanswered = false;
    a.print_tick(now + pf::SETTLE_TAPS);
    assert_eq!(actions(&a), sent, "a Z offset tapped before isn't sent after");
}
