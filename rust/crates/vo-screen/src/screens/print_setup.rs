//! The print setup (mockup `print-setup`, approved 2026-12-06): VO UI's print dialog (`components/PrintDialog.tsx`)
//! for the panel. The file's picture, time, filament, layer, and slicer beside Start print; each tool's source, a
//! loaded slot of the matching type matched by nearest color or the external spool; the bed mesh; and the polar cooler
//! where one is attached. All of them are for this print only. The sources are saved as each tool's `value_t<n>`, the
//! external spool's as slot 16 for every tool, which Valve Oil's print start prints from with the Box off until the
//! print ends. The mesh and cooler are sent with Valve Oil's VO_PRINT_CHOICE. Use QIDI Box itself is the Box tab's.
//! Start's Later schedules the print instead, with all of them, for a date and time up to 7 days ahead, which the
//! printer holds and starts itself (Valve Oil's VO_PRINT_SCHEDULE). Start's Queue adds the print to the queue with them,
//! also with a filament that has no slot yet (mockup `queue-add`). While a print runs or is paused, or the bed dries,
//! that is all there is to do, and the button says so.
//!
//! For a print queued on a paired printer (mockup `queue-here`, [`Setup::other`]), whose file isn't here yet, everything
//! shown comes from that printer's queue. It can only be printed now, since the start button says that the plate is clear.

use super::files::FilesAction;
use super::frame::content;
use super::{hotend, plate, scroll, Action, Tab};
use crate::data::files::{
    choice_defaults, file_tools, match_slots, slicer_name, slots_for_tool, FileTool, PrintChoice,
};
use crate::data::format;
use crate::data::hotends;
use crate::data::job::{print_key, FileMeta};
use crate::data::other_queues::{self, From, OtherPrint};
use crate::data::print_queue::{self, Choices, Draft, Place};
use crate::data::qbox::{self, BoxState, Slot, EXTERNAL_SLOT};
use crate::data::queue_text;
use crate::data::schedule::{self, When};
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::Image;
use crate::gfx::text::TextStyle;
use crate::ui::frame::Ui;
use crate::ui::picker::{self, Choice};
use crate::ui::step::{Ring, Step};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, SEMIBOLD};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::rc::Rc;

/// The size the file's picture is decoded at.
pub const THUMB: u32 = 140;
const LEFT_W: f32 = 220.0;
const GAP: f32 = 12.0;
/// A row with a toggle: the 32 px switch sits on its text's baseline, which makes the row 38 tall in the mockup. The
/// filament source card's title row keeps that height.
const TOGGLE_ROW: f32 = 38.0;
const SLOT_H: f32 = 52.0;
const LABEL_W: f32 = 92.0;
const OPTION_ROW: f32 = 64.0;
/// The steppers' buttons, and the date's and the time's fields between them.
const STEP_BUTTON: f32 = 44.0;
const DATE_FIELD: f32 = 150.0;
const TIME_FIELD: f32 = 76.0;
const FOOTNOTE: &str = "For this print only. The printer's settings stay as they are.";

/// The print setup's choices so far.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Setup {
    pub filename: String,
    /// The one plate to print of a file with several, as for printing the last one again. Without it, all of them.
    pub plate: Option<u64>,
    /// Each tool's chosen source: a Box slot, or [`EXTERNAL_SLOT`] for every tool when the external spool is chosen.
    pub mapping: BTreeMap<u32, usize>,
    /// The slots were matched to the file's tools once its metadata came.
    pub matched: bool,
    /// The operator's mesh, when changed.
    pub mesh: Option<String>,
    /// The operator's polar cooler choice, when changed.
    pub polar_cooler: Option<bool>,
    /// Start's Later: the date and time the print is to start, on the printer's clock. None for Now.
    pub later: Option<When>,
    /// Start's Queue. It stays chosen once a print ran while the options were open, since the plate then has its part,
    /// and Add to queue mustn't become Start print under a finger.
    pub queue: bool,
    /// The mesh picker is open.
    pub choosing_mesh: bool,
    /// Start print is under way.
    pub starting: bool,
    /// Why the last start failed.
    pub error: Option<String>,
    /// How far the right column is scrolled.
    pub scroll: f32,
    /// How far the right column could scroll when last drawn, which a drag keeps within.
    pub most: Cell<f32>,
    /// Where the back arrow returns to: Files, or Home for Print again.
    pub from: Tab,
    /// The print is queued on a paired printer, and is taken from there.
    pub other: Option<Rc<From>>,
}

impl Setup {
    pub fn new(filename: &str) -> Setup {
        Setup { filename: filename.to_string(), from: Tab::Files, ..Setup::default() }
    }

    /// The metadata of what it prints here: the plate's, or every plate's together.
    pub fn meta<'a>(&self, s: &'a State) -> Option<&'a FileMeta> {
        let meta = s.files.meta(&self.filename)?;
        Some(self.plate.map_or_else(|| meta.whole(), |plate| meta.plate(&plate.to_string())))
    }

    /// Its picture's [`print_key`].
    pub fn key(&self) -> String {
        print_key(&self.filename, self.plate)
    }
}

/// What the print setup shows and allows, from the state and the choices.
pub struct Info<'a> {
    pub meta: Option<&'a FileMeta>,
    pub qbox: BoxState,
    pub has_box: bool,
    /// QIDI's `enable_box`.
    pub use_box: bool,
    /// The external spool is chosen for this print.
    pub external: bool,
    /// The file's tools and whether it named them; None until its metadata is read.
    pub tools: Option<(Vec<FileTool>, bool)>,
    pub defaults: PrintChoice,
    pub chosen: PrintChoice,
    pub mapping_ok: bool,
    pub busy: bool,
    /// The bed dries: Start is hidden, with a line saying to stop the dry.
    pub drying: bool,
    /// The printer keeps a queue.
    pub has_queue: bool,
    /// The button adds to the queue.
    pub queues: bool,
    /// Start print can be sent now, or with Later, Schedule for a time the printer takes, or Add to queue.
    pub can_start: bool,
}

pub fn info<'a>(s: &'a State, setup: &'a Setup) -> Info<'a> {
    // Another file can have its name here.
    let other = setup.other.as_deref().map(|from| &from.print);
    let meta = other.map_or_else(|| setup.meta(s), |print| Some(&print.meta));
    let qbox = qbox::derive(&s.printer);
    let has_box = qbox.box_count > 0;
    let use_box = qbox::box_enabled(&s.printer);
    let external = has_box && use_box && external_chosen(setup);
    let tools = other.map(|print| (print.tools(), true)).or_else(|| meta.map(file_tools));
    let defaults = choice_defaults(&s.printer);
    let chosen = PrintChoice {
        mesh: setup.mesh.clone().unwrap_or_else(|| defaults.mesh.clone()),
        polar_cooler: defaults.polar_cooler.map(|d| setup.polar_cooler.unwrap_or(d)),
    };
    let mapping_ok = match &tools {
        Some((list, named)) if has_box && use_box => {
            let missing = list.iter().filter(|t| !setup.mapping.contains_key(&t.tool)).count();
            if *named {
                missing == 0
            } else {
                missing < list.len()
            }
        }
        _ => true,
    };
    let busy = s.printer.job_active();
    let ready = s.connected && s.printer.ready();
    let drying = crate::data::bed_dry::drying(&s.printer);
    let time_ok = setup.later.is_none_or(|w| w.allowed(s.now));
    let has_queue = other.is_none() && super::files::queue_offered(s);
    let queues = has_queue && (setup.queue || busy || drying);
    let startable = queues || (!busy && !drying && mapping_ok && time_ok);
    let can_start =
        ready && startable && !setup.starting && meta.is_some() && (other.is_none() || other_queues::free(s));
    Info {
        meta,
        qbox,
        has_box,
        use_box,
        external,
        tools,
        defaults,
        chosen,
        mapping_ok,
        busy,
        drying,
        has_queue,
        queues,
        can_start,
    }
}

/// The page's title: the file with the plate it prints, or how many.
pub fn title(s: &State, setup: &Setup) -> String {
    let plate = setup.other.as_ref().map_or(setup.plate, |from| from.print.plate);
    let plates = s.files.meta(&setup.filename).map_or(0, |meta| meta.plates.len());
    if plate.is_some() || setup.other.is_some() || plates < 2 {
        return print_queue::print_name(&print_key(&setup.filename, plate), s.language());
    }
    let plates = queue_text::plural(s.language(), "plates", plates as u64, &[]);
    format!("{} · {plates}", format::display_name(&setup.filename))
}

