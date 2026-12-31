//! Which parts of the screen a new frame changes.
//!
//! The steps in one frame and not the other mark where pixels change, less the rows or columns of them that later
//! opaque boxes in their frame hide, such as a scrolled pane's rows under its mask and the top bar. The canvas gives
//! every step the same pixels cut to any area as drawn whole (`ui::step`'s `every_kind_draws_the_same_cut_anywhere`), so
//! an area never grows to hold a step it touches. Areas that meet are merged when their union isn't much bigger than
//! they are; areas that overlap are each drawn from the page up, so the overlap comes out the same. A frame identical to
//! the last gives no areas and costs nothing to draw.

use super::step::{Item, Step};
use crate::gfx::geom::IRect;
use crate::gfx::hash::FxHashMap;

/// Above this share of the screen, the areas are drawn as one, if that one isn't much bigger than they are together.
const WHOLE_SHARE: f64 = 0.6;
const WHOLE_SLACK: f64 = 1.2;
/// Two areas that meet are drawn as their union only when it is at most one and a half times the two, plus
/// [`MERGE_SPARE`] pixels: a toolhead's crosshairs, two lines across the plate, stay two lines rather than the plate.
const MERGE_SPARE: i64 = 4096;

/// The tallies [`damage`] counts steps in, kept between frames so a frame doesn't allocate them again.
#[derive(Default)]
pub struct Tallies {
    counts: FxHashMap<u64, i32>,
    gone: FxHashMap<u64, i32>,
    /// The places of a frame's opaque boxes, in paint order.
    covers: Vec<usize>,
}

/// The areas to redraw to turn `old` into `new` on a `screen`-sized panel.
pub fn damage(old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    damage_with(&mut Tallies::default(), old, new, screen)
}

/// [`damage`], counting in tallies kept from frame to frame.
pub fn damage_with(tallies: &mut Tallies, old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    let mut seeds = changed(tallies, old, new, screen);
    seeds.retain(|r| !r.is_empty());
    if seeds.is_empty() {
        return seeds;
    }
    let areas = merge(seeds);
    let total: i64 = areas.iter().map(IRect::area).sum();
    let all = areas.iter().fold(IRect::default(), |a, r| a.union(r));
    if total as f64 > screen.area() as f64 * WHOLE_SHARE && all.area() as f64 <= total as f64 * WHOLE_SLACK {
        return vec![all];
    }
    areas
}

/// Bounds of the steps only one of the two frames has on `screen`, counting repeats, less what later opaque boxes hide.
fn changed(tallies: &mut Tallies, old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    let Tallies { counts, gone, covers } = tallies;
    counts.clear();
    gone.clear();
    for item in old {
        *counts.entry(item.hash).or_default() += 1;
    }
    let mut out = Vec::new();
    find_covers(new, covers);
    for (i, item) in new.iter().enumerate() {
        match counts.get_mut(&item.hash) {
            Some(n) if *n > 0 => *n -= 1,
            _ => out.push(shown(new, i, covers, screen)),
        }
    }
    // What's left of the old frame is gone from the new one.
    gone.extend(counts.iter().filter(|(_, n)| **n > 0).map(|(k, n)| (*k, *n)));
    find_covers(old, covers);
    for (i, item) in old.iter().enumerate().rev() {
        if let Some(n) = gone.get_mut(&item.hash) {
            if *n > 0 {
                *n -= 1;
                out.push(shown(old, i, covers, screen));
            }
        }
    }
    out
}

/// The places of the opaque boxes in `items`, which hide what is drawn before them.
fn find_covers(items: &[Item], covers: &mut Vec<usize>) {
    covers.clear();
    let opaque = |item: &Item| matches!(item.step, Step::Box { fill, .. } if fill.is_opaque());
    covers.extend(items.iter().enumerate().filter(|(_, item)| opaque(item)).map(|(i, _)| i));
}

