//! Printing here what is queued on a paired printer of the same model.
//!
//! Klipper keeps each printer's queue (`installer/klipper/extras/print_queue.py`). The gossip says only how many prints
//! one has and when that changed, and a page that shows them has this printer ask for them.
//!
//! Taking a print goes through these steps, each of which can be repeated when its answer is lost:
//!
//! | Call | The printer whose queue it is |
//! |---|---|
//! | `queue_take` | sets one copy aside for the printer that asks, under the ID it made up for the take |
//! | `POST /peer/v1/file` | sends the file in sealed pieces |
//! | `queue_commit` | says whether the copy is still set aside. Until then its operator can take it back |
//! | `queue_end` | drops the copy once the print has started, or puts it back in its place |
//!
//! The printer that takes it starts nothing without the answer to `queue_commit`. Whether a start went through is asked
//! of its Klipper, which also refuses a start whose copy was given back. The take is in a file before the first call,
//! and what is left to say after it until the other printer has answered. So a print is made at most once, wherever
//! either printer restarts or the network is lost, unless an operator takes a copy back by hand after the commit.
//!
//! The file usually comes from a printer that prints. It reads one piece at a time, at a limited pace, and drops each
//! from the file cache, as the boards have little memory and Klipper needs the storage.

use std::fs::File;
use std::io::{self, Read, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::lock;
use vo_common::paths::host;
use vo_common::random::{hex, unhex};
use vo_common::{clock, files, jobs, net, plates};
use vo_http::Reply;

use crate::status::live::quote;

use super::link::{WAIT, WAIT_SHORT};
use super::release::{answer_head, read_head, sealed_length, Opening, PIECE};
use super::seal::{Head, Id, Pieces, Secret, Use};
use super::upkeep::Job;
use super::web::{Error, Web};
use super::{group, log, Kind, Refusal, Service};

const GCODES: &str = "/home/qidi/printer_data/gcodes";
const PRINT_QUEUE: &str = "vo_print_queue";
/// The bytes a second sent while this printer prints, to all printers together.
const PACE: f64 = 2_000_000.0;
/// How often a print that starts is noticed while a file is sent or taken, in seconds.
const LOOK: f64 = 5.0;
/// The free space left beside a file, which also needs a copy of itself to print.
const FREE: u64 = 200_000_000;
const MAX_FILE: u64 = 4_000_000_000;
const MAX_PRINTS: usize = 50;
const MAX_PICTURE: u64 = 400_000;
const MAX_WORDS: usize = 100;
/// How long Klipper may take to start a print, as it waits for G-code that runs and copies the file.
const START_WAIT: Duration = Duration::from_secs(600);
/// How long Moonraker may take to read a file that arrived.
const SCAN_WAIT: Duration = Duration::from_secs(60);
/// Between two questions whether a print started, in seconds.
const ASK_AGAIN: f64 = if cfg!(test) { 0.001 } else { 1.0 };

/// What this printer has for a queue: Klipper's, and the files.
pub trait Desk: Send + Sync {
    /// No print runs or is paused, asked now.
    fn idle(&self) -> bool;
    /// The status of Klipper's queue.
    fn status(&self) -> Result<Value, Error>;
    /// A request to the queue: `change`, `start`, or `take`.
    fn ask(&self, what: &str, body: &Value, wait: Duration) -> Result<Value, Error>;
    /// What Moonraker read from a G-code file, or null.
    fn metadata(&self, file: &str) -> Value;
    /// Have Moonraker read a file now.
    fn scan(&self, file: &str);
    fn gcodes(&self) -> PathBuf;
}

pub struct Moonraker {
    web: Web,
    base: String,
}

impl Moonraker {
    pub fn new(web: Web) -> Moonraker {
        Moonraker {
            web,
            base: net::local(vo_moonraker::URL).into_owned(),
        }
    }

    fn post(&self, path: &str, body: &Value, wait: Duration) -> Result<Value, Error> {
        let mut answer = self.web.post_local(&format!("{}{path}", self.base), &[], body, wait)?;
        Ok(answer["result"].take())
    }

    fn get(&self, path: &str) -> Result<Value, Error> {
        let mut answer = self.web.get_local(&format!("{}{path}", self.base), &[], WAIT_SHORT)?;
        Ok(answer["result"].take())
    }
}

impl Desk for Moonraker {
    fn idle(&self) -> bool {
        let state = self.get("/printer/objects/query?webhooks=state&print_stats=state");
        state.is_ok_and(|answer| {
            let status = &answer["status"];
            let print = status["print_stats"]["state"].as_str();
            status["webhooks"]["state"] == "ready" && !matches!(print, Some("printing" | "paused"))
        })
    }

    fn status(&self) -> Result<Value, Error> {
        let mut answer = self.get(&format!("/printer/objects/query?{PRINT_QUEUE}"))?;
        Ok(answer["status"][PRINT_QUEUE].take())
    }

    fn ask(&self, what: &str, body: &Value, wait: Duration) -> Result<Value, Error> {
        self.post(&format!("/printer/{PRINT_QUEUE}/{what}"), body, wait)
    }

    fn metadata(&self, file: &str) -> Value {
        self.get(&format!("/server/files/metadata?filename={}", quote(file)))
            .unwrap_or_default()
    }

    fn scan(&self, file: &str) {
        let path = format!("/server/files/metascan?filename={}", quote(file));
        if let Err(error) = self.post(&path, &json!({}), SCAN_WAIT) {
            log(&format!("Moonraker didn't read {file}: {error:?}"));
        }
    }

    fn gcodes(&self) -> PathBuf {
        host(GCODES)
    }
}

/// A path or a sentence for the pages, longer than a name.
fn line(value: &Value) -> String {
    let text = value.as_str().unwrap_or("").chars();
    text.filter(|character| !character.is_control()).take(400).collect()
}

/// The words Moonraker passes on from Klipper.
fn said(error: &Error) -> String {
    let Error::Status(_, body) = error else {
        return String::new();
    };
    let body: Value = serde_json::from_slice(body).unwrap_or_default();
    line(&body["error"]["message"])
}

// ---- What the printers tell of their queues ----

/// The queued prints another printer can take, from the queue's status.
fn offered(status: &Value) -> Vec<&Value> {
    let waits = &status["waiting"]["id"];
    let there = |entry: &&Value| {
        !matches!(entry["problem"].as_str(), Some("file_missing" | "file_changed"))
            && !(entry["id"] == *waits && entry["copies"] == 1)
    };
    let entries = status["entries"].as_array().into_iter().flatten();
    entries.filter(there).take(MAX_PRINTS).collect()
}

/// How many prints a queue has and a text that changes with them, for the gossip.
pub fn brief(status: &Value) -> Value {
    if !status["entries"].is_array() {
        return Value::Null;
    }
    let offered = offered(status);
    let mut seen = ring::digest::Context::new(&ring::digest::SHA256);
    for entry in &offered {
        let parts = json!([
            entry["id"],
            entry["file"],
            entry["copies"],
            entry["filaments"],
            entry["plateindex"]
        ]);
        seen.update(parts.to_string().as_bytes());
    }
    json!({"count": offered.len(), "rev": hex(&seen.finish().as_ref()[..8])})
}

/// Another printer's [`brief`] as the pages get it.
pub fn told(value: &Value) -> Value {
    match (value["count"].as_u64(), value["rev"].as_str()) {
        (Some(count), Some(rev)) if count <= MAX_PRINTS as u64 && rev.len() <= 64 => {
            json!({"count": count, "rev": rev})
        }
        _ => Value::Null,
    }
}

// ---- A take ----

#[derive(Clone, Copy, Debug, PartialEq)]
enum Stage {
    Asking,
    Copying,
    Starting,
    Failed,
}

impl Stage {
    fn name(self) -> &'static str {
        match self {
            Stage::Asking => "asking",
            Stage::Copying => "copying",
            Stage::Starting => "starting",
            Stage::Failed => "failed",
        }
    }
}

