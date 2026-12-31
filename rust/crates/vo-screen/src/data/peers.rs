//! Paired printers, as the pairing service on the printer has them (`vo-services peers` on 127.0.0.1:7140): the
//! printers paired and found, the pairing under way, what's shared, and the items that look the same on two printers.
//! The service sends its whole state over a WebSocket at each change ([`follow`]), so nothing here asks for it again.
//! Fields and kinds this release doesn't know are left out, and missing ones have defaults, since the service can be of
//! another release for a moment during an update.

use super::i18n::{text, Language};
use super::queue_text;
use serde_json::{json, Value};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Duration;

pub const ADDRESS: &str = "127.0.0.1:7140";
/// How long after the service's connection ended, or couldn't be made, it's tried again.
const RETRY: Duration = Duration::from_secs(5);
/// The service's state is far smaller, even with 16 printers.
const MAX_MESSAGE: u64 = 1024 * 1024;

/// What printers share.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Filaments,
    Spools,
    Presets,
    Notifications,
    Alerts,
    Downloads,
    Queue,
}

impl Kind {
    pub const ALL: [Kind; 7] =
        [Kind::Filaments, Kind::Spools, Kind::Presets, Kind::Notifications, Kind::Alerts, Kind::Downloads, Kind::Queue];

    pub fn id(self) -> &'static str {
        match self {
            Kind::Filaments => "filaments",
            Kind::Spools => "spools",
            Kind::Presets => "presets",
            Kind::Notifications => "notifications",
            Kind::Alerts => "alerts",
            Kind::Downloads => "downloads",
            Kind::Queue => "queue",
        }
    }

    pub fn from_id(id: &str) -> Option<Kind> {
        Kind::ALL.into_iter().find(|k| k.id() == id)
    }

    /// Its switch's name.
    pub fn label(self) -> &'static str {
        match self {
            Kind::Filaments => "Filaments",
            Kind::Spools => "Spools",
            Kind::Presets => "Temperature presets",
            Kind::Notifications => "Notification services",
            Kind::Alerts => "Alerts",
            Kind::Downloads => "Update downloads",
            Kind::Queue => "Print queue",
        }
    }

    /// One item of it, for the list of items that look the same.
    pub fn one(self) -> &'static str {
        match self {
            Kind::Filaments => "Filament",
            Kind::Presets => "Temperature preset",
            Kind::Notifications => "Notification service",
            other => other.label(),
        }
    }
}

/// A printer: its group identity, and what to call it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Printer {
    pub id: String,
    pub name: String,
    pub model: String,
    pub address: String,
}

/// A model's name from the installer's ID for it, or what was sent for one this release doesn't know.
fn model_name(id: &str) -> &str {
    match id {
        "max4" => "Max 4",
        "plus5" => "Plus 5",
        "smart5" => "Smart 5",
        "q2" => "Q2",
        "q2c" => "Q2C",
        other => other,
    }
}

impl Printer {
    fn parse(v: &Value) -> Printer {
        let field = |key: &str| shown(&v[key]);
        let (model, address) = (model_name(&field("model")).to_string(), field("address"));
        let name = [field("name"), model.clone(), address.clone()].into_iter().find(|n| !n.is_empty());
        Printer { id: field("id"), name: name.unwrap_or_default(), model, address }
    }

    /// Its model, unless it's called that, and its address.
    pub fn details(&self) -> String {
        let model = Some(&self.model).filter(|m| **m != self.name);
        let parts = model.into_iter().chain([&self.address]).filter(|p| !p.is_empty());
        parts.map(String::as_str).collect::<Vec<_>>().join(" · ")
    }
}

/// A printer of the group.
#[derive(Clone, Debug, PartialEq)]
pub struct Paired {
    pub printer: Printer,
    pub online: bool,
    pub state: String,
    pub progress: Option<f64>,
    /// The kinds not shared with it until a printer is updated, and that printer's ID.
    pub update: Option<(Vec<Kind>, String)>,
    /// The prints queued there that this printer could take. None for another model, or one that doesn't share them.
    pub queue: Option<Waiting>,
}

/// How many prints a queue holds, and a text that changes with them.
#[derive(Clone, Debug, PartialEq)]
pub struct Waiting {
    pub count: u64,
    pub rev: String,
}

