//! Drawing steps: a frame is the list of these, in paint order. Each knows the pixels it can touch and, for flat
//! boxes, the area it paints in one color, which is what lets a change be redrawn without redrawing its card.

use crate::gfx::canvas::{Canvas, Wedge};
use crate::gfx::color::{Color, Look};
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
    /// The area under a line through points, each right of the one before, down to `floor`, fading towards it.
    Fade { points: Rc<[(f32, f32)]>, floor: f32, color: Color },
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
    /// The filament's look, with no colors when the slot holds none with a known color.
    pub look: Look,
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
        (self.look, self.present, self.loaded, self.accent, self.ink_3, self.background).hash(&mut h);
        h.finish()
    }
}

/// What a spool glyph shows: VO UI's `SpoolGlyph` without its label.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct SpoolLook {
    pub cx: f32,
    pub cy: f32,
    pub r: f32,
    /// The filament's look, with no colors when the slot holds none with a known color.
    pub look: Look,
    /// Filament is at the slot (drawn as a solid ring when there is no color, dashed when there is none).
    pub present: bool,
    /// The slot feeding the toolhead: a dashed accent ring around it.
    pub loaded: bool,
    /// How far round the filament goes ([`filament_degrees`]).
    pub degrees: u16,
    pub surface: Color,
    pub ink_3: Color,
    pub line_strong: Color,
    pub accent: Color,
    /// Device pixels to a CSS px, for the glyph's fixed insets, strokes and dashes.
    pub scale: f32,
}

