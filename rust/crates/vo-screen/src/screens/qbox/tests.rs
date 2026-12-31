use super::*;
use crate::data::box_model::TagFormat;
use crate::fixture;
use crate::gfx::color::Theme;
use crate::gfx::text::Fonts;
use crate::screens::{build, Look};
use serde_json::json;
use std::path::Path;

fn load(name: &str) -> (State, View) {
    fixture::load(&Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name)).unwrap()
}

fn scripts(effects: &[Effect]) -> Vec<String> {
    effects
        .iter()
        .filter_map(|e| match e {
            Effect::Send(c) | Effect::Box(_, c) if c.method == "printer.gcode.script" => {
                c.params["script"].as_str().map(String::from)
            }
            _ => None,
        })
        .collect()
}

/// The actions a frame offers, to check what's enabled.
fn targets(s: &State, v: &View) -> Vec<Action> {
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    build(s, &look, v, &fonts, None).hits.into_iter().map(|(_, a)| a).collect()
}

#[test]
fn selection_follows_the_loaded_slot_then_the_operator() {
    let (mut s, mut v) = load("box.json");
    let b = model::derive(&s);
    assert_eq!(selected(&b, &v.qbox), Some(1));
    assert_eq!(unit(&b, &v.qbox), 1);
    act(&mut v, &mut s, BoxAction::Unit(2));
    assert_eq!(selected(&b, &v.qbox), Some(4), "Box 2's first slot with filament");
    v.qbox.selected = Some(EXTERNAL_SLOT);
    assert_eq!(selected(&b, &v.qbox), Some(EXTERNAL_SLOT));
}

#[test]
fn slot_buttons_send_what_vo_ui_sends() {
    let (mut s, mut v) = load("box.json");
    let offered = targets(&s, &v);
    // 1B is loaded. Neither it nor a spare can start a tag read.
    assert!(!offered.contains(&BoxAction::Load(1).into()));
    for a in [BoxAction::Unload(1), BoxAction::Cut, BoxAction::Edit(1), BoxAction::Heater(1)] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Unload(1))), vec!["UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Load(0))), vec!["LOAD_FILAMENT_CONTROL SLOT=0"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Cut)), vec!["VO_CUT_FILAMENT"]);
    assert!(!offered.contains(&BoxAction::ReadTag(1).into()));
    assert!(act(&mut v, &mut s, BoxAction::ReadTag(2)).is_empty());
    // Load of the loaded slot, and anything on an empty slot, sends nothing.
    assert!(act(&mut v, &mut s, BoxAction::Load(1)).is_empty());
    assert!(act(&mut v, &mut s, BoxAction::ReadTag(3)).is_empty());
}

#[test]
fn the_external_spool_only_blocks_a_box_read_with_filament_in_the_hub() {
    let (mut s, mut v) = load("box.json");
    set_vars(&mut s, &[("slot_sync", json!("slot16")), ("last_load_slot", json!("slot16"))]);
    v.qbox.selected = Some(1);
    for hub in [1, 0] {
        s.printer.merge(&json!({"box_extras": {"b_endstop_state": hub},
            "filament_switch_sensor filament_switch_sensor": {"filament_detected": true}}));
        assert_eq!(targets(&s, &v).contains(&BoxAction::ReadTag(1).into()), hub == 1);
        let effects = act(&mut v, &mut s, BoxAction::ReadTag(1));
        if hub == 1 {
            assert_eq!(scripts(&effects), vec!["READ_RFID SLOT=1"]);
        } else {
            assert!(effects.is_empty());
        }
    }
}

#[test]
fn a_loaded_path_explains_the_missing_read_in_both_views() {
    let (mut s, mut v) = load("box.json");
    s.system.prefs.language = crate::data::i18n::Language::Russian;
    set_vars(&mut s, &[("last_load_slot", json!("slot0")), ("slot_sync", json!("slot0"))]);
    v.qbox.selected = Some(1);
    let hint = "Чтобы считать метку, выгрузите филамент из 1A.";
    for editing in [false, true] {
        if editing {
            act(&mut v, &mut s, BoxAction::Edit(1));
            edit(&v);
        }
        let frame = build(&s, &Look::new(&s.identity), &v, &Fonts::new(), None);
        let note = frame
            .items
            .iter()
            .find(|item| matches!(&item.step, crate::ui::step::Step::Text { text, .. } if text == hint))
            .expect("single-line unload hint");
        let button = if editing { BoxAction::Save } else { BoxAction::Load(1) };
        let (row, _) = frame.hits.iter().find(|(_, action)| *action == button.clone().into()).unwrap();
        assert!(note.bounds.bottom() as f32 <= row.y);
        assert!(!frame.hits.iter().any(|(_, action)| *action == BoxAction::ReadTag(1).into()));
        assert!(act(&mut v, &mut s, BoxAction::ReadTag(1)).is_empty());
    }
    set_vars(&mut s, &[("slot_sync", json!("slot-1"))]);
    s.printer.merge(&json!({"box_extras": {"b_endstop_state": 1},
        "filament_switch_sensor filament_switch_sensor": {"filament_detected": false}}));
    assert!(!texts(&s, &v).join(" ").contains(hint));
    assert!(targets(&s, &v).contains(&BoxAction::ReadTag(1).into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::ReadTag(1))), vec!["READ_RFID SLOT=1"]);
}

#[test]
fn nothing_runs_while_klipper_isnt_ready_or_during_a_print() {
    let (mut s, mut v) = load("box.json");
    s.printer.klippy = crate::data::printer::Klippy::Shutdown;
    let offered = targets(&s, &v);
    for a in [BoxAction::Unload(1), BoxAction::Cut, BoxAction::ReadTag(1), BoxAction::Heater(1)] {
        assert!(!offered.contains(&a.clone().into()), "{a:?} offered with Klipper stopped");
        assert!(act(&mut v, &mut s, a).iter().all(|e| !matches!(e, Effect::Send(_))));
    }
    let (mut s, mut v) = load("box.json");
    s.printer.merge(&serde_json::json!({"print_stats": {"state": "printing"}}));
    assert!(act(&mut v, &mut s, BoxAction::Load(0)).is_empty());
    let b = model::derive(&s);
    let slot = b.slot(0).unwrap().clone();
    assert!(!model::slot_actions(&b, &slot).load);
}

#[test]
fn failed_flow_offers_retry_and_stop() {
    let (mut s, mut v) = load("box-failed.json");
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Retry.into()) && offered.contains(&BoxAction::StopFlow.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Retry)), vec!["FLOW_RETRY"]);
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::StopFlow)), vec!["FLOW_STOP"]);
}

#[test]
fn filament_page_saves_what_vo_ui_saves() {
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Edit(1));
    let Page::Edit(e) = &v.qbox.page else { panic!("no filament page") };
    assert_eq!(e.picked.filament.as_deref(), Some("QFA02"));
    // PETG keeps the brand when it makes PETG.
    act(&mut v, &mut s, BoxAction::Type("PETG".into()));
    act(&mut v, &mut s, BoxAction::Brand("Polymaker".into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    let sent = scripts(&act(&mut v, &mut s, BoxAction::Save));
    assert_eq!(
        sent,
        vec!["SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFB12\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""]
    );
    assert_eq!(v.qbox.page, Page::Slots);
    // Nothing changed, nothing sent.
    act(&mut v, &mut s, BoxAction::Edit(1));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
    // Save waits while the Box is busy.
    act(&mut v, &mut s, BoxAction::Edit(1));
    act(&mut v, &mut s, BoxAction::Type("PETG".into()));
    s.printer.merge(&serde_json::json!({"vo_box_motion": {"busy": true}}));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
}

#[test]
fn heat_starts_with_or_without_a_time() {
    let (mut s, mut v) = load("box-heat.json");
    let Page::Heater(h) = &v.qbox.page else { panic!("no heater page") };
    assert_eq!((h.heat_to, h.turn_off), (45.0, TurnOff::Hours(4)));
    let sent = scripts(&act(&mut v, &mut s, BoxAction::StartHeat));
    assert_eq!(sent, vec!["BOX_START_DRYING BOX=1 TEMP=45 TIME=4"]);
    assert_eq!(v.qbox.page, Page::Slots, "back to the slots, as VO UI's dialog closes");

    // Never, the default, holds the target until turned off.
    let (mut s, mut v) = load("box-heat.json");
    act(&mut v, &mut s, BoxAction::TurnOff(TurnOff::Never));
    act(&mut v, &mut s, BoxAction::HeatTo(50));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::StartHeat)),
        vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=50"]
    );

    // The stepper takes any whole number of hours from 1 to 24.
    let (mut s, mut v) = load("box-heat.json");
    act(&mut v, &mut s, BoxAction::TurnOff(TurnOff::Hours(30)));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::StartHeat)), vec!["BOX_START_DRYING BOX=1 TEMP=45 TIME=24"]);
}

#[test]
fn a_running_heat_changes_its_target_or_time() {
    let (s, v) = load("box-heating.json");
    let Page::Heater(h) = &v.qbox.page else { panic!("no heater page") };
    assert_eq!((h.heat_to, h.turn_off), (55.0, TurnOff::Keep));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::HeatOff.into()));
    assert!(!offered.contains(&BoxAction::StartHeat.into()), "nothing changed yet");
    // The stepper starts from the hours left, 1 h 50 m rounded up.
    assert!(offered.contains(&BoxAction::TurnOff(TurnOff::Hours(3)).into()));
    assert!(offered.contains(&BoxAction::TurnOff(TurnOff::Hours(1)).into()));

    let run = |actions: &[BoxAction]| {
        let (mut s, mut v) = load("box-heating.json");
        for a in actions {
            act(&mut v, &mut s, a.clone());
        }
        scripts(&act(&mut v, &mut s, BoxAction::StartHeat))
    };
    // Another temperature alone keeps the time running.
    assert_eq!(run(&[BoxAction::HeatTo(50)]), vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=50"]);
    // Hours start the time again, with the chosen target.
    assert_eq!(
        run(&[BoxAction::HeatTo(50), BoxAction::TurnOff(TurnOff::Hours(8))]),
        vec!["BOX_START_DRYING BOX=1 TEMP=50 TIME=8"]
    );
    // Never ends the time and puts the target straight back.
    assert_eq!(
        run(&[BoxAction::TurnOff(TurnOff::Never)]),
        vec!["BOX_STOP_DRYING BOX=1\nSET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=55"]
    );
    assert!(run(&[]).is_empty(), "nothing changed, nothing sent");

    let (mut s, mut v) = load("box-heating.json");
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::HeatOff)),
        vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=0"]
    );
}

#[test]
fn heat_is_limited_by_the_filaments_and_not_by_prints() {
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Heater(1));
    assert!(matches!(v.qbox.page, Page::Heater(_)));
    // Heat goes up to the filaments' lowest Box limit, PLA's 50 °C here.
    act(&mut v, &mut s, BoxAction::HeatTo(60));
    assert!(act(&mut v, &mut s, BoxAction::StartHeat).is_empty());
    act(&mut v, &mut s, BoxAction::HeatTo(50));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::StartHeat)),
        vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=50"]
    );
    // During a print, timed heat starts as it does between prints.
    let (mut s, mut v) = load("box-heat.json");
    s.printer.merge(&serde_json::json!({"print_stats": {"state": "printing"}}));
    assert!(targets(&s, &v).contains(&BoxAction::StartHeat.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::StartHeat)), vec!["BOX_START_DRYING BOX=1 TEMP=45 TIME=4"]);
    // Without Valve Oil's timed heat there's no time to choose.
    let (mut s, mut v) = load("box-heat.json");
    s.printer.objects.retain(|o| o != "vo_box_heat");
    assert!(!targets(&s, &v).contains(&BoxAction::TurnOff(TurnOff::Never).into()));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::StartHeat)),
        vec!["SET_HEATER_TEMPERATURE HEATER=heater_box1 TARGET=45"]
    );
}

#[test]
fn homes_unload_and_strip_open_the_box_tab() {
    let (mut s, mut v) = load("box.json");
    v.tab = Tab::Home;
    let effects = act(&mut v, &mut s, BoxAction::Open(Some(4)));
    assert!(scripts(&effects).is_empty());
    assert_eq!((v.tab, v.qbox.unit, v.qbox.selected), (Tab::Box, Some(2), Some(4)));
    act(&mut v, &mut s, BoxAction::Open(None));
    assert_eq!(v.qbox.unit, Some(1));
}

#[test]
fn external_spool_without_a_box() {
    let (mut s, mut v) = load("box-external.json");
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(EXTERNAL_SLOT).into()));
    assert!(!offered.contains(&BoxAction::Unload(EXTERNAL_SLOT).into()), "nothing at the toolhead");
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Load(EXTERNAL_SLOT))), vec!["LOAD_FILAMENT_CONTROL SLOT=16"]);
}

