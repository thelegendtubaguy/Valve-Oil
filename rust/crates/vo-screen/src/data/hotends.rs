//! The hotends measured values belong to (Valve Oil's `vo_pressure_curve`): the ones QIDI sells and the operator's own,
//! each a type and a nozzle size, and which of them the operator says is fitted. VO UI's `components/tune/hotend.ts`
//! reads the same and sends the same commands.

use super::commands::Call;
use super::gcode;
use super::i18n::{text, Language};
use super::job::FileMeta;
use super::measured::{self, OBJECT};
use super::printer::Printer;
use super::state::State;

/// The longest name the module takes, and the nozzle sizes in hundredths of a mm.
pub const NAME_LENGTH: usize = 32;
pub const SIZES: (u32, u32) = (10, 200);

#[derive(Clone, Debug, PartialEq)]
pub struct Hotend {
    pub id: String,
    pub name: String,
    /// The nozzle's, in mm.
    pub size: f64,
    /// The operator added it.
    pub own: bool,
}

impl Hotend {
    /// "Bimetal 0.4 mm"
    pub fn label(&self, language: Language) -> String {
        format!("{} {} {}", self.name, gcode::number(self.size), text(language, "mm"))
    }
}

/// A type of hotend with its sizes, smallest first.
#[derive(Clone, Debug, PartialEq)]
pub struct Type {
    pub name: String,
    pub hotends: Vec<Hotend>,
}

pub fn all(p: &Printer, language: Language) -> Vec<Hotend> {
    let listed = p.get(OBJECT, "hotends").as_array();
    let read = |h: &serde_json::Value| {
        let name = match h["type"].as_str() {
            Some("bimetal") => text(language, "Bimetal"),
            Some("tungsten") => text(language, "Tungsten carbide"),
            _ => h["name"].as_str()?,
        };
        Some(Hotend {
            id: h["id"].as_str()?.to_string(),
            name: name.to_string(),
            size: h["size"].as_f64()?,
            own: h["own"] == true,
        })
    };
    listed.into_iter().flatten().filter_map(read).collect()
}

/// The sizes of each type together, with QIDI's types before the operator's.
pub fn types(p: &Printer, language: Language) -> Vec<Type> {
    let mut types: Vec<Type> = Vec::new();
    for hotend in all(p, language) {
        match types.iter_mut().find(|t| t.name == hotend.name) {
            Some(t) => t.hotends.push(hotend),
            None => types.push(Type { name: hotend.name.clone(), hotends: vec![hotend] }),
        }
    }
    for t in &mut types {
        t.hotends.sort_by(|a, b| a.size.total_cmp(&b.size));
    }
    types
}

/// The hotend the operator says is fitted.
pub fn fitted(p: &Printer, language: Language) -> Option<Hotend> {
    let id = p.text(OBJECT, "hotend");
    all(p, language).into_iter().find(|h| h.id == id)
}

/// Klipper takes a choice now: it runs, and doesn't measure a filament with this hotend.
pub fn free(s: &State) -> bool {
    s.connected && s.printer.ready() && s.printer.get(OBJECT, "running").as_bool() != Some(true)
}

/// The nozzle size a file was sliced for, where that isn't the fitted hotend's, on a printer that measures.
pub fn other_nozzle(s: &State, meta: &FileMeta) -> Option<(f64, Hotend)> {
    let fitted = fitted(&s.printer, s.language()).filter(|_| measured::known(&s.printer))?;
    let nozzle = meta.nozzle.filter(|nozzle| *nozzle > 0.0 && (nozzle - fitted.size).abs() > 0.001)?;
    Some((nozzle, fitted))
}

pub fn choose(id: &str) -> Call {
    Call::gcode(format!("VO_HOTEND SET={id}"))
}

/// Adds a hotend with a size in hundredths of a mm, and chooses it, or chooses the listed one it names. Klipper has
/// QIDI's by their English names only.
pub fn add(p: &Printer, language: Language, name: &str, size: u32) -> Call {
    let (name, size) = (name.trim(), f64::from(size) / 100.0);
    let same = |h: &Hotend| h.name.to_lowercase() == name.to_lowercase() && (h.size - size).abs() < 0.001;
    if let Some(listed) = all(p, language).iter().find(|h| same(h)) {
        return choose(&listed.id);
    }
    // Always quoted, so any name goes through as one parameter.
    let name = name.replace('\\', "\\\\").replace('"', "\\\"");
    Call::gcode(format!("VO_HOTEND NAME=\"{name}\" SIZE={}", gcode::number(size)))
}

