//! Touch scrolling. Each page supplies its bounds and decides which gesture owns the drag.

use super::frame::BAR;
use super::Action;
use crate::gfx::geom::Rect;
use crate::ui::frame::Ui;
use crate::ui::step::Step;

pub fn overflow(content: f32, visible: f32) -> f32 {
    (content - visible).max(0.0)
}

/// Measure from the press, not the last frame. A drag can skip frames.
pub fn pixels(offset: &mut f32, base: f32, from: f32, to: f32, max: f32) -> bool {
    let next = (base + from - to).clamp(0.0, max);
    let moved = next != *offset;
    *offset = next;
    moved
}

/// Objects, Time zone and Timelapse show only whole rows.
pub struct Rows {
    pub area: Rect,
    pub height: f32,
}

impl Rows {
    pub fn shown(&self) -> usize {
        (self.area.h / self.height).floor() as usize
    }

    pub fn last_top(&self, count: usize) -> usize {
        count.saturating_sub(self.shown())
    }

    pub fn drag(&self, top: &mut usize, base: usize, from: (f32, f32), to: (f32, f32), count: usize) -> bool {
        if !self.area.contains(from.0, from.1) {
            return false;
        }
        let rows = ((from.1 - to.1) / self.height).round() as isize;
        let next = base.saturating_add_signed(rows).min(self.last_top(count));
        let moved = next != *top;
        *top = next;
        moved
    }
}

/// Clip the moving content and its touch targets before drawing fixed controls. The frame covers the top bar.
pub fn clip(ui: &mut Ui<Action>, v: Rect, hits: usize, left: f32) {
    ui.clip_hits(hits, v);
    let page = ui.theme.page;
    for (y, bottom) in [(BAR, v.y), (v.bottom(), crate::gfx::geom::screen_height())] {
        let r = Rect::new(left, y, 800.0 - left, bottom - y);
        ui.push(Step::Box { r, radius: 0.0, fill: page, ring: None });
    }
}