/// A print of another printer's queue on its way here.
#[derive(Clone, Debug)]
struct Take {
    id: Id,
    printer: Id,
    name: String,
    /// The print's ID in the other queue, and its file there.
    entry: String,
    file: String,
    /// The start's slots, mesh, polar cooler, and word for the cleared plate.
    choices: Value,
    stage: Stage,
    progress: f64,
    reason: &'static str,
    message: String,
    stop: bool,
    /// Read from the file after a restart, so whether it started isn't known.
    restarted: bool,
}

impl Take {
    fn shown(&self) -> Value {
        json!({"printer": self.printer.to_string(), "name": self.name, "file": self.file, "stage": self.stage.name(),
               "progress": self.progress, "reason": self.reason, "message": self.message})
    }

    fn saved(&self) -> Value {
        json!({"id": self.id.to_string(), "printer": self.printer.to_string(), "name": self.name, "file": self.file})
    }

    fn read(value: &Value) -> Option<Take> {
        Some(Take {
            id: Id::parse(value["id"].as_str()?)?,
            printer: Id::parse(value["printer"].as_str()?)?,
            name: group::text(&value["name"]),
            entry: String::new(),
            file: value["file"].as_str()?.to_string(),
            choices: Value::Null,
            stage: Stage::Starting,
            progress: 1.0,
            reason: "",
            message: String::new(),
            stop: false,
            restarted: true,
        })
    }
}

