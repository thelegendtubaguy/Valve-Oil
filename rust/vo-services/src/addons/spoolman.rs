//! Where spools are kept, set from Valve Oil UI: in the printer's spool library, on a Spoolman server, or nowhere. A
//! server's address is checked to reach a Spoolman and written into the one file Moonraker read it from. Without one, the
//! `[spoolman]` section is removed and `spool_library.json` says whether Moonraker loads the library. Moonraker is then
//! restarted while the printer is idle. It restarts in its own process, so only its answers tell whether it took the
//! change; what was there before is put back only when Moonraker kept answering as before, or refused the restart.

use std::fs;
use std::io::{self, Write};
use std::net::SocketAddr;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::{mpsc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime};

use serde_json::{json, Map, Value};
use vo_common::{clock, files, jobs, net, paths, pytext};
use vo_moonraker::http::Error as HttpError;

use super::{busy_state, log, moonraker, web, Refusal, MAX_SERVER_URL, MOONRAKER_PRINT_STATS};

const MOONRAKER_CONF: &str = "/home/qidi/printer_data/config/moonraker.conf";
/// Whether Moonraker loads the spool library when it has no `[spoolman]`: `{"enabled": true|false}`. Missing or
/// unreadable means it does.
const LIBRARY_CHOICE: &str = "/home/qidi/printer_data/valve_oil/spool_library.json";
/// Moonraker's component for the spool library (`installer/runtime/`).
const LIBRARY_COMPONENT: &str = "vo_spool_library";
const LOOKUP_SECONDS: Duration = Duration::from_secs(3);
const PROBE_SECONDS: Duration = Duration::from_secs(3);
// Valve Oil UI waits SPOOLMAN_SAVE_SECONDS (90 s) for a save. The probe (at most about 15 s), the Moonraker reads
// (2 s each), and the restart wait stay well under it, so a save the page gave up on doesn't go through afterwards.
const RESTART_SECONDS: f64 = 30.0;
const MOONRAKER_READ: Duration = Duration::from_secs(2);
/// How long the address the page is shown stays kept while Moonraker's configuration files stay the same. Moonraker
/// reads them only when it starts, so the address changes with a restart after an edit.
const SAVED_KEPT_SECONDS: f64 = 60.0;
const ENTER: &str = "Enter an HTTP or HTTPS address without credentials, a query, or a fragment.";
const BUSY: &str = "Where spools are kept can be changed only while the printer is idle.";

/// Where spools are kept, as a save names it: `"printer"`, a Spoolman server's address, or null.
#[derive(Debug, PartialEq, Eq)]
pub enum Place {
    Printer,
    Server(String),
    Off,
}

impl Place {
    fn new(server: Option<String>, library: bool) -> Place {
        match server {
            Some(server) => Place::Server(server),
            None if library => Place::Printer,
            None => Place::Off,
        }
    }

    fn server(&self) -> Option<&str> {
        match self {
            Place::Server(server) => Some(server),
            _ => None,
        }
    }

    /// `keeps` for the page.
    fn name(&self) -> &'static str {
        match self {
            Place::Printer => "printer",
            Place::Server(_) => "spoolman",
            Place::Off => "off",
        }
    }
}

/// An address as given, split as `urllib.parse.urlsplit` splits one this module accepts.
struct Address {
    https: bool,
    /// The host as written, with brackets around an IPv6 address.
    host: String,
    port: Option<u16>,
    /// The port as written, kept in the address.
    port_text: Option<String>,
    path: String,
}

impl Address {
    /// `url.hostname`: lower-case, without brackets.
    fn hostname(&self) -> String {
        self.host
            .trim_start_matches('[')
            .trim_end_matches(']')
            .to_ascii_lowercase()
    }

    /// `url.geturl().rstrip("/")`.
    fn text(&self) -> String {
        let scheme = if self.https { "https" } else { "http" };
        let port = self
            .port_text
            .as_ref()
            .map(|port| format!(":{port}"))
            .unwrap_or_default();
        format!("{scheme}://{}{port}{}", self.host, self.path)
            .trim_end_matches('/')
            .to_string()
    }
}

