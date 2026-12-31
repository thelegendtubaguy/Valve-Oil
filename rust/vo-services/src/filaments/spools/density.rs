//! Grams from the length of filament extruded, for 1.75 mm filament.

pub const DIAMETER: f64 = 1.75;

/// Typical densities in g/cm³ of the filament library's types, mostly those OrcaSlicer's QIDI and generic profiles
/// give. A type that isn't here takes its base type's.
const DENSITIES: [(&str, f64); 31] = [
    ("PLA", 1.24),
    ("PLA-CF", 1.25),
    ("PETG", 1.27),
    ("PETG-CF", 1.25),
    ("PET", 1.33),
    ("PET-CF", 1.30),
    ("PET-GF", 1.38),
    ("ABS", 1.05),
    ("ABS-GF", 1.15),
    ("ASA", 1.07),
    ("ASA-AERO", 1.03),
    ("PC", 1.20),
    ("PC-ABS-FR", 1.19),
    ("PA", 1.12),
    ("PA-S", 1.16),
    ("PA6", 1.12),
    ("PA6-CF", 1.09),
    ("PA6-GF", 1.20),
    ("PA12", 1.01),
    ("PA12-CF", 1.09),
    ("PAHT", 1.20),
    ("PAHT-GF", 1.27),
    ("PAHT-S", 1.26),
    ("UltraPA", 1.21),
    ("UltraPA-CF25", 1.23),
    ("PPA", 1.17),
    ("PPS", 1.30),
    ("PVA", 1.24),
    ("PEBA", 1.15),
    ("TPU", 1.21),
    ("TPU-AERO", 1.15),
];

/// The density of `material`'s own entry, else of its base type (`PETG-XX` as PETG).
fn listed(material: &str) -> Option<f64> {
    let mut name = material;
    loop {
        if let Some((_, density)) = DENSITIES.iter().find(|(known, _)| known.eq_ignore_ascii_case(name)) {
            return Some(*density);
        }
        name = name.rsplit_once('-')?.0;
    }
}

/// `material`'s density in g/cm³, PLA's for a type nothing here covers.
pub fn density(material: Option<&str>) -> f64 {
    material.and_then(listed).unwrap_or(DENSITIES[0].1)
}

/// The milligrams `length` mm of `material` weighs, as a density in g/cm³ is one in mg/mm³.
pub fn milligrams(length: f64, material: Option<&str>) -> f64 {
    length * std::f64::consts::PI * (DIAMETER / 2.0).powi(2) * density(material)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    #[test]
    fn every_library_type_has_a_density_of_its_own_or_its_base_type() {
        let library: Value =
            serde_json::from_str(include_str!("../../../../../installer/filaments/library.json")).unwrap();
        let filaments = library["filaments"].as_array().unwrap();
        assert!(filaments.len() > 100);
        for filament in filaments {
            let kind = filament["entry"]["type"].as_str().unwrap();
            assert!(listed(kind).is_some(), "{kind}");
        }
    }

    #[test]
    fn an_unlisted_type_takes_its_base_types_density_then_plas() {
        assert_eq!(density(Some("PETG-XX")), 1.27);
        assert_eq!(density(Some("PC-ABS-FR")), 1.19);
        assert_eq!(density(Some("pla-cf-2")), 1.25);
        assert_eq!(density(Some("Mystery")), 1.24);
        assert_eq!(density(None), 1.24);
    }

    #[test]
    fn a_metre_of_pla_weighs_about_3_grams() {
        assert!((milligrams(1000.0, Some("PLA")) - 2982.5).abs() < 0.5);
    }
}
