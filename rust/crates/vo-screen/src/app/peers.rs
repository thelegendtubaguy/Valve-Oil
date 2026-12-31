//! The app's side of paired printers (`screens::peers`): following the pairing service on the printer
//! (`vo-services peers`), and what the operator does on the page, on a pairing's question, and on the offer. The service
//! says everything that changes over its WebSocket, so an answer to a request says only whether it was taken.

use super::{App, Event};
use crate::data::files::decode_png;
use crate::data::i18n::{text, Language};
use crate::data::other_queues::{self, OtherQueue, Picture};
use crate::data::peers::{self, Answer, Kind, Peers, Question};
use crate::data::status_service;
use crate::gfx::image::{image_id, Image};
use crate::panel::touch::Gesture;
use crate::screens::peers::{shown, Act, Choice, Local, Page, Same, UNAVAILABLE};
use crate::screens::settings::{Act as SettingsAct, Edit, Editing, Pane};
use crate::screens::{self, Action, Tab};
use crate::ui::keyboard::{self, Keys};
use crate::ui::toast::Toast;
use serde_json::{json, Value};
use std::sync::mpsc::Sender;
use std::time::{Duration, Instant};

/// Longer than the service waits for another printer.
const TIMEOUT: Duration = Duration::from_secs(30);
/// The longest host name there is.
const ADDRESS_LIMIT: usize = 253;
const NAME_LIMIT: usize = 100;

/// What a request was for.
#[derive(Clone, Debug, PartialEq)]
pub enum Call {
    /// Pair with a printer, found or by the address on the keyboard.
    Pair,
    Address,
    /// An answer to a pairing, or an unpairing.
    Answer,
    /// Not now. The offer is gone here whatever the service says.
    Dismiss,
    Switch(Kind, bool),
    /// Take a print from another printer's queue.
    Take,
    /// Stop taking one, or close why it failed.
    TakeEnd,
}

pub enum Reply {
    Done(Call, Result<Value, String>),
    /// The items that look the same, by kind, for the list opened then.
    Questions(u64, Result<Vec<(Kind, Value)>, String>),
    /// Whether each kind's answers were taken.
    Answers(Vec<(Kind, Result<Value, String>)>),
    /// The other printers' queues, by the read they answer.
    Queues(u64, Result<Vec<OtherQueue>, String>),
    /// A picture of a print in one, or None without one.
    Picture(Picture, Option<Image>),
}

#[derive(Default)]
pub(super) struct Work {
    /// Switches on their way, shown as they were set until the service has answered.
    switches: Vec<(Kind, bool)>,
    /// The last list of items asked for.
    run: u64,
    /// The last call's route and body.
    #[cfg(test)]
    pub(super) sent: Option<(String, Value)>,
}

/// Follows the service on a thread of its own for as long as the screen runs.
pub(super) fn follow(tx: Sender<Event>) {
    let address = vo_common::net::local(peers::ADDRESS);
    std::thread::Builder::new()
        .name("peers".into())
        .stack_size(128 * 1024)
        .spawn(move || peers::follow(&address, |state| tx.send(Event::Peers(state)).is_ok()))
        .ok();
}

/// One request to the service: its answer, or its words for the operator, empty when it can't be reached.
fn request(method: &str, route: &str, body: Option<Value>) -> Result<Value, String> {
    let address = vo_common::net::local(peers::ADDRESS);
    let answer = status_service::request(&address, "peers", TIMEOUT, method, route, body.as_ref());
    let answer = answer.map_err(|_| String::new())?;
    if (200..300).contains(&answer.status) {
        return Ok(answer.body);
    }
    let said = |key: &str| answer.body[key].as_str().filter(|m| !m.trim().is_empty()).map(String::from);
    Err(said("message").or_else(|| said("error")).unwrap_or_else(|| format!("HTTP {}", answer.status)))
}

/// The other printers' queues.
pub(super) fn fetch(route: &str) -> Result<Vec<OtherQueue>, String> {
    request("GET", route, None).map(|answer| other_queues::parse(&answer))
}

/// A queued print's picture, decoded.
pub(super) fn picture(key: &Picture) -> Option<Image> {
    let (printer, id, size) = key;
    let address = vo_common::net::local(peers::ADDRESS);
    let route = format!("v1/queue/{printer}/{id}/picture");
    let png = status_service::bytes(&address, "peers", TIMEOUT, &route).ok()??;
    decode_png(&png, image_id(&(key, png.len())), *size)
}

impl App {
    /// Runs `ask` off the drawing thread. Without a thread the reply says the service can't be reached.
    pub(super) fn peers_thread(&mut self, ask: impl FnOnce() -> Reply + Send + 'static, failed: Reply) {
        let tx = self.tx.clone();
        let started = std::thread::Builder::new().name("peers-call".into()).stack_size(256 * 1024).spawn(move || {
            let _ = tx.send(Event::PeersReply(ask()));
        });
        if started.is_err() {
            self.peers_reply(failed);
        }
    }

    pub(super) fn peers_call(&mut self, call: Call, method: &'static str, route: String, body: Value) {
        if matches!(call, Call::Pair | Call::Address | Call::Answer) {
            self.state.peers_sending = true;
        }
        #[cfg(test)]
        {
            self.peers.sent = Some((route.clone(), body.clone()));
        }
        let failed = Reply::Done(call.clone(), Err(String::new()));
        self.peers_thread(move || Reply::Done(call, request(method, &route, Some(body))), failed);
    }

