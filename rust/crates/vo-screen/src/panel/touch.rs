//! The touchscreen: the Goodix panel's evdev device, read on its own thread, turned into finger down, move, and up
//! on the upright screen. QIDI's panels report touches in the framebuffer's coordinates, so a turned panel's touches
//! turn with its picture (`installer/runtime/touch_ui.py`).
//!
//! [`Gestures`] makes taps, holds, and drags of them.

use crate::gfx::geom::Scale;
use std::fs::File;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::mpsc::Sender;
use std::time::Instant;
use vo_common::{device, paths};

const EV_SYN: u16 = 0;
const EV_KEY: u16 = 1;
const EV_ABS: u16 = 3;
const SYN_REPORT: u16 = 0;
const BTN_TOUCH: u16 = 0x14a;
const ABS_X: u16 = 0x00;
const ABS_Y: u16 = 0x01;
const ABS_MT_SLOT: u16 = 0x2f;
const ABS_MT_POSITION_X: u16 = 0x35;
const ABS_MT_POSITION_Y: u16 = 0x36;
const ABS_MT_TRACKING_ID: u16 = 0x39;
/// `struct input_event` on a 64-bit kernel: a timeval, type, code, value.
const EVENT_SIZE: usize = 24;

/// A finger on the upright screen.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Touch {
    Down(f32, f32),
    Move(f32, f32),
    Up(f32, f32),
}

/// The touchscreen's raw ranges, the framebuffer they cover, and how the logical screen sits on it.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Axes {
    pub x: (i32, i32),
    pub y: (i32, i32),
    pub fb_width: usize,
    pub fb_height: usize,
    pub scale: Scale,
}

impl Axes {
    /// From the ranges the device advertises (see [`device::touch_range`]).
    pub fn new(x: (i32, i32), y: (i32, i32), fb_width: usize, fb_height: usize, scale: Scale) -> Axes {
        let range = |(lo, hi): (i32, i32), size: usize| {
            let (lo, hi) = device::touch_range(lo.into(), hi.into(), size as i64);
            (lo as i32, hi as i32)
        };
        Axes { x: range(x, fb_width), y: range(y, fb_height), fb_width, fb_height, scale }
    }

    /// A raw position on the logical upright screen; a touch in the margins around a scaled screen is on its nearest
    /// edge pixel.
    pub fn upright(&self, raw_x: i32, raw_y: i32) -> (f32, f32) {
        let identity = self.scale == Scale::of_800x480();
        let scale = |v: i32, (lo, hi): (i32, i32), size: usize| {
            let p = (v - lo) as f32 * (size as f32 - 1.0) / (hi - lo).max(1) as f32;
            if identity {
                p.round().clamp(0.0, size as f32 - 1.0)
            } else {
                p
            }
        };
        let fx = scale(raw_x, self.x, self.fb_width);
        let fy = scale(raw_y, self.y, self.fb_height);
        let (x, y) = if self.fb_height > self.fb_width {
            // Upright (x, y) shows at framebuffer (y, height - 1 - x).
            (self.fb_height as f32 - 1.0 - fy, fx)
        } else {
            (fx, fy)
        };
        if identity {
            return (x, y);
        }
        // From the touched pixel's centre.
        let Scale { s, ox, oy } = self.scale;
        (((x + 0.5 - ox as f32) / s).clamp(0.0, 799.0), ((y + 0.5 - oy as f32) / s).clamp(0.0, 479.0))
    }
}

/// Turns evdev events into finger down, move, and up, following the first finger only.
pub struct Decoder {
    axes: Axes,
    slot: i32,
    raw: (Option<i32>, Option<i32>),
    down: bool,
    pending: Option<bool>,
    moved: bool,
}

impl Decoder {
    pub fn new(axes: Axes) -> Decoder {
        Decoder { axes, slot: 0, raw: (None, None), down: false, pending: None, moved: false }
    }

    /// One event; a touch when it ends a report that changes something.
    pub fn feed(&mut self, kind: u16, code: u16, value: i32) -> Option<Touch> {
        match (kind, code) {
            (EV_ABS, ABS_MT_SLOT) => self.slot = value,
            (EV_ABS, ABS_X) | (EV_ABS, ABS_MT_POSITION_X) if code == ABS_X || self.slot == 0 => {
                self.raw.0 = Some(value);
                self.moved = true;
            }
            (EV_ABS, ABS_Y) | (EV_ABS, ABS_MT_POSITION_Y) if code == ABS_Y || self.slot == 0 => {
                self.raw.1 = Some(value);
                self.moved = true;
            }
            (EV_ABS, ABS_MT_TRACKING_ID) if self.slot == 0 => self.pending = Some(value != -1),
            (EV_KEY, BTN_TOUCH) => self.pending = Some(value != 0),
            (EV_SYN, SYN_REPORT) => {
                let change = self.pending.take();
                let moved = std::mem::take(&mut self.moved);
                let (Some(rx), Some(ry)) = self.raw else { return None };
                let (x, y) = self.axes.upright(rx, ry);
                return match change {
                    Some(true) if !self.down => {
                        self.down = true;
                        Some(Touch::Down(x, y))
                    }
                    Some(false) if self.down => {
                        self.down = false;
                        Some(Touch::Up(x, y))
                    }
                    _ if self.down && moved => Some(Touch::Move(x, y)),
                    _ => None,
                };
            }
            _ => {}
        }
        None
    }
}

