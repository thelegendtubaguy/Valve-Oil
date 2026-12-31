//! A slot's filament (mockups `box-slot-edit`, `box-slot-edit-material`, `box-slot-edit-filament`, and
//! `box-slot-edit-color`), as VO UI's filament dialog sets it. The page is a summary. Same as, a sideways strip of the
//! other slots holding filament, copies one's filament and color. Under it are a row each for Material, Brand,
//! Filament (only when the brand makes several of the type), and Color, and Save and the tag buttons at the bottom.
//! Each row opens a page of large choices, and picking one returns to the summary. Material shows the families and,
//! under the picked one, its types when it has several. Brand and Filament scroll when they don't fit, and Color shows
//! In use (each color the slots hold, once) as a sideways strip over the whole palette. Under the palette are the
//! filament's own colors, to add one or change or take off the picked one, and for several whether they run side by side
//! or blend. With several, picking a color stays on the page. The choices are Valve Oil's
//! filament library, without the filaments beyond the extruder's `max_temp`.

use super::parts;
use super::{BoxAction, Step};
use crate::data::box_model::{self as model, BoxModel};
use crate::data::filaments::{self, Filament, Picked};
use crate::data::i18n::Language;
use crate::data::qbox::{Slot, EXTERNAL_SLOT};
use crate::data::state::State;
use crate::gfx::color::{Color, Look};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::{content, RAIL};
use crate::screens::{scroll, Action};
use crate::ui::frame::Ui;
use crate::ui::segments;
use crate::ui::step::{Ring, Step as Draw};
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};

/// What scrolls on the filament page: Same as and In use sideways, and the Brand and Filament pages' choices down.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Scroll {
    SameAs,
    InUse,
    List,
}

/// A touch on the Material, Brand, and Filament pages.
#[derive(Clone, Debug, PartialEq)]
pub enum PickAct {
    /// A material family, such as PLA, and its first type.
    Family(String),
    /// A type in the family, such as PLA-CF.
    Type(String),
    Brand(String),
    Filament(String),
}

/// The whole filament library, where a saved filament is found, and those of it the extruder reaches, which the pages
/// offer.
pub(crate) type Library<'a> = (&'a [Filament], &'a [Filament]);

/// A filament picked from the library on the Material, Brand, and Filament pages, here and in Dry.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct FilamentPick {
    pub filament: Option<String>,
    /// The type shown while no library filament is picked.
    pub material: String,
    /// The page of choices open over the summary.
    pub step: Option<Step>,
    /// How far the open page's choices are scrolled.
    pub list_y: f32,
}

impl FilamentPick {
    pub(crate) fn current<'a>(&self, db: &'a [Filament]) -> Option<&'a Filament> {
        db.iter().find(|f| Some(&f.id) == self.filament.as_ref())
    }

    /// The type shown: the picked filament's, else the one chosen.
    fn shown_type(&self, db: &[Filament]) -> String {
        self.current(db).map_or_else(|| self.material.clone(), |f| f.kind.clone())
    }

    pub(crate) fn pick(&mut self, f: &Filament) {
        self.filament = Some(f.id.clone());
        self.material = f.kind.clone();
    }

    /// With nothing picked, the first type the library offers.
    pub(crate) fn pick_first_type(&mut self, offer: &[Filament]) {
        let types = filaments::families(offer).first().map(|family| filaments::types(offer, family));
        self.material = types.and_then(|types| types.into_iter().next()).unwrap_or_default();
    }

    pub(crate) fn open(&mut self, step: Step) {
        (self.step, self.list_y) = (Some(step), 0.0);
    }

    /// Carries out a touch on a page, which closes it. Returns the filament it picks.
    pub(crate) fn apply<'a>(&mut self, (db, offer): Library<'a>, a: PickAct) -> Option<&'a Filament> {
        let vendor = self.current(db).map(|f| f.vendor.as_str());
        // A family with one type is picked whole; with several, its types show to pick from.
        if !matches!(&a, PickAct::Family(family) if filaments::types(offer, family).len() > 1) {
            self.step = None;
        }
        let picked = match a {
            PickAct::Family(family) => filaments::pick_family(offer, &family, vendor),
            PickAct::Type(kind) => filaments::pick_type(offer, &kind, vendor),
            PickAct::Brand(brand) => filaments::pick_brand(offer, &self.shown_type(db), &brand),
            PickAct::Filament(id) => db.iter().find(|f| f.id == id),
        }?;
        self.pick(picked);
        Some(picked)
    }

    /// Material, Brand, and Filament when the brand makes several of the type, with what's picked.
    pub(crate) fn rows(&self, (db, offer): Library, language: Language) -> Vec<(Step, Value)> {
        let kind = self.shown_type(db);
        let family = filaments::family_of(&kind).to_string();
        let sub = (kind != family && !kind.is_empty()).then(|| filaments::type_label(offer, &kind, language));
        let current = self.current(db);
        let mut rows = vec![
            (Step::Material, Value::Material(family, sub)),
            (Step::Brand, Value::Text(current.map(|f| f.vendor.clone()).unwrap_or_default())),
        ];
        if let Some(f) = current.filter(|f| filaments::filaments(offer, &kind, Some(&f.vendor)).len() > 1) {
            rows.push((Step::Filament, Value::Text(filaments::product_label(f).to_string())));
        }
        rows
    }

    /// How far the open page's choices scroll.
    pub(crate) fn max_scroll(&self, ui: &Ui<Action>, library: Option<Library>) -> f32 {
        library.map_or(0.0, |library| {
            let (options, _, h) = list(ui, library, self);
            list_limit(options.len(), h)
        })
    }
}