/// What the other printer still has to hear of a take.
#[derive(Clone, Debug, PartialEq)]
struct Word {
    printer: Id,
    take: Id,
    started: bool,
}

impl Word {
    fn json(&self) -> Value {
        json!({"printer": self.printer.to_string(), "take": self.take.to_string(), "started": self.started})
    }

    fn read(value: &Value) -> Option<Word> {
        Some(Word {
            printer: Id::parse(value["printer"].as_str()?)?,
            take: Id::parse(value["take"].as_str()?)?,
            started: value["started"].as_bool()?,
        })
    }
}

/// The take that goes on here, one at a time, and the words left to say, kept in a file.
pub struct Takes {
    path: PathBuf,
    now: Option<Take>,
    words: Vec<Word>,
}

impl Takes {
    pub fn open(path: PathBuf) -> Takes {
        let saved = jobs::read_json(&path, 256 * 1024).unwrap_or_default();
        let words = saved["words"].as_array().into_iter().flatten();
        Takes {
            now: Take::read(&saved["take"]),
            words: words.filter_map(Word::read).collect(),
            path,
        }
    }

    fn save(&self) -> io::Result<()> {
        let going = self.now.as_ref().filter(|take| take.stage != Stage::Failed);
        let words: Vec<Value> = self.words.iter().map(Word::json).collect();
        let text = json!({"take": going.map(Take::saved), "words": words}).to_string();
        files::replace(&self.path, text.as_bytes(), 0o600)
    }

    pub fn shown(&self) -> Value {
        self.now.as_ref().map_or(Value::Null, Take::shown)
    }

    /// Whether a take waits to be gone on with after a restart.
    pub fn restarted(&self) -> bool {
        self.now.as_ref().is_some_and(|take| take.restarted)
    }

    pub fn has_words(&self) -> bool {
        !self.words.is_empty()
    }

    fn is_going(&self) -> bool {
        self.now.as_ref().is_some_and(|take| take.stage != Stage::Failed)
    }
}

/// Why a take ended without a print.
#[derive(Debug)]
struct Failed {
    reason: &'static str,
    message: String,
}

impl Failed {
    fn new(reason: &'static str) -> Failed {
        Failed {
            reason,
            message: String::new(),
        }
    }

    fn said(value: &Value) -> Failed {
        let known = ["taken", "taken_back", "changed"];
        let reason = known.into_iter().find(|known| value["reason"] == *known);
        Failed::new(reason.unwrap_or("away"))
    }
}

/// The name of a file alone, when it can be one here.
fn plain_name(file: &str) -> Option<String> {
    let name = file.rsplit('/').next().unwrap_or("");
    let good = !name.is_empty() && !name.starts_with('.') && name.len() <= 200 && !name.chars().any(char::is_control);
    good.then(|| name.to_string())
}

/// `name` with a number before its ending, `cube (2).gcode.3mf`.
fn numbered(name: &str, number: usize) -> String {
    let lower = name.to_ascii_lowercase();
    let ending = match lower.strip_suffix(".gcode.3mf") {
        Some(stem) => stem.len(),
        None => name.rfind('.').unwrap_or(name.len()),
    };
    match (name.get(..ending), name.get(ending..)) {
        (Some(stem), Some(ending)) => format!("{stem} ({number}){ending}"),
        _ => format!("{number} {name}"),
    }
}

fn same_content(one: &Path, other: &Path) -> io::Result<bool> {
    let (mut one, mut other) = (File::open(one)?, File::open(other)?);
    if one.metadata()?.len() != other.metadata()?.len() {
        return Ok(false);
    }
    let (mut a, mut b) = (vec![0u8; PIECE], vec![0u8; PIECE]);
    loop {
        let count = one.read(&mut a)?;
        if count == 0 {
            return Ok(true);
        }
        other.read_exact(&mut b[..count])?;
        if a[..count] != b[..count] {
            return Ok(false);
        }
    }
}

/// Move a file that arrived among the G-code files. Returns its name there, and whether it's new.
fn put(part: &Path, gcodes: &Path, name: &str) -> io::Result<(String, bool)> {
    for number in 1..=100 {
        let name = match number {
            1 => name.to_string(),
            _ => numbered(name, number),
        };
        let path = gcodes.join(&name);
        match path.symlink_metadata() {
            Err(error) if error.kind() == io::ErrorKind::NotFound => {
                std::fs::rename(part, &path)?;
                files::sync_folder(gcodes)?;
                return Ok((name, true));
            }
            Ok(found) if found.is_file() && same_content(part, &path)? => {
                files::remove(part)?;
                return Ok((name, false));
            }
            _ => {}
        }
    }
    Err(io::Error::other("too many files have this name"))
}

