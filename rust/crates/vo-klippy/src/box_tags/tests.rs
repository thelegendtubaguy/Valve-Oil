use super::vo_box_tags;

const IN: &str = "[0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0]";

fn tell(what: &str, state: &str, rest: &str) -> String {
    let call = format!(r#"{{"do":"{what}","state":{state}{rest}}}"#);
    let mut out = [0; 8192];
    // SAFETY: each pointer has the length given with it.
    let len = unsafe { vo_box_tags(call.as_ptr(), call.len() as u32, out.as_mut_ptr(), out.len() as u32) };
    String::from_utf8(out[..usize::try_from(len).expect(what)].to_vec()).unwrap()
}

fn slot3(known: &str) -> String {
    format!(r#"{{"slots":{{"3":{{{known}}}}},"ignored":["aa"]}}"#)
}

fn event(what: &str, known: &str, inlet: &str, rest: &str) -> String {
    let inlets = IN.replacen("0,0,0,0", &format!("1,1,1,{inlet}"), 1);
    tell(what, &slot3(known), &format!(r#","slot":3,"inlets":{inlets}{rest}"#))
}

/// The state slot 1D is left in, and what else is to be done.
fn after(known: &str, more: &str) -> String {
    let known = if known.is_empty() {
        String::new()
    } else {
        format!(r#""3":{{{known}}}"#)
    };
    format!(r#"{{"state":{{"slots":{{{known}}},"ignored":["aa"]}}{more}}}"#)
}

#[test]
fn two_tagless_reads_leave_a_slot_out_of_the_start_up_read() {
    let once = r#""tagless":1,"seen":0"#;
    let twice = r#""tagless":2,"seen":0"#;
    assert_eq!(event("read", "", "0", ""), after(once, ""));
    assert_eq!(event("read", once, "0", ""), after(twice, ""));
    assert_eq!(event("read", twice, "0", ""), after(twice, ""));
    // No filament in, or a tag.
    assert_eq!(event("read", twice, "1", ""), after("", ""));
    assert!(!event("read", twice, "0", r#","accepted":true,"layout":"bambu""#).contains("tagless"));
    let out = |known: &str, inlet: &str, followed: &str| {
        event("start", known, inlet, &format!(r#","followed":[{followed}]"#))
    };
    assert!(out(twice, "0", "2,3").ends_with(r#","left_out":[3]}"#));
    for (known, inlet, followed) in [
        (once, "0", "3"),
        (twice, "1", "3"),
        (twice, "null", "3"),
        (twice, "0", "2"),
    ] {
        assert!(out(known, inlet, followed).ends_with(r#","left_out":[]}"#));
    }
    // Filament that moved at the inlet since.
    assert!(
        event("watch", twice, "1", "").contains(r#""log":["1D changed filament; the start-up read reads it again"]"#)
    );
    assert_eq!(event("watch", twice, "0", ""), after(twice, ""));
    assert_eq!(event("watch", r#""tagless":2,"seen":null"#, "0", ""), after(twice, ""));
}

#[test]
fn a_slot_read_from_a_tag_is_marked_until_its_filament_leaves() {
    let marked = r#""mark":{"format":"bambu","loaded":true},"was":0"#;
    assert_eq!(
        event("read", "", "0", r#","accepted":true,"layout":"bambu""#),
        after(marked, "")
    );
    assert!(event("read", "", "0", r#","accepted":true,"layout":null"#).contains(r#""format":"qidi""#));
    assert_eq!(event("watch", marked, "0", ""), after(marked, ""));
    assert_eq!(event("watch", marked, "1", ""), after("", ""));
    assert!(!event("read", marked, "0", "").contains("mark"));
    // A spool read on an empty slot's rollers counts as in once its inlet was clear first.
    let rollers = |was: &str| format!(r#""mark":{{"format":"bambu","loaded":false}},"was":{was}"#);
    assert_eq!(
        event("read", "", "1", r#","accepted":true,"layout":"bambu""#),
        after(&rollers("1"), "")
    );
    assert_eq!(event("watch", &rollers("null"), "0", ""), after(&rollers("0"), ""));
    assert_eq!(event("watch", &rollers("1"), "0", ""), after(marked, ""));
    assert_eq!(event("watch", &rollers("1"), "1", ""), after(&rollers("1"), ""));
}

#[test]
fn a_blank_tag_that_turned_with_the_spool_is_asked_about() {
    let asked = r#""tagless":1,"seen":0,"blank":{"tag":"bb"}"#;
    let read = |known: &str, inlet: &str, tag: &str| event("read", known, inlet, &format!(r#","blank":"{tag}""#));
    assert_eq!(
        read("", "0", "bb"),
        after(asked, r#","log":["slot 1D's spool has a blank tag bb"]"#)
    );
    assert!(!read("", "1", "bb").contains("blank"));
    assert!(!read("", "0", "aa").contains("blank"));
    assert!(!read(r#""blank":{"tag":"bb"}"#, "0", "bb").contains("log"));
    assert!(read(r#""blank":{"tag":"cc"}"#, "0", "bb").contains(r#""blank":{"tag":"bb"}"#));
    let answered = r#""blank":{"tag":"cc","filament":"QFA00","colors":["FF0000"],"name":"QIDI PLA"}"#;
    assert!(read(answered, "0", "bb").contains(answered));
    assert_eq!(
        event("watch", r#""blank":{"tag":"bb"}"#, "1", ""),
        after(
            "",
            r#","log":["slot 1D's blank tag question dropped: its filament left the slot"]"#
        )
    );
}

#[test]
fn a_read_that_took_the_written_tag_ends_the_answer() {
    let answered =
        r#""blank":{"tag":"bb","filament":"QFA00","colors":["1","2","3","4","5"],"name":"N"},"written":true"#;
    let read = |color: &str| {
        event(
            "read",
            answered,
            "0",
            &format!(r#","accepted":true,"layout":"qidi","color":{color}"#),
        )
    };
    let more = read(r#"["1","2","3","4"]"#);
    assert!(more.contains(r#""colors":["1","2","3","4","5"]}"#), "{more}");
    assert!(
        !more.contains("blank\"") && !more.contains("written") && !more.contains("reread"),
        "{more}"
    );
    assert!(!read(r#"["1","2","3","9"]"#).contains(r#""colors""#));
    assert!(!read("null").contains(r#""colors""#));
}

#[test]
fn a_tag_written_and_not_read_back_is_read_once_more() {
    let known = r#""blank":{"tag":"bb","filament":"QFA00"}"#;
    let lost = event("written", known, "0", r#","lost":true"#);
    assert!(
        lost.contains(r#""written":true"#) && lost.contains("left the reader mid-write"),
        "{lost}"
    );
    let unread = event("written", known, "0", r#","written":true,"reason":"no answer""#);
    assert!(
        unread.contains(r#""written":true"#) && unread.contains("not read back: no answer"),
        "{unread}"
    );
    let fine = event("written", known, "0", r#","written":true,"verified":true"#);
    assert!(!fine.contains(r#""written":true"#), "{fine}");
    let again = event("read", &format!(r#"{known},"written":true"#), "0", "");
    assert!(
        again.contains(r#""rereads":1"#) && again.ends_with(r#","reread":true}"#),
        "{again}"
    );
    let twice = event("read", &format!(r#"{known},"written":true,"rereads":1"#), "0", "");
    assert!(
        twice.contains(r#""rereads":1"#) && !twice.contains(r#""reread":"#),
        "{twice}"
    );
}

#[test]
fn a_tag_that_refuses_the_answer_isnt_asked_about_again() {
    let known = r#""blank":{"tag":"bb","filament":"QFA00","name":"QIDI \"PLA\""}"#;
    let refused = event("written", known, "0", r#","reason":"it is locked""#);
    assert_eq!(
        refused,
        r#"{"state":{"slots":{},"ignored":["aa","bb"]},"log":["slot 1D's blank tag question dropped: the tag can't be written: it is locked"],"say":"Slot 1D's spool tag can't be written (it is locked). The slot stays set to QIDI \"PLA\"."}"#
    );
    let many: Vec<String> = (0..64).map(|tag| format!("\"{tag}\"")).collect();
    let state = format!(r#"{{"slots":{{"3":{{{known}}}}},"ignored":[{}]}}"#, many.join(","));
    let full = tell("written", &state, &format!(r#","slot":3,"inlets":{IN}"#));
    assert!(
        full.contains(r#""ignored":["1","2""#) && full.contains(r#""63","bb"]"#),
        "{full}"
    );
}

#[test]
fn an_answer_sets_the_slot_and_starts_its_read_when_it_may() {
    let asked = r#""blank":{"tag":"bb"},"rereads":1"#;
    let answer = |known: &str, rest: &str| {
        event(
            "answer",
            known,
            "0",
            &format!(r#","filament":"QFA00","colors":["FF0000"],"name":"QIDI PLA"{rest}"#),
        )
    };
    let answered = r#""blank":{"tag":"bb","filament":"QFA00","colors":["FF0000"],"name":"QIDI PLA"}"#;
    assert_eq!(
        answer(asked, r#","hub":1,"last_load_slot":"slot16""#),
        after(
            answered,
            r#","say":"Slot 1D is set to QIDI PLA. Its spool tag is written the next time it comes past the reader, in a read of the slot that starts now.","read":true"#
        )
    );
    for (rest, why) in [
        (r#","printing":true,"prints":true,"used":[1,2]"#, "a print is running"),
        // A paused print's slots can be answered.
        (r#","prints":true"#, "a print is running"),
        (
            r#","hub":1,"slot_sync":"slot3""#,
            "its filament is loaded to the toolhead",
        ),
        (
            r#","hub":1,"last_load_slot":"slot2""#,
            "filament is loaded from the Box or at its hub",
        ),
        (r#","hub":0"#, "filament is loaded from the Box or at its hub"),
        (r#","hub":1,"busy":true"#, "the Box is busy"),
    ] {
        let told = answer(asked, rest);
        assert!(
            told.contains(answered) && told.contains(&format!("(not now: {why})")) && !told.contains("\"read\""),
            "{told}"
        );
    }
    for rest in [r#","printing":true,"used":[1,3]"#, r#","printing":true,"used":null"#] {
        let told = answer(asked, rest);
        assert!(
            told.contains(r#""fail":"Slot 1D isn't set while a print that may use it runs."#),
            "{told}"
        );
        assert!(told.contains(r#""blank":{"tag":"bb"}"#), "{told}");
    }
    assert!(answer("", "").contains(r#""fail":"Slot 1D has no blank spool tag waiting for its filament.""#));
    let ignored = answer(asked, r#","ignore":true"#);
    assert!(
        ignored.starts_with(r#"{"state":{"slots":{"3":{"rereads":1}},"ignored":["aa","bb"]},"say":"#),
        "{ignored}"
    );
}

#[test]
fn why_a_read_cant_start() {
    let why = |inlet: &str, rest: &str| event("blocker", "", inlet, rest);
    assert!(why("0", r#","hub":null"#).ends_with(r#","why":null}"#));
    assert!(why("1", "").ends_with(r#","why":"its inlet sensor sees no filament"}"#));
}

#[test]
fn what_was_saved_is_taken_as_far_as_it_can_be() {
    let load = |rest: &str| {
        tell(
            "load",
            r#"{"ignored":["a",7,"b"]}"#,
            &format!(r#","inlets":{IN},"followed":[2,3]{rest}"#),
        )
    };
    let saved = r#","tagless":{"2":5,"3":"2","4":-1,"16":2},"marks":{"1":{"format":"qidi"},"2":{"format":"","loaded":true},
        "3":{"format":"bambu","loaded":1}},"blanks":{"0":{"tag":"bb","name":"N"},"5":{"tag":7},"6":"x"}"#;
    assert_eq!(
        load(saved),
        r#"{"state":{"slots":{"0":{"blank":{"tag":"bb","name":"N"}},"2":{"tagless":2,"seen":null},"3":{"mark":{"format":"bambu","loaded":false},"was":null}},"ignored":["a","b"]}}"#
    );
    assert_eq!(
        load(r#","tagless":null,"marks":[],"blanks":"x""#),
        r#"{"state":{"slots":{},"ignored":["a","b"]}}"#
    );
}

#[test]
fn a_tag_that_stayed_is_probably_the_other_slots() {
    let stayed = event("read", "", "0", r#","stayed":true"#);
    assert!(
        stayed.contains("so it's probably slot 1C's. Slot 1D keeps its filament and spool."),
        "{stayed}"
    );
}

#[test]
fn what_it_cant_do() {
    // SAFETY: each pointer has the length given with it, and null is allowed.
    unsafe {
        let mut out = [0; 64];
        let call = |text: &str, out: &mut [u8]| {
            vo_box_tags(text.as_ptr(), text.len() as u32, out.as_mut_ptr(), out.len() as u32)
        };
        assert_eq!(call(r#"{"do":"nothing"}"#, &mut out), -1);
        assert_eq!(call(r#"{"do":"read"}"#, &mut out), -1);
        assert_eq!(
            call(
                &format!(r#"{{"do":"read","slot":3,"stayed":true,"inlets":{IN}}}"#),
                &mut out
            ),
            -2
        );
        assert_eq!(vo_box_tags(core::ptr::null(), 0, core::ptr::null_mut(), 0), -1);
    }
}