    fn peers_page(&mut self) -> Option<&mut Page> {
        self.view.settings.peers.as_mut()
    }

    fn peers_same(&mut self) -> Option<&mut Same> {
        self.peers_page()?.same.as_mut()
    }

    /// The service's state changed, or the service went away.
    pub(super) fn peers_state(&mut self, state: Option<Value>) {
        let mut new = state.as_ref().map(Peers::parse);
        if let Some(new) = new.as_mut() {
            for (kind, on) in &self.peers.switches {
                new.set(*kind, *on);
            }
        }
        if new == self.state.peers {
            return;
        }
        let was = shown(&self.state, &self.view);
        let old = std::mem::replace(&mut self.state.peers, new);
        self.take_changed(old.as_ref().and_then(|peers| peers.take.clone()));
        // What the others are doing, and that their queues changed.
        self.dirty |= screens::other_queues::shows(&self.state, &self.view);
        let new = self.state.peers.as_ref();
        let pairing = |p: Option<&Peers>| p.and_then(|p| p.pairing.clone());
        let names = |p: Option<&Peers>| {
            p.map(|p| p.printers.iter().map(|p| p.printer.name.clone()).collect::<Vec<_>>()).unwrap_or_default()
        };
        // Both printers say it once they're paired, where the question or its digits just showed.
        let asked = pairing(old.as_ref());
        let paired = asked.as_ref().filter(|_| was.is_some()).and_then(|asked| {
            let id = &asked.printer.id;
            let before = old.as_ref().and_then(|p| p.name_of(id));
            new.filter(|_| before.is_none())?.name_of(id).map(String::from)
        });
        // Another printer's progress changes often, and shows only on the page.
        self.dirty |= self.view.tab == Tab::Settings
            || asked != pairing(new)
            || names(old.as_ref()) != names(new)
            || was != shown(&self.state, &self.view);
        let ended =
            new.filter(|p| was.is_some() && asked.is_some() && p.pairing.is_none()).and_then(|p| p.ended.clone());
        self.peers_settle();
        let language = self.state.language();
        if let Some(name) = paired {
            self.toast(Toast::ok(paired_with(&name, language), Instant::now()));
        } else if let Some(ended) = ended.filter(|_| self.view.settings.peers.is_none()) {
            // The page says it until it's closed there.
            self.toast(Toast::error(ended.message(language), Instant::now()));
        }
    }

    /// Closes what the new state has no use for: a question about a printer that's gone, and a list of items that were
    /// answered elsewhere. A list whose items changed is read again.
    fn peers_settle(&mut self) {
        let Some(peers) = &self.state.peers else { return };
        let Local { aside, offered } = &mut self.view.peers;
        if peers.pairing.is_none() {
            *aside = None;
        }
        offered.retain(|id| peers.found.iter().any(|f| f.offer && f.printer.id == *id));
        let counts = peers.questions.clone();
        let own = peers.id.clone();
        let gone = |id: &String| peers.name_of(id).is_none() && (*id != own || peers.printers.is_empty());
        let Some(page) = self.view.settings.peers.as_mut() else { return };
        page.unpair = page.unpair.take().filter(|id| !gone(id));
        let Some(same) = page.same.as_ref().filter(|same| !same.sending) else { return };
        if counts.is_empty() {
            (page.same, page.top) = (None, 0);
            return;
        }
        let have = |kind: Kind| same.items.iter().flatten().filter(|q| q.kind == kind).count() as u64;
        let stale =
            Kind::ALL.into_iter().any(|k| have(k) != counts.iter().find(|(kind, _)| *kind == k).map_or(0, |(_, n)| *n));
        if stale && same.items.is_some() {
            self.peers_read_same();
        }
    }

    /// Reads the items that look the same, keeping what was chosen.
    fn peers_read_same(&mut self) {
        let Some(peers) = &self.state.peers else { return };
        let kinds: Vec<Kind> = peers.questions.iter().map(|(kind, _)| *kind).collect();
        self.peers.run += 1;
        let run = self.peers.run;
        let ask = move || {
            let read = |kind: Kind| Ok((kind, request("GET", &format!("v1/questions/{}", kind.id()), None)?));
            Reply::Questions(run, kinds.into_iter().map(read).collect())
        };
        self.peers_thread(ask, Reply::Questions(run, Err(String::new())));
    }

    /// A touch on a pairing's question or the offer. A tap acts only where the finger went down on the same button, so
    /// one meant for what was there before a request came doesn't accept it, and nothing reaches what's under it.
    /// Returns whether it was taken.
    pub(super) fn peers_gesture(&mut self, g: &Gesture) -> bool {
        let at = match *g {
            Gesture::Press(x, y) | Gesture::Tap(x, y) | Gesture::Hold(x, y) => (x, y),
            Gesture::Drag { from, .. } => from,
            Gesture::Release => return false,
        };
        if !shown(&self.state, &self.view).is_some_and(|s| s.area().contains(at.0, at.1)) {
            return false;
        }
        let hit = self.hits.iter().rev().find(|(r, _)| r.contains(at.0, at.1)).map(|(_, a)| a.clone());
        let hit = hit.filter(|a| matches!(a, Action::Peers(_) | Action::DismissToast));
        self.view.print.cancel_hold = None;
        self.dirty = true;
        match g {
            Gesture::Press(..) => self.pressed = hit,
            Gesture::Tap(..) => {
                let pressed = self.pressed.take();
                if let Some(action) = hit.filter(|hit| pressed.as_ref() == Some(hit)) {
                    self.act(action);
                }
            }
            _ => self.pressed = None,
        }
        true
    }