impl Paired {
    /// What it's doing.
    pub fn status(&self, language: Language) -> String {
        let space = if language == Language::French { " " } else { "" };
        let percent = self.progress.map(|p| format!(" {:.0}{space}%", (p * 100.0).floor())).unwrap_or_default();
        match self.state.as_str() {
            _ if !self.online => text(language, "Not answering").into(),
            "printing" => format!("{}{percent}", text(language, "Printing")),
            "paused" => format!("{}{percent}", text(language, "Paused")),
            "klipper" => text(language, "Klipper stopped").into(),
            "idle" => text(language, "Ready").into(),
            _ => String::new(),
        }
    }
}

/// A printer found on the network that isn't paired. `offer` until one of its UIs, or this printer's, offered it.
#[derive(Clone, Debug, PartialEq)]
pub struct Found {
    pub printer: Printer,
    pub offer: bool,
}

/// The pairing under way, asked for on this printer or by the other one.
#[derive(Clone, Debug, PartialEq)]
pub struct Pairing {
    pub asked: bool,
    pub printer: Printer,
    /// The printers already paired with it.
    pub group: Vec<String>,
    /// Empty until the printers have exchanged their keys.
    pub digits: String,
    /// What both have switched on, known with the digits.
    pub share: Vec<Kind>,
}

impl Pairing {
    /// The digits as both printers show them, "123 456".
    pub fn shown_digits(&self) -> String {
        match (self.digits.get(..3), self.digits.get(3..)) {
            (Some(a), Some(b)) if !b.is_empty() => format!("{a} {b}"),
            _ => self.digits.clone(),
        }
    }
}

/// Why the last pairing ended without the printers being paired, or that this one was unpaired.
#[derive(Clone, Debug, PartialEq)]
pub struct Ended {
    pub reason: String,
    pub printer: String,
}

impl Ended {
    pub fn message(&self, language: Language) -> String {
        let name = &self.printer;
        let fixed = |source| text(language, source).to_string();
        match self.reason.as_str() {
            "declined" => match language {
                Language::English => format!("{name} declined."),
                Language::French => format!("{name} a refusé."),
                Language::Hungarian => format!("A másik nyomtatón elutasították: {name}."),
                Language::Russian => format!("На {name} запрос отклонили."),
                Language::Chinese => format!("{name} 已拒绝。"),
                Language::Japanese => format!("{name} で拒否されました。"),
            },
            "timeout" => match language {
                Language::English => format!("Nobody answered on {name} in time."),
                Language::French => format!("Personne n’a répondu à temps sur {name}."),
                Language::Hungarian => format!("Senki sem válaszolt időben itt: {name}."),
                Language::Russian => format!("На {name} никто не ответил вовремя."),
                Language::Chinese => format!("{name} 上无人及时响应。"),
                Language::Japanese => format!("{name} で時間内に応答がありませんでした。"),
            },
            "unreachable" => match language {
                Language::English => format!("{name} stopped answering."),
                Language::French => format!("{name} ne répond plus."),
                Language::Hungarian => format!("{name} nem válaszol tovább."),
                Language::Russian => format!("{name} перестал отвечать."),
                Language::Chinese => format!("{name} 停止响应。"),
                Language::Japanese => format!("{name} が応答しなくなりました。"),
            },
            "restarted" => fixed("One of the printers restarted before pairing was done."),
            "changed" => fixed("Something on the network changed what the printers sent, so they weren't paired."),
            "unpaired" => fixed("This printer was unpaired."),
            _ => match language {
                Language::English => format!("Pairing with {name} didn't finish."),
                Language::French => format!("L’association avec {name} n’a pas abouti."),
                Language::Hungarian => format!("A párosítás nem fejeződött be: {name}."),
                Language::Russian => format!("Связывание с {name} не завершено."),
                Language::Chinese => format!("与 {name} 的配对未完成。"),
                Language::Japanese => format!("{name} とのペアリングは完了しませんでした。"),
            },
        }
    }
}

/// How far a print taken from another printer's queue is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Stage {
    Asking,
    Copying,
    Starting,
    Failed,
}

/// Another printer's queued print on its way here, until it has started, or why it didn't.
#[derive(Clone, Debug, PartialEq)]
pub struct Take {
    /// The name of the printer it comes from.
    pub name: String,
    pub file: String,
    pub stage: Stage,
    /// Whole percents of the file, while it's copied.
    pub percent: u32,
    pub reason: String,
    /// Klipper's own words, when it refused the start.
    pub message: String,
}

impl Take {
    fn parse(v: &Value) -> Option<Take> {
        let text = |key: &str| v[key].as_str().unwrap_or("").to_string();
        Some(Take {
            name: shown(&v["name"]),
            file: text("file"),
            stage: match v["stage"].as_str()? {
                "asking" => Stage::Asking,
                "copying" => Stage::Copying,
                "starting" => Stage::Starting,
                "failed" => Stage::Failed,
                _ => return None,
            },
            percent: (v["progress"].as_f64().unwrap_or(0.0).clamp(0.0, 1.0) * 100.0) as u32,
            reason: text("reason"),
            message: text("message"),
        })
    }