/// An address the page may save: `http` or `https`, a host name or a bracketed IPv6 address, a port, and a plain path.
fn parse(text: &str) -> Result<Address, Refusal> {
    let enter = || Refusal::status(400, ENTER);
    let lower = text.get(..8).unwrap_or(text).to_ascii_lowercase();
    let (https, rest) = if lower.starts_with("https://") {
        (true, &text[8..])
    } else if lower.starts_with("http://") {
        (false, &text[7..])
    } else {
        return Err(enter());
    };
    let host_end = if rest.starts_with('[') {
        let close = rest.find(']').ok_or_else(enter)?;
        let inside = &rest[1..close];
        if inside.is_empty()
            || !inside
                .bytes()
                .all(|byte| byte.is_ascii_hexdigit() || byte == b':' || byte == b'.')
        {
            return Err(enter());
        }
        close + 1
    } else {
        rest.bytes()
            .position(|byte| !(byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-')))
            .unwrap_or(rest.len())
    };
    if host_end == 0 {
        return Err(enter());
    }
    let (host, mut rest) = rest.split_at(host_end);
    let mut port_text = None;
    if let Some(after) = rest.strip_prefix(':') {
        let digits = after.bytes().take_while(u8::is_ascii_digit).count();
        if digits == 0 {
            return Err(enter());
        }
        port_text = Some(after[..digits].to_string());
        rest = &after[digits..];
    }
    if !rest.is_empty()
        && !(rest.starts_with('/')
            && rest
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'~' | b'/' | b'-')))
    {
        return Err(enter());
    }
    let port = match &port_text {
        None => None,
        Some(digits) => {
            let significant = digits.trim_start_matches('0');
            match significant.parse::<u32>() {
                _ if significant.is_empty() => Some(0),
                Ok(port) if significant.len() <= 5 && port <= 65535 => Some(port as u16),
                _ => return Err(Refusal::status(400, "Invalid Spoolman address.")),
            }
        }
    };
    Ok(Address {
        https,
        host: host.to_string(),
        port,
        port_text,
        path: rest.to_string(),
    })
}

/// A new address, as it is saved: checked, and without a trailing slash. A saved one may lack its `http://`.
fn address(value: &Value, saved: bool) -> Result<String, Refusal> {
    let Some(text) = value.as_str() else {
        return Err(Refusal::status(400, ENTER));
    };
    let text = if saved && !text.contains("://") {
        format!("http://{}", pytext::strip(text))
    } else {
        text.to_string()
    };
    if text.chars().count() > MAX_SERVER_URL {
        return Err(Refusal::status(400, ENTER));
    }
    let address = parse(pytext::strip(&text))?;
    if address.port == Some(0) || address.path.split('/').any(|part| part == "." || part == "..") {
        return Err(Refusal::status(400, "Invalid Spoolman address."));
    }
    Ok(address.text())
}

/// A saved `server` value as shown and compared. One set up by hand that a new address couldn't be, such as one with
/// credentials, is kept as written, so the page still loads and can replace it.
fn saved_address(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(text)) => address(&json!(text), true).unwrap_or_else(|_| pytext::strip(text).to_string()),
        _ => String::new(),
    }
}

/// The first two addresses of a lookup, which may wait 5 s for each nameserver; a lookup that takes longer than its
/// limit fails.
fn lookup(host: &str, port: u16) -> io::Result<Vec<SocketAddr>> {
    let (sender, receiver) = mpsc::channel();
    let (host, owned) = (host.to_string(), host.to_string());
    thread::spawn(move || {
        let _ = sender.send(net::resolve(&host, port));
    });
    match receiver.recv_timeout(LOOKUP_SECONDS) {
        Ok(Ok(addresses)) if !addresses.is_empty() => Ok(addresses.into_iter().take(2).collect()),
        _ => Err(io::Error::other(format!("Couldn't resolve {owned}"))),
    }
}

