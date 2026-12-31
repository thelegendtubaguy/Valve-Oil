//! A `.3mf` with several plates, as a slicer sends for all of them. Its metadata is the first plate's, and `vo_plates` has
//! what each one prints (`installer/runtime/moonraker_used_extruders.py`).

use serde_json::Value;

/// The file's metadata as plate `index` alone would have it: its own numbers, and its picture, which the QIDI agent
/// writes beside the first plate's. None for a file without that plate, or with only one.
pub fn metadata_of(metadata: &Value, index: u64) -> Option<Value> {
    let plate = metadata["vo_plates"]
        .as_array()?
        .iter()
        .find(|plate| plate["index"].as_u64() == Some(index))?;
    let mut own = metadata.clone();
    let fields = own.as_object_mut()?;
    fields.remove("vo_plates");
    fields.extend(
        plate
            .as_object()?
            .iter()
            .map(|(key, value)| (key.clone(), value.clone())),
    );
    let pictures = fields.get_mut("thumbnails").and_then(Value::as_array_mut);
    for picture in pictures.into_iter().flatten() {
        let folder = picture["relative_path"]
            .as_str()
            .and_then(|path| path.rsplit_once('/'))
            .map(|(folder, _)| folder.to_string());
        if let Some(folder) = folder {
            picture["relative_path"] = format!("{folder}/plate_{index}.png").into();
        }
    }
    Some(own)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_plate_has_its_own_numbers_and_picture() {
        let file = json!({"estimated_time": 9, "slicer": "OrcaSlicer",
            "thumbnails": [{"width": 512, "relative_path": ".thumbs/a.gcode/plate_1.png"}],
            "vo_plates": [{"index": 1, "estimated_time": 9}, {"index": 3, "estimated_time": 4}]});
        assert_eq!(
            metadata_of(&file, 3),
            Some(json!({"index": 3, "estimated_time": 4, "slicer": "OrcaSlicer",
                "thumbnails": [{"width": 512, "relative_path": ".thumbs/a.gcode/plate_3.png"}]}))
        );
        assert_eq!(metadata_of(&file, 2), None);
        assert_eq!(metadata_of(&json!({"estimated_time": 9}), 1), None);
    }
}
