//! A canvas over one region of the upright 800x480 screen. Drawing calls take screen coordinates; whatever falls
//! outside the region is cut off, so drawing a frame region by region gives the same pixels as drawing it whole.
//!
//! A pixel is blue, green, red, and 255 in memory, the printers' framebuffers' order, so a finished region goes to
//! the panel without converting it.

use crate::gfx::color::Color;
use crate::gfx::geom::{IRect, Rect};
use crate::gfx::icons::{Icons, Mask};
use crate::gfx::image::Image;
use crate::gfx::text::{Fonts, TextStyle};
use std::rc::Rc;

/// Cached layers kept at most; a screen has a few spools.
const LAYER_LIMIT: usize = 48;
/// Still pictures kept at most: the Spools screensaver shows eight spools at a time.
const STILL_LIMIT: usize = 16;

/// The kept coverage buffer ([`Icons::coverage`]), `n` long and zeroed. Shapes take it one at a time.
fn coverage(icons: &Icons, n: usize) -> std::cell::RefMut<'_, Vec<f32>> {
    let mut cov = icons.coverage.borrow_mut();
    cov.clear();
    // A rare large shape's room isn't held for good.
    if cov.capacity() > COVERAGE_KEPT.max(n) {
        cov.shrink_to(COVERAGE_KEPT.max(n));
    }
    cov.resize(n, 0.0);
    cov
}

/// The coverage buffer's room kept: a Box spool's circle, about 130 px square.
const COVERAGE_KEPT: usize = 16 * 1024;

pub struct Canvas<'a> {
    data: &'a mut [u32],
    region: IRect,
    pub fonts: &'a Fonts,
    pub icons: &'a Icons,
    /// What circles and highlights are cut to ([`Canvas::within`]).
    part: Option<Wedge>,
}

/// A rounded rectangle measured pixel by pixel: which pixels it covers whole, and how much of the others.
struct RoundedRect {
    r: Rect,
    /// Top-left, top-right, bottom-right, bottom-left, each at most half the shorter side.
    radii: [f32; 4],
    cx: f32,
    cy: f32,
}

impl RoundedRect {
    fn new(r: Rect, radii: [f32; 4]) -> RoundedRect {
        let limit = r.w.min(r.h) / 2.0;
        RoundedRect { r, radii: radii.map(|v| v.clamp(0.0, limit)), cx: r.center_x(), cy: r.center_y() }
    }

    /// The pixels of row `py` it covers whole, as `[start, end)`; empty when none.
    fn solid_span(&self, py: i32) -> (i32, i32) {
        let (top, bottom) = (py as f32, py as f32 + 1.0);
        if top < self.r.y || bottom > self.r.bottom() {
            return (0, 0);
        }
        self.straight_span(py)
    }

    /// The pixels of row `py` clear of the corners, as `[start, end)`: their coverage depends on the row alone.
    fn straight_span(&self, py: i32) -> (i32, i32) {
        let (top, bottom) = (py as f32, py as f32 + 1.0);
        let [tl, tr, br, bl] = self.radii;
        let near_top = |radius: f32| top < self.r.y + radius;
        let near_bottom = |radius: f32| bottom > self.r.bottom() - radius;
        let left = if near_top(tl) { tl } else { 0.0 }.max(if near_bottom(bl) { bl } else { 0.0 });
        let right = if near_top(tr) { tr } else { 0.0 }.max(if near_bottom(br) { br } else { 0.0 });
        let (a, b) = ((self.r.x + left).ceil() as i32, (self.r.right() - right).floor() as i32);
        if a < b {
            (a, b)
        } else {
            (0, 0)
        }
    }

    /// Whether row `py` lies whole inside it, clear of every corner, where each pixel's coverage depends only on its
    /// column and on which half of the box the row is in.
    fn middle(&self, py: i32) -> bool {
        let [tl, tr, br, bl] = self.radii;
        py as f32 >= self.r.y + tl.max(tr) && py as f32 + 1.0 <= self.r.bottom() - bl.max(br)
    }

    /// Whether row `py`'s pixel centres are in its upper half, which takes the top corners' radii.
    fn upper(&self, py: i32) -> bool {
        py as f32 + 0.5 < self.cy
    }

    /// Of row `py`, the pixels it certainly covers whole, as `[start, end)`, and the span outside which it certainly
    /// covers none, from where the row crosses each side's corner arc: two square roots a side. Each bound keeps a
    /// pixel's margin, so a pixel near an arc is always left to [`RoundedRect::coverage`].
    fn row_bounds(&self, py: i32) -> ((i32, i32), (i32, i32)) {
        let y = py as f32 + 0.5;
        let [tl, tr, br, bl] = self.radii;
        let (left, right) = if y < self.cy { (tl, tr) } else { (bl, br) };
        // For a side's radius: how far past the straight edge's end (`qx` in `coverage`) a pixel centre on this row is
        // still covered whole, and still covered at all. None when no pixel of that half is.
        let reach = |radius: f32| {
            let qy = (y - self.cy).abs() - (self.r.h / 2.0 - radius);
            let (inside, outside) = (radius - 0.5, radius + 0.5);
            let whole = match qy {
                q if q > inside => None,
                q if q <= 0.0 => Some(inside),
                q => Some((inside * inside - q * q).sqrt()),
            };
            let any = match qy {
                q if q >= outside => None,
                q if q <= 0.0 => Some(outside),
                q => Some((outside * outside - q * q).sqrt()),
            };
            (whole, any)
        };
        let ((left_whole, left_any), (right_whole, right_any)) = (reach(left), reach(right));
        // Where each side's straight edge ends; a pixel centre at x is `qx` = start - x past the left one.
        let start = self.cx - (self.r.w / 2.0 - left);
        let end = self.cx + (self.r.w / 2.0 - right);
        // The first pixel whose centre is in the right half.
        let half = (self.cx - 0.5).ceil() as i32;
        let whole = match (left_whole, right_whole) {
            (Some(l), Some(r)) => ((start - l + 0.5).ceil() as i32, (end + r - 1.5).floor() as i32 + 1),
            _ => (0, 0),
        };
        let any = (
            left_any.map_or(half, |l| (start - l - 1.5).floor() as i32 + 1),
            right_any.map_or(half, |r| (end + r + 0.5).ceil() as i32),
        );
        (whole, any)
    }

    /// How much of pixel (px, py) it covers, 0 to 1, from the distance of the pixel's centre to its edge.
    #[inline]
    fn coverage(&self, px: i32, py: i32) -> f32 {
        let (x, y) = (px as f32 + 0.5, py as f32 + 0.5);
        let [tl, tr, br, bl] = self.radii;
        let radius = match (x < self.cx, y < self.cy) {
            (true, true) => tl,
            (false, true) => tr,
            (false, false) => br,
            (true, false) => bl,
        };
        let qx = (x - self.cx).abs() - (self.r.w / 2.0 - radius);
        let qy = (y - self.cy).abs() - (self.r.h / 2.0 - radius);
        if qx <= 0.0 || qy <= 0.0 {
            // Beside a straight edge: the distance is to that edge.
            return (0.5 + radius - qx.max(qy)).clamp(0.0, 1.0);
        }
        // In a corner: by the distance to the arc's centre, worked out only near the arc.
        let d2 = qx * qx + qy * qy;
        let (inside, outside) = ((radius - 0.5).max(0.0), radius + 0.5);
        if d2 <= inside * inside {
            1.0
        } else if d2 >= outside * outside {
            0.0
        } else {
            (outside - d2.sqrt()).clamp(0.0, 1.0)
        }
    }
}