/// How far round the filament goes on a spool with `left` of it, 0 to 1, clockwise from noon in degrees, by the rule of
/// VO UI's `SpoolGlyph`: half is noon to 6, and never less than a fifth, so its color can always be told. One whose use
/// isn't known is full.
///
/// In whole degrees, about half a pixel at a Box slot's edge, so a print draws its spool again only when it looks
/// different.
pub fn filament_degrees(left: Option<f32>) -> u16 {
    (left.unwrap_or(1.0).clamp(0.2, 1.0) * 360.0).round() as u16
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
            Step::Fade { points, floor, color } => {
                for (x, y) in points.iter() {
                    hash_f32(*x, h);
                    hash_f32(*y, h);
                }
                hash_f32(*floor, h);
                hash_color(color, h);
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
                (s.look, s.present, s.loaded, s.degrees, s.surface, s.ink_3, s.line_strong, s.accent).hash(h);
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
            Step::Fade { points, floor, .. } => {
                let (Some(first), Some(last)) = (points.first(), points.last()) else { return IRect::default() };
                let top = points.iter().fold(*floor, |top, p| top.min(p.1));
                Rect::new(first.0, top, last.0 - first.0, floor - top).outer()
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
            Step::Fade { points, floor, color } => {
                Step::Fade { points: points.iter().map(point).collect(), floor: scale.y(*floor), color: *color }
            }
            Step::Circle { cx, cy, r, fill, stroke: o } => {
                Step::Circle { cx: scale.x(*cx), cy: scale.y(*cy), r: scale.len(*r), fill: *fill, stroke: outline(*o) }
            }
            Step::Spool(SpoolLook {
                cx,
                cy,
                r,
                look,
                present,
                loaded,
                degrees,
                surface,
                ink_3,
                line_strong,
                accent,
                scale: k,
            }) => Step::Spool(SpoolLook {
                cx: scale.x(*cx),
                cy: scale.y(*cy),
                r: scale.len(*r),
                look: *look,
                present: *present,
                loaded: *loaded,
                degrees: *degrees,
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
            Step::Fade { points, floor, color } => c.fade_under(points, *floor, *color),
            Step::Circle { cx, cy, r, fill, stroke } => c.circle(*cx, *cy, *r, *fill, *stroke),
            Step::Spool(s) => {
                // Kept by its look and where it sits inside a pixel, not where it is: a scrolling column of spools
                // moves by whole pixels, and each is drawn once rather than in every frame of the scroll.
                let bounds = self.bounds(c.fonts);
                // On the smaller panel a scroll lands anywhere in a pixel, so that's taken to a quarter of one.
                let within = |v: f32| ((v - v.floor()) * 4.0).round() / 4.0;
                let (fx, fy) = (within(s.cx), within(s.cy));
                let (kx, ky) = (s.cx.floor() as i32 - bounds.x, s.cy.floor() as i32 - bounds.y);
                let mut h = crate::gfx::hash::FxHasher::default();
                "spool".hash(&mut h);
                hash_f32(s.r, &mut h);
                (s.look, s.present, s.loaded, s.degrees, s.surface, s.ink_3, s.line_strong, s.accent).hash(&mut h);
                (fx.to_bits(), fy.to_bits(), kx, ky, bounds.w, bounds.h).hash(&mut h);
                let at = SpoolLook { cx: fx + kx as f32, cy: fy + ky as f32, ..*s };
                c.layer(h.finish(), bounds, |c| draw_spool(c, &at))
            }
            Step::Polygon { points, fill, stroke } => {
                if let Some(fill) = fill {
                    c.polygon(points, *fill);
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

/// The filament on a spool, wound from `hub` out to `rim`, as VO UI's `rings` lays it out: the main color outside, and
/// each a ring of its own or blending into the next. What's left goes round the spool, so an emptier one shows them all.
fn draw_wound(c: &mut Canvas, look: &Look, (cx, cy): (f32, f32), hub: f32, rim: f32) {
    // A blend a pixel at a time, which is as fine as it shows.
    let steps = if look.gradient() { (rim - hub).ceil().max(2.0) as usize } else { look.colors().len() };
    for i in 0..steps {
        let r = rim - (rim - hub) * i as f32 / steps as f32;
        c.circle(cx, cy, r, Some(look.at((i as f32 + 0.5) / steps as f32)), None);
    }
}

/// The Spools screensaver's spool, centred at (cx, cy), but for its hub holes, which turn.
fn draw_shelf_spool(c: &mut Canvas, s: &ShelfSpool, cx: f32, cy: f32) {
    let r = s.r;
    if s.loaded {
        c.circle(cx, cy, r + 4.0, None, Some((s.accent, 2.5, None)));
    }
    c.circle(cx, cy, r, Some(Color::hex(0x15181d)), Some((Color::hex(0x2a2f37), 1.5, None)));
    match s.look.first().filter(|_| s.present) {
        Some(_) => {
            let (hub, rim) = (0.38, 0.84);
            draw_wound(c, &s.look, (cx, cy), r * hub, r * rim);
            for k in [0.5, 0.58, 0.66, 0.74] {
                let color = s.look.at((rim - k) / (rim - hub));
                let light = (color.r as u32 + color.g as u32 + color.b as u32) > 3 * 0x99;
                let ring = if light { Color::BLACK.with_alpha(0.13) } else { Color::WHITE.with_alpha(0.13) };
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
    if s.look.is_empty() || !s.present {
        let (stroke, dash) = if s.present { (s.ink_3, None) } else { (s.line_strong, Some((4.0 * k, 4.0 * k))) };
        c.circle(cx, cy, r - 2.0 * k, None, Some((stroke, line(1.5), dash)));
        return;
    }
    let (hub, full) = (r * 0.38, r - 3.0 * k);
    let outline = s.look.colors().iter().any(|c| c.luma() < 0.25).then_some((s.ink_3, line(1.2), None));
    let part = (s.degrees < 360).then(|| Wedge::new(cx, cy, s.degrees as f32));
    if part.is_some() {
        c.circle(cx, cy, full, Some(s.surface), Some((s.line_strong, line(1.5), None)));
    }
    c.within(part, |c| {
        draw_wound(c, &s.look, (cx, cy), hub, full);
        if outline.is_some() {
            c.circle(cx, cy, full, None, outline);
        }
        // The highlight: white from 0.5 to 0 across the first 60% of a gradient centred up and left of the middle,
        // drawn at 0.5. In the circle's bounding box: centre at (0.35, 0.3), radius 0.8 of its side.
        let side = 2.0 * full;
        let (fx, fy, gr) = (cx - full + 0.35 * side, cy - full + 0.3 * side, 0.8 * side);
        c.highlight(cx, cy, full, (fx, fy, gr), 0.25, 0.6);
        for at in (0..4).map(|i| r * 0.44 + i as f32 * r * 0.11).filter(|at| *at < full) {
            let color = s.look.at((full - at) / (full - hub));
            let light = ((color.r as u32) << 16 | (color.g as u32) << 8 | color.b as u32) > 0x999999;
            let ring =
                if light { Color::hex_alpha(0x000000, 2.0 / 15.0) } else { Color::hex_alpha(0xffffff, 2.0 / 15.0) };
            c.circle(cx, cy, at, None, Some((ring, line(1.0), None)));
        }
    });
    if let (Some(part), Some((ink, width, _))) = (part, outline) {
        // The two straight edges, meeting under the hub.
        c.polyline(&[(cx, cy - full), (cx, cy), (cx + part.end.0 * full, cy + part.end.1 * full)], width, ink, None);
    }
    c.circle(cx, cy, hub, Some(s.surface), None);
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

    /// Equal within a thousandth of a pixel, as 0.6 is in floating point.
    fn near(a: f32, b: f32) -> bool {
        (a - b).abs() < 1e-3
    }

    fn near_rect(a: Rect, b: Rect) -> bool {
        near(a.x, b.x) && near(a.y, b.y) && near(a.w, b.w) && near(a.h, b.h)
    }

    fn resize(image: &Rc<Image>, w: usize, h: usize) -> Rc<Image> {
        Rc::new(image.resized(w, h))
    }

    fn spool(scale: f32) -> SpoolLook {
        SpoolLook {
            cx: 100.0,
            cy: 60.0,
            r: 24.0,
            look: Color::hex(0xd03030).into(),
            present: true,
            loaded: true,
            degrees: 360,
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
            Step::Fade { points: points.clone(), floor: 60.0, color: Color::WHITE },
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

    /// `step` moved right by `dx` and down by `dy`, a picture by whole pixels.
    fn moved(mut step: Step, dx: f32, dy: f32) -> Step {
        let along = |points: &Rc<[(f32, f32)]>| points.iter().map(|&(x, y)| (x + dx, y + dy)).collect();
        match &mut step {
            Step::Box { r, .. } => (r.x, r.y) = (r.x + dx, r.y + dy),
            Step::Text { x, baseline: y, .. } | Step::Icon { x, y, .. } => (*x, *y) = (*x + dx, *y + dy),
            Step::Image { x, y, clip, .. } => {
                (*x, *y) = (*x + dx as i32, *y + dy as i32);
                (clip.x, clip.y) = (clip.x + dx, clip.y + dy);
            }
            Step::Polyline { points, .. } | Step::Polygon { points, .. } => *points = along(points),
            Step::Fade { points, floor, .. } => (*points, *floor) = (along(points), *floor + dy),
            Step::Circle { cx, cy, .. } => (*cx, *cy) = (*cx + dx, *cy + dy),
            Step::Spool(s) => (s.cx, s.cy) = (s.cx + dx, s.cy + dy),
            Step::ShelfSpool(s) => (s.cx, s.cy) = (s.cx + dx as i32, s.cy + dy as i32),
        }
        step
    }

    /// Wherever a step sits inside a pixel, a part of it gives the pixels drawing it whole does. The renderer draws only
    /// what changed, and that in bands, so a step is cut at other places in a partial redraw than in a full one.
    #[test]
    fn every_kind_draws_the_same_cut_anywhere() {
        let mut seed = 0x2545_f491_4f6c_dd1du64;
        let mut next = move || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) as f32 / (1u64 << 53) as f32
        };
        let (fonts, icons) = (Fonts::new(), crate::gfx::icons::Icons::default());
        let draw = |step: &Step, region: IRect| {
            let mut buf = vec![0u32; (region.w * region.h) as usize];
            let mut c = Canvas::new(&mut buf, region, &fonts, &icons);
            c.clear(Color::hex(0x0b0f15));
            step.draw(&mut c);
            buf
        };
        for case in 0..400 {
            let (dx, dy) = (next() * 400.0, next() * 250.0);
            for step in every_kind() {
                let step = moved(step, dx, dy);
                let whole_area = step.bounds(&fonts).grow(2);
                let whole = draw(&step, whole_area);
                let mut within = |start: i32, len: i32| start + (next() * len as f32) as i32;
                let (x, y) = (within(whole_area.x, whole_area.w - 1), within(whole_area.y, whole_area.h - 1));
                let (w, h) = (within(1, whole_area.right() - x), within(1, whole_area.bottom() - y));
                let part_area = IRect::new(x, y, w, h).intersect(&whole_area);
                let part = draw(&step, part_area);
                for (row, line) in part.chunks_exact(part_area.w as usize).enumerate() {
                    let from = (part_area.y - whole_area.y) as usize + row;
                    let from = from * whole_area.w as usize + (part_area.x - whole_area.x) as usize;
                    assert!(whole[from..][..line.len()] == *line, "case {case}: {step:?} cut to {part_area:?}");
                }
            }
        }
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
        // 100 -> 60, 56 -> 33.6, 300 -> 180; 156.5 isn't whole, so it stays at 93.9.
        let Step::Box { r, radius, fill, ring } = step.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert!(near_rect(r, Rect::new(60.0, 34.0, 120.0, 93.9 - 34.0)), "{r:?}");
        assert!(near(radius, 8.4) && fill == Color::WHITE);
        assert_eq!(ring, Some(Ring::outset(Color::BLACK, 2.0)));
        let screen = Step::Box { r: Rect::new(0.0, 0.0, 800.0, 480.0), radius: 0.0, fill: Color::WHITE, ring: None };
        let Step::Box { r, .. } = screen.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(r, Rect::new(0.0, 0.0, 480.0, 272.0));
        let rail = Step::Box { r: Rect::new(-1.0, 0.0, 85.0, 454.0), radius: 0.0, fill: Color::WHITE, ring: None };
        let Step::Box { r, .. } = rail.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert_eq!(r, Rect::new(0.0, 0.0, 50.0, 272.0));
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
            let (planned, drawn) = (fonts.measure(text, &style) * SMALL.s, fonts.measure(text, &device));
            (device, planned, drawn)
        };
        for style in [TextStyle::new(13.0, 700).tracking(0.07), TextStyle::new(13.0, 600)] {
            let (device, planned, drawn) = scaled("EXTRUDER", style);
            assert_eq!(device.size, MIN_TEXT);
            assert!(device.tracking < style.tracking && device.tracking > MIN_TRACKING, "{device:?}");
            assert!(drawn <= planned + 1e-3 && planned - drawn < 0.5, "{drawn} for {planned}");
        }
        // A section label would need tracking tighter than the bound: it stops there and is raised less.
        let label = TextStyle::new(11.0, 700).tracking(0.07);
        let (device, planned, drawn) = scaled("EXTRUDER", label);
        assert_eq!(device.tracking, MIN_TRACKING);
        assert!(device.size > label.size * SMALL.s && device.size < MIN_TEXT, "{device:?}");
        assert!(drawn <= planned + 0.001 && planned - drawn < 0.5, "{drawn} for {planned}");
        // Text tracked tighter than the bound already has no room to be raised: it is only scaled.
        let tight = TextStyle::new(11.0, 700).tracking(-0.06);
        let (device, planned, drawn) = scaled("EXTRUDER", tight);
        assert_eq!((device.size, device.tracking), (11.0 * SMALL.s, -0.06));
        assert!(drawn <= planned + 1e-3, "{drawn} for {planned}");
        // Empty text is only scaled.
        assert_eq!(scaled("", tight).0.size, 11.0 * SMALL.s);
        // Text that scales to the smallest size or more is only scaled.
        let (device, ..) = scaled("EXTRUDER", TextStyle::new(15.0, 700).tracking(0.07));
        assert_eq!((device.size, device.tracking), (15.0 * SMALL.s, 0.07));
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
        assert!(near(x, 68.4) && near(baseline, 78.6) && near(style.size, 19.2), "{x} {baseline} {style:?}");
        assert_eq!((style.weight, style.tracking), (700, 0.05));
        let icon = Step::Icon { icon: Icon::ArrowDown, x: 101.0, y: 33.0, size: 22.0, color: Color::WHITE };
        let scaled = icon.scaled(&SMALL, &Fonts::new(), &mut resize);
        let Step::Icon { x, y, size, .. } = scaled else { panic!() };
        // 60.6, 19.8, 13.2, each rounded.
        assert_eq!((x, y, size), (61.0, 20.0, 13.0));
        let fonts = Fonts::new();
        assert_eq!(scaled.bounds(&fonts), IRect::new(61, 20, 13, 13));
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
        // The picture is 60.6 to 84.6 across and 30 to 48 down; the clip snaps as a box does, to 59..86 and 30..48,
        // and is held inside the picture's whole pixels, 60..85 and 30..49.
        assert_eq!(asked, [(7, 25, 19)]);
        assert_eq!((image.width, image.height, x, y), (25, 19, 60, 30));
        assert_eq!(clip, Rect::new(60.0, 30.0, 25.0, 18.0));
        assert!(near(radii[0], 7.2) && radii[1] == 0.0 && near(radii[2], 7.2) && opacity == 0.5);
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
        assert_eq!(asked, [(25, 19)]);
    }

    #[test]
    fn lines_keep_a_pixel_and_spools_scale_their_strokes() {
        let points: Rc<[(f32, f32)]> = Rc::from(vec![(0.0, 16.0), (32.0, 48.0)]);
        let line = Step::Polyline { points: points.clone(), color: Color::WHITE, width: 1.0, dash: Some((8.0, 4.0)) };
        let Step::Polyline { points: p, width, dash, .. } = line.scaled(&SMALL, &Fonts::new(), &mut resize) else {
            panic!()
        };
        let (a, b) = (p[0], p[1]);
        assert!(near(a.0, 0.0) && near(a.1, 9.6) && near(b.0, 19.2) && near(b.1, 28.8), "{p:?}");
        let (on, off) = dash.unwrap();
        assert!(width == 1.0 && near(on, 4.8) && near(off, 2.4));
        let shape = Step::Polygon { points, fill: None, stroke: Some((Color::WHITE, 4.0, None)) };
        let Step::Polygon { stroke, .. } = shape.scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        assert!(matches!(stroke, Some((Color::WHITE, w, None)) if near(w, 2.4)), "{stroke:?}");
        let circle = Step::Circle { cx: 16.0, cy: 0.0, r: 32.0, fill: None, stroke: Some((Color::WHITE, 0.5, None)) };
        let Step::Circle { cx, cy, r, stroke, .. } = circle.scaled(&SMALL, &Fonts::new(), &mut resize) else {
            panic!()
        };
        assert!(near(cx, 9.6) && near(cy, 0.0) && near(r, 19.2), "{cx} {cy} {r}");
        assert_eq!(stroke, Some((Color::WHITE, 1.0, None)));
        let Step::Spool(s) = Step::Spool(spool(1.0)).scaled(&SMALL, &Fonts::new(), &mut resize) else { panic!() };
        // Its strokes keep a whole pixel, as other strokes do: an empty slot's dashed ring is 1 px, not 0.9.
        let region = IRect::new(40, 15, 45, 45);
        let empty = SpoolLook { present: false, look: Look::default(), ..s };
        let ring = Step::Circle {
            cx: s.cx,
            cy: s.cy,
            r: s.r - 2.0 * s.scale,
            fill: None,
            stroke: Some((s.line_strong, 1.0, Some((4.0 * s.scale, 4.0 * s.scale)))),
        };
        let fonts = Fonts::new();
        let icons = crate::gfx::icons::Icons::default();
        let mut buf = vec![0u32; (region.w * region.h) as usize];
        let mut c = Canvas::new(&mut buf, region, &fonts, &icons);
        c.clear(Color::BLACK);
        draw_spool(&mut c, &empty);
        assert!(buf == pixels(&ring, region));
        assert!(near(s.cx, 60.0) && near(s.cy, 36.0) && near(s.r, 14.4) && near(s.scale, 0.6), "{s:?}");
        assert_ne!(Step::Spool(spool(1.0)).key(), Step::Spool(spool(0.6)).key());
    }

    #[test]
    fn a_spool_fills_like_a_clock() {
        for (left, degrees) in [
            (Some(1.0), 360),
            (Some(0.75), 270),
            (Some(0.5), 180),
            (Some(0.25), 90),
            (Some(0.2), 72),
            (Some(0.02), 72),
            (Some(0.0), 72),
            (Some(-0.1), 72),
            (Some(1.2), 360),
            (None, 360),
        ] {
            assert_eq!(filament_degrees(left), degrees, "{left:?}");
        }
    }

    /// At each hour, halfway between the hub and the rim: the filament up to where it ends, and the surface after it.
    #[test]
    fn the_filament_goes_round_from_noon_without_a_seam_when_full() {
        for scale in [1.0, 0.5625] {
            for color in [0xd03030, 0xf0f0f0, 0x101010] {
                let r = 31.0 * scale;
                let drawn = |left: Option<f32>| {
                    let look = SpoolLook {
                        r,
                        look: Color::hex(color).into(),
                        loaded: false,
                        degrees: filament_degrees(left),
                        ..spool(scale)
                    };
                    let bounds = Step::Spool(look).bounds(&Fonts::new());
                    let pixels = pixels(&Step::Spool(look), bounds);
                    move |degrees: f32, out: f32| {
                        let (sin, cos) = degrees.to_radians().sin_cos();
                        let (x, y) = ((look.cx + out * sin).floor() as i32, (look.cy - out * cos).floor() as i32);
                        pixels[((y - bounds.y) * bounds.w + x - bounds.x) as usize]
                    }
                };
                let surface = pixels(
                    &Step::Box { r: Rect::new(0.0, 0.0, 4.0, 4.0), radius: 0.0, fill: spool(1.0).surface, ring: None },
                    IRect::new(1, 1, 1, 1),
                )[0];
                for (left, end) in
                    [(Some(0.75), 270.0), (Some(0.5), 180.0), (Some(0.25), 90.0), (Some(0.2), 72.0), (Some(0.0), 72.0)]
                {
                    let at = drawn(left);
                    for degrees in (0..12).map(|hour| hour as f32 * 30.0 + 20.0) {
                        let filled = at(degrees, r * 0.66) != surface;
                        assert_eq!(filled, degrees < end, "{left:?} at {degrees} of {color:06x} at {scale}");
                    }
                }
                // Full is the same whether that's known or not, and noon looks like the rest of the ring.
                let (full, unknown) = (drawn(Some(1.0)), drawn(None));
                for degrees in 0..360 {
                    assert_eq!(full(degrees as f32, r * 0.66), unknown(degrees as f32, r * 0.66));
                }
                let near =
                    |a: u32, b: u32| a.to_le_bytes().iter().zip(b.to_le_bytes()).all(|(a, b)| a.abs_diff(b) < 24);
                for out in [r * 0.5, r * 0.66, r * 0.8] {
                    assert!(near(full(359.0, out), full(352.0, out)) && near(full(1.0, out), full(8.0, out)));
                }
            }
        }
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
            for (r, left) in [(12.0, 1.0), (24.0, 1.0), (33.0, 1.0), (12.0, 0.02), (24.0, 0.4), (33.0, 0.5)] {
                let look = SpoolLook {
                    cx: 100.0 + i as f32 * 0.3,
                    cy: 60.25,
                    r,
                    look: color.into(),
                    present,
                    loaded,
                    degrees: filament_degrees(Some(left)),
                    ..spool(1.0)
                };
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
    fn a_spool_shows_every_color_from_rim_to_hub_as_vo_ui_draws_it() {
        let (red, blue) = (Color::hex(0xd00000), Color::hex(0x0000d0));
        let seen = |gradient: bool, degrees: u16| {
            let s = SpoolLook { r: 60.0, look: Look::new([red, blue], gradient), loaded: false, degrees, ..spool(1.0) };
            let bounds = Step::Spool(s).bounds(&Fonts::new());
            let pixels = pixels(&Step::Spool(s), bounds);
            // Along a line from the hub to the rim, just after noon, where even an emptied spool has filament.
            let along: Vec<(u32, u32)> = (26..56)
                .map(|at| {
                    let (x, y) = (s.cx as i32 + 3 - bounds.x, s.cy as i32 - at - bounds.y);
                    let px = pixels[(y * bounds.w + x) as usize];
                    (px >> 16 & 0xff, px & 0xff)
                })
                .collect();
            along
        };
        for degrees in [360, 72] {
            let split = seen(false, degrees);
            assert!(split[..12].iter().all(|(r, b)| b > r) && split[18..].iter().all(|(r, b)| r > b), "{split:?}");
            // A blend has both colors about halfway, which colors side by side never do.
            let mixed = |v: &[(u32, u32)]| v.iter().filter(|(r, b)| r.abs_diff(*b) < 60).count();
            let blend = seen(true, degrees);
            assert!(blend[0].1 > blend[0].0 && blend[29].0 > blend[29].1, "{blend:?}");
            assert!(mixed(&blend) > 4 && mixed(&split) <= 2, "{blend:?} {split:?}");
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