#[test]
fn a_box_left_out_of_box_cfg_gets_a_tab_with_vo_uis_warning() {
    // Issue #836: the Box monitor leaves out a Box whose firmware Klipper can't use, and `vo_printer_warnings` names
    // it, as VO UI shows it.
    let (mut s, mut v) = load("box-left-out.json");
    let b = model::derive(&s);
    let out = model::LeftOut { number: 2, product: "QIDI_BOX_V1_1.1.1".into(), support: false };
    assert_eq!(b.left_out, vec![out]);
    assert_eq!((unit(&b, &v.qbox), selected(&b, &v.qbox)), (2, None));
    let shown = texts(&s, &v).join(" ");
    for text in ["Box 2 is left out because of its firmware.", "QIDI_BOX_V1_1.1.1", "./box-firmware.sh"] {
        assert!(shown.contains(text), "{text}: {shown}");
    }
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Unit(1).into()) && offered.contains(&BoxAction::Select(EXTERNAL_SLOT).into()));
    assert!(!offered.iter().any(|a| matches!(a, Action::Box(BoxAction::Select(i)) if *i != EXTERNAL_SLOT)), "no slots");
    // The external spool's panel takes the card's place, and Box 2's tab goes back to the card.
    act(&mut v, &mut s, BoxAction::Select(EXTERNAL_SLOT));
    assert_eq!((unit(&b, &v.qbox), selected(&b, &v.qbox)), (2, Some(EXTERNAL_SLOT)));
    assert!(!texts(&s, &v).join(" ").contains("left out"));
    assert!(targets(&s, &v).contains(&BoxAction::Unit(2).into()));
    act(&mut v, &mut s, BoxAction::Unit(2));
    assert!(texts(&s, &v).join(" ").contains("left out"));
    act(&mut v, &mut s, BoxAction::Unit(1));
    assert_eq!(selected(&model::derive(&s), &v.qbox), Some(1), "Box 1's slots as before");

    // Once a read found firmware Valve Oil can't update yet, the card says where the support issue is.
    let (mut s, v) = load("box-left-out-only.json");
    let b = model::derive(&s);
    assert_eq!((b.base.box_count, unit(&b, &v.qbox)), (0, 1));
    let shown = texts(&s, &v).join(" ");
    assert!(shown.contains("Box 1's firmware warning links a prefilled support issue"), "{shown}");
    assert!(!shown.contains("box-firmware.sh"));
    for language in ["fr", "hu", "ru", "zh", "ja"] {
        s.system.prefs.language = crate::data::i18n::Language::from_value(&json!(language));
        let shown = texts(&s, &v).join(" ");
        assert!(shown.contains("QIDI_BOX_V2_1.1.3") && !shown.contains("left out"), "{language}: {shown}");
    }

    // Flashed, the Box is in box.cfg under the same number, and its warning goes.
    let (mut s, v) = load("box-left-out.json");
    s.printer.merge(&json!({"vo_printer_warnings": {"warnings": []}}));
    let b = model::derive(&s);
    assert!(b.left_out.is_empty());
    assert_eq!(unit(&b, &v.qbox), 1, "Box 2 isn't a Box any more");
    assert!(!targets(&s, &v).contains(&BoxAction::Unit(2).into()));
    // A Box numbered within box.cfg's isn't taken for one left out, and nothing shows while Klipper isn't ready.
    let (mut s, _) = load("box-left-out.json");
    s.printer.merge(&json!({"vo_printer_warnings": {"warnings": [{"id": "box_left_out_box1", "product": "X"}]}}));
    assert!(model::derive(&s).left_out.is_empty());
    let (mut s, _) = load("box-left-out.json");
    s.printer.klippy = crate::data::printer::Klippy::Startup;
    assert!(model::derive(&s).left_out.is_empty());
}

#[test]
fn a_box_without_valve_oils_firmware_keeps_its_slots_to_unload_and_eject() {
    // `vo_box_motion` leaves out a Box in box.cfg that isn't on the Valve Oil Box firmware, and `vo_printer_warnings`
    // names it, as VO UI shows it.
    let warn = |ids: &[&str]| {
        let list: Vec<_> =
            ids.iter().map(|id| json!({"id": id, "level": "warning", "title": "", "message": ""})).collect();
        json!({"vo_printer_warnings": {"warnings": list}})
    };
    let (mut s, mut v) = load("box.json");
    s.commands.push("VO_BOX_RFID_WRITE".into());
    set_vars(&mut s, &[("slot_sync", json!("slot-1")), ("last_load_slot", json!("slot16"))]);
    s.printer.merge(&json!({"box_extras": {"b_endstop_state": 1},
        "filament_switch_sensor filament_switch_sensor": {"filament_detected": false}}));
    act(&mut v, &mut s, BoxAction::Unit(2));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(4).into()) && offered.contains(&BoxAction::ReadTag(4).into()));

    s.printer.merge(&warn(&["box_firmware_not_valve_oil_box2"]));
    let b = model::derive(&s);
    assert_eq!(b.needs_firmware, vec![model::NeedsFirmware { number: 2, support: false }]);
    assert!(b.left_out.is_empty());
    assert_eq!((unit(&b, &v.qbox), selected(&b, &v.qbox)), (2, Some(4)), "its slots stay");
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Eject(4).into()) && offered.contains(&BoxAction::Select(5).into()));
    assert!(!offered.contains(&BoxAction::Load(4).into()) && !offered.contains(&BoxAction::ReadTag(4).into()));
    assert!(
        act(&mut v, &mut s, BoxAction::Load(4)).is_empty() && act(&mut v, &mut s, BoxAction::ReadTag(4)).is_empty()
    );
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(4))), vec!["EJECT_FILAMENT_CONTROL SLOT=4 COLD=1"]);
    let shown = texts(&s, &v).join(" ");
    let text =
        "Box 2 is left out until it has the Valve Oil Box firmware. Run ./box-firmware.sh install --box 2 over SSH.";
    assert!(shown.contains(text), "{shown}");
    // An empty slot's tag can't be written either.
    act(&mut v, &mut s, BoxAction::Select(5));
    assert!(!targets(&s, &v).contains(&BoxAction::OpenTagWrite(5).into()));
    // Box 1 isn't changed.
    let b = model::derive(&s);
    let a = model::slot_actions(&b, b.slot(0).unwrap());
    assert!(a.load && a.rfid && a.write_tag && !a.left_out);

    // Every language shows all of its own text, in both forms, beside the slot's Spoolman button too.
    let (mut s, mut v) = load("spoolman-box.json");
    v.qbox.selected = Some(1);
    assert!(targets(&s, &v).contains(&BoxAction::OpenSpool(1).into()));
    let ends = [
        ("en", "over SSH.", "issue to open."),
        ("fr", "en SSH.", "ticket à ouvrir."),
        ("hu", "--box 1", "hibajegyet."),
        ("ru", "--box 1", "в Valve Oil UI."),
        ("zh", "--box 1。", "支持问题。"),
        ("ja", "実行してください。", "作成してください。"),
    ];
    for (language, run, support) in ends {
        s.system.prefs.language = crate::data::i18n::Language::from_value(&json!(language));
        s.printer.merge(&warn(&["box_firmware_not_valve_oil_box1"]));
        let shown = texts(&s, &v).join(" ");
        assert!(shown.contains("--box 1") && shown.contains(run), "{language}: {shown}");
        assert_eq!(shown.contains("left out"), language == "en", "{language}: {shown}");
        s.printer.merge(&warn(&["box_firmware_not_valve_oil_box1", "box_firmware_unsupported_box1"]));
        let shown = texts(&s, &v).join(" ");
        assert!(shown.contains(support) && !shown.contains("box-firmware.sh"), "{language}: {shown}");
    }

    // Its filament at the toolhead still unloads.
    let (mut s, v) = load("box.json");
    s.printer.merge(&warn(&["box_firmware_not_valve_oil_box1"]));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Unload(1).into()) && offered.contains(&BoxAction::Eject(1).into()));
}

#[test]
fn the_box_says_why_it_paused_the_print_with_no_step_to_retry() {
    let (mut s, v) = load("box.json");
    let mut task = s.printer.get("vo_box_motion", "task").clone();
    let message =
        "The rest of 1C's filament didn't clear the toolhead sensor after 4000 mm of purging. Pull it out of \
                   the toolhead, then resume.";
    task["pause_error"] = json!({"code": "QDE_004_017", "message": message});
    s.printer.merge(&json!({"print_stats": {"state": "paused"}, "vo_box_motion": {"task": task}}));
    let why = format!("The QIDI Box stopped {message} (QDE_004_017)");
    let offered = targets(&s, &v);
    let shown = texts(&s, &v).join(" ");
    assert!(shown.contains(&why), "all of it: {shown}");
    assert!(!offered.contains(&BoxAction::Retry.into()) && !offered.contains(&BoxAction::StopFlow.into()));
    assert!(offered.contains(&BoxAction::Eject(1).into()), "the slot keeps its own buttons");
    // The paused print's card says the same, with Resume.
    let home = View { tab: Tab::Home, ..View::default() };
    let shown = texts(&s, &home).join(" ");
    assert!(shown.contains(&why) && targets(&s, &home).contains(&Action::Resume), "{shown}");
}

#[test]
fn every_box_page_draws() {
    for name in [
        "box.json",
        "box-slot-edit.json",
        "box-slot-edit-four-boxes.json",
        "box-slot-edit-material.json",
        "box-slot-edit-filament.json",
        "box-slot-edit-color.json",
        "box-heat.json",
        "box-heating.json",
        "box-failed.json",
        "box-external.json",
    ] {
        let (s, v) = load(name);
        assert!(!targets(&s, &v).is_empty(), "{name}");
    }
}

#[test]
fn slots_show_only_the_buttons_that_fit_where_the_filament_is() {
    let (mut s, mut v) = load("box.json");
    // 1B is at the toolhead: Unload, Eject, and Cut, and no Load at all.
    let offered = targets(&s, &v);
    for a in [BoxAction::Unload(1), BoxAction::Eject(1), BoxAction::Cut] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    // 1C waits at its slot: Load and Eject, no Unload or Cut.
    v.qbox.selected = Some(2);
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(2).into()) && offered.contains(&BoxAction::Eject(2).into()));
    assert!(!offered.contains(&BoxAction::Unload(2).into()) && !offered.contains(&BoxAction::Cut.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(2))), vec!["EJECT_FILAMENT_CONTROL SLOT=2 COLD=1"]);
    assert!(act(&mut v, &mut s, BoxAction::Eject(3)).is_empty(), "nothing to eject from an empty slot");
}

fn tag_write(effects: &[Effect]) -> Option<String> {
    effects.iter().find_map(|e| match e {
        Effect::TagWrite(c) => c.params["script"].as_str().map(String::from),
        _ => None,
    })
}

