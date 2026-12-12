//! Drawing steps: a frame is the list of these, in paint order. Each knows the pixels it can touch and, for flat
//! boxes, the area it paints in one color, which is what lets a change be redrawn without redrawing its card.

use crate::gfx::canvas::{rrect_path, Canvas};
use crate::gfx::color::Color;
use crate::gfx::geom::{IRect, Rect, Scale};
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::{Fonts, TextStyle};
use std::hash::{Hash, Hasher};
use std::rc::Rc;

/// The size, in device pixels, that smaller text on a scaled panel is raised to where its width allows.
const MIN_TEXT: f32 = 8.0;
/// The tightest tracking, in em, that raised text gets to keep its width: tighter, Montserrat's bold
/// capitals start to touch.
const MIN_TRACKING: f32 = -0.04;

/// A band around or inside a box: CSS `box-shadow: 0 0 0 <width>` (outset) or `inset 0 0 0 <width>` and `border`
/// (inside).
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Ring {
    pub color: Color,
    pub width: f32,
    pub outset: bool,
}

impl Ring {
    pub fn outset(color: Color, width: f32) -> Ring {
        Ring { color, width, outset: true }
    }

    pub fn inset(color: Color, width: f32) -> Ring {
        Ring { color, width, outset: false }
    }
}

/// One drawing step.
#[derive(Clone, PartialEq, Debug)]
pub enum Step {
    /// A box with rounded corners, filled, with an optional ring.
    Box { r: Rect, radius: f32, fill: Color, ring: Option<Ring> },
    /// One line of text from `x` on `baseline`.
    Text { x: f32, baseline: f32, text: String, style: TextStyle, color: Color },
    /// A lucide icon `size` square at (x, y).
    Icon { icon: Icon, x: f32, y: f32, size: f32, color: Color },
    /// A picture with its top-left at (x, y), shown inside `clip` with rounded corners, at an opacity.
    Image { image: Rc<Image>, x: i32, y: i32, clip: Rect, radii: [f32; 4], opacity: f32 },
    /// A line through points, `width` wide, solid or dashed (on, off).
    Polyline { points: Rc<[(f32, f32)]>, color: Color, width: f32, dash: Option<(f32, f32)> },
    /// A circle, filled and/or stroked (color, width, dash).
    Circle { cx: f32, cy: f32, r: f32, fill: Option<Color>, stroke: Option<(Color, f32, Option<(f32, f32)>)> },
    /// A filament spool as VO UI's `SpoolGlyph` draws it.
    Spool(SpoolLook),
    /// A closed shape through points, filled and/or outlined (color, width, dash), as an SVG `<polygon>`.
    Polygon { points: Rc<[(f32, f32)]>, fill: Option<Color>, stroke: Option<(Color, f32, Option<(f32, f32)>)> },
    /// The Spools screensaver's spool face-on without its turning hub holes, kept as a picture.
    ShelfSpool(ShelfSpool),
}

/// What the Spools screensaver's spool shows besides its hub holes: its flange, the filament wound on it with its
/// rings, the hub's disc, and the accent ring when it feeds the toolhead. Centred on a whole pixel, over the
/// screensaver's opaque background, so the picture of it holds wherever the screensaver drifts it.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct ShelfSpool {
    pub cx: i32,
    pub cy: i32,
    pub r: f32,
    /// The filament's color when the slot holds filament with a known color.
    pub color: Option<Color>,
    pub present: bool,
    pub loaded: bool,
    pub accent: Color,
    pub ink_3: Color,
    pub background: Color,
}

impl ShelfSpool {
    /// How far its drawing reaches from its centre, anti-aliasing included: the accent ring's edge when it feeds the
    /// toolhead, else the flange's.
    fn reach(&self) -> i32 {
        let edge = if self.loaded { self.r + 4.0 + 2.5 / 2.0 } else { self.r + 1.5 / 2.0 };
        (edge + 1.0).ceil() as i32
    }

    fn bounds(&self) -> IRect {
        let k = self.reach();
        IRect::new(self.cx - k, self.cy - k, 2 * k, 2 * k)
    }

    /// A hash of what it looks like, wherever it is.
    fn look_key(&self) -> u64 {
        let mut h = crate::gfx::hash::FxHasher::default();
        "shelf-spool".hash(&mut h);
        hash_f32(self.r, &mut h);
        (self.color, self.present, self.loaded, self.accent, self.ink_3, self.background).hash(&mut h);
        h.finish()
    }
}

/// What a spool glyph shows: VO UI's `SpoolGlyph` without its label.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct SpoolLook {
    pub cx: f32,
    pub cy: f32,
    pub r: f32,
    /// The filament's color when the slot holds filament with a known color.
    pub color: Option<Color>,
    /// Filament is at the slot (drawn as a solid ring when there is no color, dashed when there is none).
    pub present: bool,
    /// The slot feeding the toolhead: a dashed accent ring around it.
    pub loaded: bool,
    pub surface: Color,
    pub ink_3: Color,
    pub line_strong: Color,
    pub accent: Color,
    /// Device pixels to a CSS px, for the glyph's fixed insets, strokes and dashes.
    pub scale: f32,
}

fn hash_f32<H: Hasher>(v: f32, h: &mut H) {
    (v + 0.0).to_bits().hash(h);
}

fn hash_color<H: Hasher>(c: &Color, h: &mut H) {
    c.hash(h);
}