    /// A finger went down: where a drag of the page's rows starts from.
    pub(super) fn peers_press(&mut self) {
        if let Some(page) = self.peers_page() {
            page.drag_from = Some(page.top);
        }
    }

    pub(super) fn peers_drag(&mut self, from: (f32, f32), to: (f32, f32)) {
        if self.view.tab != Tab::Settings || self.view.settings.edit.is_some() {
            return;
        }
        let Some(page) = self.view.settings.peers.as_mut() else { return };
        if page.unpair.is_some() || page.same.as_ref().is_some_and(|same| same.open.is_some()) {
            return;
        }
        let Some(base) = page.drag_from else { return };
        let (list, count) = screens::peers::list(&self.state, page);
        self.dirty |= list.drag(&mut page.top, base, from, to, count);
    }

    pub(super) fn peers_act(&mut self, act: Act) {
        let Some(peers) = &self.state.peers else {
            // The page says the service isn't there.
            if act == Act::Open {
                self.peers_open();
            }
            return;
        };
        match act {
            Act::Open => self.peers_open(),
            Act::Group(group) => {
                if let Some(page) = self.peers_page() {
                    *page = Page { group, ..Page::default() };
                }
            }
            Act::Pair(id) => {
                self.view.peers.offered.push(id.clone());
                if self.view.settings.peers.is_none() {
                    self.peers_open();
                }
                self.peers_call(Call::Pair, "POST", "v1/pair".into(), json!({ "id": id }));
            }
            Act::Add => {
                // An address has digits and dots.
                let keys = Keys { page: keyboard::Page::Symbols, ..Keys::new("", ADDRESS_LIMIT) };
                self.peers_type(Editing::Address, keys);
            }
            Act::NotNow(id) => {
                self.peers_call(Call::Dismiss, "POST", format!("v1/found/{id}/dismiss"), json!({}));
                self.view.peers.offered.push(id);
            }
            Act::Accept(digits) => {
                // The digits the operator saw: the service refuses them when another printer is asking by now.
                if peers.pairing.as_ref().is_some_and(|p| p.asked) && !digits.is_empty() {
                    self.peers_call(Call::Answer, "POST", "v1/pair/accept".into(), json!({ "digits": digits }));
                }
            }
            Act::Decline => self.peers_call(Call::Answer, "POST", "v1/pair/decline".into(), json!({})),
            Act::Cancel | Act::CloseEnded => self.peers_call(Call::Answer, "POST", "v1/pair/cancel".into(), json!({})),
            Act::Aside => {
                self.view.peers.aside = peers.pairing.as_ref().map(|p| (p.printer.id.clone(), p.digits.clone()))
            }
            Act::Switch(kind, on) => {
                self.peers.switches.retain(|(k, _)| *k != kind);
                self.peers.switches.push((kind, on));
                if let Some(peers) = self.state.peers.as_mut() {
                    peers.set(kind, on);
                }
                self.peers_call(Call::Switch(kind, on), "PATCH", "v1/share".into(), json!({ kind.id(): on }));
            }
            Act::Unpair(id) => {
                if let Some(page) = self.peers_page() {
                    page.unpair = Some(id);
                }
            }
            Act::UnpairAnswer(yes) => {
                let id = self.peers_page().and_then(|page| page.unpair.take());
                if let Some(id) = id.filter(|_| yes) {
                    self.peers_call(Call::Answer, "DELETE", format!("v1/printers/{id}"), json!({}));
                }
            }
            Act::Same | Act::Retry => {
                if let Some(page) = self.peers_page() {
                    (page.same, page.top) = (Some(Same::default()), 0);
                    self.peers_read_same();
                }
            }
            Act::Item(open) => {
                if let Some(same) = self.peers_same() {
                    same.open = open;
                }
            }
            Act::Choose(choice) => self.peers_choose(choice),
            Act::Answers => self.peers_answers(),
            Act::Covered => {}
        }
    }

    fn peers_open(&mut self) {
        self.act(Action::Tab(Tab::Settings));
        self.settings_act(SettingsAct::Pane(Pane::Network));
        self.view.settings.edit = None;
        self.view.settings.peers = Some(Page::default());
    }

    fn peers_type(&mut self, what: Editing, keys: Keys) {
        self.view.settings.edit = Some(Edit { what, keys, show: false, message: String::new() });
    }

    /// Pair on the keyboard.
    pub(super) fn peers_add(&mut self) {
        let Some(edit) = &self.view.settings.edit else { return };
        let address = edit.keys.text.trim().to_string();
        if !address.is_empty() && !self.state.peers_sending {
            self.peers_call(Call::Address, "POST", "v1/pair".into(), json!({ "address": address }));
        }
    }