#[test]
fn write_tag_saves_the_slot_then_writes_its_tag() {
    let (mut s, mut v) = load("box-slot-edit.json");
    assert!(targets(&s, &v).contains(&BoxAction::WriteTag.into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    // Write tag opens the card on the format last written, and reads it again; nothing is saved or written yet.
    assert_eq!(act(&mut v, &mut s, BoxAction::WriteTag), vec![Effect::ReadTagFormat]);
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    assert_eq!(e.tag.as_ref().map(|r| &r.phase), Some(&tag::Phase::Ready));
    let offered = targets(&s, &v);
    for a in [BoxAction::TagFormat(TagFormat::Qidi), BoxAction::TagFormat(TagFormat::OpenSpool), BoxAction::TagStart] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    // Cancel goes back to the filament page.
    act(&mut v, &mut s, BoxAction::TagClose);
    let Page::Edit(e) = &v.qbox.page else { panic!("still on the filament page") };
    assert!(e.tag.is_none());
    act(&mut v, &mut s, BoxAction::WriteTag);
    let effects = act(&mut v, &mut s, BoxAction::TagStart);
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    let run = e.tag.as_ref().expect("the tag card stays");
    assert_eq!(run.phase, tag::Phase::Running);
    assert_eq!(run.format, Some(TagFormat::Qidi));
    assert_eq!(scripts(&effects), vec!["SAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""], "saved first");
    assert!(effects.contains(&Effect::SaveTagFormat(TagFormat::Qidi)));
    let write = tag_write(&effects).expect("then the tag is written");
    assert!(write.starts_with("VO_BOX_RFID_WRITE SLOT=1 FILAMENT="), "{write}");
    assert!(write.ends_with("COLORS=E5484D"), "{write}");
    // A second tap while it writes sends nothing; closing the card leaves the write running.
    assert!(act(&mut v, &mut s, BoxAction::WriteTag).is_empty());
    assert!(act(&mut v, &mut s, BoxAction::TagStart).is_empty());
    act(&mut v, &mut s, BoxAction::TagClose);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn tag_card_starts_on_the_last_format_written_and_writes_openspool() {
    let (mut s, mut v) = load("box-slot-edit.json");
    s.tag_format = TagFormat::OpenSpool;
    act(&mut v, &mut s, BoxAction::WriteTag);
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    assert_eq!(e.tag.as_ref().map(|r| r.format(s.tag_format)), Some(TagFormat::OpenSpool));
    let effects = act(&mut v, &mut s, BoxAction::TagStart);
    let write = tag_write(&effects).expect("written");
    assert!(write.ends_with(" FORMAT=OPENSPOOL"), "{write}");
    assert!(effects.contains(&Effect::SaveTagFormat(TagFormat::OpenSpool)));
    // Picking QIDI on the card sends today's command.
    let (mut s, mut v) = load("box-slot-edit.json");
    s.tag_format = TagFormat::OpenSpool;
    act(&mut v, &mut s, BoxAction::WriteTag);
    act(&mut v, &mut s, BoxAction::TagFormat(TagFormat::Qidi));
    let write = tag_write(&act(&mut v, &mut s, BoxAction::TagStart)).expect("written");
    assert!(!write.contains("FORMAT"), "{write}");
    assert_eq!(TagFormat::from_value(&json!("openspool")), TagFormat::OpenSpool);
    assert_eq!(TagFormat::from_value(&json!("bogus")), TagFormat::Qidi);
    assert_eq!(TagFormat::from_value(&serde_json::Value::Null), TagFormat::Qidi);
}

#[test]
fn openspool_write_says_what_the_box_sets_the_slot_to() {
    let (mut s, mut v) = load("box-slot-edit.json");
    s.tag_format = TagFormat::OpenSpool;
    act(&mut v, &mut s, BoxAction::WriteTag);
    act(&mut v, &mut s, BoxAction::TagStart);
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    let run = e.tag.clone().expect("running");
    let job = |result: serde_json::Value| json!({"vo_box_rfid": {"job": {"run": run.after + 1, "action": "write", "test": false, "result": result}}});
    s.printer.merge(&job(json!({"written": true, "verified": true, "layout": "blank", "reads_as": "Generic PLA"})));
    assert_eq!(tag::sets(&s.printer, TagFormat::OpenSpool, &run.filament, run.after).as_deref(), Some("Generic PLA"));
    s.printer.merge(&job(json!({"written": true, "verified": true, "layout": "blank", "reads_as": null})));
    assert_eq!(tag::sets(&s.printer, TagFormat::OpenSpool, &run.filament, run.after), None);
    assert_eq!(
        tag::sets(&s.printer, TagFormat::Qidi, &run.filament, run.after).as_deref(),
        Some(run.filament.as_str())
    );
    let english = crate::data::i18n::Language::English;
    assert_eq!(
        tag::ended_toast(1, None, true, english),
        "1B’s spool tag was written, but no filament in the library matches it."
    );
    assert_eq!(
        tag::ended_toast(1, None, true, crate::data::i18n::Language::Chinese),
        "1B 的料盘标签已写入，但耗材库中没有匹配的耗材。"
    );
}

fn set_vars(s: &mut State, patch: &[(&str, serde_json::Value)]) {
    let mut vars = s.printer.get("save_variables", "variables").clone();
    if let Some(map) = vars.as_object_mut() {
        for (k, v) in patch {
            map.insert((*k).into(), v.clone());
        }
    }
    s.printer.merge(&json!({"save_variables": {"variables": vars}}));
}

#[test]
fn empty_slot_writes_a_tag_saves_the_slot_and_can_write_again() {
    // Without VO_BOX_RFID_WRITE, an empty slot (1D / slot 3) offers neither Filament nor Write tag.
    let (mut s, mut v) = load("box.json");
    act(&mut v, &mut s, BoxAction::Select(3));
    let offered = targets(&s, &v);
    assert!(!offered.contains(&BoxAction::OpenTagWrite(3).into()));
    assert!(!offered.contains(&BoxAction::Edit(3).into()));

    // With VO_BOX_RFID_WRITE, an empty slot offers Write tag, not Filament; a loaded slot refuses OpenTagWrite.
    let (mut s, mut v) = load("box-slot-edit.json");
    set_vars(&mut s, &[("slot3", json!(0))]);
    v.qbox.page = Page::Slots;
    act(&mut v, &mut s, BoxAction::OpenTagWrite(1));
    assert_eq!(v.qbox.page, Page::Slots, "loaded slot must not open tag-only page");

    act(&mut v, &mut s, BoxAction::Select(3));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::OpenTagWrite(3).into()));
    let frame = build(&s, &Look::new(&s.identity), &v, &Fonts::new(), None);
    assert!(!frame
        .items
        .iter()
        .any(|item| matches!(&item.step, crate::ui::step::Step::Text { text, .. } if text == "Read tag")));
    assert!(act(&mut v, &mut s, BoxAction::ReadTag(3)).is_empty());
    assert!(!offered.contains(&BoxAction::Edit(3).into()));

    // Opening tag write on an unsaved empty slot hides Save / Read tag and keeps Write tag disabled until chosen.
    act(&mut v, &mut s, BoxAction::OpenTagWrite(3));
    let page_targets = targets(&s, &v);
    assert!(!page_targets.contains(&BoxAction::WriteTag.into()));
    assert!(!page_targets.contains(&BoxAction::Save.into()));
    assert!(!page_targets.contains(&BoxAction::ReadTag(3).into()));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
    assert!(act(&mut v, &mut s, BoxAction::WriteTag).is_empty());

    // Picking a filament without a color still keeps Write tag disabled; picking a color enables it.
    act(&mut v, &mut s, BoxAction::Type("PLA".into()));
    assert!(!targets(&s, &v).contains(&BoxAction::WriteTag.into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    assert!(targets(&s, &v).contains(&BoxAction::WriteTag.into()));

    // Writing on an empty slot saves the slot first and lets the Box turn the spool when _slot_empty holds.
    act(&mut v, &mut s, BoxAction::WriteTag);
    let effects = act(&mut v, &mut s, BoxAction::TagStart);
    let saved = scripts(&effects);
    assert_eq!(saved.len(), 1, "empty slot saves its filament and color first");
    assert!(saved[0].contains("SAVE_VARIABLE VARIABLE=filament_slot3"), "{}", saved[0]);
    assert!(saved[0].contains("SAVE_VARIABLE VARIABLE=color_slot3 VALUE=\"['E5484D']\""), "{}", saved[0]);
    let write = tag_write(&effects).expect("tag write command sent");
    assert!(write.starts_with("VO_BOX_RFID_WRITE SLOT=3 FILAMENT="), "{write}");
    assert!(write.ends_with("COLORS=E5484D"), "{write}");
    {
        let Page::Edit(e) = &mut v.qbox.page else { panic!() };
        let run = e.tag.as_mut().expect("the tag card opens");
        assert!(run.turns, "empty slot turns the spool on the Box rollers");
        assert_eq!(run.phase, tag::Phase::Running);
        // Once done, the card offers Write again (for double-sided spools) alongside Done.
        run.phase = tag::Phase::Done;
    }
    let done_targets = targets(&s, &v);
    assert!(done_targets.contains(&BoxAction::WriteTag.into()));
    assert!(done_targets.contains(&BoxAction::TagClose.into()));

    // While busy, Write again is disabled on the Done card.
    s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
    assert!(!targets(&s, &v).contains(&BoxAction::WriteTag.into()));
    s.printer.merge(&json!({"print_stats": {"state": "standby"}}));
    assert!(targets(&s, &v).contains(&BoxAction::WriteTag.into()));

    // Tapping Write again also saves the slot (when not already saved) and starts a fresh write.
    let again = act(&mut v, &mut s, BoxAction::WriteTag);
    assert_eq!(scripts(&again).len(), 1, "Write again saves the slot before writing");
    assert!(again.iter().any(|e| matches!(e, Effect::TagWrite(_))));
    let Page::Edit(e) = &v.qbox.page else { panic!() };
    assert_eq!(e.tag.as_ref().map(|r| &r.phase), Some(&tag::Phase::Running));
}

#[test]
fn tag_turns_matches_box_rfid_slot_empty() {
    let (mut s, _) = load("box-slot-edit.json");
    // Missing slot3 variable -> not empty.
    assert!(!tag::turns(&s.printer, 3));
    // slot3 == 0, neither slot_sync nor last_load_slot, inlet clear (runout_button == 1) -> turns.
    set_vars(&mut s, &[("slot3", json!(0))]);
    assert!(tag::turns(&s.printer, 3));
    // Still last_load_slot after a runout -> waits for hand turn.
    set_vars(&mut s, &[("last_load_slot", json!("slot3"))]);
    assert!(!tag::turns(&s.printer, 3));
    set_vars(&mut s, &[("last_load_slot", json!("slot1")), ("slot_sync", json!("slot3"))]);
    assert!(!tag::turns(&s.printer, 3));
    // Back to clear variables, but inlet sensor sees filament (runout_button == 0) -> waits for hand turn.
    set_vars(&mut s, &[("slot_sync", json!("slot1"))]);
    s.printer.merge(&json!({"box_stepper slot3": {"runout_button": 0}}));
    assert!(!tag::turns(&s.printer, 3));
    // Inlet clear again, but QIDI still marks slot3 fed -> waits for hand turn.
    set_vars(&mut s, &[("slot3", json!(1))]);
    s.printer.merge(&json!({"box_stepper slot3": {"runout_button": 1}}));
    assert!(!tag::turns(&s.printer, 3));
}

#[test]
fn use_qidi_box_switch_saves_enable_box_and_waits_out_prints() {
    let (mut s, mut v) = load("box.json");
    assert_eq!(use_box_switch(&s), Some((true, true)));
    assert!(targets(&s, &v).contains(&BoxAction::UseBox(false).into()), "on, so a tap turns it off");
    let sent = act(&mut v, &mut s, BoxAction::UseBox(false));
    assert_eq!(sent, vec![Effect::Send(crate::data::commands::use_box(false))]);
    assert_eq!(scripts(&sent), vec!["SAVE_VARIABLE VARIABLE=enable_box VALUE=0"]);

    let (mut s, mut v) = load("box-off.json");
    assert_eq!(use_box_switch(&s), Some((false, true)));
    assert!(targets(&s, &v).contains(&BoxAction::UseBox(true).into()));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::UseBox(true))),
        vec!["SAVE_VARIABLE VARIABLE=enable_box VALUE=1"]
    );

    // Shown with its setting, but not changed, during a print, while paused, or with Klipper stopped.
    for change in [
        serde_json::json!({"print_stats": {"state": "printing"}}),
        serde_json::json!({"print_stats": {"state": "paused"}}),
        serde_json::json!({"webhooks": {"state": "shutdown"}}),
    ] {
        let (mut s, mut v) = load("box-off.json");
        s.printer.merge(&change);
        if change.get("webhooks").is_some() {
            s.printer.klippy = crate::data::printer::Klippy::Shutdown;
        }
        assert_eq!(use_box_switch(&s), Some((false, false)), "{change}");
        assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::Box(BoxAction::UseBox(_)))), "{change}");
        assert!(act(&mut v, &mut s, BoxAction::UseBox(true)).is_empty(), "{change}");
    }

    // Not on a page over the slots, and not without a Box.
    let (s, mut v) = load("box.json");
    v.qbox.page = Page::Heater(HeaterSetup::open(&s, &model::derive(&s), 1));
    assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::Box(BoxAction::UseBox(_)))));
    let (mut s, mut v) = load("box-external.json");
    assert_eq!(use_box_switch(&s), None);
    assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::Box(BoxAction::UseBox(_)))));
    assert!(act(&mut v, &mut s, BoxAction::UseBox(false)).is_empty());
}

/// The text a frame draws.
fn texts(s: &State, v: &View) -> Vec<String> {
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    build(s, &look, v, &fonts, None)
        .items
        .into_iter()
        .filter_map(|i| match i.step {
            crate::ui::step::Step::Text { text, .. } => Some(text),
            _ => None,
        })
        .collect()
}

fn edit(v: &View) -> &Edit {
    match &v.qbox.page {
        Page::Edit(e) => e,
        page => panic!("no filament page: {page:?}"),
    }
}

#[test]
fn each_pick_returns_to_the_summary() {
    let (mut s, mut v) = load("box-slot-edit.json");
    assert_eq!(edit(&v).step, None);
    let offered = targets(&s, &v);
    for step in [Step::Material, Step::Brand, Step::Filament, Step::Color] {
        assert!(offered.contains(&BoxAction::Step(step).into()), "{step:?}");
    }
    assert!(offered.contains(&BoxAction::Save.into()) && offered.contains(&BoxAction::WriteTag.into()));

    // PLA has several types, so picking it stays on Material for the type.
    act(&mut v, &mut s, BoxAction::Step(Step::Material));
    assert!(!targets(&s, &v).contains(&BoxAction::Save.into()), "the step's page has no Save");
    act(&mut v, &mut s, BoxAction::Family("PLA".into()));
    assert_eq!(edit(&v).step, Some(Step::Material));
    for kind in ["PLA", "PLA-CF", "PLA-AERO", "PLA-S"] {
        assert!(targets(&s, &v).contains(&BoxAction::Type(kind.into()).into()), "{kind}");
    }
    act(&mut v, &mut s, BoxAction::Type("PLA-CF".into()));
    assert_eq!(edit(&v).step, None);
    act(&mut v, &mut s, BoxAction::Step(Step::Brand));
    act(&mut v, &mut s, BoxAction::Brand("QIDI".into()));
    assert_eq!(edit(&v).step, None);
    act(&mut v, &mut s, BoxAction::Step(Step::Color));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0x000000)));
    assert_eq!(edit(&v).step, None);
    let shown = texts(&s, &v);
    for text in ["PLA", "· PLA-CF", "QIDI", "Black"] {
        assert!(shown.iter().any(|t| t == text), "{text} in {shown:?}");
    }
    // QIDI makes one PLA-CF, so there's no Filament row.
    assert!(!targets(&s, &v).contains(&BoxAction::Step(Step::Filament).into()));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::Save)),
        vec!["SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFA50\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['000000']\""]
    );

    // A family with one type returns at once, keeping no brand that doesn't make it.
    let (mut s, mut v) = load("box-slot-edit.json");
    act(&mut v, &mut s, BoxAction::Step(Step::Material));
    act(&mut v, &mut s, BoxAction::Family("PVA".into()));
    assert_eq!(edit(&v).step, None);
    assert_eq!(edit(&v).picked.filament.as_deref(), Some("QFX26"));
    // A filament returns too, and Back leaves a page without picking.
    act(&mut v, &mut s, BoxAction::Step(Step::Material));
    act(&mut v, &mut s, BoxAction::Family("PLA".into()));
    act(&mut v, &mut s, BoxAction::Type("PLA".into()));
    act(&mut v, &mut s, BoxAction::Brand("Bambu".into()));
    act(&mut v, &mut s, BoxAction::Step(Step::Filament));
    act(&mut v, &mut s, BoxAction::Filament("QFZ33".into()));
    assert_eq!((edit(&v).step, edit(&v).picked.filament.as_deref()), (None, Some("QFZ33")));
    act(&mut v, &mut s, BoxAction::Step(Step::Brand));
    act(&mut v, &mut s, BoxAction::Back);
    assert_eq!(edit(&v).step, None, "Back returns to the summary");
    act(&mut v, &mut s, BoxAction::Back);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn same_as_lists_the_other_slots_holding_filament_and_copies_one() {
    let (mut s, mut v) = load("box-slot-edit-four-boxes.json");
    let b = model::derive(&s);
    let labels: Vec<&str> = edit::same_as(&s, &b, edit(&v)).iter().map(|sl| sl.label.as_str()).collect();
    assert_eq!(
        labels,
        ["1A", "1C", "2A", "2B", "2C", "2D", "3A", "3B", "3C", "3D", "4A", "4B", "4C", "4D", "Ext"],
        "every slot holding filament but 1B, in slot order"
    );
    // The edited slot and an empty one copy nothing.
    let before = edit(&v).picked.clone();
    act(&mut v, &mut s, BoxAction::SameAs(1));
    act(&mut v, &mut s, BoxAction::SameAs(3));
    assert_eq!(edit(&v).picked, before);
    act(&mut v, &mut s, BoxAction::SameAs(EXTERNAL_SLOT));
    assert_eq!(edit(&v).step, None);
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::Save)),
        vec!["SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFZ27\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['D9B44A']\""]
    );
    // Copying a slot with the same filament sends only the color.
    act(&mut v, &mut s, BoxAction::Edit(1));
    act(&mut v, &mut s, BoxAction::Step(Step::Material));
    act(&mut v, &mut s, BoxAction::Back);
    act(&mut v, &mut s, BoxAction::SameAs(0));
    act(&mut v, &mut s, BoxAction::SameAs(4));
    let sent = scripts(&act(&mut v, &mut s, BoxAction::Save));
    assert_eq!(
        sent,
        vec!["SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFA00\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['FFFFFF']\""]
    );

    // The tag-only page (an empty slot) has no Same as.
    let (mut s, mut v) = load("box-slot-edit-four-boxes.json");
    v.qbox.page = Page::Slots;
    act(&mut v, &mut s, BoxAction::OpenTagWrite(3));
    let b = model::derive(&s);
    assert!(edit(&v).tag_only && edit::same_as(&s, &b, edit(&v)).is_empty());
    assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::Box(BoxAction::SameAs(_)))));
    assert!(!texts(&s, &v).iter().any(|t| t == "SAME AS"));
}

