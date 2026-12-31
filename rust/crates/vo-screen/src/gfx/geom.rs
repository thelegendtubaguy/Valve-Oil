//! Rectangles: `Rect` in CSS pixels for layout, `IRect` in whole pixels for damage and drawing.

/// A rectangle in logical (upright 800x480) pixels. Layout works in these, as CSS does.
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub struct Rect {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl Rect {
    pub const fn new(x: f32, y: f32, w: f32, h: f32) -> Rect {
        Rect { x, y, w, h }
    }

    /// The smallest one around `points`, or None without any.
    pub fn around(points: &[(f32, f32)]) -> Option<Rect> {
        let &(x, y) = points.first()?;
        let grow =
            |(x0, y0, x1, y1): (f32, f32, f32, f32), &(x, y): &(f32, f32)| (x0.min(x), y0.min(y), x1.max(x), y1.max(y));
        let (x0, y0, x1, y1) = points.iter().fold((x, y, x, y), grow);
        Some(Rect::new(x0, y0, x1 - x0, y1 - y0))
    }

    pub fn right(&self) -> f32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> f32 {
        self.y + self.h
    }

    pub fn center_x(&self) -> f32 {
        self.x + self.w / 2.0
    }

    pub fn center_y(&self) -> f32 {
        self.y + self.h / 2.0
    }

    /// Shrunk by `d` on every side (grown when negative).
    pub fn inset(&self, d: f32) -> Rect {
        self.inset4(d, d, d, d)
    }

    /// Shrunk by `x` left and right and `y` top and bottom, as CSS's `padding: y x`.
    pub fn inset_xy(&self, x: f32, y: f32) -> Rect {
        self.inset4(y, x, y, x)
    }

    /// Shrunk by each side, in CSS order: top, right, bottom, left.
    pub fn inset4(&self, top: f32, right: f32, bottom: f32, left: f32) -> Rect {
        Rect::new(self.x + left, self.y + top, (self.w - left - right).max(0.0), (self.h - top - bottom).max(0.0))
    }

    /// The left `w` and what's right of it after `gap`.
    pub fn split_left(&self, w: f32, gap: f32) -> (Rect, Rect) {
        let w = w.min(self.w);
        (Rect::new(self.x, self.y, w, self.h), Rect::new(self.x + w + gap, self.y, (self.w - w - gap).max(0.0), self.h))
    }

    /// The right `w` and what's left of it before `gap`, as (rest, right).
    pub fn split_right(&self, w: f32, gap: f32) -> (Rect, Rect) {
        let w = w.min(self.w);
        (Rect::new(self.x, self.y, (self.w - w - gap).max(0.0), self.h), Rect::new(self.right() - w, self.y, w, self.h))
    }

    /// The top `h` and what's below it after `gap`.
    pub fn split_top(&self, h: f32, gap: f32) -> (Rect, Rect) {
        let h = h.min(self.h);
        (Rect::new(self.x, self.y, self.w, h), Rect::new(self.x, self.y + h + gap, self.w, (self.h - h - gap).max(0.0)))
    }

    /// The bottom `h` and what's above it before `gap`, as (rest, bottom).
    pub fn split_bottom(&self, h: f32, gap: f32) -> (Rect, Rect) {
        let h = h.min(self.h);
        (
            Rect::new(self.x, self.y, self.w, (self.h - h - gap).max(0.0)),
            Rect::new(self.x, self.bottom() - h, self.w, h),
        )
    }

    /// A `w` by `h` rectangle centered in this one.
    pub fn center(&self, w: f32, h: f32) -> Rect {
        Rect::new(self.x + (self.w - w) / 2.0, self.y + (self.h - h) / 2.0, w, h)
    }

    pub fn contains(&self, x: f32, y: f32) -> bool {
        x >= self.x && x < self.right() && y >= self.y && y < self.bottom()
    }

    /// The whole pixels this rectangle touches.
    pub fn outer(&self) -> IRect {
        IRect::from_edges(
            self.x.floor() as i32,
            self.y.floor() as i32,
            self.right().ceil() as i32,
            self.bottom().ceil() as i32,
        )
    }

    /// The whole pixels entirely inside this rectangle.
    pub fn inner(&self) -> IRect {
        IRect::from_edges(
            self.x.ceil() as i32,
            self.y.ceil() as i32,
            self.right().floor() as i32,
            self.bottom().floor() as i32,
        )
    }
}

/// A rectangle of whole pixels; `w` or `h` of 0 is empty.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Debug, Default)]
pub struct IRect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl IRect {
    pub const fn new(x: i32, y: i32, w: i32, h: i32) -> IRect {
        IRect { x, y, w, h }
    }

    /// From left, top, right, and bottom edges (right and bottom exclusive); empty when they cross.
    pub fn from_edges(left: i32, top: i32, right: i32, bottom: i32) -> IRect {
        IRect { x: left, y: top, w: (right - left).max(0), h: (bottom - top).max(0) }
    }

    pub fn right(&self) -> i32 {
        self.x + self.w
    }

    pub fn bottom(&self) -> i32 {
        self.y + self.h
    }

    pub fn is_empty(&self) -> bool {
        self.w <= 0 || self.h <= 0
    }

    pub fn area(&self) -> i64 {
        if self.is_empty() {
            0
        } else {
            self.w as i64 * self.h as i64
        }
    }

    pub fn intersects(&self, o: &IRect) -> bool {
        !self.is_empty()
            && !o.is_empty()
            && self.x < o.right()
            && o.x < self.right()
            && self.y < o.bottom()
            && o.y < self.bottom()
    }

    pub fn intersect(&self, o: &IRect) -> IRect {
        IRect::from_edges(self.x.max(o.x), self.y.max(o.y), self.right().min(o.right()), self.bottom().min(o.bottom()))
    }

    /// The smallest rectangle holding both; an empty one adds nothing.
    pub fn union(&self, o: &IRect) -> IRect {
        if self.is_empty() {
            return *o;
        }
        if o.is_empty() {
            return *self;
        }
        IRect::from_edges(self.x.min(o.x), self.y.min(o.y), self.right().max(o.right()), self.bottom().max(o.bottom()))
    }

    /// Whether `o` lies entirely inside this rectangle. Everything holds an empty rectangle.
    pub fn contains_rect(&self, o: &IRect) -> bool {
        o.is_empty() || (o.x >= self.x && o.y >= self.y && o.right() <= self.right() && o.bottom() <= self.bottom())
    }

    pub fn grow(&self, d: i32) -> IRect {
        IRect::from_edges(self.x - d, self.y - d, self.right() + d, self.bottom() + d)
    }

    pub fn to_rect(&self) -> Rect {
        Rect::new(self.x as f32, self.y as f32, self.w as f32, self.h as f32)
    }
}

/// How the screen, 800 CSS px wide and `h` tall, sits on a panel: a device pixel is `CSS px * s + offset`.
#[derive(Clone, Copy, PartialEq, Debug)]
pub struct Scale {
    pub s: f32,
    pub ox: i32,
    pub oy: i32,
    /// The screen's height in CSS px, which screens lay out in.
    pub h: i32,
}

thread_local! {
    /// The height of the screen this thread lays out, from the renderer's scale ([`Scale::lay_out`]).
    static HEIGHT: std::cell::Cell<i32> = const { std::cell::Cell::new(480) };
}

/// The height of the screen screens lay out in: 480, or 453 on a 480x272 panel.
pub fn screen_height() -> f32 {
    HEIGHT.with(|h| h.get()) as f32
}

impl Scale {
    /// An 800x480 panel: a CSS px is a device pixel.
    pub const fn of_800x480() -> Scale {
        Scale { s: 1.0, ox: 0, oy: 0, h: 480 }
    }

    /// A 480x272 panel: an 800x453 screen at 0.6, filling the panel. 0.6 keeps every whole CSS px on an exact fifth
    /// of a device pixel, and the screen's last 0.2 device px is the panel's bottom row.
    pub const fn of_480x272() -> Scale {
        Scale { s: 0.6, ox: 0, oy: 0, h: 453 }
    }

    /// Screens built on this thread from now on lay out in this scale's screen.
    pub fn lay_out(&self) {
        HEIGHT.with(|h| h.set(self.h));
    }

    /// The scale for an upright panel `w` by `h`, None for a size it doesn't draw on.
    pub fn for_panel(w: i32, h: i32) -> Option<Scale> {
        [Scale::of_800x480(), Scale::of_480x272()].into_iter().find(|s| s.panel() == IRect::new(0, 0, w, h))
    }

    /// The whole panel in device pixels: the screen and the margins around it.
    pub fn panel(&self) -> IRect {
        let (w, h) = ((800.0 * self.s).round() as i32, (self.h as f32 * self.s).round() as i32);
        IRect::new(0, 0, w + 2 * self.ox, h + 2 * self.oy)
    }

    pub fn x(&self, x: f32) -> f32 {
        x * self.s + self.ox as f32
    }

    pub fn y(&self, y: f32) -> f32 {
        y * self.s + self.oy as f32
    }

    /// A length.
    pub fn len(&self, d: f32) -> f32 {
        d * self.s
    }

    /// A box's rectangle in device pixels. An edge on a whole CSS px lands on a whole device pixel. A box that
    /// touches two of the screen's edges or more (the rail, the top bar, a full-screen scrim) reaches the panel's
    /// edge wherever it touches the screen's, so it fills the margins too. A side under a device pixel that isn't
    /// empty grows to one, left or up, so a 1 px line keeps its right or bottom edge and isn't covered by the box
    /// that starts there. An empty box, or one wholly off the screen, is empty.
    pub fn snap(&self, r: Rect) -> Rect {
        if *self == Scale::of_800x480() {
            return r;
        }
        let h = self.h as f32;
        if r.w <= 0.0 || r.h <= 0.0 || r.x >= 800.0 || r.right() <= 0.0 || r.y >= h || r.bottom() <= 0.0 {
            return Rect::new(self.x(r.x), self.y(r.y), 0.0, 0.0);
        }
        let (at_left, at_top, at_right, at_bottom) = (r.x <= 0.0, r.y <= 0.0, r.right() >= 800.0, r.bottom() >= h);
        let reach = [at_left, at_top, at_right, at_bottom].iter().filter(|t| **t).count() >= 2;
        let panel = self.panel();
        let edge = |css: f32, device: f32, at_screen_edge: bool, panel_edge: i32| {
            if reach && at_screen_edge {
                panel_edge as f32
            } else if css.fract() == 0.0 {
                device.round()
            } else {
                device
            }
        };
        let (mut left, mut top) = (edge(r.x, self.x(r.x), at_left, 0), edge(r.y, self.y(r.y), at_top, 0));
        let right = edge(r.right(), self.x(r.right()), at_right, panel.w);
        let bottom = edge(r.bottom(), self.y(r.bottom()), at_bottom, panel.h);
        if right - left < 1.0 {
            left = right - 1.0;
        }
        if bottom - top < 1.0 {
            top = bottom - 1.0;
        }
        Rect::new(left, top, (right - left).max(0.0), (bottom - top).max(0.0))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn splits_like_flex_rows() {
        let r = Rect::new(84.0, 0.0, 716.0, 480.0);
        let (top, rest) = r.split_top(56.0, 0.0);
        assert_eq!(top, Rect::new(84.0, 0.0, 716.0, 56.0));
        assert_eq!(rest.y, 56.0);
        let (left, right) = rest.inset(12.0).split_right(232.0, 12.0);
        assert_eq!(right.x, 800.0 - 12.0 - 232.0);
        assert_eq!(left.right() + 12.0, right.x);
    }

    #[test]
    fn panels_and_their_scales() {
        assert_eq!(Scale::for_panel(800, 480), Some(Scale::of_800x480()));
        assert_eq!(Scale::for_panel(480, 272), Some(Scale::of_480x272()));
        assert_eq!(Scale::for_panel(480, 320), None);
        assert_eq!(Scale::of_800x480().panel(), IRect::new(0, 0, 800, 480));
        let q = Scale::of_480x272();
        assert_eq!(q.panel(), IRect::new(0, 0, 480, 272));
        let near = |a: f32, b: f32| (a - b).abs() < 1e-3;
        assert!(near(q.x(0.0), 0.0) && near(q.y(0.0), 0.0) && near(q.x(800.0), 480.0) && near(q.y(453.0), 271.8));
        assert!(near(q.len(5.0), 3.0));
        let id = Scale::of_800x480();
        let r = Rect::new(-10.25, 3.0, 0.5, 700.0);
        assert_eq!(id.snap(r), r);
    }

    #[test]
    fn boxes_snap_to_whole_pixels() {
        let q = Scale::of_480x272();
        let near = |a: Rect, b: Rect| {
            [(a.x, b.x), (a.y, b.y), (a.w, b.w), (a.h, b.h)].iter().all(|(a, b)| (a - b).abs() < 1e-3)
        };
        // Whole CSS px edges round to whole device pixels: 100 -> 60, 300 -> 180, 76 -> 45.6 -> 46; 56.5 stays 33.9.
        let r = q.snap(Rect::new(100.0, 56.5, 200.0, 19.5));
        assert!(near(r, Rect::new(60.0, 33.9, 120.0, 46.0 - 33.9)), "{r:?}");
        // A side under a pixel grows to one, left or up, from its right or bottom edge; an empty one stays empty:
        // 104 -> 62.4 -> 62 and 105 -> 63.
        assert_eq!(q.snap(Rect::new(104.0, 100.0, 1.0, 16.0)), Rect::new(62.0, 60.0, 1.0, 10.0));
        assert_eq!(q.snap(Rect::new(10.0, 10.0, 0.0, 5.0)).w, 0.0);
    }

    #[test]
    fn boxes_on_two_screen_edges_fill_the_margins() {
        let q = Scale::of_480x272();
        // The rail and its border line, the top bar and its bottom line, a scrim. The screen's 453 px end at 271.8,
        // and a box on its bottom edge and another reaches the panel's last row.
        assert_eq!(q.snap(Rect::new(0.0, 0.0, 83.0, 453.0)), Rect::new(0.0, 0.0, 50.0, 272.0));
        assert_eq!(q.snap(Rect::new(83.0, 0.0, 1.0, 453.0)), Rect::new(49.0, 0.0, 1.0, 272.0));
        assert_eq!(q.snap(Rect::new(84.0, 0.0, 716.0, 55.0)), Rect::new(50.0, 0.0, 430.0, 33.0));
        assert_eq!(q.snap(Rect::new(84.0, 55.0, 716.0, 1.0)), Rect::new(50.0, 33.0, 430.0, 1.0));
        assert_eq!(q.snap(Rect::new(-5.0, -5.0, 900.0, 600.0)), Rect::new(0.0, 0.0, 480.0, 272.0));
        // A tile at the screen's left edge alone keeps its size: 92 -> 55.2, so 0 to 55.
        assert_eq!(q.snap(Rect::new(0.0, 200.0, 92.0, 92.0)), Rect::new(0.0, 120.0, 55.0, 55.0));
        // A progress bar's track ends at the screen's edge alone, so a full fill, the same box, ends with it, and
        // a fill at 99.9% ends a column short of it.
        let track = q.snap(Rect::new(84.0, 52.0, 716.0, 3.0));
        assert_eq!(track.right(), 480.0);
        let fill = (716.0f32 * 0.999).round();
        assert_eq!(q.snap(Rect::new(84.0, 52.0, fill, 3.0)).right(), track.right() - 1.0);
    }

    #[test]
    fn pixel_rects() {
        let r = Rect::new(10.5, 2.2, 5.0, 3.0);
        assert_eq!(r.outer(), IRect::new(10, 2, 6, 4));
        assert_eq!(r.inner(), IRect::new(11, 3, 4, 2));
        let a = IRect::new(0, 0, 10, 10);
        let b = IRect::new(5, 5, 10, 10);
        assert!(a.intersects(&b));
        assert_eq!(a.intersect(&b), IRect::new(5, 5, 5, 5));
        assert_eq!(a.union(&b), IRect::new(0, 0, 15, 15));
        assert!(!a.intersects(&IRect::new(10, 0, 5, 5)), "edges that only touch don't intersect");
        assert!(a.contains_rect(&IRect::new(2, 2, 8, 8)));
        assert!(!a.contains_rect(&b));
    }
}