    fn peers_choose(&mut self, choice: Choice) {
        let Some(same) = self.peers_same() else { return };
        let Some(item) = same.opened().cloned() else { return };
        let key = (item.kind, item.id.clone());
        let answer = match choice {
            Choice::Mine => Answer::Mine,
            Choice::Theirs => Answer::Theirs,
            Choice::Keep if item.needs_name() => {
                let name = format!("{} {}", item.name, item.printer);
                let what = Editing::ItemName { kind: key.0, id: key.1, printer: item.printer };
                return self.peers_type(what, Keys::new(name.trim(), NAME_LIMIT));
            }
            Choice::Keep => Answer::Keep(None),
        };
        same.choose(key, answer);
        same.open = None;
    }

    /// Save on the keyboard: the new name of an item kept beside this printer's.
    pub(super) fn peers_named(&mut self, kind: Kind, id: String) {
        let Some(edit) = self.view.settings.edit.as_ref() else { return };
        let name = edit.keys.text.trim().to_string();
        let taken = |q: &Question| q.name.to_lowercase() == name.to_lowercase();
        let taken = self.view.settings.peers.iter().filter_map(|p| p.same.as_ref()?.opened()).any(taken);
        if name.is_empty() || taken {
            let why = text(self.state.language(), "Another name is needed.").to_string();
            if let Some(edit) = self.view.settings.edit.as_mut() {
                edit.message = why;
            }
            return;
        }
        self.view.settings.edit = None;
        if let Some(same) = self.peers_same() {
            same.choose((kind, id), Answer::Keep(Some(name)));
            same.open = None;
        }
    }

    fn peers_answers(&mut self) {
        let Some(same) = self.peers_same().filter(|same| !same.sending) else { return };
        let answered = same.answered();
        let of = |kind: Kind| {
            let all: Vec<Value> = answered.iter().filter(|(q, _)| q.kind == kind).map(|(q, a)| q.answer(a)).collect();
            (!all.is_empty()).then_some((kind, all))
        };
        let bodies: Vec<(Kind, Vec<Value>)> = Kind::ALL.into_iter().filter_map(of).collect();
        if bodies.is_empty() {
            return;
        }
        same.sending = true;
        let failed = Reply::Answers(bodies.iter().map(|(kind, _)| (*kind, Err(String::new()))).collect());
        let send = |(kind, answers): (Kind, Vec<Value>)| {
            let body = json!({ "answers": answers });
            (kind, request("POST", &format!("v1/questions/{}", kind.id()), Some(body)))
        };
        self.peers_thread(move || Reply::Answers(bodies.into_iter().map(send).collect()), failed);
    }

    /// Why the service refused, or that it isn't there.
    fn peers_why(&self, why: String) -> String {
        if why.is_empty() {
            text(self.state.language(), UNAVAILABLE).into()
        } else {
            why
        }
    }

    pub(super) fn peers_reply(&mut self, reply: Reply) {
        self.dirty = true;
        match reply {
            Reply::Done(call, result) => {
                if matches!(call, Call::Pair | Call::Address | Call::Answer) {
                    self.state.peers_sending = false;
                }
                let refused = result.err().map(|why| self.peers_why(why));
                match (&call, refused) {
                    (Call::Dismiss, _) => {}
                    (Call::Take, Some(why)) => self.take_refused(why),
                    (Call::TakeEnd, Some(why)) => {
                        self.view.queue.take_sent = false;
                        self.toast(Toast::error(why, Instant::now()));
                    }
                    (Call::Switch(kind, on), refused) => {
                        // Set again meanwhile: that one's answer counts.
                        if !self.peers.switches.contains(&(*kind, *on)) {
                            return;
                        }
                        self.peers.switches.retain(|(k, _)| k != kind);
                        if let Some(why) = refused {
                            if let Some(peers) = self.state.peers.as_mut() {
                                peers.set(*kind, !on);
                            }
                            self.toast(Toast::error(why, Instant::now()));
                        }
                    }
                    (Call::Address, refused) => {
                        let typing = self.view.settings.edit.as_mut().filter(|edit| edit.what == Editing::Address);
                        match (typing, refused) {
                            (Some(edit), Some(why)) => edit.message = why,
                            (Some(_), None) => self.view.settings.edit = None,
                            (None, Some(why)) => self.toast(Toast::error(why, Instant::now())),
                            (None, None) => {}
                        }
                    }
                    (_, Some(why)) => self.toast(Toast::error(why, Instant::now())),
                    (_, None) => {}
                }
            }
            Reply::Questions(run, result) => {
                if run != self.peers.run {
                    return;
                }
                let read = result.map_err(|why| self.peers_why(why)).map(|kinds| {
                    let peers = self.state.peers.clone().unwrap_or_default();
                    kinds.iter().flat_map(|(kind, v)| Question::list(*kind, v, &peers)).collect::<Vec<_>>()
                });
                let Some(same) = self.peers_same() else { return };
                match read {
                    Ok(items) => (same.items, same.failed) = (Some(items), None),
                    // A list already shown stays.
                    Err(why) if same.items.is_none() => same.failed = Some(why),
                    Err(_) => {}
                }
            }
            Reply::Queues(run, queues) => self.others_read(run, queues),
            Reply::Picture(key, image) => self.others_picture(key, image),
            Reply::Answers(results) => {
                let refused = results.iter().find_map(|(_, r)| r.as_ref().err().cloned());
                let taken: Vec<Kind> = results.iter().filter(|(_, r)| r.is_ok()).map(|(kind, _)| *kind).collect();
                if let Some(same) = self.peers_same() {
                    same.sending = false;
                    let answered: Vec<(Kind, String)> =
                        same.answered().iter().map(|(q, _)| (q.kind, q.id.clone())).collect();
                    let done = |q: &Question| taken.contains(&q.kind) && answered.contains(&(q.kind, q.id.clone()));
                    if let Some(items) = same.items.as_mut() {
                        items.retain(|q| !done(q));
                    }
                }
                let again = refused.is_some();
                if let Some(why) = refused {
                    let why = self.peers_why(why);
                    self.toast(Toast::error(why, Instant::now()));
                }
                let answered = self.peers_same().is_some_and(|same| same.items.as_ref().is_some_and(Vec::is_empty));
                if let Some(page) = self.peers_page().filter(|_| answered) {
                    (page.same, page.top) = (None, 0);
                }
                // An item that changed since it was read is refused, and is another question now.
                if again && self.peers_same().is_some() {
                    self.peers_read_same();
                }
                self.peers_settle();
            }
        }
    }
}

