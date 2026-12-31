//! Telling paired printers of a release, and copying one from a printer that has it.
//!
//! A printer tells the others which release GitHub last named for its update feed. One that hasn't seen it has
//! vo-status ask GitHub, once, while no print runs. So a paired printer can cause a question and never an answer.
//!
//! The updater asks `GET /release/<checksum>` on loopback before it downloads. The archive comes from a printer that
//! kept it, in pieces that are each sealed, so it is never held whole and a cut is noticed. A printer that prints or is
//! paused has none, also when its print starts midway, as reading 74 MB would compete with Klipper for the storage. The
//! updater checks the archive against GitHub's own checksum, whoever it came from.

use std::fs::File;
use std::io::{self, Read};
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

use serde_json::{json, Value};
use vo_common::paths::host;
use vo_common::random::unhex;
use vo_common::{clock, jobs, net, pyjson};
use vo_http::Reply;

use super::seal::{self, Head, Id, Pieces, Secret, Use, SALT, TAG};
use super::web::Body;
use super::{log, Kind, Service};

/// GitHub's last answer, which the update check writes.
const LATEST: &str = "/home/qidi/.cache/valve-oil/latest-release.json";
/// The builds the update check recorded, with the installed one's checksum.
const BUILDS: &str = "/home/qidi/printer_data/config/vo_auto_update_state.json";
/// There while the printer follows the dev prerelease.
const EXPERIMENTAL: &str = "/home/qidi/printer_data/.vo_experimental_updates";
/// Where the updater keeps an archive that passed the test.
const KEPT: &str = "/home/qidi/.cache/valve-oil/release";
const STATUS_SERVICE: &str = "http://127.0.0.1:7133";
/// The bytes in each sealed piece.
pub const PIECE: usize = 64 * 1024;
/// How long an archive is kept.
const KEEP: Duration = Duration::from_secs(7 * 24 * 3600);
/// The least free space an archive is kept with.
const FREE: u64 = 1_000_000_000;
/// The largest archive taken.
const MAX_ARCHIVE: u64 = 1_000_000_000;
/// How long this printer may take to download a release itself, in seconds, while others wait for it.
const DOWNLOADING: f64 = 600.0;
/// How often a print that starts is noticed while an archive is sent, in seconds.
const LOOK: f64 = 5.0;
/// How long the updater waits for the start of an answer, less some room.
const ANSWER: Duration = Duration::from_secs(25);
const PRINTER_WAIT: Duration = Duration::from_secs(8);

fn is_checksum(text: &str) -> bool {
    unhex::<32>(text).is_some()
}

fn feed() -> &'static str {
    match host(EXPERIMENTAL).is_file() {
        true => "dev",
        false => "release",
    }
}

/// What this printer tells of its releases: its feed, the feed's latest one, and the one it has installed.
fn known() -> Value {
    let feed = feed();
    let read = |path: &str| jobs::read_json(&host(path), 256 * 1024).unwrap_or_default();
    let latest = read(LATEST);
    let checksum = |value: &Value| value.as_str().filter(|text| is_checksum(text)).map(str::to_string);
    let latest = (latest["channel"] == feed)
        .then(|| checksum(&latest["checksum"]))
        .flatten();
    json!({"feed": feed, "latest": latest, "installed": checksum(&read(BUILDS)["installed_checksum"])})
}

fn archive(checksum: &str) -> PathBuf {
    host(KEPT).join(format!("{checksum}.tar.gz"))
}

/// The kept archive's checksum, if there is one.
fn kept() -> Option<String> {
    let entries = std::fs::read_dir(host(KEPT)).ok()?;
    entries.flatten().find_map(|entry| {
        let name = entry.file_name().to_string_lossy().into_owned();
        let checksum = name.strip_suffix(".tar.gz").filter(|name| is_checksum(name))?;
        entry.file_type().ok()?.is_file().then(|| checksum.to_string())
    })
}

/// The bytes free for this user on the storage a folder is on.
pub fn free_space(folder: &Path) -> Option<u64> {
    let folder = File::open(folder).ok()?;
    // SAFETY: a zeroed statvfs is a valid one, which fstatvfs fills for the open folder.
    let mut found: libc::statvfs = unsafe { std::mem::zeroed() };
    // SAFETY: as above.
    if unsafe { libc::fstatvfs(folder.as_raw_fd(), &mut found) } != 0 {
        return None;
    }
    #[allow(clippy::unnecessary_cast)]
    Some(found.f_bavail as u64 * found.f_frsize as u64)
}