/// Whether `server` answers Spoolman's fixed, read-only info endpoint as Spoolman. Credentials, redirects, and its
/// answer never reach the client.
fn check_spoolman(server: &str) -> Result<(), Refusal> {
    let unreachable = || Refusal::status(502, "The printer couldn't reach Spoolman at that address.");
    let address = parse(server).map_err(|_| unreachable())?;
    let hostname = address.hostname();
    let default = if address.https { 443 } else { 80 };
    let port = address.port.unwrap_or(default);
    let addresses = lookup(&hostname, port).map_err(|_| unreachable())?;
    let host = if hostname.contains(':') {
        format!("[{hostname}]")
    } else {
        hostname
    };
    let authority = if port == default {
        host
    } else {
        format!("{host}:{port}")
    };
    let scheme = if address.https { "https" } else { "http" };
    let url = format!("{scheme}://{authority}{}/api/v1/info", address.path);
    let info = web::get_info(&url, addresses, PROBE_SECONDS).map_err(|_| unreachable())?;
    match info {
        Value::Object(info)
            if info.get("version").is_some_and(Value::is_string)
                && info.get("db_type").is_some_and(Value::is_string) =>
        {
            Ok(())
        }
        _ => Err(unreachable()),
    }
}

/// Moonraker's configuration, if it has the shape this reads.
fn config() -> Result<Value, Refusal> {
    let refused = || Refusal::status(503, "Couldn't read Moonraker's configuration.");
    let answer = moonraker()
        .get_json("/server/config", MOONRAKER_READ)
        .map_err(|_| refused())?;
    let config = answer.get("result").ok_or_else(refused)?;
    let files = config.get("files").and_then(Value::as_array);
    let well_formed = config.get("orig").is_some_and(Value::is_object)
        && files.is_some_and(|files| {
            !files.is_empty()
                && files.iter().all(|entry| {
                    entry.get("filename").is_some_and(Value::is_string)
                        && entry.get("sections").is_some_and(Value::is_array)
                })
        })
        && config["orig"].get("spoolman").is_none_or(Value::is_object);
    if well_formed {
        Ok(config.clone())
    } else {
        Err(refused())
    }
}

fn saved(config: &Value) -> Option<String> {
    config["orig"]
        .get("spoolman")
        .map(|section| saved_address(section.get("server")))
}

/// Whether the library keeps the spools while Moonraker has no `[spoolman]`.
fn library_chosen() -> bool {
    jobs::read_json(&paths::host(LIBRARY_CHOICE), 4096)
        .is_none_or(|choice| choice.get("enabled") != Some(&json!(false)))
}

/// Whether Moonraker runs with the spool library.
fn library_loaded() -> Result<bool, HttpError> {
    let answer = moonraker().get_json("/server/info", MOONRAKER_READ)?;
    Ok(answer["result"]["components"]
        .as_array()
        .is_some_and(|components| components.contains(&json!(LIBRARY_COMPONENT))))
}

/// Whether the printer is printing or calibrating. An answer without both states counts as busy, so Moonraker is
/// never restarted on it.
fn busy() -> bool {
    let Ok(answer) = moonraker().get_json(MOONRAKER_PRINT_STATS, MOONRAKER_READ) else {
        return true;
    };
    let status = &answer["result"]["status"];
    if status["print_stats"]["state"].is_string() && status["idle_timeout"]["state"].is_string() {
        busy_state(status)
    } else {
        true
    }
}

/// The configuration files Moonraker named, with their modification times.
type FileTimes = Vec<(PathBuf, Option<SystemTime>)>;

/// The address from Moonraker's configuration as last read for the page, when, and its files' times then.
static SAVED: Mutex<Option<(Instant, FileTimes, Option<String>)>> = Mutex::new(None);

fn file_times(config: &Value) -> FileTimes {
    let folder = paths::host(MOONRAKER_CONF)
        .parent()
        .map_or_else(|| PathBuf::from("/"), Path::to_path_buf);
    config["files"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|entry| entry["filename"].as_str())
        .map(|name| {
            let path = folder.join(name);
            let modified = fs::metadata(&path).and_then(|info| info.modified()).ok();
            (path, modified)
        })
        .collect()
}

