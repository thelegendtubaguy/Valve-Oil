use super::*;

const LIBRARY: &str = r##"{
 "QIDI PLA Basic": {"type": "PLA", "filament_id": "QFA00", "nozzle_temperature": [190, 240],
   "box_temperature_range_high": ["0"], "box_temperature_range_low": ["0"], "filament_vendor": "QIDI"},
 "QIDI PETG Basic": {"filament_vendor": "QIDI", "type": "PETG", "filament_id": "QFG00",
   "nozzle_temperature": [240, 280], "box_temperature_range_low": ["0"], "box_temperature_range_high": ["45"]},
 "J\u00e4ger \"Rot\"": {"filament_vendor": "J\u00e4ger", "type": "PLA", "filament_id": "VO1", "nozzle_temperature": ["200", "221.5"]},
 "Copy": {"filament_id": "QFA00", "filament_vendor": "X"}, "No ID": {"type": "PLA"}, "Broken": 7
}"##;

/// A status, its library's index and what it's given.
struct Printer {
    state: Vec<u64>,
    index: Vec<Entry>,
    saved: String,
    input: Input,
}

impl Printer {
    fn new(saved: &str) -> Self {
        let mut index = vec![Entry::default(); 8];
        let found = library::read(LIBRARY.as_bytes(), &mut index);
        index.truncate(found as usize);
        let mut state = vec![0u64; vo_box_status_bytes().div_ceil(8)];
        // SAFETY: a buffer of the size it takes.
        assert_eq!(
            unsafe { vo_box_status_init(state.as_mut_ptr().cast(), vo_box_status_bytes()) },
            0
        );
        let reading = Reading {
            inserted: [1; 4],
            ..Reading::default()
        };
        Self {
            state,
            index,
            saved: saved.to_owned(),
            input: Input {
                saved: core::ptr::null(),
                library: core::ptr::null(),
                index: core::ptr::null(),
                saved_len: 0,
                library_len: 0,
                filaments: 0,
                hub: 1,
                toolhead: 0,
                has_box: 1,
                version: 0,
                boxes: [reading; BOXES],
            },
        }
    }

    fn call(&mut self, room: usize) -> Result<String, i32> {
        self.input.saved = self.saved.as_ptr();
        self.input.saved_len = self.saved.len() as u32;
        self.input.version = hash(self.saved.as_bytes()) as u32;
        self.input.library = LIBRARY.as_ptr();
        self.input.library_len = LIBRARY.len() as u32;
        self.input.index = self.index.as_ptr();
        self.input.filaments = self.index.len() as u32;
        let mut out = vec![0u8; room];
        // SAFETY: everything points into this printer, which outlives the call.
        let len = unsafe {
            vo_box_status_update(
                self.state.as_mut_ptr().cast(),
                &self.input,
                out.as_mut_ptr(),
                room as u32,
            )
        };
        let len = usize::try_from(len).map_err(|_| len)?;
        Ok(String::from_utf8(out[..len].to_vec()).unwrap())
    }

    fn update(&mut self) -> String {
        self.call(32768).unwrap()
    }
}

/// The text of the field at `path`.
fn field(status: &str, path: &[&str]) -> String {
    let mut value = Json::new(status.as_bytes()).unwrap();
    for name in path {
        value = value.get(name.as_bytes());
    }
    String::from_utf8(value.text().to_vec()).unwrap()
}

