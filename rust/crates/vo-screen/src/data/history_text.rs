//! Prints' History tab in VO UI's own words, from `ui/src/i18n/locales/<language>/history.json` and the Files table's
//! column names in `files.json`, so both say the same in every language. Read as `queue_text` reads the queue's.

use super::i18n::Language;
use super::queue_text::{fill, flatten, Table};
use std::cell::OnceCell;

fn sources(language: Language) -> [&'static str; 2] {
    macro_rules! locale {
        ($id:literal) => {
            [
                include_str!(concat!("../../../../../ui/src/i18n/locales/", $id, "/history.json")),
                include_str!(concat!("../../../../../ui/src/i18n/locales/", $id, "/files.json")),
            ]
        };
    }
    match language {
        Language::English => locale!("en"),
        Language::Russian => locale!("ru"),
        Language::Hungarian => locale!("hu"),
        Language::Chinese => locale!("zh"),
        Language::Japanese => locale!("ja"),
        Language::French => locale!("fr"),
    }
}

/// The messages the tab shows, by their keys in VO UI, `history.` and `files.` in front. The rest aren't kept.
fn read(language: Language) -> Table {
    let mut table = Table::new();
    for (source, prefix) in sources(language).into_iter().zip(["history.", "files."]) {
        flatten(serde_json::from_str(source).unwrap_or_default(), prefix, &mut table);
    }
    let shown = ["history.status.", "history.columns.", "history.job.", "files.columns."];
    let alone = ["history.jobs.empty", "history.no_component"];
    table.retain(|key, _| shown.iter().any(|group| key.starts_with(group)) || alone.contains(&key.as_str()));
    table.shrink_to_fit();
    table
}

thread_local! {
    static TABLES: [OnceCell<Table>; 6] = const { [const { OnceCell::new() }; 6] };
}

/// The message at `key`, such as `history.job.delete_title`, with its `{{values}}` from `vars`. None for a key VO UI
/// doesn't have.
pub fn find(language: Language, key: &str, vars: &[(&str, &str)]) -> Option<String> {
    TABLES.with(|tables| {
        let table = tables[language as usize].get_or_init(|| read(language));
        table.get(key).map(|text| fill(text, vars))
    })
}

/// [`find`], or the key itself where VO UI doesn't have it, as VO UI shows it.
pub fn text(language: Language, key: &str, vars: &[(&str, &str)]) -> String {
    find(language, key, vars).unwrap_or_else(|| key.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::data::history::DETAILS;

    #[test]
    fn every_language_has_what_the_tab_shows() {
        let mut keys: Vec<String> = [
            "history.jobs.empty",
            "history.no_component",
            "history.columns.start_time",
            "history.columns.end_time",
            "history.columns.print_duration",
            "history.columns.total_duration",
            "history.columns.filament_used",
            "history.job.file",
            "history.job.file_deleted",
            "history.job.delete_title",
            "history.job.delete_body",
        ]
        .map(String::from)
        .to_vec();
        keys.extend(DETAILS.iter().map(|(_, label, _)| label.to_string()));
        let languages = [
            Language::English,
            Language::Russian,
            Language::Hungarian,
            Language::Chinese,
            Language::Japanese,
            Language::French,
        ];
        for language in languages {
            for key in &keys {
                assert!(find(language, key, &[]).is_some_and(|text| !text.is_empty()), "{language:?} {key}");
            }
        }
        let vars = [("name", "cable_clip"), ("time", "Dec 21, 3:00 PM")];
        assert_eq!(
            text(Language::English, "history.job.delete_body", &vars),
            "cable_clip, started Dec 21, 3:00 PM, leaves the history. The file stays."
        );
    }
}
