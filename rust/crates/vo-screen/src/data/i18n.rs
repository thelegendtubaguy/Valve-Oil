//! The languages and the screen's messages. `build.rs` packs them from `locales/` and VO UI's own messages, so nothing
//! is read or kept at run time. Text is found by its English ([`Language::text`]), and a message with values, or whose
//! English has more than one meaning, by its key (`say!`).

use std::fmt::{Display, Write};

include!(concat!(env!("OUT_DIR"), "/messages.rs"));
static TEXT: &str = include_str!(concat!(env!("OUT_DIR"), "/messages.txt"));

/// In the order of the messages' columns, after their keys (`LANGUAGES` in `build.rs`).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Language {
    #[default]
    English,
    Russian,
    Hungarian,
    Chinese,
    Japanese,
    French,
}

const KEYS: usize = 0;
const ENGLISH: usize = 1;

const fn piece(column: usize, row: usize) -> &'static str {
    let at = column * ROWS + row;
    TEXT.split_at(STARTS[at + 1] as usize).0.split_at(STARTS[at] as usize).1
}

const SLOTS: usize = (ROWS * 2).next_power_of_two();
const EMPTY: u16 = u16::MAX;
static BY_KEY: [u16; SLOTS] = index(KEYS);
static BY_ENGLISH: [u16; SLOTS] = index(ENGLISH);

/// The slot a text's row is in, or in the next free one after it. It takes eight bytes from along the text.
const fn slot(text: &[u8]) -> usize {
    let (mut hash, mut i) = (text.len(), 0);
    while i < 8 && !text.is_empty() {
        hash = hash * 31 + text[text.len() * i / 8] as usize;
        i += 1;
    }
    hash % SLOTS
}

const fn index(column: usize) -> [u16; SLOTS] {
    let (mut slots, mut row) = ([EMPTY; SLOTS], 0);
    while row < ROWS {
        let mut at = slot(piece(column, row).as_bytes());
        while slots[at] != EMPTY {
            at = (at + 1) % SLOTS;
        }
        slots[at] = row as u16;
        row += 1;
    }
    slots
}

const fn same(a: &[u8], b: &[u8]) -> bool {
    let mut i = 0;
    while a.len() == b.len() && i < a.len() && a[i] == b[i] {
        i += 1;
    }
    a.len() == b.len() && i == a.len()
}

/// The first row with `text` in the column `slots` is the index of.
const fn find(slots: &[u16; SLOTS], column: usize, text: &str) -> Option<usize> {
    let mut at = slot(text.as_bytes());
    while slots[at] != EMPTY {
        if same(piece(column, slots[at] as usize).as_bytes(), text.as_bytes()) {
            return Some(slots[at] as usize);
        }
        at = (at + 1) % SLOTS;
    }
    None
}

/// The row of the message `key`, for `say!`. A key that isn't there doesn't compile.
pub const fn row(key: &str) -> usize {
    match find(&BY_KEY, KEYS, key) {
        Some(row) => row,
        None => panic!("no message has this key"),
    }
}

/// `message` with its `{{values}}`.
pub fn fill(message: &str, values: &[(&str, &dyn Display)]) -> String {
    let mut out = String::with_capacity(message.len() + 32);
    let mut rest = message;
    while let Some((before, (name, after))) = rest.split_once("{{").and_then(|(b, r)| Some((b, r.split_once("}}")?))) {
        out.push_str(before);
        if let Some((_, value)) = values.iter().find(|(key, _)| *key == name.trim()) {
            let _ = write!(out, "{value}");
        }
        rest = after;
    }
    out + rest
}

impl Language {
    pub const ALL: [Language; 6] = [
        Language::English,
        Language::Russian,
        Language::Hungarian,
        Language::Chinese,
        Language::Japanese,
        Language::French,
    ];

    /// `english` in this language. Text no message has is deliberately left alone: it can be a printer name, filename,
    /// SSID, material name, identifier, or an external error.
    pub fn text(self, english: &str) -> &str {
        if self == Language::English {
            return english;
        }
        find(&BY_ENGLISH, ENGLISH, english).map_or(english, |row| self.at(row))
    }