/// The filament page's choices so far.
#[derive(Clone, Debug, PartialEq)]
pub struct Edit {
    pub slot: usize,
    pub pick: FilamentPick,
    pub look: Look,
    /// Which of the look's colors the Color page changes.
    pub color_at: usize,
    /// How far Same as and In use are scrolled.
    pub same_as_x: f32,
    pub in_use_x: f32,
    /// Where the finger went down: what it scrolls and how far that was scrolled then.
    pub drag: Option<(Scroll, f32)>,
    /// Opened from an empty Box slot only to write a spool tag (no Save, Read tag, or Same as).
    pub tag_only: bool,
    /// Opened to answer the blank spool tag Valve Oil names by this hash (`screens::blank_tag`): Set and write tag in
    /// place of Read tag, Write tag, and Save.
    pub blank: Option<String>,
    /// A tag write started from this page, with its card over it.
    pub tag: Option<super::tag::TagRun>,
}

fn library<'a>(s: &'a State, b: &BoxModel) -> Option<Library<'a>> {
    let db = s.filament_db.as_deref().filter(|_| b.has_controller)?;
    Some((db, &db[..s.filament_offered.min(db.len())]))
}

/// The palette offered: VO UI's.
fn palette() -> Vec<Color> {
    filaments::PALETTE.iter().map(|(c, _)| Color::hex(*c)).collect()
}

/// A slot holds filament: a Box slot with filament at its inlet, or the external spool with a saved filament.
fn holding(slot: &Slot) -> bool {
    if slot.index == EXTERNAL_SLOT {
        slot.filament_id.is_some()
    } else {
        slot.present
    }
}

/// Same as: the other slots holding a filament this page can pick, in slot order. The tag-only page has none, since
/// a tag write sets a spool and not another slot.
pub(super) fn same_as<'a>(s: &State, b: &'a BoxModel, e: &Edit) -> Vec<&'a Slot> {
    if e.tag_only {
        return Vec::new();
    }
    let library = library(s, b);
    b.base
        .slots
        .iter()
        .filter(|sl| sl.index != e.slot && holding(sl))
        .filter(|sl| match (library, sl.filament_id.as_ref()) {
            (Some((_, offer)), Some(id)) => offer.iter().any(|f| &f.id == id),
            _ => false,
        })
        .collect()
}

/// In use: each color the slots holding filament have, the edited slot's included, once in slot order with every
/// slot holding it.
pub(super) fn in_use(b: &BoxModel) -> Vec<(Color, String)> {
    let mut out: Vec<(Color, String)> = Vec::new();
    for sl in b.base.slots.iter().filter(|sl| holding(sl)) {
        for (i, c) in sl.look.colors().iter().enumerate() {
            if sl.look.colors()[..i].contains(c) {
                continue;
            }
            match out.iter_mut().find(|(k, _)| k == c) {
                Some((_, labels)) => {
                    labels.push(' ');
                    labels.push_str(&sl.label);
                }
                None => out.push((*c, sl.label.clone())),
            }
        }
    }
    out
}

/// A color's name: the palette's, translated, `Custom #RRGGBB` for any other, or No color.
pub fn color_text(language: Language, c: Option<Color>) -> String {
    match c {
        None => language.text("No color").to_string(),
        Some(c) => match filaments::color_name(c) {
            Some(name) => language.text(name).to_string(),
            None => say!(language, "screen.custom_color", color = filaments::hex6(c)),
        },
    }
}

/// A look's name: each of its colors', after Gradient when they blend (`lookLabel`).
fn look_text(language: Language, look: &Look) -> String {
    let blends = look.gradient().then(|| language.text("Gradient").to_string());
    let colors = look.colors().iter().map(|c| color_text(language, Some(*c)));
    let none = look.is_empty().then(|| color_text(language, None));
    blends.into_iter().chain(colors).chain(none).collect::<Vec<_>>().join(" · ")
}

/// The most colors a slot can be given here, and a spool tag holds, as in VO UI.
const SLOT_COLORS: usize = 8;
const TAG_COLORS: usize = 4;

/// What of a look a spool tag holds.
pub fn tag_look(look: &Look) -> Look {
    Look::new(filaments::saved_look(look).colors().iter().copied().take(TAG_COLORS), false)
}

impl Edit {
    /// The color the Color page changes.
    fn color(&self) -> Option<Color> {
        self.look.colors().get(self.color_at).copied()
    }

    fn most_colors(&self) -> usize {
        if self.tag_only {
            TAG_COLORS
        } else {
            SLOT_COLORS
        }
    }