/// An opaque pixel as the canvas stores it: B, G, R, 255 bytes in memory.
#[inline]
fn pack(c: Color) -> u32 {
    u32::from_ne_bytes([c.b, c.g, c.r, 255])
}

/// Sets every pixel of `span` to `px`, eight pixels a store. The program is optimized for size when it's linked, which
/// leaves `[u32]::fill` storing one pixel at a time, three cycles a pixel on the printers' cores.
#[inline]
pub fn fill_span(span: &mut [u32], px: u32) {
    #[cfg(target_arch = "aarch64")]
    {
        use std::arch::aarch64::{vdupq_n_u32, vst1q_u32};
        let mut chunks = span.chunks_exact_mut(8);
        // SAFETY: NEON is part of every aarch64 core; each store writes four u32s inside an eight-u32 chunk.
        unsafe {
            let v = vdupq_n_u32(px);
            for c in &mut chunks {
                vst1q_u32(c.as_mut_ptr(), v);
                vst1q_u32(c.as_mut_ptr().add(4), v);
            }
        }
        chunks.into_remainder().iter_mut().for_each(|p| *p = px);
    }
    #[cfg(not(target_arch = "aarch64"))]
    span.fill(px);
}

/// `src` (an opaque packed color) over the opaque `dst` at alpha `a` (0 to 255), two channels at a time.
#[inline]
fn blend(dst: u32, src: u32, a: u32) -> u32 {
    let ia = 255 - a;
    let rb = (src & 0x00ff_00ff) * a + (dst & 0x00ff_00ff) * ia + 0x0080_0080;
    let g = ((src >> 8) & 0xff) * a + ((dst >> 8) & 0xff) * ia + 0x80;
    let rb = ((rb + ((rb >> 8) & 0x00ff_00ff)) >> 8) & 0x00ff_00ff;
    let g = ((g + (g >> 8)) >> 8) & 0xff;
    0xff00_0000 | rb | g << 8
}

/// [`blend`] over a whole span at one alpha, four pixels a step on aarch64: the dim behind every dialog blends the whole
/// panel, and one pixel at a time is about three times as slow there. Gives the same bytes as [`blend`].
#[inline]
fn blend_span(span: &mut [u32], src: u32, a: u32) {
    #[cfg(target_arch = "aarch64")]
    {
        use std::arch::aarch64::*;
        let mut chunks = span.chunks_exact_mut(4);
        // SAFETY: NEON is part of every aarch64 core; each load and store covers the four u32s of a four-u32 chunk.
        unsafe {
            let s = vreinterpretq_u8_u32(vdupq_n_u32(src));
            // src * a + 128 for each byte, worked out once; each channel then adds dst * (255 - a), which stays below
            // 65,536, and (v + (v >> 8)) >> 8 is `blend`'s rounding, taken as the high byte of a narrowing add.
            let lo_s = vmlal_u8(vdupq_n_u16(128), vget_low_u8(s), vdup_n_u8(a as u8));
            let hi_s = vmlal_u8(vdupq_n_u16(128), vget_high_u8(s), vdup_n_u8(a as u8));
            let ia = vdup_n_u8((255 - a) as u8);
            let opaque = vdupq_n_u32(0xff00_0000);
            for c in &mut chunks {
                let d = vreinterpretq_u8_u32(vld1q_u32(c.as_ptr()));
                let lo = vmlal_u8(lo_s, vget_low_u8(d), ia);
                let hi = vmlal_u8(hi_s, vget_high_u8(d), ia);
                let lo = vaddhn_u16(lo, vshrq_n_u16(lo, 8));
                let hi = vaddhn_u16(hi, vshrq_n_u16(hi, 8));
                let out = vorrq_u32(vreinterpretq_u32_u8(vcombine_u8(lo, hi)), opaque);
                vst1q_u32(c.as_mut_ptr(), out);
            }
        }
        chunks.into_remainder().iter_mut().for_each(|p| *p = blend(*p, src, a));
    }
    #[cfg(not(target_arch = "aarch64"))]
    span.iter_mut().for_each(|p| *p = blend(*p, src, a));
}

/// `src` (an opaque packed color at alpha `ca`) through a row of coverage bytes onto the opaque pixels of `to`: each
/// pixel blended at `c * ca / 255`, as [`blend`] does it. On aarch64, four pixels a step where any is covered: text
/// is drawn this way, and the Clock screensaver's big digits are most of what it draws. Gives the same bytes as a
/// pixel at a time, since every pixel the canvas holds is opaque.
#[inline]
fn blend_mask(to: &mut [u32], from: &[u8], src: u32, ca: u32) {
    let one = |p: &mut u32, c: u8| match (c, ca) {
        (0, _) => {}
        (255, 255) => *p = src,
        _ => *p = blend(*p, src, (c as u32 * ca + 127) / 255),
    };
    #[cfg(target_arch = "aarch64")]
    {
        use std::arch::aarch64::*;
        let mut to_chunks = to.chunks_exact_mut(4);
        let mut from_chunks = from.chunks_exact(4);
        // SAFETY: NEON is part of every aarch64 core; each load and store covers the four u32s of a four-u32 chunk.
        unsafe {
            let s = vreinterpretq_u8_u32(vdupq_n_u32(src));
            let (s_lo, s_hi) = (vget_low_u8(s), vget_high_u8(s));
            let (round, opaque, full) = (vdupq_n_u16(128), vdupq_n_u32(0xff00_0000), vdup_n_u8(255));
            for (p, c) in (&mut to_chunks).zip(&mut from_chunks) {
                let cov = u32::from_ne_bytes([c[0], c[1], c[2], c[3]]);
                if cov == 0 {
                    continue;
                }
                let alpha = |c: u8| if ca == 255 { c as u32 } else { (c as u32 * ca + 127) / 255 };
                // Each pixel's alpha in all four of its bytes.
                let a = [alpha(c[0]), alpha(c[1]), alpha(c[2]), alpha(c[3])].map(|a| a * 0x0101_0101);
                let a = vreinterpretq_u8_u32(vld1q_u32(a.as_ptr()));
                let (a_lo, a_hi) = (vget_low_u8(a), vget_high_u8(a));
                let d = vreinterpretq_u8_u32(vld1q_u32(p.as_ptr()));
                let lo = vmlal_u8(vmlal_u8(round, s_lo, a_lo), vget_low_u8(d), vsub_u8(full, a_lo));
                let hi = vmlal_u8(vmlal_u8(round, s_hi, a_hi), vget_high_u8(d), vsub_u8(full, a_hi));
                let lo = vaddhn_u16(lo, vshrq_n_u16(lo, 8));
                let hi = vaddhn_u16(hi, vshrq_n_u16(hi, 8));
                let out = vorrq_u32(vreinterpretq_u32_u8(vcombine_u8(lo, hi)), opaque);
                vst1q_u32(p.as_mut_ptr(), out);
            }
        }
        let (to, from) = (to_chunks.into_remainder(), from_chunks.remainder());
        to.iter_mut().zip(from).for_each(|(p, &c)| one(p, c));
    }
    #[cfg(not(target_arch = "aarch64"))]
    to.iter_mut().zip(from).for_each(|(p, &c)| one(p, c));
}

/// A premultiplied `src` scaled by `k` (0 to 256) over the opaque `dst`.
#[inline]
fn over(dst: u32, src: u32, k: u32) -> u32 {
    let sa = ((src >> 24) * k) >> 8;
    if sa == 0 {
        return dst;
    }
    let ia = 255 - sa;
    let scale = |shift: u32| {
        let s = (((src >> shift) & 0xff) * k) >> 8;
        let d = (dst >> shift) & 0xff;
        let v = d * ia + 128;
        (s + ((v + (v >> 8)) >> 8)).min(255)
    };
    0xff00_0000 | scale(0) | scale(8) << 8 | scale(16) << 16
}

