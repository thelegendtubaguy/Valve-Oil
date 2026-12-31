//! Paired printers: Settings → Network's page of them, with pairing, adding one by its address, unpairing, what this
//! printer shares, and the items that look the same on two printers, and what shows outside Settings. That is only the
//! offer to pair with a printer found on the network, over Home between prints, and a request another printer made.
//! VO UI's Settings → Paired printers does the same. The screen never controls another printer or shows its alerts,
//! since it is for the printer it's on.
//!
//! A request shows its question over the content, with the digits large enough to compare across a room, while the rail
//! and Stop stay in reach. While a print runs or is being set up, it is a strip at the top that leaves the print's
//! controls free and opens the page. It waits while the printer asks something about the print ([`asks`]), except on
//! the page itself, and it never wakes the screen.

use super::print_flow::{self, finished, spool_choice, SlipPage};
use super::settings::{open_button, Act as SettingsAct};
use super::{blank_tag, klipper, probe_notice, run_out, scroll, Action, Tab, View};
use crate::data::i18n::Language;
use crate::data::peers::{Answer, Kind, Pairing, Peers, Question};
use crate::data::power_loss;
use crate::data::state::State;
use crate::gfx::color::Color;
use crate::gfx::geom::Rect;
use crate::gfx::icons::Icon;
use crate::gfx::text::TextStyle;
use crate::screens::frame::content;
use crate::ui::frame::Ui;
use crate::ui::segments::{self, Segment};
use crate::ui::step::{Ring, Step};
use crate::ui::toggle;
use crate::ui::widgets::{self, lh, ButtonKind, Label, BOLD, CONTROL, REGULAR, SEMIBOLD};

/// The page's tabs. Sharing is there once a printer is paired.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub enum Group {
    #[default]
    Printers,
    Sharing,
}

/// The page: its tab, the first row shown, that row when a drag began, the printer Unpair asks about, and the items
/// that look the same.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Page {
    pub group: Group,
    pub top: usize,
    pub drag_from: Option<usize>,
    pub unpair: Option<String>,
    pub same: Option<Same>,
}

/// The list of items that look the same.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Same {
    /// None until every kind's have come.
    pub items: Option<Vec<Question>>,
    pub failed: Option<String>,
    /// What the operator chose. Identical items are joined unless something else was.
    pub chosen: Vec<((Kind, String), Answer)>,
    /// The item whose values show.
    pub open: Option<(Kind, String)>,
    /// The answers are on their way.
    pub sending: bool,
}

impl Same {
    pub fn answer(&self, item: &Question) -> Option<Answer> {
        let chosen = self.chosen.iter().find(|((kind, id), _)| *kind == item.kind && *id == item.id);
        chosen.map(|(_, a)| a.clone()).or_else(|| (item.same && item.join).then_some(Answer::Mine))
    }

    pub fn choose(&mut self, key: (Kind, String), answer: Answer) {
        self.chosen.retain(|(k, _)| *k != key);
        self.chosen.push((key, answer));
    }

    /// Every item with an answer.
    pub fn answered(&self) -> Vec<(&Question, Answer)> {
        self.items.iter().flatten().filter_map(|item| Some((item, self.answer(item)?))).collect()
    }

    pub fn opened(&self) -> Option<&Question> {
        let (kind, id) = self.open.as_ref()?;
        self.items.iter().flatten().find(|q| q.kind == *kind && q.id == *id)
    }
}

/// What the operator did about a request or an offer here.
#[derive(Clone, Debug, PartialEq, Default)]
pub struct Local {
    /// The request put aside during a print, by its printer and digits. The page still shows it.
    pub aside: Option<(String, String)>,
    /// The printers whose offer was answered here.
    pub offered: Vec<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Act {
    /// Open the page, on Settings → Network.
    Open,
    Group(Group),
    /// Pair with a printer found on the network.
    Pair(String),
    /// Open the keyboard for an address.
    Add,
    /// Not now, for an offer.
    NotNow(String),
    /// Accept the pairing with these digits, so a tap never accepts one that came in its place.
    Accept(String),
    Decline,
    /// Stop asking the other printer.
    Cancel,
    /// Put a request aside during a print.
    Aside,
    /// Close why the last pairing ended.
    CloseEnded,
    Switch(Kind, bool),
    /// Ask whether to unpair a printer, by ID.
    Unpair(String),
    UnpairAnswer(bool),
    /// Open the items that look the same.
    Same,
    /// Open one, to choose, or close it.
    Item(Option<(Kind, String)>),
    Choose(Choice),
    /// Send the answers.
    Answers,
    /// Read the items again.
    Retry,
    /// Anywhere else on a card or under it: nothing, so nothing under it takes the touch.
    Covered,
}

/// An open item's buttons.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Choice {
    Mine,
    Theirs,
    Keep,
}

impl From<Act> for Action {
    fn from(a: Act) -> Action {
        Action::Peers(a)
    }
}

/// What covers the content.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Shown {
    /// The pairing's question, or its digits on the printer that asked.
    Card,
    /// The request during a print.
    Strip,
    /// The offer to pair with a printer found on the network.
    Offer,
}

impl Shown {
    /// What it keeps touches from reaching.
    pub fn area(self) -> Rect {
        match self {
            Shown::Card | Shown::Offer => blank_tag::area(),
            Shown::Strip => strip_area(),
        }
    }
}

