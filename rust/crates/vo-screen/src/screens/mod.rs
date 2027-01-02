//! The screens. [`build`] turns the state and what the operator is looking at ([`View`]) into a frame; touches on it
//! come back as [`Action`]s, which the app carries out.
//!
//! To add a screen: give it a [`Tab`] or a [`Dialog`], a module with a `draw(ui, state, look, view)` that lays out in
//! [`frame::content()`] with the widgets in [`crate::ui::widgets`], the [`Action`]s its controls send, and a case in
//! [`build`]. The commands an action sends live in [`crate::app`], next to the Moonraker calls VO UI makes for them.

pub mod bed_pid;
pub mod bed_screws;
pub mod blank_tag;
pub mod calibration;
pub mod control;
pub mod dry;
pub mod filament_measure;
pub mod files;
pub mod frame;
pub mod history;
pub mod home;
pub mod hotend;
pub mod klipper;
pub mod lubricate;
pub mod measure_charts;
pub mod other_queues;
pub mod peers;
pub mod plate;
pub mod preheat;
pub mod print_flow;
pub mod print_setup;
pub mod printing;
pub mod probe_notice;
pub mod qbox;
pub mod queue;
pub mod run_out;
pub mod saver;
pub(crate) mod scroll;
pub mod settings;
pub mod standby;

use crate::data::format;
use crate::data::job::{Job, JobState};
use crate::data::printer::Klippy;
use crate::data::state::{Identity, State};
use crate::gfx::color::{Color, Theme};
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::image::{image_id, Image};
use crate::gfx::text::Fonts;
use crate::ui::frame::{Frame, Ui};
use crate::ui::widgets::{self, ButtonKind, Label};
use std::rc::Rc;

/// The rail's screens.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Default)]
pub enum Tab {
    #[default]
    Home,
    Files,
    Box,
    /// The printer's own spool library, while spools are kept there.
    Spools,
    Control,
    Settings,
}

/// A question over the screen.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Dialog {
    /// Stop, when Fluidd's "Confirm emergency stop" is on.
    Estop,
    /// Cancel the print.
    Cancel,
    /// Ask before moving the printer or resetting its print Z offset.
    Calibration(calibration::Step),
    /// Ask before Bed screws moves the printer.
    BedScrews(bed_screws::Ask),
    /// Ask before Pressure advance measures or removes a filament's result.
    FilamentMeasure(filament_measure::Ask),
    /// Ask before removing the operator's hotends with this name and what was measured with them.
    RemoveHotend(String),
    /// Resume the print a power cut or a Klipper stop interrupted.
    ResumePrint,
    /// Discard that print, so it isn't offered again.
    DiscardPrint,
    /// Dry's Start: the bed must be empty.
    DryBed,
    /// A lubrication job's Get ready: the build plate must be clear.
    Lubricate,
}

/// What the operator is looking at.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct View {
    pub tab: Tab,
    pub dialog: Option<Dialog>,
    pub files: files::FilesView,
    /// The print setup, over Files, for the file in it.
    pub setup: Option<print_setup::Setup>,
    /// Prints' Queue tab, and a queued print's page.
    pub queue: queue::QueueView,
    /// Prints' History tab, and a past print's page.
    pub history: history::HistoryView,
    /// The print's pages, what's over them, and Tune's values on their way.
    pub print: print_flow::PrintView,
    /// The Box tab's Box, slot, and page, and the Spools tab's page.
    pub qbox: qbox::BoxView,
    pub control: control::ControlView,
    /// Preheat, over Home.
    pub preheat: Option<preheat::Preheat>,
    /// Dry, over Home.
    pub dry: Option<dry::Dry>,
    /// Settings' tab, the keyboard, and its questions.
    pub settings: settings::Local,
    /// The hotend choice, over the page it was opened from.
    pub hotend: hotend::HotendView,
    /// The standby screen is up.
    pub standby: bool,
    /// A message at the top of the content area for a few seconds, as VO UI's toasts.
    pub toast: Option<crate::ui::toast::Toast>,
    /// The probe Z offset notice's acknowledgement, while the notice shows.
    pub probe_notice: probe_notice::Ack,
    /// The blank spool tag questions put off or answered here.
    pub blank_tag: blank_tag::Asked,
    /// The pairing request put aside and the offers answered here.
    pub peers: peers::Local,
}