/// The saved address, from the last read of Moonraker's whole configuration while it is recent and its files are
/// unchanged, as the page asks every few seconds.
fn saved_now() -> Result<Option<String>, Refusal> {
    {
        let kept = SAVED.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some((at, times, server)) = kept.as_ref() {
            let unchanged = times
                .iter()
                .all(|(path, modified)| fs::metadata(path).and_then(|info| info.modified()).ok() == *modified);
            if unchanged && at.elapsed() < clock::seconds(SAVED_KEPT_SECONDS) {
                return Ok(server.clone());
            }
        }
    }
    let config = self::config()?;
    let server = saved(&config);
    *SAVED.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) =
        Some((Instant::now(), file_times(&config), server.clone()));
    Ok(server)
}

fn forget_saved() {
    *SAVED.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = None;
}

/// [`busy`] as the page is shown it, from a print state read at most a moment ago.
fn shown_busy() -> bool {
    match super::shown_print_state() {
        Some(status) if status["print_stats"]["state"].is_string() && status["idle_timeout"]["state"].is_string() => {
            busy_state(&status)
        }
        _ => true,
    }
}

/// `{"keeps", "server", "connected", "printer_busy"}` for the page.
pub fn status(config: Option<Value>) -> Result<Value, Refusal> {
    let server = match config {
        Some(config) => saved(&config),
        None => saved_now()?,
    };
    let mut connected = false;
    if server.as_deref().is_some_and(|server| !server.is_empty()) {
        if let Ok(answer) = moonraker().get_json("/server/spoolman/status", MOONRAKER_READ) {
            connected = answer["result"].get("spoolman_connected") == Some(&json!(true));
        }
    }
    let place = Place::new(server, library_chosen());
    Ok(json!({
        "keeps": place.name(),
        "server": place.server(),
        "connected": connected,
        "printer_busy": shown_busy(),
    }))
}

/// The one file to change: moonraker.conf, or the single file it includes with the spoolman section, inside the config
/// folder and not a link. The folders above may be links.
fn config_file(config: &Value) -> Result<PathBuf, Refusal> {
    let refused = || Refusal::conflict("Couldn't identify a single Spoolman configuration file to change safely.");
    let files = config["files"].as_array().ok_or_else(refused)?;
    let name = |entry: &Value| entry["filename"].as_str().unwrap_or("").to_string();
    let with_section: Vec<String> = files
        .iter()
        .filter(|entry| {
            entry["sections"]
                .as_array()
                .is_some_and(|sections| sections.contains(&json!("spoolman")))
        })
        .map(name)
        .collect();
    let conf = paths::host(MOONRAKER_CONF);
    if with_section.len() > 1 || files.first().map(name).as_deref() != Some("moonraker.conf") {
        return Err(refused());
    }
    let folder = conf.parent().unwrap_or(Path::new("/")).to_path_buf();
    let path = with_section.first().map_or(conf.clone(), |file| folder.join(file));
    let inside = match (fs::canonicalize(&folder), fs::canonicalize(&path)) {
        (Ok(folder), Ok(file)) => file != folder && file.starts_with(&folder),
        _ => false,
    };
    let link = fs::symlink_metadata(&path).is_ok_and(|metadata| metadata.file_type().is_symlink());
    if inside && path.is_file() && !link {
        Ok(path)
    } else {
        Err(refused())
    }
}

/// A line of `text` and where it starts, split at `\n` only, as `^` and `$` in a multi-line pattern see lines.
fn lines(text: &str) -> impl Iterator<Item = (usize, &str)> {
    let mut start = 0;
    text.split('\n').map(move |line| {
        let at = start;
        start += line.len() + 1;
        (at, line)
    })
}

/// A section header line: `[name]` after spaces or tabs, the rest of the line up to a `\r` its end. Its name and where
/// the header ends.
fn section_header(line: &str) -> Option<(&str, usize)> {
    let indent = line.len() - line.trim_start_matches([' ', '\t']).len();
    let rest = line[indent..].strip_prefix('[')?;
    let close = rest.find([']', '\r'])?;
    if close == 0 || rest.as_bytes()[close] != b']' {
        return None;
    }
    let end = line.find('\r').unwrap_or(line.len());
    Some((&rest[..close], end))
}

