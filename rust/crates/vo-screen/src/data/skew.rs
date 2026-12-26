//! Skew profiles: Valve Oil's Klipper module `vo_skew`, which corrects prints with the chosen one. Settings → Printer
//! chooses Off or a profile, once there is one; VO UI's Tune → Skew adds and removes them, since a calculator's line is
//! pasted there.

use super::i18n::{text, Language};
use super::printer::Printer;

/// The Klipper object.
pub const OBJECT: &str = "vo_skew";

/// The profiles' names, in the order the printer lists them.
pub fn profiles(p: &Printer) -> Vec<&str> {
    p.get(OBJECT, "profiles").as_array().into_iter().flatten().filter_map(|profile| profile["name"].as_str()).collect()
}

/// The profile prints use, "" for Off.
pub fn chosen(p: &Printer) -> &str {
    p.get(OBJECT, "profile").as_str().unwrap_or("")
}

/// What a running print keeps and what the next one uses, once the choice differs from what the print was given
/// (`skewPrintNote` in VO UI's `components/tune/skew.ts`).
pub fn print_note(p: &Printer, language: Language) -> Option<String> {
    let given = p.get(OBJECT, "print_profile").as_str();
    let next = chosen(p);
    // A print resumed after a power loss keeps its correction when its profile is gone.
    let corrected = p.get(OBJECT, "print_factors").as_array().is_some_and(|f| !f.is_empty());
    let now = match given {
        Some(name) if name == next => return None,
        Some("") => text(language, "This print isn't corrected.").to_string(),
        Some(name) => text(language, "This print keeps {name}.").replace("{name}", name),
        None if corrected => text(language, "This print keeps its correction.").to_string(),
        None => return None,
    };
    let next = match next {
        "" => text(language, "The next print isn't corrected.").to_string(),
        name => text(language, "The next print uses {name}.").replace("{name}", name),
    };
    let space = if matches!(language, Language::Chinese | Language::Japanese) { "" } else { " " };
    Some(format!("{now}{space}{next}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};

    fn printer(status: Value) -> Printer {
        let mut p = Printer::default();
        p.set_objects(&json!({"objects": [OBJECT]}));
        p.merge(&json!({ OBJECT: status }));
        p
    }

    #[test]
    fn says_what_the_print_keeps_as_vo_ui_does() {
        let note = |profile: &str, given: Value, factors: Value| {
            let p = printer(json!({"profile": profile, "print_profile": given, "print_factors": factors}));
            print_note(&p, Language::English)
        };
        assert_eq!(note("PLA", Value::Null, json!([])), None);
        assert_eq!(note("PLA", json!("PLA"), json!([0.001, 0, 0])), None);
        let cases = [
            ("ASA", json!("PLA"), json!([0.001, 0, 0]), "This print keeps PLA. The next print uses ASA."),
            ("", json!("PLA"), json!([0.001, 0, 0]), "This print keeps PLA. The next print isn't corrected."),
            ("ASA", json!(""), json!([]), "This print isn't corrected. The next print uses ASA."),
            ("", Value::Null, json!([0.001, 0, 0]), "This print keeps its correction. The next print isn't corrected."),
        ];
        for (profile, given, factors, shown) in cases {
            assert_eq!(note(profile, given, factors).as_deref(), Some(shown));
        }
    }

    #[test]
    fn words_match_vo_uis() {
        let locales = [
            (Language::English, include_str!("../../../../../ui/src/i18n/locales/en/tune.json")),
            (Language::French, include_str!("../../../../../ui/src/i18n/locales/fr/tune.json")),
            (Language::Hungarian, include_str!("../../../../../ui/src/i18n/locales/hu/tune.json")),
            (Language::Japanese, include_str!("../../../../../ui/src/i18n/locales/ja/tune.json")),
            (Language::Russian, include_str!("../../../../../ui/src/i18n/locales/ru/tune.json")),
            (Language::Chinese, include_str!("../../../../../ui/src/i18n/locales/zh/tune.json")),
        ];
        for (language, json) in locales {
            let tune: Value = serde_json::from_str(json).unwrap();
            assert_eq!(text(language, "Skew correction"), tune["help"]["skew"]["title"], "{language:?}");
            for (key, english) in [
                ("print_keeps", "This print keeps {name}."),
                ("print_unnamed", "This print keeps its correction."),
                ("print_off", "This print isn't corrected."),
                ("next_uses", "The next print uses {name}."),
                ("next_off", "The next print isn't corrected."),
            ] {
                let ours = text(language, english).replace("{name}", "{{name}}");
                assert_eq!(ours, tune["skew"][key].as_str().unwrap(), "{language:?} {key}");
            }
        }
    }
}