    /// What it's doing, or for one that failed that it wasn't printed.
    pub fn title(&self, language: Language) -> String {
        let name = [("name", self.name.as_str())];
        match self.stage {
            Stage::Asking => queue_text::text(language, "other.asking", &name),
            Stage::Copying => queue_text::text(language, "other.copying", &name),
            Stage::Starting => queue_text::text(language, "other.starting", &[]),
            Stage::Failed => {
                let file = super::format::display_name(&self.file);
                queue_text::text(language, "other.failed", &[("file", &file)])
            }
        }
    }

    /// Why it failed.
    pub fn why(&self, language: Language) -> String {
        let known = ["taken", "taken_back", "away", "changed", "full", "busy", "stopped"];
        let reason = if known.contains(&self.reason.as_str()) { self.reason.as_str() } else { "refused" };
        if reason == "refused" && !self.message.is_empty() {
            return self.message.clone();
        }
        queue_text::text(language, &format!("other.reason.{reason}"), &[("name", &self.name)])
    }

    /// The print isn't in the other printer's queue as it was offered, so its options have no use any more.
    pub fn gone(&self) -> bool {
        self.stage == Stage::Failed && ["taken", "taken_back", "changed"].contains(&self.reason.as_str())
    }
}

/// An item that can't be shared.
#[derive(Clone, Debug, PartialEq)]
pub struct NotShared {
    pub kind: Option<Kind>,
    pub name: String,
    pub reason: String,
}

impl NotShared {
    pub fn why(&self, language: Language) -> &str {
        match self.reason.as_str() {
            "full" => text(language, "A printer holds at most 10 notification services."),
            other => other,
        }
    }
}

/// The service's state.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Peers {
    pub id: String,
    /// This printer's name, as the others show it.
    pub name: String,
    /// The switches this printer has, in their order.
    pub share: Vec<(Kind, bool)>,
    pub printers: Vec<Paired>,
    pub found: Vec<Found>,
    pub pairing: Option<Pairing>,
    pub ended: Option<Ended>,
    /// The kinds with items that look the same, and how many.
    pub questions: Vec<(Kind, u64)>,
    pub not_shared: Vec<NotShared>,
    /// The print being taken from another printer's queue.
    pub take: Option<Take>,
}

impl Peers {
    pub fn parse(v: &Value) -> Peers {
        let list = |key: &str| v[key].as_array().map(Vec::as_slice).unwrap_or_default();
        let has_id = |v: &&Value| v["id"].as_str().is_some_and(safe_id);
        let own = Printer::parse(v);
        let update = |v: &Value| {
            let kinds = v["kinds"].as_array()?.iter().filter_map(|k| Kind::from_id(k.as_str()?)).collect::<Vec<_>>();
            (!kinds.is_empty()).then(|| (kinds, v["printer"].as_str().unwrap_or("").to_string()))
        };
        Peers {
            id: own.id,
            name: own.name,
            share: Kind::ALL.into_iter().filter_map(|k| Some((k, v["share"][k.id()].as_bool()?))).collect(),
            printers: list("printers")
                .iter()
                .filter(has_id)
                .map(|p| Paired {
                    printer: Printer::parse(p),
                    online: p["online"].as_bool().unwrap_or(false),
                    state: p["state"].as_str().unwrap_or("").to_string(),
                    progress: p["progress"].as_f64().filter(|n| (0.0..=1.0).contains(n)),
                    update: update(&p["update_needed"]),
                    queue: p["queue"]["count"]
                        .as_u64()
                        .map(|count| Waiting { count, rev: p["queue"]["rev"].as_str().unwrap_or("").to_string() }),
                })
                .collect(),
            found: list("found")
                .iter()
                .filter(has_id)
                .map(|p| Found { printer: Printer::parse(p), offer: p["offer"] == true })
                .collect(),
            pairing: match v["pairing"]["side"].as_str() {
                Some(side @ ("asking" | "asked")) => Some(Pairing {
                    asked: side == "asked",
                    printer: Printer::parse(&v["pairing"]["printer"]),
                    group: names(&v["pairing"]["group"]),
                    digits: v["pairing"]["digits"].as_str().unwrap_or("").to_string(),
                    share: names(&v["pairing"]["share"]).iter().filter_map(|id| Kind::from_id(id)).collect(),
                }),
                _ => None,
            },
            ended: v["ended"]["reason"]
                .as_str()
                .map(|reason| Ended { reason: reason.to_string(), printer: shown(&v["ended"]["printer"]) }),
            questions: Kind::ALL
                .into_iter()
                .filter_map(|k| Some((k, v["questions"][k.id()].as_u64().filter(|n| *n > 0)?)))
                .collect(),
            not_shared: list("not_shared")
                .iter()
                .filter_map(|n| {
                    Some(NotShared {
                        kind: n["kind"].as_str().and_then(Kind::from_id),
                        name: n["name"].as_str()?.to_string(),
                        reason: n["reason"].as_str().unwrap_or("").to_string(),
                    })
                })
                .collect(),
            take: Take::parse(&v["take"]),
        }
    }