/// What a printer answers that is asked for an archive.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Has {
    None,
    /// It is downloading the release itself, or sending it to another printer.
    Soon,
    Here(u64),
}

impl Has {
    fn json(self) -> Value {
        match self {
            Has::None => json!({"has": "none"}),
            Has::Soon => json!({"has": "soon"}),
            Has::Here(size) => json!({"has": "here", "size": size}),
        }
    }

    fn parse(value: &Value) -> Option<Has> {
        Some(match value["has"].as_str()? {
            "none" => Has::None,
            "soon" => Has::Soon,
            "here" => Has::Here(value["size"].as_u64().filter(|size| (1..=MAX_ARCHIVE).contains(size))?),
            _ => return None,
        })
    }
}

/// One archive being sent, so there is one at a time.
struct Sending(std::sync::Arc<Service>);

impl Drop for Sending {
    fn drop(&mut self) {
        self.0.lock().sending = false;
    }
}

/// An archive as it goes to another printer: the answer's random bytes, the sealed [`Has`], and the sealed pieces.
struct Sealing {
    file: File,
    left: u64,
    pieces: Pieces,
    ready: Vec<u8>,
    at: usize,
    looked: Instant,
    sending: Sending,
}

impl Read for Sealing {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        if self.at == self.ready.len() {
            if self.left == 0 {
                return Ok(0);
            }
            if self.looked.elapsed() >= clock::seconds(LOOK) {
                if !self.sending.0.own.idle() {
                    return Err(io::Error::other("a print started"));
                }
                self.looked = Instant::now();
            }
            let length = self.left.min(PIECE as u64);
            self.left -= length;
            self.ready.resize(length as usize, 0);
            self.file.read_exact(&mut self.ready)?;
            self.pieces.seal(&mut self.ready, self.left == 0);
            self.at = 0;
        }
        let count = buffer.len().min(self.ready.len() - self.at);
        buffer[..count].copy_from_slice(&self.ready[self.at..self.at + count]);
        self.at += count;
        Ok(count)
    }
}

/// The length of what follows the answer's head for an archive of `size` bytes.
pub fn sealed_length(size: u64) -> u64 {
    size + size.div_ceil(PIECE as u64) * TAG as u64
}

/// An archive or a file as it comes from another printer.
pub struct Opening {
    body: Body,
    left: u64,
    pieces: Pieces,
    ready: Vec<u8>,
    at: usize,
}

impl Opening {
    pub fn new(body: Body, size: u64, pieces: Pieces) -> Opening {
        Opening {
            body,
            left: size,
            pieces,
            ready: Vec::new(),
            at: 0,
        }
    }
}

impl Read for Opening {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        if self.at == self.ready.len() {
            if self.left == 0 {
                return Ok(0);
            }
            let length = self.left.min(PIECE as u64);
            self.left -= length;
            self.ready.resize(length as usize + TAG, 0);
            self.body.read_exact(&mut self.ready)?;
            self.pieces
                .open(&mut self.ready, self.left == 0)
                .ok_or_else(|| io::Error::other("a piece wasn't the printer's"))?;
            self.at = 0;
        }
        let count = buffer.len().min(self.ready.len() - self.at);
        buffer[..count].copy_from_slice(&self.ready[self.at..self.at + count]);
        self.at += count;
        Ok(count)
    }
}

/// The start of an answer: the random bytes, the length of the sealed [`Has`], and that.
const LENGTH: usize = 2;

/// The start of an answer that says `said`, and what seals the pieces after it. With `last` there are none.
pub fn answer_head(secret: &Secret, purpose: Use, head: &Head, said: &Value, last: bool) -> (Vec<u8>, Pieces) {
    let (salt, mut pieces) = seal::answering(secret, purpose, head.to, head.from, &head.salt);
    let mut said = said.to_string().into_bytes();
    pieces.seal(&mut said, last);
    let mut start = salt.to_vec();
    start.extend_from_slice(&(said.len() as u16).to_be_bytes());
    start.extend_from_slice(&said);
    (start, pieces)
}