/// What a touch asks for.
#[derive(Clone, Debug, PartialEq)]
pub enum Action {
    Tab(Tab),
    /// Stop: an emergency stop, after asking when the operator wants to be asked.
    Stop,
    /// The emergency stop confirmed.
    StopNow,
    /// Close the dialog.
    Dismiss,
    /// Close the toast.
    DismissToast,
    Pause,
    Resume,
    /// Ask whether to cancel the print.
    Cancel,
    /// Cancel confirmed.
    CancelNow,
    Tune,
    /// Print this file again (opens the print setup).
    PrintAgain(String),
    /// A Box slot's Load, Unload, or Eject from Home's Loaded card; the Box tab then shows the slot, where the Box's
    /// progress is.
    Slot(qbox::BoxAction),
    /// Control on one of its tabs (Home's fans strip opens Fans).
    ControlTab(control::Sub),
    /// On Preheat.
    Preheat(preheat::Act),
    /// On Dry, and Home's Stop while the bed dries.
    Dry(dry::Act),
    /// On Control → Lubricate, and Home's line for a job that's due.
    Lubricate(lubricate::Act),
    /// The heaters' chart.
    Temps,
    /// Files and the print setup.
    Files(files::FilesAction),
    /// On the print's screens (Tune, Objects, the start, a runout, a finished print, the heaters' chart).
    Print(print_flow::PrintAction),
    /// On the Box tab.
    Box(qbox::BoxAction),
    /// A touch on Control.
    Control(control::Act),
    /// A touch on the guided full-calibration page.
    Calibration(calibration::Act),
    /// A touch on Settings → Calibration → Bed screws.
    BedScrews(bed_screws::Act),
    /// A touch on Settings → Calibration → Pressure advance.
    FilamentMeasure(filament_measure::Act),
    /// A touch on Calibration's Bed PID page.
    BedPid(bed_pid::Act),
    /// On the hotend choice, and what opens it.
    Hotend(hotend::Act),
    /// Klipper stopped's restarts.
    Klipper(klipper::Act),
    /// Something in Settings.
    Settings(settings::Act),
    /// On the probe Z offset notice, over every screen.
    ProbeNotice(probe_notice::Act),
    /// On the blank spool tag question, over the content.
    BlankTag(blank_tag::Act),
    /// On the question about a slot that ran out, over the content.
    RunOut(run_out::Act),
    /// On Settings → Network → Paired printers, a pairing's question, or the offer to pair.
    Peers(peers::Act),
    /// Home's resume of an interrupted print.
    PowerLoss(home::PowerLossAct),
    /// Home's scheduled print and the notice of one that didn't start.
    Schedule(home::ScheduleAct),
    /// The queue, and what opens it.
    Queue(queue::QueueAct),
    /// Prints' History tab and a past print's page.
    History(history::HistoryAct),
    /// The build plate question.
    Plate(plate::PlateAct),
}

/// The theme and the rail's logo for the printer's identity. Rebuilt when the identity changes.
pub struct Look {
    pub theme: Theme,
    pub logo: Option<Rc<Image>>,
    /// The printer's icon at 34 by 34, or the oil can at 18 by 32, for Settings and standby.
    pub mark: Option<Rc<Image>>,
    /// The printer's icon, or the oil can, at 56 by 56, for the Logo screensaver.
    pub big_mark: Option<Rc<Image>>,
}

static FAVICON: &str = include_str!("../../../../../ui/public/favicon.svg");