/// Each tool's slot as the queue takes them, None for one still to be chosen. A file that doesn't name its tools lists
/// every filament of its project, so once one has a slot, the others are left out.
pub fn queue_slots(tools: &[FileTool], named: bool, mapping: &BTreeMap<u32, usize>) -> BTreeMap<u32, Option<usize>> {
    tools
        .iter()
        .map(|t| (t.tool, mapping.get(&t.tool).copied()))
        .filter(|(_, slot)| named || slot.is_some() || mapping.is_empty())
        .collect()
}

/// The slots the print would be queued with: none with Use QIDI Box off, when everything is on the external spool.
fn draft_slots(i: &Info, setup: &Setup) -> BTreeMap<u32, Option<usize>> {
    match &i.tools {
        Some((tools, named)) if i.has_box && i.use_box => queue_slots(tools, *named, &setup.mapping),
        _ => BTreeMap::new(),
    }
}

/// What Add to queue sends with the file.
pub fn queue_choices(i: &Info, setup: &Setup) -> Choices {
    Choices::new(draft_slots(i, setup), &i.chosen, &i.defaults)
}

/// What taking another printer's print sends: a slot for every tool, the external spool's with Use QIDI Box off.
pub fn take_choices(i: &Info, setup: &Setup) -> Choices {
    let on_box = i.has_box && i.use_box;
    let slot = |tool: u32| if on_box { setup.mapping.get(&tool).copied() } else { Some(EXTERNAL_SLOT) };
    let tools = i.tools.iter().flat_map(|(tools, _)| tools);
    Choices::new(tools.map(|t| (t.tool, slot(t.tool))).collect(), &i.chosen, &i.defaults)
}

/// The warnings for spools that may be too short, after the prints ahead of it when it's queued.
fn short_texts(s: &State, setup: &Setup, i: &Info) -> Vec<String> {
    let Some(queue) = print_queue::queue(&s.printer) else { return Vec::new() };
    let at = if i.queues { Place::Last } else { Place::First };
    let draft = Draft { meta: i.meta, slots: draft_slots(i, setup), copies: 1, at };
    let needs = print_queue::queue_needs(s, &queue, |file| s.queue_meta(file), Some(&draft)).draft.unwrap_or_default();
    needs.short.iter().map(|short| print_queue::short_text(short, 1, s.language())).collect()
}

/// The Klipper scripts and Moonraker call Start print sends, in order (`PrintDialog`'s `start`): each tool's source
/// while Use QIDI Box is on (slot 16 for every tool on the external spool), the print's choices when they differ from
/// the printer's, then the print. With Use QIDI Box off no source is saved. `enable_box` is never saved here.
pub fn start_scripts(s: &State, setup: &Setup) -> (Option<String>, Option<String>) {
    let i = info(s, setup);
    let lines: Vec<String> =
        sources(&i, setup).into_iter().map(|(tool, slot)| crate::data::commands::map_tool(tool, slot)).collect();
    let mapping = (!lines.is_empty()).then(|| lines.join("\n"));
    (mapping, crate::data::commands::print_choice(&setup.filename, &i.chosen, &i.defaults))
}

/// Each of the file's tools and its chosen source, while Use QIDI Box is on.
fn sources(i: &Info, setup: &Setup) -> Vec<(u32, usize)> {
    match &i.tools {
        Some((tools, _)) if i.has_box && i.use_box => {
            tools.iter().filter_map(|t| setup.mapping.get(&t.tool).map(|slot| (t.tool, *slot))).collect()
        }
        _ => Vec::new(),
    }
}

/// With Later, the one line Schedule sends and the time it schedules: what Start print would send then, which the
/// printer sends itself at that time.
pub fn schedule_script(s: &State, setup: &Setup) -> Option<(String, f64)> {
    let at = setup.later?.epoch();
    let i = info(s, setup);
    let script =
        crate::data::commands::print_schedule(&setup.filename, at, &sources(&i, setup), &i.chosen, &i.defaults);
    Some((script, at))
}

/// The external spool is chosen: every tool is on it, since one spool feeds the whole print.
pub fn external_chosen(setup: &Setup) -> bool {
    setup.mapping.values().any(|slot| *slot == EXTERNAL_SLOT)
}

/// A Box slot touched for a tool: chosen, or cleared when it was. From the external spool, every tool leaves it, and
/// the others are matched again to the Box slots left, as the print setup first matched them.
pub fn choose_slot(setup: &mut Setup, tools: &[FileTool], slots: &[Slot], tool: u32, slot: usize) {
    if external_chosen(setup) {
        let others: Vec<FileTool> = tools.iter().filter(|t| t.tool != tool).cloned().collect();
        let left: Vec<Slot> = slots.iter().filter(|s| s.index != slot).cloned().collect();
        setup.mapping = match_slots(&others, &left);
        setup.mapping.insert(tool, slot);
    } else if setup.mapping.get(&tool) == Some(&slot) {
        setup.mapping.remove(&tool);
    } else {
        setup.mapping.insert(tool, slot);
    }
}

/// The external spool touched: every tool on it, or, when it was chosen, every tool back on its matched Box slot.
pub fn choose_external(setup: &mut Setup, tools: &[FileTool], slots: &[Slot]) {
    setup.mapping = if external_chosen(setup) {
        match_slots(tools, slots)
    } else {
        tools.iter().map(|t| (t.tool, EXTERNAL_SLOT)).collect()
    };
}

fn act(a: FilesAction) -> Action {
    Action::Files(a)
}

pub fn draw(ui: &mut Ui<Action>, s: &State, setup: &Setup) {
    let i = info(s, setup);
    let (left, right) = content().split_left(LEFT_W, GAP);
    left_card(ui, s, setup, &i, left);
    // Drawn once where it's scrolled to, which a drag keeps within the column; only when the column has since got
    // shorter is it drawn again, scrolled back to its end.
    let mark = ui.mark();
    let scroll = setup.scroll.max(0.0);
    let height = right_column(ui, s, setup, &i, right, scroll);
    let most = scroll::overflow(height, right.h);
    setup.most.set(most);
    if scroll > most {
        ui.rewind(mark);
        right_column(ui, s, setup, &i, right, most);
    }
    scroll::clip(ui, right, mark.1, right.x - GAP / 2.0);
}

/// What opens over the print setup: the bed mesh picker.
pub fn over(ui: &mut Ui<Action>, s: &State, setup: &Setup) {
    if setup.choosing_mesh {
        let i = info(s, setup);
        let profiles = s.files.profiles.clone().unwrap_or_default();
        let mut labels: Vec<(String, String)> = vec![(String::new(), ui.tr("Measure the print’s area").to_string())];
        labels.extend(profiles.iter().map(|p| {
            let label = match s.language() {
                crate::data::i18n::Language::Hungarian => format!("Betöltés · {p}"),
                crate::data::i18n::Language::English => format!("Load {p}"),
                crate::data::i18n::Language::French => format!("Charger {p}"),
                crate::data::i18n::Language::Russian => format!("Загрузить {p}"),
                crate::data::i18n::Language::Chinese => format!("加载 {p}"),
                crate::data::i18n::Language::Japanese => format!("{p} を読み込む"),
            };
            (p.clone(), label)
        }));
        if !i.chosen.mesh.is_empty() && !profiles.contains(&i.chosen.mesh) {
            let label = match s.language() {
                crate::data::i18n::Language::Hungarian => format!("Betöltés · {} (nincs mentve)", i.chosen.mesh),
                crate::data::i18n::Language::English => format!("Load {} (not saved)", i.chosen.mesh),
                crate::data::i18n::Language::French => format!("Charger {} (non enregistré)", i.chosen.mesh),
                crate::data::i18n::Language::Russian => format!("Загрузить {} (не сохранено)", i.chosen.mesh),
                crate::data::i18n::Language::Chinese => format!("加载 {}（未保存）", i.chosen.mesh),
                crate::data::i18n::Language::Japanese => format!("{} を読み込む（未保存）", i.chosen.mesh),
            };
            labels.push((i.chosen.mesh.clone(), label));
        }
        let choices: Vec<Choice<Action>> = labels
            .iter()
            .map(|(value, label)| Choice {
                label,
                action: act(FilesAction::Mesh(value.clone())),
                chosen: *value == i.chosen.mesh,
            })
            .collect();
        picker::picker(ui, crate::screens::frame::screen(), ui.tr("Bed mesh"), &choices, act(FilesAction::CloseMenu));
    }
}