fn paired_with(name: &str, language: Language) -> String {
    match language {
        Language::English => format!("Paired with {name}"),
        Language::French => format!("Associée à {name}"),
        Language::Hungarian => format!("Párosítva: {name}"),
        Language::Russian => format!("Связан с {name}"),
        Language::Chinese => format!("已与 {name} 配对"),
        Language::Japanese => format!("{name} とペアリングしました"),
    }
}

#[cfg(test)]
mod tests {
    use super::super::tests::app;
    use super::*;
    use std::path::Path;

    fn load(name: &str) -> App {
        let mut app = app();
        let (state, view) = crate::fixture::load(Path::new(&format!("tests/fixtures/{name}.json"))).unwrap();
        (app.state, app.view) = (state, view);
        app.draw(Instant::now());
        app
    }

    fn fixture(name: &str) -> Value {
        serde_json::from_str(&std::fs::read_to_string(format!("tests/fixtures/{name}.json")).unwrap()).unwrap()
    }

    fn at(app: &App, action: &Action) -> Option<(f32, f32)> {
        app.hits.iter().rev().find(|(_, a)| a == action).map(|(r, _)| (r.center_x(), r.center_y()))
    }

    fn tap(app: &mut App, action: impl Into<Action>) {
        let action = action.into();
        let (x, y) = at(app, &action).unwrap_or_else(|| panic!("no {action:?}"));
        app.gesture(Gesture::Press(x, y));
        app.gesture(Gesture::Tap(x, y));
        app.draw(Instant::now());
    }

    fn state(app: &mut App, v: Value) {
        app.peers_state(Some(v));
        app.draw(Instant::now());
    }

    fn refused(why: &str) -> Result<Value, String> {
        Err(why.into())
    }

    fn done(app: &mut App, call: Call, result: Result<Value, String>) {
        app.peers_reply(Reply::Done(call, result));
        app.draw(Instant::now());
    }

    fn toast(app: &App) -> Option<&str> {
        app.view.toast.as_ref().map(|t| t.text.as_str())
    }

    fn accept() -> Act {
        Act::Accept("482913".into())
    }

    #[test]
    fn a_request_is_accepted_on_the_asked_printer_and_says_when_it_is_done() {
        let mut app = load("pair-asked");
        tap(&mut app, accept());
        assert!(app.state.peers_sending);
        assert_eq!(at(&app, &accept().into()), None, "not twice");
        done(&mut app, Call::Answer, Ok(json!({})));
        let mut v = fixture("pair-asked")["peers"].clone();
        v["printers"] = json!([v["pairing"]["printer"].take()]);
        v["pairing"] = Value::Null;
        state(&mut app, v);
        assert_eq!(shown(&app.state, &app.view), None);
        assert_eq!(toast(&app), Some("Paired with Plus 5"));

        let app = load("pair-asking");
        assert!(at(&app, &Act::Cancel.into()).is_some());
        assert!(
            !app.hits.iter().any(|(_, a)| matches!(a, Action::Peers(Act::Accept(_)))),
            "only the asked one accepts"
        );
    }

    #[test]
    fn a_request_that_ends_elsewhere_closes_by_itself() {
        let late = "Nobody answered on Plus 5 in time.";
        for (end, page, said) in
            [(Some("timeout"), false, Some(late)), (Some("declined"), true, None), (None, false, None)]
        {
            let mut app = load("pair-asked");
            if page {
                app.act(Act::Open.into());
            }
            let ended = end.map(|reason| {
                let mut v = fixture("pair-asked")["peers"].clone();
                v["pairing"] = Value::Null;
                v["ended"] = json!({"reason": reason, "printer": "Plus 5"});
                v
            });
            // Without a state the service itself went away.
            app.peers_state(ended);
            app.draw(Instant::now());
            assert_eq!(shown(&app.state, &app.view), None);
            assert_eq!(at(&app, &Act::CloseEnded.into()).is_some(), page, "why shows on the page");
            assert_eq!(toast(&app), said);
        }
    }