    /// What a printer of the group is called now.
    pub fn name_of(&self, id: &str) -> Option<&str> {
        self.printers.iter().find(|p| p.printer.id == id).map(|p| p.printer.name.as_str())
    }

    /// What isn't shared until the printer with this ID, of the group or this one, is updated.
    pub fn update_needed(&self, id: &str, language: Language) -> Option<String> {
        let waits = |k: &Kind| {
            self.printers.iter().any(|p| p.update.as_ref().is_some_and(|(kinds, who)| who == id && kinds.contains(k)))
        };
        let what: Vec<String> =
            Kind::ALL.iter().filter(|k| waits(k)).map(|k| text(language, k.label()).to_lowercase()).collect();
        if what.is_empty() {
            return None;
        }
        let what = what.join(if matches!(language, Language::Chinese | Language::Japanese) { "、" } else { ", " });
        Some(match language {
            Language::English => format!("Needs an update to share {what}."),
            Language::French => format!("Mise à jour nécessaire pour partager : {what}."),
            Language::Hungarian => format!("Frissítés kell ezek megosztásához: {what}."),
            Language::Russian => format!("Нужно обновление, чтобы сделать общими: {what}."),
            Language::Chinese => format!("需要更新才能共享：{what}。"),
            Language::Japanese => format!("共有するにはアップデートが必要です：{what}。"),
        })
    }

    /// Every printer that is paired with every other once `pairing` is accepted, this one first.
    pub fn whole_group(&self, pairing: &Pairing) -> Vec<String> {
        let own = [self.name.clone()].into_iter().chain(self.printers.iter().map(|p| p.printer.name.clone()));
        let mut all: Vec<String> = Vec::new();
        for name in own.chain([pairing.printer.name.clone()]).chain(pairing.group.iter().cloned()) {
            if !all.contains(&name) {
                all.push(name);
            }
        }
        all
    }

    /// The printer to offer pairing with.
    pub fn offered(&self) -> Option<&Printer> {
        self.found.iter().find(|f| f.offer).filter(|_| self.pairing.is_none()).map(|f| &f.printer)
    }

    pub fn set(&mut self, kind: Kind, on: bool) {
        if let Some(switch) = self.share.iter_mut().find(|(k, _)| *k == kind) {
            switch.1 = on;
        }
    }
}

/// An ID goes into the service's addresses, and a printer that isn't paired chose its own.
pub fn safe_id(id: &str) -> bool {
    !id.is_empty() && id.chars().all(|c: char| c.is_ascii_alphanumeric() || c == '-')
}

/// A text of another printer's, on one line.
fn shown(v: &Value) -> String {
    v.as_str().unwrap_or("").trim().chars().filter(|c| !c.is_control()).collect()
}

fn names(v: &Value) -> Vec<String> {
    v.as_array().into_iter().flatten().map(shown).filter(|name| !name.is_empty()).collect()
}

// ---- items that look the same --------------------------------------------------------------------------------------

/// Two items that look the same, this printer's and another's.
#[derive(Clone, Debug, PartialEq)]
pub struct Question {
    pub kind: Kind,
    pub id: String,
    pub name: String,
    mine: Value,
    theirs: Value,
    /// Their values are the same too.
    pub same: bool,
    /// They can be one. Two that can't only stay apart.
    pub join: bool,
    /// The other printer's name.
    pub printer: String,
}

/// What the operator says about one.
#[derive(Clone, Debug, PartialEq)]
pub enum Answer {
    /// They're one, with this printer's values.
    Mine,
    /// They're one, with the other printer's values.
    Theirs,
    /// Two items. The other printer's gets this name, where one list can't have the name twice.
    Keep(Option<String>),
}