#[test]
fn in_use_shows_each_color_once_with_every_slot_holding_it() {
    let (s, v) = load("box-slot-edit-four-boxes.json");
    let b = model::derive(&s);
    let used = edit::in_use(&b);
    let find = |hex: u32| used.iter().find(|(c, _)| *c == Color::hex(hex)).map(|(_, l)| l.as_str());
    assert_eq!(find(0x000000), Some("2B 3B 3D"));
    assert_eq!(find(0x33373D), Some("1A 3C"));
    assert_eq!(find(0xE5484D), Some("1B"), "the edited slot's own color");
    assert_eq!(find(0xD9B44A), Some("Ext"), "a color outside the palette");
    assert_eq!(used.len(), 13);
    // Picking one sets that exact color and returns.
    let (mut s, mut v) = (s, v);
    act(&mut v, &mut s, BoxAction::Step(Step::Color));
    assert!(targets(&s, &v).contains(&BoxAction::Color(Color::hex(0x33373D)).into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xD9B44A)));
    assert_eq!((edit(&v).step, edit(&v).picked.look), (None, Color::hex(0xD9B44A).into()));
}

#[test]
fn the_color_page_shows_the_whole_palette_and_names_the_pick() {
    let (s, v) = load("box-slot-edit-color.json");
    let offered = targets(&s, &v);
    for (hex, _) in crate::data::filaments::PALETTE {
        assert!(offered.contains(&BoxAction::Color(Color::hex(hex)).into()), "{hex:06X}");
    }
    assert!(texts(&s, &v).iter().any(|t| t == "COLOR · RED"));
    // A saved color outside the palette is custom, with its hex code.
    let (mut s, mut v) = load("box-slot-edit-four-boxes.json");
    act(&mut v, &mut s, BoxAction::SameAs(EXTERNAL_SLOT));
    assert!(texts(&s, &v).iter().any(|t| t == "Custom #D9B44A"));
}

/// A slot whose saved filament the library doesn't have, such as an earlier firmware's number, without the
/// firmware's resolved filament for it.
#[test]
fn a_slot_whose_filament_isnt_in_the_library_shows_unknown_and_takes_a_new_pick() {
    let (mut s, mut v) = load("box.json");
    s.printer.status.insert("multi_color_controller".into(), json!({"box": {}, "extra": {}}));
    s.printer.status.remove("box_extras");
    set_vars(&mut s, &[("filament_slot1", json!(3)), ("color_slot1", json!(5))]);
    v.qbox.page = Page::Slots;
    v.qbox.selected = Some(1);
    let b = model::derive(&s);
    assert!(b.has_controller && b.can_edit_filament);
    let slot = b.base.slot(1).unwrap();
    assert_eq!((slot.name.as_deref(), slot.filament_id.as_deref(), slot.look), (None, Some("3"), Default::default()));
    assert!(texts(&s, &v).iter().any(|t| t == "Unknown filament"));
    // Its page picks nothing until a library filament is picked, which Save writes as a QF ID.
    act(&mut v, &mut s, BoxAction::Edit(1));
    assert_eq!(edit(&v).picked.filament, None);
    assert!(scripts(&act(&mut v, &mut s, BoxAction::Save)).is_empty());
    act(&mut v, &mut s, BoxAction::Edit(1));
    act(&mut v, &mut s, BoxAction::Family("PLA".into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    let picked = edit(&v).picked.filament.clone().expect("a PLA");
    assert!(picked.starts_with("QF"));
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::Save)),
        vec![format!(
            "SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"{picked}\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['E5484D']\""
        )]
    );
    // A QF ID the library lacks shows the same way.
    set_vars(&mut s, &[("filament_slot1", json!("QFJ99"))]);
    v.qbox.page = Page::Slots;
    assert!(texts(&s, &v).iter().any(|t| t == "Unknown filament"));
}

/// box.json printing with 1A and 1B in the print, and Valve Oil's spare slots and tag writes.
fn printing_with_spare_slots(moving: serde_json::Value) -> (State, View) {
    let (mut s, v) = load("box.json");
    let mut objects = s.printer.objects.clone();
    objects.push("vo_box_spare_slots".into());
    s.printer.set_objects(&json!({ "objects": objects }));
    s.printer.merge(&json!({
        "print_stats": {"state": "printing"},
        "vo_box_spare_slots": {"print_slots": [0, 1], "moving": moving, "queued": []}
    }));
    s.commands.extend(["VO_BOX_SLOT_EJECT", "VO_BOX_RFID_WRITE"].map(String::from));
    (s, v)
}

#[test]
fn a_slot_the_print_doesnt_use_ejects_through_valve_oil_while_printing() {
    let (mut s, mut v) = printing_with_spare_slots(json!([]));
    assert_eq!(model::derive(&s).spare_slots, vec![2, 4]);
    act(&mut v, &mut s, BoxAction::Select(2));
    let offered = targets(&s, &v);
    for a in [BoxAction::Eject(2), BoxAction::Edit(2)] {
        assert!(offered.contains(&a.clone().into()), "{a:?}");
    }
    for a in [BoxAction::Load(2), BoxAction::ReadTag(2), BoxAction::Cut] {
        assert!(!offered.contains(&a.clone().into()), "{a:?} offered while printing");
    }
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(2))), vec!["VO_BOX_SLOT_EJECT SLOT=2"]);
    // 1A is in the print and 1B is loaded: both stay locked.
    for i in [0, 1] {
        act(&mut v, &mut s, BoxAction::Select(i));
        let offered = targets(&s, &v);
        assert!(!offered.contains(&BoxAction::Eject(i).into()) && !offered.contains(&BoxAction::Edit(i).into()));
        assert!(act(&mut v, &mut s, BoxAction::Eject(i)).is_empty());
        act(&mut v, &mut s, BoxAction::Edit(i));
        assert_eq!(v.qbox.page, Page::Slots, "slot {i}'s filament page stays shut");
    }
    // While it moves, 1C waits to eject.
    let (mut s, mut v) = printing_with_spare_slots(json!([2]));
    act(&mut v, &mut s, BoxAction::Select(2));
    assert!(!targets(&s, &v).contains(&BoxAction::Eject(2).into()));
    assert!(act(&mut v, &mut s, BoxAction::Eject(2)).is_empty());
}

#[test]
fn a_slot_the_print_doesnt_use_saves_its_filament_while_printing() {
    let (mut s, mut v) = printing_with_spare_slots(json!([]));
    act(&mut v, &mut s, BoxAction::Edit(2));
    assert!(matches!(&v.qbox.page, Page::Edit(e) if e.slot == 2));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Step(Step::Color).into()));
    // Read tag and Write tag turn the spool, so they wait for the print.
    assert!(!offered.contains(&BoxAction::ReadTag(2).into()) && !offered.contains(&BoxAction::WriteTag.into()));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    assert!(act(&mut v, &mut s, BoxAction::WriteTag).is_empty());
    assert_eq!(
        scripts(&act(&mut v, &mut s, BoxAction::Save)),
        vec!["SAVE_VARIABLE VARIABLE=color_slot2 VALUE=\"['E5484D']\""]
    );
    assert_eq!(v.qbox.page, Page::Slots);
    // Once the print takes the slot, the page locks again.
    act(&mut v, &mut s, BoxAction::Edit(2));
    s.printer.merge(&json!({"vo_box_spare_slots": {"print_slots": [0, 1, 2]}}));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0x00FF00)));
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());
}

#[test]
fn paused_and_between_prints_eject_through_qidi() {
    let (mut s, mut v) = printing_with_spare_slots(json!([]));
    s.printer.merge(&json!({"print_stats": {"state": "paused"}}));
    act(&mut v, &mut s, BoxAction::Select(2));
    assert!(targets(&s, &v).contains(&BoxAction::Eject(2).into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(2))), vec!["EJECT_FILAMENT_CONTROL SLOT=2"]);
    s.printer.merge(&json!({"print_stats": {"state": "standby"}, "vo_box_spare_slots": {"print_slots": null}}));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Eject(2))), vec!["EJECT_FILAMENT_CONTROL SLOT=2 COLD=1"]);
}

// ---- the spool page ------------------------------------------------------------------------------------------------

fn spool_page(v: &View) -> &spool::SpoolPage {
    match &v.qbox.page {
        Page::Spool(p) => p,
        other => panic!("not the spool page: {other:?}"),
    }
}

/// Scrolls the list to its end, where the last spools' rows are.
fn scroll_down(v: &mut View) {
    if let Page::Spool(p) = &mut v.qbox.page {
        p.list_y = f32::MAX;
    }
}

fn spool_act(v: &mut View, s: &mut State, a: spool::SpoolAct) -> Vec<Effect> {
    act(v, s, BoxAction::Spool(a))
}

fn sends(effects: &[Effect]) -> Vec<(String, serde_json::Value)> {
    effects
        .iter()
        .filter_map(|e| match e {
            Effect::Send(c) => Some((c.method.to_string(), c.params.clone())),
            _ => None,
        })
        .collect()
}

