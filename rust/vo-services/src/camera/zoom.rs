//! How far the camera is zoomed in, and on what.

use std::io;
use std::path::Path;

use serde_json::{json, Map, Value};
use vo_common::{files, jobs};

use super::crop::Area;

pub const MOST: f64 = 4.0;
/// Block edges on every camera's JPEG, so the picture keeps one size wherever it looks.
const GRID: usize = 16;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Zoom {
    /// 1 for the whole picture.
    pub factor: f64,
    /// The middle of what is shown, from 0 at the left or top to 1.
    pub x: f64,
    pub y: f64,
}

pub const OFF: Zoom = Zoom {
    factor: 1.0,
    x: 0.5,
    y: 0.5,
};

impl Zoom {
    pub fn on(&self) -> bool {
        self.factor > 1.0
    }

    /// From a request or the saved file. The middle is kept where the picture still fills what is shown.
    pub fn from(body: &Map<String, Value>) -> Option<Zoom> {
        let number = |name: &str| body.get(name).and_then(Value::as_f64).filter(|value| value.is_finite());
        let factor = number("factor").filter(|factor| (1.0..=MOST).contains(factor))?;
        let half = 0.5 / factor;
        let middle = |name: &str| number(name).map(|value| value.clamp(half, 1.0 - half));
        Some(Zoom {
            factor,
            x: middle("x")?,
            y: middle("y")?,
        })
    }

    pub fn json(&self) -> Value {
        json!({"factor": self.factor, "x": self.x, "y": self.y})
    }

    /// What is shown of a picture of `width` by `height`.
    pub fn area(&self, width: usize, height: usize) -> Area {
        let cut = |size: usize, middle: f64| {
            let shown = ((size as f64 / self.factor) as usize / GRID * GRID).clamp(GRID.min(size), size);
            let start = (size as f64 * middle - shown as f64 / 2.0).max(0.0) as usize;
            (start.min(size - shown) / GRID * GRID, shown)
        };
        let ((x, width), (y, height)) = (cut(width, self.x), cut(height, self.y));
        Area { x, y, width, height }
    }
}

/// The saved zoom. nginx sends the camera's viewers here only while the file is there (remote_screen.NGINX_BLOCK), so
/// it is kept only while zoomed in.
pub fn read(path: &Path) -> Zoom {
    match jobs::read_json(path, 4096) {
        Some(Value::Object(saved)) => Zoom::from(&saved).unwrap_or(OFF),
        _ => OFF,
    }
}

pub fn write(path: &Path, zoom: Zoom) -> io::Result<()> {
    if zoom.on() {
        files::replace(path, zoom.json().to_string().as_bytes(), 0o644)
    } else {
        files::remove(path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_stays_inside_the_picture_and_keeps_one_size() {
        for (width, height) in [(1920, 1080), (1280, 720), (640, 480)] {
            for factor in [1.1, 1.5, 2.0, 3.3, 4.0] {
                let mut sizes = Vec::new();
                for middle in [0.0, 0.2, 0.5, 0.77, 1.0] {
                    let body = json!({"factor": factor, "x": middle, "y": 1.0 - middle});
                    let area = Zoom::from(body.as_object().unwrap()).unwrap().area(width, height);
                    assert!(
                        area.x + area.width <= width && area.y + area.height <= height,
                        "{area:?}"
                    );
                    assert!(
                        [area.x, area.y, area.width, area.height]
                            .iter()
                            .all(|side| side % GRID == 0),
                        "{area:?}"
                    );
                    sizes.push((area.width, area.height));
                }
                sizes.dedup();
                assert_eq!(sizes.len(), 1, "{width}x{height} at {factor}");
            }
        }
        for wrong in [
            json!({"factor": 0.5, "x": 0.5, "y": 0.5}),
            json!({"factor": 9, "x": 0.5, "y": 0.5}),
            json!({"factor": 2}),
        ] {
            assert_eq!(Zoom::from(wrong.as_object().unwrap()), None);
        }
    }
}