impl Look {
    pub fn new(identity: &Identity) -> Look {
        let theme = Theme::dark(identity.accent);
        // The printer's icon at 40 by 40 when VO UI has one, as VO UI's logo shows it; else Valve Oil's oil can at
        // 22 by 40 in the accent color, as `tintedFavicon` colors it.
        let can = || match identity.accent {
            Some(_) => FAVICON.replace("#F2B05A", &hex(theme.accent)).replace("#E39A3E", &hex(theme.accent_2)),
            None => FAVICON.to_string(),
        };
        // (own icon size, oil can size).
        let draw = |own: (u32, u32), oil: (u32, u32)| {
            let found = identity
                .icon
                .as_deref()
                .and_then(|svg| crate::gfx::svg::render(svg, own.0, own.1).map(|p| (svg.to_string(), p)));
            let (svg, pixmap) = match found {
                Some(found) => found,
                None => {
                    let svg = can();
                    let pixmap = crate::gfx::svg::render(&svg, oil.0, oil.1)?;
                    (svg, pixmap)
                }
            };
            Some(Rc::new(Image::from_pixmap(&pixmap, image_id(&(svg, own, oil)))))
        };
        let logo = draw((40, 40), (22, 40));
        let mark = draw((34, 34), (18, 32));
        let big_mark = draw((56, 56), (56, 56));
        Look { theme, logo, mark, big_mark }
    }
}

fn hex(c: Color) -> String {
    format!("#{:02x}{:02x}{:02x}", c.r, c.g, c.b)
}

/// The top bar's status line: VO UI's status pill, with the print's progress and finish time while printing.
pub fn status_line(s: &State) -> String {
    let p = &s.printer;
    if !s.connected {
        return if p.klippy == Klippy::Unknown {
            s.language().text("Loading…").into()
        } else {
            s.language().text("Offline").into()
        };
    }
    match p.klippy {
        Klippy::Ready => {}
        Klippy::Unknown => return s.language().text("Loading…").into(),
        Klippy::Startup => return s.language().text("Klipper startup").into(),
        Klippy::Error => return s.language().text("Klipper error").into(),
        Klippy::Shutdown => return s.language().text("Klipper shutdown").into(),
        Klippy::Disconnected => return s.language().text("Klipper disconnected").into(),
    }
    let job = Job::read(p);
    let pct = (job.progress() * 100.0).floor();
    match job.state {
        JobState::Printing if p.status.contains_key("vo_start_stages") => {
            let stages = crate::data::start_stages::read(p).unwrap_or_default();
            // Its own name, since a filament's would lose its capitals here.
            let now = stages.iter().find(|st| st.state == crate::data::start_stages::StageState::Now);
            match now.map(|now| crate::data::start_stages::label(&now.name, s.language())) {
                Some(stage) => say!(s.language(), "screen.starting_stage", stage = stage.to_lowercase()),
                None if !stages.is_empty() => s.language().text("Starting").into(),
                None => printing_line(s, &job, pct),
            }
        }
        JobState::Printing => printing_line(s, &job, pct),
        JobState::Paused if p.get("vo_pause_timeout", "resuming").as_bool() == Some(true) => {
            // VO UI's job card: heating the nozzle back up, then purging and wiping.
            let target = p.num("extruder", "target").unwrap_or(0.0);
            let temp = p.num("extruder", "temperature").unwrap_or(0.0);
            if target > 0.0 && temp < target - 2.0 {
                say!(s.language(), "screen.resuming_heating", target = format_args!("{target:.0}"))
            } else {
                say!(s.language(), "screen.resuming_purging").into()
            }
        }
        JobState::Paused => say!(s.language(), "screen.paused_percent", pct = pct),
        _ if p.get(crate::data::box_model::MOTION, "busy").as_bool() == Some(true) => {
            s.language().text("Box busy").into()
        }
        _ => s.language().text("Ready").into(),
    }
}

/// "Printing · 47% · done at 17:03".
fn printing_line(s: &State, job: &Job, pct: f64) -> String {
    let Some(left) = job.remaining(s.job_meta()) else {
        return say!(s.language(), "app.status.printing", pct = pct);
    };
    let time = format::clock(s.now + left, s.twelve_hour, s.language());
    say!(s.language(), "screen.printing_done_at", pct = pct, time = time)
}