/// A `server` option line, `server: value` or `server = value` with an optional `#` or `;` comment: where its value is.
fn server_option(line: &str) -> Option<(usize, usize)> {
    let skip = |text: &str, at: usize| at + text[at..].len() - text[at..].trim_start_matches([' ', '\t']).len();
    let at = skip(line, 0);
    if !line.get(at..at + 6)?.eq_ignore_ascii_case("server") {
        return None;
    }
    let at = skip(line, at + 6);
    if !matches!(line.as_bytes().get(at), Some(b':' | b'=')) {
        return None;
    }
    let start = skip(line, at + 1);
    let length =
        line[start..].find(|character: char| pytext::is_space(character) || character == ';' || character == '#');
    let end = start + length.unwrap_or(line.len() - start);
    if end == start {
        return None;
    }
    let mut at = skip(line, end);
    if matches!(line.as_bytes().get(at), Some(b';' | b'#')) {
        at += line[at..].find('\r').unwrap_or(line.len() - at);
    }
    if line[at..].strip_prefix('\r').unwrap_or(&line[at..]).is_empty() {
        Some((start, end))
    } else {
        None
    }
}

/// Where the section between `start`, its header, and `end`, the next one, stops: after its last option. Blank lines and
/// comments after that stay, as they may describe the next section. The blank line above the section goes with it when
/// another follows, so choosing a server and going back leaves no blank lines behind.
fn section_span(text: &str, start: usize, end: usize) -> (usize, usize) {
    let last = lines(&text[start..end])
        .filter(|(_, line)| !line.trim().is_empty() && !line.trim_start().starts_with(['#', ';']))
        .last()
        .map_or(end, |(at, line)| (start + at + line.len() + 1).min(end));
    let above = text[..start].strip_suffix('\n').unwrap_or("");
    let blank = above.rfind('\n').map_or(0, |at| at + 1);
    let next = &text[last..];
    if start > 0 && above[blank..].trim().is_empty() && next.split('\n').next().unwrap_or("").trim().is_empty() {
        (blank, last)
    } else {
        (start, last)
    }
}

/// `text` with the address set or, without `server`, the `[spoolman]` section removed. An address goes in a new section
/// when there was none, or in place of the one `server` option of the one spoolman section. That section is changed or
/// removed only while it still holds `previous`.
fn edit(text: &str, server: Option<&str>, previous: Option<&str>) -> Result<String, Refusal> {
    let headers: Vec<(usize, &str, usize)> = lines(text)
        .filter_map(|(at, line)| section_header(line).map(|(name, end)| (at, name, at + end)))
        .collect();
    let spools: Vec<usize> = (0..headers.len())
        .filter(|index| headers[*index].1 == "spoolman")
        .collect();
    match (previous, spools.as_slice()) {
        (None, []) => {
            let Some(server) = server else {
                return Ok(text.to_string());
            };
            let newline = if text.contains("\r\n") { "\r\n" } else { "\n" };
            let separator = if text.ends_with(newline) {
                newline.to_string()
            } else {
                newline.repeat(2)
            };
            return Ok(format!("{text}{separator}[spoolman]{newline}server: {server}{newline}"));
        }
        (Some(previous), [index]) => {
            let start = headers[*index].2;
            let end = headers.get(index + 1).map_or(text.len(), |header| header.0);
            let section = &text[start..end];
            let options: Vec<(usize, usize)> = lines(section)
                .filter_map(|(at, line)| server_option(line).map(|(from, to)| (at + from, at + to)))
                .collect();
            let held = match options.as_slice() {
                // A section with no address, which only its removal can change.
                [] => Some(String::new()),
                [(from, to)] => Some(saved_address(Some(&json!(&section[*from..*to])))),
                _ => None,
            };
            if held.as_deref() == Some(previous) {
                match (server, options.first()) {
                    (Some(server), Some((from, to))) => {
                        return Ok(format!("{}{server}{}", &text[..start + from], &text[start + to..]));
                    }
                    (Some(_), None) => {}
                    (None, _) => {
                        let (from, to) = section_span(text, headers[*index].0, end);
                        return Ok(format!("{}{}", &text[..from], &text[to..]));
                    }
                }
            }
        }
        _ => {}
    }
    Err(Refusal::conflict(
        "Spoolman's configuration changed on disk. Reload Moonraker's configuration before trying again.",
    ))
}