    /// The page as VO UI's dialog opens: the slot's saved filament, vendor, and color, on the summary.
    pub fn open(s: &State, b: &BoxModel, slot: &Slot) -> Edit {
        let mut pick = FilamentPick::default();
        if let Some((db, offer)) = library(s, b) {
            match db.iter().find(|f| Some(&f.id) == slot.filament_id.as_ref()) {
                Some(f) => pick.pick(f),
                None => pick.pick_first_type(offer),
            }
        }
        Edit {
            slot: slot.index,
            pick,
            look: slot.look,
            color_at: 0,
            same_as_x: 0.0,
            in_use_x: 0.0,
            drag: None,
            tag_only: false,
            blank: None,
            tag: None,
        }
    }

    /// Opened from an empty Box slot to write a spool tag (VO UI's `TagWriteDialog`): the slot's saved filament and
    /// color, as [`Edit::open`], with Save, Read tag, and Same as left off the page.
    pub fn open_tag_write(s: &State, b: &BoxModel, slot: &Slot) -> Edit {
        let mut e = Self::open(s, b, slot);
        e.tag_only = true;
        e.look = tag_look(&e.look);
        e
    }

    /// Opened to answer a slot's blank spool tag: the slot's saved filament and color, as [`Edit::open`], with Set and
    /// write tag as the only action.
    pub fn open_blank_tag(s: &State, b: &BoxModel, slot: &Slot, tag: String) -> Edit {
        let mut e = Self::open(s, b, slot);
        e.blank = Some(tag);
        e
    }

    /// The filament and look to save to the slot.
    pub fn picked(&self) -> Picked {
        Picked { filament: self.pick.filament.clone(), look: self.look }
    }

    /// The filament and look picked, once both are, as a tag write needs them.
    pub fn complete(&self) -> Option<(String, Look)> {
        self.pick.filament.clone().filter(|_| !self.look.is_empty()).map(|filament| (filament, self.look))
    }

    pub fn apply(&mut self, s: &State, b: &BoxModel, a: BoxAction) {
        match a {
            BoxAction::Step(step) => {
                self.pick.open(step);
                self.in_use_x = 0.0;
                self.color_at = 0;
            }
            BoxAction::Pick(a) => {
                if let Some(library) = library(s, b) {
                    self.pick.apply(library, a);
                }
            }
            BoxAction::Color(c) => {
                let mut colors = self.look.colors().to_vec();
                match colors.get_mut(self.color_at) {
                    Some(at) => *at = c,
                    None => colors.push(c),
                }
                self.look = Look::new(colors, self.look.gradient());
                if self.look.colors().len() == 1 {
                    self.pick.step = None;
                }
            }
            BoxAction::ColorAt(i) => self.color_at = i,
            BoxAction::AddColor => {
                let mut colors = self.look.colors().to_vec();
                if let Some(last) = colors.last().copied().filter(|_| colors.len() < self.most_colors()) {
                    colors.push(last);
                    self.color_at = colors.len() - 1;
                    self.look = Look::new(colors, self.look.gradient());
                }
            }
            BoxAction::RemoveColor(i) => {
                let mut colors = self.look.colors().to_vec();
                if colors.len() > 1 && i < colors.len() {
                    colors.remove(i);
                    self.color_at = 0;
                    self.look = Look::new(colors, self.look.gradient());
                }
            }
            BoxAction::Gradient(on) => self.look = Look::new(self.look.colors().iter().copied(), on),
            BoxAction::SameAs(i) => {
                if let Some(sl) = same_as(s, b, self).into_iter().find(|sl| sl.index == i) {
                    self.look = sl.look.or(self.look);
                    if let Some(f) =
                        library(s, b).and_then(|(db, _)| db.iter().find(|f| Some(&f.id) == sl.filament_id.as_ref()))
                    {
                        self.pick.pick(f);
                    }
                }
            }
            _ => {}
        }
    }

    /// The scroll offset of `what`.
    fn offset(&self, what: Scroll) -> f32 {
        match what {
            Scroll::SameAs => self.same_as_x,
            Scroll::InUse => self.in_use_x,
            Scroll::List => self.pick.list_y,
        }
    }

    /// A finger went down at (x, y): remembers what it scrolls, if anything.
    pub fn press(&mut self, s: &State, b: &BoxModel, x: f32, y: f32) {
        self.drag = if self.tag.is_some() {
            None
        } else {
            [Scroll::SameAs, Scroll::InUse, Scroll::List]
                .into_iter()
                .find(|what| viewport(s, b, self, *what).is_some_and(|r| r.contains(x, y)))
                .map(|what| (what, self.offset(what)))
        };
    }

    /// A drag from `from` to `to` scrolls only what the press landed in. Returns whether it moved.
    pub fn drag(&mut self, ui: &Ui<Action>, s: &State, b: &BoxModel, from: (f32, f32), to: (f32, f32)) -> bool {
        let Some((what, base)) = self.drag else { return false };
        if self.tag.is_some() || viewport(s, b, self, what).is_none() {
            return false;
        }
        let max = max_scroll(ui, s, b, self, what);
        match what {
            Scroll::SameAs => scroll::pixels(&mut self.same_as_x, base, from.0, to.0, max),
            Scroll::InUse => scroll::pixels(&mut self.in_use_x, base, from.0, to.0, max),
            Scroll::List => scroll::pixels(&mut self.pick.list_y, base, from.1, to.1, max),
        }
    }
}