/// The printer asks something a print or the printer needs answered, or such an answer is being typed or confirmed.
fn asks(s: &State, view: &View) -> bool {
    let p = &s.printer;
    let slip = || {
        let slip = finished::Slip::read(s)?;
        let page = view.print.slip.filter(|(at, _)| *at == slip.slipped).map(|(_, page)| page);
        (page != Some(SlipPage::Home)).then_some(())
    };
    let settings = &view.settings;
    (view.tab == Tab::Home && view.print.overlay.is_some())
        || (view.tab == Tab::Settings
            && (settings.ask.is_some() || settings.edit.is_some() || settings.mesh_keypad.is_some()))
        || klipper::shown(s)
        || spool_choice::pending(p)
        || print_flow::runout(p).is_some()
        || slip().is_some()
        || power_loss::shown(s).is_some()
        || probe_notice::shown(s).is_some()
        || blank_tag::shown(s, view).is_some()
        || run_out::shown(s, view).is_some()
}

/// What shows now.
pub fn shown(s: &State, view: &View) -> Option<Shown> {
    let peers = s.peers.as_ref()?;
    if view.standby || view.dialog.is_some() {
        return None;
    }
    let printing = s.printer.job_active();
    if let Some(pairing) = &peers.pairing {
        if view.tab == Tab::Settings && view.settings.peers.is_some() {
            return (blank_tag::shown(s, view).is_none() && run_out::shown(s, view).is_none()).then_some(Shown::Card);
        }
        let aside = view.peers.aside.as_ref().is_some_and(|(id, d)| *id == pairing.printer.id && *d == pairing.digits);
        if !pairing.asked || aside || asks(s, view) {
            return None;
        }
        return Some(if printing || view.setup.is_some() { Shown::Strip } else { Shown::Card });
    }
    // The offer interrupts nothing: only Home itself has it, between prints.
    let offered = peers.offered().filter(|p| !view.peers.offered.contains(&p.id))?;
    let home = view.tab == Tab::Home && view.preheat.is_none() && view.dry.is_none();
    // A finished print, or the question before the next one.
    let busy = print_flow::screen(s, &view.print, &crate::data::job::Job::read(&s.printer)).is_some();
    (home && !printing && !busy && !offered.name.is_empty() && !asks(s, view)).then_some(Shown::Offer)
}

pub fn draw_over(ui: &mut Ui<Action>, s: &State, shown: Shown) {
    let Some(peers) = &s.peers else { return };
    match (shown, &peers.pairing) {
        (Shown::Card, Some(pairing)) => card(ui, peers, pairing, s.peers_sending),
        (Shown::Strip, Some(pairing)) => strip(ui, pairing),
        (Shown::Offer, _) => offer(ui, peers),
        _ => {}
    }
}

// ---- the question ----------------------------------------------------------------------------------------------------

/// "Pair with Plus 5?"
fn question(name: &str, language: Language) -> String {
    match language {
        Language::English => format!("Pair with {name}?"),
        Language::French => format!("Associer avec {name} ?"),
        Language::Hungarian => format!("Párosítod ezzel: {name}?"),
        Language::Russian => format!("Связать с {name}?"),
        Language::Chinese => format!("与 {name} 配对？"),
        Language::Japanese => format!("{name} とペアリングしますか？"),
    }
}

fn pairing_with(name: &str, language: Language) -> String {
    match language {
        Language::English => format!("Pairing with {name}"),
        Language::French => format!("Association avec {name}"),
        Language::Hungarian => format!("Párosítás: {name}"),
        Language::Russian => format!("Связывание с {name}"),
        Language::Chinese => format!("正在与 {name} 配对"),
        Language::Japanese => format!("{name} とペアリング中"),
    }
}

/// How to compare the digits, on the asked printer and on the one that asked.
fn compare(name: &str, asked: bool, language: Language) -> String {
    match (language, asked) {
        (Language::English, true) => format!("Accept only if {name} shows the same number."),
        (Language::English, false) => format!("Accept on {name} if it shows the same number."),
        (Language::French, true) => format!("Acceptez seulement si {name} affiche le même numéro."),
        (Language::French, false) => format!("Acceptez sur {name} si le même numéro s’y affiche."),
        (Language::Hungarian, true) => format!("Csak akkor fogadd el, ha ugyanez a szám látszik itt: {name}."),
        (Language::Hungarian, false) => format!("Fogadd el itt, ha ugyanez a szám látszik: {name}."),
        (Language::Russian, true) => format!("Принимайте, только если на {name} такой же номер."),
        (Language::Russian, false) => format!("Примите запрос на {name}, если там такой же номер."),
        (Language::Chinese, true) => format!("只有 {name} 显示相同的数字时才接受。"),
        (Language::Chinese, false) => format!("如果 {name} 显示相同的数字，请在它上面接受。"),
        (Language::Japanese, true) => format!("{name} に同じ番号が表示されている場合だけ承認してください。"),
        (Language::Japanese, false) => format!("{name} に同じ番号が表示されたら、そちらで承認してください。"),
    }
}

fn waiting_for(name: &str, language: Language) -> String {
    match language {
        Language::English => format!("Waiting for {name}…"),
        Language::French => format!("En attente de {name}…"),
        Language::Hungarian => format!("Várakozás: {name}…"),
        Language::Russian => format!("Ожидание {name}…"),
        Language::Chinese => format!("正在等待 {name}…"),
        Language::Japanese => format!("{name} を待っています…"),
    }
}

/// Every printer that is paired with every other after this.
fn all_paired(names: &[String], language: Language) -> String {
    let wide = matches!(language, Language::Chinese | Language::Japanese);
    let names = names.join(if wide { "、" } else { ", " });
    match language {
        Language::English => format!("These printers will all be paired: {names}."),
        Language::French => format!("Ces imprimantes seront toutes associées : {names}."),
        Language::Hungarian => format!("Ezek a nyomtatók mind párosítva lesznek: {names}."),
        Language::Russian => format!("Будут связаны все эти принтеры: {names}."),
        Language::Chinese => format!("以下打印机将全部配对：{names}。"),
        Language::Japanese => format!("次のプリンターがすべてペアリングされます：{names}。"),
    }
}

