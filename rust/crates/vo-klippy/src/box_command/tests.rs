use super::{decimal, layout, vo_box_command, vo_box_slot_read};

const LIBRARY: &str = r#"{"QIDI PLA Basic":{"filament_id":"QFA00","type":"PLA","filament_vendor":"QIDI",
"nozzle_temperature":[190,240]},"Caf\u00e9 \"Noir\"":{"filament_id":"QFX01","type":"","filament_vendor":"Café"},
"Generic PETG":{"filament_id":"QFG00","type":"PETG","filament_vendor":"Generic","nozzle_temperature":[230,280]}}"#;

fn sent(name: &str, params: &str, saved: &str) -> String {
    let call = format!(
        r#"{{"name":"{name}","line":"{name} X","params":{{{params}}},"saved":{{{saved}}},"list":"the filament library"}}"#
    );
    let mut out = [0; 4096];
    // SAFETY: each pointer has the length given with it.
    let len = unsafe {
        vo_box_command(
            call.as_ptr(),
            call.len() as u32,
            LIBRARY.as_ptr(),
            LIBRARY.len() as u32,
            out.as_mut_ptr(),
            out.len() as u32,
        )
    };
    String::from_utf8(out[..usize::try_from(len).expect("a command it has")].to_vec()).unwrap()
}