    #[test]
    fn a_request_during_a_print_leaves_the_prints_buttons_free() {
        let mut app = load("pair-asked-printing");
        for (r, a) in &app.hits {
            if matches!(a, Action::Pause | Action::Cancel | Action::Tune | Action::Stop) {
                assert!(r.y >= shown(&app.state, &app.view).unwrap().area().bottom() || *a == Action::Stop);
            }
        }
        let strip = shown(&app.state, &app.view).unwrap().area();
        let temps: Vec<_> = app.hits.iter().filter(|(_, a)| *a == Action::Temps).map(|(r, _)| *r).collect();
        assert!(!temps.is_empty() && temps.iter().all(|r| r.x > strip.right()), "nor are the temperatures covered");
        tap(&mut app, Action::Cancel);
        assert_eq!(shown(&app.state, &app.view), None, "it waits for the question about the print");
        tap(&mut app, Action::Dismiss);
        assert_eq!(shown(&app.state, &app.view), Some(screens::peers::Shown::Strip), "and is back after it");
        tap(&mut app, Act::Aside);
        assert_eq!(shown(&app.state, &app.view), None);
        app.act(Act::Open.into());
        app.draw(Instant::now());
        assert_eq!(
            (app.view.tab, at(&app, &accept().into()).is_some()),
            (Tab::Settings, true),
            "the page still has it"
        );
        app.act(Action::Tab(Tab::Home));
        // Another request isn't the one put aside.
        let mut v = fixture("pair-asked-printing")["peers"].clone();
        v["pairing"]["digits"] = json!("111222");
        state(&mut app, v);
        assert_eq!(shown(&app.state, &app.view), Some(screens::peers::Shown::Strip));
    }