impl Step {
    fn hash_into<H: Hasher>(&self, h: &mut H) {
        std::mem::discriminant(self).hash(h);
        match self {
            Step::Box { r, radius, fill, ring } => {
                [r.x, r.y, r.w, r.h, *radius].iter().for_each(|v| hash_f32(*v, h));
                hash_color(fill, h);
                if let Some(ring) = ring {
                    hash_color(&ring.color, h);
                    hash_f32(ring.width, h);
                    ring.outset.hash(h);
                }
            }
            Step::Text { x, baseline, text, style, color } => {
                [*x, *baseline].iter().for_each(|v| hash_f32(*v, h));
                text.hash(h);
                style.key().hash(h);
                hash_color(color, h);
            }
            Step::Icon { icon, x, y, size, color } => {
                icon.hash(h);
                [*x, *y, *size].iter().for_each(|v| hash_f32(*v, h));
                hash_color(color, h);
            }
            Step::Image { image, x, y, clip, radii, opacity } => {
                (image.id, image.width, image.height, x, y).hash(h);
                [clip.x, clip.y, clip.w, clip.h, radii[0], radii[1], radii[2], radii[3], *opacity]
                    .iter()
                    .for_each(|v| hash_f32(*v, h));
            }
            Step::Polyline { points, color, width, dash } => {
                for (x, y) in points.iter() {
                    hash_f32(*x, h);
                    hash_f32(*y, h);
                }
                hash_color(color, h);
                hash_f32(*width, h);
                if let Some((a, b)) = dash {
                    hash_f32(*a, h);
                    hash_f32(*b, h);
                }
            }
            Step::Circle { cx, cy, r, fill, stroke } => {
                [*cx, *cy, *r].iter().for_each(|v| hash_f32(*v, h));
                fill.hash(h);
                if let Some((c, w, dash)) = stroke {
                    hash_color(c, h);
                    hash_f32(*w, h);
                    if let Some((a, b)) = dash {
                        hash_f32(*a, h);
                        hash_f32(*b, h);
                    }
                }
            }
            Step::Spool(s) => {
                [s.cx, s.cy, s.r].iter().for_each(|v| hash_f32(*v, h));
                (s.color, s.present, s.loaded, s.surface, s.ink_3, s.line_strong, s.accent).hash(h);
                hash_f32(s.scale, h);
            }
            Step::Polygon { points, fill, stroke } => {
                for (x, y) in points.iter() {
                    hash_f32(*x, h);
                    hash_f32(*y, h);
                }
                fill.hash(h);
                if let Some((c, w, dash)) = stroke {
                    hash_color(c, h);
                    hash_f32(*w, h);
                    if let Some((a, b)) = dash {
                        hash_f32(*a, h);
                        hash_f32(*b, h);
                    }
                }
            }
            Step::ShelfSpool(s) => {
                (s.cx, s.cy).hash(h);
                s.look_key().hash(h);
            }
        }
    }

    /// A hash of everything that decides this step's pixels.
    pub fn key(&self) -> u64 {
        let mut h = crate::gfx::hash::FxHasher::default();
        self.hash_into(&mut h);
        h.finish()
    }