#[test]
fn the_spool_button_opens_the_slots_spool_page_and_reads_spoolman() {
    let (mut s, mut v) = load("spoolman-box.json");
    assert!(targets(&s, &v).contains(&BoxAction::OpenSpool(1).into()), "1B's spool button");
    v.tab = Tab::Home;
    assert_eq!(act(&mut v, &mut s, BoxAction::OpenSpool(2)), vec![Effect::SpoolPage]);
    assert_eq!((v.tab, v.qbox.selected), (Tab::Box, Some(2)));
    assert_eq!(spool_page(&v).slot, Some(2));
    assert!(!spool_page(&v).active_only, "vo_spool_library is there");
    // Without Spoolman there's no page.
    let (mut s, mut v) = load("box.json");
    s.place = None;
    assert!(!targets(&s, &v).contains(&BoxAction::OpenSpool(1).into()));
    assert!(act(&mut v, &mut s, BoxAction::OpenSpool(1)).is_empty());
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn registration_follows_the_printer_and_edits_starting_not_remaining_weight() {
    use crate::ui::keypad::Key;
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spoolman-pick.json");
    assert!(!targets(&s, &v).contains(&AutoCreate(true).into()));
    s.printer.merge(&json!({"vo_spool_library": {"auto_create": false, "starting_weight": 0}}));
    let open = Pick(spool::Picker::Registration);
    assert!(targets(&s, &v).contains(&open.clone().into()));
    assert!(!targets(&s, &v).contains(&AutoCreate(true).into()));
    assert!(spool_act(&mut v, &mut s, open).is_empty());
    assert!(targets(&s, &v).contains(&AutoCreate(true).into()));
    assert!(!targets(&s, &v).contains(&StartingWeight.into()));
    assert_eq!(scripts(&spool_act(&mut v, &mut s, AutoCreate(true))), vec!["VO_SPOOL_LIBRARY AUTO_CREATE=1"]);
    s.printer.merge(&json!({"vo_spool_library": {"auto_create": true}}));
    assert!(targets(&s, &v).contains(&StartingWeight.into()));
    spool_act(&mut v, &mut s, StartingWeight);
    for digit in [7, 5, 0] {
        spool_act(&mut v, &mut s, WeighKey(Key::Digit(digit)));
    }
    let effects = spool_act(&mut v, &mut s, WeighKey(Key::Set));
    assert_eq!(scripts(&effects), vec!["VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=750"]);
    s.printer.merge(&json!({"vo_spool_library": {"starting_weight": 750}}));
    assert!(texts(&s, &v).join(" ").contains("750 g"));
    spool_act(&mut v, &mut s, StartingWeight);
    assert!(!targets(&s, &v).contains(&AutoCreate(false).into()));
    act(&mut v, &mut s, BoxAction::Back);
    assert!(targets(&s, &v).contains(&AutoCreate(false).into()));
    // A weight of 0 goes back to the catalog's; the switch alone keeps the saved weight.
    spool_act(&mut v, &mut s, StartingWeight);
    spool_act(&mut v, &mut s, WeighKey(Key::Digit(0)));
    assert_eq!(
        scripts(&spool_act(&mut v, &mut s, WeighKey(Key::Set))),
        vec!["VO_SPOOL_LIBRARY AUTO_CREATE=1 WEIGHT=0"]
    );
    assert_eq!(scripts(&spool_act(&mut v, &mut s, AutoCreate(false))), vec!["VO_SPOOL_LIBRARY AUTO_CREATE=0"]);
    spool_act(&mut v, &mut s, StartingWeight);
    s.printer.merge(&json!({"vo_spool_library": {"auto_create": false}}));
    assert!(spool_act(&mut v, &mut s, WeighKey(Key::Set)).is_empty());
}

#[test]
fn slots_as_locations_is_offered_when_the_printer_has_it() {
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spoolman-pick.json");
    s.printer.merge(&json!({"vo_spool_library": {"auto_create": true, "starting_weight": 0}}));
    spool_act(&mut v, &mut s, Pick(spool::Picker::Registration));
    assert!(!targets(&s, &v).contains(&Locations(true).into()));
    for auto in [true, false] {
        s.printer.merge(&json!({"vo_spool_library": {"auto_create": auto, "locations": false}}));
        assert!(targets(&s, &v).contains(&Locations(true).into()));
    }
    assert_eq!(scripts(&spool_act(&mut v, &mut s, Locations(true))), vec!["VO_SPOOL_LIBRARY LOCATIONS=1"]);
    s.printer.merge(&json!({"vo_spool_library": {"locations": true}}));
    assert!(spool_act(&mut v, &mut s, Locations(true)).is_empty());
    assert_eq!(scripts(&spool_act(&mut v, &mut s, Locations(false))), vec!["VO_SPOOL_LIBRARY LOCATIONS=0"]);
}

#[test]
fn empty_inventory_search_and_failure_offer_different_actions() {
    use crate::data::state::SpoolList;
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spoolman-pick-ru.json");
    spool_act(&mut v, &mut s, Material(Some("PETG".into())));
    if let Page::Spool(p) = &mut v.qbox.page {
        p.search = "missing-spool".into();
    }
    let actions = targets(&s, &v);
    assert!(actions.contains(&ResetFilters.into()));
    assert!(!actions.contains(&Refresh.into()));
    assert!(spool_act(&mut v, &mut s, ResetFilters).is_empty());
    assert_eq!(spool::shown(&s, spool_page(&v)).len(), s.spool_list.spools().len());
    s.spool_list = SpoolList::Loaded(Default::default());
    assert!(targets(&s, &v).contains(&Choose(None).into()), "the assigned spool can still be removed");
    s.printer.merge(&json!({"vo_spool_library":{"spools":{},"auto_create":true,"starting_weight":0}}));
    let actions = targets(&s, &v);
    assert!(actions.contains(&Refresh.into()));
    assert!(actions.contains(&Pick(spool::Picker::Registration).into()));
    for a in [Search, Pick(spool::Picker::Sort), Choose(None), ResetFilters] {
        assert!(!actions.contains(&a.into()));
    }
    assert_eq!(spool_act(&mut v, &mut s, Refresh), vec![Effect::SpoolPage]);
    s.printer.merge(&json!({"vo_spool_library":{"needs_spool":["slot1"]}}));
    assert!(targets(&s, &v).contains(&Choose(None).into()));
    s.spool_list = SpoolList::Loading;
    assert!(spool_act(&mut v, &mut s, Refresh).is_empty());
    s.spool_list = SpoolList::Failed(String::new());
    assert!(targets(&s, &v).contains(&Refresh.into()));
    assert!(!targets(&s, &v).contains(&Choose(None).into()));
    s.connected = false;
    assert!(spool_act(&mut v, &mut s, Refresh).is_empty());
}

#[test]
fn archived_spools_count_as_none_and_a_slot_with_nothing_to_clear_offers_no_clear() {
    use crate::data::state::SpoolList;
    use spool::SpoolAct::*;
    let (mut s, v) = load("spoolman-pick.json");
    // Spoolman archived every spool while the page was open.
    let archived =
        s.spool_list.spools().iter().cloned().map(|sp| crate::data::spoolman::Spool { archived: true, ..sp });
    s.spool_list = SpoolList::Loaded(archived.collect());
    let actions = targets(&s, &v);
    assert!(actions.contains(&Refresh.into()));
    for a in [ResetFilters, Search, Pick(spool::Picker::Sort)] {
        assert!(!actions.contains(&a.into()));
    }
    assert!(texts(&s, &v).iter().any(|t| t == "No available spools in Spoolman"));
    // 1D has no spool and no tag waiting for one.
    let (mut s, mut v) = load("spoolman-pick.json");
    act(&mut v, &mut s, BoxAction::OpenSpool(3));
    assert!(!targets(&s, &v).contains(&Choose(None).into()));
    s.printer.merge(&json!({"vo_spool_library":{"needs_spool":["slot3"]}}));
    assert!(targets(&s, &v).contains(&Choose(None).into()));
    assert!(texts(&s, &v).iter().any(|t| t == "Without tracking"));
}

#[test]
fn a_failed_request_says_why() {
    let (s, v) = load("spoolman-pick-unavailable.json");
    let shown = texts(&s, &v);
    assert!(shown.iter().any(|t| t == "Spoolman server not available."));
    assert!(shown.iter().any(|t| t == "Spoolman server is not connected"));
}

#[test]
fn scrolling_spools_stops_at_the_fixed_actions_and_the_registration_picker_blocks_the_list() {
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spoolman-pick.json");
    s.printer.merge(&json!({"vo_spool_library":{"auto_create":true,"starting_weight":0}}));
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    let frame = build(&s, &look, &v, &fonts, None);
    let open: Action = Pick(spool::Picker::Registration).into();
    let bar = frame.hits.iter().find(|(_, a)| *a == open).unwrap().0;
    let Page::Spool(p) = &mut v.qbox.page else { unreachable!() };
    spool::press(p, &s, bar.center_x(), bar.center_y());
    assert!(p.drag.is_none());
    spool::press(p, &s, bar.center_x(), bar.y - 64.0);
    assert!(spool::drag(p, &s, (0.0, 300.0), (0.0, -1000.0)));
    let y = p.list_y;
    let frame = build(&s, &look, &v, &fonts, None);
    assert_eq!(frame.hit_at(bar.center_x(), bar.center_y()), Some(open));
    for (r, action) in &frame.hits {
        if matches!(action, Action::Box(BoxAction::Spool(Choose(Some(_)) | Weigh(_)))) {
            assert!(r.bottom() < bar.y);
        }
    }
    spool_act(&mut v, &mut s, Pick(spool::Picker::Registration));
    let frame = build(&s, &look, &v, &fonts, None);
    assert_eq!(frame.hit_at(bar.center_x(), bar.center_y()), Some(ClosePicker.into()));
    let Page::Spool(p) = &mut v.qbox.page else { unreachable!() };
    spool::press(p, &s, bar.center_x(), bar.y - 64.0);
    assert!(p.drag.is_none());
    act(&mut v, &mut s, BoxAction::Back);
    assert_eq!(spool_page(&v).list_y, y);
    assert!(!spool_page(&v).covered());
}

#[test]
fn one_tap_gives_the_slot_that_spool_with_vo_uis_command() {
    let (mut s, mut v) = load("spoolman-pick.json");
    scroll_down(&mut v);
    assert!(targets(&s, &v).contains(&spool::SpoolAct::Choose(Some(18)).into()));
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(18)));
    // #18 is Elegoo PLA+ in red: the library's Elegoo PLA, in the spool's color.
    assert_eq!(
        scripts(&effects),
        vec!["VO_SPOOL_LIBRARY SLOT=1 SPOOL=18\nSAVE_VARIABLE VARIABLE=filament_slot1 VALUE='\"QFA60\"'\nSAVE_VARIABLE VARIABLE=color_slot1 VALUE=\"['D93A3A']\""]
    );
    assert!(effects.contains(&Effect::SpoolRows));
    assert_eq!(v.qbox.page, Page::Slots, "the page closes after a choice");
    // A spool that isn't in the list sends nothing.
    let (mut s, mut v) = load("spoolman-pick.json");
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(99))).is_empty());
}

#[test]
fn no_spool_asks_first_and_cancel_keeps_the_page() {
    let (mut s, mut v) = load("spoolman-pick.json");
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::Choose(None)).is_empty());
    assert!(spool_page(&v).ask.is_some(), "VO UI asks before no spool");
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::Answer(false)).is_empty());
    assert!(spool_page(&v).ask.is_none());
    spool_act(&mut v, &mut s, spool::SpoolAct::Choose(None));
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Answer(true));
    assert_eq!(scripts(&effects), vec!["VO_SPOOL_LIBRARY SLOT=1 SPOOL=0"]);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn a_change_during_a_print_asks_vo_uis_questions_for_the_loaded_slot_only() {
    let (mut s, mut v) = load("spoolman-pick.json");
    s.printer.merge(&json!({"print_stats": {"state": "printing", "filename": "cube.gcode", "filament_used": 100.0}}));
    s.meta.insert(
        "cube.gcode".into(),
        crate::data::job::FileMeta {
            filename: "cube.gcode".into(),
            filament_total: Some(500_000.0),
            filament_type: Some("PLA".into()),
            ..Default::default()
        },
    );
    // 1B is loaded. #21 is ABS with 130 g left: the material doesn't match and there isn't enough.
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(21))).is_empty());
    assert_eq!(spool_page(&v).ask.as_ref().map(|(_, q)| q.len()), Some(2));
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::Answer(true)).is_empty(), "the second question");
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Answer(true));
    // A slot the print may use keeps its filament.
    assert_eq!(scripts(&effects), vec!["VO_SPOOL_LIBRARY SLOT=1 SPOOL=21"]);
    // 1C isn't loaded, so its spool changes without a question.
    act(&mut v, &mut s, BoxAction::OpenSpool(2));
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(21)));
    assert_eq!(scripts(&effects), vec!["VO_SPOOL_LIBRARY SLOT=2 SPOOL=21"]);
    // A slot the print doesn't use takes the spool's filament, as its Save would.
    let mut objects = s.printer.objects.clone();
    objects.push("vo_box_spare_slots".into());
    s.printer.set_objects(&json!({ "objects": objects }));
    s.printer.merge(&json!({"vo_box_spare_slots": {"print_slots": [0, 1], "moving": [], "queued": []}}));
    s.commands.push("VO_BOX_SLOT_EJECT".into());
    assert!(model::derive(&s).spare_slots.contains(&2));
    act(&mut v, &mut s, BoxAction::OpenSpool(2));
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(15)));
    assert_eq!(
        scripts(&effects),
        vec!["VO_SPOOL_LIBRARY SLOT=2 SPOOL=15\nSAVE_VARIABLE VARIABLE=filament_slot2 VALUE='\"QFB01\"'\nSAVE_VARIABLE VARIABLE=color_slot2 VALUE=\"['2F6BFF']\""]
    );
}

#[test]
fn without_vo_spool_library_the_choice_sets_moonrakers_active_spool() {
    let (mut s, mut v) = load("spoolman-pick.json");
    let objects: Vec<String> = s.printer.objects.iter().filter(|o| *o != "vo_spool_library").cloned().collect();
    s.printer.set_objects(&json!({ "objects": objects }));
    act(&mut v, &mut s, BoxAction::OpenSpool(1));
    assert!(spool_page(&v).active_only);
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Choose(Some(18)));
    assert_eq!(sends(&effects), vec![("server.spoolman.post_spool_id".into(), json!({"spool_id": 18}))]);
}

#[test]
fn the_pencil_sets_the_filament_left_within_the_spools_weight() {
    let (mut s, mut v) = load("spoolman-pick.json");
    scroll_down(&mut v);
    let offered = targets(&s, &v);
    assert!(offered.contains(&spool::SpoolAct::Weigh(3).into()), "on 1B's own spool");
    assert!(!offered.contains(&spool::SpoolAct::Weigh(7).into()), "only on the slot's spool");
    spool_act(&mut v, &mut s, spool::SpoolAct::Weigh(3));
    assert_eq!(spool_page(&v).weight, Some((spool::Weight::Remaining(3), "412".into(), true)));
    // The first digit replaces what it opened with.
    for k in [3, 8, 0] {
        spool_act(&mut v, &mut s, spool::SpoolAct::WeighKey(crate::ui::keypad::Key::Digit(k)));
    }
    assert_eq!(spool_page(&v).weight, Some((spool::Weight::Remaining(3), "380".into(), false)));
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::WeighKey(crate::ui::keypad::Key::Set));
    assert_eq!(effects, vec![Effect::SpoolWeight(3, 380)]);
    assert!(spool_page(&v).weight.is_none());
    // More than the spool holds isn't set.
    spool_act(&mut v, &mut s, spool::SpoolAct::Weigh(3));
    for k in [1, 2, 0, 0] {
        spool_act(&mut v, &mut s, spool::SpoolAct::WeighKey(crate::ui::keypad::Key::Digit(k)));
    }
    assert!(spool_act(&mut v, &mut s, spool::SpoolAct::WeighKey(crate::ui::keypad::Key::Set)).is_empty());
    assert!(spool_page(&v).weight.is_some());
    // Back closes the keypad before the page.
    act(&mut v, &mut s, BoxAction::Back);
    assert!(spool_page(&v).weight.is_none());
    act(&mut v, &mut s, BoxAction::Back);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn materials_search_and_sort_filter_the_list_as_vo_ui_does() {
    let (mut s, mut v) = load("spoolman-pick.json");
    let ids = |s: &State, v: &View| {
        spool::shown(s, spool_page(v)).iter().map(|&i| s.spool_list.spools()[i].id).collect::<Vec<_>>()
    };
    spool_act(&mut v, &mut s, spool::SpoolAct::Material(Some("PETG".into())));
    assert_eq!(ids(&s, &v), vec![15, 12]);
    spool_act(&mut v, &mut s, spool::SpoolAct::Material(None));
    spool_act(&mut v, &mut s, spool::SpoolAct::Search);
    for c in "red".chars() {
        spool_act(&mut v, &mut s, spool::SpoolAct::Key(crate::ui::keyboard::Key::Char(c)));
    }
    spool_act(&mut v, &mut s, spool::SpoolAct::SearchDone);
    assert_eq!(ids(&s, &v), vec![18]);
    spool_act(&mut v, &mut s, spool::SpoolAct::SearchClear);
    assert_eq!(ids(&s, &v).len(), 6);
    // Sorting saves the order; the key already chosen turns it round.
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Sort("id".into()));
    let order = crate::data::spoolman::SortOrder { key: "id".into(), desc: false };
    assert_eq!(effects, vec![Effect::Sort(order.clone())]);
    s.spool_sort = order;
    let effects = spool_act(&mut v, &mut s, spool::SpoolAct::Sort("id".into()));
    assert_eq!(effects, vec![Effect::Sort(crate::data::spoolman::SortOrder { key: "id".into(), desc: true })]);
}