/// Removes the operator's hotends of a type with everything measured with them. None for the fitted one and QIDI's.
pub fn remove(s: &State, name: &str) -> Option<Call> {
    let own = removable(s, types(&s.printer, s.language()).iter().find(|t| t.name == name)?)?;
    let lines: Vec<_> = own.iter().map(|h| format!("VO_HOTEND REMOVE={}", h.id)).collect();
    Some(Call::gcode(lines.join("\n")))
}

/// What Remove takes from a type, where it's offered.
pub fn removable(s: &State, t: &Type) -> Option<Vec<Hotend>> {
    let fitted = s.printer.text(OBJECT, "hotend");
    let own: Vec<_> = t.hotends.iter().filter(|h| h.own).cloned().collect();
    (!own.is_empty() && free(s) && own.iter().all(|h| h.id != fitted)).then_some(own)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state(status: serde_json::Value) -> State {
        let mut s = State { connected: true, ..State::default() };
        s.printer.set_objects(&json!({"objects": ["webhooks", OBJECT]}));
        s.printer.merge(
            &json!({"webhooks": {"state": "ready"}, OBJECT: {"supported": true, "hotend": "bimetal-0.4", "hotends": [
            {"id": "bimetal-0.4", "type": "bimetal", "name": "Bimetal", "size": 0.4, "own": false},
            {"id": "bimetal-0.6", "type": "bimetal", "name": "Bimetal", "size": 0.6, "own": false},
            {"id": "own1", "type": "own", "name": "Maker HF", "size": 0.6, "own": true},
            {"id": "own2", "type": "own", "name": "Maker HF", "size": 0.25, "own": true}]}}),
        );
        s.printer.merge(&status);
        s
    }

    fn script(call: Option<Call>) -> Option<String> {
        Some(call?.params["script"].as_str()?.to_string())
    }

    #[test]
    fn the_sizes_of_a_type_are_together() {
        let s = state(json!({}));
        let types: Vec<_> = types(&s.printer, Language::English)
            .into_iter()
            .map(|t| (t.name, t.hotends.iter().map(|h| h.size).collect::<Vec<_>>()))
            .collect();
        assert_eq!(types, [("Bimetal".to_string(), vec![0.4, 0.6]), ("Maker HF".to_string(), vec![0.25, 0.6])]);
        assert_eq!(fitted(&s.printer, Language::English).unwrap().label(Language::English), "Bimetal 0.4 mm");
        assert!(all(&Printer::default(), Language::English).is_empty());
    }

    #[test]
    fn commands_match_vo_uis() {
        assert_eq!(script(Some(choose("own1"))).as_deref(), Some("VO_HOTEND SET=own1"));
        let p = &state(json!({})).printer;
        let added = script(Some(add(p, Language::English, "  5\" \\ HF; #1 ", 40)));
        assert_eq!(added.as_deref(), Some("VO_HOTEND NAME=\"5\\\" \\\\ HF; #1\" SIZE=0.4"));
    }

    #[test]
    fn adding_a_listed_hotend_chooses_it() {
        let p = &state(json!({})).printer;
        for (language, name, size, sent) in [
            (Language::Russian, " биметалл ", 40, "VO_HOTEND SET=bimetal-0.4"),
            (Language::English, "maker hf", 25, "VO_HOTEND SET=own2"),
            (Language::Russian, "Биметалл", 50, "VO_HOTEND NAME=\"Биметалл\" SIZE=0.5"),
        ] {
            assert_eq!(script(Some(add(p, language, name, size))).as_deref(), Some(sent));
        }
    }

    #[test]
    fn only_the_operators_and_not_the_fitted_one_can_be_removed() {
        let both = "VO_HOTEND REMOVE=own2\nVO_HOTEND REMOVE=own1";
        assert_eq!(script(remove(&state(json!({})), "Maker HF")).as_deref(), Some(both));
        assert_eq!(script(remove(&state(json!({})), "Bimetal")), None);
        for status in [
            json!({OBJECT: {"hotend": "own2"}}),
            json!({OBJECT: {"running": true}}),
            json!({"webhooks": {"state": "shutdown"}}),
        ] {
            assert_eq!(script(remove(&state(status.clone()), "Maker HF")), None, "{status}");
        }
    }

    #[test]
    fn a_file_for_another_nozzle_size_is_told_apart() {
        let other = |s: &State, nozzle: serde_json::Value| {
            other_nozzle(s, &FileMeta::parse("a.gcode", &json!({"nozzle_diameter": nozzle}))).map(|(size, _)| size)
        };
        let s = state(json!({}));
        assert_eq!(
            [json!(0.6), json!("0.6"), json!(0.4), json!(null), json!(0)].map(|n| other(&s, n)),
            [Some(0.6), Some(0.6), None, None, None]
        );
        assert_eq!(other(&state(json!({OBJECT: {"supported": false}})), json!(0.6)), None);
    }
}