/// The picked filament's name, or what to do instead of one.
pub fn picked_name(s: &State, b: &BoxModel, e: &Edit) -> String {
    let picked = library(s, b).and_then(|(db, _)| e.pick.current(db));
    picked.map_or_else(|| s.language().text("Choose a filament").into(), |f| f.name.clone())
}

/// The blank spool tag answer's button.
pub const SET_AND_WRITE: &str = "Set and write tag";

// ---- layout ---------------------------------------------------------------------------------------------------------

const LABEL: f32 = 18.75; // lh(12.5), a section label's line
const LABEL_GAP: f32 = 6.0;
const CARD_W: f32 = 164.0;
const CARD_H: f32 = 56.0;
const SWATCH_H: f32 = 44.0;
const STRIP_GAP: f32 = 8.0;
/// The strips run from the rail to the panel's edge, past the content's 12 px padding, as the mockup's `-mx-3`.
const STRIP_X: f32 = RAIL;
const STRIP_W: f32 = 800.0 - RAIL;
const LIST_COLS: usize = 4;
const LIST_PAD: f32 = 4.0;

/// Where the strip under the page's first label sits, `h` tall.
fn strip(h: f32) -> Rect {
    Rect::new(STRIP_X, content().y + LABEL + LABEL_GAP, STRIP_W, h)
}

/// The Brand and Filament pages' list, under their label, with room for the chips' edges at either end.
pub(crate) fn list_viewport() -> Rect {
    let top = content().y + LABEL + LABEL_GAP - LIST_PAD;
    Rect::new(content().x, top, content().w, content().bottom() + LIST_PAD - top)
}

fn list_limit(n: usize, h: f32) -> f32 {
    scroll::overflow(parts::grid_height(n, LIST_COLS, h) + 2.0 * LIST_PAD, list_viewport().h)
}

/// What `what` scrolls in on the page shown, if it shows.
fn viewport(s: &State, b: &BoxModel, e: &Edit, what: Scroll) -> Option<Rect> {
    match (what, e.pick.step) {
        (Scroll::SameAs, None) => (!same_as(s, b, e).is_empty()).then(|| strip(CARD_H)),
        (Scroll::InUse, Some(Step::Color)) => (!in_use(b).is_empty()).then(|| strip(SWATCH_H)),
        (Scroll::List, Some(Step::Brand | Step::Filament)) => Some(list_viewport()),
        _ => None,
    }
}

/// How far `what` can scroll.
fn max_scroll(ui: &Ui<Action>, s: &State, b: &BoxModel, e: &Edit, what: Scroll) -> f32 {
    match what {
        Scroll::SameAs => {
            let n = same_as(s, b, e).len() as f32;
            scroll::overflow(24.0 + n * CARD_W + (n - 1.0).max(0.0) * STRIP_GAP, STRIP_W)
        }
        Scroll::InUse => {
            let colors = in_use(b);
            let widths: f32 = colors.iter().map(|(c, labels)| in_use_width(ui, labels, e.color() == Some(*c))).sum();
            scroll::overflow(24.0 + widths + (colors.len() as f32 - 1.0).max(0.0) * STRIP_GAP, STRIP_W)
        }
        Scroll::List => e.pick.max_scroll(ui, library(s, b)),
    }
}

// ---- drawing --------------------------------------------------------------------------------------------------------

pub fn draw(ui: &mut Ui<Action>, s: &State, b: &BoxModel, e: &Edit) {
    let Some(slot) = b.slot(e.slot) else { return };
    let enabled = model::edit_free(b, slot);
    match e.pick.step {
        None => summary(ui, s, b, e, slot, enabled),
        Some(Step::Color) => color_page(ui, s, b, e, enabled),
        Some(_) => {
            if let Some(library) = library(s, b) {
                pick_page(ui, library, &e.pick, |a| BoxAction::Pick(a).into(), enabled);
            }
        }
    }
}

/// The summary: Same as, the four rows, and Read tag, Write tag, the picked filament, and Save.
fn summary(ui: &mut Ui<Action>, s: &State, b: &BoxModel, e: &Edit, slot: &Slot, enabled: bool) {
    let (top, bottom) = content().split_bottom(52.0, 10.0);
    bottom_row(ui, s, b, e, slot, bottom, enabled);

    let mut y = top.y;
    let others = same_as(s, b, e);
    if !others.is_empty() {
        widgets::section_label(ui, top.x, y, ui.tr("Same as"));
        y += LABEL + LABEL_GAP;
        let hits = ui.hit_count();
        let db = library(s, b).map(|(db, _)| db);
        let max = max_scroll(ui, s, b, e, Scroll::SameAs);
        let mut x = content().x - e.same_as_x.clamp(0.0, max);
        for sl in others {
            let r = Rect::new(x, y, CARD_W, CARD_H);
            x += CARD_W + STRIP_GAP;
            if r.right() < STRIP_X || r.x > 800.0 {
                continue;
            }
            same_as_card(ui, db, e, (sl, s.slot_left(sl.index)), r, enabled);
        }
        ui.clip_hits(hits, strip(CARD_H));
        y += CARD_H + 4.0 + 12.0;
    }

    let rows = summary_rows(ui, s, b, e);
    // 52 tall, or as tall as the room above the tag hint over the bottom row allows (the Q2's screen).
    let one = e.tag_only || e.blank.is_some();
    let hint = !one && slot.index != EXTERNAL_SLOT && model::slot_actions(b, slot).rfid_needs_unload;
    let room = if hint { bottom.y - 8.0 - lh(parts::HINT) - 6.0 } else { top.bottom() } - y;
    let row_h = (room / rows.len().max(1) as f32).floor().clamp(44.0, 52.0);
    let card = Rect::new(top.x, y, top.w, rows.len() as f32 * row_h);
    widgets::card(ui, card);
    for (i, (step, value)) in rows.into_iter().enumerate() {
        let r = Rect::new(card.x, card.y + i as f32 * row_h, card.w, row_h);
        summary_row(ui, r, i == 0, (step, value), BoxAction::Step(step).into(), enabled);
    }
}