/// The power-loss resume's safety check under its question, VO UI's `home.power_loss.resume_body` without its first
/// sentence.
pub const RESUME_CHECK: &str = "Check that the part is still on the bed and nothing is in the way of the toolhead.";

/// The frame for the state and view.
pub fn build(s: &State, look: &Look, view: &View, fonts: &Fonts, pressed: Option<Action>) -> Frame<Action> {
    build_in(Ui::new(fonts, &look.theme, pressed).language(s.system.prefs.language), s, look, view)
}

/// [`build`], recorded into `ui`, such as one reusing the last frame's lists ([`Ui::reusing`]).
pub fn build_in(mut ui: Ui<Action>, s: &State, look: &Look, view: &View) -> Frame<Action> {
    if view.standby {
        saver::draw(&mut ui, s, look);
        return ui.finish();
    }
    let job = Job::read(&s.printer);
    let printing = job.state.active() && s.printer.klippy == Klippy::Ready;
    let setup = view.setup.as_ref().filter(|_| view.tab == Tab::Files);
    let queued = queue::shown(s, view).filter(|_| setup.is_none());
    let back = match view.tab {
        Tab::Files => match (setup, &queued) {
            (Some(p), _) => Some((print_setup::title(s, p), Action::Files(files::FilesAction::Back))),
            (None, Some(q)) => Some((q.entry.name(s.language()), Action::Queue(queue::QueueAct::Back))),
            (None, None) => history::shown(view)
                .map(|item| (format::display_name(&item.job.filename), Action::History(history::HistoryAct::Back))),
        },
        Tab::Box | Tab::Spools => {
            qbox::title(&view.qbox, s.language()).map(|t| (t, Action::Box(qbox::BoxAction::Back)))
        }
        Tab::Home if !printing => match (&view.preheat, &view.dry) {
            (Some(_), _) => Some((s.language().text("Preheat").into(), Action::Preheat(preheat::Act::Back))),
            (None, Some(d)) if dry::shows(s, d) => {
                Some((s.language().text("Dry filament").into(), Action::Dry(dry::Act::Back)))
            }
            _ => None,
        },
        Tab::Control if lubricate::page(s, &view.control).is_some() => lubricate::page(s, &view.control)
            .map(|page| (page.job.text(s.language(), "title").into(), Action::Lubricate(lubricate::Act::Back))),
        Tab::Control if view.control.light_picker => {
            Some((s.language().text("RGB effect").into(), Action::Control(control::Act::RgbPicker(false))))
        }
        _ => None,
    };
    let home = view.tab == Tab::Home;
    let files_tab = view.tab == Tab::Files;
    // Worked out once a frame: the bar, the page, and the start stages' memory each need it.
    let flow = print_flow::screen(s, &view.print, &job);
    let bar = home.then(|| print_flow::bar_for(s, &job, flow.as_ref())).flatten().unwrap_or_else(|| {
        let own_title = view.tab == Tab::Settings || (files_tab && back.is_none());
        // The status line shows only under the printer's name, never beside a back button, Control's tabs, or a
        // page's own title.
        let shows_status = back.is_none() && view.tab != Tab::Control && !own_title;
        frame::Bar {
            status: if shows_status { status_line(s) } else { String::new() },
            progress: printing.then(|| job.progress()),
            back,
            own_title,
            ..frame::Bar::default()
        }
    });
    if view.tab == Tab::Settings && view.settings.scrolling_rows_visible() {
        match view.settings.pane {
            settings::Pane::Printer => {
                settings::printer::draw(&mut ui, s, view.settings.pane_scroll, view.settings.quiet_hours)
            }
            settings::Pane::Updates => settings::updates::draw(&mut ui, s, view.settings.pane_scroll),
            settings::Pane::Calibration => {
                calibration::draw(&mut ui, s, &view.settings.calibration, &view.settings.motion)
            }
            _ => settings::screen::draw(&mut ui, s, look, &view.settings),
        }
    }
    // Scrolling rows stay below the frame; keypads, questions and settings titles stay above it. The Box filament
    // page's strips scroll sideways under the rail, so it goes under the frame too, with its tag card over it.
    let box_under = qbox::shows(view.tab) && qbox::under_frame(&view.qbox) && !klipper::shown(s);
    if box_under {
        qbox::draw(&mut ui, s, &view.qbox);
    }
    let title = if files_tab { frame::title_area(&ui, s) } else { frame::frame(&mut ui, s, look, view, &bar) };
    match view.tab {
        Tab::Settings => settings::draw(&mut ui, s, &view.settings, title),
        _ if klipper::shown(s) => klipper::draw(&mut ui, s),
        Tab::Home if print_flow::draw_screen(&mut ui, s, &view.print, &job, flow.as_ref()) => {}
        Tab::Home if printing => printing::draw(&mut ui, s, &job, &view.print),
        Tab::Home => match (&view.preheat, &view.dry) {
            (Some(p), _) => preheat::draw(&mut ui, s, p),
            (None, Some(d)) if dry::shows(s, d) => dry::draw(&mut ui, s, d),
            _ => home::draw(&mut ui, s, &view.print.plate),
        },
        Tab::Files => match (setup, &view.queue.item, &queued) {
            (Some(p), _, _) => print_setup::draw(&mut ui, s, p),
            (None, Some(item), Some(q)) => queue::draw_item(&mut ui, s, item, q),
            _ if view.files.tab == files::FilesTab::Queue => queue::draw(&mut ui, s, &view.queue),
            _ if view.files.tab == files::FilesTab::History => match history::shown(view) {
                Some(item) => history::draw_item(&mut ui, s, item),
                None => history::draw(&mut ui, s, &view.history),
            },
            _ => files::draw(&mut ui, s, &view.files),
        },
        Tab::Box | Tab::Spools if box_under => qbox::over(&mut ui, s, &view.qbox),
        Tab::Box | Tab::Spools => {
            qbox::draw(&mut ui, s, &view.qbox);
            qbox::over(&mut ui, s, &view.qbox);
        }
        Tab::Control => control::draw(&mut ui, s, &view.control),
    }
    if files_tab {
        let area = frame::frame(&mut ui, s, look, view, &bar);
        match setup {
            Some(p) => print_setup::over(&mut ui, s, p),
            None if queued.is_some() => {}
            None if history::shown(view).is_some() => {
                if let Some(item) = history::shown(view).filter(|_| !klipper::shown(s)) {
                    history::over(&mut ui, s, item);
                }
            }
            None => {
                if !klipper::shown(s) {
                    files::title(&mut ui, s, &view.files, area);
                }
                files::over(&mut ui, &view.files)
            }
        }
    }
    if !matches!(flow, Some(print_flow::Screen::Start(_))) {
        print_flow::start::forget();
    }
    hotend::draw(&mut ui, s, &view.hotend);
    let screen = crate::screens::frame::screen();
    let language = ui.locale();
    let tr = |text: &'static str| language.text(text);
    // A question, what's under it, the answer that keeps things as they are, and the one that acts.
    let ask = |ui: &mut Ui<Action>, question: &str, body: Option<&str>, keep, act: (Label, ButtonKind), on_act| {
        widgets::confirm(ui, screen, question, body, Label::new(keep, 17.0), act, Action::Dismiss, on_act);
    };
    let label = |text| Label::new(text, 17.0);
    match view.dialog {
        Some(Dialog::Estop) => {
            let stop = label(say!(language, "app.topbar.estop_short")).icon(Icon::TriangleAlert, 20.0);
            ask(
                &mut ui,
                tr("Stop the printer now?"),
                None,
                tr("Keep going"),
                (stop, ButtonKind::Danger),
                Action::StopNow,
            );
        }
        Some(Dialog::Cancel) => {
            let cancel = label(tr("Cancel print")).icon(Icon::X, 20.0);
            ask(
                &mut ui,
                tr("Cancel this print?"),
                None,
                tr("Keep printing"),
                (cancel, ButtonKind::Danger),
                Action::CancelNow,
            );
        }
        Some(Dialog::Calibration(step)) => {
            let (question, detail) = calibration::question(step);
            let start = (label(tr("Start")), ButtonKind::Primary);
            let confirm = Action::Calibration(calibration::Act::ConfirmRun);
            ask(&mut ui, tr(question), Some(tr(detail)), tr("Back"), start, confirm);
        }
        Some(Dialog::BedScrews(about @ bed_screws::Ask::Check)) => {
            let (question, detail) = bed_screws::question(s, about);
            let start = (label(tr("Start")), ButtonKind::Primary);
            let confirm = Action::BedScrews(bed_screws::Act::ConfirmCheck);
            ask(&mut ui, tr(question), Some(tr(detail)), tr("Back"), start, confirm);
        }
        Some(Dialog::FilamentMeasure(about)) => {
            let (question, detail, confirm) = filament_measure::question(s, &view.settings.filament_measure, about);
            let kind = match about {
                filament_measure::Ask::Measure(_) => ButtonKind::Primary,
                filament_measure::Ask::Remove => ButtonKind::Danger,
            };
            let on_confirm = Action::FilamentMeasure(filament_measure::Act::Confirm(about));
            ask(&mut ui, &question, Some(&detail), tr("Back"), (label(tr(confirm)), kind), on_confirm);
        }
        Some(Dialog::RemoveHotend(ref name)) => {
            let question = say!(language, "control.macros.remove_title", name = name);
            let remove = (label(tr("Remove")), ButtonKind::Danger);
            let body = tr("Everything measured with it is removed too.");
            ask(&mut ui, &question, Some(body), tr("Back"), remove, Action::Hotend(hotend::Act::Remove(name.clone())));
        }
        // VO UI's confirmations for the power-loss resume; Resume keeps VO UI's safety check.
        Some(Dialog::ResumePrint) => {
            // The icon goes when the label wouldn't keep 16 px each side in its half of the card (`width` holds 12 of
            // them), as in Russian.
            let text = label(tr("Resume print"));
            let iconed = text.icon(Icon::Play, 20.0);
            let half = (440.0 - 40.0 - 12.0) / 2.0;
            let resume = if iconed.width(&ui) + 8.0 <= half { iconed } else { text };
            let action = Action::PowerLoss(home::PowerLossAct::Resume);
            ask(
                &mut ui,
                tr("Resume this print?"),
                Some(tr(RESUME_CHECK)),
                tr("Back"),
                (resume, ButtonKind::Primary),
                action,
            );
        }
        Some(Dialog::DiscardPrint) => {
            let discard = (label(tr("Discard")).icon(Icon::X, 20.0), ButtonKind::Danger);
            let action = Action::PowerLoss(home::PowerLossAct::Discard);
            ask(&mut ui, tr("Discard this print?"), None, tr("Back"), discard, action);
        }
        Some(Dialog::DryBed) => {
            let start = (label(say!(language, "tune.full.start")), ButtonKind::Primary);
            ask(&mut ui, tr("Make sure the bed is empty."), None, tr("Back"), start, Action::Dry(dry::Act::Confirm));
        }
        Some(Dialog::Lubricate) => lubricate::ask(&mut ui, s),
        None => {}
    }
    if home && view.dialog.is_none() {
        print_flow::overlay(&mut ui, s, &view.print);
    }
    if let Some(take) = other_queues::take_shown(s, view) {
        other_queues::draw_take(&mut ui, take, view.queue.take_sent);
    }
    // Over the content, under a toast, which may say Klipper refused the answer.
    if let Some(question) = blank_tag::shown(s, view) {
        blank_tag::draw(&mut ui, &question);
    }
    if let Some(slot) = run_out::shown(s, view) {
        run_out::draw(&mut ui, slot);
    }
    if let Some(shown) = peers::shown(s, view) {
        peers::draw_over(&mut ui, s, shown);
    }
    if let Some(toast) = &view.toast {
        // Over everything but the rail and the top bar, as VO UI's toasts are over its dialogs.
        let area =
            Rect::new(frame::RAIL, frame::BAR, 800.0 - frame::RAIL, crate::gfx::geom::screen_height() - frame::BAR);
        crate::ui::toast::toast(&mut ui, area, toast, Action::DismissToast);
    }
    // Over everything, the frame and toasts too, until Klipper says it was acknowledged.
    if let Some(notice) = probe_notice::shown(s) {
        probe_notice::draw(&mut ui, &notice, &view.probe_notice);
    }
    ui.finish()
}