    /// The pixels this step can change, anti-aliasing included.
    pub fn bounds(&self, fonts: &Fonts) -> IRect {
        match self {
            Step::Box { r, ring, .. } => {
                let out = ring.filter(|ring| ring.outset).map_or(0.0, |ring| ring.width);
                r.inset(-out).outer().grow(1)
            }
            Step::Text { x, baseline, text, style, .. } => {
                text_bounds(*x, *baseline, fonts.measure(text, style), fonts.ink(text, style), style)
            }
            Step::Icon { x, y, size, .. } => Rect::new(x.round(), y.round(), size.round(), size.round()).outer(),
            Step::Image { clip, .. } => clip.outer().grow(1),
            Step::Polyline { points, width, .. } => {
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for (x, y) in points.iter() {
                    x0 = x0.min(*x);
                    y0 = y0.min(*y);
                    x1 = x1.max(*x);
                    y1 = y1.max(*y);
                }
                if points.is_empty() {
                    return IRect::default();
                }
                Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-width).outer().grow(1)
            }
            Step::Circle { cx, cy, r, stroke, .. } => {
                let w = stroke.map_or(0.0, |(_, w, _)| w);
                Rect::new(cx - r, cy - r, 2.0 * r, 2.0 * r).inset(-w).outer().grow(1)
            }
            Step::Spool(s) => {
                Rect::new(s.cx - s.r, s.cy - s.r, 2.0 * s.r, 2.0 * s.r).inset(-2.5 * s.scale).outer().grow(1)
            }
            Step::Polygon { points, stroke, .. } => {
                if points.is_empty() {
                    return IRect::default();
                }
                let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
                for (x, y) in points.iter() {
                    x0 = x0.min(*x);
                    y0 = y0.min(*y);
                    x1 = x1.max(*x);
                    y1 = y1.max(*y);
                }
                let w = stroke.map_or(0.0, |(_, w, _)| w);
                Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-w).outer().grow(1)
            }
            Step::ShelfSpool(s) => s.bounds(),
        }
    }

    /// Whether this step paints all of `area` in one flat color: a box's inside, clear of its ring and of its rounded
    /// corners by a pixel. Drawing the step cut to such an area gives exactly the pixels drawing it whole gives there.
    pub fn flat_covers(&self, area: &IRect) -> bool {
        let Step::Box { r, radius, fill, ring } = self else { return false };
        if fill.a == 0 || area.is_empty() {
            return false;
        }
        let inside = ring.filter(|ring| !ring.outset).map_or(0.0, |ring| ring.width);
        let inner = r.inset(inside);
        if !inner.inner().contains_rect(area) {
            return false;
        }
        // In a corner's square, the area's corner nearest the box's must be inside the arc, with a pixel to spare.
        let round = (radius - inside).max(0.0);
        if round <= 0.0 {
            return true;
        }
        let (left, top, right, bottom) = (area.x as f32, area.y as f32, area.right() as f32, area.bottom() as f32);
        // (arc centre, the area's corner, and which way is out from the centre), for each corner.
        let corners = [
            (inner.x + round, inner.y + round, left, top, -1.0, -1.0),
            (inner.right() - round, inner.y + round, right, top, 1.0, -1.0),
            (inner.right() - round, inner.bottom() - round, right, bottom, 1.0, 1.0),
            (inner.x + round, inner.bottom() - round, left, bottom, -1.0, 1.0),
        ];
        corners.iter().all(|&(cx, cy, x, y, sx, sy)| {
            let (dx, dy) = (x - cx, y - cy);
            let in_square = dx * sx > 0.0 && dy * sy > 0.0;
            !in_square || (dx * dx + dy * dy).sqrt() <= round - 1.0
        })
    }

    /// Whether this step paints all of `area` in one opaque color, hiding whatever is under it there.
    pub fn opaque_over(&self, area: &IRect) -> bool {
        matches!(self, Step::Box { fill, .. } if fill.is_opaque()) && self.flat_covers(area)
    }

    /// This step on a panel at `scale`, in device pixels. Boxes and picture clips snap as [`Scale::snap`] does;
    /// rings, lines and strokes keep at least a pixel; icons and pictures sit on whole pixels. Small text is raised
    /// toward [`MIN_TEXT`] px and keeps the width it was laid out at by tightening its tracking, no further than
    /// [`MIN_TRACKING`], and past that by being raised less. `picture` gives a picture resized to a width and height.
    pub fn scaled(
        &self,
        scale: &Scale,
        fonts: &Fonts,
        picture: &mut dyn FnMut(&Rc<Image>, usize, usize) -> Rc<Image>,
    ) -> Step {
        if *scale == Scale::of_800x480() {
            return self.clone();
        }
        let point = |&(x, y): &(f32, f32)| (scale.x(x), scale.y(y));
        let stroke = |w: f32| scale.len(w).max(1.0);
        let dash = |d: Option<(f32, f32)>| d.map(|(on, off)| (scale.len(on), scale.len(off)));
        let outline = |o: Option<(Color, f32, Option<(f32, f32)>)>| o.map(|(c, w, d)| (c, stroke(w), dash(d)));
        match self {
            Step::Box { r, radius, fill, ring } => Step::Box {
                r: scale.snap(*r),
                radius: scale.len(*radius),
                fill: *fill,
                ring: ring.map(|Ring { color, width, outset }| Ring {
                    color,
                    width: scale.len(width).round().max(1.0),
                    outset,
                }),
            },
            Step::Text { x, baseline, text, style, color } => {
                let TextStyle { size, weight, mut tracking } = *style;
                let mut size = scale.len(size);
                if size < MIN_TEXT {
                    // Raised text keeps the width the layout planned. Its width is bare + glyphs * tracking * size, with
                    // bare in proportion to size, so at 8 px it is always wider than planned: tracking is tightened
                    // first, then the size lowered at the tightest. Empty text gives NaN here and stays as scaled.
                    let planned = scale.len(fonts.measure(text, style));
                    let width = |size, tracking| fonts.measure(text, &TextStyle { size, weight, tracking });
                    let tightest = MIN_TRACKING.min(tracking);
                    let fit = (planned - width(MIN_TEXT, 0.0)) / (fonts.glyphs(text, style) as f32 * MIN_TEXT);
                    // Whole thousandths of an em and 1/64 px, as the shaping cache keys tracking and size.
                    let fit = (fit * 1000.0).floor() / 1000.0;
                    let shrunk = (MIN_TEXT * planned / width(MIN_TEXT, tightest) * 64.0).floor() / 64.0;
                    if fit >= tightest {
                        (size, tracking) = (MIN_TEXT, fit);
                    } else if shrunk > size {
                        (size, tracking) = (shrunk, tightest);
                    }
                }
                Step::Text {
                    x: scale.x(*x),
                    baseline: scale.y(*baseline),
                    text: text.clone(),
                    style: TextStyle { size, weight, tracking },
                    color: *color,
                }
            }
            Step::Icon { icon, x, y, size, color } => Step::Icon {
                icon: *icon,
                x: scale.x(*x).round(),
                y: scale.y(*y).round(),
                size: scale.len(*size).round().max(1.0),
                color: *color,
            },
            Step::Image { image, x, y, clip, radii, opacity } => {
                let at = Rect::new(*x as f32, *y as f32, image.width as f32, image.height as f32);
                // A pixel more than the scaled size covers the picture wherever it starts within a pixel, so a picture
                // that moves keeps one size.
                let (w, h) = (scale.len(at.w).ceil() as usize + 1, scale.len(at.h).ceil() as usize + 1);
                let (px, py) = (scale.x(at.x).floor(), scale.y(at.y).floor());
                let image = if (w, h) == (image.width, image.height) { image.clone() } else { picture(image, w, h) };
                let clip = scale.snap(*clip);
                let p = Rect::new(px, py, w as f32, h as f32);
                let (left, top) = (clip.x.max(p.x), clip.y.max(p.y));
                let (right, bottom) = (clip.right().min(p.right()), clip.bottom().min(p.bottom()));
                Step::Image {
                    image,
                    x: px as i32,
                    y: py as i32,
                    clip: Rect::new(left, top, (right - left).max(0.0), (bottom - top).max(0.0)),
                    radii: radii.map(|r| scale.len(r)),
                    opacity: *opacity,
                }
            }
            Step::Polyline { points, color, width, dash: d } => Step::Polyline {
                points: points.iter().map(point).collect(),
                color: *color,
                width: stroke(*width),
                dash: dash(*d),
            },
            Step::Circle { cx, cy, r, fill, stroke: o } => {
                Step::Circle { cx: scale.x(*cx), cy: scale.y(*cy), r: scale.len(*r), fill: *fill, stroke: outline(*o) }
            }
            Step::Spool(SpoolLook {
                cx,
                cy,
                r,
                color,
                present,
                loaded,
                surface,
                ink_3,
                line_strong,
                accent,
                scale: k,
            }) => Step::Spool(SpoolLook {
                cx: scale.x(*cx),
                cy: scale.y(*cy),
                r: scale.len(*r),
                color: *color,
                present: *present,
                loaded: *loaded,
                surface: *surface,
                ink_3: *ink_3,
                line_strong: *line_strong,
                accent: *accent,
                scale: scale.len(*k),
            }),
            Step::Polygon { points, fill, stroke: o } => {
                Step::Polygon { points: points.iter().map(point).collect(), fill: *fill, stroke: outline(*o) }
            }
            // Kept on a whole pixel, as the picture of it is.
            Step::ShelfSpool(s) => Step::ShelfSpool(ShelfSpool {
                cx: scale.x(s.cx as f32).round() as i32,
                cy: scale.y(s.cy as f32).round() as i32,
                r: scale.len(s.r),
                ..*s
            }),
        }
    }

    pub fn draw(&self, c: &mut Canvas) {
        match self {
            Step::Box { r, radius, fill, ring } => {
                if let Some(ring) = ring.filter(|ring| ring.outset) {
                    c.fill_band(r.inset(-ring.width), radius + ring.width, *r, *radius, ring.color);
                }
                if fill.a > 0 {
                    c.fill_rrect(*r, *radius, *fill);
                }
                if let Some(ring) = ring.filter(|ring| !ring.outset) {
                    c.fill_band(*r, *radius, r.inset(ring.width), radius - ring.width, ring.color);
                }
            }
            Step::Text { x, baseline, text, style, color } => c.text(*x, *baseline, text, style, *color),
            Step::Icon { icon, x, y, size, color } => c.icon(*icon, *x, *y, *size, *color),
            Step::Image { image, x, y, clip, radii, opacity } => c.image(image, *x, *y, *clip, *radii, *opacity),
            // Sparklines move every few seconds, so a cached layer would mostly be drawn and thrown away.
            Step::Polyline { points, color, width, dash } => c.polyline(points, *width, *color, *dash),
            Step::Circle { cx, cy, r, fill, stroke } => c.circle(*cx, *cy, *r, *fill, *stroke),
            Step::Spool(s) => {
                // Kept by its look and where it sits inside a pixel, not where it is: a scrolling column of spools
                // moves by whole pixels, and each is drawn once rather than in every frame of the scroll.
                let bounds = self.bounds(c.fonts);
                let (fx, fy) = (s.cx - s.cx.floor(), s.cy - s.cy.floor());
                let (kx, ky) = (s.cx.floor() as i32 - bounds.x, s.cy.floor() as i32 - bounds.y);
                let mut h = crate::gfx::hash::FxHasher::default();
                "spool".hash(&mut h);
                hash_f32(s.r, &mut h);
                (s.color, s.present, s.loaded, s.surface, s.ink_3, s.line_strong, s.accent).hash(&mut h);
                (fx.to_bits(), fy.to_bits(), kx, ky, bounds.w, bounds.h).hash(&mut h);
                let at = SpoolLook { cx: fx + kx as f32, cy: fy + ky as f32, ..*s };
                c.layer(h.finish(), bounds, |c| draw_spool(c, &at))
            }
            Step::Polygon { points, fill, stroke } => {
                if let (Some(fill), Some(path)) = (fill, polygon_path(points)) {
                    c.fill_path(&path, *fill, tiny_skia::FillRule::EvenOdd);
                }
                if let Some((color, width, dash)) = stroke {
                    let mut closed: Vec<(f32, f32)> = points.to_vec();
                    if let Some(first) = points.first() {
                        closed.push(*first);
                    }
                    c.polyline(&closed, *width, *color, *dash);
                }
            }
            Step::ShelfSpool(s) => {
                let k = s.reach() as f32;
                c.still(s.look_key(), s.bounds(), s.background, |c, x, y| draw_shelf_spool(c, s, x + k, y + k))
            }
        }
    }
}