impl Question {
    pub fn list(kind: Kind, v: &Value, peers: &Peers) -> Vec<Question> {
        let rows = v["questions"].as_array().into_iter().flatten();
        let rows = rows.filter_map(|q| {
            let name = q["mine"]["name"].as_str().or_else(|| q["theirs"]["name"].as_str())?;
            let printer = q["printer"].as_str().and_then(|id| peers.name_of(id)).unwrap_or("");
            Some(Question {
                kind,
                id: q["id"].as_str()?.to_string(),
                name: name.to_string(),
                mine: q["mine"].clone(),
                theirs: q["theirs"].clone(),
                same: q["same"] == true,
                join: q["join"] != false,
                printer: printer.to_string(),
            })
        });
        // Those that need a choice come first.
        let mut all: Vec<Question> = rows.collect();
        all.sort_by_key(|q| q.same);
        all
    }

    /// Both can stay. Two edits of one Valve Oil filament are one or the other.
    pub fn can_keep(&self) -> bool {
        !self.join || !self.id.starts_with("shipped:")
    }

    /// Keeping both needs another name, as a filament library goes by name.
    pub fn needs_name(&self) -> bool {
        self.kind == Kind::Filaments
    }

    /// The values that differ: what each is, this printer's, and the other's. True when others differ too.
    pub fn differences(&self, language: Language) -> (Vec<(String, String, String)>, bool) {
        let label = |s: &str| text(language, s).to_string();
        let (mine, theirs) = (&self.mine, &self.theirs);
        // Each value named here, and the part of the item without them, whose difference is only said.
        let mut rows: Vec<(String, String, String)> =
            vec![(label("Name"), plain(&mine["name"]), plain(&theirs["name"]))];
        let rest = match self.kind {
            Kind::Filaments => {
                let fields = [
                    ("Brand", "filament_vendor", ""),
                    ("Material", "type", ""),
                    ("Nozzle", "nozzle_temperature", " °C"),
                    ("Chamber", "chamber_temperatures", " °C"),
                    ("Drying temperature", "filament_dev_ams_drying_temperature", " °C"),
                    ("Drying time", "filament_dev_ams_drying_time", " h"),
                ];
                let value = |v: &Value, unit: &str| match plain(v) {
                    shown if shown.is_empty() => shown,
                    shown if unit == " h" => format!("{shown} {}", hours(language)),
                    shown => shown + unit,
                };
                for (name, key, unit) in fields {
                    rows.push((label(name), value(&mine["entry"][key], unit), value(&theirs["entry"][key], unit)));
                }
                let known: Vec<&str> = fields.iter().map(|f| f.1).chain(["filament_id"]).collect();
                without(&mine["entry"], &known) != without(&theirs["entry"], &known)
            }
            Kind::Presets => {
                let heaters = |v: &Value| v["values"].as_object().cloned().unwrap_or_default();
                let (a, b) = (heaters(mine), heaters(theirs));
                let mut all: Vec<&String> = a.keys().collect();
                all.extend(b.keys().filter(|k| !a.contains_key(*k)));
                let target = |v: Option<&Value>| match v {
                    Some(v) if v["active"] == true => match v["value"].as_f64() {
                        Some(n) if v["type"] == "fan_speed" => format!("{}%", super::gcode::number(n)),
                        Some(n) => format!("{} °C", super::gcode::number(n)),
                        None => String::new(),
                    },
                    _ => String::new(),
                };
                for key in all {
                    let name = match key.as_str() {
                        "extruder" => label("Nozzle"),
                        "heater_bed" => label("Bed"),
                        other => match other.rsplit(' ').next().unwrap_or(other) {
                            "chamber" => label("Chamber"),
                            short => short.to_string(),
                        },
                    };
                    rows.push((name, target(a.get(key)), target(b.get(key))));
                }
                plain(&mine["gcode"]) != plain(&theirs["gcode"])
            }
            _ => {
                rows.push((label("Service"), plain(&mine["service"]), plain(&theirs["service"])));
                rows.push((label("Address"), plain(&mine["address"]), plain(&theirs["address"])));
                let photo = |v: &Value| label(if v["photo"] == true { "On" } else { "Off" });
                rows.push((label("Photo"), photo(mine), photo(theirs)));
                mine["events"] != theirs["events"]
            }
        };
        rows.retain(|(_, a, b)| a != b);
        (rows, rest)
    }

    pub fn answer(&self, answer: &Answer) -> Value {
        match answer {
            Answer::Mine => json!({"id": self.id, "join": "mine"}),
            Answer::Theirs => json!({"id": self.id, "join": "theirs"}),
            Answer::Keep(Some(name)) => json!({"id": self.id, "keep": true, "name": name}),
            Answer::Keep(None) => json!({"id": self.id, "keep": true}),
        }
    }
}