/// What the printers will share, and where the switches are. None when nothing is switched on at both.
pub fn sharing(pairing: &Pairing, language: Language) -> Option<String> {
    let text = |name| crate::data::i18n::text(language, name);
    let kinds: Vec<String> = pairing.share.iter().map(|kind| text(kind.label()).to_lowercase()).collect();
    if kinds.is_empty() {
        return None;
    }
    let kinds = crate::data::box_model::list_and(&kinds, language);
    let place = format!("{} → {} → {}", text("Settings"), text("Network"), text(TITLE));
    Some(match language {
        Language::English => format!("They'll share {kinds}. Change this in {place}."),
        Language::French => format!("Elles partageront ces éléments : {kinds}. Modifiez cela dans {place}."),
        Language::Hungarian => format!("Ezeket osztják meg egymással: {kinds}. Itt módosíthatod: {place}."),
        Language::Russian => format!("Общими будут {kinds}. Изменить это можно в разделе {place}."),
        Language::Chinese => format!("它们将共享{kinds}。可在{place}中更改。"),
        Language::Japanese => format!("共有するもの：{kinds}。{place} で変更できます。"),
    })
}

/// Accepting the other printer. "Accept" is about a measurement.
fn accept(language: Language) -> &'static str {
    match language {
        Language::English => "Accept",
        Language::French => "Accepter",
        Language::Hungarian => "Elfogadás",
        Language::Russian => "Принять",
        Language::Chinese => "接受",
        Language::Japanese => "承認",
    }
}

const CONTROL_ONE: &str = "Whoever can open one of these printers can control the other.";
const CONTROL_ALL: &str = "Whoever can open one of these printers can control all of them.";
const PAD: f32 = 20.0;
const BUTTON_H: f32 = 56.0;
/// As tall as the digits get, to be read from across a room.
const DIGITS: f32 = 120.0;

/// The question on the asked printer, or the digits on the one that asked, with what the printers will share.
fn card(ui: &mut Ui<Action>, peers: &Peers, pairing: &Pairing, sending: bool) {
    let t = ui.theme;
    let language = ui.locale();
    let name = &pairing.printer.name;
    widgets::dim(ui, blank_tag::area());
    ui.hit(blank_tag::area(), Act::Covered.into());
    widgets::card(ui, content());
    let inner = content().inset(PAD);
    let (left, buttons) = inner.split_bottom(BUTTON_H, 12.0);

    // The digits take the height the text leaves.
    let title = if pairing.asked { question(name, language) } else { pairing_with(name, language) };
    let title_style = TextStyle::new(21.0, BOLD);
    let title = widgets::wrap(ui, &title, &title_style, left.w, 2);
    let details = pairing.printer.details();
    let group = peers.whole_group(pairing);
    let text_style = TextStyle::new(16.0, REGULAR);
    let small = TextStyle::new(14.0, REGULAR);
    let sharing = sharing(pairing, language).map(|text| widgets::wrap(ui, &text, &text_style, left.w, 4));
    let sharing = sharing.unwrap_or_default();
    let compare = widgets::wrap(ui, &compare(name, pairing.asked, language), &text_style, left.w, 3);
    let control = ui.tr(if group.len() > 2 { CONTROL_ALL } else { CONTROL_ONE });
    let control = widgets::wrap(ui, control, &text_style, left.w, 3);
    let all =
        if group.len() > 2 { widgets::wrap(ui, &all_paired(&group, language), &small, left.w, 6) } else { Vec::new() };
    let head_h = title.len() as f32 * TITLE_LINE + lh(14.0);
    let paragraphs = [
        (&compare, text_style, TEXT_LINE, t.ink),
        (&control, text_style, TEXT_LINE, t.ink),
        (&all, small, SMALL_LINE, t.ink_2),
        (&sharing, text_style, TEXT_LINE, t.ink_2),
    ];
    let paragraphs = paragraphs.into_iter().filter(|(lines, ..)| !lines.is_empty());
    let tail_h: f32 = paragraphs.clone().map(|(lines, _, line, _)| lines.len() as f32 * line + 6.0).sum::<f32>() - 6.0;
    let mut y = left.y - 4.0;
    for line in &title {
        widgets::text(ui, left.x, y, TITLE_LINE, line, title_style, t.ink);
        y += TITLE_LINE;
    }
    widgets::text_fit(ui, left.x, y, lh(14.0), &details, small, t.ink_3, left.w);

    let room = Rect::new(left.x, left.y - 4.0 + head_h, left.w, left.h + 4.0 - head_h - tail_h);
    if pairing.digits.is_empty() {
        let style = TextStyle::new(19.0, SEMIBOLD);
        let waiting = waiting_for(name, language);
        widgets::text_fit(ui, room.x, room.center_y() - lh(19.0) / 2.0, lh(19.0), &waiting, style, t.ink_2, room.w);
    } else {
        let digits = pairing.shown_digits();
        let mut size = room.h.clamp(40.0, DIGITS).floor();
        while size > 40.0 && ui.measure(&digits, &TextStyle::new(size, BOLD)) > room.w {
            size -= 1.0;
        }
        widgets::text(
            ui,
            room.x,
            room.center_y() - size / 2.0,
            size,
            &digits,
            TextStyle::new(size, BOLD),
            t.accent_ink,
        );
    }

    let mut y = left.bottom() - tail_h;
    for (lines, style, height, ink) in paragraphs {
        for line in lines {
            widgets::text(ui, left.x, y, height, line, style, ink);
            y += height;
        }
        y += 6.0;
    }

    let (accept, decline, cancel) = (accept(language), ui.tr("Decline"), ui.tr("Cancel"));
    if pairing.asked {
        let accept =
            (ButtonKind::Primary, Label::new(accept, 17.0), Act::Accept(pairing.digits.clone()).into(), !sending);
        let mut row = vec![(ButtonKind::Plain, Label::new(decline, 17.0), Act::Decline.into(), !sending)];
        // Accepted only with the digits in view.
        if !pairing.digits.is_empty() {
            row.push(accept);
        }
        widgets::button_row(ui, buttons, 12.0, &row);
    } else {
        widgets::button(ui, buttons, ButtonKind::Plain, Label::new(cancel, 17.0), Act::Cancel.into(), !sending);
    }
}