/// What a summary row shows.
pub(crate) enum Value {
    /// The family, and the type when it isn't the family's plain one.
    Material(String, Option<String>),
    Text(String),
    Color(Look, String),
}

fn summary_rows(ui: &Ui<Action>, s: &State, b: &BoxModel, e: &Edit) -> Vec<(Step, Value)> {
    let mut rows = library(s, b).map_or_else(Vec::new, |library| e.pick.rows(library, ui.locale()));
    rows.push((Step::Color, Value::Color(e.look, look_text(ui.locale(), &e.look))));
    rows
}

/// A summary row: its name, what's picked, and a chevron, opening the step's page.
pub(crate) fn summary_row(
    ui: &mut Ui<Action>,
    r: Rect,
    first: bool,
    (step, value): (Step, Value),
    action: Action,
    enabled: bool,
) {
    let t = ui.theme;
    let (line, ink, ink_3, hover) = (t.line, t.ink, t.ink_3, t.hover_2);
    if enabled && ui.is_pressed(&action) {
        ui.push(Draw::Box { r: r.inset(3.0), radius: 10.0, fill: hover, ring: None });
    }
    if !first {
        ui.push(Draw::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: line, ring: None });
    }
    let cy = r.center_y() + if first { 0.0 } else { 0.5 };
    let inner = r.inset_xy(16.0, 0.0);
    widgets::section_label(ui, inner.x, cy - LABEL / 2.0, ui.tr(step.name()));
    let chevron = inner.right() - 20.0;
    ui.push(Draw::Icon { icon: Icon::ChevronRight, x: chevron, y: cy - 10.0, size: 20.0, color: ink_3 });
    let x = inner.x + 90.0 + 12.0;
    let room = chevron - 12.0 - x;
    let style = TextStyle::new(19.0, SEMIBOLD);
    let top = cy - lh(19.0) / 2.0;
    match value {
        Value::Material(family, sub) => {
            let w = widgets::text_fit(ui, x, top, lh(19.0), &family, style, ink, room);
            if let Some(sub) = sub {
                let rest = format!("· {sub}");
                widgets::text_fit(ui, x + w + 8.0, top, lh(19.0), &rest, style, ink_3, (room - w - 8.0).max(0.0));
            }
        }
        Value::Text(text) => {
            widgets::text_fit(ui, x, top, lh(19.0), &text, style, ink, room);
        }
        Value::Color(look, name) => {
            let sw = Rect::new(x, cy - 12.0, (look.colors().len() as f32 * 16.0).max(24.0), 24.0);
            widgets::look_box(ui, sw, 6.0, &look, Ring::inset(Color::hex_alpha(0xffffff, 0.2), 1.0));
            widgets::text_fit(ui, sw.right() + 8.0, top, lh(19.0), &name, style, ink, (room - sw.w - 8.0).max(0.0));
        }
    }
    if enabled {
        ui.hit(r, action);
    }
}

/// A Same as card: the slot's spool with what's `left` on it and its label, the filament without its brand, and the
/// brand under it.
fn same_as_card(
    ui: &mut Ui<Action>,
    db: Option<&[Filament]>,
    e: &Edit,
    (sl, left): (&Slot, Option<f32>),
    r: Rect,
    enabled: bool,
) {
    let copied = sl.filament_id == e.pick.filament && sl.look == e.look;
    let kind = if copied { ButtonKind::On } else { ButtonKind::Plain };
    widgets::blank_button(ui, r, kind, BoxAction::SameAs(sl.index).into(), enabled);
    parts::slot_spool(ui, (r.x + 8.0 + 19.0, r.center_y()), 38.0, sl, false, true, left);
    let id = sl.filament_id.as_deref().unwrap_or_default();
    let (name, brand) = match db.and_then(|db| db.iter().find(|f| f.id == id)) {
        Some(f) => (filaments::short_name(f).to_string(), f.vendor.clone()),
        None => (String::new(), String::new()),
    };
    let t = ui.theme;
    let ink = if copied { t.accent_ink } else { t.ink };
    let ink = if enabled { ink } else { ink.with_alpha(0.45) };
    let x = r.x + 8.0 + 38.0 + 8.0;
    let w = r.right() - 8.0 - x;
    let top = r.center_y() - (17.5 + 15.0) / 2.0;
    widgets::text_fit(ui, x, top, 17.5, &name, TextStyle::new(15.0, CONTROL), ink, w);
    widgets::text_fit(ui, x, top + 17.5, 15.0, &brand, TextStyle::new(13.5, CONTROL), t.ink_3, w);
}