#[cfg(test)]
pub(crate) mod testing {
    use super::*;

    /// A frame of the state and view, without the printer's logo.
    pub fn frame_of(s: &State, v: &View) -> Frame<Action> {
        let look = Look { theme: Theme::dark(None), logo: None, mark: None, big_mark: None };
        build(s, &look, v, &Fonts::new(), None)
    }

    /// What that frame offers.
    pub fn offered_in(s: &State, v: &View) -> Vec<Action> {
        frame_of(s, v).hits.into_iter().map(|(_, action)| action).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn status_lines() {
        let mut s = State { connected: true, ..State::default() };
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}));
        assert_eq!(status_line(&s), "Ready");
        s.printer.merge(&json!({"print_stats": {"state": "printing", "print_duration": 10.0}, "virtual_sdcard": {"progress": 0.475}}));
        assert_eq!(status_line(&s), "Printing · 47%");
        s.printer.merge(&json!({"print_stats": {"state": "paused"}}));
        assert_eq!(status_line(&s), "Paused · 47%");
        s.printer.merge(&json!({"webhooks": {"state": "shutdown"}}));
        assert_eq!(status_line(&s), "Klipper shutdown");
        s.connected = false;
        assert_eq!(status_line(&s), "Offline");
    }

    #[test]
    fn the_emergency_stop_shows_while_any_motor_is_on() {
        let mut s = State { connected: true, ..State::default() };
        let stop = |s: &State, tab| testing::offered_in(s, &View { tab, ..View::default() }).contains(&Action::Stop);
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "print_stats": {"state": "standby"}}));
        assert!(!stop(&s, Tab::Home), "nothing says a motor is on");
        s.printer.merge(&json!({"stepper_enable": {"steppers": {"stepper_x": false, "slot0": false}}}));
        assert!(!stop(&s, Tab::Home));
        for motor in ["stepper_x", "slot0"] {
            s.printer.merge(&json!({"stepper_enable": {"steppers": {motor: true}}}));
            for tab in [Tab::Home, Tab::Files, Tab::Box, Tab::Control, Tab::Settings] {
                assert!(stop(&s, tab), "{motor}, {tab:?}");
            }
        }
        s.printer.merge(&json!({"webhooks": {"state": "shutdown"}}));
        assert!(!stop(&s, Tab::Home), "Klipper has stopped already");
        s.printer.merge(&json!({"webhooks": {"state": "ready"}, "stepper_enable": {"steppers": {"stepper_x": false}}}));
        assert!(!stop(&s, Tab::Home));
        s.printer.merge(&json!({"print_stats": {"state": "paused"}}));
        assert!(stop(&s, Tab::Home), "a paused print keeps it");
    }

    #[test]
    fn printers_icon_replaces_the_oil_can() {
        let plain = Look::new(&Identity::default());
        let logo = plain.logo.as_ref().unwrap();
        assert_eq!((logo.width, logo.height), (22, 40));
        let own = Look::new(&Identity { icon: Some(r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="#30a6a6"/></svg>"##.into()), ..Identity::default() });
        let logo = own.logo.as_ref().unwrap();
        assert_eq!((logo.width, logo.height), (40, 40));
        let tinted = Look::new(&Identity { accent: Some(Color::hex(0x30a6a6)), ..Identity::default() });
        assert_ne!(tinted.logo.as_ref().unwrap().id, plain.logo.as_ref().unwrap().id);
        assert_eq!(tinted.theme.accent, Color::hex(0x30a6a6));
    }
}