/// The Goodix touchscreen's event device, else the first device with multitouch positions.
pub fn find(root: &Path) -> Option<PathBuf> {
    let mut nodes: Vec<(u32, PathBuf)> = std::fs::read_dir(root)
        .ok()?
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            name.strip_prefix("event").and_then(|n| n.parse().ok()).map(|n| (n, e.path()))
        })
        .collect();
    nodes.sort();
    let device = |node: &Path| paths::host("/dev/input").join(node.file_name().unwrap_or_default());
    for (_, node) in &nodes {
        if std::fs::read_to_string(node.join("device/name")).is_ok_and(|n| n.to_lowercase().contains("goodix")) {
            return Some(device(node));
        }
    }
    for (_, node) in &nodes {
        let abs = std::fs::read_to_string(node.join("device/capabilities/abs")).unwrap_or_default();
        let bits = abs.split_whitespace().last().and_then(|w| u64::from_str_radix(w, 16).ok()).unwrap_or(0);
        if bits & (1 << ABS_MT_POSITION_X) != 0 && bits & (1 << ABS_MT_POSITION_Y) != 0 {
            return Some(device(node));
        }
    }
    None
}

/// An axis's (minimum, maximum) through EVIOCGABS on the device opened from `path`.
fn axis_range(file: &File, path: &Path, code: u16) -> std::io::Result<(i32, i32)> {
    // EVIOCGABS fills one struct input_absinfo, six ints.
    let mut info = [0i32; 6];
    device::ioctl(file, path, 0x8018_4540u64 + code as u64, bytemuck::cast_slice_mut(&mut info))?;
    Ok((info[1], info[2]))
}

/// Opens the touchscreen and reads it on a thread, sending each touch on the logical screen `scale` places on the
/// framebuffer through `send` wrapped by `wrap`. Err when it can't be opened (the VO screen then shows but takes no
/// touches).
pub fn start<E: Send + 'static>(
    path: &Path,
    fb_width: usize,
    fb_height: usize,
    scale: Scale,
    send: Sender<E>,
    wrap: fn(Touch, Instant) -> E,
) -> Result<(), String> {
    let mut file = File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let x = axis_range(&file, path, ABS_MT_POSITION_X).map_err(|e| format!("{}: {e}", path.display()))?;
    let y = axis_range(&file, path, ABS_MT_POSITION_Y).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut decoder = Decoder::new(Axes::new(x, y, fb_width, fb_height, scale));
    std::thread::Builder::new()
        .name("touch".into())
        .stack_size(64 * 1024)
        .spawn(move || {
            let mut buf = [0u8; EVENT_SIZE * 64];
            loop {
                let n = match file.read(&mut buf) {
                    Ok(0) | Err(_) => return,
                    Ok(n) => n,
                };
                let at = Instant::now();
                for ev in buf[..n - n % EVENT_SIZE].chunks_exact(EVENT_SIZE) {
                    let kind = u16::from_le_bytes([ev[16], ev[17]]);
                    let code = u16::from_le_bytes([ev[18], ev[19]]);
                    let value = i32::from_le_bytes([ev[20], ev[21], ev[22], ev[23]]);
                    if let Some(touch) = decoder.feed(kind, code, value) {
                        if send.send(wrap(touch, at)).is_err() {
                            return;
                        }
                    }
                }
            }
        })
        .map_err(|e| e.to_string())?;
    Ok(())
}

/// What a finger did, for the app.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Gesture {
    /// A finger went down here: show what it's on pressed.
    Press(f32, f32),
    /// Lifted where it went down, before the hold time: act on it.
    Tap(f32, f32),
    /// Held still for the hold time (for hold-to-confirm controls).
    Hold(f32, f32),
    /// Moved more than a tap allows, from where it went down: for sliders.
    Drag { from: (f32, f32), to: (f32, f32) },
    /// Lifted after a hold or drag, or slid off: nothing to act on.
    Release,
}

/// Turns finger down, move, and up into gestures. Pure: the app feeds it touches and the time.
pub struct Gestures {
    start: Option<((f32, f32), Instant)>,
    dragging: bool,
    held: bool,
    /// How far a finger may slide and still tap, in pixels.
    pub slop: f32,
    /// How long a still finger takes to hold.
    pub hold: std::time::Duration,
}