    #[test]
    fn a_request_waits_for_a_runout_and_never_wakes_the_screen() {
        let mut app = load("pair-asked-runout");
        assert_eq!(shown(&app.state, &app.view), None);
        let request = app.state.peers.take();
        app.view.standby = true;
        app.draw(Instant::now());
        app.dirty = false;
        state(&mut app, fixture("pair-asked")["peers"].clone());
        assert!(
            app.view.standby && app.state.peers.as_ref().map(|p| &p.pairing) == request.as_ref().map(|p| &p.pairing)
        );
        assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::Peers(_))));
    }

    #[test]
    fn the_question_names_what_is_shared_and_the_switches_are_in_settings_from_the_start() {
        let switches = |app: &App| app.hits.iter().filter(|(_, a)| matches!(a, Action::Peers(Act::Switch(..)))).count();
        let line = |name: &str| {
            let app = load(name);
            assert_eq!(switches(&app), 0, "{name}");
            let peers = app.state.peers.as_ref().unwrap();
            assert!(peers.share.iter().all(|(_, on)| *on), "{name} has every kind on here");
            screens::peers::sharing(peers.pairing.as_ref().unwrap(), Language::English)
        };
        let place = "Change this in Settings → Network → Paired printers.";
        let all = "filaments, spools, temperature presets, notification services, alerts, and update downloads";
        assert_eq!(line("pair-asked"), Some(format!("They'll share {all}. {place}")));
        // Presets and downloads are off on the other printer, then everything is.
        let some = "filaments, spools, notification services, and alerts";
        assert_eq!(line("pair-asked-some"), Some(format!("They'll share {some}. {place}")));
        assert_eq!(line("pair-asked-none-shared"), None);
        assert_eq!(line("pair-asked-exchanging"), None, "not known before the digits");
        // A printer that was only found is enough to set them, and none at all isn't.
        assert_eq!(switches(&load("paired-found-sharing")), 6);
        let mut app = load("paired-found-sharing");
        let mut v = fixture("paired-found-sharing")["peers"].clone();
        v["found"] = json!([]);
        state(&mut app, v);
        assert_eq!(switches(&app), 0);
        assert!(at(&app, &Act::Add.into()).is_some());
    }

    #[test]
    fn a_finger_already_down_when_a_request_comes_doesnt_accept_it() {
        let mut app = load("pair-asked");
        let (x, y) = at(&app, &accept().into()).unwrap();
        let request = fixture("pair-asked")["peers"].clone();
        let mut none = request.clone();
        none["pairing"] = Value::Null;
        state(&mut app, none);
        app.gesture(Gesture::Press(x, y));
        state(&mut app, request.clone());
        app.gesture(Gesture::Tap(x, y));
        assert!(!app.state.peers_sending);
        // Nor does one that went down before another request replaced it.
        app.gesture(Gesture::Press(x, y));
        let mut other = request;
        other["pairing"]["digits"] = json!("999999");
        state(&mut app, other);
        app.gesture(Gesture::Tap(x, y));
        assert!(!app.state.peers_sending && app.peers.sent.is_none());
    }

    #[test]
    fn accept_carries_the_digits_that_were_shown_and_a_refusal_shows_the_new_ones() {
        let mut app = load("pair-asked");
        // Another printer's request arrives after the last frame, before the tap.
        let mut other = fixture("pair-asked")["peers"].clone();
        other["pairing"]["printer"]["name"] = json!("Q2");
        other["pairing"]["digits"] = json!("999999");
        app.peers_state(Some(other));
        tap(&mut app, accept());
        assert_eq!(app.peers.sent, Some(("v1/pair/accept".into(), json!({"digits": "482913"}))));
        let why = "Q2 is asking to pair now. Compare the digits again.";
        done(&mut app, Call::Answer, refused(why));
        assert_eq!(toast(&app), Some(why));
        assert_eq!(shown(&app.state, &app.view), Some(screens::peers::Shown::Card));
        tap(&mut app, Act::Accept("999999".into()));
        assert_eq!(app.peers.sent.unwrap().1, json!({"digits": "999999"}));
    }

    #[test]
    fn a_request_cant_be_accepted_before_its_digits_are_there() {
        let mut app = load("pair-asked");
        let mut v = fixture("pair-asked")["peers"].clone();
        v["pairing"].as_object_mut().unwrap().remove("digits");
        state(&mut app, v);
        assert!(at(&app, &Act::Decline.into()).is_some());
        assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::Peers(Act::Accept(_)))));
        app.act(Act::Accept(String::new()).into());
        assert_eq!(app.peers.sent, None);
    }

    #[test]
    fn the_offer_shows_only_on_home_between_prints_and_goes_with_not_now() {
        let id = "5c1f7a52-0a51-4a47-9a3e-111111111111".to_string();
        let mut app = load("pair-offer");
        app.act(Action::Tab(Tab::Files));
        assert_eq!(shown(&app.state, &app.view), None);
        app.act(Action::Tab(Tab::Home));
        app.draw(Instant::now());
        tap(&mut app, Act::NotNow(id.clone()));
        assert_eq!(shown(&app.state, &app.view), None);
        done(&mut app, Call::Dismiss, refused(""));
        assert_eq!((shown(&app.state, &app.view), toast(&app)), (None, None));

        let mut app = load("pair-offer");
        app.state.printer.merge(&json!({"print_stats": {"state": "printing"}}));
        assert_eq!(shown(&app.state, &app.view), None);

        let mut app = load("pair-offer");
        tap(&mut app, Act::Pair(id));
        assert!(app.state.peers_sending && app.view.settings.peers.is_some());
        done(&mut app, Call::Pair, refused("Plus 5 is being paired with another printer."));
        assert_eq!(toast(&app), Some("Plus 5 is being paired with another printer."));
        assert!(!app.state.peers_sending);
    }

    #[test]
    fn an_address_is_typed_with_the_keys_shown_first_and_a_refusal_stays_with_it() {
        let mut app = load("paired-none");
        tap(&mut app, Act::Add);
        for c in "10.0.0.7".chars() {
            tap(&mut app, Action::Settings(SettingsAct::Key(keyboard::Key::Char(c))));
        }
        tap(&mut app, Action::Settings(SettingsAct::Done));
        assert!(app.state.peers_sending);
        done(&mut app, Call::Address, refused(""));
        let edit = app.view.settings.edit.as_ref().unwrap();
        assert_eq!(
            (edit.keys.text.as_str(), edit.message.as_str()),
            ("10.0.0.7", "The pairing service isn't available.")
        );
        tap(&mut app, Action::Settings(SettingsAct::Done));
        done(&mut app, Call::Address, Ok(json!({})));
        assert!(app.view.settings.edit.is_none() && app.view.settings.peers.is_some());
        tap(&mut app, Action::Settings(SettingsAct::Back));
        assert!(app.view.settings.peers.is_none() && app.view.settings.pane == Pane::Network);
    }

    #[test]
    fn a_switch_shows_at_once_and_goes_back_when_refused() {
        let on = |app: &App| app.state.peers.as_ref().unwrap().share.contains(&(Kind::Spools, true));
        let mut app = load("paired-sharing");
        let v = fixture("paired-sharing")["peers"].clone();
        tap(&mut app, Act::Switch(Kind::Spools, false));
        let mut meanwhile = v.clone();
        meanwhile["printers"][0]["progress"] = json!(0.9);
        state(&mut app, meanwhile);
        assert!(!on(&app), "a state from before the change doesn't undo it");
        done(&mut app, Call::Switch(Kind::Spools, false), refused("The disk is full."));
        assert!(on(&app));
        assert_eq!(toast(&app), Some("The disk is full."));
        // A printer whose spools are kept elsewhere has no such switch.
        let mut v = v;
        v["share"].as_object_mut().unwrap().remove("spools");
        state(&mut app, v);
        assert!(!app.hits.iter().any(|(_, a)| matches!(a, Action::Peers(Act::Switch(Kind::Spools, _)))));
    }

    #[test]
    fn unpairing_asks_first_and_the_question_goes_with_the_printer() {
        let id = "5c1f7a52-0a51-4a47-9a3e-111111111111".to_string();
        let mut app = load("paired");
        tap(&mut app, Act::Unpair(id.clone()));
        tap(&mut app, Act::UnpairAnswer(false));
        assert!(!app.state.peers_sending);
        tap(&mut app, Act::Unpair(id));
        let mut v = fixture("paired")["peers"].clone();
        v["printers"].as_array_mut().unwrap().remove(0);
        state(&mut app, v.clone());
        assert_eq!(at(&app, &Act::UnpairAnswer(true).into()), None, "unpaired elsewhere meanwhile");
        tap(&mut app, Act::Unpair(v["id"].as_str().unwrap().into()));
        tap(&mut app, Act::UnpairAnswer(true));
        assert!(app.state.peers_sending);
        // On Sharing when the last printer goes, only the printers are left to show.
        tap(&mut app, Act::Group(screens::peers::Group::Sharing));
        v["printers"] = json!([]);
        v["questions"] = json!({});
        state(&mut app, v);
        assert!(at(&app, &Act::Add.into()).is_some());
    }

    #[test]
    fn identical_items_join_together_and_the_others_when_chosen() {
        let mut app = load("paired-same");
        let answered = |app: &App| app.view.settings.peers.as_ref().unwrap().same.as_ref().unwrap().answered().len();
        let item = |id: &str| Act::Item(Some((Kind::Filaments, id.into())));
        assert_eq!(answered(&app), 5, "the identical ones");
        tap(&mut app, item("shipped:QFA02"));
        assert_eq!(at(&app, &Act::Choose(Choice::Keep).into()), None, "two edits of one can't both stay");
        tap(&mut app, Act::Choose(Choice::Theirs));
        tap(&mut app, item("f1"));
        tap(&mut app, Act::Choose(Choice::Keep));
        let edit = app.view.settings.edit.as_mut().unwrap();
        assert_eq!(edit.keys.text, "Shop PETG Plus 5");
        edit.keys.text = "shop petg".into();
        tap(&mut app, Action::Settings(SettingsAct::Done));
        let edit = app.view.settings.edit.as_mut().expect("the same name is no other name");
        assert_eq!(edit.message, "Another name is needed.");
        edit.keys.text = " Garage PETG ".into();
        tap(&mut app, Action::Settings(SettingsAct::Done));
        assert_eq!(answered(&app), 7);
        tap(&mut app, Act::Answers);
        app.peers_reply(Reply::Answers(vec![(Kind::Filaments, Ok(json!({})))]));
        // The preset wasn't answered, so it's what is left, and the list closes once that's answered elsewhere.
        let same = app.view.settings.peers.as_ref().unwrap().same.as_ref().unwrap();
        assert_eq!(same.items.iter().flatten().map(|q| q.kind).collect::<Vec<_>>(), [Kind::Presets]);
        let mut v = fixture("paired-same")["peers"].clone();
        v["questions"] = json!({});
        state(&mut app, v);
        assert!(app.view.settings.peers.as_ref().is_some_and(|page| page.same.is_none()));
    }

    #[test]
    fn items_that_cant_be_read_or_saved_say_why() {
        let mut app = load("paired-sharing");
        tap(&mut app, Act::Same);
        let run = app.peers.run;
        app.peers_reply(Reply::Questions(run - 1, Ok(vec![])));
        app.peers_reply(Reply::Questions(run, Err("The filament library can't be read.".into())));
        app.draw(Instant::now());
        tap(&mut app, Act::Retry);
        let mut app = load("paired-same");
        tap(&mut app, Act::Answers);
        app.peers_reply(Reply::Answers(vec![(Kind::Filaments, refused("The disk is full."))]));
        assert_eq!(toast(&app), Some("The disk is full."));
        let same = app.view.settings.peers.as_ref().unwrap().same.as_ref().unwrap();
        assert_eq!((same.sending, same.items.as_ref().unwrap().len()), (false, 8), "nothing is lost");
        // One had changed: the items are read again and the old one's answer goes with it.
        let run = app.peers.run;
        let item = json!({"name": "Shop PETG", "entry": {}});
        let v = json!({"questions": [{"id": "f1@2", "mine": item, "theirs": item, "same": true, "join": false}]});
        app.peers_reply(Reply::Questions(run, Ok(vec![(Kind::Filaments, v)])));
        app.draw(Instant::now());
        let same = app.view.settings.peers.as_ref().unwrap().same.as_ref().unwrap();
        assert_eq!(same.answered(), [], "one that can only stay apart waits for its name");
        tap(&mut app, Act::Item(Some((Kind::Filaments, "f1@2".into()))));
        assert_eq!(at(&app, &Act::Choose(Choice::Mine).into()), None);
        assert!(at(&app, &Act::Choose(Choice::Keep).into()).is_some());
    }

    #[test]
    fn a_shared_spool_shows_its_printer_as_it_is_called_now() {
        let mut app = load("spool-shared-box");
        let numbers = |app: &App| -> Vec<String> {
            [17, 12].iter().map(|id| app.state.spool_number(&app.state.slot_spools[id])).collect()
        };
        assert_eq!(numbers(&app), ["Plus 5 #4", "Workshop Smart 5 upstairs #1203"]);
        app.peers_state(None);
        assert_eq!(numbers(&app)[0], "Plus 5 before #4");
        for spool in app.state.slot_spools.values_mut() {
            spool.started_on.as_mut().unwrap().name.clear();
        }
        assert_eq!(numbers(&app), ["#17", "#12"]);
    }

    #[test]
    fn every_button_is_large_enough_to_touch() {
        for entry in std::fs::read_dir("tests/fixtures").unwrap() {
            let name = entry.unwrap().file_name().into_string().unwrap();
            let Some(name) = name.strip_suffix(".json").filter(|n| n.starts_with("pair")) else { continue };
            let app = load(name);
            // The tabs are as tall as every page's in the top bar.
            let own = |a: &Action| matches!(a, Action::Peers(act) if !matches!(act, Act::Group(_)));
            for (r, a) in app.hits.iter().filter(|(_, a)| own(a)) {
                assert!(r.w >= 44.0 && r.h >= 44.0, "{name}: {a:?} is {r:?}");
            }
        }
    }
}