/// Keep what was read of a file out of memory.
fn forget(file: &File, from: u64, length: u64) {
    #[cfg(target_os = "linux")]
    // SAFETY: the file is open, and the advice changes nothing but what the kernel keeps of it.
    unsafe {
        libc::posix_fadvise(
            std::os::fd::AsRawFd::as_raw_fd(file),
            from as _,
            length as _,
            libc::POSIX_FADV_DONTNEED,
        );
    }
    #[cfg(not(target_os = "linux"))]
    let _ = (file, from, length);
}

/// When the next piece may be sent while this printer prints, for all files together.
#[derive(Default)]
pub struct Pace(Mutex<Option<Instant>>);

impl Pace {
    fn wait(&self, bytes: usize) {
        let at = {
            let mut next = lock(&self.0);
            let at = next.map_or_else(Instant::now, |next| next.max(Instant::now()));
            *next = Some(at + clock::seconds(bytes as f64 / PACE));
            at
        };
        std::thread::sleep(at.saturating_duration_since(Instant::now()));
    }
}

/// A queued print's file as it goes to the printer that takes it.
struct Giving {
    service: std::sync::Arc<Service>,
    file: File,
    sent: u64,
    size: u64,
    pieces: Pieces,
    ready: Vec<u8>,
    at: usize,
    looked: Option<Instant>,
    idle: bool,
}

impl Read for Giving {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        if self.at == self.ready.len() {
            if self.sent == self.size {
                return Ok(0);
            }
            if self
                .looked
                .is_none_or(|looked| looked.elapsed() >= clock::seconds(LOOK))
            {
                self.idle = self.service.desk.idle();
                self.looked = Some(Instant::now());
            }
            let length = (self.size - self.sent).min(PIECE as u64);
            if !self.idle {
                self.service.pace.wait(length as usize);
            }
            self.ready.resize(length as usize, 0);
            self.file.read_exact(&mut self.ready)?;
            forget(&self.file, self.sent, length);
            self.sent += length;
            self.pieces.seal(&mut self.ready, self.sent == self.size);
            self.at = 0;
        }
        let count = buffer.len().min(self.ready.len() - self.at);
        buffer[..count].copy_from_slice(&self.ready[self.at..self.at + count]);
        self.at += count;
        Ok(count)
    }
}

impl Service {
    // ---- The printer whose queue it is ----

    /// Whether `id` is of this printer's model and both share their queues.
    fn shares_queue(&self, id: Id) -> bool {
        self.shares_with(id, Kind::Queue) && self.is_same_model(id)
    }

    fn is_same_model(&self, id: Id) -> bool {
        let own = self.own.last().model;
        let inner = lock(&self.inner);
        let its = inner.book.known().and_then(|group| group.printer(id));
        !own.is_empty() && its.is_some_and(|member| member.model == own)
    }

    /// Answer a paired printer's call about this printer's queue.
    pub fn answer_queue(&self, from: Id, value: &Value) -> Value {
        let take = &value["take"];
        match value["call"].as_str() {
            Some("queue") if self.shares_queue(from) => json!({"prints": self.queued_here()}),
            Some("queue_picture") if self.shares_queue(from) => {
                let picture = value["id"].as_str().and_then(|id| self.picture_here(id));
                json!({"picture": picture.map(|bytes| hex(&bytes))})
            }
            Some("queue_take") if self.shares_queue(from) => {
                let name = lock(&self.inner)
                    .book
                    .known()
                    .and_then(|group| Some(group.printer(from)?.name.clone()));
                self.change_away(&json!({"action": "set_aside", "id": value["id"], "take": take,
                                         "printer": from.to_string(), "name": name.unwrap_or_default()}))
            }
            // What was begun is ended, whatever is shared by now.
            Some("queue_commit") => self.change_away(&json!({"action": "commit", "take": take})),
            Some("queue_end") => {
                let action = if value["started"] == true { "drop" } else { "give_back" };
                self.change_away(&json!({"action": action, "take": take}))
            }
            _ => json!({"ok": false, "reason": "taken"}),
        }
    }

    fn change_away(&self, body: &Value) -> Value {
        let answer = self.desk.ask("change", body, WAIT_SHORT);
        // The pages of the other printers show the queue as it is now.
        let now = self.now();
        lock(&self.inner).work.doing_soon(now);
        self.wake();
        match answer {
            Ok(answer) => json!({"ok": answer["ok"], "reason": answer["reason"], "file": answer["file"],
                                 "size": answer["size"], "plateindex": answer["plateindex"]}),
            Err(error) => {
                log(&format!("Klipper's queue didn't answer: {error:?}"));
                json!({"ok": null})
            }
        }
    }