const TITLE_LINE: f32 = 28.0;
const TEXT_LINE: f32 = 20.0;
const SMALL_LINE: f32 = 17.0;

/// Where the request sits during a print: over the job's name, clear of the temperatures beside it and of the buttons.
fn strip_area() -> Rect {
    Rect::new(content().x, content().y, content().w - super::printing::COLUMN - super::printing::GAP, 68.0)
}

fn strip(ui: &mut Ui<Action>, pairing: &Pairing) {
    let t = ui.theme;
    ui.push(Step::Box { r: strip_area(), radius: 14.0, fill: t.surface, ring: Some(Ring::inset(t.accent, 1.5)) });
    ui.hit(strip_area(), Act::Covered.into());
    let inner = strip_area().inset_xy(14.0, 0.0);
    let cy = inner.center_y();
    let x_button = Rect::new(inner.right() - 48.0, cy - 24.0, 48.0, 48.0);
    widgets::button(ui, x_button, ButtonKind::Plain, Label::new("", 17.0).icon(Icon::X, 20.0), Act::Aside.into(), true);
    let open = ui.tr("Open");
    let w = 32.0 + ui.measure(open, &TextStyle::new(17.0, CONTROL));
    let open_at = Rect::new(x_button.x - 8.0 - w, cy - 24.0, w, 48.0);
    widgets::button(ui, open_at, ButtonKind::Primary, Label::new(open, 17.0), Act::Open.into(), true);
    // The question over its digits.
    let (title, digits) = (question(&pairing.printer.name, ui.locale()), pairing.shown_digits());
    let digits_h = if digits.is_empty() { 0.0 } else { 32.0 };
    let y = cy - (lh(16.0) + digits_h) / 2.0;
    widgets::text_fit(
        ui,
        inner.x,
        y,
        lh(16.0),
        &title,
        TextStyle::new(16.0, SEMIBOLD),
        t.ink,
        open_at.x - 14.0 - inner.x,
    );
    widgets::text(ui, inner.x, y + lh(16.0), 32.0, &digits, TextStyle::new(28.0, BOLD), t.accent_ink);
}

const OFFER: &str = "Pair the printers to share filaments, spools, presets, and updates.";

fn offer(ui: &mut Ui<Action>, peers: &Peers) {
    let Some(printer) = peers.offered() else { return };
    let t = ui.theme;
    let name = &printer.name;
    let title = match ui.locale() {
        Language::English => format!("{name} is on your network"),
        Language::French => format!("{name} est sur votre réseau"),
        Language::Hungarian => format!("Nyomtató a hálózaton: {name}"),
        Language::Russian => format!("{name} в вашей сети"),
        Language::Chinese => format!("{name} 在你的网络中"),
        Language::Japanese => format!("{name} がネットワーク上にあります"),
    };
    widgets::dim(ui, blank_tag::area());
    ui.hit(blank_tag::area(), Act::Covered.into());
    let (w, pad, icon) = (600.0, 24.0, 28.0);
    let style = TextStyle::new(17.0, REGULAR);
    let body = widgets::wrap(ui, ui.tr(OFFER), &style, w - 2.0 * pad, 3);
    let h = 2.0 * pad + lh(21.0) + lh(15.0) + 12.0 + body.len() as f32 * lh(17.0) + 22.0 + BUTTON_H;
    let r = blank_tag::area().center(w, h);
    widgets::card(ui, r);
    let inner = r.inset(pad);
    ui.push(Step::Icon { icon: Icon::Printer, x: inner.x, y: inner.y + 2.0, size: icon, color: t.accent });
    let x = inner.x + icon + 14.0;
    widgets::text_fit(ui, x, inner.y, lh(21.0), &title, TextStyle::new(21.0, BOLD), t.ink, inner.right() - x);
    let mut y = inner.y + lh(21.0);
    let details = TextStyle::new(15.0, REGULAR);
    widgets::text_fit(ui, x, y, lh(15.0), &printer.details(), details, t.ink_3, inner.right() - x);
    y += lh(15.0) + 12.0;
    for line in &body {
        widgets::text(ui, inner.x, y, lh(17.0), line, style, t.ink_2);
        y += lh(17.0);
    }
    let row = Rect::new(inner.x, inner.bottom() - BUTTON_H, inner.w, BUTTON_H);
    let (later, pair) = (ui.tr("Not now"), ui.tr("Pair"));
    let buttons = [
        (ButtonKind::Plain, Label::new(later, 17.0), Act::NotNow(printer.id.clone()).into(), true),
        (ButtonKind::Primary, Label::new(pair, 17.0), Act::Pair(printer.id.clone()).into(), true),
    ];
    widgets::button_row(ui, row, 12.0, &buttons);
}

// ---- the page --------------------------------------------------------------------------------------------------------

/// A row's height.
pub const ROW: f32 = 56.0;
fn list_rows() -> scroll::Rows {
    scroll::Rows { area: content(), height: ROW }
}
/// The items that look the same have their button under them.
fn same_rows() -> scroll::Rows {
    scroll::Rows { area: Rect::new(content().x, content().y, content().w, content().h - BUTTON_H - 12.0), height: ROW }
}

enum Row {
    /// Why the last pairing ended.
    Ended,
    Paired(usize),
    Found(usize),
    NoneFound,
    Add,
    /// This printer, to unpair it or for the update it needs.
    Own,
    Same,
    Switch(Kind, bool),
    NotShared(usize),
}

