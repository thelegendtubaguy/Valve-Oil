use std::string::{String, ToString};
use std::vec;
use std::vec::Vec;
use std::{format, println};

use super::*;

const STEP: f64 = 0.00425;
const PUSH: &str = r#""speed":26,"accel":40,"length":18"#;

struct Box(State);

impl Box {
    /// A feed of these Boxes, each its version, with what its start sent dropped.
    fn new(versions: &[&str]) -> Self {
        let mut made = Self(State::new());
        let boxes: Vec<String> = (1..)
            .zip(versions)
            .map(|(number, version)| {
                let has = *version != "none";
                format!(
                    r#"{{"number":{number},"version":"{version}","has_feed":{has},"can_feed":{has},"can_stop":{has}}}"#
                )
            })
            .collect();
        made.say(&format!(
            r#"{{"do":"start","polarity":0,"on":[],"boxes":[{}]}}"#,
            boxes.join(",")
        ));
        made
    }

    fn one() -> Self {
        Self::new(&["02.03.01.21-valve-oil.5"])
    }

    fn say(&mut self, call: &str) -> String {
        let mut out = vec![0u8; 8192];
        // SAFETY: both are as long as the lengths say.
        let count = unsafe {
            vo_box_feed(
                (&raw mut self.0).cast(),
                call.as_ptr(),
                call.len() as u32,
                STEP,
                out.as_mut_ptr(),
                out.len() as u32,
            )
        };
        assert!(count > 0, "{call} gave {count}");
        out.truncate(count as usize);
        let text = String::from_utf8(out).unwrap();
        println!("{call} -> {text}");
        // Whole JSON, with nothing after it.
        assert_eq!(Json::new(text.as_bytes()).unwrap().text().len(), text.len());
        text
    }

    /// The steps of what follows, each as its text.
    fn steps(&mut self, call: &str) -> Vec<String> {
        let said = self.say(call);
        let steps = Json::new(said.as_bytes()).unwrap().get(b"do").items();
        steps
            .map(|step| String::from_utf8(step.text().to_vec()).unwrap())
            .collect()
    }