/// The left card: the picture, the slicer's numbers, and Start print.
fn left_card(ui: &mut Ui<Action>, s: &State, setup: &Setup, i: &Info, r: Rect) {
    let t = ui.theme;
    let warn = t.warn;
    widgets::card(ui, r);
    let inner = r.inset(12.0);
    let pic = Rect::new(inner.x, inner.y, inner.w, 150.0);
    match &setup.other {
        Some(from) => {
            let key = (from.printer.clone(), from.print.id.clone(), THUMB);
            image(ui, s.others.pictures.get(&key), pic)
        }
        None => picture(ui, s, &setup.key(), pic),
    }
    let m = i.meta;
    let dash = || "—".to_string();
    let stats = [
        (
            ui.tr("Time"),
            m.and_then(|m| m.estimated_time).map(|t| format::duration(t, s.language())).unwrap_or_else(dash),
        ),
        (
            ui.tr("Filament"),
            m.and_then(|m| m.filament_weight_total).map(|g| format::weight(g, s.language())).unwrap_or_else(dash),
        ),
        (
            ui.tr("Layer"),
            m.and_then(|m| m.layer_height)
                .map(|h| match s.language() {
                    crate::data::i18n::Language::Hungarian => format!("{h:.2} mm"),
                    crate::data::i18n::Language::English => format!("{h:.2} mm"),
                    crate::data::i18n::Language::French => format!("{h:.2} mm"),
                    crate::data::i18n::Language::Russian => format!("{h:.2} мм"),
                    crate::data::i18n::Language::Chinese => format!("{h:.2} mm"),
                    crate::data::i18n::Language::Japanese => format!("{h:.2} mm"),
                })
                .unwrap_or_else(dash),
        ),
        (ui.tr("Slicer"), m.and_then(|m| m.slicer.as_deref()).map(slicer_name).unwrap_or_else(dash)),
    ];
    let start = Rect::new(inner.x, inner.bottom() - 56.0, inner.w, 56.0);
    if let Some(from) = &setup.other {
        let y = file_stats(ui, inner.x, pic.bottom() + 12.0, inner.w, &stats[..2]) + 12.0;
        let (ink_2, style) = (t.ink_2, TextStyle::new(15.0, 400));
        ui.push(Step::Icon {
            icon: Icon::Printer,
            x: inner.x,
            y: y + (lh(15.0) - 16.0) / 2.0,
            size: 16.0,
            color: ink_2,
        });
        let text = queue_text::text(s.language(), "other.from", &[("name", &from.name)]);
        widgets::text_fit(ui, inner.x + 23.0, y, lh(15.0), &text, style, ink_2, inner.w - 23.0);
        let words = queue_text::text(s.language(), "other.clear_print", &[]);
        let icon = if setup.starting { Icon::LoaderCircle } else { Icon::Play };
        let action = act(FilesAction::Start);
        return plate::answer(ui, start, ButtonKind::Primary, (icon, 20.0), &words, 17.0, action, i.can_start);
    }
    file_stats(ui, inner.x, pic.bottom() + 8.0, inner.w, &stats);
    if i.queues {
        let add = queue_text::text(s.language(), "add", &[]);
        // The icon goes, and then the text gets smaller, when the label wouldn't keep its padding, as in Russian.
        let iconed = Label::new(&add, 19.0).icon(Icon::ListPlus, 20.0);
        let labels = [iconed, Label::new(&add, 19.0), Label::new(&add, 16.0)];
        let label = labels.into_iter().find(|l| l.width(ui) <= start.w).unwrap_or(Label::new(&add, 15.0));
        widgets::button(ui, start, ButtonKind::Primary, label, act(FilesAction::Start), i.can_start);
        return;
    }
    if i.busy {
        let style = TextStyle::new(14.0, SEMIBOLD);
        let lines =
            widgets::wrap(ui, ui.tr("A print is running. Start this one after it finishes."), &style, inner.w, 3);
        let mut y = start.y - 8.0 - lines.len() as f32 * lh(14.0);
        for line in lines {
            widgets::text(ui, inner.x, y, lh(14.0), &line, style, warn);
            y += lh(14.0);
        }
    }
    // While the bed dries Start is hidden, and the line in its place says why.
    if i.drying {
        let style = TextStyle::new(14.0, SEMIBOLD);
        let lines =
            widgets::wrap(ui, ui.tr("Filament is drying on the bed. Stop the dry to print."), &style, inner.w, 3);
        let mut y = start.bottom() - lines.len() as f32 * lh(14.0);
        for line in lines {
            widgets::text(ui, inner.x, y, lh(14.0), &line, style, warn);
            y += lh(14.0);
        }
        return;
    }
    let label = ui.tr(match (setup.later.is_some(), setup.starting) {
        (true, _) => "Schedule",
        (false, true) => "Starting…",
        (false, false) => "Start print",
    });
    widgets::button(
        ui,
        start,
        ButtonKind::Primary,
        Label::new(label, 19.0).icon(Icon::Play, 20.0),
        act(FilesAction::Start),
        i.can_start,
    );
}

/// A file's picture on its well.
pub(super) fn picture(ui: &mut Ui<Action>, s: &State, file: &str, pic: Rect) {
    image(ui, s.files.thumb(file, THUMB), pic);
}

/// A picture on its well, or an icon without one.
fn image(ui: &mut Ui<Action>, image: Option<&Rc<Image>>, pic: Rect) {
    let (inset, ink_3) = (ui.theme.inset, ui.theme.ink_3);
    ui.push(Step::Box { r: pic, radius: 12.0, fill: inset, ring: None });
    match image {
        Some(img) => {
            let (x, y) =
                ((pic.center_x() - img.width as f32 / 2.0).round(), (pic.center_y() - img.height as f32 / 2.0).round());
            ui.push(Step::Image {
                image: img.clone(),
                x: x as i32,
                y: y as i32,
                clip: pic,
                radii: [12.0; 4],
                opacity: 1.0,
            });
        }
        None => ui.push(Step::Icon {
            icon: Icon::Layers,
            x: pic.center_x() - 14.0,
            y: pic.center_y() - 14.0,
            size: 28.0,
            color: ink_3,
        }),
    }
}

/// The slicer's numbers under the picture, two in a row, each under its label. Returns where they end.
pub(super) fn file_stats(ui: &mut Ui<Action>, x: f32, top: f32, w: f32, stats: &[(&str, String)]) -> f32 {
    let ink = ui.theme.ink;
    let col_w = (w - 8.0) / 2.0;
    let stat_h = lh(12.5) + 19.0 * 1.25;
    for (n, (k, v)) in stats.iter().enumerate() {
        let x = x + (n % 2) as f32 * (col_w + 8.0);
        let y = top + (n / 2) as f32 * (stat_h + 6.0);
        widgets::section_label(ui, x, y, k);
        // Smaller where a long time wouldn't fit, as in Russian.
        let sizes = [18.0, 16.0, 15.0];
        let fits = |size: &f32| ui.measure(v, &TextStyle::new(*size, BOLD)) <= col_w;
        let size = sizes.into_iter().find(fits).unwrap_or(14.0);
        widgets::text_fit(ui, x, y + lh(12.5), 19.0 * 1.25, v, TextStyle::new(size, BOLD), ink, col_w);
    }
    top + stats.len().div_ceil(2) as f32 * (stat_h + 6.0) - 6.0
}

/// How a note reads: an error, a warning, or something to know.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Tone {
    Bad,
    Warn,
    Info,
}

/// A tinted note with an icon, wrapped to `w`. Returns its height.
pub(super) fn note(ui: &mut Ui<Action>, x: f32, y: f32, w: f32, text: &str, tone: Tone, draw: bool) -> f32 {
    let t = ui.theme;
    let (fill, icon, icon_color) = match tone {
        Tone::Bad => (t.bad_tint, Icon::TriangleAlert, t.bad),
        Tone::Warn => (t.warn_tint, Icon::TriangleAlert, t.warn),
        Tone::Info => (t.inset, Icon::Info, t.info),
    };
    let ink = t.ink;
    let style = TextStyle::new(14.0, 400);
    let lines = widgets::wrap(ui, text, &style, w - 24.0 - 16.0 - 8.0, 4);
    let h = 8.0 + lines.len() as f32 * lh(14.0) + 8.0;
    if draw {
        ui.push(Step::Box { r: Rect::new(x, y, w, h), radius: 8.0, fill, ring: None });
        ui.push(Step::Icon { icon, x: x + 12.0, y: y + 8.0 + (lh(14.0) - 16.0) / 2.0, size: 16.0, color: icon_color });
        let mut ly = y + 8.0;
        for line in lines {
            widgets::text(ui, x + 12.0 + 16.0 + 8.0, ly, lh(14.0), &line, style, ink);
            ly += lh(14.0);
        }
    }
    h
}