/// The bottom row: Read tag, Write tag, the picked filament, and Save, or the picked filament and a primary Write
/// tag on an empty slot, or Set and write tag for a blank spool tag.
fn bottom_row(ui: &mut Ui<Action>, s: &State, b: &BoxModel, e: &Edit, slot: &Slot, bottom: Rect, enabled: bool) {
    let a = model::slot_actions(b, slot);
    let mut left = bottom.x;
    let one = e.tag_only || e.blank.is_some();
    let primary = if one {
        let (text, action, can) = if e.blank.is_some() {
            (SET_AND_WRITE, BoxAction::BlankTagSet, b.can_answer_blank_tag)
        } else {
            ("Write tag", BoxAction::WriteTag, b.can_write_tag)
        };
        let style = TextStyle::new(17.0, widgets::CONTROL);
        let w = (20.0 + 18.0 + 7.0 + ui.measure(ui.tr(text), &style) + 20.0).max(160.0);
        let rect = Rect::new(bottom.right() - w, bottom.y, w, 52.0);
        let on = enabled && can && e.complete().is_some();
        widgets::button(
            ui,
            rect,
            ButtonKind::Primary,
            Label::new(ui.tr(text), 17.0).icon(Icon::WriteTag, 18.0),
            action.into(),
            on,
        );
        rect
    } else {
        if slot.index != EXTERNAL_SLOT {
            let style = TextStyle::new(16.0, widgets::CONTROL);
            if a.rfid_needs_unload {
                parts::rfid_hint(ui, b, bottom);
            } else if slot.present && !a.left_out {
                let w = 20.0 + 18.0 + 7.0 + ui.measure(ui.tr("Read tag"), &style) + 20.0;
                widgets::button(
                    ui,
                    Rect::new(bottom.x, bottom.y, w, 52.0),
                    ButtonKind::Plain,
                    Label::new(ui.tr("Read tag"), 16.0).icon(Icon::Nfc, 18.0),
                    BoxAction::ReadTag(slot.index).into(),
                    a.rfid,
                );
                left += w + 12.0;
            }
            // Write tag writes the picked filament and color to the spool's tag, after saving them to the slot. It
            // turns the spool, so it waits for the Box, even where the filament can be set.
            if b.can_write_tag && !a.left_out {
                let w = 20.0 + 18.0 + 7.0 + ui.measure(ui.tr("Write tag"), &style) + 20.0;
                let on = !b.busy && e.complete().is_some();
                widgets::button(
                    ui,
                    Rect::new(left, bottom.y, w, 52.0),
                    ButtonKind::Plain,
                    Label::new(ui.tr("Write tag"), 16.0).icon(Icon::WriteTag, 18.0),
                    BoxAction::WriteTag.into(),
                    on,
                );
                left += w + 12.0;
            }
        }
        let save = Rect::new(bottom.right() - 140.0, bottom.y, 140.0, 52.0);
        widgets::button(
            ui,
            save,
            ButtonKind::Primary,
            Label::new(ui.tr("Save"), 17.0),
            BoxAction::Save.into(),
            enabled && e.pick.filament.is_some(),
        );
        save
    };
    let name = picked_name(s, b, e);
    let name_style = TextStyle::new(16.0, SEMIBOLD);
    let max_w = primary.x - 12.0 - left - 34.0 - 8.0;
    let fitted = ui.fit(&name, &name_style, max_w.max(0.0));
    let w = ui.measure(&fitted, &name_style);
    let start = if one { left } else { primary.x - 12.0 - w - 8.0 - 34.0 };
    let mid = bottom.center_y();
    widgets::spool(ui, start + 17.0, mid, 34.0, e.look, true, false);
    widgets::text(ui, start + 42.0, mid - lh(16.0) / 2.0, lh(16.0), &fitted, name_style, ui.theme.ink);
}

/// The open page of `pick`'s choices, whose touches `act` makes actions of.
pub(crate) fn pick_page(
    ui: &mut Ui<Action>,
    library: Library,
    pick: &FilamentPick,
    act: fn(PickAct) -> Action,
    enabled: bool,
) {
    if pick.step == Some(Step::Material) {
        material_page(ui, library, pick, act, enabled);
    } else {
        list_page(ui, library, pick, act, enabled);
    }
}

/// The Material page: the families, then the picked family's types when it has several.
fn material_page(
    ui: &mut Ui<Action>,
    (db, offer): Library,
    pick: &FilamentPick,
    act: fn(PickAct) -> Action,
    enabled: bool,
) {
    let kind = &pick.shown_type(db);
    let c = content();
    let family = filaments::family_of(kind).to_string();
    let pairs = |v: Vec<String>| v.into_iter().map(|x| (x.clone(), x)).collect::<Vec<_>>();
    let families = pairs(filaments::families(offer));
    let mut y = c.y;
    widgets::section_label(ui, c.x, y, ui.tr("Material"));
    y += LABEL + LABEL_GAP;
    parts::chip_grid(
        ui,
        Rect::new(c.x, y, c.w, 0.0),
        None,
        6,
        48.0,
        16.0,
        &families,
        Some(&family),
        |family| act(PickAct::Family(family)),
        enabled,
    );
    y += parts::grid_height(families.len(), 6, 48.0) + 12.0;
    let types = filaments::types(offer, &family);
    if types.len() > 1 {
        let label = say!(ui.locale(), "screen.family_type", family = family);
        widgets::section_label(ui, c.x, y, &label);
        y += LABEL + LABEL_GAP;
        let options: Vec<(String, String)> =
            types.iter().map(|t| (t.clone(), filaments::type_label(offer, t, ui.locale()))).collect();
        parts::chip_grid(
            ui,
            Rect::new(c.x, y, c.w, 0.0),
            None,
            4,
            48.0,
            16.0,
            &options,
            Some(kind),
            |kind| act(PickAct::Type(kind)),
            enabled,
        );
    }
}