    /// The message at `row`, for `say!`.
    pub fn at(self, row: usize) -> &'static str {
        piece(self as usize + ENGLISH, row)
    }

    /// The message with a key put together at run time.
    pub fn message(self, key: &str) -> Option<&'static str> {
        find(&BY_KEY, KEYS, key).map(|row| self.at(row))
    }

    /// The message at `key` in the plural form for `count`, which it gets as `{{count}}`.
    pub fn plural(self, key: &str, count: u64, values: &[(&str, &dyn Display)]) -> String {
        let of = |form| self.message(&format!("{key}_{form}"));
        let message = of(self.form(count)).or_else(|| of("other")).unwrap_or_default();
        fill(message, &[&[("count", &count as &dyn Display)], values].concat())
    }

    /// Chinese and Japanese have no spaces between sentences and their own punctuation.
    pub fn wide(self) -> bool {
        matches!(self, Language::Chinese | Language::Japanese)
    }

    /// What stands between two sentences.
    pub fn space(self) -> &'static str {
        if self.wide() {
            ""
        } else {
            " "
        }
    }

    /// What stands between the items of a list.
    pub fn comma(self) -> &'static str {
        if self.wide() {
            "、"
        } else {
            ", "
        }
    }

    /// The CLDR plural form of a whole number, as `Intl.PluralRules` gives it.
    fn form(self, n: u64) -> &'static str {
        match self {
            Language::Chinese | Language::Japanese => "other",
            Language::French => match n {
                0 | 1 => "one",
                n if n % 1_000_000 == 0 => "many",
                _ => "other",
            },
            Language::Russian => plural(n, "one", "few", "many"),
            Language::English | Language::Hungarian if n == 1 => "one",
            Language::English | Language::Hungarian => "other",
        }
    }

    pub fn id(self) -> &'static str {
        match self {
            Language::English => "en",
            Language::Hungarian => "hu",
            Language::Chinese => "zh",
            Language::Japanese => "ja",
            Language::French => "fr",
            Language::Russian => "ru",
        }
    }

    /// The language's own name, as VO UI's language picker shows it in every language.
    pub fn name(self) -> &'static str {
        match self {
            Language::English => "English",
            Language::Hungarian => "Magyar",
            Language::Chinese => "简体中文",
            Language::Japanese => "日本語",
            Language::French => "Français",
            Language::Russian => "Русский",
        }
    }

    pub fn from_value(value: &serde_json::Value) -> Language {
        Language::ALL.into_iter().find(|language| value == language.id()).unwrap_or_default()
    }
}