#[test]
fn every_spool_page_draws() {
    for name in [
        "spoolman-box.json",
        "spoolman-box-new-tag.json",
        "spoolman-pick.json",
        "spoolman-pick-petg.json",
        "spoolman-pick-search.json",
        "spoolman-pick-typing.json",
        "spoolman-pick-sort.json",
        "spoolman-pick-confirm.json",
        "spoolman-weight.json",
        "spoolman-pick-unavailable.json",
        "spool-library-box.json",
        "spool-library-box-uncounted.json",
        "spool-library-spool.json",
        "spool-library-spool-uncounted.json",
        "spool-library-spool-waiting.json",
        "spool-library-starting-weight.json",
        "spool-library-delete.json",
        "spool-library-stopped.json",
        "spool-library-choose.json",
        "spool-library-choose-none-found.json",
        "spool-library-choose-empty.json",
        "spools.json",
        "spools-opened.json",
        "spools-weight.json",
        "spools-delete.json",
    ] {
        let (s, v) = load(name);
        assert!(!targets(&s, &v).is_empty(), "{name}");
    }
}

/// The page's own actions: what a tap can do besides the rail and Back.
fn offered(s: &State, v: &View) -> Vec<spool::SpoolAct> {
    targets(s, v)
        .into_iter()
        .filter_map(|a| match a {
            Action::Box(BoxAction::Spool(a)) => Some(a),
            _ => None,
        })
        .collect()
}

#[test]
fn a_library_slot_shows_its_count_and_nothing_while_the_library_is_stopped() {
    let (mut s, mut v) = load("spool-library-box.json");
    let shown = texts(&s, &v);
    for text in ["Spool #17", "988 g left", "85 g used"] {
        assert!(shown.iter().any(|t| t.contains(text)), "{text}: {shown:?}");
    }
    // A slot with nothing counted still opens its spool.
    act(&mut v, &mut s, BoxAction::Select(0));
    assert!(texts(&s, &v).contains(&"0 g used".to_string()));
    assert!(targets(&s, &v).contains(&BoxAction::OpenSpool(0).into()));
    s.library.up = false;
    assert!(!texts(&s, &v).iter().any(|t| t.contains("85 g used")));
    assert!(!targets(&s, &v).iter().any(|a| matches!(a, Action::Box(BoxAction::OpenSpool(_)))));
}

#[test]
fn a_library_spools_page_offers_what_applies() {
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spool-library-spool.json");
    let all = offered(&s, &v);
    for a in [WeighStart(17), Weigh(17), New, ChooseAnother, Delete(17)] {
        assert!(all.contains(&a), "{a:?}");
    }
    // Automatic creation is a Spoolman server's, and the library asks nothing about a new tag.
    s.printer.merge(&json!({"vo_spool_library": {"auto_create": true, "starting_weight": 1000, "needs_spool": [1]}}));
    assert!(!offered(&s, &v).iter().any(|a| matches!(a, Pick(_) | AutoCreate(_) | StartingWeight | Choose(_))));
    assert_eq!(spool_act(&mut v, &mut s, New), vec![Effect::GiveSpool(1, None)]);
    // Delete asks first.
    assert!(spool_act(&mut v, &mut s, Delete(17)).is_empty());
    assert!(texts(&s, &v).contains(&"Delete spool #17?".to_string()));
    assert!(spool_act(&mut v, &mut s, DeleteAnswer(false)).is_empty());
    spool_act(&mut v, &mut s, Delete(17));
    assert_eq!(spool_act(&mut v, &mut s, DeleteAnswer(true)), vec![Effect::DeleteSpool(17)]);
    // Klipper gives slots their spools, and the weights need only the library.
    s.printer.unanswered = true;
    let left = offered(&s, &v);
    assert!(!left.contains(&New) && !left.contains(&ChooseAnother) && left.contains(&Weigh(17)), "{left:?}");
    let (s, v) = load("spool-library-spool-uncounted.json");
    let few = offered(&s, &v);
    assert!(few.contains(&New) && few.contains(&ChooseAnother), "{few:?}");
    assert!(!few.iter().any(|a| matches!(a, Weigh(_) | WeighStart(_) | Delete(_))), "nothing to weigh or delete");
}

#[test]
fn a_library_spools_weight_keeps_the_entry_until_its_saved() {
    use crate::ui::keypad::Key;
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spool-library-spool.json");
    spool_act(&mut v, &mut s, Weigh(17));
    for digit in [7, 5, 0] {
        spool_act(&mut v, &mut s, WeighKey(Key::Digit(digit)));
    }
    assert_eq!(spool_act(&mut v, &mut s, WeighKey(Key::Set)), vec![Effect::SpoolWeight(17, 750)]);
    let entry = |v: &View| spool_page(v).weight.clone().map(|(_, entry, _)| entry);
    assert_eq!(entry(&v).as_deref(), Some("750"));
    assert!(spool_act(&mut v, &mut s, WeighKey(Key::Set)).is_empty(), "sent once");
    act(&mut v, &mut s, BoxAction::Back);
    // A spool holds no more than it started with.
    spool_act(&mut v, &mut s, Weigh(17));
    for digit in [1, 0, 0, 1] {
        spool_act(&mut v, &mut s, WeighKey(Key::Digit(digit)));
    }
    assert!(spool_act(&mut v, &mut s, WeighKey(Key::Set)).is_empty());
    act(&mut v, &mut s, BoxAction::Back);
    // Without a starting weight a full spool is suggested, and nothing is saved until one is typed. 0 isn't one.
    s.slot_spools.get_mut(&17).unwrap().initial_weight = None;
    s.slot_spools.get_mut(&17).unwrap().remaining_weight = None;
    spool_act(&mut v, &mut s, WeighStart(17));
    assert_eq!(entry(&v).as_deref(), Some(""));
    assert!(texts(&s, &v).contains(&"1000".to_string()));
    assert!(spool_act(&mut v, &mut s, WeighKey(Key::Set)).is_empty());
    spool_act(&mut v, &mut s, WeighKey(Key::Digit(0)));
    assert!(spool_act(&mut v, &mut s, WeighKey(Key::Set)).is_empty());
}

#[test]
fn another_spool_is_given_with_one_tap_and_search_is_the_librarys() {
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spool-library-choose.json");
    assert!(offered(&s, &v).contains(&Choose(Some(9))));
    assert_eq!(spool_act(&mut v, &mut s, Material(Some("PLA".into()))), vec![Effect::LibraryPages]);
    assert!(spool_act(&mut v, &mut s, Material(Some("PLA".into()))).is_empty(), "the same list isn't read again");
    let effects = spool_act(&mut v, &mut s, Choose(Some(9)));
    assert!(matches!(&effects[..], [Effect::GiveSpool(1, Some(sp))] if sp.id == 9), "{effects:?}");
    assert!(!spool_page(&v).lists(), "back on the slot's spool");
    // Back from the list returns to the slot's spool, then to the slots.
    assert_eq!(spool_act(&mut v, &mut s, ChooseAnother), vec![Effect::LibraryPages]);
    act(&mut v, &mut s, BoxAction::Back);
    assert!(!spool_page(&v).lists());
    act(&mut v, &mut s, BoxAction::Back);
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn a_spool_opened_on_the_spools_tab_has_only_its_weights_and_delete() {
    use spool::SpoolAct::*;
    let (mut s, mut v) = load("spools.json");
    let list = offered(&s, &v);
    assert!(list.contains(&Open(17)), "one in a slot is there too");
    assert!(!list.iter().any(|a| matches!(a, Choose(_) | New | ChooseAnother)), "{list:?}");
    assert!(texts(&s, &v).contains(&"1B".to_string()), "with its slot");
    assert!(spool_act(&mut v, &mut s, Open(9)).iter().all(|e| !matches!(e, Effect::GiveSpool(..))));
    let page = offered(&s, &v);
    assert!([WeighStart(9), Weigh(9), Delete(9)].iter().all(|a| page.contains(a)), "{page:?}");
    assert!(page.iter().all(|a| matches!(a, WeighStart(9) | Weigh(9) | Delete(9))), "{page:?}");
    // Back is the list again, where it was.
    act(&mut v, &mut s, BoxAction::Back);
    assert!(offered(&s, &v).contains(&Open(9)));
    s.library.pages.as_mut().unwrap().failed = Some(String::new());
    assert!(!offered(&s, &v).iter().any(|a| matches!(a, Material(_))), "nothing to filter while it's unavailable");
}

fn backup_contract(s: &mut State, order: &[usize], candidates: &[usize]) {
    s.printer.merge(&json!({
        "vo_box_runout_continue": {
            "backup_editable": true,
            "backup_orders": { "1": order },
            "backup_candidates": { "1": candidates }
        }
    }));
}

fn raw_touch(
    scale: crate::gfx::geom::Scale,
    x: f32,
    y: f32,
) -> (crate::panel::touch::Axes, crate::panel::touch::Touch) {
    let (w, h) = (scale.panel().w as usize, scale.panel().h as usize);
    let axes = crate::panel::touch::Axes::new((0, w as i32 - 1), (0, h as i32 - 1), w, h, scale);
    let (x, y) = axes.upright(scale.x(x).round() as i32, scale.y(y).round() as i32);
    (axes, crate::panel::touch::Touch::Down(x, y))
}

#[test]
fn ordered_backups_use_real_touch_drag_cancel_and_save_on_each_panel() {
    use crate::gfx::geom::Scale;
    use crate::panel::touch::{Gesture, Gestures, Touch};
    use std::time::Instant;

    for scale in [Scale::of_800x480(), Scale::of_480x272()] {
        let (mut s, mut v) = load("box.json");
        backup_contract(&mut s, &[0, 2, 3], &[0, 2, 3, 4]);
        assert!(targets(&s, &v).contains(&BoxAction::Backups(1).into()));
        act(&mut v, &mut s, BoxAction::Backups(1));

        let (axes, Touch::Down(start_x, start_y)) = raw_touch(scale, 130.0, 168.0) else { unreachable!() };
        let (end_x, end_y) = axes.upright(scale.x(130.0).round() as i32, scale.y(292.0).round() as i32);
        let now = Instant::now();
        let mut gestures = Gestures::default();
        assert_eq!(gestures.touch(Touch::Down(start_x, start_y), now), Some(Gesture::Press(start_x, start_y)));
        press(&mut v, &s, start_x, start_y);
        let Some(Gesture::Drag { from, to }) = gestures.touch(Touch::Move(end_x, end_y), now) else {
            panic!("drag was not recognized")
        };
        let fonts = Fonts::new();
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let ui = crate::ui::frame::Ui::new(&fonts, &look.theme, None);
        assert!(drag(&mut v, &ui, &s, from, to));
        let Page::Backup(editor) = &v.qbox.page else { panic!("backup editor did not open") };
        assert_eq!(editor.order, vec![2, 3, 0], "{scale:?}");
        assert_eq!(gestures.touch(Touch::Up(end_x, end_y), now), Some(Gesture::Release));

        let frame = build(&s, &look, &v, &fonts, None);
        let (_, Touch::Down(x, y)) = raw_touch(scale, 40.0, 160.0) else { unreachable!() };
        assert_eq!(frame.hit_at(x, y), Some(Action::Tab(Tab::Files)));
        let (_, Touch::Down(x, y)) = raw_touch(scale, 122.0, 28.0) else { unreachable!() };
        assert_eq!(frame.hit_at(x, y), Some(BoxAction::Back.into()));
        assert!(act(&mut v, &mut s, BoxAction::Back).is_empty());
        assert_eq!(v.qbox.page, Page::Slots);
        act(&mut v, &mut s, BoxAction::Backups(1));
        let Page::Backup(editor) = &v.qbox.page else { panic!("backup editor did not reopen") };
        assert_eq!(editor.order, vec![0, 2, 3]);

        act(&mut v, &mut s, BoxAction::BackupAdd(4));
        let (_, Touch::Down(save_x, save_y)) = raw_touch(scale, 706.0, 436.0) else { unreachable!() };
        assert_eq!(gestures.touch(Touch::Down(save_x, save_y), now), Some(Gesture::Press(save_x, save_y)));
        press(&mut v, &s, save_x, save_y);
        assert_eq!(gestures.touch(Touch::Up(save_x, save_y), now), Some(Gesture::Tap(save_x, save_y)));
        assert_eq!(build(&s, &look, &v, &fonts, None).hit_at(save_x, save_y), Some(BoxAction::BackupSave.into()));
        let sent = scripts(&act(&mut v, &mut s, BoxAction::BackupSave));
        assert_eq!(sent, vec!["VO_BOX_BACKUPS SLOT=1 ORDER=0,2,3,4"], "{scale:?}");
        assert_eq!(v.qbox.page, Page::Slots);
    }
}

#[test]
fn backup_control_requires_the_live_contract_source_key_and_something_to_edit() {
    let (mut s, mut v) = load("box.json");
    backup_contract(&mut s, &[], &[]);
    assert!(!targets(&s, &v).contains(&BoxAction::Backups(1).into()), "no order and no spool to add hides Backups");
    act(&mut v, &mut s, BoxAction::Backups(1));
    assert_eq!(v.qbox.page, Page::Slots);
    backup_contract(&mut s, &[2], &[]);
    assert!(targets(&s, &v).contains(&BoxAction::Backups(1).into()), "a saved order can still be removed");
    backup_contract(&mut s, &[], &[2]);
    assert!(targets(&s, &v).contains(&BoxAction::Backups(1).into()));
    s.printer.merge(&json!({"vo_box_runout_continue": {"backup_editable": true, "backup_orders": {"1": []}, "backup_candidates": {}}}));
    assert!(!targets(&s, &v).contains(&BoxAction::Backups(1).into()), "missing source key offers no control");
    act(&mut v, &mut s, BoxAction::Backups(1));
    assert_eq!(v.qbox.page, Page::Slots);
}

#[test]
fn a_saved_backup_order_shows_in_the_slot_details_like_valve_oil_ui() {
    use crate::data::i18n::Language;
    let (mut s, _) = load("box.json");
    backup_contract(&mut s, &[3, 1], &[3, 1]);
    s.printer.merge(&json!({"vo_box_runout_continue": {"backup_editable": false, "backup_orders": {"0": [3, 1]}}}));
    let b = model::derive(&s);
    let slot = b.slot(0).expect("slot 1A").clone();
    assert!(slot.present, "the fixture's 1A holds a spool");
    let english = model::details(&b, &slot, Language::English);
    assert_eq!(english.last().map(String::as_str), Some("Backups · 1D → 1B"), "shown during a print too");
    let russian = model::details(&b, &slot, Language::Russian);
    assert_eq!(russian.last().map(String::as_str), Some("Резерв · 1D → 1B"));
    s.printer.merge(&json!({"vo_box_runout_continue": {"backup_orders": {"0": [3, 16]}}}));
    let b = model::derive(&s);
    assert_ne!(model::details(&b, &slot, Language::English).last().map(String::as_str), Some("Backups · 1D → 1B"));
}

#[test]
fn backups_hide_clear_and_a_lone_handle() {
    let (mut s, mut v) = load("box.json");
    backup_contract(&mut s, &[2], &[2, 3]);
    act(&mut v, &mut s, BoxAction::Backups(1));
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    let frame = build(&s, &look, &v, &fonts, None);
    let icons = |frame: &crate::ui::frame::Frame<Action>| {
        let handle = |step: &crate::ui::step::Step| {
            matches!(step, crate::ui::step::Step::Icon { icon: crate::gfx::icons::Icon::Move, x, .. }
                if *x > crate::screens::frame::content().x)
        };
        frame.items.iter().filter(|item| handle(&item.step)).count()
    };
    assert!(!frame.hits.iter().any(|(_, action)| format!("{action:?}").contains("Clear")));
    assert_eq!(icons(&frame), 0, "one backup has nothing to reorder");
    press(&mut v, &s, 130.0, 168.0);
    let ui = crate::ui::frame::Ui::new(&fonts, &look.theme, None);
    drag(&mut v, &ui, &s, (130.0, 168.0), (130.0, 292.0));
    let Page::Backup(editor) = &v.qbox.page else { panic!("backup editor did not open") };
    assert_eq!(editor.order, vec![2]);
    act(&mut v, &mut s, BoxAction::BackupAdd(3));
    assert_eq!(icons(&build(&s, &look, &v, &fonts, None)), 2);
}

#[test]
fn a_tangled_slot_offers_clear_tangled_instead_of_load() {
    let (mut s, mut v) = load("box-slot-tangled.json");
    let shown = texts(&s, &v);
    for text in ["Tangled", "Free its filament, then clear Tangled.", "Clear Tangled"] {
        assert!(shown.iter().any(|t| t == text), "{text}: {shown:?}");
    }
    let offered = targets(&s, &v);
    assert!(!offered.contains(&BoxAction::Load(2).into()), "Klipper refuses to load a Tangled slot");
    assert!(offered.contains(&BoxAction::Eject(2).into()));
    assert!(act(&mut v, &mut s, BoxAction::Load(2)).is_empty());
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::ClearTangled(2))), vec!["VO_BOX_TANGLE_CLEAR SLOT=2"]);
    assert!(act(&mut v, &mut s, BoxAction::ClearTangled(0)).is_empty(), "1A isn't marked");
    // Cleared, the slot loads again.
    s.printer.merge(&json!({"vo_box_runout_continue": {"tangled": []}}));
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::Load(2).into()));
    assert!(!offered.contains(&BoxAction::ClearTangled(2).into()));
    assert!(!texts(&s, &v).iter().any(|t| t == "Tangled" || t == "Clear Tangled"));
}