fn rows(peers: &Peers, page: &Page) -> Vec<Row> {
    let mut rows = Vec::new();
    if group(peers, page) == Group::Sharing {
        rows.extend((!peers.questions.is_empty()).then_some(Row::Same));
        rows.extend(peers.share.iter().map(|(kind, on)| Row::Switch(*kind, *on)));
        rows.extend((0..peers.not_shared.len()).map(Row::NotShared));
        return rows;
    }
    rows.extend(peers.ended.is_some().then_some(Row::Ended));
    rows.extend((0..peers.printers.len()).map(Row::Paired));
    rows.extend((0..peers.found.len()).map(Row::Found));
    if peers.printers.is_empty() && peers.found.is_empty() {
        rows.push(Row::NoneFound);
    }
    rows.push(Row::Add);
    if peers.printers.len() > 1 || peers.update_needed(&peers.id, Language::English).is_some() {
        rows.push(Row::Own);
    }
    rows
}

/// The switches show from when there's a printer to share with, so they can be set before pairing.
fn can_share(peers: &Peers) -> bool {
    !peers.printers.is_empty() || !peers.found.is_empty() || peers.pairing.is_some()
}

/// The tab shown.
fn group(peers: &Peers, page: &Page) -> Group {
    if can_share(peers) {
        page.group
    } else {
        Group::Printers
    }
}

/// Where the shown list scrolls, and how many rows it has.
pub fn list(s: &State, page: &Page) -> (scroll::Rows, usize) {
    match (&s.peers, &page.same) {
        (None, _) => (list_rows(), 0),
        (_, Some(same)) => (same_rows(), same.items.as_ref().map_or(0, Vec::len)),
        (Some(peers), None) => (list_rows(), rows(peers, page).len()),
    }
}

/// The top bar on the page: back, its name, and the tabs once there's a printer to share with.
pub fn title(ui: &mut Ui<Action>, s: &State, r: Rect, page: &Page) {
    let ink = ui.theme.ink;
    let back = Rect::new(r.x, r.center_y() - 19.0, 44.0, 38.0);
    let label = Label::new("", 16.0).icon(Icon::ArrowLeft, 20.0);
    widgets::button(ui, back, ButtonKind::Plain, label, Action::Settings(SettingsAct::Back), true);
    let x = back.right() + 8.0;
    let mut right = r.right();
    let sharing = s.peers.as_ref().filter(|p| can_share(p));
    if let Some(peers) = sharing.filter(|_| page.same.is_none()) {
        let on = group(peers, page);
        let tabs: Vec<Segment<Action>> = [(Group::Printers, "Printers"), (Group::Sharing, "Sharing")]
            .into_iter()
            .map(|(group, name)| Segment {
                label: Label::new(ui.tr(name), 16.0),
                on: on == group,
                action: Act::Group(group).into(),
                enabled: true,
            })
            .collect();
        let w = segments::width(ui, &tabs, 14.0);
        segments::segments(ui, right - w, r.center_y() - 22.0, 38.0, 14.0, tabs);
        right -= w + 12.0;
    }
    let name = ui.tr(if page.same.is_some() { SAME_TITLE } else { TITLE });
    widgets::text_fit(ui, x, r.center_y() - lh(19.0) / 2.0, lh(19.0), name, TextStyle::new(19.0, BOLD), ink, right - x);
}

pub const TITLE: &str = "Paired printers";
const SAME_TITLE: &str = "Items that look the same";
pub const UNAVAILABLE: &str = "The pairing service isn't available.";

/// Settings → Network's row: the paired printers, or that there are none.
pub fn settings_row(ui: &mut Ui<Action>, s: &State, r: Rect) {
    widgets::card(ui, r);
    let peers = s.peers.as_ref();
    let same = peers.is_some_and(|p| !p.questions.is_empty());
    let sub = if same { Some(ui.tr("Some items look the same on two printers.")) } else { None };
    let inner = super::settings::row(ui, r, TITLE, sub, true);
    let names: Vec<&str> = peers.into_iter().flat_map(|p| &p.printers).map(|p| p.printer.name.as_str()).collect();
    let shown = if names.is_empty() { ui.tr("None").to_string() } else { names.join(", ") };
    open_button(ui, inner.right(), inner.center_y(), &shown, Act::Open.into(), true);
}

pub fn draw(ui: &mut Ui<Action>, s: &State, page: &Page) {
    let Some(peers) = &s.peers else {
        return message(ui, UNAVAILABLE);
    };
    if let Some(same) = &page.same {
        return draw_same(ui, page, same);
    }
    let rows = rows(peers, page);
    let top = page.top.min(list_rows().last_top(rows.len()));
    let count = rows.len().saturating_sub(top).min(list_rows().shown());
    let card = Rect::new(content().x, content().y, content().w, count as f32 * ROW);
    widgets::card(ui, card);
    for (i, r) in rows.iter().skip(top).take(count).enumerate() {
        let at = Rect::new(card.x, card.y + i as f32 * ROW, card.w, ROW);
        if i > 0 {
            let line = ui.theme.line;
            ui.push(Step::Box { r: Rect::new(at.x, at.y, at.w, 1.0), radius: 0.0, fill: line, ring: None });
        }
        row(ui, peers, r, at, !s.peers_sending);
    }
    if top + count < rows.len() {
        widgets::fade_bottom(ui, card, card.bottom());
    }
    if let Some(id) = &page.unpair {
        ask_unpair(ui, peers, id);
    }
}

fn message(ui: &mut Ui<Action>, text: &str) {
    let text = crate::data::i18n::text(ui.locale(), text);
    let r = Rect::new(content().x, content().y, content().w, ROW);
    widgets::card(ui, r);
    let (style, color) = (TextStyle::new(17.0, REGULAR), ui.theme.ink_2);
    widgets::text_fit(ui, r.x + 16.0, r.center_y() - lh(17.0) / 2.0, lh(17.0), text, style, color, r.w - 32.0);
}