pub fn plural(n: u64, one: &'static str, few: &'static str, many: &'static str) -> &'static str {
    let rem100 = n % 100;
    if (11..=14).contains(&rem100) {
        many
    } else {
        match n % 10 {
            1 => one,
            2..=4 => few,
            _ => many,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::Path;

    /// The crate's source without its tests.
    fn source() -> String {
        fn read(folder: &Path, into: &mut String) {
            for path in std::fs::read_dir(folder).unwrap().map(|entry| entry.unwrap().path()) {
                if path.is_dir() {
                    read(&path, into);
                } else if path.file_name().is_some_and(|name| name != "tests.rs") {
                    let text = std::fs::read_to_string(path).unwrap();
                    into.push_str(text.split("#[cfg(test)]\nmod tests {").next().unwrap());
                }
            }
        }
        let mut source = String::new();
        read(&Path::new(env!("CARGO_MANIFEST_DIR")).join("src"), &mut source);
        source
    }

    /// `build.rs` refuses a message a language doesn't have and a doubled one.
    #[test]
    fn every_message_is_used() {
        let source = source();
        let literals: std::collections::HashSet<&str> = source.split('"').collect();
        let named = |key: &str| {
            let mut starts = literals.iter().map(|literal| literal.split('{').next().unwrap());
            starts.any(|start| start.contains('.') && key.starts_with(start))
        };
        // The installer's own steps come from the status service in English.
        let sent = |key: &str| key.starts_with("screen.service_");
        let unused: Vec<_> = (0..ROWS)
            .map(|row| (piece(KEYS, row), piece(ENGLISH, row)))
            .filter(|(key, english)| !literals.contains(english) && !sent(key) && !named(key))
            .collect();
        assert!(unused.is_empty(), "{unused:#?}");
    }

    #[test]
    fn text_shown_has_a_message() {
        let source = source();
        let names = ["Box", "USB", "Valve Oil"];
        let mut missing = Vec::new();
        for call in [".tr(", "language.text(", "language().text(", "lang.text(", "locale().text("] {
            for (at, _) in source.match_indices(call) {
                let Some(text) = source[at + call.len()..].trim_start().strip_prefix('"') else { continue };
                let Some((text, rest)) = text.split_once('"') else { continue };
                if rest.starts_with(')')
                    && text.contains(char::is_alphabetic)
                    && !names.contains(&text)
                    && find(&BY_ENGLISH, ENGLISH, text).is_none()
                {
                    missing.push(text);
                }
            }
        }
        assert!(missing.is_empty(), "{missing:#?}");
    }

    #[test]
    fn every_language_gives_a_message_the_same_values() {
        let values = |text: &'static str| {
            let mut names: Vec<_> = text.split("{{").skip(1).map(|rest| rest.split("}}").next().unwrap()).collect();
            names.sort_unstable();
            names.dedup();
            names
        };
        for row in 0..ROWS {
            for language in Language::ALL {
                let key = piece(KEYS, row);
                let (here, english) = (values(language.at(row)), values(Language::English.at(row)));
                // A singular can say its one in words.
                assert!(here == english || here.is_empty() && key.ends_with("_one"), "{key}: {here:?} {english:?}");
            }
        }
    }

    #[test]
    fn text_is_found_by_its_english_and_printer_text_is_left_alone() {
        assert_eq!(Language::Chinese.text("Settings"), "设置");
        assert_eq!(Language::Russian.text("External spool load tune"), "Сигнал загрузки внешней катушки");
        assert_eq!(Language::English.text("Settings"), "Settings");
        for name in ["Árvíztűrő_42.gcode", "打印机_42.gcode", "Workshop", ""] {
            assert!(Language::ALL.iter().all(|language| language.text(name) == name));
        }
        assert_ne!(Language::Hungarian.text(crate::screens::control::WAIT), crate::screens::control::WAIT);
        // Hungarian names the emergency stop apart from the Stop that ends a Box action.
        let hungarian = Language::Hungarian;
        assert_ne!(say!(hungarian, "app.topbar.estop_short"), hungarian.text("Stop"));
    }

    #[test]
    fn messages_take_values_and_plural_forms() {
        let english = Language::English;
        assert_eq!(say!(english, "files.share.copying", name = "cable_clip"), "Copying cable_clip");
        assert_eq!(fill("{{ a }} of {{b}}, {{gone}}.", &[("a", &1), ("b", &"x")]), "1 of x, .");
        assert_eq!(english.message("nothing.here"), None);
        let plates = |language: Language, count| language.plural("queue.plates", count, &[]);
        assert_eq!([1, 5].map(|count| plates(english, count)), ["1 plate", "5 plates"]);
        let screws = |count| Language::Russian.plural("tune.calibrate.turn_screws", count, &[]);
        assert_eq!(
            [1, 3, 5, 11].map(screws),
            ["1 винт", "3 винта", "5 винтов", "11 винтов"].map(|n| format!("Поверните {n}"))
        );
    }

    #[test]
    fn languages_are_read_by_id() {
        for language in Language::ALL {
            assert_eq!(Language::from_value(&serde_json::json!(language.id())), language);
        }
        assert_eq!(Language::from_value(&serde_json::json!("bad")), Language::English);
    }
}