/// Read what an answer's start says, and what opens the pieces after it, if there are any. So a cut is noticed.
pub fn read_head(answer: &mut Answered, purpose: Use) -> Option<(Value, Option<Pieces>)> {
    let mut start = [0u8; SALT + LENGTH];
    answer.body.read_exact(&mut start).ok()?;
    let mut pieces = answer.opening(purpose, &start[..SALT]);
    let mut said = vec![0u8; usize::from(u16::from_be_bytes([start[SALT], start[SALT + 1]]))];
    answer.body.read_exact(&mut said).ok()?;
    let mut last = said.clone();
    if pieces.open(&mut last, true).is_some() {
        return Some((serde_json::from_slice(&last).ok()?, None));
    }
    pieces.open(&mut said, false)?;
    Some((serde_json::from_slice(&said).ok()?, Some(pieces)))
}

impl Service {
    /// Answer another printer's sealed request for an archive, which opened with `secret` and holds `ask`.
    pub fn send_release(&self, secret: &Secret, head: &Head, ask: &Value) -> Reply {
        let checksum = ask["checksum"].as_str().filter(|text| is_checksum(text)).unwrap_or("");
        let (has, file) = self.has_release(head.from, checksum);
        let last = matches!(has, Has::None | Has::Soon);
        let (start, pieces) = answer_head(secret, Use::Release, head, &has.json(), last);
        let kind = "application/octet-stream";
        match (has, file) {
            (Has::Here(size), Some((file, sending))) => {
                log(&format!("Sending a release to {}", head.from));
                let length = start.len() as u64 + sealed_length(size);
                let body = Sealing {
                    file,
                    left: size,
                    pieces,
                    ready: start,
                    at: 0,
                    looked: Instant::now(),
                    sending,
                };
                Reply::stream(200, kind, Box::new(body), length as usize)
            }
            _ => Reply::bytes(200, kind, start),
        }
    }

    fn has_release(&self, to: Id, checksum: &str) -> (Has, Option<(File, Sending)>) {
        // One that asks shares downloads itself, though this printer may not have heard so yet.
        let shared = self.sharing_with(Kind::Downloads).contains(&to);
        if !shared || checksum.is_empty() {
            return (Has::None, None);
        }
        let open = File::open(archive(checksum)).ok();
        let size = open
            .as_ref()
            .and_then(|file| file.metadata().ok())
            .filter(|found| found.is_file())
            .map_or(0, |found| found.len());
        let Some(file) = open.filter(|_| (1..=MAX_ARCHIVE).contains(&size)) else {
            let inner = self.lock();
            let downloading = inner
                .downloading
                .as_ref()
                .is_some_and(|(known, since)| known == checksum && since.elapsed() < clock::seconds(DOWNLOADING));
            return (if downloading { Has::Soon } else { Has::None }, None);
        };
        if !self.own.idle() {
            return (Has::None, None);
        }
        let mut inner = self.lock();
        if inner.sending {
            return (Has::Soon, None);
        }
        inner.sending = true;
        (Has::Here(size), Some((file, Sending(self.handle()))))
    }

    /// Ask a printer for an archive.
    fn ask_release(&self, id: Id, checksum: &str) -> Option<(Has, Option<Opening>)> {
        let ask = json!({"checksum": checksum});
        let mut answer = self.request_stream(id, Use::Release, "release", &ask, PRINTER_WAIT)?;
        let (said, pieces) = read_head(&mut answer, Use::Release)?;
        let has = Has::parse(&said)?;
        match (has, pieces) {
            (Has::Here(size), Some(pieces)) => Some((has, Some(Opening::new(answer.body, size, pieces)))),
            (Has::Here(_), None) => None,
            _ => Some((has, None)),
        }
    }

    /// Answer the updater: 200 and the archive, 202 while a paired printer downloads it, or 404. `X-VO-Keep` says that
    /// a paired printer may want it from this one, and `X-VO-From` is the name of the one it comes from, as JSON.
    pub fn release(&self, checksum: &str) -> Reply {
        if !is_checksum(checksum) {
            return Reply::json(404, &json!({"message": "Not found."}));
        }
        let sharing = self.sharing_with(Kind::Downloads);
        let keep = |reply: Reply| match sharing.is_empty() {
            true => reply,
            false => reply.header("X-VO-Keep", "1"),
        };
        let until = Instant::now() + ANSWER;
        let mut soon = false;
        let online = |id: &&Id| self.lock().peers.get(id).is_some_and(|peer| peer.online());
        for id in sharing.iter().filter(online) {
            if Instant::now() + PRINTER_WAIT > until {
                break;
            }
            match self.ask_release(*id, checksum) {
                Some((Has::Here(size), Some(archive))) => {
                    log(&format!("Copying a release from {id}"));
                    let name = self
                        .lock()
                        .book
                        .known()
                        .and_then(|group| Some(group.printer(*id)?.name.clone()));
                    let reply = Reply::stream(200, "application/gzip", Box::new(archive), size as usize);
                    return keep(reply.header("X-VO-From", &pyjson::dumps(&json!(name.unwrap_or_default()))));
                }
                Some((Has::Soon, _)) => soon = true,
                _ => {}
            }
        }
        if soon {
            return keep(Reply::json(
                202,
                &json!({"message": "A paired printer is downloading it."}),
            ));
        }
        // The updater now downloads it, and the others wait for that.
        self.lock().downloading = Some((checksum.to_string(), Instant::now()));
        keep(Reply::json(404, &json!({"message": "No paired printer has it."})))
    }