/// The Spools screensaver's spool, centred at (cx, cy), but for its hub holes, which turn.
fn draw_shelf_spool(c: &mut Canvas, s: &ShelfSpool, cx: f32, cy: f32) {
    let r = s.r;
    if s.loaded {
        c.circle(cx, cy, r + 4.0, None, Some((s.accent, 2.5, None)));
    }
    c.circle(cx, cy, r, Some(Color::hex(0x15181d)), Some((Color::hex(0x2a2f37), 1.5, None)));
    match s.color.filter(|_| s.present) {
        Some(color) => {
            c.circle(cx, cy, r * 0.84, Some(color), None);
            let light = (color.r as u32 + color.g as u32 + color.b as u32) > 3 * 0x99;
            let ring = if light { Color::BLACK.with_alpha(0.13) } else { Color::WHITE.with_alpha(0.13) };
            for k in [0.5, 0.58, 0.66, 0.74] {
                c.circle(cx, cy, r * k, None, Some((ring.over(color), 1.0, None)));
            }
        }
        None if s.present => c.circle(cx, cy, r * 0.78, None, Some((s.ink_3, 1.5, None))),
        None => c.circle(cx, cy, r * 0.78, None, Some((Color::hex(0x3a4049), 1.5, Some((5.0, 6.0))))),
    }
    c.circle(cx, cy, r * 0.38, Some(Color::hex(0x20242b)), Some((Color::hex(0x2f353e), 1.0, None)));
}

/// VO UI's `SpoolGlyph` (ui/src/components/Spool.tsx) without the hub label.
fn draw_spool(c: &mut Canvas, s: &SpoolLook) {
    let (cx, cy, r, k) = (s.cx, s.cy, s.r, s.scale);
    // Strokes keep a whole pixel when scaled down; every stroke here is 1 px or more at full size.
    let line = |w: f32| (w * k).max(1.0);
    let Some(color) = s.color.filter(|_| s.present) else {
        let (stroke, dash) = if s.present { (s.ink_3, None) } else { (s.line_strong, Some((4.0 * k, 4.0 * k))) };
        c.circle(cx, cy, r - 2.0 * k, None, Some((stroke, line(1.5), dash)));
        return;
    };
    let light = ((color.r as u32) << 16 | (color.g as u32) << 8 | color.b as u32) > 0x999999;
    let outline = color.luma() < 0.25;
    c.circle(cx, cy, r - 3.0 * k, Some(color), outline.then_some((s.ink_3, line(1.2), None)));
    // The highlight: white from 0.5 to 0 across the first 60% of a gradient centred up and left of the middle, drawn
    // at 0.5. In the circle's bounding box: centre at (0.35, 0.3), radius 0.8 of its side.
    let side = 2.0 * (r - 3.0 * k);
    let (fx, fy, gr) = (cx - side / 2.0 + 0.35 * side, cy - side / 2.0 + 0.3 * side, 0.8 * side);
    c.highlight(cx, cy, r - 3.0 * k, (fx, fy, gr), 0.25, 0.6);
    let ring = if light { Color::hex_alpha(0x000000, 2.0 / 15.0) } else { Color::hex_alpha(0xffffff, 2.0 / 15.0) };
    for i in 0..4 {
        c.circle(cx, cy, r * 0.44 + i as f32 * r * 0.11, None, Some((ring, line(1.0), None)));
    }
    c.circle(cx, cy, r * 0.38, Some(s.surface), None);
    if s.loaded {
        c.circle(cx, cy, r + k, None, Some((s.accent, line(1.5), Some((3.0 * k, 3.0 * k)))));
    }
}