    fn queued_here(&self) -> Vec<Value> {
        let status = self.desk.status().unwrap_or_default();
        let shown = |entry: &&Value| {
            let file = entry["file"].as_str().unwrap_or("");
            let mut metadata = self.metadata_here(entry);
            let picture = thumbnail(&metadata).is_some();
            if let Some(metadata) = metadata.as_object_mut() {
                metadata.remove("thumbnails");
                metadata.remove("vo_plates");
            }
            json!({"id": entry["id"], "file": file, "copies": entry["copies"], "filaments": entry["filaments"],
                   "plateindex": entry["plateindex"], "metadata": metadata, "picture": picture})
        };
        offered(&status).iter().map(shown).collect()
    }

    /// The metadata of a queued print's file, or of its plate in one with several.
    fn metadata_here(&self, entry: &Value) -> Value {
        let file = self.desk.metadata(entry["file"].as_str().unwrap_or(""));
        let plate = entry["plateindex"].as_u64();
        plate
            .and_then(|plate| plates::metadata_of(&file, plate))
            .unwrap_or(file)
    }

    /// The slicer's picture of a queued print.
    fn picture_here(&self, id: &str) -> Option<Vec<u8>> {
        let status = self.desk.status().ok()?;
        let entry = offered(&status).into_iter().find(|entry| entry["id"] == id)?;
        let file = entry["file"].as_str()?;
        let gcodes = self.desk.gcodes().canonicalize().ok()?;
        let folder = gcodes.join(file).parent()?.to_path_buf();
        let path = folder
            .join(thumbnail(&self.metadata_here(entry))?)
            .canonicalize()
            .ok()?;
        let mut bytes = Vec::new();
        let open = File::open(&path).ok().filter(|_| path.starts_with(&gcodes))?;
        open.take(MAX_PICTURE + 1).read_to_end(&mut bytes).ok()?;
        (bytes.len() as u64 <= MAX_PICTURE).then_some(bytes)
    }

    /// Answer another printer's sealed request for the file of the copy it has set aside.
    pub fn send_file(&self, secret: &Secret, head: &Head, ask: &Value) -> Reply {
        let (start, body) = self.give_file(secret, head, ask);
        let kind = "application/octet-stream";
        match body {
            Some((body, length)) => {
                let length = start.len() as u64 + length;
                Reply::stream(200, kind, Box::new(io::Cursor::new(start).chain(body)), length as usize)
            }
            None => Reply::bytes(200, kind, start),
        }
    }

    pub fn give_file(&self, secret: &Secret, head: &Head, ask: &Value) -> (Vec<u8>, Option<(impl Read + Send, u64)>) {
        let found = self.file_of(head.from, &ask["take"]);
        let said = match &found {
            Ok((_, size)) => json!({"size": size}),
            Err(reason) => json!({"reason": reason}),
        };
        let (start, pieces) = answer_head(secret, Use::File, head, &said, found.is_err());
        let body = found.ok().map(|(file, size)| {
            log(&format!("Sending a queued print to {}", head.from));
            let giving = Giving {
                service: self.handle(),
                file,
                sent: 0,
                size,
                pieces,
                ready: Vec::new(),
                at: 0,
                looked: None,
                idle: false,
            };
            (giving, sealed_length(size))
        });
        (start, body)
    }