fn hours(language: Language) -> &'static str {
    match language {
        Language::English | Language::French => "h",
        Language::Hungarian => "ó",
        Language::Russian => "ч",
        Language::Chinese => "小时",
        Language::Japanese => "時間",
    }
}

/// A value as the operator reads it: a range's ends, or a list's one value when they're all the same.
fn plain(v: &Value) -> String {
    match v {
        Value::String(s) => s.trim().to_string(),
        Value::Number(n) => n.as_f64().map(super::gcode::number).unwrap_or_default(),
        Value::Array(a) => {
            let mut all: Vec<String> = a.iter().map(plain).collect();
            all.dedup();
            all.join("–")
        }
        _ => String::new(),
    }
}

fn without(entry: &Value, known: &[&str]) -> Value {
    let mut entry = entry.clone();
    if let Some(map) = entry.as_object_mut() {
        map.retain(|k, _| !known.contains(&k.as_str()));
    }
    entry
}

// ---- the service's WebSocket ----------------------------------------------------------------------------------------

/// Follows the service for as long as `send` takes what it gives: the state at each change, and None once the service
/// isn't there. Blocks, so it has a thread of its own, which waits without a timer while the service runs.
pub fn follow(address: &str, send: impl Fn(Option<Value>) -> bool) {
    follow_every(address, RETRY, send)
}

fn follow_every(address: &str, retry: Duration, send: impl Fn(Option<Value>) -> bool) {
    let mut up = true;
    loop {
        if let Ok(ended) = events(address, |state| {
            up = true;
            send(Some(state))
        }) {
            if ended {
                return;
            }
        }
        if std::mem::take(&mut up) && !send(None) {
            return;
        }
        std::thread::sleep(retry);
    }
}