/// `items[i]`'s bounds on `screen` less the rows across them or columns down them that opaque boxes drawn later hide,
/// as a pane's mask and the top bar hide its rows scrolled under them. A pixel hidden so shows those boxes, or what is
/// drawn over them, in each frame, and those steps mark it when they change. Boxes are tried again while any cuts, so
/// boxes that meet (a mask, a line, and the top bar) cut together.
fn shown(items: &[Item], i: usize, covers: &[usize], screen: IRect) -> IRect {
    let covers = &covers[covers.partition_point(|&c| c <= i)..];
    let mut b = items[i].bounds.intersect(&screen);
    loop {
        let before = b;
        for &c in covers {
            let Step::Box { r, .. } = &items[c].step else { continue };
            let hidden = b.intersect(&r.inner());
            if hidden.is_empty() || !items[c].step.opaque_over(&hidden) {
                continue;
            }
            let (across, down) = (hidden.x == b.x && hidden.w == b.w, hidden.y == b.y && hidden.h == b.h);
            b = match () {
                _ if across && down => return IRect::default(),
                _ if across && hidden.y == b.y => IRect::from_edges(b.x, hidden.bottom(), b.right(), b.bottom()),
                _ if across && hidden.bottom() == b.bottom() => IRect::from_edges(b.x, b.y, b.right(), hidden.y),
                _ if down && hidden.x == b.x => IRect::from_edges(hidden.right(), b.y, b.right(), b.bottom()),
                _ if down && hidden.right() == b.right() => IRect::from_edges(b.x, b.y, hidden.x, b.bottom()),
                _ => continue,
            };
        }
        if b == before {
            return b;
        }
    }
}