impl Default for Gestures {
    fn default() -> Self {
        Gestures { start: None, dragging: false, held: false, slop: 12.0, hold: std::time::Duration::from_millis(600) }
    }
}

impl Gestures {
    pub fn touch(&mut self, t: Touch, at: Instant) -> Option<Gesture> {
        match t {
            Touch::Down(x, y) => {
                self.start = Some(((x, y), at));
                self.dragging = false;
                self.held = false;
                Some(Gesture::Press(x, y))
            }
            Touch::Move(x, y) => {
                let ((sx, sy), _) = self.start?;
                if self.dragging || (x - sx).hypot(y - sy) > self.slop {
                    self.dragging = true;
                    return Some(Gesture::Drag { from: (sx, sy), to: (x, y) });
                }
                None
            }
            Touch::Up(_, _) => {
                let ((sx, sy), _) = self.start.take()?;
                if self.dragging || self.held {
                    Some(Gesture::Release)
                } else {
                    Some(Gesture::Tap(sx, sy))
                }
            }
        }
    }

    /// When a finger that's down will have held still long enough, if it's still down and hasn't moved.
    pub fn hold_due(&self) -> Option<Instant> {
        match self.start {
            Some((_, at)) if !self.dragging && !self.held => Some(at + self.hold),
            _ => None,
        }
    }