/// An icon, a name, and a line under it, up to `right`.
fn labelled(ui: &mut Ui<Action>, r: Rect, icon: Option<Icon>, name: &str, sub: Option<(&str, Color)>, right: f32) {
    let t = ui.theme;
    let mut x = r.x + 16.0;
    if let Some(icon) = icon {
        ui.push(Step::Icon { icon, x, y: r.center_y() - 11.0, size: 22.0, color: t.ink_2 });
        x += 22.0 + 12.0;
    }
    let sub = sub.filter(|(text, _)| !text.is_empty());
    let y = r.center_y() - (lh(17.0) + if sub.is_some() { lh(14.0) } else { 0.0 }) / 2.0;
    widgets::text_fit(ui, x, y, lh(17.0), name, TextStyle::new(17.0, SEMIBOLD), t.ink, right - x);
    if let Some((text, color)) = sub {
        widgets::text_fit(ui, x, y + lh(17.0), lh(14.0), text, TextStyle::new(14.0, REGULAR), color, right - x);
    }
}

/// A button at a row's right edge. Returns where the text before it ends.
fn row_button(ui: &mut Ui<Action>, r: Rect, kind: ButtonKind, text: &str, act: Act, enabled: bool) -> f32 {
    let w = 32.0 + ui.measure(text, &TextStyle::new(16.0, CONTROL));
    let b = Rect::new(r.right() - 16.0 - w, r.center_y() - 22.0, w, 44.0);
    widgets::button(ui, b, kind, Label::new(text, 16.0), act.into(), enabled);
    b.x - 12.0
}

fn row(ui: &mut Ui<Action>, peers: &Peers, row: &Row, r: Rect, enabled: bool) {
    let t = ui.theme;
    let language = ui.locale();
    match row {
        Row::Ended => {
            let Some(ended) = &peers.ended else { return };
            let b = Rect::new(r.right() - 16.0 - 44.0, r.center_y() - 22.0, 44.0, 44.0);
            let close = Label::new("", 16.0).icon(Icon::X, 18.0);
            widgets::button(ui, b, ButtonKind::Plain, close, Act::CloseEnded.into(), enabled);
            let icon = Step::Icon {
                icon: Icon::CircleAlert,
                x: r.x + 16.0,
                y: r.center_y() - 11.0,
                size: 22.0,
                color: t.warn,
            };
            ui.push(icon);
            let style = TextStyle::new(16.0, REGULAR);
            let x = r.x + 16.0 + 22.0 + 12.0;
            let lines = widgets::wrap(ui, &ended.message(language), &style, b.x - 12.0 - x, 2);
            let top = r.center_y() - lines.len() as f32 * 10.0;
            for (i, line) in lines.iter().enumerate() {
                widgets::text(ui, x, top + i as f32 * 20.0, 20.0, line, style, t.ink);
            }
        }
        Row::Paired(i) => {
            let p = &peers.printers[*i];
            let right =
                row_button(ui, r, ButtonKind::Plain, ui.tr("Unpair"), Act::Unpair(p.printer.id.clone()), enabled);
            let parts = [p.status(language), p.printer.details()];
            let status = parts.iter().filter(|p| !p.is_empty()).cloned().collect::<Vec<_>>().join(" · ");
            let sub = match peers.update_needed(&p.printer.id, language).filter(|_| p.online) {
                Some(line) => (line, t.warn),
                None => (status, t.ink_3),
            };
            labelled(ui, r, Some(Icon::Printer), &p.printer.name, Some((&sub.0, sub.1)), right);
        }
        Row::Found(i) => {
            let p = &peers.found[*i].printer;
            let right = row_button(ui, r, ButtonKind::Plain, ui.tr("Pair"), Act::Pair(p.id.clone()), enabled);
            labelled(ui, r, Some(Icon::Printer), &p.name, Some((&p.details(), t.ink_3)), right);
        }
        Row::NoneFound => {
            let (style, text) = (TextStyle::new(17.0, REGULAR), ui.tr("No other Valve Oil printers found."));
            widgets::text_fit(
                ui,
                r.x + 16.0,
                r.center_y() - lh(17.0) / 2.0,
                lh(17.0),
                text,
                style,
                t.ink_2,
                r.w - 32.0,
            );
        }
        Row::Add => {
            ui.hit(r, Act::Add.into());
            let size = 18.0;
            let x = r.right() - 16.0 - size;
            ui.push(Step::Icon { icon: Icon::ChevronRight, x, y: r.center_y() - size / 2.0, size, color: t.ink_3 });
            labelled(ui, r, Some(Icon::Plus), ui.tr("Add by address"), None, x - 12.0);
        }
        Row::Own => {
            // With one other printer, unpairing that one is the same.
            let right = if peers.printers.len() > 1 {
                row_button(ui, r, ButtonKind::Plain, ui.tr("Unpair"), Act::Unpair(peers.id.clone()), enabled)
            } else {
                r.right() - 16.0
            };
            let need = peers.update_needed(&peers.id, language);
            let sub = need.as_deref().map(|need| (need, t.warn));
            labelled(ui, r, Some(Icon::Printer), ui.tr("This printer"), sub, right);
        }
        Row::Same => {
            let count: u64 = peers.questions.iter().map(|(_, n)| n).sum();
            let b = open_button(ui, r.right() - 16.0, r.center_y(), &count.to_string(), Act::Same.into(), true);
            labelled(ui, r, None, ui.tr(SAME_TITLE), None, b.x - 12.0);
        }
        Row::Switch(kind, on) => {
            let (x, y) = (r.right() - 16.0 - toggle::WIDTH, r.center_y() - toggle::HEIGHT / 2.0);
            toggle::toggle(ui, x, y, *on, r, Act::Switch(*kind, !on).into(), true);
            labelled(ui, r, None, ui.tr(kind.label()), None, x - 12.0);
        }
        Row::NotShared(i) => {
            let n = &peers.not_shared[*i];
            let name = not_shared(&n.name, language);
            labelled(ui, r, Some(Icon::CircleAlert), &name, Some((n.why(language), t.warn)), r.right() - 16.0);
        }
    }
}

