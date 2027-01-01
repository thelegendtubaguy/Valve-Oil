use super::{vo_box_tag_filament, Decoded, Layout, Text};

const LIBRARY: &str = r#"{"QIDI PLA Basic":{"filament_id":"QFA00","type":"PLA","filament_vendor":"QIDI",
"nozzle_temperature":[190,240]},"QIDI PPA-CF":{"filament_id":"QFN30","type":"PPA-CF","filament_vendor":"QIDI",
"nozzle_temperature":[300,320]},"Generic PLA":{"filament_id":"QFA90","type":"PLA","filament_vendor":"Generic",
"nozzle_temperature":["190","240"]},"Generic PETG HF":{"filament_id":"QFG91","type":"PETG","filament_vendor":"Generic"},
"Generic PETG Basic":{"filament_id":"QFG90","type":"petg","filament_vendor":"Generic"},
"Bambu PLA Matte":{"filament_id":"QFZ01","type":"PLA","filament_vendor":"Bambu"},
"Caf\u00c9 PLA Silk":{"filament_id":"QFX01","type":"PLA","filament_vendor":"Caf\u00c9"},
"Bambu Broken":{"filament_id":"7","type":"PLA","filament_vendor":"Bambu"},"Text":"x"}"#;
const CATALOG: &str = r#"{"brand_aliases":{"bambu lab":"Bambu"},"bambu_ids":{"GFA01":"Bambu PLA Matte"},
"creality_materials":{"01001":["Creality","Hyper PLA","PLA"],"00001":["Generic","PLA",null]},
"elegoo_materials":{"00807665":"PLA"},"elegoo_subtypes":{"0003":"PLA Silk"},
"tigertag_materials":{"12844":["ASA","ASA"]},"tigertag_brands":{"1":"Atome3D"},"tigertag_aspects":{"92":"Silk"}}"#;

fn tag(brand: &str, material: &str, kind: &str) -> Decoded {
    let mut decoded = Decoded::EMPTY;
    (decoded.brand, decoded.material, decoded.kind) = (Text::of(&[brand]), Text::of(&[material]), Text::of(&[kind]));
    decoded.color_count = 1;
    decoded
}

fn named(decoded: &Decoded, layout: Layout, limit: f64) -> String {
    let mut out = [0; 1024];
    // SAFETY: each pointer has the length given with it.
    let len = unsafe {
        vo_box_tag_filament(
            decoded,
            layout as i32,
            LIBRARY.as_ptr(),
            LIBRARY.len() as u32,
            CATALOG.as_ptr(),
            CATALOG.len() as u32,
            limit,
            out.as_mut_ptr(),
            out.len() as u32,
        )
    };
    String::from_utf8(out[..usize::try_from(len).unwrap()].to_vec()).unwrap()
}

/// The library's filament for a tag, by name.
fn found(brand: &str, material: &str, kind: &str) -> String {
    let answer = named(&tag(brand, material, kind), Layout::Openspool, 315.);
    let (_, name) = answer.split_once("\"name\":").unwrap();
    name.split_once(",\"id\"").unwrap().0.trim_matches('"').to_owned()
}

#[test]
fn the_brands_own_filament_comes_first_and_then_its_type() {
    for (brand, material, kind, name) in [
        ("QIDI", "PLA Basic", "PLA", "QIDI PLA Basic"),
        ("qidi", "pla basic", "", "QIDI PLA Basic"),
        ("Bambu Lab", "PLA Matte", "PLA", "Bambu PLA Matte"),
        ("caf\u{e9}", "PLA Silk", "PLA", "Caf\\u00c9 PLA Silk"),
        ("Fennec", "PLA Glow", "PLA", "Generic PLA"),
        ("Fennec", "PLA Glow", "", "Generic PLA"),
        // No plain Generic PETG, so the first by name of the Generic ones.
        ("Fennec", "PETG", "PETG", "Generic PETG Basic"),
        ("Fennec", "PPA-CF", "PPA-CF", "null"),
        ("Bambu", "Broken", "", "null"),
        ("", "", "", "null"),
    ] {
        assert_eq!(found(brand, material, kind), name, "{brand} {material} {kind}");
    }
}