/// A step with its bounds and hash, as a frame keeps it.
#[derive(Clone, Debug)]
pub struct Item {
    pub step: Step,
    pub bounds: IRect,
    pub hash: u64,
}

/// Where a line of text draws: its advance with a tenth of an em either side for glyphs that overhang it, and its
/// glyphs' own height ([`Fonts::ink`]), a pixel more each way for the baseline's rounding.
fn text_bounds(x: f32, baseline: f32, width: f32, (up, down): (f32, f32), style: &TextStyle) -> IRect {
    Rect::new(x - style.size * 0.1, baseline - up, width + style.size * 0.2, up + down).outer().grow(1)
}

impl Item {
    pub fn new(step: Step, fonts: &Fonts) -> Item {
        let bounds = step.bounds(fonts);
        Item::with_bounds(step, bounds)
    }

    /// A line of text whose width the caller measured already ([`Fonts::measure`]), so it isn't measured again.
    pub fn text(
        x: f32,
        baseline: f32,
        text: String,
        style: TextStyle,
        color: Color,
        width: f32,
        ink: (f32, f32),
    ) -> Item {
        let bounds = text_bounds(x, baseline, width, ink, &style);
        Item::with_bounds(Step::Text { x, baseline, text, style, color }, bounds)
    }

    fn with_bounds(step: Step, bounds: IRect) -> Item {
        let mut h = crate::gfx::hash::FxHasher::default();
        step.hash_into(&mut h);
        bounds.hash(&mut h);
        Item { step, bounds, hash: h.finish() }
    }
}

fn polygon_path(points: &[(f32, f32)]) -> Option<tiny_skia::Path> {
    let (first, rest) = points.split_first()?;
    let mut pb = tiny_skia::PathBuilder::new();
    pb.move_to(first.0, first.1);
    for (x, y) in rest {
        pb.line_to(*x, *y);
    }
    pb.close();
    pb.finish()
}