#[test]
fn the_first_update_gives_every_field_and_the_next_none() {
    let mut printer = Printer::new(r#"{"box_count": 2, "enable_box": 1}"#);
    let status = printer.update();
    let count = |value: Json| value.members().count();
    let whole = Json::new(status.as_bytes()).unwrap();
    assert_eq!(whole.text().len(), status.len());
    assert_eq!((count(whole), count(whole.get(b"box"))), (13, 440));
    assert_eq!(field(&status, &["box", "box_count"]), "2");
    assert_eq!(field(&status, &["box", "loaded_slot"]), "\"slot16\"");
    assert_eq!(field(&status, &["enable_box"]), "1");
    assert_eq!(field(&status, &["load_retry_num"]), "0");
    assert_eq!(printer.update(), "");
}

#[test]
fn only_what_changed_is_given() {
    let mut printer = Printer::new(r#"{"box_count": 1}"#);
    printer.update();
    printer.input.boxes[0].temperature = 2513;
    assert_eq!(printer.update(), r#"{"box":{"box0_aht20_temp":25.13}}"#);
    printer.input.toolhead = 1;
    assert_eq!(printer.update(), r#"{"extruder_limit_state":true}"#);
    printer.input.boxes[0].target = 4500;
    printer.input.toolhead = 0;
    assert_eq!(
        printer.update(),
        r#"{"box":{"box0_box_target_temp":45.0},"extruder_limit_state":false}"#
    );
    // A Box that isn't connected shows none of its readings.
    printer.input.boxes[1].temperature = 2513;
    printer.input.boxes[1].target = 4500;
    assert_eq!(printer.update(), "");
}

#[test]
fn a_status_that_did_not_fit_is_given_whole_after_a_new_start() {
    let mut printer = Printer::new(r#"{"box_count": 1}"#);
    assert_eq!(printer.call(500), Err(-2));
    // SAFETY: a buffer of the size it takes.
    unsafe { vo_box_status_init(printer.state.as_mut_ptr().cast(), vo_box_status_bytes()) };
    let status = printer.update();
    assert_eq!(status, Printer::new(r#"{"box_count": 1}"#).update());
}

#[test]
fn decimals_are_as_python_writes_them() {
    let written = |value| {
        let mut buffer = [0; 16];
        let mut out = Out::new(&mut buffer);
        decimal(&mut out, value);
        String::from_utf8(out.since(0).to_vec()).unwrap()
    };
    let cases = [
        (0, "0.0"),
        (4500, "45.0"),
        (2513, "25.13"),
        (2510, "25.1"),
        (2503, "25.03"),
        (-346, "-3.46"),
        (-5, "-0.05"),
    ];
    for (value, text) in cases {
        assert_eq!(written(value), text);
    }
}

#[test]
fn a_saved_filament_is_its_id_or_the_default() {
    let of = |saved: &str| {
        let status = Printer::new(&format!(
            r#"{{"box_count": 1, "filament_slot0": {saved}, "filament_slot16": {saved}}}"#
        ))
        .update();
        let slot = |name: &str| field(&status, &["box", &format!("box0_filament_info_0_{name}")]);
        let external = |name: &str| field(&status, &["extra", "filament_info", name]);
        (
            [
                slot("filament_id"),
                slot("filament_str"),
                slot("vendor_str"),
                slot("max_temp"),
                slot("box_max_temp"),
            ],
            [
                external("filament_id"),
                external("filament_str"),
                external("vendor_str"),
                external("max_temp"),
                external("box_max_temp"),
            ],
        )
    };
    let text = |values: [&str; 5]| values.map(str::to_owned);
    let basic = text(["\"QFA00\"", "\"PLA Basic\"", "\"QIDI\"", "240", "0"]);
    for unset in ["null", "7", "true", "\"\"", "1.5", "[\"QFG00\"]", "{}", "NaN"] {
        assert_eq!(of(unset), (basic.clone(), basic.clone()), "{unset}");
    }
    let petg = text(["\"QFG00\"", "\"PETG Basic\"", "\"QIDI\"", "280", "45"]);
    let mut external = petg.clone();
    external[4] = "0".to_owned();
    assert_eq!(of("\"QFG00\""), (petg, external));
    assert_eq!(
        of("\" QFA00 \"").0,
        text(["\" QFA00 \"", "\"PLA Basic\"", "\"QIDI\"", "240", "0"])
    );
    assert_eq!(
        of("\"QFL99\""),
        (
            text(["\"QFL99\"", "\"Unknown\"", "\"\"", "0", "0"]),
            text(["\"QFL99\"", "\"Unknown\"", "\"Unknown\"", "240", "0"])
        )
    );
    // Escapes come out as they went in, and temperatures written as text or as fractions are whole numbers.
    assert_eq!(
        of("\"VO1\"").0,
        text(["\"VO1\"", r#""\"Rot\"""#, r#""J\u00e4ger""#, "221", "0"])
    );
}

#[test]
fn saved_colors_are_a_list_with_a_hash_each() {
    let cases = [
        ("null", "[\"#FAFAFA\"]"),
        ("7", "[\"#FAFAFA\"]"),
        ("\"\"", "[\"#FAFAFA\"]"),
        ("[]", "[\"#FAFAFA\"]"),
        ("[1]", "[\"#FAFAFA\"]"),
        ("[\"\", \"FF0000\"]", "[\"#FF0000\"]"),
        ("{\"a\": 1}", "[\"#FAFAFA\"]"),
        ("\"ff0000\"", "[\"#ff0000\"]"),
        ("\"#FF0000\"", "[\"#FF0000\"]"),
        ("[\"ff0000\", \"#00FF00\"]", "[\"#ff0000\",\"#00FF00\"]"),
    ];
    for (saved, shown) in cases {
        let status = Printer::new(&format!(r#"{{"box_count": 1, "color_slot2": {saved}}}"#)).update();
        assert_eq!(
            field(&status, &["box", "box0_filament_info_2_color_rgb_str"]),
            shown,
            "{saved}"
        );
    }
}

#[test]
fn slots_with_the_same_filament_and_color_are_refills() {
    let refills = |saved: &str, inserted: [[u8; 4]; 2]| {
        let mut printer = Printer::new(saved);
        printer.input.boxes[0].inserted = inserted[0];
        printer.input.boxes[1].inserted = inserted[1];
        field(&printer.update(), &["box", "auto_refill"])
    };
    let all = [[1; 4]; 2];
    assert_eq!(
        refills(r#"{"box_count": 2}"#, all),
        r##"[{"color":"#FAFAFA","type":"PLA Basic","slot":["1A","1B","1C","1D","2A","2B","2C","2D"]}]"##
    );
    assert_eq!(
        refills(
            r#"{"box_count": 2, "filament_slot1": "QFG00", "filament_slot4": "QFG00", "color_slot2": "FF0000"}"#,
            all
        ),
        concat!(
            r##"[{"color":"#FAFAFA","type":"PLA Basic","slot":["1A","1D","2B","2C","2D"]},"##,
            r##"{"color":"#FAFAFA","type":"PETG Basic","slot":["1B","2A"]}]"##
        )
    );
    let pair = [[1, 1, 0, 0], [0, 0, 0, 0]];
    assert_eq!(
        refills(
            r##"{"box_count": 1, "color_slot0": ["FF0000", "#00FF00"], "color_slot1": ["#FF0000", "00FF00"]}"##,
            pair
        ),
        r##"[{"color":["#FF0000","#00FF00"],"type":"PLA Basic","slot":["1A","1B"]}]"##
    );
    assert_eq!(
        refills(
            r##"{"box_count": 1, "color_slot0": ["FF0000", "00FF00"], "color_slot1": "FF0000"}"##,
            pair
        ),
        "[]"
    );
    assert_eq!(refills(r#"{"box_count": 2}"#, [[0, 1, 0, 0], [0, 0, 0, 0]]), "[]");
    assert_eq!(
        refills(r#"{"box_count": 1}"#, all),
        r##"[{"color":"#FAFAFA","type":"PLA Basic","slot":["1A","1B","1C","1D"]}]"##
    );
}

#[test]
fn what_was_saved_for_slots_shows_only_with_a_box() {
    for (count, shown, filament) in [(1, "\"slot3\"", "\"QFG00\""), (0, "\"slot16\"", "\"QFA00\"")] {
        let status = Printer::new(&format!(
            r#"{{"box_count": {count}, "last_load_slot": "slot3", "filament_slot0": "QFG00"}}"#
        ))
        .update();
        assert_eq!(field(&status, &["box", "box0_filament_info_0_filament_id"]), filament);
        for name in ["last_load_slot", "loaded_slot"] {
            assert_eq!(field(&status, &["box", name]), shown);
        }
    }
}

#[test]
fn a_box_count_that_is_no_number_is_none() {
    let cases = [
        ("null", "0"),
        ("\"x\"", "0"),
        ("[1]", "0"),
        ("2.5", "2"),
        ("-1", "0"),
        ("9", "4"),
        ("99999999999999999999", "0"),
    ];
    for (saved, count) in cases {
        let status = Printer::new(&format!(r#"{{"box_count": {saved}}}"#)).update();
        assert_eq!(field(&status, &["box", "box_count"]), count, "{saved}");
        assert_eq!(field(&status, &["box_count"]), count, "{saved}");
    }
}

#[test]
fn text_that_is_cut_off_is_read_as_far_as_it_goes() {
    let mut index = [Entry::default(); 8];
    for end in 0..LIBRARY.len() {
        library::read(&LIBRARY.as_bytes()[..end], &mut index);
    }
    let whole = r#"{"box_count": 1, "color_slot0": ["a", {"b": "\"}"}], "last_load_slot": "slot0"}"#;
    for end in 0..whole.len() {
        let mut printer = Printer::new(&whole[..end]);
        assert_eq!(printer.call(32768).err(), Some(-1), "{end}");
    }
}

#[test]
fn an_index_that_is_too_small_says_how_many_there_are() {
    let mut index = [Entry::default(); 1];
    assert_eq!(library::read(LIBRARY.as_bytes(), &mut index), 4);
    let mut index = [Entry::default(); 4];
    assert_eq!(library::read(LIBRARY.as_bytes(), &mut index), 3);
}

#[test]
fn a_sensors_last_digit_changes_nothing() {
    let mut printer = Printer::new(r#"{"box_count":1}"#);
    printer.input.boxes[0].temperature = 2450;
    assert!(printer.call(1 << 15).unwrap().contains("\"box0_aht20_temp\":24.5"));
    for (temperature, shown) in [
        (2459, ""),
        (2441, ""),
        (2460, "24.6"),
        (2455, ""),
        (0, "0.0"),
        (5, ""),
        (10, "0.1"),
    ] {
        printer.input.boxes[0].temperature = temperature;
        let changed = printer.call(1 << 15).unwrap();
        let expected = match shown {
            "" => String::new(),
            shown => format!("{{\"box\":{{\"box0_aht20_temp\":{shown}}}}}"),
        };
        assert_eq!(changed, expected, "{temperature}");
    }
}

#[test]
fn rs485_boxes_arent_counted() {
    let mut printer = Printer::new(r#"{"box_count":2}"#);
    printer.input.has_box = 0;
    let status = printer.call(1 << 15).unwrap();
    assert!(
        status.contains("\"box_count\":0") && !status.contains("\"box_count\":2"),
        "{status}"
    );
}