    /// Called at or after [`Gestures::hold_due`].
    pub fn poll(&mut self, now: Instant) -> Option<Gesture> {
        let due = self.hold_due()?;
        if now < due {
            return None;
        }
        self.held = true;
        self.start.map(|((x, y), _)| Gesture::Hold(x, y))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    const PLUS5: Axes = Axes { x: (0, 479), y: (0, 799), fb_width: 480, fb_height: 800, scale: Scale::of_800x480() };
    const MAX4: Axes = Axes { x: (0, 799), y: (0, 479), fb_width: 800, fb_height: 480, scale: Scale::of_800x480() };

    /// The Q2: a GT911 advertising 800x480 that reports its 480x272 landscape panel.
    fn q2() -> Axes {
        Axes::new((0, 799), (0, 479), 480, 272, Scale::of_480x272())
    }

    #[test]
    fn advertised_ranges_of_the_larger_screen_are_the_panels() {
        assert_eq!((q2().x, q2().y), ((0, 479), (0, 271)));
        assert_eq!(Axes::new((0, 799), (0, 479), 800, 480, Scale::of_800x480()), MAX4);
        assert_eq!(Axes::new((0, 479), (0, 799), 480, 800, Scale::of_800x480()), PLUS5);
    }

    #[test]
    fn a_smaller_panel_touches_the_logical_screen() {
        let q2 = q2();
        let near = |(x, y): (f32, f32), (ex, ey): (f32, f32)| (x - ex).abs() <= 1.0 && (y - ey).abs() <= 1.0;
        assert!(near(q2.upright(240, 136), (400.0, 240.0)), "{:?}", q2.upright(240, 136));
        // The picture's corners: device pixels 15 to 464 across and 1 to 270 down.
        assert!(near(q2.upright(15, 1), (0.0, 0.0)), "{:?}", q2.upright(15, 1));
        assert!(near(q2.upright(464, 270), (799.0, 479.0)), "{:?}", q2.upright(464, 270));
        assert!(near(q2.upright(464, 1), (799.0, 0.0)) && near(q2.upright(15, 270), (0.0, 479.0)));
        // The margins act on the nearest edge pixel.
        assert_eq!(q2.upright(0, 0), (0.0, 0.0));
        assert_eq!(q2.upright(479, 271), (799.0, 479.0));
        assert_eq!(q2.upright(7, 136).0, 0.0);
        assert_eq!(q2.upright(472, 136).0, 799.0);
        // A touch is read at its pixel's centre: device pixel 15 is CSS px 0 to 1.78, read as 0.89.
        assert_eq!(q2.upright(15, 1), (0.5 / 0.5625, 0.5 / 0.5625));
        // A CSS px point touched on the device pixel it falls in reads back within a CSS px.
        let scale = Scale::of_480x272();
        for lx in (0..800).step_by(7) {
            for ly in (0..480).step_by(7) {
                let (lx, ly) = (lx as f32, ly as f32);
                let raw = (scale.x(lx).floor() as i32, scale.y(ly).floor() as i32);
                assert!(near(q2.upright(raw.0, raw.1), (lx, ly)), "{lx},{ly}: {:?}", q2.upright(raw.0, raw.1));
            }
        }
    }

    /// A 272x480 portrait framebuffer showing the upright 480x272 screen, turned as the Plus 5's is.
    #[test]
    fn a_smaller_turned_panel_touches_the_logical_screen() {
        let turned = Axes::new((0, 271), (0, 479), 272, 480, Scale::of_480x272());
        // Upright (x, y) is framebuffer (y, 479 - x).
        let at = |x: i32, y: i32| turned.upright(y, 479 - x);
        let read = |px: f32, offset: f32| (px + 0.5 - offset) / 0.5625;
        assert_eq!(at(240, 136), (read(240.0, 15.0), read(136.0, 1.0)));
        // The picture's corners.
        assert_eq!(at(15, 1), (read(15.0, 15.0), read(1.0, 1.0)));
        assert_eq!(at(464, 270), (799.0, 479.0));
        assert_eq!(at(464, 1), (799.0, read(1.0, 1.0)));
        assert_eq!(at(15, 270), (read(15.0, 15.0), 479.0));
        // The margins act on the nearest edge pixel.
        assert_eq!(at(0, 0), (0.0, 0.0));
        assert_eq!(at(479, 271), (799.0, 479.0));
        assert_eq!(at(7, 136).0, 0.0);
        assert_eq!(at(472, 136).0, 799.0);
    }

    #[test]
    fn maps_turned_panels() {
        // The framebuffer's bottom-left is the upright top-left.
        assert_eq!(PLUS5.upright(0, 799), (0.0, 0.0));
        assert_eq!(PLUS5.upright(479, 0), (799.0, 479.0));
        assert_eq!(MAX4.upright(100, 200), (100.0, 200.0));
        let scaled = Axes { x: (0, 4095), y: (0, 4095), ..MAX4 };
        assert_eq!(scaled.upright(4095, 0), (799.0, 0.0));
    }

    fn report(d: &mut Decoder, events: &[(u16, u16, i32)]) -> Option<Touch> {
        let mut last = None;
        for &(k, c, v) in events {
            if let Some(t) = d.feed(k, c, v) {
                last = Some(t);
            }
        }
        last
    }

    #[test]
    fn decodes_goodix_reports() {
        let mut d = Decoder::new(MAX4);
        let down = [
            (EV_ABS, ABS_MT_TRACKING_ID, 5),
            (EV_ABS, ABS_MT_POSITION_X, 100),
            (EV_ABS, ABS_MT_POSITION_Y, 50),
            (EV_KEY, BTN_TOUCH, 1),
            (EV_SYN, SYN_REPORT, 0),
        ];
        assert_eq!(report(&mut d, &down), Some(Touch::Down(100.0, 50.0)));
        let moved = [(EV_ABS, ABS_MT_POSITION_X, 130), (EV_SYN, SYN_REPORT, 0)];
        assert_eq!(report(&mut d, &moved), Some(Touch::Move(130.0, 50.0)));
        let up = [(EV_ABS, ABS_MT_TRACKING_ID, -1), (EV_KEY, BTN_TOUCH, 0), (EV_SYN, SYN_REPORT, 0)];
        assert_eq!(report(&mut d, &up), Some(Touch::Up(130.0, 50.0)));
        // A second finger (slot 1) is ignored.
        let second = [(EV_ABS, ABS_MT_SLOT, 1), (EV_ABS, ABS_MT_POSITION_X, 700), (EV_SYN, SYN_REPORT, 0)];
        assert_eq!(report(&mut d, &second), None);
    }

    #[test]
    fn taps_holds_and_drags() {
        let t0 = Instant::now();
        let mut g = Gestures::default();
        assert_eq!(g.touch(Touch::Down(10.0, 10.0), t0), Some(Gesture::Press(10.0, 10.0)));
        assert_eq!(g.touch(Touch::Move(15.0, 12.0), t0), None, "within the slop");
        assert_eq!(g.touch(Touch::Up(15.0, 12.0), t0 + Duration::from_millis(100)), Some(Gesture::Tap(10.0, 10.0)));

        g.touch(Touch::Down(10.0, 10.0), t0);
        assert_eq!(g.poll(t0 + Duration::from_millis(100)), None);
        assert_eq!(g.poll(t0 + Duration::from_millis(700)), Some(Gesture::Hold(10.0, 10.0)));
        assert_eq!(g.poll(t0 + Duration::from_millis(900)), None, "a hold fires once");
        assert_eq!(g.touch(Touch::Up(10.0, 10.0), t0 + Duration::from_millis(1000)), Some(Gesture::Release));

        g.touch(Touch::Down(10.0, 10.0), t0);
        assert_eq!(g.touch(Touch::Move(40.0, 10.0), t0), Some(Gesture::Drag { from: (10.0, 10.0), to: (40.0, 10.0) }));
        assert_eq!(g.hold_due(), None, "a drag never holds");
        assert_eq!(g.touch(Touch::Up(40.0, 10.0), t0), Some(Gesture::Release));
    }
}