    fn arm(&mut self, slot: i32) -> Vec<String> {
        self.steps(&format!(r#"{{"do":"arm","slot":{slot},{PUSH},"on":[],"geared":[]}}"#))
    }
}

const STOP: [&str; 6] = [
    r#"["send",0,"set_limit",[0]]"#,
    r#"["send",0,"abort",[]]"#,
    r#"["wait",0.1]"#,
    r#"["send",0,"abort",[]]"#,
    r#"["wait",0.1]"#,
    "",
];

fn stop() -> Vec<String> {
    STOP.iter()
        .filter(|step| !step.is_empty())
        .map(ToString::to_string)
        .collect()
}

#[test]
fn an_arm_is_qidis_with_the_slots_settings() {
    let mut feed = Box::one();
    assert_eq!(
        feed.arm(1),
        [
            r#"["bind",1]"#,
            r#"["send",0,"query",[0,8400,0,0]]"#,
            r#"["send",0,"set_limit",[0]]"#,
            r#"["send",0,"start",[6118,9411,4235,1,32,1]]"#,
            r#"["info","feeding 1B, 18 mm a push at 26 mm/s and 40 mm/s²"]"#,
        ]
    );
    // Armed as asked already
    assert!(feed.arm(1).is_empty());
}

#[test]
fn an_arm_switches_the_motor_off_and_waits_before_the_box_hears_of_the_slot() {
    let mut feed = Box::one();
    let asked = format!(r#"{{"do":"arm","slot":2,{PUSH},"on":[0,2],"geared":[]}}"#);
    let said = feed.say(&asked);
    assert!(said.contains(r#"{"do":[["off",[2]],["wait",0.2]],"view""#));
    assert!(feed.say(&asked.replace("[0,2]", "[0]")).contains(r#""armed":true"#));
}

#[test]
fn a_feed_on_another_box_stops_first() {
    let mut feed = Box::new(&["1-valve-oil.3", "1-valve-oil.30"]);
    feed.arm(3);
    assert_eq!(feed.arm(4), stop());
    assert_eq!(feed.arm(4)[0], r#"["bind",4]"#);
}

#[test]
fn a_buffer_that_stays_empty_is_a_tangle_only_in_a_print_with_filament_at_the_inlet() {
    for (state, inlet, last) in [
        ("printing", "true", r#"["pause",1]"#),
        ("printing", "null", r#"["pause",1]"#),
        ("printing", "false", "toolhead sensor takes the runout"),
        ("paused", "true", "VO_BOX_FEED_RETRY"),
        ("paused", "false", "with no print running"),
    ] {
        let mut feed = Box::one();
        feed.arm(1);
        let pushed = format!(r#"{{"do":"pushed","box":0,"asks":true,"state":"{state}","inlet":{inlet},"on":[]}}"#);
        for _ in 0..7 {
            assert!(feed.steps(&pushed).is_empty());
        }
        let steps = feed.steps(&pushed);
        assert_eq!(steps.get(..5), Some(stop().as_slice()));
        assert!(steps.last().unwrap().contains(last), "{steps:?}");
        assert_eq!(feed.0.stuck, if state == "paused" && inlet == "true" { 1 } else { -1 });
    }
}

/// A check of slot 1, loaded and printing, with the extruder's motor at `at` mm.
fn pulled(at: f64) -> String {
    format!(
        r#"{{"do":"check","state":"printing","last":"slot1","toolhead":true,"hub":true,"uses_box":true,"busy":false,"flow":false,"geared":[],"inlet":true,"on":[],"extruder":{at}}}"#
    )
}

fn pauses(steps: &[String]) -> usize {
    steps.iter().filter(|step| step.contains("pause_silent")).count()
}

#[test]
fn a_buffer_that_never_asks_pauses_the_print_once_and_again_after_a_resume() {
    let mut feed = Box::one();
    feed.arm(1);
    assert_eq!(pauses(&feed.steps(&pulled(-10.5))), 0);
    assert_eq!(pauses(&feed.steps(&pulled(39.5))), 0);
    let steps = feed.steps(&pulled(41.25));
    assert_eq!(pauses(&steps), 1);
    assert!(steps[0].starts_with(
        r#"["pause_silent",1,"The Box isn't feeding 1B. Its buffer hasn't asked for filament while the extruder pulled 51 mm, so"#
    ));
    assert!(steps[0].ends_with(r#"pushed all the way in, and resume."]"#));
    assert!(!steps[0].contains("  "));
    // Until the pause has run, and while it lasts
    assert_eq!(pauses(&feed.steps(&pulled(200.))), 0);
    feed.say(r#"{"do":"print_state","state":"paused"}"#);
    assert!(feed
        .say(r#"{"do":"silent_paused","slot":1,"state":"paused"}"#)
        .contains(r#""armed":1,"stuck":null,"silent":1"#));
    assert!(feed
        .say(r#"{"do":"print_state","state":"printing"}"#)
        .contains(r#""silent":null"#));
    assert_eq!(pauses(&feed.steps(&pulled(300.))), 0);
    assert_eq!(pauses(&feed.steps(&pulled(350.))), 0);
    assert_eq!(pauses(&feed.steps(&pulled(351.))), 1);
    // A pause that failed
    assert!(feed
        .say(r#"{"do":"silent_paused","slot":1,"state":"printing"}"#)
        .contains(r#""silent":null"#));
    assert_eq!(pauses(&feed.steps(&pulled(500.))), 0);
}

#[test]
fn the_pull_is_measured_again_after_whatever_fills_or_empties_the_buffer() {
    let changed = |from: &str, to: &str| pulled(45.).replace(from, to);
    let between = [
        r#"{"do":"buffer","reading":0}"#.to_string(),
        r#"{"do":"buffer","reading":1}"#.to_string(),
        r#"{"do":"arm","slot":1,"speed":20,"accel":40,"length":18,"on":[],"geared":[]}"#.to_string(),
        r#"{"do":"print_state","state":"printing"}"#.to_string(),
        changed(r#""busy":false"#, r#""busy":true"#),
        changed(r#""geared":[]"#, r#""geared":[1]"#),
        changed("slot1", "slot2"),
        changed("printing", "paused"),
        changed(r#""extruder":45"#, r#""extruder":null"#),
        // Past what the buffer holds, with the tail in the tube
        pulled(60.).replace(r#""inlet":true"#, r#""inlet":false"#),
    ];
    for what in between {
        let mut feed = Box::one();
        feed.arm(1);
        feed.say(&pulled(0.));
        assert_eq!(pauses(&feed.steps(&what)), 0, "{what}");
        // One that asks is measured once it has filled.
        feed.say(r#"{"do":"buffer","reading":1}"#);
        assert_eq!(pauses(&feed.steps(&pulled(70.))), 0, "{what}");
        assert_eq!(pauses(&feed.steps(&pulled(121.))), 1, "{what}");
    }
    let mut feed = Box::one();
    feed.arm(1);
    feed.say(r#"{"do":"buffer","reading":0}"#);
    feed.say(&pulled(0.));
    assert_eq!(pauses(&feed.steps(&pulled(100.))), 0);
}

#[test]
fn a_long_push_and_a_jog_let_the_extruder_pull_further() {
    let jog = |slot: i32, moved: &str| {
        format!(
            r#"{{"do":"jog","slot":{slot},"moved":{moved},"state":"standby","last":"slot1","toolhead":true,"hub":true}}"#
        )
    };
    let flow = pulled(0.).replace(r#""flow":false"#, r#""flow":true"#);
    for (length, says, most) in [
        (100, vec![], 132.),
        (10, vec![], 50.),
        (18, vec![jog(1, "30.0"), jog(1, "-10.0"), jog(2, "40.0")], 70.),
        (18, vec![jog(1, "-30.0"), jog(1, "5.0")], 55.),
        (18, vec![jog(1, "30.0"), flow], 50.),
        (
            18,
            vec![jog(1, "30.0"), r#"{"do":"buffer","reading":0}"#.to_string()],
            50.,
        ),
    ] {
        let mut feed = Box::one();
        feed.steps(&format!(
            r#"{{"do":"arm","slot":1,"speed":26,"accel":40,"length":{length},"on":[],"geared":[]}}"#
        ));
        for say in &says {
            feed.say(say);
        }
        feed.say(r#"{"do":"buffer","reading":1}"#);
        feed.say(&pulled(0.));
        assert_eq!(pauses(&feed.steps(&pulled(most))), 0, "{says:?}");
        assert_eq!(pauses(&feed.steps(&pulled(most + 0.5))), 1, "{says:?}");
    }
}

#[test]
fn nothing_pauses_a_print_that_is_pausing_or_ending() {
    for status in ["pausing", "print_completing", "cancelling"] {
        let mut feed = Box::one();
        feed.arm(1);
        feed.say(&format!(r#"{{"do":"print_status","status":"{status}"}}"#));
        let mut steps = Vec::new();
        for _ in 0..8 {
            steps = feed.steps(r#"{"do":"pushed","box":0,"asks":true,"state":"printing","inlet":true,"on":[]}"#);
        }
        assert!(!steps.iter().any(|step| step.contains("pause\"")), "{steps:?}");
        feed.arm(1);
        feed.say(&pulled(0.));
        assert_eq!(pauses(&feed.steps(&pulled(60.))), 0);
    }
}

#[test]
fn a_box_without_the_feeds_firmware_is_left_out_with_what_helps() {
    for version in ["02.03.01.21", "1-valve-oil.2", "1-valve-oil.3x", "1-valve-oil.", ""] {
        let mut feed = Box::new(&["1-valve-oil.3", version]);
        assert!(
            feed.say(r#"{"do":"refusal","slot":5}"#)
                .contains("Valve Oil Box firmware"),
            "{version}"
        );
        assert!(feed
            .say(r#"{"do":"warnings","versions":["",""],"unsupported":[]}"#)
            .contains("--box 2"));
        assert!(!feed.say(r#"{"do":"refusal","slot":1}"#).contains("why"));
    }
    let mut feed = Box::new(&["none"]);
    assert!(feed.say(r#"{"do":"refusal","slot":0}"#).contains("box.cfg"));
    assert!(feed
        .say(r#"{"do":"warnings","versions":[""],"unsupported":[]}"#)
        .contains("box_feed_missing"));
}

#[test]
fn every_step_of_a_stop_is_sent_only_to_a_box_that_has_it() {
    let mut feed = Box::new(&["1-valve-oil.3", "none"]);
    let steps = feed.steps(r#"{"do":"stop","slot":null,"on":[]}"#);
    assert_eq!(steps, stop());
    assert!(feed.steps(r#"{"do":"stop","slot":4,"on":[4]}"#).is_empty());
}

#[test]
fn a_retract_takes_the_loaded_slot_along_only_outside_a_print() {
    let mut feed = Box::one();
    let asked = r#"{"do":"retract","line":"VO_RETRACT LENGTH=10 SPEED=5","params":{"LENGTH":"10","SPEED":"5"},"longest":"50.0","state":"standby","last":"slot1","hub":true,"toolhead":true,"runs_flow":false,"geared":[],"is_hot":true}"#;
    assert!(feed
        .say(asked)
        .contains(r#""pull":{"slot":1,"length":"10","speed":"5"}"#));
    for other in [
        ("standby", "printing"),
        ("slot1", "slot16"),
        (r#""is_hot":true"#, r#""is_hot":false"#),
        (r#""geared":[]"#, r#""geared":[1]"#),
        (r#""runs_flow":false"#, r#""runs_flow":true"#),
    ] {
        let alone = feed.say(&asked.replace(other.0, other.1));
        assert!(alone.contains(r"\nG1 E-10.00000 F300.000\n"), "{alone}");
    }
    for (found, other, why) in [
        (
            r#""LENGTH":"10""#,
            r#""LENGTH":"51""#,
            "LENGTH must have maximum of 50.0",
        ),
        (r#""LENGTH":"10""#, r#""LENGTH":"0""#, "LENGTH must be above 0.0"),
        (r#""LENGTH":"10","#, "", "missing LENGTH"),
        (r#""SPEED":"5""#, r#""SPEED":"fast""#, "unable to parse fast"),
    ] {
        let said = feed.say(&asked.replace(found, other));
        assert!(said.contains(&format!("': {why}\"")), "{said}");
    }
}

#[test]
fn any_call_gives_json_or_nothing() {
    let mut feed = Box::one();
    for call in ["", "{", "null", "{}", r#"{"do":"other"}"#] {
        let mut out = [0u8; 64];
        // SAFETY: both are as long as the lengths say.
        let count = unsafe {
            vo_box_feed(
                (&raw mut feed.0).cast(),
                call.as_ptr(),
                call.len() as u32,
                1.,
                out.as_mut_ptr(),
                64,
            )
        };
        assert_eq!(count, -1, "{call}");
    }
    for name in [
        "buffer",
        "pushed",
        "rejected",
        "check",
        "arm",
        "stop",
        "print_state",
        "silent_paused",
        "jog",
        "retry",
        "warnings",
        "start",
    ] {
        feed.say(&format!(r#"{{"do":"{name}"}}"#));
        feed.say(&format!(
            r#"{{"do":"{name}","slot":99999999999,"box":-4,"boxes":[1,2,3,4,5,6,7,8,9,10]}}"#
        ));
    }
}