/// The Brand or Filament page's options, its label, and its chips' height: the brands making the picked type, or the
/// filaments of it the picked filament's brand makes.
fn list(ui: &Ui<Action>, (db, offer): Library, pick: &FilamentPick) -> (Vec<(String, String)>, String, f32) {
    let kind = &pick.shown_type(db);
    if pick.step == Some(Step::Brand) {
        let options = filaments::brands(offer, kind).into_iter().map(|v| (v.clone(), v)).collect();
        // A support names what it supports: PLA Support, or PAHT Support where its family has several.
        let label = filaments::type_label(offer, kind, ui.locale());
        let name = if !filaments::is_support(kind) {
            kind.to_string()
        } else if label != ui.tr("Support") {
            label
        } else if ui.locale() == Language::Russian {
            format!("{label} {}", filaments::family_of(kind))
        } else {
            format!("{} {label}", filaments::family_of(kind))
        };
        let label = say!(ui.locale(), "screen.type_brands", name = name);
        (options, label, 52.0)
    } else {
        let vendor = pick.current(db).map(|f| f.vendor.as_str());
        let options = filaments::filaments(offer, kind, vendor)
            .into_iter()
            .map(|f| (f.id.clone(), filaments::product_label(f).to_string()))
            .collect();
        (options, format!("{} {kind}", vendor.unwrap_or_default()), 48.0)
    }
}

/// The Brand or Filament page: every choice four across, scrolling when they don't fit.
fn list_page(ui: &mut Ui<Action>, library: Library, pick: &FilamentPick, act: fn(PickAct) -> Action, enabled: bool) {
    let (options, label, h) = list(ui, library, pick);
    let brand = pick.step == Some(Step::Brand);
    let value = pick.current(library.0).map(|f| if brand { f.vendor.as_str() } else { f.id.as_str() });
    let make = |v: String| act(if brand { PickAct::Brand(v) } else { PickAct::Filament(v) });
    let v = list_viewport();
    let scroll = pick.list_y.clamp(0.0, list_limit(options.len(), h));
    let hits = ui.hit_count();
    let grid = Rect::new(v.x, v.y + LIST_PAD - scroll, v.w, 0.0);
    parts::chip_grid(ui, grid, Some(v), LIST_COLS, h, 16.0, &options, value, make, enabled);
    scroll::clip(ui, v, hits, RAIL);
    widgets::section_label(ui, content().x, content().y, &label);
}

/// How wide an In use swatch is: its slots' labels, with the check in front when it's the picked color.
fn in_use_width(ui: &Ui<Action>, labels: &str, on: bool) -> f32 {
    let text = ui.measure(labels, &TextStyle::new(14.0, BOLD)) + if on { 16.0 + 4.0 } else { 0.0 };
    (text + 16.0).max(70.0)
}

/// The Color page: In use as a sideways strip, then the whole palette at once, and the filament's own colors at the
/// bottom.
fn color_page(ui: &mut Ui<Action>, s: &State, b: &BoxModel, e: &Edit, enabled: bool) {
    let c = content();
    let mut y = c.y;
    let used = in_use(b);
    if !used.is_empty() {
        widgets::section_label(ui, c.x, y, ui.tr("In use"));
        y += LABEL + LABEL_GAP;
        let hits = ui.hit_count();
        let max = max_scroll(ui, s, b, e, Scroll::InUse);
        let mut x = c.x - e.in_use_x.clamp(0.0, max);
        for (color, labels) in &used {
            let on = e.color() == Some(*color);
            let w = in_use_width(ui, labels, on);
            let r = Rect::new(x, y, w, SWATCH_H);
            x += w + STRIP_GAP;
            if r.right() < STRIP_X - 4.0 || r.x > 800.0 {
                continue;
            }
            swatch(ui, r, *color, on, enabled);
            let ink = if color.luma() > 0.5 { Color::hex(0x222222) } else { Color::WHITE };
            let style = TextStyle::new(14.0, BOLD);
            let tw = ui.measure(labels, &style) + if on { 20.0 } else { 0.0 };
            let mut tx = r.center_x() - tw / 2.0;
            if on {
                ui.push(Draw::Icon { icon: Icon::Check, x: tx, y: r.center_y() - 8.0, size: 16.0, color: ink });
                tx += 20.0;
            }
            widgets::text(ui, tx, r.center_y() - lh(14.0) / 2.0, lh(14.0), labels, style, ink);
        }
        ui.clip_hits(hits, strip(SWATCH_H));
        y += SWATCH_H + 4.0 + 12.0;
    }
    let label = format!("{} · {}", ui.tr("Color"), color_text(ui.locale(), e.color()));
    widgets::section_label(ui, c.x, y, &label);
    y += LABEL + LABEL_GAP;
    const COLS: usize = 9;
    let gap = 8.0;
    let w = (c.w - gap * (COLS as f32 - 1.0)) / COLS as f32;
    for (i, color) in palette().into_iter().enumerate() {
        let r = Rect::new(c.x + (i % COLS) as f32 * (w + gap), y + (i / COLS) as f32 * (SWATCH_H + gap), w, SWATCH_H);
        let on = e.color() == Some(color);
        swatch(ui, r, color, on, enabled);
        if on {
            let ink = if color.luma() > 0.5 { Color::hex(0x222222) } else { Color::WHITE };
            let (x, y) = (r.center_x() - 10.0, r.center_y() - 10.0);
            ui.push(Draw::Icon { icon: Icon::Check, x, y, size: 20.0, color: ink });
        }
    }
    own_colors(ui, e, enabled);
}