/// Replace `path` with `bytes` in one rename, keeping its mode.
fn replace(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let mode = match fs::metadata(path) {
        Ok(metadata) => metadata.permissions().mode() & 0o777,
        Err(error) if error.kind() == io::ErrorKind::NotFound => 0o644,
        Err(error) => return Err(error),
    };
    let folder = path.parent().unwrap_or(Path::new("/"));
    let staged = folder.join(format!("tmp{}", std::process::id()));
    let result = (|| {
        let mut file = fs::OpenOptions::new().write(true).create_new(true).open(&staged)?;
        file.write_all(bytes)?;
        file.set_permissions(fs::Permissions::from_mode(mode))?;
        file.sync_all()?;
        fs::rename(&staged, path)?;
        files::sync_folder(path)
    })();
    let _ = fs::remove_file(&staged);
    result
}

/// What `path` holds, or None when it is missing.
fn read(path: &Path) -> io::Result<Option<Vec<u8>>> {
    match fs::read(path) {
        Ok(bytes) => Ok(Some(bytes)),
        Err(error) if error.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// A file a save changes, and what it held before.
struct Change {
    path: PathBuf,
    original: Option<Vec<u8>>,
    updated: Vec<u8>,
}

impl Change {
    /// Undo only the change made here: a file someone else changed since stays as they left it.
    fn restore(&self) -> io::Result<()> {
        if read(&self.path)?.as_ref() != Some(&self.updated) {
            return Ok(());
        }
        match &self.original {
            Some(original) => replace(&self.path, original),
            None => files::remove(&self.path),
        }
    }
}

/// Put every file back, trying each even when another fails.
fn restore(changes: &[Change]) -> Result<(), Refusal> {
    let failed = changes.iter().filter(|change| change.restore().is_err()).count();
    if failed == 0 {
        return Ok(());
    }
    Err(Refusal::status(
        500,
        "Couldn't restore Moonraker's configuration. Check it before restarting Moonraker.",
    ))
}

fn save_failed(_: io::Error) -> Refusal {
    Refusal::status(500, "Couldn't save Moonraker's configuration.")
}

/// The files that make Moonraker keep spools in `place` instead of `previous`, the saved choice first: a power cut
/// between the two leaves Moonraker on the server it had. A server turns the library back on, so removing the section
/// by hand later leaves the printer keeping spools, not an Off chosen before the server.
fn changes(config: &Value, place: &Place, previous: &Place) -> Result<Vec<Change>, Refusal> {
    let mut changes = Vec::new();
    let library = *place != Place::Off;
    if library_chosen() != library {
        let path = paths::host(LIBRARY_CHOICE);
        changes.push(Change {
            original: read(&path).map_err(save_failed)?,
            path,
            updated: json!({"enabled": library}).to_string().into_bytes(),
        });
    }
    if place.server() != previous.server() {
        let path = config_file(config)?;
        let original = fs::read_to_string(&path).map_err(save_failed)?;
        let updated = edit(&original, place.server(), previous.server())?;
        changes.push(Change {
            path,
            original: Some(original.into_bytes()),
            updated: updated.into_bytes(),
        });
    }
    Ok(changes)
}

/// The checks a save can make without the locks: the choice, the printer, and Spoolman itself.
pub fn check_request(body: &Map<String, Value>) -> Result<(Place, Place), Refusal> {
    let place = match body.get("server") {
        Some(Value::Null) => Place::Off,
        Some(Value::String(place)) if place == "printer" => Place::Printer,
        server => Place::Server(address(server.unwrap_or(&Value::Null), false)?),
    };
    let previous = match body.get("previous") {
        Some(Value::Null) => Place::Off,
        Some(Value::String(place)) if place == "printer" => Place::Printer,
        Some(Value::String(server)) => Place::Server(server.clone()),
        _ => return Err(Refusal::status(400, "Missing saved Spoolman address.")),
    };
    if busy() {
        return Err(Refusal::conflict(BUSY));
    }
    if let Some(server) = place.server() {
        check_spoolman(server)?;
    }
    Ok((place, previous))
}

/// Write the choice and restart Moonraker. Called with the add-on and installer locks held.
pub fn apply(place: &Place, previous: &Place) -> Result<Value, Refusal> {
    let applied = apply_now(place, previous);
    forget_saved();
    applied
}

fn apply_now(place: &Place, previous: &Place) -> Result<Value, Refusal> {
    let config = config()?;
    if Place::new(saved(&config), library_chosen()) != *previous {
        return Err(Refusal::conflict(
            "Where spools are kept has changed. Reload this page before trying again.",
        ));
    }
    if place == previous {
        return status(Some(config));
    }
    let changes = changes(&config, place, previous)?;
    if busy() {
        return Err(Refusal::conflict(BUSY));
    }
    for change in &changes {
        if read(&change.path).map_err(save_failed)? != change.original {
            return Err(Refusal::conflict(
                "Moonraker's configuration changed. Reload this page before trying again.",
            ));
        }
    }
    for change in &changes {
        let written = fs::create_dir_all(change.path.parent().unwrap_or(Path::new("/")))
            .and_then(|()| replace(&change.path, &change.updated));
        if let Err(error) = written {
            restore(&changes)?;
            return Err(save_failed(error));
        }
    }
    match moonraker().post_json("/server/restart", None, Duration::from_secs(3)) {
        Err(HttpError::Status(status, _)) => {
            // Moonraker answered and refused, so it still runs on the old files.
            log(&format!("Spoolman: Moonraker refused the restart ({status})"));
            restore(&changes)?;
            return Err(Refusal::status(
                503,
                "Moonraker refused to restart, so the previous setting was put back.",
            ));
        }
        Ok(answer) if answer.get("result") == Some(&json!("ok")) => {}
        // The request may have reached Moonraker even if it closed the connection before acknowledging it.
        Ok(_) => log("Spoolman: restart acknowledgement not received (OSError)"),
        Err(error) => log(&format!("Spoolman: restart acknowledgement not received ({error})")),
    }
    // Once Moonraker stops answering or has another address, it may have read the new files already, and putting the old
    // ones back would leave the two disagreeing.
    let mut answered_as_before = true;
    let deadline = Instant::now() + clock::seconds(RESTART_SECONDS);
    loop {
        match self::config() {
            Ok(config) => {
                let server = saved(&config);
                answered_as_before &= server.as_deref() == previous.server();
                if server.as_deref() == place.server() {
                    // Without a server, the configuration is the same for the library and Off.
                    let loaded = if server.is_some() { Ok(false) } else { library_loaded() };
                    match loaded {
                        Ok(loaded) if loaded == (*place == Place::Printer) => return status(Some(config)),
                        Ok(_) => {}
                        Err(_) => answered_as_before = false,
                    }
                }
            }
            Err(_) => answered_as_before = false,
        }
        if Instant::now() >= deadline {
            break;
        }
        thread::sleep(clock::seconds(0.5));
    }
    if answered_as_before {
        // Moonraker kept answering as before, so it never restarted and still runs on the old files.
        restore(&changes)?;
        return Err(Refusal::status(
            503,
            "Moonraker didn't restart, so the previous setting was put back. Check Moonraker and try again.",
        ));
    }
    log("Spoolman: Moonraker restarted but hasn't reported the new setting yet");
    Err(Refusal::status(
        503,
        "The new setting is saved, but Moonraker hasn't come back with it yet. Check Moonraker and reload this page.",
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn checked(text: &str) -> Result<String, String> {
        address(&json!(text), false).map_err(|refusal| match refusal {
            Refusal::Status(_, message) | Refusal::Conflict(message) => message,
        })
    }

    #[test]
    fn addresses_are_kept_as_written_without_a_trailing_slash() {
        assert_eq!(
            checked("HTTP://Spoolman.local:07912/a/").unwrap(),
            "http://Spoolman.local:07912/a"
        );
        assert_eq!(checked(" https://[fe80::1]:443/ ").unwrap(), "https://[fe80::1]:443");
        assert_eq!(checked("http://a").unwrap(), "http://a");
        assert_eq!(
            saved_address(Some(&json!("spoolman.local:7912"))),
            "http://spoolman.local:7912"
        );
        assert_eq!(saved_address(Some(&json!(" http://u:p@x "))), "http://u:p@x");
        assert_eq!(saved_address(Some(&json!(3))), "");
    }

    #[test]
    fn addresses_that_could_change_the_configuration_are_refused() {
        for text in [
            "file:///etc/hosts",
            "http://a:p@b",
            "http://a\n[server]",
            "http://a/#x",
            "http://a/?x",
            "http://",
            "http://a:",
            "http://[]/",
            "http://a b",
            "ftp://a",
        ] {
            assert_eq!(checked(text).unwrap_err(), ENTER, "{text}");
        }
        for text in [
            "http://a:0",
            "http://a:000",
            "http://a:65536",
            "http://a:999999",
            "http://a/./x",
            "http://a/..",
        ] {
            assert_eq!(checked(text).unwrap_err(), "Invalid Spoolman address.", "{text}");
        }
        assert_eq!(checked("http://a:0000000000080").unwrap(), "http://a:0000000000080");
    }

    #[test]
    fn a_new_section_follows_the_files_line_ends() {
        let edited = edit("[server]\r\nport: 7125\r\n", Some("http://s"), None).unwrap();
        assert_eq!(
            edited,
            "[server]\r\nport: 7125\r\n\r\n[spoolman]\r\nserver: http://s\r\n"
        );
        assert_eq!(
            edit("[server]", Some("http://s"), None).unwrap(),
            "[server]\n\n[spoolman]\nserver: http://s\n"
        );
    }

    #[test]
    fn the_server_option_changes_in_place() {
        let text = "# Keep\n[spoolman]\nserver = previous.local:7912 # keep\nsync_rate: 6\n[other]\nserver: x\n";
        let edited = edit(text, Some("http://new"), Some("http://previous.local:7912")).unwrap();
        assert_eq!(edited, text.replacen("previous.local:7912", "http://new", 1));
        let crlf = "[spoolman]\r\n  SERVER:http://a;c\r\n";
        assert_eq!(
            edit(crlf, Some("http://b"), Some("http://a")).unwrap(),
            "[spoolman]\r\n  SERVER:http://b;c\r\n"
        );
    }

    #[test]
    fn removing_the_section_undoes_adding_it() {
        for text in ["[server]\nport: 7125\n", "[server]\r\nport: 7125\r\n", "[server]\n\n"] {
            let added = edit(text, Some("http://s"), None).unwrap();
            assert_eq!(edit(&added, None, Some("http://s")).unwrap(), text);
        }
    }

    #[test]
    fn removing_the_section_takes_its_options_and_keeps_the_rest() {
        let text = "[server]\r\n\r\n# Above\r\n[spoolman] # mine\r\n# sync\r\nsync_rate: 6\r\nserver: http://a\r\nlist:\r\n  one\r\n\r\n# The timelapse\r\n[timelapse]\r\nserver: x\r\n";
        assert_eq!(
            edit(text, None, Some("http://a")).unwrap(),
            "[server]\r\n\r\n# Above\r\n\r\n# The timelapse\r\n[timelapse]\r\nserver: x\r\n"
        );
        assert_eq!(
            edit("[spoolman]\nserver: http://a", None, Some("http://a")).unwrap(),
            ""
        );
        assert_eq!(
            edit("[a]\n[spoolman]\nserver:\n[b]\n", None, Some("")).unwrap(),
            "[a]\n[b]\n"
        );
    }

    #[test]
    fn an_unexpected_file_is_never_overwritten() {
        for (text, previous) in [
            ("[spoolman]\nserver: http://a\n", None),
            ("[spoolman]\nserver: http://a\nserver: http://a\n", Some("http://a")),
            ("[spoolman]\nserver: http://a\n[spoolman]\n", Some("http://a")),
            ("[spoolman]\nserver: http://other\n", Some("http://a")),
            ("[server]\n", Some("http://a")),
            ("[spoolman]\nserver: http://a x\n", Some("http://a")),
        ] {
            assert!(edit(text, Some("http://b"), previous).is_err(), "{text}");
            if previous.is_some() {
                assert!(edit(text, None, previous).is_err(), "{text}");
            }
        }
    }
}