#[test]
fn a_slot_the_box_stopped_feeding_offers_try_again() {
    let (mut s, mut v) = load("box-slot-feed-stopped.json");
    let shown = texts(&s, &v).join(" ");
    assert!(shown.contains("The Box stopped feeding 1B."), "{shown}");
    assert!(targets(&s, &v).contains(&BoxAction::FeedAgain.into()));
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::FeedAgain)), vec!["VO_BOX_FEED_RETRY"]);
    // Another slot's panel doesn't have it.
    act(&mut v, &mut s, BoxAction::Select(0));
    assert!(!targets(&s, &v).contains(&BoxAction::FeedAgain.into()));
    act(&mut v, &mut s, BoxAction::Select(1));
    s.printer.merge(&json!({"vo_box_motion": {"feed_stopped": null}}));
    assert!(!targets(&s, &v).contains(&BoxAction::FeedAgain.into()));
    assert!(act(&mut v, &mut s, BoxAction::FeedAgain).is_empty());
}

#[test]
fn a_slots_warning_shows_in_full_on_every_panel() {
    use crate::data::i18n::{text, Language};
    use crate::gfx::geom::Scale;
    for (fixture, hint) in [
        ("box-slot-feed-stopped.json", "Check that its spool turns freely, then try again."),
        ("box-slot-tangled.json", "Free its filament, then clear Tangled."),
    ] {
        for scale in [Scale::of_800x480(), Scale::of_480x272()] {
            let height = scale.h;
            let renderer = crate::ui::frame::Renderer::with_scale(scale);
            for language in [
                Language::English,
                Language::Russian,
                Language::Hungarian,
                Language::Chinese,
                Language::Japanese,
                Language::French,
            ] {
                let (mut s, v) = load(fixture);
                s.system.prefs.language = language;
                let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
                let shown: String = build(&s, &look, &v, &renderer.fonts, None)
                    .items
                    .iter()
                    .filter_map(|i| match &i.step {
                        crate::ui::step::Step::Text { text, .. } => Some(text.as_ref()),
                        _ => None,
                    })
                    .collect::<Vec<&str>>()
                    .concat();
                let bare = |s: &str| s.replace(' ', "");
                assert!(
                    bare(&shown).contains(&bare(text(language, hint))),
                    "{fixture} {language:?} at {height}: {shown}"
                );
            }
        }
    }
}

/// Whether a frame draws a picture, which on these Box pages is only the Valve Tag mark.
fn images(s: &State, v: &View) -> usize {
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    let frame = build(s, &look, v, &fonts, None);
    frame.items.iter().filter(|i| matches!(i.step, crate::ui::step::Step::Image { .. })).count()
}

#[test]
fn the_usb_tag_reader_shows_on_the_external_spool_only_while_plugged_in() {
    let reader = "vo_usb_tag_reader";
    for (fixture, line) in [
        ("box-external-tag-reader.json", "Tag read: QIDI PETG Tough"),
        ("box-external-tag-reader-ru.json", "Метка пропущена во время печати"),
    ] {
        let (mut s, v) = load(fixture);
        let subscribed = s.printer.subscription()["objects"].get(reader).cloned();
        assert_eq!(subscribed, Some(serde_json::Value::Null), "subscribed in full");
        let shown = |s: &State| texts(s, &v).iter().any(|t| t == line) && images(s, &v) == 1;
        assert!(shown(&s), "{fixture}: {:?}", texts(&s, &v));
        // Unplugged, and plugged in again.
        s.printer.merge(&json!({ reader: {"reader": null} }));
        assert!(!shown(&s) && images(&s, &v) == 0, "{fixture}");
        s.printer.merge(&json!({ reader: {"reader": "ACS ACR1552U (072f:2224)"} }));
        assert!(shown(&s), "{fixture}");
        s.printer.merge(&json!({ reader: {"last": null} }));
        let ready = if fixture.ends_with("-ru.json") {
            "Считыватель меток готов"
        } else {
            "Tag reader ready"
        };
        assert!(texts(&s, &v).iter().any(|t| t == ready), "{fixture}");
        // Klipper not ready.
        s.printer.merge(&json!({"webhooks": {"state": "shutdown"}}));
        assert_eq!(images(&s, &v), 0, "{fixture}");
        s.printer.merge(&json!({"webhooks": {"state": "ready"}}));
        assert_eq!(images(&s, &v), 1, "{fixture}");
        // Older Klipper without the module.
        let objects: Vec<String> = s.printer.objects.iter().filter(|o| *o != reader).cloned().collect();
        s.printer.set_objects(&json!({ "objects": objects }));
        assert_eq!(images(&s, &v), 0, "{fixture}");
    }
    // A Box slot's panel has no reader row.
    let (s, mut v) = load("box-external-tag-reader-ru.json");
    v.qbox.selected = Some(1);
    assert_eq!(images(&s, &v), 0);
}

