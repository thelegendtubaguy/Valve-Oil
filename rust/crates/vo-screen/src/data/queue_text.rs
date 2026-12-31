//! The queue's wording, read from VO UI's own messages (`ui/src/i18n/locales/<language>/queue.json`), so both say the
//! same in every language. Each language is read once, when the screen first shows it.

use super::i18n::Language;
use serde_json::Value;
use std::cell::OnceCell;
use std::collections::HashMap;

fn source(language: Language) -> &'static str {
    match language {
        Language::English => include_str!("../../../../../ui/src/i18n/locales/en/queue.json"),
        Language::Russian => include_str!("../../../../../ui/src/i18n/locales/ru/queue.json"),
        Language::Hungarian => include_str!("../../../../../ui/src/i18n/locales/hu/queue.json"),
        Language::Chinese => include_str!("../../../../../ui/src/i18n/locales/zh/queue.json"),
        Language::Japanese => include_str!("../../../../../ui/src/i18n/locales/ja/queue.json"),
        Language::French => include_str!("../../../../../ui/src/i18n/locales/fr/queue.json"),
    }
}

pub(super) type Table = HashMap<String, String>;

pub(super) fn flatten(value: Value, prefix: &str, into: &mut Table) {
    let Value::Object(fields) = value else { return };
    for (key, value) in fields {
        let key = format!("{prefix}{key}");
        match value {
            Value::String(text) => {
                into.insert(key, text);
            }
            nested => flatten(nested, &format!("{key}."), into),
        }
    }
}

thread_local! {
    static TABLES: [OnceCell<Table>; 6] = const { [const { OnceCell::new() }; 6] };
}

fn with<R>(language: Language, read: impl FnOnce(&Table) -> R) -> R {
    TABLES.with(|tables| {
        read(tables[language as usize].get_or_init(|| {
            let mut table = Table::new();
            flatten(serde_json::from_str(source(language)).unwrap_or_default(), "", &mut table);
            if language == Language::Russian {
                // This screen gives weights in Russian units, as `format::weight` does, and VO UI in "g".
                table.values_mut().for_each(|text| *text = text.replace("}} g", "}} г"));
            }
            table
        }))
    })
}

pub(super) fn fill(template: &str, vars: &[(&str, &str)]) -> String {
    let mut out = String::with_capacity(template.len() + 32);
    let mut rest = template;
    while let Some((before, after)) = rest.split_once("{{") {
        out.push_str(before);
        let Some((name, tail)) = after.split_once("}}") else { break };
        out.push_str(vars.iter().find(|(key, _)| *key == name.trim()).map_or("", |(_, value)| value));
        rest = tail;
    }
    out.push_str(rest);
    out
}

/// The message at `key`, such as `plate.title`, with its `{{values}}` from `vars`. A key that isn't there shows itself,
/// as in VO UI.
pub fn text(language: Language, key: &str, vars: &[(&str, &str)]) -> String {
    with(language, |table| fill(table.get(key).map_or(key, String::as_str), vars))
}

/// The CLDR plural form of a whole number, as `Intl.PluralRules` gives it.
pub(super) fn form(language: Language, n: u64) -> &'static str {
    match language {
        Language::Chinese | Language::Japanese => "other",
        Language::French => match n {
            0 | 1 => "one",
            n if n % 1_000_000 == 0 => "many",
            _ => "other",
        },
        Language::Russian => super::i18n::plural(n, "one", "few", "many"),
        Language::English | Language::Hungarian => {
            if n == 1 {
                "one"
            } else {
                "other"
            }
        }
    }
}

/// The message at `key` in the plural form for `count`, which it gets as `{{count}}`.
pub fn plural(language: Language, key: &str, count: u64, vars: &[(&str, &str)]) -> String {
    let number = count.to_string();
    let mut all = vec![("count", number.as_str())];
    all.extend(vars);
    with(language, |table| {
        let of = |form: &str| table.get(&format!("{key}_{form}"));
        fill(of(form(language, count)).or_else(|| of("other")).map_or(key, String::as_str), &all)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_and_plurals() {
        let en = Language::English;
        assert_eq!(text(en, "plate.again", &[("name", "cable_clip")]), "Yes, print cable_clip again");
        assert_eq!(plural(en, "prints", 1, &[]), "1 print");
        assert_eq!(plural(en, "prints", 5, &[]), "5 prints");
        assert_eq!(text(en, "nothing.here", &[]), "nothing.here");
        for language in
            [Language::Russian, Language::French, Language::Hungarian, Language::Chinese, Language::Japanese]
        {
            for count in [0, 1, 2, 5, 11, 21, 22] {
                let shown = plural(language, "prints", count, &[]);
                assert!(shown.contains(&count.to_string()), "{language:?} {count}: {shown}");
            }
        }
    }
}
