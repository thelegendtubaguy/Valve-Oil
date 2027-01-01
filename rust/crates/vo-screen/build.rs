//! Packs the screen's messages, `locales/<language>.json` and the ones it takes from VO UI, into one text and the
//! places its pieces start, for `src/data/i18n.rs` to find without reading or keeping anything at run time.
//!
//! A message from VO UI is one `locales/vo-ui.json` lists, for text the source has in English, or one whose key the
//! source names, whole or up to a `{` (`"updates.blocked.code.{code}"`), with its plural forms.

use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::path::{Path, PathBuf};
use std::{env, fs};

/// In the order of `Language`.
const LANGUAGES: [&str; 6] = ["en", "ru", "hu", "zh", "ja", "fr"];
const VO_UI: &str = "../../../ui/src/i18n/locales";

type Messages = BTreeMap<String, String>;

fn files(folder: &Path) -> impl Iterator<Item = PathBuf> {
    fs::read_dir(folder).unwrap_or_else(|e| panic!("{}: {e}", folder.display())).map(|entry| entry.unwrap().path())
}

fn json(path: &Path) -> Value {
    let text = fs::read_to_string(path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    serde_json::from_str(&text).unwrap_or_else(|e| panic!("{}: {e}", path.display()))
}

fn flatten(key: &str, value: Value, into: &mut Messages) {
    match value {
        Value::Object(fields) => fields.into_iter().for_each(|(name, value)| {
            flatten(&if key.is_empty() { name } else { format!("{key}.{name}") }, value, into);
        }),
        value => drop(into.insert(key.into(), value.as_str().expect(key).into())),
    }
}

fn read_source(folder: &Path, into: &mut String) {
    for path in files(folder) {
        if path.is_dir() {
            read_source(&path, into);
        } else {
            into.push_str(&fs::read_to_string(path).unwrap());
        }
    }
}

/// A plural form's key made the form every language has, `other`.
fn other(key: &str) -> Option<String> {
    let (key, form) = key.rsplit_once('_')?;
    matches!(form, "one" | "few" | "many" | "other").then(|| format!("{key}_other"))
}

fn main() {
    let mut own = Vec::new();
    let mut messages = Vec::new();
    for language in LANGUAGES {
        let mut all = Messages::new();
        for path in files(&Path::new(VO_UI).join(language)) {
            flatten(path.file_stem().unwrap().to_str().unwrap(), json(&path), &mut all);
        }
        if language == "ru" {
            // This screen gives a queued print's weights in Russian units, as `format::weight` does, and VO UI in "g".
            let queue = all.iter_mut().filter(|(key, _)| key.starts_with("queue."));
            queue.for_each(|(_, text)| *text = text.replace("}} g", "}} г"));
        }
        let mut ours = Messages::new();
        flatten("", json(&Path::new("locales").join(language).with_extension("json")), &mut ours);
        for (key, text) in &ours {
            assert!(
                all.insert(key.clone(), text.clone()).as_ref() != Some(text),
                "VO UI's {language} {key} is the same"
            );
        }
        own.push(ours);
        messages.push(all);
    }

    let mut source = String::new();
    read_source(Path::new("src"), &mut source);
    // Languages have plural forms of their own, so a key can be missing from English.
    let known: BTreeSet<&str> = messages.iter().flat_map(Messages::keys).map(String::as_str).collect();
    let mut named = BTreeSet::new();
    for literal in source.split('"') {
        let (start, whole) = literal.split_once('{').map_or((literal, true), |(start, _)| (start, false));
        if start.contains('.') {
            let keys = known.range(start..).copied().take_while(|key| key.starts_with(start));
            named.extend(keys.filter(|key| !whole || key[start.len()..].is_empty() || other(key).is_some()));
        }
    }
    let listed: Vec<String> = serde_json::from_value(json(Path::new("locales/vo-ui.json"))).unwrap();
    let mut keys: Vec<&str> = own[0].keys().chain(&listed).map(String::as_str).chain(named.iter().copied()).collect();
    // The first of two messages with the same English is the one the English finds, so the ones named by key go last.
    keys.sort_by_key(|key| (named.contains(key), *key));
    keys.dedup();
    let gone = own.iter().flat_map(Messages::keys).find(|key| !keys.contains(&key.as_str()));
    assert!(gone.is_none(), "{gone:?} is in locales/ and shown nowhere");
    let mut english = BTreeMap::new();
    for key in keys.iter().filter(|key| !named.contains(*key)) {
        let message = messages[0].get(*key).unwrap_or_else(|| panic!("no English message {key}"));
        let doubled = english.insert(message, key);
        assert!(doubled.is_none(), "{key} and {doubled:?} are the same text, so the source has to name one by its key");
    }

    let (mut text, mut starts) = (String::new(), String::new());
    for column in 0..=LANGUAGES.len() {
        for key in &keys {
            write!(starts, "{},", text.len()).unwrap();
            let Some(language) = column.checked_sub(1) else {
                text.push_str(key);
                continue;
            };
            let message = messages[language].get(*key).or_else(|| messages[language].get(&other(key)?));
            let message = message.unwrap_or_else(|| panic!("no {} message {key}", LANGUAGES[language]));
            text.push_str(message);
        }
    }
    let table = format!(
        "const ROWS: usize = {};\nstatic STARTS: [u32; {}] = [{starts}{}];\n",
        keys.len(),
        keys.len() * (LANGUAGES.len() + 1) + 1,
        text.len(),
    );
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    fs::write(out.join("messages.txt"), text).unwrap();
    fs::write(out.join("messages.rs"), table).unwrap();
    for path in ["build.rs", "locales", "src", VO_UI] {
        println!("cargo:rerun-if-changed={path}");
    }
}