/// The runs [`shade_row`] gives a row between a box's corners, kept without allocating: the C library's allocator
/// costs about a microsecond on the printers' cores, and a box is drawn once for each band it crosses.
struct Runs {
    len: usize,
    runs: [(i32, i32, u32); 16],
}

impl Runs {
    /// The row's runs, or None when there are more than it holds.
    fn of(shape: &RoundedRect, hole: Option<&RoundedRect>, py: i32, area: IRect, ca: u32) -> Option<Runs> {
        let mut out = Runs { len: 0, runs: [(0, 0, 0); 16] };
        let mut fits = true;
        shade_row(shape, hole, py, area, ca, |a, b, alpha| match out.runs.get_mut(out.len) {
            Some(slot) => {
                *slot = (a, b, alpha);
                out.len += 1;
            }
            None => fits = false,
        });
        fits.then_some(out)
    }

    fn iter(&self) -> impl Iterator<Item = &(i32, i32, u32)> {
        self.runs[..self.len].iter()
    }
}

/// Row `py` of a rounded rectangle less an optional hole, in `area`, as runs of pixels `[start, end)` and the alpha
/// (0 to 255) each is blended at: pixels covered whole at `ca`, pixels where both shapes' edges run straight at one
/// coverage worked out once, and each pixel near an edge or arc at its own.
fn shade_row(
    shape: &RoundedRect,
    hole: Option<&RoundedRect>,
    py: i32,
    area: IRect,
    ca: u32,
    mut emit: impl FnMut(i32, i32, u32),
) {
    let (whole, any) = shape.row_bounds(py);
    let (hole_whole, hole_any) = hole.map_or(((0, 0), (0, 0)), |h| h.row_bounds(py));
    let mut flat = shape.straight_span(py);
    if let Some(h) = hole {
        let (a, b) = h.straight_span(py);
        flat = (flat.0.max(a), flat.1.min(b));
    }
    let flat_alpha = if flat.0 < flat.1 {
        let mut c = shape.coverage(flat.0, py);
        if let Some(h) = hole {
            c = (c - h.coverage(flat.0, py)).max(0.0);
        }
        (c * ca as f32 + 0.5) as u32
    } else {
        0
    };
    let within = |x: i32, (a, b): (i32, i32)| x >= a && x < b;
    let edges = [whole.0, whole.1, hole_whole.0, hole_whole.1, hole_any.0, hole_any.1, flat.0, flat.1];
    let (mut x, end) = (area.x.max(any.0), area.right().min(any.1));
    while x < end {
        let next = edges.iter().copied().filter(|&e| e > x).fold(end, i32::min);
        if within(x, hole_whole) {
            // Inside the hole: nothing.
        } else if within(x, whole) && !within(x, hole_any) {
            emit(x, next, ca);
        } else if within(x, flat) {
            emit(x, next, flat_alpha);
        } else {
            for p in x..next {
                let mut cov = shape.coverage(p, py);
                if let Some(h) = hole {
                    cov = (cov - h.coverage(p, py)).max(0.0);
                }
                if cov > 0.0 {
                    emit(p, p + 1, (cov * ca as f32 + 0.5) as u32);
                }
            }
        }
        x = next;
    }
}

/// How far off the screen's origin a polygon is worked out, either way. Past it, no panel shows it.
const POLYGON_REACH: f32 = 4096.0;

/// Adds one edge of a polygon, from (ax, ay) to (bx, by), to pixel row `py`'s running areas: once they are summed from
/// the left, each pixel holds the area the edges left of it and through it enclose there. `row` starts at column
/// `left` and has two columns more than the polygon.
fn add_edge(row: &mut [f32], left: f32, py: f32, (ax, ay): (f32, f32), (bx, by): (f32, f32)) {
    let (top, bottom) = (ay.min(by).max(py), ay.max(by).min(py + 1.0));
    if top >= bottom {
        return;
    }
    let last = (row.len() - 2) as f32;
    let slope = (bx - ax) / (by - ay);
    let column = |y: f32| (ax + (y - ay) * slope - left).max(0.0).min(last);
    let (x0, x1) = (column(top), column(bottom));
    let (x0, x1) = (x0.min(x1), x0.max(x1));
    // How much of the row's height it crosses, up or down.
    let height = if by > ay { bottom - top } else { top - bottom };
    let (first, end) = (x0 as usize, x1.ceil() as usize);
    if end <= first + 1 {
        let right = height * ((x0 + x1) / 2.0 - first as f32);
        row[first] += height - right;
        row[first + 1] += right;
        return;
    }
    // It crosses several pixels: each takes the area left of it so far, less what the pixels before took.
    let per_px = height / (x1 - x0);
    let mut before = 0.0;
    let mut covered = 0.0;
    for (i, slot) in row[first..=end].iter_mut().enumerate() {
        let (from, to) = ((first + i) as f32, (first + i + 1) as f32);
        let (enter, leave) = (x0.max(from), x1.min(to));
        // The edge's height inside this pixel counts from where it runs, and the height before it counts whole.
        let area = if leave > enter {
            let inside = per_px * (leave - enter);
            let area = before + inside * (to - (enter + leave) / 2.0);
            before += inside;
            area
        } else {
            height
        };
        *slot += area - covered;
        covered = area;
    }
}

/// A slice of the plane from noon at a centre clockwise to `end`, its edges smooth.
#[derive(Clone, Copy)]
pub struct Wedge {
    cx: f32,
    cy: f32,
    /// The direction of the edge it ends at, one long.
    pub end: (f32, f32),
    /// It reaches past 6 o'clock.
    more: bool,
}

impl Wedge {
    pub fn new(cx: f32, cy: f32, degrees: f32) -> Wedge {
        let (sin, cos) = degrees.to_radians().sin_cos();
        Wedge { cx, cy, end: (sin, -cos), more: degrees > 180.0 }
    }

    /// How much of the pixel centred at (x, y) it covers, from the distances to its two edges.
    #[inline]
    fn coverage(&self, x: f32, y: f32) -> f32 {
        let (dx, dy) = (x - self.cx, y - self.cy);
        // Right of noon, and before the end.
        let (after, before) = (dx, dx * self.end.1 - dy * self.end.0);
        let inside = if self.more { after.max(before) } else { after.min(before) };
        (inside + 0.5).clamp(0.0, 1.0)
    }
}