#[test]
fn a_blank_tag_is_answered_from_the_filament_page_with_valve_oils_command() {
    let (mut s, mut v) = load("box-blank-tag.json");
    v.tab = Tab::Home;
    act(&mut v, &mut s, BoxAction::BlankTag(0));
    assert_eq!(v.tab, Tab::Box);
    let (slot, blank, picked) = (edit(&v).slot, edit(&v).blank.clone(), edit(&v).picked.clone());
    assert_eq!((slot, blank.as_deref()), (0, Some("a1b2c3d4")));
    let b = model::derive(&s);
    let saved = b.slot(0).unwrap();
    assert_eq!((picked.filament.as_ref(), picked.look), (saved.filament_id.as_ref(), saved.look), "prefilled");
    assert_eq!(title(&v.qbox, crate::data::i18n::Language::English).as_deref(), Some("Blank tag · Box 1 · 1A"));

    // Set and write tag is the page's only action; Save, Read tag, and Write tag aren't offered.
    let offered = targets(&s, &v);
    assert!(offered.contains(&BoxAction::BlankTagSet.into()));
    for a in [BoxAction::Save, BoxAction::WriteTag, BoxAction::ReadTag(0)] {
        assert!(!offered.contains(&a.clone().into()), "{a:?}");
    }
    assert!(act(&mut v, &mut s, BoxAction::Save).is_empty());

    act(&mut v, &mut s, BoxAction::Step(Step::Color));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    let filament = edit(&v).picked.filament.clone().expect("a filament");
    let effects = act(&mut v, &mut s, BoxAction::BlankTagSet);
    assert_eq!(v.qbox.page, Page::Slots);
    match &effects[..] {
        [Effect::BlankTag(0, tag, call)] => {
            assert_eq!(tag, "a1b2c3d4");
            assert_eq!(
                call.params["script"],
                format!("VO_BOX_RFID_BLANK_TAG SLOT=0 FILAMENT={filament} COLORS=E5484D")
            );
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_blank_tag_answered_elsewhere_or_already_answered_sends_nothing() {
    // Already answered: the page doesn't open.
    let (mut s, mut v) = load("box-blank-tag.json");
    act(&mut v, &mut s, BoxAction::BlankTag(5));
    assert_eq!(v.qbox.page, Page::Slots);
    // Answered in VO UI while the page shows: Set goes back without sending.
    let (mut s, mut v) = load("box-blank-tag-edit.json");
    assert_eq!(edit(&v).blank.as_deref(), Some("a1b2c3d4"));
    s.printer.merge(&json!({"vo_box_rfid": {"blank_tags": [
        {"slot": 0, "label": "1A", "tag": "a1b2c3d4", "filament": "QFA00", "colors": ["FFFFFF"]}
    ]}}));
    assert!(act(&mut v, &mut s, BoxAction::BlankTagSet).is_empty());
    assert_eq!(v.qbox.page, Page::Slots);
    // Without the command, neither opens nor sends.
    let (mut s, mut v) = load("box-blank-tag.json");
    s.commands.retain(|c| c != "VO_BOX_RFID_BLANK_TAG");
    act(&mut v, &mut s, BoxAction::BlankTag(0));
    assert_eq!(v.qbox.page, Page::Slots);
}

/// Slot 1A with a two-color spool.
fn multicolor(s: &mut State) {
    let boxes = &mut s.printer.status.get_mut("box_extras").unwrap()["boxes"];
    boxes[0]["filament_info"][0]["color_rgb_str"] = json!(["#33373D", "#00AA00"]);
}

#[test]
fn a_slot_is_given_several_colors_that_blend_on_the_color_page() {
    let (mut s, mut v) = load("box-slot-edit-color.json");
    let slot = edit(&v).slot;
    let look = |v: &View| edit(v).picked.look;
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0)));
    assert_eq!((edit(&v).step, look(&v)), (None, Color::hex(0).into()), "one color is one tap");
    act(&mut v, &mut s, BoxAction::Step(Step::Color));
    assert!(!targets(&s, &v).contains(&BoxAction::Gradient(true).into()), "one color can't blend");
    for color in [0xE5484D, 0xFFFFFF] {
        assert!(targets(&s, &v).contains(&BoxAction::AddColor.into()));
        act(&mut v, &mut s, BoxAction::AddColor);
        act(&mut v, &mut s, BoxAction::Color(Color::hex(color)));
        assert_eq!(edit(&v).step, Some(Step::Color), "it stays for the next color");
    }
    // The first is changed, and the second taken off.
    act(&mut v, &mut s, BoxAction::ColorAt(0));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0x2F6BFF)));
    act(&mut v, &mut s, BoxAction::ColorAt(1));
    assert!(targets(&s, &v).contains(&BoxAction::RemoveColor(1).into()));
    act(&mut v, &mut s, BoxAction::RemoveColor(1));
    act(&mut v, &mut s, BoxAction::Gradient(true));
    let two = [Color::hex(0x2F6BFF), Color::hex(0xFFFFFF)];
    assert_eq!(look(&v), crate::gfx::color::Look::new(two, true));
    v.qbox.page = match v.qbox.page {
        Page::Edit(e) => Page::Edit(Edit { step: None, ..e }),
        other => other,
    };
    assert!(texts(&s, &v).iter().any(|t| t == "Gradient · Blue · White"), "{:?}", texts(&s, &v));
    match &act(&mut v, &mut s, BoxAction::Save)[..] {
        [Effect::Send(call)] => {
            let script = call.params["script"].as_str().unwrap();
            let blends = format!("VARIABLE=vo_gradient_slot{slot} VALUE=\"['2F6BFF','FFFFFF']\"\n");
            assert!(script.contains(&blends), "{script}");
            assert!(script.ends_with(&format!("VARIABLE=color_slot{slot} VALUE=\"['2F6BFF','FFFFFF']\"")), "{script}");
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_filament_takes_eight_colors_and_a_tag_four() {
    for (tag_only, most) in [(false, 8), (true, 4)] {
        let (mut s, mut v) = load("box-slot-edit-color.json");
        if let Page::Edit(e) = &mut v.qbox.page {
            e.tag_only = tag_only;
        }
        act(&mut v, &mut s, BoxAction::Step(Step::Color));
        for _ in 0..10 {
            act(&mut v, &mut s, BoxAction::AddColor);
        }
        assert_eq!(edit(&v).picked.look.colors().len(), most);
        let offered = targets(&s, &v);
        assert!(!offered.contains(&BoxAction::AddColor.into()));
        // A tag can't say that they blend.
        assert_eq!(offered.contains(&BoxAction::Gradient(true).into()), most == 8);
    }
}

#[test]
fn a_blank_tag_answer_keeps_a_multicolor_spools_other_colors() {
    let (mut s, mut v) = load("box-blank-tag.json");
    multicolor(&mut s);
    act(&mut v, &mut s, BoxAction::BlankTag(0));
    let filament = edit(&v).picked.filament.clone().expect("a filament");
    match &act(&mut v, &mut s, BoxAction::BlankTagSet)[..] {
        [Effect::BlankTag(0, _, call)] => assert_eq!(
            call.params["script"],
            format!("VO_BOX_RFID_BLANK_TAG SLOT=0 FILAMENT={filament} COLORS=33373D,00AA00")
        ),
        other => panic!("{other:?}"),
    }

    let (mut s, mut v) = load("box-blank-tag.json");
    multicolor(&mut s);
    act(&mut v, &mut s, BoxAction::BlankTag(0));
    act(&mut v, &mut s, BoxAction::Step(Step::Color));
    act(&mut v, &mut s, BoxAction::Color(Color::hex(0xE5484D)));
    match &act(&mut v, &mut s, BoxAction::BlankTagSet)[..] {
        [Effect::BlankTag(0, _, call)] => {
            assert!(call.params["script"].as_str().unwrap().ends_with(" COLORS=E5484D,00AA00"))
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn a_slot_read_from_a_tag_gets_the_gold_chip_in_its_tiles_corner_and_beside_its_name() {
    use crate::ui::step::Step as Draw;
    let (s, mut v) = load("box-slot-tags.json");
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    let chips = |v: &View| -> Vec<(f32, f32)> {
        build(&s, &look, v, &fonts, None)
            .items
            .iter()
            .filter_map(|i| match &i.step {
                Draw::Box { r, fill, .. } if *fill == slots::CHIP_GOLD && (r.w, r.h) == slots::CHIP => Some((r.x, r.y)),
                _ => None,
            })
            .collect()
    };
    let frame = build(&s, &look, &v, &fonts, None);
    // 1A and 1C, in Box 1's tiles. 1D's spool has gone, and 2A is on Box 2's tab.
    let c = crate::screens::frame::content();
    let tile = (c.w - 3.0 * 12.0) / 4.0;
    let corner = |k: f32| (c.x + k * (tile + 12.0) + tile - 10.0 - slots::CHIP.0, c.y + 46.0 + 12.0 + 10.0);
    assert_eq!(chips(&v), [corner(0.0), corner(2.0)]);
    // Selected, 1A's details show the chip after its name too, as VO UI's SlotPanel does.
    v.qbox.selected = Some(0);
    let with_1a = chips(&v);
    assert_eq!(with_1a.len(), 3);
    assert!(with_1a[2].1 > corner(0.0).1 + 168.0, "below the tiles: {with_1a:?}");
    // 1B, set from QIDI's tag read without a format Valve Oil names, keeps the tag mark beside its material.
    let marks = frame.items.iter().filter(|i| matches!(i.step, Draw::Icon { icon: crate::gfx::icons::Icon::Nfc, .. }));
    assert_eq!(marks.count(), 1);
}

#[test]
fn a_command_waiting_for_the_printer_holds_the_other_box_buttons_back() {
    let (mut s, mut v) = load("box-load-sent.json");
    assert!(texts(&s, &v).contains(&"Waiting for the printer".into()));
    let actions =
        [BoxAction::Load(2), BoxAction::Eject(2), BoxAction::Unload(1), BoxAction::Cut, BoxAction::ReadTag(2)];
    let offered = targets(&s, &v);
    for a in actions.clone() {
        assert!(!offered.contains(&a.clone().into()), "{a:?}");
        assert!(act(&mut v, &mut s, a.clone()).is_empty(), "{a:?}");
    }
    // The buttons keep their places, so the one tapped shows its spinner where it was.
    let sent = model::derive(&s);
    let shown = model::shown_buttons(&sent, sent.slot(2).unwrap());
    s.box_sent = None;
    let free = model::derive(&s);
    assert_eq!(shown, model::shown_buttons(&free, free.slot(2).unwrap()));
    assert!(!texts(&s, &v).contains(&"Waiting for the printer".into()));
    let effects = act(&mut v, &mut s, BoxAction::Load(2));
    assert!(matches!(&effects[..], [Effect::Box(BoxAction::Load(2), _)]));
}

#[test]
fn stop_goes_while_a_retry_waits() {
    let (mut s, mut v) = load("box-failed.json");
    let sent = |action| Some(crate::data::state::BoxSent { action, id: 1 });
    s.box_sent = sent(BoxAction::Retry);
    assert!(texts(&s, &v).contains(&"Waiting for the printer".into()));
    let offered = targets(&s, &v);
    assert!(!offered.contains(&BoxAction::Retry.into()) && offered.contains(&BoxAction::StopFlow.into()));
    assert!(act(&mut v, &mut s, BoxAction::Retry).is_empty());
    assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::StopFlow)), vec!["FLOW_STOP"]);
    s.box_sent = sent(BoxAction::StopFlow);
    assert!(!targets(&s, &v).contains(&BoxAction::StopFlow.into()));
    assert!(act(&mut v, &mut s, BoxAction::StopFlow).is_empty());
}

/// The color `text` is drawn in, whole or as the end of a line.
fn ink_of(s: &State, v: &View, text: &str) -> crate::gfx::color::Color {
    let fonts = Fonts::new();
    let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
    let frame = crate::screens::build(s, &look, v, &fonts, None);
    let found = frame.items.iter().find_map(|item| match &item.step {
        crate::ui::step::Step::Text { text: t, color, .. } if t == text => Some(*color),
        _ => None,
    });
    found.unwrap_or_else(|| panic!("no {text}: {:?}", texts(s, v)))
}

#[test]
fn a_low_spool_has_its_grams_in_the_warning_color_everywhere() {
    let theme = Theme::dark(None);
    let weighed = |s: &mut State, left: Option<f64>| {
        for sp in s.slot_spools.values_mut() {
            (sp.initial_weight, sp.remaining_weight) = (left.map(|_| 1000.0), left);
            sp.used_weight = Some(1000.0 - left.unwrap_or(915.0));
        }
        s.spool = s.spool.take().map(|sp| crate::data::state::Spool { remaining_weight: left, ..sp });
    };
    for (left, own, low) in [
        (Some(99.0), "99 g left", true),
        (Some(99.4), "99 g left", true),
        (Some(99.6), "100 g left", false),
        (Some(100.0), "100 g left", false),
        (Some(0.0), "0 g left", true),
        (None, "85 g used", false),
    ] {
        let ink = |normal| if low { theme.warn } else { normal };
        // The printer's own library: a slot's tile and its spool, the spool's page, Home, and the lists.
        let (mut s, mut v) = load("spool-library-box.json");
        weighed(&mut s, left);
        assert_eq!(ink_of(&s, &v, own), ink(theme.ink_2), "{own} on a tile");
        act(&mut v, &mut s, BoxAction::OpenSpool(1));
        assert_eq!(ink_of(&s, &v, own), ink(theme.ink), "{own} on its page");
        let (mut s, v) = load("spool-left-home.json");
        weighed(&mut s, left);
        assert_eq!(ink_of(&s, &v, own), ink(theme.ink), "{own} on Home");
        // Spoolman's.
        let shown = left.map(|w| crate::data::format::weight(w, s.language()));
        let (mut s, v) = load("spoolman-box.json");
        weighed(&mut s, left);
        assert_eq!(ink_of(&s, &v, shown.as_deref().unwrap_or("—")), ink(theme.ink_2), "{left:?} from Spoolman");
        if let Some(shown) = shown {
            let (mut s, v) = load("spoolman-home.json");
            weighed(&mut s, left);
            assert_eq!(ink_of(&s, &v, &format!("{shown} left")), ink(theme.ink), "{shown} on Home");
        }
    }
    for name in ["spools.json", "spool-library-choose.json"] {
        let (mut s, v) = load(name);
        assert_eq!(ink_of(&s, &v, "240 g left"), theme.ink, "{name}");
        let pages = s.library.pages.as_mut().unwrap();
        let low = crate::data::state::Spool { remaining_weight: Some(99.0), ..pages.find(8).unwrap().clone() };
        pages.update(&low);
        assert_eq!(ink_of(&s, &v, "99 g left"), theme.warn, "{name}");
    }
    let (mut s, v) = load("spoolman-pick.json");
    let crate::data::state::SpoolList::Loaded(list) = &mut s.spool_list else { panic!("no list") };
    list.iter_mut().for_each(|sp| sp.remaining_weight = Some(99.0));
    assert_eq!(ink_of(&s, &v, "99 g"), theme.warn);
}

#[test]
fn every_spool_with_its_grams_is_drawn_by_whats_left() {
    use crate::ui::step::{filament_degrees, Step};
    // Blue at 24 %, graphite at 68.8 %, and one with no weight.
    for (name, left) in [
        ("spools.json", vec![Some(0.24), Some(0.688), None]),
        ("spool-library-choose.json", vec![Some(0.24), Some(0.688), None]),
        ("spools-opened.json", vec![Some(0.688)]),
        ("spoolman-pick.json", vec![Some(0.24), Some(0.688)]),
        ("spool-left-external.json", vec![Some(0.06), Some(0.06)]),
        ("spool-left-home.json", vec![Some(0.75)]),
        ("spool-left-choice.json", vec![Some(0.25)]),
        ("spool-left-print-setup.json", vec![Some(0.75), Some(0.5), Some(0.25), Some(0.2)]),
        // 1B was refilled, so it has no spool until it's given one or its tag is read.
        ("spool-left-runout.json", vec![Some(0.75), None, Some(0.06)]),
        ("spool-left-runout-resuming.json", vec![Some(0.5)]),
        // The spool that ran out, still counted, isn't the one being pushed in.
        ("spool-left-runout-external.json", vec![None]),
        ("spool-left-edit.json", vec![Some(0.75), Some(0.25), Some(0.06)]),
        ("spool-left-tag.json", vec![Some(0.5)]),
    ] {
        let (s, v) = load(name);
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        let frame = crate::screens::build(&s, &look, &v, &Fonts::new(), None);
        let mut drawn: Vec<u16> = frame
            .items
            .iter()
            .filter_map(|item| match &item.step {
                Step::Spool(look) if look.present => Some(look.degrees),
                _ => None,
            })
            .collect();
        for left in left {
            let degrees = filament_degrees(left);
            let at = drawn.iter().position(|d| *d == degrees);
            drawn.remove(at.unwrap_or_else(|| panic!("{name}: no spool at {left:?}, {drawn:?}")));
        }
    }
}

#[test]
fn a_slot_jogs_both_ways_from_its_own_page_as_vo_ui_does() {
    let (mut s, mut v) = load("box.json");
    assert!(targets(&s, &v).contains(&BoxAction::OpenJog(1).into()));
    act(&mut v, &mut s, BoxAction::OpenJog(1));
    let offered = targets(&s, &v);
    for (mm, script) in [(10, "VO_BOX_SLOT_JOG SLOT=1 DISTANCE=10"), (-10, "VO_BOX_SLOT_JOG SLOT=1 DISTANCE=-10")] {
        assert!(offered.contains(&BoxAction::Jog(1, mm).into()));
        assert_eq!(scripts(&act(&mut v, &mut s, BoxAction::Jog(1, mm))), [script]);
    }
    // A tap while the slot still moves, or once a print runs, sends nothing.
    for busy in [json!({"vo_box_motion": {"busy": true}}), json!({"print_stats": {"state": "printing"}})] {
        let (mut s, mut v) = load("box.json");
        act(&mut v, &mut s, BoxAction::OpenJog(1));
        s.printer.merge(&busy);
        assert!(!targets(&s, &v).contains(&BoxAction::Jog(1, 10).into()), "{busy}");
        assert!(act(&mut v, &mut s, BoxAction::Jog(1, 10)).is_empty(), "{busy}");
    }
    act(&mut v, &mut s, BoxAction::Back);
    s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
    assert!(!targets(&s, &v).contains(&BoxAction::OpenJog(1).into()), "a printing print owns the slots");
    // Stuck filament is worked free while a failed step waits, and the external spool has no motor.
    let (s, mut v) = load("box-failed.json");
    assert!(targets(&s, &v).contains(&BoxAction::OpenJog(1).into()));
    v.qbox.selected = Some(EXTERNAL_SLOT);
    assert!(!targets(&s, &v).contains(&BoxAction::OpenJog(EXTERNAL_SLOT).into()));
}

#[test]
fn a_spools_page_clears_what_was_measured_of_its_filament_after_asking() {
    use super::spool::SpoolAct;
    let (mut s, mut v) = load("spools-opened-measured.json");
    let clear = SpoolAct::Clear("QFA02".into());
    assert!(targets(&s, &v).contains(&clear.clone().into()));
    let tap = |v: &mut View, s: &mut State, a: SpoolAct| scripts(&act(v, s, BoxAction::Spool(a)));
    assert!(tap(&mut v, &mut s, clear.clone()).is_empty(), "it asks first");
    assert!(tap(&mut v, &mut s, SpoolAct::ClearAnswer(false)).is_empty());
    tap(&mut v, &mut s, clear.clone());
    assert_eq!(tap(&mut v, &mut s, SpoolAct::ClearAnswer(true)), ["VO_PRESSURE_CURVE_REMOVE FILAMENT=QFA02"]);
    // A print that starts while it asks keeps its measurements.
    tap(&mut v, &mut s, clear.clone());
    s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
    assert!(tap(&mut v, &mut s, SpoolAct::ClearAnswer(true)).is_empty());
    assert!(!targets(&s, &v).contains(&clear.clone().into()));
    s.printer.merge(&json!({"print_stats": {"state": "standby"}, "vo_pressure_curve": {"curves": [], "flows": []}}));
    assert!(!targets(&s, &v).contains(&clear.into()), "nothing left to clear");
}