/// Rectangles that overlap or touch, merged into their union until none do, unless the union is much bigger than the
/// two (1.5 times their areas, and a little).
fn merge(mut rects: Vec<IRect>) -> Vec<IRect> {
    let mut i = 0;
    while i < rects.len() {
        let mut j = i + 1;
        let mut merged = false;
        while j < rects.len() {
            let (a, b) = (rects[i], rects[j]);
            if a.grow(1).intersects(&b) && 2 * a.union(&b).area() <= 3 * (a.area() + b.area()) + 2 * MERGE_SPARE {
                let r = rects.swap_remove(j);
                rects[i] = rects[i].union(&r);
                merged = true;
            } else {
                j += 1;
            }
        }
        if !merged {
            i += 1;
        }
    }
    rects
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::Color;
    use crate::gfx::geom::Rect;
    use crate::gfx::text::{Fonts, TextStyle};
    use crate::ui::step::Ring;

    const SCREEN: IRect = IRect::new(0, 0, 800, 480);

    fn card(fonts: &Fonts, x: f32) -> Item {
        Item::new(
            Step::Box {
                r: Rect::new(x, 60.0, 200.0, 110.0),
                radius: 14.0,
                fill: Color::hex(0x161c25),
                ring: Some(Ring::outset(Color::hex(0x2b3440), 1.0)),
            },
            fonts,
        )
    }

    fn text(fonts: &Fonts, x: f32, s: &str) -> Item {
        Item::new(
            Step::Text { x, baseline: 120.0, text: s.into(), style: TextStyle::new(30.0, 700), color: Color::WHITE },
            fonts,
        )
    }

    #[test]
    fn nothing_changed_nothing_drawn() {
        let fonts = Fonts::new();
        let frame = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        assert!(damage(&frame, &frame.clone(), SCREEN).is_empty());
    }

    #[test]
    fn a_changed_reading_stays_inside_its_card() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        let new = vec![card(&fonts, 100.0), text(&fonts, 114.0, "42°")];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        let area = areas[0];
        assert!(area.contains_rect(&old[1].bounds) && area.contains_rect(&new[1].bounds));
        assert!(!area.contains_rect(&new[0].bounds), "the card is drawn cut to the text, not whole: {area:?}");
    }

    #[test]
    fn crossing_lines_stay_apart() {
        // Two thin lines across a square meet, but their union is the square: they're drawn as two.
        let merged = merge(vec![IRect::new(0, 200, 400, 1), IRect::new(200, 0, 1, 400)]);
        assert_eq!(merged.len(), 2);
    }

    #[test]
    fn rows_scrolled_under_a_mask_are_redrawn_only_where_they_show() {
        let fonts = Fonts::new();
        let mask = |y: f32, h: f32| {
            Item::new(
                Step::Box { r: Rect::new(0.0, y, 800.0, h), radius: 0.0, fill: Color::hex(0x0b0f14), ring: None },
                &fonts,
            )
        };
        let frame = |scroll: f32| {
            let mut items: Vec<Item> = (0..8)
                .map(|i| {
                    let r = Rect::new(100.0, 40.0 + i as f32 * 120.0 - scroll, 200.0, 110.0);
                    Item::new(Step::Box { r, radius: 14.0, fill: Color::hex(0x161c25), ring: None }, &fonts)
                })
                .collect();
            items.extend([mask(0.0, 100.0), mask(400.0, 80.0)]);
            items
        };
        let areas = damage(&frame(0.0), &frame(2.0), SCREEN);
        let viewport = IRect::new(0, 100, 800, 300);
        assert!(!areas.is_empty() && areas.iter().all(|a| viewport.contains_rect(a)), "{areas:?}");
        // A box hides only what is flat under it, clear of its round corners.
        let rounded = |mut items: Vec<Item>| {
            let last = items.len() - 1;
            let r = Rect::new(95.0, 400.0, 210.0, 80.0);
            items[last] = Item::new(Step::Box { r, radius: 20.0, fill: Color::hex(0x0b0f14), ring: None }, &fonts);
            items
        };
        let areas = damage(&rounded(frame(0.0)), &rounded(frame(2.0)), SCREEN);
        assert!(areas.iter().any(|a| a.bottom() > 400), "{areas:?}");
    }

    #[test]
    fn a_change_at_a_cards_edge_redraws_the_card() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0)];
        let new = vec![card(&fonts, 101.0)];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas, vec![old[0].bounds.union(&new[0].bounds)]);
    }

    #[test]
    fn far_apart_changes_stay_apart() {
        let fonts = Fonts::new();
        let old =
            vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°"), card(&fonts, 500.0), text(&fonts, 514.0, "60°")];
        let new =
            vec![card(&fonts, 100.0), text(&fonts, 114.0, "42°"), card(&fonts, 500.0), text(&fonts, 514.0, "61°")];
        assert_eq!(damage(&old, &new, SCREEN).len(), 2);
    }

    #[test]
    fn removed_steps_are_redrawn_over() {
        let fonts = Fonts::new();
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°")];
        let new = vec![card(&fonts, 100.0)];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(areas[0].contains_rect(&old[1].bounds));
    }

    #[test]
    fn big_changes_become_one_area() {
        let fonts = Fonts::new();
        let old: Vec<Item> = (0..4)
            .map(|i| {
                Item::new(
                    Step::Box {
                        r: Rect::new(i as f32 * 200.0, 0.0, 190.0, 480.0),
                        radius: 0.0,
                        fill: Color::WHITE,
                        ring: None,
                    },
                    &fonts,
                )
            })
            .collect();
        let new: Vec<Item> = (0..4)
            .map(|i| {
                Item::new(
                    Step::Box {
                        r: Rect::new(i as f32 * 200.0, 0.0, 190.0, 480.0),
                        radius: 0.0,
                        fill: Color::BLACK,
                        ring: None,
                    },
                    &fonts,
                )
            })
            .collect();
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas, vec![IRect::from_edges(0, 0, 791, 480)]);
    }

    #[test]
    fn merges_touching_rects() {
        let merged = merge(vec![IRect::new(0, 0, 10, 10), IRect::new(10, 0, 10, 10), IRect::new(50, 50, 5, 5)]);
        assert_eq!(merged.len(), 2);
        assert!(merged.contains(&IRect::new(0, 0, 20, 10)));
    }
}