/// That a file is for another nozzle size than the fitted hotend's, with the way to change the hotend. The print
/// starts either way. Returns the height with the gap under it, 0 where there's nothing to say.
pub(super) fn nozzle_note(ui: &mut Ui<Action>, s: &State, meta: &FileMeta, r: Rect) -> f32 {
    let Some((nozzle, fitted)) = hotends::other_nozzle(s, meta) else { return 0.0 };
    let (fill, warn, ink) = (ui.theme.warn_tint, ui.theme.warn, ui.theme.ink);
    let label = Label::new(ui.tr("Change"), 16.0);
    let button_w = (label.width(ui) + 24.0).max(96.0);
    let text = ui.tr("This file is for a {size} mm nozzle, and the hotend is set to {name}.");
    let text =
        text.replace("{size}", &crate::data::gcode::number(nozzle)).replace("{name}", &fitted.label(ui.locale()));
    let style = TextStyle::new(14.0, 400);
    let lines = widgets::wrap(ui, &text, &style, r.w - 36.0 - 10.0 - button_w - 8.0, 4);
    let card = Rect::new(r.x, r.y, r.w, (lines.len() as f32 * lh(14.0) + 16.0).max(60.0));
    widgets::rounded(ui, card, 8.0, fill);
    let (mid, mut y) = (card.center_y(), card.center_y() - lines.len() as f32 * lh(14.0) / 2.0);
    ui.push(Step::Icon { icon: Icon::TriangleAlert, x: card.x + 12.0, y: mid - 8.0, size: 16.0, color: warn });
    for line in &lines {
        widgets::text(ui, card.x + 36.0, y, lh(14.0), line, style, ink);
        y += lh(14.0);
    }
    let button = Rect::new(card.right() - 8.0 - button_w, mid - 22.0, button_w, 44.0);
    widgets::button(ui, button, ButtonKind::Plain, label, Action::Hotend(hotend::Act::Open(nozzle)), hotends::free(s));
    card.h + GAP
}

/// The right column, scrolled by `scroll`. Returns its height.
fn right_column(ui: &mut Ui<Action>, s: &State, setup: &Setup, i: &Info, r: Rect, scroll: f32) -> f32 {
    let mut y = r.y - scroll;
    if let Some(e) = &setup.error {
        y += note(ui, r.x, y, r.w, e, Tone::Bad, true) + GAP;
    }
    if let Some(meta) = i.meta {
        y += nozzle_note(ui, s, meta, Rect::new(r.x, y, r.w, 0.0));
    }
    if let (true, Some((tools, _))) = (i.has_box, &i.tools) {
        let card = SourceCard {
            tools,
            mapping: &setup.mapping,
            qbox: &i.qbox,
            use_box: i.use_box,
            offers_external: false,
            other: setup.other.as_deref().map(|from| &from.print),
            enabled: !setup.starting,
            title: Some(ui.tr("Filament source")),
            notes: source_notes(s, i),
            slot: |tool, slot| act(FilesAction::Slot(tool, slot)),
            external: act(FilesAction::External),
        };
        y += box_card(ui, s, &card, Rect::new(r.x, y, r.w, 0.0)) + GAP;
    }
    for text in short_texts(s, setup, i) {
        y += note(ui, r.x, y, r.w, &text, Tone::Warn, true) + GAP;
    }
    let polar = i.chosen.polar_cooler;
    let card_h = OPTION_ROW * if polar.is_some() { 2.0 } else { 1.0 };
    options_card(ui, s, setup, i, Rect::new(r.x, y, r.w, card_h));
    y += card_h + GAP;
    if setup.other.is_some() {
        return y - GAP - (r.y - scroll);
    }
    // Later is offered where Start print is, which the bed's dry hides, and so does a print on a printer with a queue.
    if !i.drying && !(i.busy && i.has_queue) {
        y += start_card(ui, s, setup, i.has_queue, Rect::new(r.x, y, r.w, 0.0)) + GAP;
        if let (Some(_), Some(old)) = (setup.later, schedule::scheduled(&s.printer)) {
            let text = schedule::replaces_text(&old, s.twelve_hour, s.language());
            y += note(ui, r.x, y, r.w, &text, Tone::Info, true) + GAP;
        }
    }
    let ink_3 = ui.theme.ink_3;
    widgets::text_fit(ui, r.x + 4.0, y, lh(14.0), ui.tr(FOOTNOTE), TextStyle::new(14.0, 400), ink_3, r.w - 8.0);
    y += lh(14.0);
    y - (r.y - scroll)
}

/// The notes under the sources: the Box is off, a filament still to be chosen, and nothing at the toolhead for a print
/// from the external spool. A print that's queued needs none of the last two yet.
fn source_notes(s: &State, i: &Info) -> Vec<(String, Tone)> {
    let toolhead_empty =
        s.printer.get("filament_switch_sensor filament_switch_sensor", "filament_detected").as_bool() == Some(false);
    let tr = |text| crate::data::i18n::text(s.language(), text).to_string();
    let mut notes = Vec::new();
    if !i.use_box {
        notes.push((tr("The QIDI Box is off. Turn it on from the Box tab."), Tone::Info));
    } else if !i.mapping_ok && !i.queues {
        notes.push((tr("Choose a Box slot or the external spool for every filament."), Tone::Warn));
    }
    if (!i.use_box || i.external) && toolhead_empty && !i.queues {
        let text = "No filament is detected at the toolhead. Load the external spool before printing.";
        notes.push((tr(text), Tone::Warn));
    }
    notes
}

/// Each tool's source, for the print options and a queued print's page.
pub(super) struct SourceCard<'a> {
    pub tools: &'a [FileTool],
    pub mapping: &'a BTreeMap<u32, usize>,
    pub qbox: &'a BoxState,
    pub use_box: bool,
    /// With Use QIDI Box off, the external spool can be chosen, for a print queued with Box slots.
    pub offers_external: bool,
    /// Another printer's print, which has its slots in an order of its own.
    pub other: Option<&'a OtherPrint>,
    pub enabled: bool,
    pub title: Option<&'a str>,
    pub notes: Vec<(String, Tone)>,
    /// What a tool's slot and the external spool send.
    pub slot: fn(u32, usize) -> Action,
    pub external: Action,
}