/// A rounded rectangle path, re-exported for widgets that draw their own shapes.
pub fn rounded(r: Rect, radius: f32) -> Option<tiny_skia::Path> {
    rrect_path(r, [radius; 4])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn text_draws_only_inside_its_bounds() {
        let fonts = Fonts::new();
        let icons = crate::gfx::icons::Icons::default();
        let screen = IRect::new(0, 0, 800, 480);
        let texts = ["14:32", "ЙЁёй gjpqy", "Q|()[]{}", "…°%", "Ä Å Ç ÿ", "Базирование", "AM", "mm/s"];
        for size in [11.0, 15.0, 20.0, 120.0] {
            for weight in [400, 600, 700] {
                for text in texts {
                    // Quarter-pixel pens and half-pixel baselines, as moving text lands on.
                    for (x, baseline) in [(40.0, 300.0), (40.25, 300.5), (40.75, 299.5)] {
                        let step = Step::Text {
                            x,
                            baseline,
                            text: text.to_string(),
                            style: TextStyle::new(size, weight),
                            color: Color::WHITE,
                        };
                        let bounds = step.bounds(&fonts);
                        let mut data = vec![0u32; 800 * 480];
                        step.draw(&mut crate::gfx::canvas::Canvas::new(&mut data, screen, &fonts, &icons));
                        assert!(data.iter().any(|px| *px != 0), "{text:?} at {size} px drew nothing");
                        for (i, px) in data.iter().enumerate() {
                            let (px_x, px_y) = ((i % 800) as i32, (i / 800) as i32);
                            assert!(
                                *px == 0 || bounds.contains_rect(&IRect::new(px_x, px_y, 1, 1)),
                                "{text:?} at {size} px weight {weight} drew ({px_x}, {px_y}) outside {bounds:?}"
                            );
                        }
                    }
                }
            }
        }
    }

    #[test]
    fn flat_areas_avoid_corners_and_rings() {
        let step = Step::Box {
            r: Rect::new(10.0, 10.0, 100.0, 50.0),
            radius: 14.0,
            fill: Color::hex(0x161c25),
            ring: Some(Ring::inset(Color::WHITE, 1.5)),
        };
        assert!(step.flat_covers(&IRect::from_edges(24, 12, 96, 58)), "between the corners, inside the ring");
        assert!(step.flat_covers(&IRect::from_edges(12, 24, 108, 46)));
        assert!(!step.flat_covers(&IRect::from_edges(11, 24, 50, 30)), "on the ring");
        assert!(step.flat_covers(&IRect::from_edges(17, 17, 40, 40)), "inside the corner's arc");
        assert!(!step.flat_covers(&IRect::from_edges(13, 13, 40, 40)), "outside it");
        assert!(step.flat_covers(&IRect::from_edges(80, 40, 103, 53)), "the bottom-right corner's arc");
        let clear = Step::Box { r: Rect::new(0.0, 0.0, 10.0, 10.0), radius: 0.0, fill: Color::TRANSPARENT, ring: None };
        assert!(!clear.flat_covers(&IRect::new(2, 2, 2, 2)));
    }

    const SMALL: Scale = Scale::of_480x272();

    fn resize(image: &Rc<Image>, w: usize, h: usize) -> Rc<Image> {
        Rc::new(image.resized(w, h))
    }

    fn spool(scale: f32) -> SpoolLook {
        SpoolLook {
            cx: 100.0,
            cy: 60.0,
            r: 24.0,
            color: Some(Color::hex(0xd03030)),
            present: true,
            loaded: true,
            surface: Color::hex(0x161c25),
            ink_3: Color::hex(0x808080),
            line_strong: Color::hex(0x404040),
            accent: Color::hex(0x30a0f0),
            scale,
        }
    }

    fn every_kind() -> Vec<Step> {
        let points: Rc<[(f32, f32)]> = Rc::from(vec![(10.0, 20.0), (30.0, 25.5), (50.0, 40.0)]);
        vec![
            Step::Box {
                r: Rect::new(100.0, 56.0, 200.0, 100.5),
                radius: 14.0,
                fill: Color::WHITE,
                ring: Some(Ring::inset(Color::BLACK, 1.0)),
            },
            Step::Text {
                x: 114.0,
                baseline: 131.0,
                text: "41°".into(),
                style: TextStyle::new(30.0, 700).tracking(0.05),
                color: Color::WHITE,
            },
            Step::Icon { icon: Icon::ArrowDown, x: 101.0, y: 33.0, size: 22.0, color: Color::WHITE },
            Step::Image {
                image: Rc::new(Image::new(7, 40, 30, vec![255; 40 * 30 * 4])),
                x: 101,
                y: 50,
                clip: Rect::new(101.0, 50.0, 40.0, 30.0),
                radii: [12.0; 4],
                opacity: 1.0,
            },
            Step::Polyline { points: points.clone(), color: Color::WHITE, width: 2.0, dash: Some((4.0, 4.0)) },
            Step::Circle {
                cx: 200.0,
                cy: 100.0,
                r: 20.0,
                fill: Some(Color::WHITE),
                stroke: Some((Color::BLACK, 1.0, Some((3.0, 3.0)))),
            },
            Step::Spool(spool(1.0)),
            Step::Polygon { points, fill: Some(Color::WHITE), stroke: Some((Color::BLACK, 1.5, None)) },
        ]
    }

    /// At 800x480 `scaled` gives back the step as recorded.
    #[test]
    fn at_full_size_steps_are_unchanged() {
        for step in every_kind() {
            assert_eq!(step.scaled(&Scale::of_800x480(), &Fonts::new(), &mut resize), step);
        }
    }

    #[test]
    fn boxes_land_on_whole_pixels_and_fill_the_margins_at_the_screen_edge() {
        let step = Step::Box {
            r: Rect::new(100.0, 56.0, 200.0, 100.5),
            radius: 14.0,
            fill: Color::WHITE,
            ring: Some(Ring::outset(Color::BLACK, 3.0)),
        };
        // 100 -> 71.25, 56 -> 32.5, 300 -> 183.75; 156.5 isn't whole, so it stays at 89.03125.
        let Step::Box { r, radius, fill, ring } = step.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(r, Rect::new(71.0, 33.0, 113.0, 89.03125 - 33.0));
        assert_eq!((radius, fill), (7.875, Color::WHITE));
        assert_eq!(ring, Some(Ring::outset(Color::BLACK, 2.0)));
        let screen = Step::Box { r: Rect::new(0.0, 0.0, 800.0, 480.0), radius: 0.0, fill: Color::WHITE, ring: None };
        let Step::Box { r, .. } = screen.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(r, Rect::new(0.0, 0.0, 480.0, 272.0));
        let rail = Step::Box { r: Rect::new(-1.0, 0.0, 85.0, 481.0), radius: 0.0, fill: Color::WHITE, ring: None };
        let Step::Box { r, .. } = rail.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(r, Rect::new(0.0, 0.0, 62.0, 272.0));
    }

    /// An empty box, or one wholly off the screen, stays out of sight: it neither grows to a pixel nor reaches into
    /// the margins.
    #[test]
    fn empty_and_off_screen_boxes_draw_nothing() {
        let panel = SMALL.panel();
        let blank = pixels(&Step::Box { r: Rect::default(), radius: 0.0, fill: Color::TRANSPARENT, ring: None }, panel);
        for r in [
            Rect::new(0.0, 0.0, 0.0, 480.0),
            Rect::new(84.0, 480.0, 716.0, 0.0),
            Rect::new(810.0, 0.0, 40.0, 480.0),
            Rect::new(0.0, -30.0, 800.0, 30.0),
        ] {
            let step = Step::Box { r, radius: 0.0, fill: Color::WHITE, ring: None };
            assert!(pixels(&step.scaled(&SMALL, &Fonts::new(), &mut resize), panel) == blank, "{r:?}");
        }
    }

    /// The pixels of `step` drawn alone over black in `region`.
    fn pixels(step: &Step, region: IRect) -> Vec<u32> {
        let (fonts, icons) = (Fonts::new(), crate::gfx::icons::Icons::default());
        let mut buf = vec![0u32; (region.w * region.h) as usize];
        let mut c = Canvas::new(&mut buf, region, &fonts, &icons);
        c.clear(Color::BLACK);
        step.draw(&mut c);
        buf
    }

    #[test]
    fn thin_rings_show_on_every_side() {
        let region = IRect::new(0, 0, 120, 80);
        let white = pixels(&Step::Box { r: region.to_rect(), radius: 0.0, fill: Color::WHITE, ring: None }, region)[0];
        for width in [1.0, 1.5, 2.0] {
            for outset in [false, true] {
                for (x, y, w, h, radius) in
                    (0..32).flat_map(|i| [(20 + i, 10 + i, 60 + i % 5, 40 + i % 3, 0.0), (21 + i, 12, 75, 50 - i, 8.0)])
                {
                    let ring = Ring { color: Color::WHITE, width, outset };
                    let logical = Rect::new(x as f32, y as f32, w as f32, h as f32);
                    let step = Step::Box { r: logical, radius, fill: Color::TRANSPARENT, ring: Some(ring) };
                    let scaled = step.scaled(&SMALL, &Fonts::new(), &mut resize);
                    let Step::Box { r, ring: Some(device), .. } = scaled else { panic!() };
                    assert_eq!(device.width, 1.0);
                    let px = pixels(&scaled, region);
                    let at = |x: f32, y: f32| px[(y as i32 * region.w + x as i32) as usize];
                    let d = if outset { 1.0 } else { 0.0 };
                    let (mx, my) = ((r.x + r.right()) / 2.0, (r.y + r.bottom()) / 2.0);
                    for (side, (px, py)) in [
                        ("left", (r.x - d, my)),
                        ("right", (r.right() - 1.0 + d, my)),
                        ("top", (mx, r.y - d)),
                        ("bottom", (mx, r.bottom() - 1.0 + d)),
                    ] {
                        assert_eq!(at(px, py), white, "{width} px {side} of {logical:?} (outset {outset})");
                    }
                }
            }
        }
    }

    /// Small text is raised and tightened to the width it was laid out at.
    #[test]
    fn small_text_is_raised_and_keeps_its_width() {
        let fonts = Fonts::new();
        let scaled = |text: &str, style: TextStyle| {
            let step = Step::Text { x: 10.0, baseline: 20.0, text: text.into(), style, color: Color::WHITE };
            let Step::Text { style: device, .. } = step.scaled(&SMALL, &fonts, &mut resize) else { panic!() };
            let (planned, drawn) = (fonts.measure(text, &style) * 9.0 / 16.0, fonts.measure(text, &device));
            (device, planned, drawn)
        };
        for style in [TextStyle::new(13.0, 700).tracking(0.07), TextStyle::new(14.0, 600)] {
            let (device, planned, drawn) = scaled("EXTRUDER", style);
            assert_eq!(device.size, MIN_TEXT);
            assert!(device.tracking < style.tracking && device.tracking > MIN_TRACKING, "{device:?}");
            assert!(drawn <= planned + 1e-3 && planned - drawn < 0.5, "{drawn} for {planned}");
        }
        // A section label would need tracking tighter than the bound: it stops there and is raised less.
        let label = crate::ui::widgets::SECTION_LABEL;
        let (device, planned, drawn) = scaled("EXTRUDER", label);
        assert_eq!(device.tracking, MIN_TRACKING);
        assert!(device.size > label.size * 9.0 / 16.0 && device.size < MIN_TEXT, "{device:?}");
        assert!(drawn <= planned + 0.001 && planned - drawn < 0.5, "{drawn} for {planned}");
        // Text tracked tighter than the bound already has no room to be raised: it is only scaled.
        let tight = TextStyle::new(11.0, 700).tracking(-0.06);
        let (device, planned, drawn) = scaled("EXTRUDER", tight);
        assert_eq!((device.size, device.tracking), (11.0 * 9.0 / 16.0, -0.06));
        assert!(drawn <= planned + 1e-3, "{drawn} for {planned}");
        // Empty text is only scaled.
        assert_eq!(scaled("", tight).0.size, 11.0 * 9.0 / 16.0);
        // Text that scales to the smallest size or more is only scaled.
        let (device, ..) = scaled("EXTRUDER", TextStyle::new(15.0, 700).tracking(0.07));
        assert_eq!((device.size, device.tracking), (15.0 * 9.0 / 16.0, 0.07));
    }

    #[test]
    fn text_and_icons_scale() {
        let text = Step::Text {
            x: 114.0,
            baseline: 131.0,
            text: "41°".into(),
            style: TextStyle::new(32.0, 700).tracking(0.05),
            color: Color::WHITE,
        };
        let Step::Text { x, baseline, style, .. } = text.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!((x, baseline, style.size, style.weight, style.tracking), (79.125, 74.6875, 18.0, 700, 0.05));
        let icon = Step::Icon { icon: Icon::ArrowDown, x: 101.0, y: 33.0, size: 22.0, color: Color::WHITE };
        let scaled = icon.scaled(&SMALL, &Fonts::new(), &mut resize);
        let Step::Icon { x, y, size, .. } = scaled else { panic!() };
        // 71.8125, 19.5625, 12.375, each rounded.
        assert_eq!((x, y, size), (72.0, 20.0, 12.0));
        let fonts = Fonts::new();
        assert_eq!(scaled.bounds(&fonts), IRect::new(72, 20, 12, 12));
        let region = IRect::new(60, 10, 40, 40);
        let px = pixels(&scaled, region);
        let drawn = (0..px.len()).filter(|&i| px[i] != px[0]).fold(IRect::default(), |acc, i| {
            acc.union(&IRect::new(region.x + i as i32 % region.w, region.y + i as i32 / region.w, 1, 1))
        });
        assert!(scaled.bounds(&fonts).contains_rect(&drawn), "{drawn:?}");
    }

    #[test]
    fn pictures_are_resized_to_whole_pixels_and_clipped_to_them() {
        let image = Rc::new(Image::new(7, 40, 30, vec![255; 40 * 30 * 4]));
        let step = Step::Image {
            image,
            x: 101,
            y: 50,
            clip: Rect::new(99.0, 50.0, 44.0, 30.0),
            radii: [12.0, 0.0, 12.0, 0.0],
            opacity: 0.5,
        };
        let mut asked = Vec::new();
        let mut cache = |image: &Rc<Image>, w: usize, h: usize| {
            asked.push((image.id, w, h));
            Rc::new(image.resized(w, h))
        };
        let Step::Image { image, x, y, clip, radii, opacity } = step.scaled(&SMALL, &Fonts::new(), &mut cache) else {
            panic!()
        };
        // The picture is 71.8125 to 94.3125 across and 29.125 to 46 down; the clip snaps as a box does, to 71..95 and
        // 29..46, inside the picture's whole pixels.
        assert_eq!(asked, [(7, 24, 18)]);
        assert_eq!((image.width, image.height, x, y), (24, 18, 71, 29));
        assert_eq!(clip, Rect::new(71.0, 29.0, 24.0, 17.0));
        assert_eq!((radii, opacity), ([6.75, 0.0, 6.75, 0.0], 0.5));
    }

    #[test]
    fn a_picture_that_moves_keeps_one_size() {
        let image = Rc::new(Image::new(7, 40, 30, vec![255; 40 * 30 * 4]));
        let mut asked = Vec::new();
        let mut cache = |image: &Rc<Image>, w: usize, h: usize| {
            asked.push((w, h));
            Rc::new(image.resized(w, h))
        };
        for at in 0..64 {
            let step = Step::Image {
                image: image.clone(),
                x: at,
                y: 2 * at,
                clip: Rect::new(at as f32, 2.0 * at as f32, 40.0, 30.0),
                radii: [0.0; 4],
                opacity: 1.0,
            };
            let Step::Image { image, x, y, clip, .. } = step.scaled(&SMALL, &Fonts::new(), &mut cache) else {
                panic!()
            };
            // The clip stays inside the picture's pixels wherever it lands.
            let pic = Rect::new(x as f32, y as f32, image.width as f32, image.height as f32);
            assert!(clip.x >= pic.x && clip.y >= pic.y && clip.right() <= pic.right() && clip.bottom() <= pic.bottom());
            assert!(clip.w >= 22.0 && clip.h >= 16.0, "{clip:?}");
        }
        asked.dedup();
        assert_eq!(asked, [(24, 18)]);
    }

    #[test]
    fn lines_keep_a_pixel_and_spools_scale_their_strokes() {
        let points: Rc<[(f32, f32)]> = Rc::from(vec![(0.0, 16.0), (32.0, 48.0)]);
        let line = Step::Polyline { points: points.clone(), color: Color::WHITE, width: 1.0, dash: Some((8.0, 4.0)) };
        let Step::Polyline { points: p, width, dash, .. } = line.scaled(&SMALL, &Fonts::new(), &mut resize) else {
            panic!()
        };
        assert_eq!((&p[..], width, dash), (&[(15.0, 10.0), (33.0, 28.0)][..], 1.0, Some((4.5, 2.25))));
        let shape = Step::Polygon { points, fill: None, stroke: Some((Color::WHITE, 4.0, None)) };
        let Step::Polygon { stroke, .. } = shape.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(stroke, Some((Color::WHITE, 2.25, None)));
        let circle = Step::Circle { cx: 16.0, cy: 0.0, r: 32.0, fill: None, stroke: Some((Color::WHITE, 0.5, None)) };
        let Step::Circle { cx, cy, r, stroke, .. } = circle.scaled(&SMALL, &Fonts::new(), &mut resize) else {
            panic!()
        };
        assert_eq!((cx, cy, r, stroke), (24.0, 1.0, 18.0, Some((Color::WHITE, 1.0, None))));
        let Step::Spool(s) = Step::Spool(spool(1.0)).scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        // Its strokes keep a whole pixel, as other strokes do: an empty slot's dashed ring is 1 px, not 0.84.
        let region = IRect::new(50, 15, 45, 40);
        let empty = SpoolLook { present: false, color: None, ..s };
        let ring = Step::Circle {
            cx: s.cx,
            cy: s.cy,
            r: s.r - 2.0 * s.scale,
            fill: None,
            stroke: Some((s.line_strong, 1.0, Some((2.25, 2.25)))),
        };
        let fonts = Fonts::new();
        let icons = crate::gfx::icons::Icons::default();
        let mut buf = vec![0u32; (region.w * region.h) as usize];
        let mut c = Canvas::new(&mut buf, region, &fonts, &icons);
        c.clear(Color::BLACK);
        draw_spool(&mut c, &empty);
        assert!(buf == pixels(&ring, region));
        assert_eq!((s.cx, s.cy, s.r, s.scale), (71.25, 34.75, 13.5, 0.5625));
        assert_ne!(Step::Spool(spool(1.0)).key(), Step::Spool(spool(0.5625)).key());
    }

    /// A scaled spool, drawn without the layer that clips it to its bounds, changes no pixel outside them.
    #[test]
    fn scaled_spools_stay_in_their_bounds() {
        let fonts = Fonts::new();
        let icons = crate::gfx::icons::Icons::default();
        for (i, (color, present, loaded)) in [
            (Some(Color::hex(0xd03030)), true, true),
            (Some(Color::hex(0x101010)), true, true),
            (Some(Color::hex(0xf0f0f0)), true, false),
            (None, true, true),
            (None, false, true),
        ]
        .into_iter()
        .enumerate()
        {
            for r in [12.0, 24.0, 33.0] {
                let look = SpoolLook { cx: 100.0 + i as f32 * 0.3, cy: 60.25, r, color, present, loaded, ..spool(1.0) };
                let step = Step::Spool(look).scaled(&SMALL, &Fonts::new(), &mut resize);
                let Step::Spool(look) = &step else { panic!() };
                let bounds = step.bounds(&fonts);
                let region = bounds.grow(24);
                for bg in [Color::BLACK, Color::WHITE] {
                    let mut buf = vec![0u32; (region.w * region.h) as usize];
                    let mut c = Canvas::new(&mut buf, region, &fonts, &icons);
                    c.clear(bg);
                    draw_spool(&mut c, look);
                    for (n, px) in buf.iter().enumerate() {
                        let at = IRect::new(region.x + n as i32 % region.w, region.y + n as i32 / region.w, 1, 1);
                        assert!(*px == buf[0] || bounds.contains_rect(&at), "{look:?} drew {at:?} outside {bounds:?}");
                    }
                }
            }
        }
    }

    #[test]
    fn same_step_same_hash() {
        let fonts = Fonts::new();
        let t = |s: &str| {
            Item::new(
                Step::Text {
                    x: 1.0,
                    baseline: 20.0,
                    text: s.into(),
                    style: TextStyle::new(14.0, 600),
                    color: Color::WHITE,
                },
                &fonts,
            )
        };
        assert_eq!(t("41°").hash, t("41°").hash);
        assert_ne!(t("41°").hash, t("42°").hash);
    }
}