impl<'a> Canvas<'a> {
    /// A canvas drawing `region` of the screen into `data`, `region.w * region.h` pixels.
    pub fn new(data: &'a mut [u32], region: IRect, fonts: &'a Fonts, icons: &'a Icons) -> Canvas<'a> {
        assert_eq!(data.len() as i64, region.area(), "canvas buffer matches its region");
        Canvas { data, region, fonts, icons, part: None }
    }

    pub fn region(&self) -> IRect {
        self.region
    }

    /// The pixels, row by row, as packed u32s.
    fn pixels(&mut self) -> &mut [u32] {
        self.data
    }

    pub fn clear(&mut self, color: Color) {
        let px = pack(color);
        fill_span(self.pixels(), px);
    }

    /// A rectangle in one color, its edges anti-aliased.
    pub fn fill_rect(&mut self, r: Rect, color: Color) {
        self.shade_rrect(r, [0.0; 4], None, color);
    }

    /// A rounded rectangle in one color.
    pub fn fill_rrect(&mut self, r: Rect, radius: f32, color: Color) {
        self.shade_rrect(r, [radius; 4], None, color);
    }

    /// The band between two rounded rectangles, as a CSS border or a `box-shadow` spread draws it.
    pub fn fill_band(&mut self, outer: Rect, outer_radius: f32, inner: Rect, inner_radius: f32, color: Color) {
        self.shade_rrect(outer, [outer_radius; 4], Some((inner, [inner_radius.max(0.0); 4])), color);
    }

    /// Fills a rounded rectangle, less a rounded hole when given, by each pixel's coverage. Pixels certainly covered
    /// whole or not at all, and runs of pixels that share a coverage, are filled without working it out a pixel at a
    /// time, and the rows between the corners are worked out once for the whole box, so a box costs little more than
    /// its pixels.
    fn shade_rrect(&mut self, r: Rect, radii: [f32; 4], hole: Option<(Rect, [f32; 4])>, color: Color) {
        if color.a == 0 || r.w <= 0.0 || r.h <= 0.0 {
            return;
        }
        let shape = RoundedRect::new(r, radii);
        let hole = hole.filter(|(h, _)| h.w > 0.0 && h.h > 0.0).map(|(h, radii)| RoundedRect::new(h, radii));
        let area = r.outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let src = pack(color);
        let ca = color.a as u32;
        let px = self.pixels();
        // The runs of a row between the corners, and which halves of the box and the hole they were worked out in.
        let mut middle: Option<((bool, bool), Option<Runs>)> = None;
        for py in area.y..area.bottom() {
            let row = &mut px[(py - oy) as usize * stride..][..stride];
            let mut paint = |a: i32, b: i32, alpha: u32| {
                let span = &mut row[(a - ox) as usize..(b - ox) as usize];
                match alpha {
                    0 => {}
                    255 => fill_span(span, src),
                    a => blend_span(span, src, a),
                }
            };
            if shape.middle(py) && hole.as_ref().is_none_or(|h| h.middle(py)) {
                let key = (shape.upper(py), hole.as_ref().is_some_and(|h| h.upper(py)));
                if middle.as_ref().is_none_or(|(k, _)| *k != key) {
                    middle = Some((key, Runs::of(&shape, hole.as_ref(), py, area, ca)));
                }
                match &middle {
                    Some((_, Some(runs))) => runs.iter().for_each(|&(a, b, alpha)| paint(a, b, alpha)),
                    _ => shade_row(&shape, hole.as_ref(), py, area, ca, paint),
                }
            } else {
                shade_row(&shape, hole.as_ref(), py, area, ca, paint);
            }
        }
    }

    /// Cuts the circles and highlights `draw` draws to `part`, when there is one.
    pub fn within(&mut self, part: Option<Wedge>, draw: impl FnOnce(&mut Canvas)) {
        self.part = part;
        draw(self);
        self.part = None;
    }

    /// Blends a coverage buffer covering `area` (row by row, 0 to 1) in one color.
    fn blend_coverage(&mut self, area: IRect, cov: &[f32], color: Color) {
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let (src, ca) = (pack(color), color.a as f32);
        let part = self.part;
        let px = self.pixels();
        for y in 0..area.h as usize {
            // The region origin can be negative, so subtract it before widening.
            let row = &mut px[((area.y - oy) as usize + y) * stride + (area.x - ox) as usize..][..area.w as usize];
            for (x, (p, c)) in row.iter_mut().zip(&cov[y * area.w as usize..][..area.w as usize]).enumerate() {
                if *c > 0.0 {
                    let at = |w: Wedge| w.coverage((area.x + x as i32) as f32 + 0.5, (area.y + y as i32) as f32 + 0.5);
                    *p = blend(*p, src, (c * part.map_or(1.0, at) * ca + 0.5) as u32);
                }
            }
        }
    }

    /// A line through `points`, `width` wide with round joins and ends, dashed (on, off) along its length when
    /// given. Each pixel takes its distance to the nearest segment, so joins never draw twice.
    pub fn polyline(&mut self, points: &[(f32, f32)], width: f32, color: Color, dash: Option<(f32, f32)>) {
        if points.len() < 2 || color.a == 0 {
            return;
        }
        let half = width / 2.0;
        let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for &(x, y) in points {
            x0 = x0.min(x);
            y0 = y0.min(y);
            x1 = x1.max(x);
            y1 = y1.max(y);
        }
        let area = Rect::new(x0, y0, x1 - x0, y1 - y0).inset(-(half + 1.0)).outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let icons = self.icons;
        let mut cov = coverage(icons, (area.w * area.h) as usize);
        let (inner, outer) = ((half - 0.5).max(0.0), half + 0.5);
        let mut along = 0.0;
        for pair in points.windows(2) {
            let ((ax, ay), (bx, by)) = (pair[0], pair[1]);
            let (dx, dy) = (bx - ax, by - ay);
            let len2 = dx * dx + dy * dy;
            let len = len2.sqrt();
            let inv = if len2 > 0.0 { 1.0 / len2 } else { 0.0 };
            let seg =
                Rect::new(ax.min(bx), ay.min(by), dx.abs(), dy.abs()).inset(-(half + 1.0)).outer().intersect(&area);
            for py in seg.y..seg.bottom() {
                let y = py as f32 + 0.5;
                let line = &mut cov[((py - area.y) * area.w) as usize..][..area.w as usize];
                // Only where the row passes near the segment, a pixel more each way: a steep line's box is mostly empty.
                let (mut from, mut to) = (seg.x, seg.right());
                if dy != 0.0 {
                    let (middle, near) = (ax + (y - ay) * dx / dy, outer * len / dy.abs());
                    (from, to) =
                        (from.max((middle - near).floor() as i32 - 1), to.min((middle + near).ceil() as i32 + 1));
                }
                for px in from..to {
                    let x = px as f32 + 0.5;
                    let t = (((x - ax) * dx + (y - ay) * dy) * inv).clamp(0.0, 1.0);
                    let (qx, qy) = (ax + t * dx - x, ay + t * dy - y);
                    let d2 = qx * qx + qy * qy;
                    if d2 >= outer * outer {
                        continue;
                    }
                    let mut c = if d2 <= inner * inner { 1.0 } else { outer - d2.sqrt() };
                    if let Some((on, off)) = dash {
                        if (along + t * len).rem_euclid(on + off) >= on {
                            c = 0.0;
                        }
                    }
                    let slot = &mut line[(px - area.x) as usize];
                    if c > *slot {
                        *slot = c;
                    }
                }
            }
            along += len;
        }
        self.blend_coverage(area, &cov, color);
    }

    /// A closed shape through `points` in one color, by how much of each pixel it covers; what it goes round twice is
    /// left out (SVG's `evenodd`). Each row is summed from the shape's own left edge, wherever the region starts, so a
    /// part of it draws as the whole does.
    pub fn polygon(&mut self, points: &[(f32, f32)], color: Color) {
        let Some(&end) = points.last() else { return };
        if color.a == 0 || points.iter().any(|(x, y)| !x.is_finite() || !y.is_finite()) {
            return;
        }
        let (mut x0, mut y0, mut x1, mut y1) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
        for &(x, y) in points {
            (x0, y0, x1, y1) = (x0.min(x), y0.min(y), x1.max(x), y1.max(y));
        }
        let reach = |v: f32| v.clamp(-POLYGON_REACH, POLYGON_REACH);
        let shape = Rect::new(reach(x0), reach(y0), reach(x1) - reach(x0), reach(y1) - reach(y0)).outer();
        let area = shape.intersect(&self.region);
        if area.is_empty() {
            return;
        }
        let icons = self.icons;
        let (width, size) = (shape.w as usize + 2, (area.w * area.h) as usize);
        let mut buffer = coverage(icons, size + width);
        let (cov, row) = buffer.split_at_mut(size);
        let skip = (area.x - shape.x) as usize;
        for (py, line) in (area.y..).zip(cov.chunks_exact_mut(area.w as usize)) {
            row.fill(0.0);
            let mut from = end;
            for &to in points {
                add_edge(row, shape.x as f32, py as f32, from, to);
                from = to;
            }
            let mut sum: f32 = row[..skip].iter().sum();
            for (c, step) in line.iter_mut().zip(&row[skip..]) {
                sum += step;
                // Once round is 1, twice 0 again.
                *c = (sum - 2.0 * (sum / 2.0).round()).abs();
            }
        }
        self.blend_coverage(area, cov, color);
    }

    /// The area between a line through `points`, each right of the one before, and `floor` below it, in a color that fades
    /// from the line's highest point down to almost nothing at the floor. Worked out from each pixel's place, so a part
    /// of it draws as the whole does.
    pub fn fade_under(&mut self, points: &[(f32, f32)], floor: f32, color: Color) {
        let (Some(first), Some(last)) = (points.first(), points.last()) else { return };
        let top = points.iter().fold(f32::MAX, |top, p| top.min(p.1));
        let area = Rect::new(first.0, top, last.0 - first.0, floor - top).outer().intersect(&self.region);
        if points.len() < 2 || floor <= top || area.is_empty() {
            return;
        }
        let icons = self.icons;
        let mut cov = coverage(icons, (area.w * area.h) as usize);
        let mut at = 1;
        for px in area.x..area.right() {
            let x = px as f32 + 0.5;
            let across = (last.0.min(x + 0.5) - first.0.max(x - 0.5)).clamp(0.0, 1.0);
            while at < points.len() - 1 && points[at].0 < x {
                at += 1;
            }
            let ((x0, y0), (x1, y1)) = (points[at - 1], points[at]);
            let share = if x1 > x0 { ((x - x0) / (x1 - x0)).clamp(0.0, 1.0) } else { 1.0 };
            let line = y0 + (y1 - y0) * share;
            for py in area.y..area.bottom() {
                let y = py as f32;
                let down = (floor.min(y + 1.0) - line.max(y)).clamp(0.0, 1.0);
                let fade = 1.0 - 0.93 * ((y + 0.5 - top) / (floor - top)).clamp(0.0, 1.0);
                cov[((py - area.y) * area.w + px - area.x) as usize] = across * down * fade;
            }
        }
        self.blend_coverage(area, &cov, color);
    }

    /// A circle, filled and/or stroked `width` wide on its edge, the stroke dashed (on, off) around it from its
    /// rightmost point clockwise, as SVG dashes a circle.
    pub fn circle(
        &mut self,
        cx: f32,
        cy: f32,
        r: f32,
        fill: Option<Color>,
        stroke: Option<(Color, f32, Option<(f32, f32)>)>,
    ) {
        let reach = r + stroke.map_or(0.0, |(_, w, _)| w / 2.0) + 1.0;
        let area = Rect::new(cx - reach, cy - reach, 2.0 * reach, 2.0 * reach).outer().intersect(&self.region);
        if area.is_empty() {
            return;
        }
        if let Some(color) = fill {
            let icons = self.icons;
            let mut cov = coverage(icons, (area.w * area.h) as usize);
            let (inside, outside) = ((r - 0.5).max(0.0).powi(2), (r + 0.5).powi(2));
            for py in area.y..area.bottom() {
                let dy = py as f32 + 0.5 - cy;
                for px in area.x..area.right() {
                    let dx = px as f32 + 0.5 - cx;
                    let d2 = dx * dx + dy * dy;
                    let c = if d2 <= inside {
                        1.0
                    } else if d2 >= outside {
                        0.0
                    } else {
                        r + 0.5 - d2.sqrt()
                    };
                    cov[((py - area.y) * area.w + px - area.x) as usize] = c;
                }
            }
            self.blend_coverage(area, &cov, color);
        }
        if let Some((color, width, dash)) = stroke {
            let half = width / 2.0;
            let (near, far) = ((r - half - 0.5).max(0.0).powi(2), (r + half + 0.5).powi(2));
            let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
            let (src, ca) = (pack(color), color.a as f32);
            let part = self.part;
            let pixels = self.pixels();
            for py in area.y..area.bottom() {
                let dy = py as f32 + 0.5 - cy;
                let row = &mut pixels[(py - oy) as usize * stride..][..stride];
                // Only the two ends of the row that the ring crosses, a pixel more each way.
                let across = |d2: f32| (d2 - dy * dy).max(0.0).sqrt();
                let (outer, hollow) = (across(far) + 1.0, (across(near) - 2.0).max(0.0));
                let left = ((cx - outer).floor() as i32, (cx - hollow).ceil() as i32);
                let right = (((cx + hollow).floor() as i32).max(left.1), (cx + outer).ceil() as i32);
                for (from, to) in [left, right] {
                    for px in from.max(area.x)..to.min(area.right()) {
                        let dx = px as f32 + 0.5 - cx;
                        let d2 = dx * dx + dy * dy;
                        if d2 <= near || d2 >= far {
                            continue;
                        }
                        let c = (half + 0.5 - (d2.sqrt() - r).abs()).clamp(0.0, 1.0);
                        let gap = |(on, off): (f32, f32)| {
                            (dy.atan2(dx).rem_euclid(std::f32::consts::TAU) * r).rem_euclid(on + off) >= on
                        };
                        if c > 0.0 && !dash.is_some_and(gap) {
                            let p = &mut row[(px - ox) as usize];
                            let shows = part.map_or(1.0, |w| w.coverage(px as f32 + 0.5, py as f32 + 0.5));
                            *p = blend(*p, src, (c * shows * ca + 0.5) as u32);
                        }
                    }
                }
            }
        }
    }

    /// A circle filled with white fading from `alpha` at (fx, fy) to nothing at `fade` of `gr` from it, as the
    /// spool's highlight (a radial gradient) draws it.
    pub fn highlight(&mut self, cx: f32, cy: f32, r: f32, (fx, fy, gr): (f32, f32, f32), alpha: f32, fade: f32) {
        let reach = fade * gr;
        let area = Rect::new(cx - r - 1.0, cy - r - 1.0, 2.0 * r + 2.0, 2.0 * r + 2.0).outer().intersect(&self.region);
        // Nothing shows past where it has faded.
        let area = area.intersect(&Rect::new(fx - reach, fy - reach, 2.0 * reach, 2.0 * reach).outer());
        if area.is_empty() {
            return;
        }
        let icons = self.icons;
        let mut cov = coverage(icons, (area.w * area.h) as usize);
        let reach = reach.powi(2);
        for py in area.y..area.bottom() {
            for px in area.x..area.right() {
                let (x, y) = (px as f32 + 0.5, py as f32 + 0.5);
                let f2 = (x - fx).powi(2) + (y - fy).powi(2);
                if f2 >= reach {
                    continue;
                }
                let inside = (r + 0.5 - ((x - cx).powi(2) + (y - cy).powi(2)).sqrt()).clamp(0.0, 1.0);
                let a = alpha * (1.0 - f2.sqrt() / gr / fade).clamp(0.0, 1.0);
                cov[((py - area.y) * area.w + px - area.x) as usize] = inside * a;
            }
        }
        self.blend_coverage(area, &cov, Color::WHITE);
    }

    /// Draws what `draw` draws inside `bounds` from a cached layer, made the first time by drawing it over black and
    /// over white and reading its colors and coverage from the two. For steps that take long to draw and come back
    /// unchanged, such as spools, when a screen is drawn again. `draw` draws with the box's top-left corner at the
    /// origin, so a layer is kept wherever it's placed, and a spool that scrolls by whole pixels is drawn once.
    pub fn layer(&mut self, key: u64, bounds: IRect, draw: impl Fn(&mut Canvas)) {
        if bounds.is_empty() {
            return;
        }
        let cached = self.icons.layers.borrow().get(&key).cloned();
        let image = match cached {
            Some(image) => image,
            None => {
                let n = (bounds.w * bounds.h) as usize;
                let (mut black, mut white) = (vec![0u32; n], vec![0u32; n]);
                let at = IRect::new(0, 0, bounds.w, bounds.h);
                for (buf, bg) in [(&mut black, Color::BLACK), (&mut white, Color::WHITE)] {
                    let mut c = Canvas::new(buf, at, self.fonts, self.icons);
                    c.clear(bg);
                    draw(&mut c);
                }
                let mut bgra = Vec::with_capacity(n * 4);
                for (b, w) in black.iter().zip(&white) {
                    let (b, w) = (b.to_ne_bytes(), w.to_ne_bytes());
                    // Over black a pixel is its premultiplied color; over white, that plus white times what shows.
                    let shows = (0..3).map(|c| w[c] as u32 - (b[c] as u32).min(w[c] as u32)).sum::<u32>() / 3;
                    let alpha = 255 - shows.min(255) as u8;
                    bgra.extend_from_slice(&[b[0].min(alpha), b[1].min(alpha), b[2].min(alpha), alpha]);
                }
                let image = Rc::new(Image::from_bgra(key, bounds.w as usize, bounds.h as usize, bgra));
                let mut layers = self.icons.layers.borrow_mut();
                if layers.len() >= LAYER_LIMIT {
                    layers.clear();
                }
                layers.insert(key, image.clone());
                image
            }
        };
        self.image(&image, bounds.x, bounds.y, bounds.to_rect(), [0.0; 4], 1.0);
    }

    /// Draws what `draw` draws over an opaque `background` inside `bounds`, from a picture of it kept under `key`, made
    /// the first time by drawing it with the box's top-left at the origin; `draw` gets the box's top-left corner.
    /// Shapes placed relative to that corner by whole pixels come out the same wherever the box is, so the picture
    /// is kept wherever it's drawn, and a still part that moves a whole pixel at a time, such as a spool on a
    /// drifting screensaver, is drawn once. Only for parts drawn over that background and nothing else: the picture
    /// is copied over what's there.
    pub fn still(&mut self, key: u64, bounds: IRect, background: Color, draw: impl Fn(&mut Canvas, f32, f32)) {
        if bounds.is_empty() || !bounds.intersects(&self.region) {
            return;
        }
        let cached = self.icons.stills.borrow().get(&key).cloned();
        let image = match cached {
            Some(image) => image,
            None => {
                let at = IRect::new(0, 0, bounds.w, bounds.h);
                let mut data = vec![0u32; (bounds.w * bounds.h) as usize];
                {
                    let mut c = Canvas::new(&mut data, at, self.fonts, self.icons);
                    c.clear(background);
                    draw(&mut c, 0.0, 0.0);
                }
                let bgra = bytemuck::cast_slice::<u32, u8>(&data).to_vec();
                let image = Rc::new(Image::from_bgra(key, bounds.w as usize, bounds.h as usize, bgra));
                let mut stills = self.icons.stills.borrow_mut();
                if stills.len() >= STILL_LIMIT {
                    stills.clear();
                }
                stills.insert(key, image.clone());
                image
            }
        };
        self.image(&image, bounds.x, bounds.y, bounds.to_rect(), [0.0; 4], 1.0);
    }

    /// A one-color coverage mask with its top-left corner at (x, y).
    pub fn mask(&mut self, mask: &Mask, x: i32, y: i32, color: Color) {
        self.coverage(&mask.coverage, mask.width, mask.height, x, y, color);
    }

    fn coverage(&mut self, coverage: &[u8], w: usize, h: usize, x: i32, y: i32, color: Color) {
        let target = IRect::new(x, y, w as i32, h as i32).intersect(&self.region);
        if target.is_empty() {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let (src, ca) = (pack(color), color.a as u32);
        let px = self.pixels();
        for row in target.y..target.bottom() {
            let from = &coverage[(row - y) as usize * w + (target.x - x) as usize..][..target.w as usize];
            let to = &mut px[(row - oy) as usize * stride + (target.x - ox) as usize..][..target.w as usize];
            blend_mask(to, from, src, ca);
        }
    }

    /// A line of text starting at `x` on `baseline`.
    pub fn text(&mut self, x: f32, baseline: f32, text: &str, style: &TextStyle, color: Color) {
        for g in self.fonts.layout(text, style, x, baseline) {
            let b = &g.bitmap;
            self.coverage(&b.coverage, b.width, b.height, g.x, g.y, color);
        }
    }

    /// An icon `size` pixels square with its top-left corner at (x, y), rounded to whole pixels.
    pub fn icon(&mut self, icon: crate::gfx::icons::Icon, x: f32, y: f32, size: f32, color: Color) {
        let mask = self.icons.mask(icon, size);
        self.mask(&mask, x.round() as i32, y.round() as i32, color);
    }

    /// A picture with its top-left corner at (x, y), inside `clip` with corners rounded by `radii` (top-left,
    /// top-right, bottom-right, bottom-left), at `opacity`.
    pub fn image(&mut self, image: &Image, x: i32, y: i32, clip: Rect, radii: [f32; 4], opacity: f32) {
        let shape = RoundedRect::new(clip, radii);
        let pic = IRect::new(x, y, image.width as i32, image.height as i32);
        let area = clip.outer().intersect(&pic).intersect(&self.region);
        if area.is_empty() || opacity <= 0.0 {
            return;
        }
        let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
        let src = image.bgra();
        let k_full = (opacity.clamp(0.0, 1.0) * 256.0) as u32;
        let copy = image.opaque && k_full == 256;
        let px = self.pixels();
        for py in area.y..area.bottom() {
            let solid = shape.solid_span(py);
            let from = &src[(py - y) as usize * image.width * 4..][..image.width * 4];
            let row = &mut px[(py - oy) as usize * stride..][..stride];
            // An opaque picture's solid span is copied in one block, and only the pixels either side of it blended.
            let (a, b) = (solid.0.max(area.x), solid.1.min(area.right()));
            let copied = if copy && a < b {
                let to: &mut [u8] = bytemuck::cast_slice_mut(&mut row[(a - ox) as usize..(b - ox) as usize]);
                to.copy_from_slice(&from[(a - x) as usize * 4..(b - x) as usize * 4]);
                (a, b)
            } else {
                (area.right(), area.right())
            };
            for sx in (area.x..copied.0).chain(copied.1..area.right()) {
                let k = if sx >= solid.0 && sx < solid.1 {
                    k_full
                } else {
                    (shape.coverage(sx, py) * k_full as f32) as u32
                };
                if k > 0 {
                    let p = &mut row[(sx - ox) as usize];
                    let i = (sx - x) as usize * 4;
                    *p = over(*p, u32::from_le_bytes([from[i], from[i + 1], from[i + 2], from[i + 3]]), k);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn draw(region: IRect, f: impl Fn(&mut Canvas)) -> Vec<u32> {
        let fonts = Fonts::new();
        let icons = Icons::default();
        let mut data = vec![0u32; (region.w * region.h) as usize];
        let mut c = Canvas::new(&mut data, region, &fonts, &icons);
        c.clear(Color::hex(0x0b0f15));
        f(&mut c);
        data
    }

    #[test]
    fn a_mask_blends_as_each_pixel_does() {
        let dst: Vec<u32> = (0..1003u32).map(|i| 0xff00_0000 | i.wrapping_mul(2_654_435_761)).collect();
        let cov: Vec<u8> = (0..1003u32)
            .map(|i| match i % 7 {
                0 | 1 => 0,
                2 => 255,
                _ => (i * 37 % 256) as u8,
            })
            .collect();
        for ca in [255, 254, 153, 31, 1] {
            for src in [0xff00_0000, 0xffff_ffff, 0xff12_3456, 0xfff2_b05a] {
                let want: Vec<u32> = dst
                    .iter()
                    .zip(&cov)
                    .map(|(&d, &c)| match (c, ca) {
                        (0, _) => d,
                        (255, 255) => src,
                        _ => blend(d, src, (c as u32 * ca + 127) / 255),
                    })
                    .collect();
                for len in [0, 3, 4, 9, 1003] {
                    let mut got = dst[..len].to_vec();
                    blend_mask(&mut got, &cov[..len], src, ca);
                    assert_eq!(got, want[..len], "alpha {ca}, color {src:08x}, {len} pixels");
                }
            }
        }
    }

    #[test]
    fn a_span_blends_as_each_pixel_does() {
        let dst: Vec<u32> = (0..1003u32).map(|i| i.wrapping_mul(2_654_435_761)).collect();
        for a in [1, 31, 128, 153, 200, 254] {
            for src in [0xff00_0000, 0xffff_ffff, 0xff12_3456, 0xfff2_b05a] {
                let want: Vec<u32> = dst.iter().map(|&d| blend(d, src, a)).collect();
                for len in [0, 3, 4, 7, 1003] {
                    let mut got = dst[..len].to_vec();
                    blend_span(&mut got, src, a);
                    assert_eq!(got, want[..len], "alpha {a}, color {src:08x}, {len} pixels");
                }
            }
        }
    }

    impl Canvas<'_> {
        /// Fills a rounded rectangle, less a rounded hole when given, by each pixel's coverage. Pixels well inside are
        /// filled without working out their coverage, so a box costs little more than its pixels.
        fn shade_rrect_reference(&mut self, r: Rect, radii: [f32; 4], hole: Option<(Rect, [f32; 4])>, color: Color) {
            if color.a == 0 || r.w <= 0.0 || r.h <= 0.0 {
                return;
            }
            let shape = RoundedRect::new(r, radii);
            let hole = hole.filter(|(h, _)| h.w > 0.0 && h.h > 0.0).map(|(h, radii)| RoundedRect::new(h, radii));
            let area = r.outer().intersect(&self.region);
            if area.is_empty() {
                return;
            }
            let (stride, ox, oy) = (self.region.w as usize, self.region.x, self.region.y);
            let src = pack(color);
            let ca = color.a as u32;
            let px = self.pixels();
            for py in area.y..area.bottom() {
                let row = &mut px[(py - oy) as usize * stride..][..stride];
                let solid = if hole.is_none() { shape.solid_span(py) } else { (0, 0) };
                let skip = hole.as_ref().map_or((0, 0), |h| h.solid_span(py));
                // Where both edges run straight, every pixel of the row has the same coverage: work it out once.
                let mut flat = shape.straight_span(py);
                if let Some(h) = &hole {
                    let (a, b) = h.straight_span(py);
                    flat = (flat.0.max(a), flat.1.min(b));
                }
                let flat_cov = if flat.0 < flat.1 {
                    let mut c = shape.coverage(flat.0, py);
                    if let Some(h) = &hole {
                        c = (c - h.coverage(flat.0, py)).max(0.0);
                    }
                    (c * ca as f32 + 0.5) as u32
                } else {
                    0
                };
                let mut x = area.x;
                while x < area.right() {
                    if x >= skip.0 && x < skip.1 {
                        x = skip.1;
                        continue;
                    }
                    if x >= solid.0 && x < solid.1 {
                        let end = solid.1.min(area.right());
                        let span = &mut row[(x - ox) as usize..(end - ox) as usize];
                        if ca == 255 {
                            span.fill(src);
                        } else {
                            span.iter_mut().for_each(|p| *p = blend(*p, src, ca));
                        }
                        x = end;
                        continue;
                    }
                    if x >= flat.0 && x < flat.1 {
                        let mut end = flat.1.min(area.right());
                        if skip.0 > x {
                            end = end.min(skip.0);
                        }
                        if solid.0 > x {
                            end = end.min(solid.0);
                        }
                        let span = &mut row[(x - ox) as usize..(end - ox) as usize];
                        match flat_cov {
                            0 => {}
                            255 => span.fill(src),
                            a => blend_span(span, src, a),
                        }
                        x = end;
                        continue;
                    }
                    let mut cov = shape.coverage(x, py);
                    if let Some(h) = &hole {
                        cov = (cov - h.coverage(x, py)).max(0.0);
                    }
                    if cov > 0.0 {
                        let p = &mut row[(x - ox) as usize];
                        *p = blend(*p, src, (cov * ca as f32 + 0.5) as u32);
                    }
                    x += 1;
                }
            }
        }
    }

    /// Boxes, borders, and rings at fractional positions, with every radius and alpha, cut by regions, give the same
    /// pixels as filling them the way the canvas did before rows were worked out by spans.
    #[test]
    fn rounded_boxes_match_coverage_a_pixel_at_a_time() {
        let fonts = Fonts::new();
        let icons = Icons::default();
        let mut seed = 0x2545_f491_4f6c_dd1du64;
        let mut next = move || {
            seed ^= seed << 13;
            seed ^= seed >> 7;
            seed ^= seed << 17;
            (seed >> 11) as f32 / (1u64 << 53) as f32
        };
        for case in 0..1500 {
            let region = if case % 3 == 0 { IRect::new(0, 0, 96, 80) } else { IRect::new(7, 11, 61, 37) };
            let r = Rect::new(next() * 30.0 - 4.0, next() * 25.0 - 4.0, 1.0 + next() * 70.0, 1.0 + next() * 60.0);
            let pick = |v: f32| match (v * 6.0) as u32 {
                0 => 0.0,
                1 => 0.4,
                2 => 6.0,
                3 => 14.0,
                _ => v * 40.0,
            };
            let radii = if case % 4 == 0 {
                [pick(next()), pick(next()), pick(next()), pick(next())]
            } else {
                [pick(next()); 4]
            };
            let hole = (case % 2 == 1).then(|| {
                let t = 0.5 + next() * 4.0;
                (r.inset(t), radii.map(|v| (v - t).max(0.0)))
            });
            let color = Color { a: [255, 255, 128, 31, 200][case % 5], ..Color::hex(0x3987e5) };
            let mut fast = vec![0u32; (region.w * region.h) as usize];
            let mut slow = fast.clone();
            for (buf, reference) in [(&mut fast, false), (&mut slow, true)] {
                let mut c = Canvas::new(buf, region, &fonts, &icons);
                c.clear(Color::hex(0x0b0f15));
                if reference {
                    c.shade_rrect_reference(r, radii, hole, color);
                } else {
                    c.shade_rrect(r, radii, hole, color);
                }
            }
            assert!(fast == slow, "case {case}: {r:?} {radii:?} {hole:?} alpha {}", color.a);
        }
    }

    #[test]
    fn spans_fill_every_pixel_and_no_more() {
        for len in 0..20 {
            let mut buf = vec![7u32; len + 2];
            fill_span(&mut buf[1..len + 1], 0xff11_2233);
            assert_eq!(buf[0], 7);
            assert_eq!(buf[len + 1], 7);
            assert!(buf[1..len + 1].iter().all(|&p| p == 0xff11_2233), "{len} pixels");
        }
    }

    /// How much of each pixel a polygon covers matches counting 32 by 32 points in it, for shapes with steep and flat
    /// edges, shared pixels, and a middle gone round twice.
    #[test]
    fn a_polygon_covers_each_pixel_by_its_area() {
        let shapes: [&[(f32, f32)]; 4] = [
            &[(3.25, 2.5), (20.75, 2.5), (20.75, 9.25), (3.25, 9.25)],
            &[(2.3, 14.1), (27.9, 3.2), (11.6, 17.7)],
            &[(5.2, 5.1), (5.7, 5.3), (5.4, 5.9)],
            &[(14.3, 1.2), (20.9, 18.4), (3.1, 7.6), (26.2, 7.9), (7.4, 18.2)],
        ];
        for points in shapes {
            let got = draw(IRect::new(0, 0, 30, 20), |c| {
                c.clear(Color::BLACK);
                c.polygon(points, Color::WHITE);
            });
            // How many times the shape goes round a point.
            let turns = |x: f32, y: f32| -> i32 {
                let edges = points.iter().zip(points.iter().cycle().skip(1));
                let crossed = edges
                    .filter(|((ax, ay), (bx, by))| (*ay > y) != (*by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax);
                crossed.map(|((_, ay), (_, by))| if by > ay { 1 } else { -1 }).sum()
            };
            for (i, px) in got.iter().enumerate() {
                let (x, y) = ((i % 30) as f32, (i / 30) as f32);
                let at = |n: usize| (n as f32 + 0.5) / 32.0;
                let counts: Vec<i32> = (0..32 * 32).map(|n| turns(x + at(n % 32), y + at(n / 32)).abs()).collect();
                // Where a shape crosses itself, "not at all" and "twice" in one pixel add up as "once" would.
                if counts.contains(&0) && counts.contains(&2) {
                    continue;
                }
                let want = counts.iter().filter(|n| **n == 1).count() as f32 / 1024.0;
                let got = px.to_le_bytes()[0] as f32 / 255.0;
                assert!((want - got).abs() <= 0.04, "{points:?} at {x}, {y}: {got}, not {want}");
            }
        }
    }

    /// A solid line covers each pixel by the distance from its centre to the line, whichever way the line runs and
    /// however steep it is.
    #[test]
    fn lines_are_as_thick_at_any_slope() {
        let region = IRect::new(0, 0, 90, 90);
        let arc = |way: f32| -> Vec<(f32, f32)> {
            (0..=12).map(|i| i as f32 * way * 0.13).map(|a| (45.0 + 32.0 * a.sin(), 45.0 - 32.0 * a.cos())).collect()
        };
        let mut lines = vec![arc(1.0), arc(-1.0), vec![(10.0, 70.0), (14.0, 12.0), (19.5, 66.0), (60.0, 61.0)]];
        for slope in [0.0, 0.3, 1.0, 2.7, 11.0, 60.0] {
            let run = 60.0 / (1.0f32 + slope * slope).sqrt();
            lines.push(vec![(12.3, 12.2), (12.3 + run, 12.2 + run * slope)]);
        }
        lines.push(vec![(30.4, 10.0), (30.4, 70.0)]);
        for points in &lines {
            for width in [1.0f32, 2.0, 3.0, 6.0] {
                let got = draw(region, |c| {
                    c.clear(Color::BLACK);
                    c.polyline(points, width, Color::WHITE, None);
                });
                for (i, px) in got.iter().enumerate() {
                    let (x, y) = ((i % 90) as f32 + 0.5, (i / 90) as f32 + 0.5);
                    let away = points.windows(2).map(|p| {
                        let ((ax, ay), (dx, dy)) = (p[0], (p[1].0 - p[0].0, p[1].1 - p[0].1));
                        let t = (((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)).clamp(0.0, 1.0);
                        (ax + t * dx - x).hypot(ay + t * dy - y)
                    });
                    let want = (width / 2.0 + 0.5 - away.fold(f32::MAX, f32::min)).clamp(0.0, 1.0);
                    let got = px.to_le_bytes()[0] as f32 / 255.0;
                    assert!((want - got).abs() <= 0.01, "{points:?}, {width} wide, at {x}, {y}: {got}, not {want}");
                }
            }
        }
    }

    /// Points far off any panel, or none at all, draw what shows of them and take no room for the rest.
    #[test]
    fn a_polygon_far_off_the_screen_draws_what_shows() {
        let region = IRect::new(0, 0, 8, 8);
        let white = draw(region, |c| c.clear(Color::WHITE));
        let far = [(-1e9, -1e9), (1e9, -1e9), (1e9, 1e9), (-1e9, 1e9)];
        assert!(draw(region, |c| c.polygon(&far, Color::WHITE)) == white);
        let blank = draw(region, |_| {});
        for points in [&[][..], &[(1.0, 1.0)], &[(1.0, 1.0), (5.0, 5.0)], &[(1.0, 1.0), (f32::NAN, 5.0), (5.0, 1.0)]] {
            assert!(draw(region, |c| c.polygon(points, Color::WHITE)) == blank, "{points:?}");
        }
    }

    /// Drawing a region gives the same pixels as cutting that region out of the whole screen, for every kind of drawing.
    /// `ui::step`'s tests cut each kind at many fractional positions.
    #[test]
    fn regions_match_the_whole() {
        let scene = |c: &mut Canvas| {
            c.fill_rrect(Rect::new(10.0, 10.0, 100.0, 60.0), 14.0, Color::hex(0x161c25));
            c.fill_band(
                Rect::new(9.0, 9.0, 102.0, 62.0),
                15.0,
                Rect::new(10.0, 10.0, 100.0, 60.0),
                14.0,
                Color::hex(0x2b3440),
            );
            c.text(20.5, 50.0, "41° Ag", &TextStyle::new(20.0, 700), Color::hex(0xf0f0f0));
            c.icon(crate::gfx::icons::Icon::House, 80.0, 20.0, 24.0, Color::hex(0xf2b05a));
            c.polyline(&[(12.0, 65.0), (60.0, 61.3), (105.0, 66.7)], 2.0, Color::hex(0x3987e5), None);
            c.fade_under(&[(12.3, 60.0), (60.0, 31.3), (105.6, 26.7)], 68.4, Color::hex_alpha(0xf2b05a, 0.5));
            c.polygon(&[(14.3, 30.2), (70.6, 25.7), (52.1, 72.4)], Color::hex_alpha(0x3987e5, 0.6));
            c.circle(40.0, 40.0, 12.0, Some(Color::hex(0xf2f2f2)), Some((Color::hex(0xf2b05a), 1.5, Some((3.0, 3.0)))));
            c.highlight(40.0, 40.0, 9.0, (36.0, 35.0, 14.4), 0.25, 0.6);
            c.layer(7, IRect::new(62, 28, 30, 30), |c| {
                c.circle(15.3, 15.2, 10.0, Some(Color::hex(0x3987e5)), Some((Color::hex(0xffffff), 1.0, None)))
            });
            let bgra: Vec<u8> = (0..20 * 20 * 4).map(|i| (i * 37 % 251) as u8 | 3).collect();
            let picture = Image::from_bgra(9, 20, 20, bgra);
            c.image(&picture, 15, 45, Rect::new(15.0, 45.0, 20.0, 20.0), [6.0; 4], 0.8);
        };
        let whole = draw(IRect::new(0, 0, 120, 80), scene);
        let part_rect = IRect::new(17, 23, 70, 45);
        let part = draw(part_rect, scene);
        for y in 0..part_rect.h {
            for x in 0..part_rect.w {
                let a = ((y + part_rect.y) * 120 + x + part_rect.x) as usize;
                let b = (y * part_rect.w + x) as usize;
                assert_eq!(whole[a], part[b], "pixel {} {}", x + part_rect.x, y + part_rect.y);
            }
        }
    }
}