/// Each tool's source: its matching Box slots and the external spool, or, with Use QIDI Box off, the external spool.
/// Returns the card's height.
pub(super) fn box_card(ui: &mut Ui<Action>, s: &State, card: &SourceCard, r: Rect) -> f32 {
    let t = ui.theme;
    let ink = t.ink;
    let inner_x = r.x + 12.0;
    let inner_w = r.w - 24.0;
    let mut rows: Vec<(f32, Box<dyn Fn(&mut Ui<Action>, f32)>)> = Vec::new();
    let enabled = card.enabled;
    let slot_w = inner_w - LABEL_W - 8.0;
    let per_row = 2usize;
    let external = card.qbox.slot(EXTERNAL_SLOT).cloned().unwrap_or_default();
    for tool in card.tools {
        let label = format!("T{} · {}", tool.tool, if tool.kind.is_empty() { "?" } else { &tool.kind });
        let color = tool.color;
        let offered = match card.other {
            _ if !card.use_box => Vec::new(),
            Some(print) => print.slots(tool, &card.qbox.slots),
            None => slots_for_tool(tool, &card.qbox.slots),
        };
        let options: Vec<Slot> = offered.into_iter().cloned().collect();
        let chosen = card.mapping.get(&tool.tool).copied();
        let tool_n = tool.tool;
        let kind = tool.kind.clone();
        let external = external.clone();
        let use_box = card.use_box;
        let (h, body): (f32, Box<dyn Fn(&mut Ui<Action>, f32)>) = if !use_box && !card.offers_external {
            (
                28.0,
                Box::new(move |ui: &mut Ui<Action>, y: f32| {
                    let ink_3 = ui.theme.ink_3;
                    widgets::text(
                        ui,
                        inner_x + LABEL_W + 8.0,
                        y + (28.0 - lh(15.0)) / 2.0,
                        lh(15.0),
                        ui.tr("External spool"),
                        TextStyle::new(15.0, 400),
                        ink_3,
                    );
                }),
            )
        } else {
            // The Box slots, then the external spool; with no Box slot to offer, why beside it.
            let cells = options.len() + 1 + (use_box && options.is_empty()) as usize;
            let n_rows = cells.div_ceil(per_row);
            let h = n_rows as f32 * SLOT_H + (n_rows as f32 - 1.0) * 8.0;
            (
                h,
                Box::new(move |ui: &mut Ui<Action>, y: f32| {
                    let w = (slot_w - 8.0 * (per_row as f32 - 1.0)) / per_row as f32;
                    let cell = |n: usize| {
                        Rect::new(
                            inner_x + LABEL_W + 8.0 + (n % per_row) as f32 * (w + 8.0),
                            y + (n / per_row) as f32 * (SLOT_H + 8.0),
                            w,
                            SLOT_H,
                        )
                    };
                    for (n, slot) in options.iter().enumerate() {
                        let on = chosen == Some(slot.index);
                        let action = (card.slot)(tool_n, slot.index);
                        slot_choice(ui, cell(n), slot, s.slot_left(slot.index), on, action, enabled);
                    }
                    let ext = cell(options.len());
                    let on = chosen == Some(EXTERNAL_SLOT);
                    let left = s.slot_left(EXTERNAL_SLOT);
                    external_choice(ui, ext, &external, left, on, card.external.clone(), enabled);
                    if use_box && options.is_empty() {
                        let ink_3 = ui.theme.ink_3;
                        let msg = if kind.is_empty() {
                            ui.tr("No matching filament is loaded in the Box.").to_string()
                        } else {
                            match s.language() {
                                crate::data::i18n::Language::Hungarian => {
                                    format!("Nincs {kind} szál a Boxban.")
                                }
                                crate::data::i18n::Language::English => {
                                    format!("No {kind} filament is loaded in the Box.")
                                }
                                crate::data::i18n::Language::French => {
                                    format!("Aucun filament {kind} n’est chargé dans la Box.")
                                }
                                crate::data::i18n::Language::Russian => format!("В Box не загружен филамент {kind}."),
                                crate::data::i18n::Language::Chinese => {
                                    format!("Box 中没有加载 {kind} 耗材。")
                                }
                                crate::data::i18n::Language::Japanese => {
                                    format!("Box に {kind} のフィラメントがロードされていません。")
                                }
                            }
                        };
                        let r = cell(1);
                        let style = TextStyle::new(14.0, 400);
                        let lines = widgets::wrap(ui, &msg, &style, r.w, 2);
                        let mut ly = r.center_y() - lines.len() as f32 * lh(14.0) / 2.0;
                        for line in lines {
                            widgets::text(ui, r.x, ly, lh(14.0), &line, style, ink_3);
                            ly += lh(14.0);
                        }
                    }
                }),
            )
        };
        let label_h = h.min(SLOT_H);
        rows.push((
            h,
            Box::new(move |ui: &mut Ui<Action>, y: f32| {
                let ink = ui.theme.ink;
                let line_strong = ui.theme.line_strong;
                let cy = y + label_h / 2.0;
                let dot = color.unwrap_or(Color::TRANSPARENT);
                let ring = color.is_none().then(|| Ring::inset(line_strong, 1.0));
                ui.push(Step::Box { r: Rect::new(inner_x, cy - 6.0, 12.0, 12.0), radius: 6.0, fill: dot, ring });
                widgets::text_fit(
                    ui,
                    inner_x + 18.0,
                    cy - lh(15.0) / 2.0,
                    lh(15.0),
                    &label,
                    TextStyle::new(15.0, SEMIBOLD),
                    ink,
                    LABEL_W - 18.0,
                );
                body(ui, y);
            }),
        ));
    }
    let notes = &card.notes;
    // Without a title the first row starts at the card's padding.
    let head = if card.title.is_some() { TOGGLE_ROW } else { -10.0 };
    let mut h = 12.0 + head;
    for (rh, _) in &rows {
        h += 10.0 + rh;
    }
    let note_h: Vec<f32> =
        notes.iter().map(|(text, tone)| note(ui, inner_x, 0.0, inner_w, text, *tone, false)).collect();
    for nh in &note_h {
        h += 10.0 + nh;
    }
    h += 12.0;
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h));
    let top = r.y + 12.0;
    if let Some(title) = card.title {
        let y = top + (TOGGLE_ROW - lh(17.0)) / 2.0;
        widgets::text(ui, inner_x, y, lh(17.0), title, TextStyle::new(17.0, BOLD), ink);
    }
    let mut y = top + head;
    for (rh, row) in &rows {
        y += 10.0;
        row(ui, y);
        y += rh;
    }
    for ((text, tone), nh) in notes.iter().zip(note_h) {
        y += 10.0;
        note(ui, inner_x, y, inner_w, text, *tone, true);
        y += nh;
    }
    h
}

/// The external spool as a choice beside the Box slots: its spool, "External", and its filament when set.
fn external_choice(
    ui: &mut Ui<Action>,
    r: Rect,
    ext: &Slot,
    left: Option<f32>,
    on: bool,
    action: Action,
    enabled: bool,
) {
    let shown = Slot {
        label: crate::data::i18n::text(ui.locale(), "External").into(),
        name: ext
            .name
            .clone()
            .or_else(|| ext.kind.clone())
            .or_else(|| Some(crate::data::i18n::text(ui.locale(), "Not set").into())),
        present: true,
        ..ext.clone()
    };
    slot_choice(ui, r, &shown, left, on, action, enabled);
}

/// The mockups' `SlotChoice`: the slot's spool with what's `left` on it, its label, and its filament's name.
fn slot_choice(ui: &mut Ui<Action>, r: Rect, slot: &Slot, left: Option<f32>, on: bool, action: Action, enabled: bool) {
    let t = ui.theme;
    let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
    widgets::button(ui, r, kind, Label::new(ui.tr(""), 16.0), action, enabled);
    let fade = |c: Color| if enabled { c } else { c.with_alpha(0.45) };
    let (label_ink, name_ink) = (fade(if on { t.accent_ink } else { t.ink }), fade(t.ink_2));
    widgets::spool_left(ui, (r.x + 10.0 + 18.0, r.center_y()), 30.0, slot.color, slot.present, false, left);
    let tx = r.x + 10.0 + 36.0 + 8.0;
    // The mockup's names run into the right padding a little before they're cut.
    let tw = r.right() - 4.0 - tx;
    let top = r.center_y() - (16.0 * 1.25 + 13.5 * 1.25) / 2.0;
    widgets::text_fit(ui, tx, top, 16.0 * 1.25, &slot.label, TextStyle::new(16.0, BOLD), label_ink, tw);
    let name = slot.name.clone().or_else(|| slot.kind.clone()).unwrap_or_default();
    widgets::text_fit(ui, tx, top + 16.0 * 1.25, 13.5 * 1.25, &name, TextStyle::new(13.5, 400), name_ink, tw);
}