    /// Open the file of a copy that is set aside, as it was queued.
    fn file_of(&self, from: Id, take: &Value) -> Result<(File, u64), &'static str> {
        // Only what is set aside already has this take, so no print is named.
        let body = json!({"action": "set_aside", "id": null, "take": take, "printer": from.to_string(), "name": ""});
        let aside = self.desk.ask("change", &body, WAIT_SHORT).map_err(|_| "away")?;
        if aside["ok"] != true {
            return Err("taken_back");
        }
        let path = self.desk.gcodes().join(aside["file"].as_str().ok_or("changed")?);
        let file = File::open(path).map_err(|_| "changed")?;
        let found = file.metadata().map_err(|_| "changed")?;
        let time = i128::from(found.mtime()) * 1_000_000_000 + i128::from(found.mtime_nsec());
        let same = aside["size"] == found.len() && aside["mtime"].as_i64().map(i128::from) == Some(time);
        match found.is_file() && same && (1..=MAX_FILE).contains(&found.len()) {
            true => Ok((file, found.len())),
            false => Err("changed"),
        }
    }

    // ---- The printer that takes a print ----

    /// The printers whose queues are shown here.
    fn queue_printers(&self) -> Vec<(Id, String)> {
        let own = self.own.last().model;
        let inner = lock(&self.inner);
        let Some(group) = inner.book.known().filter(|group| group.shares(Kind::Queue)) else {
            return Vec::new();
        };
        let there = |id: &Id| {
            let peer = inner.peers.get(id);
            peer.is_some_and(|peer| peer.online() && peer.shares(Kind::Queue))
        };
        let named = group.printers();
        let named = named.filter(|(id, member)| !own.is_empty() && member.model == own && there(id));
        named.map(|(id, member)| (id, member.name.clone())).collect()
    }

    /// What `GET queue` answers: the prints queued on the paired printers of this model.
    pub fn queues(&self) -> Value {
        let asked = self.queue_printers();
        let ask = |(id, name): &(Id, String)| -> Option<Value> {
            let mut answer = self.call(*id, &json!({"call": "queue"}), WAIT).ok()?;
            let prints = answer["prints"].take();
            let inner = lock(&self.inner);
            let told = &inner.peers.get(id)?.told;
            prints.is_array().then(|| {
                json!({"id": id.to_string(), "name": name, "state": told.state, "progress": told.progress,
                       "prints": prints})
            })
        };
        let printers: Vec<Value> = std::thread::scope(|scope| {
            let asking: Vec<_> = asked.iter().map(|printer| scope.spawn(move || ask(printer))).collect();
            asking.into_iter().filter_map(|one| one.join().ok()?).collect()
        });
        json!({ "printers": printers })
    }

    /// What `GET queue/<printer>/<print>/picture` answers.
    pub fn queue_picture(&self, printer: &str, id: &str) -> Option<Reply> {
        let printer = Id::parse(printer).filter(|printer| self.shares_queue(*printer))?;
        let answer = self
            .call(printer, &json!({"call": "queue_picture", "id": id}), WAIT_SHORT)
            .ok()?;
        let picture = bytes(answer["picture"].as_str()?)?;
        // Another printer's file is only ever shown as a picture.
        let png = picture.starts_with(b"\x89PNG\r\n\x1a\n");
        png.then(|| {
            Reply::bytes(200, "image/png", picture)
                .header("Cache-Control", "private, max-age=3600")
                .header("X-Content-Type-Options", "nosniff")
        })
    }

    /// The operator prints a queued print of another printer here, and its plate is clear.
    pub fn take_print(&self, body: &Map<String, Value>) -> Result<(), Refusal> {
        let wrong = || Refusal::new(400, "Choose a print and a slot for each filament.");
        let text = |name: &str| body.get(name).and_then(Value::as_str);
        let printer = text("printer").and_then(Id::parse).ok_or_else(wrong)?;
        let (entry, plate) = (text("id").ok_or_else(wrong)?, text("plate").ok_or_else(wrong)?);
        let slots = body.get("slots").and_then(Value::as_object).ok_or_else(wrong)?;
        if !slots.values().all(|slot| slot.as_u64().is_some_and(|slot| slot <= 16)) {
            return Err(wrong());
        }
        let name = self.queue_printers().into_iter().find(|(id, _)| *id == printer);
        let name = name.ok_or_else(|| Refusal::new(409, "That printer doesn't answer."))?.1;
        if !self.desk.idle() {
            return Err(Refusal::new(409, "A print is already running."));
        }
        let take = Take {
            id: Id::new(),
            printer,
            // As the page has it, until the other printer says.
            file: line(body.get("file").unwrap_or(&Value::Null)),
            name,
            entry: entry.to_string(),
            choices: json!({"slots": slots, "mesh_profile": body.get("mesh_profile"),
                            "polar_cooler": body.get("polar_cooler"), "plate": plate}),
            stage: Stage::Asking,
            progress: 0.0,
            reason: "",
            message: String::new(),
            stop: false,
            restarted: false,
        };
        let mut inner = lock(&self.inner);
        if inner.takes.is_going() {
            return Err(Refusal::new(409, "Another print is on its way here."));
        }
        let before = inner.takes.now.replace(take);
        if let Err(error) = inner.takes.save() {
            inner.takes.now = before;
            return Err(Refusal::new(500, format!("The printer couldn't save it: {error}")));
        }
        inner.work.add(Job::Take);
        drop(inner);
        self.wake();
        Ok(())
    }

    /// Stop a take that hasn't started, or close one that failed.
    pub fn stop_take(&self, failed: bool) {
        let mut inner = lock(&self.inner);
        match &mut inner.takes.now {
            Some(take) if take.stage == Stage::Failed => {
                if failed {
                    inner.takes.now = None;
                }
            }
            Some(take) if !failed => take.stop = true,
            _ => {}
        }
        drop(inner);
        self.wake();
    }

    fn change_take(&self, change: impl FnOnce(&mut Take)) {
        if let Some(take) = &mut lock(&self.inner).takes.now {
            change(take);
        }
        self.push();
    }

    fn is_stopped(&self) -> bool {
        lock(&self.inner).takes.now.as_ref().is_some_and(|take| take.stop)
    }

    /// Go on after a restart.
    pub fn resume_take(&self) {
        let mut inner = lock(&self.inner);
        if inner.takes.restarted() {
            inner.work.add(Job::Take);
        }
    }

    /// Bring the print here and start it, or find out after a restart whether it had started.
    pub fn go_on_with_take(&self) {
        let Some(take) = lock(&self.inner)
            .takes
            .now
            .clone()
            .filter(|take| take.stage != Stage::Failed)
        else {
            return;
        };
        let part = self.part();
        let ended = match take.restarted {
            true => self.settled(&take, true, Failed::new("stopped")),
            false => self.bring(&take, &part),
        };
        if let Err(error) = files::remove(&part) {
            log(&format!("Couldn't delete {}: {error}", part.display()));
        }
        let mut inner = lock(&self.inner);
        let takes = &mut inner.takes;
        if takes.words.len() >= MAX_WORDS {
            takes.words.remove(0);
        }
        takes.words.push(Word {
            printer: take.printer,
            take: take.id,
            started: ended.is_ok(),
        });
        let stopped = takes.now.as_ref().is_some_and(|take| take.stop);
        takes.now = match ended {
            Err(failed) if !stopped => {
                log(&format!(
                    "A print from {} didn't start: {}",
                    take.printer, failed.reason
                ));
                Some(Take {
                    stage: Stage::Failed,
                    reason: failed.reason,
                    message: failed.message,
                    ..takes.now.take().unwrap_or(take)
                })
            }
            _ => None,
        };
        // Until this is saved a restart asks Klipper again, which comes to the same.
        if let Err(error) = takes.save() {
            log(&format!("Couldn't save the print from another printer: {error}"));
        }
        inner.work.add(Job::Words);
        drop(inner);
        self.wake();
        self.push();
    }

    /// Where a file is kept until it's whole, on the storage the G-code files are on.
    fn part(&self) -> PathBuf {
        lock(&self.inner).takes.path.with_file_name("incoming.part")
    }

    fn bring(&self, take: &Take, part: &Path) -> Result<(), Failed> {
        let ask = json!({"call": "queue_take", "id": take.entry, "take": take.id.to_string()});
        let aside = self.call(take.printer, &ask, WAIT).map_err(|_| Failed::new("away"))?;
        if aside["ok"] != true {
            return Err(Failed::said(&aside));
        }
        let file = aside["file"].as_str().unwrap_or("").to_string();
        let name = plain_name(&file).ok_or_else(|| Failed::new("changed"))?;
        self.change_take(|take| {
            take.file = file;
            take.stage = Stage::Copying;
        });
        self.copy(take, part)?;
        let gcodes = self.desk.gcodes();
        let (name, new) = put(part, &gcodes, &name).map_err(not_saved)?;
        let started = self.commit(take, &name, &aside["plateindex"]);
        if started.is_err() && new {
            let _ = files::remove(&gcodes.join(&name));
        }
        started
    }

    fn copy(&self, take: &Take, part: &Path) -> Result<(), Failed> {
        let ask = json!({"take": take.id.to_string()});
        let away = || Failed::new("away");
        let mut answer = self
            .request_stream(take.printer, Use::File, "file", &ask, WAIT_SHORT)
            .ok_or_else(away)?;
        let (said, pieces) = read_head(&mut answer, Use::File).ok_or_else(away)?;
        let (Some(size), Some(pieces)) = (said["size"].as_u64(), pieces) else {
            return Err(Failed::said(&said));
        };
        if size > MAX_FILE
            || files::free_space(&self.desk.gcodes()).is_ok_and(|(free, _)| free < size.saturating_mul(2) + FREE)
        {
            return Err(Failed::new("full"));
        }
        let mut body = Opening::new(answer.body, size, pieces);
        let mut to = File::create(part).map_err(not_saved)?;
        let (mut buffer, mut done) = (vec![0u8; PIECE], 0);
        let mut looked = Instant::now();
        let mut shown = 0.0;
        while done < size {
            if self.is_stopped() {
                return Err(Failed::new("stopped"));
            }
            if looked.elapsed() >= clock::seconds(LOOK) {
                if !self.desk.idle() {
                    return Err(Failed::new("busy"));
                }
                looked = Instant::now();
            }
            let count = body.read(&mut buffer).map_err(|_| away())?;
            if count == 0 {
                return Err(away());
            }
            to.write_all(&buffer[..count]).map_err(not_saved)?;
            done += count as u64;
            // As the pages show it, so they aren't sent every piece.
            let progress = (done as f64 / size as f64 * 100.0).floor() / 100.0;
            if progress > shown {
                shown = progress;
                self.change_take(|take| take.progress = progress);
            }
        }
        // Whole on the storage before it has a name, also after a power cut.
        to.sync_all().map_err(not_saved)
    }

    /// Ask whether the copy is still this printer's, and start it.
    fn commit(&self, take: &Take, name: &str, plate: &Value) -> Result<(), Failed> {
        self.desk.scan(name);
        self.change_take(|take| {
            take.stage = Stage::Starting;
            take.progress = 1.0;
        });
        if self.is_stopped() {
            return Err(Failed::new("stopped"));
        }
        let ask = json!({"call": "queue_commit", "take": take.id.to_string()});
        let answer = self.call(take.printer, &ask, WAIT).map_err(|_| Failed::new("away"))?;
        if answer["ok"] != true {
            return Err(Failed::said(&answer));
        }
        let mut start = take.choices.clone();
        start["file"] = json!(name);
        // Its plate alone, of a file with several.
        if plate.is_u64() {
            start["plateindex"] = plate.clone();
        }
        start["take"] = json!(take.id.to_string());
        match self.desk.ask("start", &start, START_WAIT) {
            Ok(_) => self.settled(take, false, Failed::new("stopped")),
            Err(error) => {
                let message = said(&error);
                let other = self
                    .desk
                    .status()
                    .is_ok_and(|status| status["plate"] != take.choices["plate"]);
                let failed = match (&error, other) {
                    (Error::Status(..), true) => Failed::new("busy"),
                    (Error::Status(..), false) => Failed {
                        reason: "refused",
                        message,
                    },
                    (Error::Away(_), _) => Failed::new("stopped"),
                };
                self.settled(take, true, failed)
            }
        }
    }

    /// Wait until Klipper says that the print has started, or that it hasn't and with `end` never will.
    fn settled(&self, take: &Take, mut end: bool, failed: Failed) -> Result<(), Failed> {
        loop {
            end |= self.is_stopped();
            let ask = json!({"take": take.id.to_string(), "end": end});
            let answer = self.desk.ask("take", &ask, WAIT_SHORT).unwrap_or_default();
            match answer["state"].as_str() {
                Some("started") => return Ok(()),
                Some("none") if end => {
                    // It waited for the timelapse, and Klipper said later why it couldn't start.
                    let message = line(&answer["error"]);
                    return Err(
                        match failed.reason == "stopped" && !take.restarted && !message.is_empty() {
                            true => Failed {
                                reason: "refused",
                                message,
                            },
                            false => failed,
                        },
                    );
                }
                // Asked once more, so that it never will.
                Some("none") => {
                    end = true;
                    continue;
                }
                // It starts, or Klipper is away.
                _ => {}
            }
            let inner = lock(&self.inner);
            drop(self.wait(inner, Some(clock::seconds(ASK_AGAIN))));
        }
    }

    /// Tell the other printers what became of their copies.
    pub fn say_words(&self) {
        let words = lock(&self.inner).takes.words.clone();
        for word in words {
            let online = {
                let inner = lock(&self.inner);
                let paired = inner
                    .book
                    .known()
                    .is_none_or(|group| group.printer(word.printer).is_some());
                paired.then(|| inner.peers.get(&word.printer).is_some_and(|peer| peer.online()))
            };
            let heard = match online {
                // Unpaired since. Its operator takes the copy back there.
                None => true,
                Some(false) => false,
                Some(true) => {
                    let body = json!({"call": "queue_end", "take": word.take.to_string(), "started": word.started});
                    self.call(word.printer, &body, WAIT)
                        .is_ok_and(|answer| answer["ok"] == true)
                }
            };
            if heard {
                let mut inner = lock(&self.inner);
                inner.takes.words.retain(|other| *other != word);
                if let Err(error) = inner.takes.save() {
                    log(&format!("Couldn't save what other printers know: {error}"));
                }
            }
        }
    }
}

fn not_saved(error: io::Error) -> Failed {
    if error.kind() == io::ErrorKind::StorageFull {
        return Failed::new("full");
    }
    Failed {
        reason: "refused",
        message: error.to_string(),
    }
}

/// The path of the slicer's largest picture, from the file's folder.
fn thumbnail(metadata: &Value) -> Option<&str> {
    let pictures = metadata["thumbnails"].as_array()?.iter();
    let small = pictures.filter(|picture| picture["size"].as_u64().is_some_and(|size| size <= MAX_PICTURE));
    let png = small.filter(|picture| {
        picture["relative_path"]
            .as_str()
            .is_some_and(|path| path.ends_with(".png"))
    });
    png.max_by_key(|picture| picture["width"].as_u64())?["relative_path"].as_str()
}

fn bytes(text: &str) -> Option<Vec<u8>> {
    let pairs = text.as_bytes().chunks(2);
    pairs
        .map(|pair| Some(unhex::<1>(std::str::from_utf8(pair).ok()?)?[0]))
        .collect()
}
