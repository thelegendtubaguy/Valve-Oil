//! G-code thumbnails: read from the file system, decoded once, and kept at the size the screens draw them, with the
//! faded copy the print's picture fills up over.

use super::state::Thumb;
use crate::gfx::image::{image_id, Image};
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::time::Duration;

/// The size every screen draws a thumbnail at so far (Home's last print and the print card).
pub const SIZE: usize = 150;
/// The print card's picture on a shorter screen, where it has less than [`SIZE`] (the Q2's).
pub const SMALL: usize = 120;
/// Larger thumbnails are refused rather than decoded.
const MAX_SIDE: u32 = 1024;
const MAX_FILE: u64 = 4 * 1024 * 1024;

/// A decoded thumbnail ready for the drawing thread: the picture at [`SIZE`], its faded copy, and where the part
/// sits in it.
pub struct Decoded {
    pub image: Image,
    pub faded: Image,
    pub small: Image,
    pub small_faded: Image,
    pub part: (f32, f32),
}

/// A thumbnail's file, and when the G-code file it belongs to was written.
#[derive(Clone, Debug, PartialEq)]
pub struct Picture {
    pub path: PathBuf,
    pub modified: Option<f64>,
}

/// How often, and how many times, [`wait_written`] looks.
const WRITTEN_EVERY: Duration = Duration::from_millis(250);
const WRITTEN_LOOKS: u32 = 40;

/// Waits for the pictures of a `.3mf` just sent, up to 10 seconds. The QIDI agent writes them once Moonraker says the
/// file changed, as this screen reads its metadata, so until then the picture is missing or the replaced file's.
pub fn wait_written(file: &Path, picture: &Path) {
    let modified = |path: &Path| std::fs::metadata(path).and_then(|m| m.modified()).ok();
    if !file.to_string_lossy().to_ascii_lowercase().ends_with(".3mf") {
        return;
    }
    for _ in 0..WRITTEN_LOOKS {
        let Some(sent) = modified(file) else { return };
        if modified(picture).is_some_and(|written| written >= sent) {
            return;
        }
        std::thread::sleep(WRITTEN_EVERY);
    }
}

/// Reads and decodes a PNG thumbnail (or, for test fixtures, an SVG).
pub fn decode_file(path: &Path) -> Option<Decoded> {
    let meta = std::fs::metadata(path).ok()?;
    if meta.len() > MAX_FILE {
        return None;
    }
    let data = std::fs::read(path).ok()?;
    let id = image_id(&(path, meta.len(), meta.modified().ok()));
    let source = if path.extension().is_some_and(|e| e == "svg") {
        let pixmap = crate::gfx::svg::render(std::str::from_utf8(&data).ok()?, SIZE as u32, SIZE as u32)?;
        Image::from_pixmap(&pixmap, id)
    } else {
        Image::from_png_fit(&data, id, SIZE, SIZE, MAX_SIDE)?
    };
    Some(decode(source))
}

/// The picture at [`SIZE`] and [`SMALL`] and their faded copies (grayscale at 16%, as VO UI fades it), each laid over the inset color
/// the screens always show them on so drawing them is a copy, and the rows the part covers.
pub fn decode(source: Image) -> Decoded {
    let image = if source.width == SIZE && source.height == SIZE { source } else { source.resized(SIZE, SIZE) };
    let part =
        image.opaque_rows().map_or((0.0, 1.0), |(top, bottom)| (top as f32 / SIZE as f32, bottom as f32 / SIZE as f32));
    let inset = crate::gfx::color::Theme::dark(None).inset;
    let faded = image.grayscale(0.16).over(inset);
    let small = image.resized(SMALL, SMALL);
    let small_faded = small.grayscale(0.16).over(inset);
    Decoded { image: image.over(inset), faded, small: small.over(inset), small_faded, part }
}

impl From<Decoded> for Thumb {
    fn from(d: Decoded) -> Thumb {
        Thumb {
            image: Rc::new(d.image),
            faded: Rc::new(d.faded),
            small: Rc::new(d.small),
            small_faded: Rc::new(d.small_faded),
            part: d.part,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_the_part_in_a_transparent_thumbnail() {
        let mut rgba = vec![0u8; 300 * 300 * 4];
        for y in 60..240 {
            for x in 100..200 {
                rgba[(y * 300 + x) * 4..][..4].copy_from_slice(&[200, 200, 200, 255]);
            }
        }
        let d = decode(Image::new(1, 300, 300, rgba));
        assert_eq!((d.image.width, d.image.height), (SIZE, SIZE));
        assert!((d.part.0 - 0.2).abs() < 0.01 && (d.part.1 - 0.8).abs() < 0.01, "{:?}", d.part);
        // The faded copy is gray at 16% over the inset color, and both are opaque.
        let i = (75 * SIZE + 75) * 4;
        assert_eq!(&d.faded.bgra()[i..i + 4], &[72, 63, 56, 255], "#383f48 as B G R A");
        assert!(d.image.opaque && d.faded.opaque);
    }
}