/// The bed mesh and the polar cooler.
fn options_card(ui: &mut Ui<Action>, s: &State, setup: &Setup, i: &Info, r: Rect) {
    let t = ui.theme;
    let (ink, inset, line, line_strong, hover) = (t.ink, t.inset, t.line, t.line_strong, t.hover_2);
    widgets::card(ui, r);
    let x = r.x + 12.0;
    let right = r.right() - 12.0;
    widgets::text(
        ui,
        x,
        r.y + (OPTION_ROW - lh(17.0)) / 2.0,
        lh(17.0),
        ui.tr("Bed mesh"),
        TextStyle::new(17.0, BOLD),
        ink,
    );
    let profiles = s.files.profiles.as_deref().unwrap_or(&[]);
    let mesh_label = if i.chosen.mesh.is_empty() {
        ui.tr("Measure the print’s area").to_string()
    } else if profiles.contains(&i.chosen.mesh) {
        match s.language() {
            crate::data::i18n::Language::Hungarian => format!("Betöltés · {}", i.chosen.mesh),
            crate::data::i18n::Language::English => format!("Load {}", i.chosen.mesh),
            crate::data::i18n::Language::French => format!("Charger {}", i.chosen.mesh),
            crate::data::i18n::Language::Russian => format!("Загрузить {}", i.chosen.mesh),
            crate::data::i18n::Language::Chinese => format!("加载 {}", i.chosen.mesh),
            crate::data::i18n::Language::Japanese => format!("{} を読み込む", i.chosen.mesh),
        }
    } else {
        match s.language() {
            crate::data::i18n::Language::Hungarian => format!("Betöltés · {} (nincs mentve)", i.chosen.mesh),
            crate::data::i18n::Language::English => format!("Load {} (not saved)", i.chosen.mesh),
            crate::data::i18n::Language::French => format!("Charger {} (non enregistré)", i.chosen.mesh),
            crate::data::i18n::Language::Russian => format!("Загрузить {} (не сохранено)", i.chosen.mesh),
            crate::data::i18n::Language::Chinese => format!("加载 {}（未保存）", i.chosen.mesh),
            crate::data::i18n::Language::Japanese => format!("{} を読み込む（未保存）", i.chosen.mesh),
        }
    };
    let style = TextStyle::new(16.0, CONTROL);
    let label_room = right - x - ui.measure(ui.tr("Bed mesh"), &TextStyle::new(17.0, BOLD)) - 12.0;
    let w = (12.0 + ui.measure(&mesh_label, &style) + 7.0 + 18.0 + 12.0).clamp(240.0, label_room);
    let b = Rect::new(right - w, r.y + (OPTION_ROW - 48.0) / 2.0, w, 48.0);
    let action = act(FilesAction::MeshMenu);
    let enabled = !setup.starting;
    let fill = if enabled && ui.is_pressed(&action) { hover } else { inset };
    ui.push(Step::Box { r: b, radius: 10.0, fill, ring: Some(Ring::outset(line_strong, 1.0)) });
    let text = ui.fit(&mesh_label, &style, b.w - 12.0 - 7.0 - 18.0 - 12.0);
    widgets::text(ui, b.x + 12.0, b.center_y() - lh(16.0) / 2.0, lh(16.0), &text, style, ink);
    ui.push(Step::Icon {
        icon: Icon::ChevronDown,
        x: b.right() - 12.0 - 18.0,
        y: b.center_y() - 9.0,
        size: 18.0,
        color: ink,
    });
    if enabled {
        ui.hit(b, action);
    }
    if let Some(on) = i.chosen.polar_cooler {
        let row = Rect::new(r.x, r.y + OPTION_ROW, r.w, OPTION_ROW);
        ui.push(Step::Box { r: Rect::new(row.x, row.y, row.w, 1.0), radius: 0.0, fill: line, ring: None });
        let body_y = row.y + 1.0;
        let body_h = OPTION_ROW - 1.0;
        widgets::text(
            ui,
            x,
            body_y + (body_h - lh(17.0)) / 2.0,
            lh(17.0),
            ui.tr("Polar cooler"),
            TextStyle::new(17.0, BOLD),
            ink,
        );
        let ty = body_y + (body_h - TOGGLE_ROW) / 2.0;
        toggle::toggle(ui, right - toggle::WIDTH, ty, on, row, act(FilesAction::PolarCooler(!on)), enabled);
    }
}

/// Start: Now, Later, or with a queue Queue, and with Later the date and the time on the printer's clock. Returns its
/// height.
fn start_card(ui: &mut Ui<Action>, s: &State, setup: &Setup, has_queue: bool, r: Rect) -> f32 {
    let t = ui.theme;
    let (ink, line) = (t.ink, t.line);
    let h = OPTION_ROW * if setup.later.is_some() { 3.0 } else { 1.0 };
    widgets::card(ui, Rect::new(r.x, r.y, r.w, h));
    let x = r.x + 12.0;
    let right = r.right() - 12.0;
    let enabled = !setup.starting;
    let label = |ui: &mut Ui<Action>, y: f32, text: &str| {
        widgets::text(ui, x, y + (OPTION_ROW - lh(17.0)) / 2.0, lh(17.0), text, TextStyle::new(17.0, BOLD), ink);
    };
    let start = s.language().select("Start", "Запуск");
    label(ui, r.y, start);
    let queue = has_queue.then(|| queue_text::text(s.language(), "title", &[]));
    let queued = has_queue && setup.queue;
    let mut choices = vec![
        (ui.tr("Now"), !queued && setup.later.is_none(), FilesAction::Later(false)),
        (ui.tr("Later"), !queued && setup.later.is_some(), FilesAction::Later(true)),
    ];
    // A scheduled print is of the whole file.
    choices.retain(|(.., action)| setup.plate.is_none() || *action != FilesAction::Later(true));
    choices.extend(queue.as_deref().map(|queue| (queue, queued, FilesAction::ToQueue)));
    // Each as wide as its word needs, and at least 96 while there's room beside the row's label, which French's words
    // leave little of.
    let taken = ui.measure(start, &TextStyle::new(17.0, BOLD)) + 12.0;
    let width = |ui: &Ui<Action>, text: &str, (size, least): (f32, f32)| Label::new(text, size).width(ui).max(least);
    let fits = |look: &(f32, f32)| {
        let all: f32 = choices.iter().map(|(text, ..)| width(ui, text, *look) + 8.0).sum();
        all - 8.0 + taken <= right - x
    };
    let look = [(16.0, 96.0), (16.0, 0.0), (15.0, 0.0)].into_iter().find(fits).unwrap_or((14.0, 0.0));
    // From the right, the last choice first.
    let mut edge = right;
    for (text, on, action) in choices.into_iter().rev() {
        let w = width(ui, text, look);
        let b = Rect::new(edge - w, r.y + (OPTION_ROW - STEP_BUTTON) / 2.0, w, STEP_BUTTON);
        let kind = if on { ButtonKind::On } else { ButtonKind::Plain };
        widgets::button(ui, b, kind, Label::new(text, look.0), act(action), enabled);
        edge = b.x - 8.0;
    }
    let Some(when) = setup.later else { return h };
    let divider = |ui: &mut Ui<Action>, y: f32| {
        ui.push(Step::Box { r: Rect::new(r.x, y, r.w, 1.0), radius: 0.0, fill: line, ring: None });
    };
    let (language, twelve) = (s.language(), s.twelve_hour);
    let step = |a: FilesAction, can: bool| (act(a), enabled && can);
    let date_y = r.y + OPTION_ROW;
    divider(ui, date_y);
    label(ui, date_y, ui.tr("Date"));
    let cy = date_y + OPTION_ROW / 2.0;
    stepper(
        ui,
        right,
        cy,
        DATE_FIELD,
        &schedule::day_text(when.day, language),
        step(FilesAction::Day(false), when.day_step(s.now, false).is_some()),
        step(FilesAction::Day(true), when.day_step(s.now, true).is_some()),
    );
    let time_y = date_y + OPTION_ROW;
    divider(ui, time_y);
    // Japanese's 時間 is a length of time, as the file's Time is; a time of day is 時刻.
    let time = if language == crate::data::i18n::Language::Japanese { "時刻" } else { ui.tr("Time") };
    label(ui, time_y, time);
    let cy = time_y + OPTION_ROW / 2.0;
    let minute_x = stepper(
        ui,
        right,
        cy,
        TIME_FIELD,
        &schedule::minute_text(when.minute),
        step(FilesAction::Minute(false), when.minute_step(false).is_some()),
        step(FilesAction::Minute(true), when.minute_step(true).is_some()),
    );
    stepper(
        ui,
        minute_x - 12.0,
        cy,
        TIME_FIELD,
        &schedule::hour_text(when.hour, twelve, language),
        step(FilesAction::Hour(false), when.hour_step(false).is_some()),
        step(FilesAction::Hour(true), when.hour_step(true).is_some()),
    );
    h
}