#[test]
fn a_slots_filament_is_saved_by_its_name() {
    let update = |params: &str| sent("UPDATE_FILAMENT_INFORMATION", params, "");
    let saved = r#"{"run":["SAVE_VARIABLE VARIABLE=filament_slot3 VALUE=\"'QFA00'\"","SAVE_VARIABLE VARIABLE=color_slot3 VALUE=\"['00ff00']\""]}"#;
    for (vendor, filament) in [("QIDI", "PLA Basic"), ("", "QIDI PLA Basic"), (" QIDI", "PLA Basic ")] {
        let params = format!(r###""SLOT":"3","COLOR":"##00ff00","VENDOR":"{vendor}","FILAMENT":"{filament}""###);
        assert_eq!(update(&params), saved);
    }
    let with = |slot: &str, color: &str, filament: &str| {
        update(&format!(
            r#""SLOT":"{slot}","COLOR":"{color}","VENDOR":"QIDI","FILAMENT":"{filament}""#
        ))
    };
    assert_eq!(
        with("5", "FF0000", "Nope"),
        r#"{"say":"Slot 2B's filament wasn't changed because QIDI Nope is not in the filament library."}"#
    );
    assert!(with("16", "FF0000", "Nope").contains("The external spool's filament"));
    assert_eq!(
        with("0", "red", "PLA Basic"),
        r#"{"fail":"COLOR=red isn't a color such as FF8800"}"#
    );
    for (slot, why) in [
        ("x", "unable to parse x"),
        ("17", "SLOT must have maximum of 16"),
        ("-1", "SLOT must have minimum of 0"),
    ] {
        assert_eq!(
            with(slot, "", "PLA Basic"),
            format!(r#"{{"fail":"Error on 'UPDATE_FILAMENT_INFORMATION X': {why}"}}"#)
        );
    }
    assert!(update(r#""SLOT":"0""#).contains("missing COLOR"));
}

#[test]
fn a_name_is_found_however_it_is_escaped() {
    let found = sent(
        "UPDATE_FILAMENT_INFORMATION",
        r#""SLOT":"0","COLOR":"","VENDOR":"Café","FILAMENT":"\u0022Noir\u0022""#,
        "",
    );
    assert!(found.contains("QFX01"), "{found}");
}

#[test]
fn settings_and_temperatures_become_klippers_commands() {
    for (name, params, answer) in [
        (
            "SET_ENABLE_RFID_READ",
            r#""ENABLE":" 1""#,
            "SAVE_VARIABLE VARIABLE=auto_read_rfid VALUE=1",
        ),
        (
            "SET_ENABLE_INIT_READ_RFID",
            r#""ENABLE":"0""#,
            "SAVE_VARIABLE VARIABLE=auto_init_detect VALUE=0",
        ),
        (
            "SET_ENABLE_AUTO_RELOAD",
            r#""ENABLE":"1""#,
            "SAVE_VARIABLE VARIABLE=auto_reload_detect VALUE=1",
        ),
        (
            "SET_BOX_TEMP_CONTROL",
            r#""BOX":"2","TEMP":"45""#,
            "SET_HEATER_TEMPERATURE HEATER=heater_box2 TARGET=45",
        ),
        (
            "EXTRUSION_AND_FLUSH",
            r#""HOTEND":"230""#,
            "CHECK_HOTEND_AND_FLUSH HOTEND=240",
        ),
        (
            "EXTRUSION_AND_FLUSH",
            r#""HOTEND":"300""#,
            "CHECK_HOTEND_AND_FLUSH HOTEND=300",
        ),
    ] {
        assert_eq!(sent(name, params, ""), format!(r#"{{"run":["{answer}"]}}"#));
    }
    assert_eq!(
        sent("SET_BOX_TEMP_CONTROL", r#""BOX":"1""#, ""),
        r#"{"say":"SET_BOX_TEMP_CONTROL needs BOX= and TEMP="}"#
    );
    let flush = |last: &str| {
        let saved = format!(r#""last_load_filament_id":{last}"#);
        sent("EXTRUSION_AND_FLUSH", r#""HOTEND":"200""#, &saved)
    };
    assert!(flush(r#""QFG00""#).contains("HOTEND=280"));
    assert!(flush(r#""ZZ""#).contains("HOTEND=240"));
    assert!(flush("null").contains("HOTEND=240"));
}

#[test]
fn tag_commands_give_checked_values() {
    let write = sent(
        "VO_BOX_RFID_WRITE",
        r#""SLOT":"7","SECONDS":"5.","FORMAT":"OpenSpool""#,
        r##""filament_slot7":"qfg00","color_slot7":["#ff0000","00FF00"],"filament_slot1":"QFA00""##,
    );
    assert_eq!(
        write,
        r#"{"values":{"slot":7,"label":"2D","action":"write","seconds":5,"turn":0,"step":10,"ignore":0,"only":"","filament":"QFG00","name":"Generic PETG","format":"openspool","vendor":"Generic","type":"PETG","with_name":1,"nozzle":["230","280"],"colors":["FF0000","00FF00"]}}"#
    );
    let test = |params: &str| sent("VO_BOX_RFID_TEST", &format!(r#""SLOT":"7",{params}"#), "");
    assert_eq!(
        test(r#""TURN":"-.5","STEP":"2","TAG":" AB12 ""#),
        r#"{"values":{"slot":7,"label":"2D","action":"scan","seconds":15,"turn":-0.5,"step":2,"ignore":0,"only":"ab12"}}"#
    );
    for (params, why) in [
        (r#""ACTION":"ERASE""#, "ACTION must be SCAN or WRITE."),
        (
            r#""SECONDS":"nan""#,
            "Error on 'VO_BOX_RFID_TEST X': unable to parse nan",
        ),
        (
            r#""TURN":"2001""#,
            "Error on 'VO_BOX_RFID_TEST X': TURN must have maximum of 2000.0",
        ),
        (r#""ACTION":"WRITE""#, "Error on 'VO_BOX_RFID_TEST X': missing FILAMENT"),
        (
            r#""ACTION":"WRITE","FILAMENT":"QFZ99","COLORS":"FF0000""#,
            "QFZ99 isn't in the filament library.",
        ),
        (
            r#""ACTION":"WRITE","FILAMENT":"QFA00","COLORS":"red""#,
            "COLORS takes one to 16 RGB colors, such as FF0000,00FF00.",
        ),
        (
            r#""ACTION":"WRITE","FILAMENT":"QFX01","COLORS":"FF0000","FORMAT":"OPENSPOOL""#,
            r#"Caf\u00e9 \"Noir\" has no filament type for an OpenSpool tag."#,
        ),
        (
            r#""ACTION":"WRITE","FORMAT":"NFC""#,
            "FORMAT must be QIDI or OPENSPOOL.",
        ),
    ] {
        assert_eq!(test(params), format!(r#"{{"fail":"{why}"}}"#));
    }
}

#[test]
fn bad_calls_give_minus_one_and_a_small_buffer_minus_two() {
    let call = r#"{"name":"SET_ENABLE_RFID_READ","line":"","params":{"ENABLE":"1"}}"#;
    let mut out = [0; 16];
    let run = |call: &str, out: &mut [u8]| {
        let len = call.len() as u32;
        // SAFETY: each pointer has the length given with it, and a null library is allowed.
        unsafe {
            vo_box_command(
                call.as_ptr(),
                len,
                core::ptr::null(),
                0,
                out.as_mut_ptr(),
                out.len() as u32,
            )
        }
    };
    assert_eq!(run(call, &mut out), -2);
    assert_eq!(run(r#"{"name":"G28"}"#, &mut out), -1);
    assert_eq!(run("{", &mut out), -1);
}

#[test]
fn a_slots_read_says_and_saves_what_it_found() {
    let read = |end: i32, block: &[u8; 16], slot: i32| {
        let mut out = [0; 512];
        // SAFETY: each pointer has the length given with it.
        let len = unsafe { vo_box_slot_read(end, block.as_ptr(), slot, out.as_mut_ptr(), out.len() as u32) };
        String::from_utf8(out[..usize::try_from(len).unwrap()].to_vec()).unwrap()
    };
    let block = layout::qidi_block(b"QFG07", &[[255, 0, 16], [0, 10, 0]]).unwrap();
    assert_eq!(
        read(1, &block, 7),
        r#"{"say":"rfid_respond:filament_id=QFG07 version=1 color_array=['FF0010', '000A00'] slot=slot7","save":{"filament_slot7":"QFG07","color_slot7":["FF0010", "000A00"]}}"#
    );
    assert_eq!(read(2, &block, 7), r#"{"say":"2D did not recognize the filament"}"#);
    assert_eq!(read(3, &block, 0), r#"{"say":"Unrecognized label read in 1A"}"#);
}

#[test]
fn decimals_are_read_as_python_reads_them() {
    for (text, value) in [
        ("5", 5.),
        ("-0.5", -0.5),
        (".25", 0.25),
        ("5.", 5.),
        ("+1e2", 100.),
        ("12.5E-1", 1.25),
        ("0e999", 0.),
    ] {
        assert_eq!(decimal(text.as_bytes()), Some(value), "{text}");
    }
    assert!(decimal(b"1e999").is_some_and(|value| value > 1e200));
    assert!(decimal(b"1e-999").is_some_and(|value| value < 1e-200));
    for text in ["", ".", "-", "1.2.3", "nan", "inf", "0x1", "1e", "1e5.", "5 5"] {
        assert_eq!(decimal(text.as_bytes()), None, "{text}");
    }
}