fn not_shared(name: &str, language: Language) -> String {
    match language {
        Language::English => format!("{name} isn't shared."),
        Language::French => format!("{name} n’est pas partagé."),
        Language::Hungarian => format!("Nincs megosztva: {name}."),
        Language::Russian => format!("{name}: не передаётся другим принтерам."),
        Language::Chinese => format!("{name} 未共享。"),
        Language::Japanese => format!("{name} は共有されていません。"),
    }
}

const UNPAIR_KEEPS: &str =
    "It keeps its filaments, spools, presets, and notification services. Later changes aren't shared.";

fn ask_unpair(ui: &mut Ui<Action>, peers: &Peers, id: &str) {
    let question = match (peers.name_of(id), ui.locale()) {
        (None, _) if id == peers.id => ui.tr("Unpair this printer?").to_string(),
        // Unpaired elsewhere meanwhile.
        (None, _) => return,
        (Some(name), Language::English) => format!("Unpair {name}?"),
        (Some(name), Language::French) => format!("Dissocier {name} ?"),
        (Some(name), Language::Hungarian) => format!("Leválasztod: {name}?"),
        (Some(name), Language::Russian) => format!("Отвязать {name}?"),
        (Some(name), Language::Chinese) => format!("取消与 {name} 的配对？"),
        (Some(name), Language::Japanese) => format!("{name} のペアリングを解除しますか？"),
    };
    let (keep, act) = (Label::new(ui.tr("Cancel"), 17.0), Label::new(ui.tr("Unpair"), 17.0));
    let (on_keep, on_act) = (Act::UnpairAnswer(false).into(), Act::UnpairAnswer(true).into());
    let screen = crate::screens::frame::screen();
    widgets::confirm_body(ui, screen, &question, ui.tr(UNPAIR_KEEPS), keep, (act, ButtonKind::Danger), on_keep, on_act);
}

// ---- items that look the same ----------------------------------------------------------------------------------------

/// "Join 20", or Save when something else than joining was chosen.
fn send_label(answered: &[(&Question, Answer)], language: Language) -> String {
    let n = answered.len();
    if answered.iter().any(|(_, a)| matches!(a, Answer::Keep(_))) {
        return crate::data::i18n::text(language, "Save").into();
    }
    match language {
        Language::English => format!("Join {n}"),
        Language::French => format!("Fusionner ({n})"),
        Language::Hungarian => format!("Összevonás ({n})"),
        Language::Russian => format!("Объединить ({n})"),
        Language::Chinese => format!("合并 {n} 项"),
        Language::Japanese => format!("{n} 件を統合"),
    }
}

fn draw_same(ui: &mut Ui<Action>, page: &Page, same: &Same) {
    let t = ui.theme;
    if let Some(why) = &same.failed {
        message(ui, why);
        let b = Rect::new(content().x, content().y + ROW + 12.0, 208.0, BUTTON_H);
        let label = Label::new(ui.tr("Try again"), 17.0).icon(Icon::RefreshCw, 18.0);
        return widgets::button(ui, b, ButtonKind::Plain, label, Act::Retry.into(), true);
    }
    let Some(items) = &same.items else {
        return message(ui, "Loading…");
    };
    let top = page.top.min(same_rows().last_top(items.len()));
    let count = items.len().saturating_sub(top).min(same_rows().shown());
    let card = Rect::new(content().x, content().y, content().w, count as f32 * ROW);
    widgets::card(ui, card);
    for (i, item) in items.iter().skip(top).take(count).enumerate() {
        let r = Rect::new(card.x, card.y + i as f32 * ROW, card.w, ROW);
        if i > 0 {
            ui.push(Step::Box { r: Rect::new(r.x, r.y, r.w, 1.0), radius: 0.0, fill: t.line, ring: None });
        }
        let answer = same.answer(item);
        let (kind, text) = match &answer {
            None => (ButtonKind::Plain, ui.tr("Choose").to_string()),
            Some(Answer::Keep(_)) => (ButtonKind::On, ui.tr(KEEP_BOTH).to_string()),
            Some(_) if item.same => (ButtonKind::On, join(ui.locale()).to_string()),
            Some(Answer::Mine) => (ButtonKind::On, ui.tr("This printer").to_string()),
            Some(Answer::Theirs) => (ButtonKind::On, ui.fit(&item.printer, &TextStyle::new(16.0, CONTROL), 200.0)),
        };
        let open = Act::Item(Some((item.kind, item.id.clone())));
        let right = row_button(ui, r, kind, &text, open, !same.sending);
        let parts = [ui.tr(item.kind.one()), &item.printer];
        let sub = parts.into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>().join(" · ");
        labelled(ui, r, None, &item.name, Some((&sub, t.ink_3)), right);
    }
    if top + count < items.len() {
        widgets::fade_bottom(ui, card, card.bottom());
    }
    let answered = same.answered();
    if !answered.is_empty() {
        let b = Rect::new(content().x, content().bottom() - BUTTON_H, content().w, BUTTON_H);
        let label = send_label(&answered, ui.locale());
        widgets::button(ui, b, ButtonKind::Primary, Label::new(&label, 17.0), Act::Answers.into(), !same.sending);
    }
    if let Some(item) = same.opened() {
        draw_item(ui, item, same.answer(item));
    }
}