/// − value + ending at `right`, each button sending its action while it can. Returns where it starts.
fn stepper(
    ui: &mut Ui<Action>,
    right: f32,
    cy: f32,
    field_w: f32,
    value: &str,
    down: (Action, bool),
    up: (Action, bool),
) -> f32 {
    let top = cy - STEP_BUTTON / 2.0;
    let plus = Rect::new(right - STEP_BUTTON, top, STEP_BUTTON, STEP_BUTTON);
    let field = Rect::new(plus.x - 6.0 - field_w, top, field_w, STEP_BUTTON);
    let minus = Rect::new(field.x - 6.0 - STEP_BUTTON, top, STEP_BUTTON, STEP_BUTTON);
    let icon = |i| Label::new("", 21.0).icon(i, 20.0);
    widgets::button(ui, minus, ButtonKind::Plain, icon(Icon::Minus), down.0, down.1);
    let t = ui.theme;
    let (inset, ink) = (t.inset, t.ink);
    ui.push(Step::Box { r: field, radius: 10.0, fill: inset, ring: None });
    let style = TextStyle::new(17.0, BOLD);
    let text = ui.fit(value, &style, field_w - 12.0);
    let w = ui.measure(&text, &style);
    widgets::text(ui, field.center_x() - w / 2.0, cy - lh(17.0) / 2.0, lh(17.0), &text, style, ink);
    widgets::button(ui, plus, ButtonKind::Plain, icon(Icon::Plus), up.0, up.1);
    minus.x
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn state() -> State {
        let mut s = State { connected: true, ..State::default() };
        s.printer.set_objects(&json!({"objects": ["webhooks", "print_stats", "save_variables", "output_pin polar_cooler", "box_stepper slot0", "box_stepper slot1"]}));
        s.printer.merge(&json!({
            "webhooks": {"state": "ready"},
            "print_stats": {"state": "standby"},
            "save_variables": {"variables": {"box_count": 1, "enable_box": 1, "vo_polar_cooler_attached": 1, "vo_start_bed_mesh_profile": "default"}},
            "box_stepper slot0": {"runout_button": 0},
            "box_stepper slot1": {"runout_button": 0},
            "box_extras": {"boxes": [{"filament_info": [
                {"index": 0, "filament_type": "PLA", "color_rgb_str": "#FFFFFF"},
                {"index": 1, "filament_type": "PETG", "color_rgb_str": "#F2803A"}
            ]}]}
        }));
        s.files.meta.insert(
            "a.gcode".into(),
            Some(FileMeta::parse("a.gcode", &json!({"slicer": "OrcaSlicer", "filament_type": "PLA;PETG", "used_extruders": [0, 1], "filament_colors": ["#FFFFFF", "#F2803A"]}))),
        );
        s
    }

    #[test]
    fn start_waits_for_every_tool_and_sends_what_vo_ui_sends() {
        let s = state();
        let mut setup = Setup::new("a.gcode");
        let i = info(&s, &setup);
        assert!(!i.can_start, "no slots chosen yet");
        assert_eq!(
            i.defaults,
            PrintChoice { mesh: "default".into(), polar_cooler: Some(false) },
            "off as the polar cooler setting is, even for an OrcaSlicer file"
        );
        let (tools, _) = i.tools.clone().unwrap();
        setup.mapping = crate::data::files::match_slots(&tools, &i.qbox.slots);
        assert!(info(&s, &setup).can_start);
        let (mapping, choice) = start_scripts(&s, &setup);
        assert_eq!(
            mapping.as_deref(),
            Some(
                "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot0'\"\nSAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot1'\""
            )
        );
        assert_eq!(choice, None, "nothing changed");
        setup.mesh = Some(String::new());
        setup.polar_cooler = Some(true);
        let (_, choice) = start_scripts(&s, &setup);
        assert_eq!(choice.as_deref(), Some("VO_PRINT_CHOICE FILE=\"a.gcode\" MESH_PROFILE=\"\" POLAR_COOLER=1"));
    }

    #[test]
    fn guards() {
        let mut s = state();
        let mut setup = Setup::new("a.gcode");
        setup.mapping.insert(0, 0);
        assert!(!info(&s, &setup).can_start, "a named tool without a slot");
        s.printer.merge(&json!({"save_variables": {"variables": {"box_count": 1, "enable_box": 0}}}));
        assert!(info(&s, &setup).can_start, "the external spool needs no slots");
        s.printer.merge(&json!({"filament_switch_sensor filament_switch_sensor": {"filament_detected": false}}));
        assert!(info(&s, &setup).can_start, "nothing at the toolhead warns, as VO UI does, and still starts");
        assert_eq!(start_scripts(&s, &setup).0, None, "no slots saved with the Box off");
        s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        assert!(!info(&s, &setup).can_start, "a print is running");
        s.printer.merge(&json!({"print_stats": {"state": "standby"}, "webhooks": {"state": "shutdown"}}));
        assert!(!info(&s, &setup).can_start, "Klipper isn't ready");
        s.printer.merge(&json!({"webhooks": {"state": "ready"}}));
        setup.starting = true;
        assert!(!info(&s, &setup).can_start, "already starting");
        setup.starting = false;
        s.files.meta.clear();
        assert!(!info(&s, &setup).can_start, "metadata not read yet");
    }

    #[test]
    fn external_spool_is_every_tool_for_this_print() {
        let s = state();
        let mut setup = Setup::new("a.gcode");
        let i = info(&s, &setup);
        let (tools, _) = i.tools.clone().unwrap();
        let slots = i.qbox.slots.clone();
        setup.mapping = crate::data::files::match_slots(&tools, &slots);
        choose_external(&mut setup, &tools, &slots);
        assert!(external_chosen(&setup));
        assert_eq!(
            setup.mapping,
            BTreeMap::from([(0, EXTERNAL_SLOT), (1, EXTERNAL_SLOT)]),
            "one spool feeds every tool"
        );
        let i = info(&s, &setup);
        assert!(i.external && i.mapping_ok && i.can_start);
        let (mapping, _) = start_scripts(&s, &setup);
        assert_eq!(
            mapping.as_deref(),
            Some(
                "SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot16'\"\nSAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot16'\""
            ),
            "slot 16 for every tool, and never enable_box"
        );
        // A Box slot takes every tool off the external spool; the others are matched again.
        choose_slot(&mut setup, &tools, &slots, 1, 1);
        assert!(!external_chosen(&setup));
        assert_eq!(setup.mapping, BTreeMap::from([(0, 0), (1, 1)]));
        // Touching the chosen external spool goes back to the matched slots.
        choose_external(&mut setup, &tools, &slots);
        choose_external(&mut setup, &tools, &slots);
        assert_eq!(setup.mapping, BTreeMap::from([(0, 0), (1, 1)]));
        // Off it, a slot touched twice is cleared, and the start waits for it.
        choose_slot(&mut setup, &tools, &slots, 0, 0);
        assert_eq!(setup.mapping, BTreeMap::from([(1, 1)]));
        assert!(!info(&s, &setup).can_start);
    }

    #[test]
    fn box_off_saves_no_source() {
        let mut s = state();
        s.printer.merge(&json!({"save_variables": {"variables": {"box_count": 1, "enable_box": 0}}}));
        let mut setup = Setup::new("a.gcode");
        let i = info(&s, &setup);
        assert!(!i.use_box && !i.external && i.can_start, "every filament on the external spool");
        assert_eq!(start_scripts(&s, &setup).0, None);
        // A source left from before the Box went off isn't saved either.
        setup.mapping = BTreeMap::from([(0, EXTERNAL_SLOT), (1, EXTERNAL_SLOT)]);
        assert_eq!(start_scripts(&s, &setup).0, None);
    }

    #[test]
    fn the_card_offers_the_external_spool_and_says_when_the_box_is_off() {
        use crate::gfx::color::Theme;
        use crate::gfx::text::Fonts;
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let offered = |s: &State, setup: &Setup| -> Vec<Action> {
            let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None);
            draw(&mut ui, s, setup);
            ui.finish().hits.into_iter().map(|(_, a)| a).collect()
        };
        let mut s = state();
        let setup = Setup::new("a.gcode");
        let hits = offered(&s, &setup);
        assert!(hits.contains(&act(FilesAction::External)));
        assert!(hits.contains(&act(FilesAction::Slot(0, 0))) && hits.contains(&act(FilesAction::Slot(1, 1))));
        s.printer.merge(&json!({"save_variables": {"variables": {"box_count": 1, "enable_box": 0}}}));
        let hits = offered(&s, &setup);
        assert!(!hits.iter().any(|a| matches!(a, Action::Files(FilesAction::External | FilesAction::Slot(..)))));
    }

    #[test]
    fn unnamed_tools_need_one_slot() {
        let mut s = state();
        s.files.meta.insert("b.gcode".into(), Some(FileMeta::parse("b.gcode", &json!({"filament_type": "PLA;PETG"}))));
        let mut setup = Setup::new("b.gcode");
        assert!(!info(&s, &setup).can_start);
        setup.mapping.insert(1, 1);
        assert!(info(&s, &setup).can_start);
    }

    #[test]
    fn later_is_offered_where_start_is_and_schedules_what_start_would_send() {
        use crate::gfx::color::Theme;
        use crate::gfx::text::Fonts;
        let fonts = Fonts::new();
        let theme = Theme::dark(None);
        let offered = |s: &State, setup: &Setup| -> Vec<Action> {
            let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None);
            draw(&mut ui, s, setup);
            ui.finish().hits.into_iter().map(|(_, a)| a).collect()
        };
        let mut s = state();
        s.now = 1796589120.0;
        let mut setup = Setup::new("a.gcode");
        let i = info(&s, &setup);
        setup.mapping = crate::data::files::match_slots(&i.tools.unwrap().0, &i.qbox.slots);
        let hits = offered(&s, &setup);
        assert!(hits.contains(&act(FilesAction::Later(true))) && hits.contains(&act(FilesAction::Later(false))));
        assert!(!hits.contains(&act(FilesAction::Day(true))), "no date with Now");
        assert_eq!(schedule_script(&s, &setup), None);
        setup.later = Some(When::next_hour(s.now));
        // Scrolled to the column's end, where the date and time open.
        setup.scroll = 1000.0;
        let hits = offered(&s, &setup);
        assert!(hits.contains(&act(FilesAction::Day(true))) && !hits.contains(&act(FilesAction::Day(false))));
        assert!(hits.contains(&act(FilesAction::Hour(true))) && hits.contains(&act(FilesAction::Minute(true))));
        assert!(info(&s, &setup).can_start);
        setup.polar_cooler = Some(true);
        let (script, at) = schedule_script(&s, &setup).unwrap();
        assert_eq!(at, setup.later.unwrap().epoch());
        assert_eq!(
            script,
            format!("VO_PRINT_SCHEDULE FILE=\"a.gcode\" AT={} SLOTS=0:0,1:1 POLAR_COOLER=1", at as i64),
            "the sources and the changed choice, as Start print would send them"
        );
        // With the Box off no source goes, as Start print saves none.
        s.printer.merge(&json!({"save_variables": {"variables": {"box_count": 1, "enable_box": 0}}}));
        let (script, _) = schedule_script(&s, &setup).unwrap();
        assert!(!script.contains("SLOTS"), "{script}");
        // Hidden with Start while the bed dries.
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/print-setup-drying.json");
        let (s, v) = crate::fixture::load(&path).unwrap();
        let mut setup = v.setup.unwrap();
        assert!(info(&s, &setup).drying);
        assert!(!offered(&s, &setup).iter().any(|a| matches!(a, Action::Files(FilesAction::Later(_)))));
        setup.later = Some(When::next_hour(s.now));
        assert!(!offered(&s, &setup).iter().any(|a| matches!(a, Action::Files(FilesAction::Day(_)))));
    }

    #[test]
    fn polar_cooler_only_when_attached() {
        let mut s = state();
        s.printer.merge(&json!({"save_variables": {"variables": {"vo_polar_cooler_attached": 0}}}));
        assert_eq!(info(&s, &Setup::new("a.gcode")).defaults.polar_cooler, None);
    }

    fn queue_fixture(name: &str) -> (State, Setup) {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures").join(name);
        let (s, v) = crate::fixture::load(&path).unwrap();
        (s, v.setup.unwrap())
    }

    #[test]
    fn a_print_or_a_dry_leaves_only_add_to_queue() {
        use crate::gfx::color::Theme;
        use crate::gfx::text::Fonts;
        let (fonts, theme) = (Fonts::new(), Theme::dark(None));
        let offered = |s: &State, setup: &Setup| -> Vec<Action> {
            let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None);
            draw(&mut ui, s, setup);
            ui.finish().hits.into_iter().map(|(_, a)| a).collect()
        };
        let when = |a: &Action| matches!(a, Action::Files(FilesAction::Later(_) | FilesAction::ToQueue));
        for name in ["queue-add.json", "queue-add-drying.json"] {
            let (s, setup) = queue_fixture(name);
            let i = info(&s, &setup);
            assert!(i.queues && i.can_start, "{name}");
            let hits = offered(&s, &setup);
            assert!(hits.contains(&act(FilesAction::Start)) && !hits.iter().any(when), "{name}: {hits:?}");
        }
        let (s, mut setup) = queue_fixture("queue-add-choice.json");
        setup.scroll = 1000.0;
        assert_eq!(offered(&s, &setup).iter().filter(|a| when(a)).count(), 3, "Now, Later, and Queue");
        assert!(info(&s, &setup).queues);
        setup.queue = false;
        assert!(!info(&s, &setup).queues, "Now starts it");
    }

    #[test]
    fn a_tool_without_a_slot_can_be_queued_but_not_started() {
        let (mut s, mut setup) = queue_fixture("queue-add-no-slot.json");
        let i = info(&s, &setup);
        assert!(i.can_start && !i.mapping_ok);
        assert_eq!(queue_choices(&i, &setup).slots, BTreeMap::from([(0, Some(1)), (1, None)]));
        setup.polar_cooler = Some(true);
        let choices = queue_choices(&info(&s, &setup), &setup);
        assert_eq!((choices.mesh, choices.polar_cooler), (None, Some(true)), "only what differs from the printer's");
        s.printer.merge(&json!({"print_stats": {"state": "standby"}}));
        assert!(!info(&s, &setup).can_start);
    }

    #[test]
    fn another_printers_print_needs_every_slot_and_can_only_start_now() {
        use crate::gfx::color::Theme;
        use crate::gfx::text::Fonts;
        let (fonts, theme) = (Fonts::new(), Theme::dark(None));
        let (mut s, setup) = queue_fixture("print-here.json");
        // Another file here has its name.
        s.files.meta.insert(setup.filename.clone(), None);
        assert!(info(&s, &setup).can_start);
        let mut ui: Ui<Action> = Ui::new(&fonts, &theme, None);
        draw(&mut ui, &s, &setup);
        let hits: Vec<Action> = ui.finish().hits.into_iter().map(|(_, a)| a).collect();
        let when = |a: &Action| matches!(a, Action::Files(FilesAction::Later(_) | FilesAction::ToQueue));
        assert!(hits.contains(&act(FilesAction::Start)) && !hits.iter().any(when), "{hits:?}");
        let slots: Vec<&Action> = hits.iter().filter(|a| matches!(a, Action::Files(FilesAction::Slot(..)))).collect();
        assert_eq!(slots[0], &act(FilesAction::Slot(0, 3)), "the same filament comes first");
        s.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        let i = info(&s, &setup);
        assert!(!i.can_start && !i.queues);

        let (s, mut setup) = queue_fixture("print-here-no-slot.json");
        assert_eq!(setup.mapping, BTreeMap::from([(1, 2)]));
        assert!(!info(&s, &setup).can_start);
        setup.mapping.insert(0, 0);
        assert!(info(&s, &setup).can_start);
    }

    #[test]
    fn a_file_that_doesnt_name_its_tools_queues_those_chosen() {
        let tools: Vec<FileTool> = (0..3).map(|tool| FileTool { tool, kind: "PLA".into(), color: None }).collect();
        let chosen = BTreeMap::from([(1, 2)]);
        assert_eq!(queue_slots(&tools, false, &chosen), BTreeMap::from([(1, Some(2))]));
        assert_eq!(queue_slots(&tools, true, &chosen), BTreeMap::from([(0, None), (1, Some(2)), (2, None)]));
        assert_eq!(queue_slots(&tools, false, &BTreeMap::new()).len(), 3, "each still to be chosen");
    }

    #[test]
    fn a_spool_the_prints_ahead_use_up_is_said() {
        let (mut s, mut setup) = queue_fixture("queue-add.json");
        let texts = |s: &State, setup: &Setup| short_texts(s, setup, &info(s, setup));
        assert_eq!(texts(&s, &setup), ["1C has 96 g left. This print and the ones before it need 118 g."]);
        // Started now it comes before them.
        s.printer.merge(&json!({"print_stats": {"state": "standby"}}));
        setup.queue = false;
        assert!(texts(&s, &setup).is_empty());
    }
}