    /// See to the releases here, and return what the others are told of them.
    pub fn look_at_releases(&self) -> Value {
        // Without a printer's folders.
        #[cfg(test)]
        if self.web.net.is_some() {
            return Value::Null;
        }
        self.heard_releases();
        self.check_release();
        self.tidy_releases();
        known()
    }

    /// Take the paired printers' word of a release: one on this printer's feed that it hasn't seen is asked about.
    fn heard_releases(&self) {
        let sharing = self.sharing_with(Kind::Downloads);
        let told: Vec<Value> = {
            let inner = self.lock();
            let told = sharing.iter().filter_map(|id| inner.peers.get(id));
            told.map(|peer| peer.told.release.clone())
                .filter(Value::is_object)
                .collect()
        };
        if told.is_empty() {
            return;
        }
        let own = known();
        for checksum in [&own["latest"], &own["installed"]]
            .iter()
            .filter_map(|own| own.as_str())
        {
            self.carrier.release_asked(checksum);
        }
        let same_feed = told.iter().filter(|told| told["feed"] == own["feed"]);
        let latest = same_feed.filter_map(|told| told["latest"].as_str());
        for latest in latest.filter(|text| is_checksum(text)) {
            if !self.carrier.knows_release(latest) {
                self.lock().ask_github = Some(latest.to_string());
            }
        }
    }

    /// Have vo-status ask GitHub about a release a paired printer saw, unless a print runs or is paused. Tried again
    /// later when it can't now.
    fn check_release(&self) {
        let Some(checksum) = self.lock().ask_github.clone() else {
            return;
        };
        if !self.own.idle() {
            return;
        }
        let asked = self.web.post_local(
            &format!("{}/api/check-now", net::local(STATUS_SERVICE)),
            &[("X-Valve-Oil", "status")],
            &json!({}),
            Duration::from_secs(20),
        );
        if !matches!(asked, Ok(_) | Err(super::web::Error::Status(202, _))) {
            return;
        }
        log("Checking for a release a paired printer saw");
        self.carrier.release_asked(&checksum);
        self.lock().ask_github.take_if(|waiting| *waiting == checksum);
    }

    /// Delete the kept archive once nobody needs it: every printer that shares downloads has the release, none does, it
    /// is a week old, or the storage is getting full.
    fn tidy_releases(&self) {
        let Some(checksum) = kept() else {
            return;
        };
        let path = archive(&checksum);
        let sharing = self.sharing_with(Kind::Downloads);
        let needed = {
            let inner = self.lock();
            if inner.sending {
                return;
            }
            sharing.iter().any(|id| {
                let peer = inner.peers.get(id);
                peer.is_none_or(|peer| peer.told.release["installed"] != *checksum)
            })
        };
        let old = std::fs::metadata(&path)
            .and_then(|found| found.modified())
            .is_ok_and(|made| SystemTime::now().duration_since(made).is_ok_and(|age| age > KEEP));
        let full = free_space(&host(KEPT)).is_some_and(|free| free < FREE);
        if !needed || old || full {
            match std::fs::remove_file(&path) {
                Ok(()) => log("Deleted the release kept for the paired printers"),
                Err(error) => log(&format!("Couldn't delete {}: {error}", path.display())),
            }
        }
    }
}

/// The start of a printer's answer about an archive.
pub struct Answered {
    pub body: Body,
    pub secret: Secret,
    pub from: Id,
    pub to: Id,
    pub salt: [u8; SALT],
}

impl Answered {
    fn opening(&self, purpose: Use, salt: &[u8]) -> Pieces {
        seal::answered(&self.secret, purpose, self.from, self.to, &self.salt, salt)
    }
}