/// Joining two items into one, which isn't joining a network.
fn join(language: Language) -> &'static str {
    match language {
        Language::English => "Join",
        Language::French => "Fusionner",
        Language::Hungarian => "Összevonás",
        Language::Russian => "Объединить",
        Language::Chinese => "合并",
        Language::Japanese => "統合",
    }
}

const KEEP_BOTH: &str = "Keep both";
/// The differing values that fit.
const SHOWN_VALUES: usize = 6;

/// An item's values on both printers, and what to do with it.
fn draw_item(ui: &mut Ui<Action>, item: &Question, answer: Option<Answer>) {
    let t = ui.theme;
    let screen = crate::screens::frame::screen();
    let close: Action = Act::Item(None).into();
    widgets::dim(ui, screen);
    ui.hit(screen, close.clone());
    let (values, others) = item.differences(ui.locale());
    let note = match (values.is_empty(), others) {
        (true, false) => Some("The values are the same on both."),
        (true, true) => Some("Other settings differ."),
        (false, true) => Some("Other settings differ too."),
        (false, false) => None,
    };
    let (w, pad, line) = (640.0, 20.0, 28.0);
    let shown = values.len().min(SHOWN_VALUES);
    let table = if shown > 0 { (shown + 1) as f32 * line + 8.0 } else { 0.0 };
    let note_h = if note.is_some() { lh(16.0) + 8.0 } else { 0.0 };
    let r = screen.center(w, 2.0 * pad + lh(21.0) + 8.0 + table + note_h + 8.0 + BUTTON_H);
    widgets::card(ui, r);
    ui.hit(r, Act::Covered.into());
    let inner = r.inset(pad);
    let x_at = Rect::new(inner.right() - 44.0, inner.y - 7.0, 44.0, 44.0);
    widgets::button(ui, x_at, ButtonKind::Plain, Label::new("", 17.0).icon(Icon::X, 20.0), close, true);
    let title_w = x_at.x - 12.0 - inner.x;
    widgets::text_fit(ui, inner.x, inner.y, lh(21.0), &item.name, TextStyle::new(21.0, BOLD), t.ink, title_w);
    let mut y = inner.y + lh(21.0) + 8.0;
    let this = ui.tr("This printer");
    let columns = [inner.x, inner.x + 190.0, inner.x + 400.0];
    let widths = [180.0, 200.0, inner.right() - columns[2]];
    if shown > 0 {
        for (i, text) in ["", this, &item.printer].into_iter().enumerate() {
            let style = TextStyle::new(14.0, SEMIBOLD);
            widgets::text_fit(ui, columns[i], y, line, text, style, t.ink_3, widths[i]);
        }
        y += line;
        for (name, mine, theirs) in values.iter().take(shown) {
            for (i, text) in [name, mine, theirs].into_iter().enumerate() {
                let (style, color) = if i == 0 { (REGULAR, t.ink_2) } else { (SEMIBOLD, t.ink) };
                let text = if text.is_empty() { "–" } else { text };
                widgets::text_fit(ui, columns[i], y, line, text, TextStyle::new(16.0, style), color, widths[i]);
            }
            y += line;
        }
        y += 8.0;
    }
    if let Some(note) = note {
        let style = TextStyle::new(16.0, REGULAR);
        widgets::text_fit(ui, inner.x, y, lh(16.0), ui.tr(note), style, t.ink_2, inner.w);
    }
    let row = Rect::new(inner.x, inner.bottom() - BUTTON_H, inner.w, BUTTON_H);
    let kind = |on: bool| if on { ButtonKind::On } else { ButtonKind::Plain };
    let theirs = ui.fit(&item.printer, &TextStyle::new(17.0, CONTROL), 180.0);
    let (join, keep) = (join(ui.locale()), ui.tr(KEEP_BOTH));
    let choose = |c: Choice| -> Action { Act::Choose(c).into() };
    let mut buttons = if !item.join {
        Vec::new()
    } else if item.same {
        vec![(kind(answer == Some(Answer::Mine)), Label::new(join, 17.0), choose(Choice::Mine), true)]
    } else {
        vec![
            (kind(answer == Some(Answer::Mine)), Label::new(this, 17.0), choose(Choice::Mine), true),
            (kind(answer == Some(Answer::Theirs)), Label::new(&theirs, 17.0), choose(Choice::Theirs), true),
        ]
    };
    if item.can_keep() {
        let on = matches!(answer, Some(Answer::Keep(_)));
        buttons.push((kind(on), Label::new(keep, 17.0), choose(Choice::Keep), true));
    }
    widgets::button_row(ui, row, 10.0, &buttons);
}

/// From a state file's `view.peers`: `{"tab": "sharing", "top": 2, "unpair": "<id>", "same": true, "open": "<id>"}`,
/// with the items in the file's `peer_questions`, by kind, as the service gives them.
pub fn from_fixture(v: &serde_json::Value, questions: &serde_json::Value, peers: Option<&Peers>) -> Option<Page> {
    if !v.is_object() {
        return None;
    }
    let same = (v["same"] == true).then(|| {
        let items: Option<Vec<Question>> = questions.as_object().zip(peers).map(|(kinds, peers)| {
            let kinds = kinds.iter().filter_map(|(kind, v)| Some((Kind::from_id(kind)?, v)));
            kinds.flat_map(|(kind, v)| Question::list(kind, v, peers)).collect()
        });
        let open = v["open"]
            .as_str()
            .and_then(|id| items.iter().flatten().find(|q| q.id == id).map(|q| (q.kind, q.id.clone())));
        Same { items, open, ..Same::default() }
    });
    Some(Page {
        group: if v["tab"] == "sharing" { Group::Sharing } else { Group::Printers },
        top: v["top"].as_u64().unwrap_or(0) as usize,
        drag_from: None,
        unpair: v["unpair"].as_str().map(String::from),
        same,
    })
}
