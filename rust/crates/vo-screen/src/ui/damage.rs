//! Which parts of the screen a new frame changes.
//!
//! The steps in one frame and not the other mark where pixels change. Every step but a polygon is drawn by the
//! canvas's own per-pixel code, which gives the same pixels cut to any area as drawn whole, so an area is grown only
//! to hold a polygon it touches whole (tiny-skia fills those), unless the polygon is hidden there under a later opaque
//! box (a dialog's card). Areas that meet are merged when their union isn't much bigger than they are; areas that
//! overlap are each drawn from the page up, so the overlap comes out the same. A frame identical to the last gives no
//! areas and costs nothing to draw.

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
}

/// The areas to redraw to turn `old` into `new` on a `screen`-sized panel.
pub fn damage(old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    damage_with(&mut Tallies::default(), old, new, screen)
}

/// [`damage`], counting in tallies kept from frame to frame.
pub fn damage_with(tallies: &mut Tallies, old: &[Item], new: &[Item], screen: IRect) -> Vec<IRect> {
    let mut seeds = changed(tallies, old, new);
    if seeds.is_empty() {
        return seeds;
    }
    seeds.iter_mut().for_each(|r| *r = r.intersect(&screen));
    seeds.retain(|r| !r.is_empty());
    let mut areas = merge(seeds);
    loop {
        let mut grew = false;
        for area in areas.iter_mut() {
            for (i, item) in new.iter().enumerate() {
                let bounds = item.bounds.intersect(&screen);
                if !bounds.intersects(area) || area.contains_rect(&bounds) {
                    continue;
                }
                // Every step but a polygon is drawn exactly when cut to the area (`canvas`'s `regions_match_the_whole`).
                if !matches!(item.step, Step::Polygon { .. }) {
                    continue;
                }
                let touched = bounds.intersect(area);
                // Hidden there under a later opaque box (a dialog's card over the screen): its pixels in the area
                // don't show, so it needn't be drawn whole.
                if new[i + 1..].iter().any(|above| above.step.opaque_over(&touched)) {
                    continue;
                }
                *area = area.union(&bounds);
                grew = true;
            }
        }
        let before = areas.len();
        areas = merge(areas);
        if !grew && areas.len() == before {
            break;
        }
    }
    let total: i64 = areas.iter().map(IRect::area).sum();
    let all = areas.iter().fold(IRect::default(), |a, r| a.union(r));
    if total as f64 > screen.area() as f64 * WHOLE_SHARE && all.area() as f64 <= total as f64 * WHOLE_SLACK {
        return vec![all];
    }
    areas
}

/// Bounds of the steps only one of the two frames has, counting repeats.
fn changed(tallies: &mut Tallies, old: &[Item], new: &[Item]) -> Vec<IRect> {
    let Tallies { counts, gone } = tallies;
    counts.clear();
    gone.clear();
    for item in old {
        *counts.entry(item.hash).or_default() += 1;
    }
    let mut out = Vec::new();
    for item in new {
        match counts.get_mut(&item.hash) {
            Some(n) if *n > 0 => *n -= 1,
            _ => out.push(item.bounds),
        }
    }
    // What's left of the old frame is gone from the new one.
    gone.extend(counts.iter().filter(|(_, n)| **n > 0).map(|(k, n)| (*k, *n)));
    for item in old.iter().rev() {
        if let Some(n) = gone.get_mut(&item.hash) {
            if *n > 0 {
                *n -= 1;
                out.push(item.bounds);
            }
        }
    }
    out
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
    use std::rc::Rc;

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

    fn polygon(fonts: &Fonts, x: f32) -> Item {
        let points: Rc<[(f32, f32)]> = vec![(x, 100.0), (x + 80.0, 100.0), (x + 40.0, 160.0)].into();
        Item::new(Step::Polygon { points, fill: Some(Color::hex(0x3987e5)), stroke: None }, fonts)
    }

    #[test]
    fn grows_to_hold_only_polygons_it_touches() {
        let fonts = Fonts::new();
        // A label overlapping the changed text's area is drawn cut to it; a polygon there is drawn whole.
        let label = text(&fonts, 150.0, "Cooling");
        let shape = polygon(&fonts, 140.0);
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°"), label.clone(), shape.clone()];
        let new = vec![card(&fonts, 100.0), text(&fonts, 114.0, "141°"), label.clone(), shape.clone()];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(areas[0].contains_rect(&shape.bounds));
        let old = vec![card(&fonts, 100.0), text(&fonts, 114.0, "41°"), label.clone()];
        let new = vec![card(&fonts, 100.0), text(&fonts, 114.0, "141°"), label.clone()];
        let areas = damage(&old, &new, SCREEN);
        assert!(!areas[0].contains_rect(&label.bounds), "{areas:?}");
    }

    #[test]
    fn crossing_lines_stay_apart() {
        // Two thin lines across a square meet, but their union is the square: they're drawn as two.
        let merged = merge(vec![IRect::new(0, 200, 400, 1), IRect::new(200, 0, 1, 400)]);
        assert_eq!(merged.len(), 2);
    }

    #[test]
    fn steps_hidden_under_a_dialog_are_not_drawn_whole() {
        let fonts = Fonts::new();
        // A polygon under a card laid over it: a change on the card touches it but doesn't grow to hold it.
        let label = polygon(&fonts, 90.0);
        let dialog = card(&fonts, 100.0);
        let old = vec![label.clone(), dialog.clone(), text(&fonts, 114.0, "41°")];
        let new = vec![label.clone(), dialog.clone(), text(&fonts, 114.0, "42°")];
        let areas = damage(&old, &new, SCREEN);
        assert_eq!(areas.len(), 1);
        assert!(!areas[0].contains_rect(&label.bounds), "{areas:?}");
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