/// The filament's own colors along the bottom: a tap picks the one to change, and another on it takes it off. After
/// them is Add color, and on the right, for several, whether they run side by side or blend. A spool tag can't hold that.
fn own_colors(ui: &mut Ui<Action>, e: &Edit, enabled: bool) {
    let c = content();
    let (y, size, gap) = (c.bottom() - 48.0, 44.0, 8.0);
    let colors = e.look.colors();
    if colors.is_empty() {
        return;
    }
    let mut x = c.x + 4.0;
    if colors.len() > 1 {
        for (i, color) in colors.iter().enumerate() {
            let (r, on) = (Rect::new(x, y, size, size), i == e.color_at);
            x += size + gap;
            swatch_look(ui, r, *color, on, enabled);
            if on {
                let ink = if color.luma() > 0.5 { Color::hex(0x222222) } else { Color::WHITE };
                let (x, y) = (r.center_x() - 10.0, r.center_y() - 10.0);
                ui.push(Draw::Icon { icon: Icon::X, x, y, size: 20.0, color: ink });
            }
            if enabled {
                ui.hit(r, if on { BoxAction::RemoveColor(i) } else { BoxAction::ColorAt(i) }.into());
            }
        }
    }
    if colors.len() < e.most_colors() {
        // Its name has room only beside no others.
        let text = if colors.len() > 1 { "" } else { ui.tr("Add color") };
        let w = if text.is_empty() {
            size
        } else {
            20.0 + 18.0 + 7.0 + ui.measure(text, &TextStyle::new(16.0, CONTROL)) + 20.0
        };
        let r = Rect::new(if text.is_empty() { x } else { c.x }, y, w, size);
        let label = Label::new(text, 16.0).icon(Icon::Plus, 18.0);
        widgets::button(ui, r, ButtonKind::Plain, label, BoxAction::AddColor.into(), enabled);
        x += size + gap;
    }
    if colors.len() > 1 && !e.tag_only {
        let choice = |text, on: bool| segments::Segment {
            label: Label::new(text, 15.0),
            on: e.look.gradient() == on,
            action: BoxAction::Gradient(on).into(),
            enabled,
        };
        let choices = vec![choice(ui.tr("Side by side"), false), choice(ui.tr("Gradient"), true)];
        let pad = segments::pad_for(ui, &choices, c.right() - x, 6.0, 16.0);
        let w = segments::width(ui, &choices, pad);
        segments::segments(ui, c.right() - w, y - 1.0, 40.0, pad, choices);
    }
}

/// A color to pick, 12 px corners, with the accent ring around it when it's the picked one.
fn swatch(ui: &mut Ui<Action>, r: Rect, color: Color, on: bool, enabled: bool) {
    swatch_look(ui, r, color, on, enabled);
    if enabled {
        ui.hit(r, BoxAction::Color(color).into());
    }
}

fn swatch_look(ui: &mut Ui<Action>, r: Rect, color: Color, on: bool, enabled: bool) {
    let t = ui.theme;
    if on {
        ui.push(Draw::Box { r: r.inset(-4.0), radius: 16.0, fill: t.accent, ring: None });
        ui.push(Draw::Box { r: r.inset(-2.0), radius: 14.0, fill: t.page, ring: None });
    }
    let ring = (!on).then(|| Ring::inset(Color::hex_alpha(0xffffff, 0.12), 1.0));
    let fill = if enabled { color } else { color.with_alpha(0.45) };
    ui.push(Draw::Box { r, radius: 12.0, fill, ring });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn colors_are_named_or_custom() {
        assert_eq!(color_text(Language::English, Some(Color::hex(0x33373D))), "Charcoal");
        assert_eq!(color_text(Language::Russian, Some(Color::hex(0x33373D))), "Графитовый");
        assert_eq!(color_text(Language::English, Some(Color::hex(0xF2EFE8))), "Custom #F2EFE8");
        assert_eq!(color_text(Language::Chinese, Some(Color::hex(0xF2EFE8))), "自定义 #F2EFE8");
        assert_eq!(color_text(Language::English, None), "No color");
    }
}