#[test]
fn an_alias_is_looked_for_under_the_brand() {
    let mut decoded = tag("Bambu", "Matte", "PETG");
    decoded.alias = Text::of(&["PLA Matte"]);
    assert!(named(&decoded, Layout::Anycubic, 315.).ends_with(r#""name":"Bambu PLA Matte","id":"QFZ01"}"#));
}

#[test]
fn the_nozzles_limit_leaves_out_what_it_cant_heat_to() {
    let ppa = tag("QIDI", "PPA-CF", "PPA-CF");
    assert!(named(&ppa, Layout::Openspool, 315.).ends_with(r#""name":null,"id":null}"#));
    assert!(named(&ppa, Layout::Openspool, 320.).ends_with(r#""id":"QFN30"}"#));
    assert!(named(&ppa, Layout::Openspool, f64::INFINITY).ends_with(r#""id":"QFN30"}"#));
}

#[test]
fn the_makers_numbers_get_their_names() {
    let mut creality = tag("", "", "");
    creality.code = Text::of(&["01001"]);
    assert_eq!(
        named(&creality, Layout::Creality, 315.),
        r#"{"brand":"Creality","material":"Hyper PLA","kind":"PLA","name":"Generic PLA","id":"QFA90"}"#
    );
    creality.code = Text::of(&["99999"]);
    assert_eq!(
        named(&creality, Layout::Creality, 315.),
        r#"{"brand":"Creality","material":"99999","kind":null,"name":null,"id":null}"#
    );
    creality.code = Text::of(&["00001"]);
    assert!(named(&creality, Layout::Creality, 315.).contains(r#""material":"PLA","kind":null,"name":"Generic PLA""#));
    let mut bambu = tag("Bambu Lab", "PLA Something", "PLA");
    bambu.code = Text::of(&["GFA01"]);
    assert!(
        named(&bambu, Layout::Bambu, 315.).contains(r#""material":"PLA Matte","kind":"PLA","name":"Bambu PLA Matte""#)
    );
    let mut elegoo = tag("Elegoo", "", "PLA");
    elegoo.codes = [0x0080_7665, 3, 0];
    assert!(named(&elegoo, Layout::Elegoo, 315.).contains(r#""material":"PLA Silk""#));
    elegoo.codes[1] = 99;
    assert!(named(&elegoo, Layout::Elegoo, 315.).contains(r#""material":"PLA""#));
    elegoo.codes[0] = 1;
    assert_eq!(named(&elegoo, Layout::Elegoo, 315.), "");
    let mut tiger = tag("", "", "");
    tiger.codes = [12844, 1, 92];
    assert!(
        named(&tiger, Layout::Tigertag, 315.).starts_with(r#"{"brand":"Atome3D","material":"ASA Silk","kind":"ASA""#)
    );
    tiger.codes[2] = 5;
    assert!(named(&tiger, Layout::Tigertag, 315.).contains(r#""material":"ASA","#));
    tiger.codes[1] = 2;
    assert_eq!(named(&tiger, Layout::Tigertag, 315.), "");
}

#[test]
fn a_tag_without_a_makers_data_names_nothing() {
    let pla = tag("QIDI", "PLA Basic", "PLA");
    for layout in [Layout::None, Layout::Qidi, Layout::Blank, Layout::Unknown] {
        assert_eq!(named(&pla, layout, 315.), "");
    }
    let mut colorless = pla;
    colorless.color_count = 0;
    assert_eq!(named(&colorless, Layout::Openspool, 315.), "");
    // SAFETY: a null pointer is allowed.
    let none = unsafe {
        vo_box_tag_filament(
            core::ptr::null(),
            4,
            core::ptr::null(),
            0,
            core::ptr::null(),
            0,
            0.,
            core::ptr::null_mut(),
            0,
        )
    };
    assert_eq!(none, -1);
}

#[test]
fn what_the_tag_says_is_escaped() {
    let answer = named(&tag("A\"B\\", "x\u{1}y", ""), Layout::Openspool, 315.);
    assert!(answer.starts_with(r#"{"brand":"A\"B\\","material":"x y""#), "{answer}");
}