/// One connection's states. True when `send` wanted no more, and an error or false when the connection ended.
fn events(address: &str, mut send: impl FnMut(Value) -> bool) -> io::Result<bool> {
    let bad = |what: &str| io::Error::new(io::ErrorKind::InvalidData, what.to_string());
    let address: SocketAddr = address.parse().map_err(|_| bad("address"))?;
    let mut out = TcpStream::connect_timeout(&address, RETRY)?;
    // Only the handshake has a time limit. A state can be hours after the last.
    out.set_read_timeout(Some(RETRY))?;
    out.set_write_timeout(Some(RETRY))?;
    // The key only has to be there: it proves nothing between two programs on one printer.
    out.write_all(
        b"GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
          Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dm8tc2NyZWVuLWV2ZW50cw==\r\nX-Valve-Oil: peers\r\n\r\n",
    )?;
    let mut input = BufReader::with_capacity(4096, out.try_clone()?);
    let mut line = String::new();
    (&mut input).take(4096).read_line(&mut line)?;
    if line.split_whitespace().nth(1) != Some("101") {
        return Err(bad("no WebSocket"));
    }
    while line != "\r\n" {
        line.clear();
        if (&mut input).take(4096).read_line(&mut line)? == 0 {
            return Ok(false);
        }
    }
    input.get_ref().set_read_timeout(None)?;
    let mut message = Vec::new();
    loop {
        let mut head = [0u8; 2];
        input.read_exact(&mut head)?;
        let length = match head[1] & 0x7f {
            126 => {
                let mut n = [0u8; 2];
                input.read_exact(&mut n)?;
                u64::from(u16::from_be_bytes(n))
            }
            127 => {
                let mut n = [0u8; 8];
                input.read_exact(&mut n)?;
                u64::from_be_bytes(n)
            }
            n => u64::from(n),
        };
        if head[1] & 0x80 != 0 || length > MAX_MESSAGE || message.len() as u64 + length > MAX_MESSAGE {
            return Err(bad("frame"));
        }
        let mut payload = vec![0u8; length as usize];
        input.read_exact(&mut payload)?;
        match head[0] & 0x0f {
            0x0 | 0x1 => {
                message.extend_from_slice(&payload);
                if head[0] & 0x80 == 0 {
                    continue;
                }
                let event: Value = serde_json::from_slice(&message).unwrap_or(Value::Null);
                message = Vec::new();
                // Alerts are for the UI: this screen is for the printer it's on.
                if event["type"] == "state" && event["state"].is_object() && !send(event["state"].clone()) {
                    return Ok(true);
                }
            }
            0x8 => return Ok(false),
            // A ping's answer, masked as a client's frames are, with a mask of zeros.
            0x9 if payload.len() < 126 => {
                out.write_all(&[0x8a, 0x80 | payload.len() as u8, 0, 0, 0, 0])?;
                out.write_all(&payload)?;
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::sync::mpsc;

    #[test]
    fn a_state_of_another_release_reads_as_far_as_it_is_known() {
        assert_eq!(Peers::parse(&json!({})).printers, vec![]);
        assert_eq!(Peers::parse(&Value::Null).pairing, None);
        let peers = Peers::parse(&json!({
            "id": "a", "name": "Max 4", "share": {"alerts": true, "filaments": false, "moods": true, "presets": "yes"},
            "printers": [
                {"id": "b", "model": "plus5", "online": true, "state": "dancing", "progress": 7, "queue": null},
                {"id": "c", "name": "Two\r\nlines", "online": true, "state": "printing", "progress": 0.475,
                 "queue": {"count": 2, "rev": "x"}, "update_needed": {"kinds": ["moods", "spools"], "printer": "a"}},
                {"name": "no ID"}, 7,
            ],
            "found": [{"id": "d/../../pair", "name": "x"}, {"id": "e", "address": "192.168.1.9"}],
            "pairing": {"side": "watching"}, "ended": {"reason": "weather", "printer": "x"}, "questions": {"presets": 0, "filaments": 2},
            "not_shared": [{"name": "Discord", "reason": "colour"}], "new": {"field": 1}, "take": {"stage": "flying"}
        }));
        assert_eq!(peers.share, [(Kind::Filaments, false), (Kind::Alerts, true)]);
        let en = Language::English;
        let shown: Vec<_> = peers.printers.iter().map(|p| (p.printer.name.as_str(), p.status(en))).collect();
        assert_eq!(shown, [("Plus 5", String::new()), ("Twolines", "Printing 47%".into())]);
        assert_eq!(peers.update_needed("a", en).as_deref(), Some("Needs an update to share spools."));
        assert_eq!(peers.update_needed("c", en), None, "it's this printer that needs it");
        assert_eq!(peers.found.len(), 1, "an ID that would lead elsewhere at the service is left out");
        assert_eq!((peers.found[0].printer.name.as_str(), peers.found[0].offer), ("192.168.1.9", false));
        assert_eq!((&peers.pairing, peers.offered()), (&None, None));
        assert_eq!(peers.ended.unwrap().message(en), "Pairing with x didn't finish.");
        assert_eq!(peers.questions, [(Kind::Filaments, 2)]);
        assert_eq!(peers.not_shared[0].why(en), "colour");
        let queues: Vec<_> = peers.printers.iter().map(|p| p.queue.clone()).collect();
        assert_eq!(queues, [None, Some(Waiting { count: 2, rev: "x".into() })]);
        assert_eq!(peers.take, None);
    }

    #[test]
    fn a_take_says_what_it_does_and_why_it_failed() {
        let take = |v: Value| Take::parse(&v).unwrap();
        let en = Language::English;
        let copying = take(json!({"name": "Garage", "file": "sub/lid.gcode", "stage": "copying", "progress": 0.625}));
        assert_eq!((copying.title(en).as_str(), copying.percent, copying.gone()), ("Copying from Garage", 62, false));
        let failed = |reason: &str, message: &str| {
            take(
                json!({"name": "Garage", "file": "sub/lid.gcode", "stage": "failed", "reason": reason, "message": message}),
            )
        };
        assert_eq!(failed("away", "").title(en), "lid wasn't printed");
        assert_eq!(failed("refused", "Move out of range").why(en), "Move out of range");
        for language in
            [en, Language::Russian, Language::French, Language::Hungarian, Language::Chinese, Language::Japanese]
        {
            for reason in ["taken", "taken_back", "away", "changed", "full", "busy", "stopped", "refused", "other"] {
                let why = failed(reason, "").why(language);
                assert!(!why.is_empty() && !why.contains("other.reason"), "{language:?} {reason}: {why}");
            }
        }
    }

    #[test]
    fn the_question_names_everyone_who_ends_up_paired() {
        let peers = Peers::parse(&json!({
            "id": "a", "name": "Max 4", "printers": [{"id": "b", "name": "Garage"}],
            "pairing": {"side": "asked", "printer": {"id": "c", "name": "Plus 5"}, "group": ["Q2", "Garage"], "digits": "012345"}
        }));
        let pairing = peers.pairing.as_ref().unwrap();
        assert_eq!(peers.whole_group(pairing), ["Max 4", "Garage", "Plus 5", "Q2"]);
        assert_eq!(pairing.shown_digits(), "012 345");
    }

    #[test]
    fn a_question_shows_what_differs_and_answers_as_the_service_takes_it() {
        let peers = Peers::parse(&json!({"id": "a", "printers": [{"id": "b", "name": "Plus 5"}]}));
        let mine = json!({"id": "QFA1", "name": "PETG", "entry": {"filament_id": "QFA1", "nozzle_temperature": [230, 260], "flow": 1}});
        let mut theirs = mine.clone();
        theirs["entry"]["filament_id"] = json!("QFA9");
        theirs["entry"]["nozzle_temperature"] = json!([240, 240]);
        let list = |theirs: &Value| {
            let v = json!({"questions": [{"id": "shipped:1", "mine": mine, "theirs": theirs, "printer": "b"}, {"id": "x"}]});
            Question::list(Kind::Filaments, &v, &peers)
        };
        let all = list(&theirs);
        assert_eq!(all.len(), 1, "one without items is left out");
        assert_eq!((all[0].name.as_str(), all[0].printer.as_str(), all[0].can_keep()), ("PETG", "Plus 5", false));
        let row = ("Nozzle".to_string(), "230–260 °C".to_string(), "240 °C".to_string());
        assert_eq!(all[0].differences(Language::English), (vec![row], false), "the ID is each printer's own");
        theirs["entry"]["flow"] = json!(2);
        assert!(list(&theirs)[0].differences(Language::English).1);
        assert!(all[0].join);
        let v = json!({"questions": [{"id": "shipped:1@2", "mine": mine, "theirs": theirs, "join": false}]});
        let apart = &Question::list(Kind::Filaments, &v, &peers)[0];
        assert_eq!((apart.join, apart.can_keep()), (false, true));
        assert_eq!(all[0].answer(&Answer::Theirs), json!({"id": "shipped:1", "join": "theirs"}));
        let kept = Answer::Keep(Some("PETG 2".into()));
        assert_eq!(all[0].answer(&kept), json!({"id": "shipped:1", "keep": true, "name": "PETG 2"}));
    }

    /// One connection of a stand-in service: the handshake, then `frames`.
    fn serve(listener: &TcpListener, frames: &[Vec<u8>]) -> TcpStream {
        let (mut sock, _) = listener.accept().unwrap();
        let mut input = BufReader::new(sock.try_clone().unwrap());
        let mut head = String::new();
        while !head.ends_with("\r\n\r\n") {
            assert_ne!(input.read_line(&mut head).unwrap(), 0);
        }
        assert!(head.starts_with("GET /api/v1/events HTTP/1.1\r\n") && head.contains("X-Valve-Oil: peers\r\n"));
        sock.write_all(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n").unwrap();
        frames.iter().for_each(|f| sock.write_all(f).unwrap());
        sock
    }

    fn frame(head: u8, body: &str) -> Vec<u8> {
        let mut out = vec![head];
        match body.len() {
            n if n < 126 => out.push(n as u8),
            n => {
                out.push(126);
                out.extend((n as u16).to_be_bytes());
            }
        }
        out.extend(body.as_bytes());
        out
    }

    #[test]
    fn follows_the_service_through_a_restart() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap().to_string();
        let (tx, rx) = mpsc::channel();
        let follower = std::thread::spawn(move || {
            follow_every(&address, Duration::from_millis(10), |state| tx.send(state).is_ok());
        });
        let state = |name: &str| json!({"type": "state", "state": {"name": name}}).to_string();
        // A long state in two pieces with a ping between them, and an alert, which the screen doesn't show.
        let long = state(&"n".repeat(300));
        let (a, b) = long.split_at(200);
        let alert = json!({"type": "alert", "alert": {"id": "1"}}).to_string();
        let frames = [frame(0x81, &alert), frame(0x01, a), frame(0x89, "hi"), frame(0x80, b)];
        let mut first = serve(&listener, &frames);
        let mut pong = [0u8; 8];
        first.read_exact(&mut pong).unwrap();
        assert_eq!(pong, [0x8a, 0x82, 0, 0, 0, 0, b'h', b'i']);
        let next = || rx.recv_timeout(Duration::from_secs(5)).unwrap().map(|s| s["name"].as_str().unwrap().len());
        assert_eq!(next(), Some(300));
        drop(first);
        assert_eq!(next(), None, "the service went away");
        let second = serve(&listener, &[frame(0x81, &state("Max 4"))]);
        assert_eq!(next(), Some(5), "and came back with its state");
        drop(rx);
        drop(second);
        // The end of the connection finds nobody listening.
        follower.join().unwrap();
    }
}
