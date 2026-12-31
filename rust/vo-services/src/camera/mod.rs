//! `vo-services camera`: the printer's camera for Valve Oil UI's settings, and its zoom (vo-camera.service).
//!
//! systemd listens on 127.0.0.1:7141 (vo-camera.socket) and starts the service on the first request. It exits after
//! [`EXIT_AFTER`] without a request or a viewer.
//!
//! nginx proxies `/vo-camera/` to it once Moonraker authorizes the client:
//!
//! - `GET /api/state`: what the camera can do, and how it is set.
//! - `POST /api/control` (`id`, `value`) sets a picture control at once and saves it in `crowsnest.conf`, where crowsnest
//!   sets it again whenever it starts. `POST /api/reset` puts back the camera's own values for those saved.
//! - `POST /api/stream` (`size`, `fps`) saves them and restarts crowsnest, only between prints.
//! - `POST /api/zoom` (`factor`, `x`, `y`).
//!
//! While zoomed in, nginx also sends the camera's viewers here instead of to its streamer: `GET /?action=stream` and
//! `/?action=snapshot` answer as the streamer does, cropped ([`crop`]). A viewer nginx can't serve from here gets the
//! whole picture from the streamer.
//!
//! Moonraker's timelapse takes its frames here (installer/system/vo_moonraker_fixes.py), zoomed in or not. ustreamer
//! captures about a frame a second while nobody streams, and its snapshot is the last of those.
//! `GET /?action=snapshot&fresh=1` wakes the camera and answers with a frame captured after the request.
//! `GET /?action=wake` wakes it for a frame about to be asked for, where the toolhead won't stay long.

mod conf;
mod crop;
mod device;
mod feed;
mod zoom;

use std::io;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::paths::host;
use vo_common::signals::Stop;
use vo_common::{clock, files, listen, notify};
use vo_http::{ActionCheck, Reply, Request, Server};

use crate::addons::{busy_state, moonraker, MOONRAKER_PRINT_STATS};
use conf::Conf;
use device::Control;
use feed::Feed;
use zoom::Zoom;

const LISTEN: &str = "127.0.0.1:7141";
const CONF: &str = "/home/qidi/printer_data/config/crowsnest.conf";
/// `ZOOM_FILE` in installer/runtime/camera_service.py.
const ZOOM: &str = "/home/qidi/printer_data/valve_oil/camera_zoom.json";
/// The printer's own camera: what `/webcam/` serves.
const PORT: &str = "8080";
const FRAME_RATES: [u32; 5] = [5, 10, 15, 20, 30];
const EXIT_AFTER: f64 = 60.0;
const TICK: f64 = 1.0;
const MOONRAKER_READ: Duration = Duration::from_secs(2);
/// How long the camera may take to stream again after crowsnest restarts.
const RESTART_SECONDS: f64 = 25.0;
const ACTION_CHECK: ActionCheck = ActionCheck {
    service: "camera",
    max_body: 4096,
    refuse_transfer_encoding: false,
    bad_length_status: 400,
};

/// A status, a code the page words in its own language, and the same in English.
type Refusal = (u16, &'static str, &'static str);
type Answer = Result<Value, Refusal>;

const NO_CAMERA: Refusal = (404, "camera", "The printer's camera isn't connected.");
const WRONG: Refusal = (400, "value", "The camera doesn't take this value.");
const UNSAVED: Refusal = (500, "save", "The camera's settings couldn't be saved.");
const REFUSED: Refusal = (502, "refused", "The camera didn't take the setting.");
const BUSY: Refusal = (
    409,
    "busy",
    "The resolution and frame rate can be changed only while the printer is idle.",
);
const TIMELAPSE: Refusal = (
    409,
    "timelapse",
    "The zoom can't be changed while a print with a timelapse runs.",
);
const RESTART: Refusal = (
    503,
    "restart",
    "The camera didn't start with the new settings, so the earlier ones were put back.",
);

struct Service {
    feed: Arc<Feed>,
    /// One change at a time.
    changing: Mutex<()>,
    /// Requests being answered, viewers included, and when the last one was.
    requests: AtomicUsize,
    last: Mutex<Instant>,
    conf: PathBuf,
    zoom: PathBuf,
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("usage: vo-services camera");
        return 2;
    }
    let stop = match Stop::install() {
        Ok(stop) => stop,
        Err(error) => {
            eprintln!("cannot catch signals: {error}");
            return 1;
        }
    };
    let server = match listen::tcp(&*vo_common::net::local(LISTEN)).and_then(Server::listening) {
        Ok(server) => server,
        Err(error) => {
            eprintln!("cannot listen on {LISTEN}: {error}");
            return 1;
        }
    };
    let zoom = host(ZOOM);
    let service = Arc::new(Service {
        feed: Arc::new(Feed::new(zoom::read(&zoom))),
        changing: Mutex::new(()),
        requests: AtomicUsize::new(0),
        last: Mutex::new(Instant::now()),
        conf: host(CONF),
        zoom,
    });
    let answering = Arc::clone(&service);
    std::thread::spawn(move || server.serve(move |request| answering.answer(request)));
    println!("listening on {LISTEN}");
    notify::ready();
    while !stop.wait(clock::seconds(TICK)) {
        let last = *service.last.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if service.requests.load(Ordering::SeqCst) == 0 && last.elapsed() >= clock::seconds(EXIT_AFTER) {
            println!("nothing to do; exiting until the next request");
            return 0;
        }
    }
    0
}

/// The print state, None when Moonraker doesn't answer.
fn print_state() -> Option<Value> {
    let answer = moonraker().get_json(MOONRAKER_PRINT_STATS, MOONRAKER_READ).ok()?;
    Some(answer["result"]["status"].clone())
}

/// A Moonraker that doesn't answer counts as a print, too.
fn ensure_no_print() -> Result<(), Refusal> {
    match print_state() {
        Some(state) if !busy_state(&state) => Ok(()),
        _ => Err(BUSY),
    }
}

/// Whether a print is on, running or paused, whose timelapse needs every frame in one size.
fn timelapse_runs(state: Option<&Value>) -> bool {
    let print =
        state.is_some_and(|state| matches!(state["print_stats"]["state"].as_str(), Some("printing" | "paused")));
    print
        && moonraker()
            .get_json("/machine/timelapse/settings", MOONRAKER_READ)
            .is_ok_and(|answer| answer["result"]["enabled"] == json!(true))
}

fn size_text((width, height): (u32, u32)) -> String {
    format!("{width}x{height}")
}

impl Service {
    fn answer(&self, mut request: Request) {
        self.requests.fetch_add(1, Ordering::SeqCst);
        match (request.method(), request.path()) {
            ("GET", "/") => self.watch(request),
            ("GET", "/api/state") => {
                let reply = self.reply(self.state());
                request.respond(reply);
            }
            ("POST", path) => {
                let path = path.to_string();
                let reply = match ACTION_CHECK.check(&mut request) {
                    Ok(body) => {
                        let _one = self.changing.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
                        match path.as_str() {
                            "/api/control" => self.reply(self.control(&body)),
                            "/api/reset" => self.reply(self.reset()),
                            "/api/stream" => self.reply(self.stream(&body)),
                            "/api/zoom" => self.reply(self.set_zoom(&body)),
                            _ => Reply::error(404, "Not found."),
                        }
                    }
                    Err(error) => error.into(),
                };
                request.respond(reply);
            }
            _ => request.respond(Reply::error(404, "Not found.")),
        }
        *self.last.lock().unwrap_or_else(|poisoned| poisoned.into_inner()) = Instant::now();
        self.requests.fetch_sub(1, Ordering::SeqCst);
    }

    fn reply(&self, answer: Answer) -> Reply {
        match answer {
            Ok(value) => Reply::json(200, &value),
            Err((status, code, message)) => Reply::json(status, &json!({"error": message, "code": code})),
        }
    }

    /// The camera as its streamer serves it, cropped. 502 has nginx answer from the streamer itself.
    fn watch(&self, request: Request) {
        let asks = |pair: &str| {
            request
                .query()
                .is_some_and(|query| query.split('&').any(|asked| asked == pair))
        };
        if asks("action=wake") {
            self.feed.wake();
            return request.respond(Reply::empty(204));
        }
        if !asks("action=stream") {
            let taken = match asks("fresh=1") {
                true => self.feed.fresh(),
                false => self.feed.still(),
            };
            return request.respond(match taken {
                Ok(picture) => Reply::bytes(200, "image/jpeg", picture.to_vec())
                    .header("Cache-Control", "no-store")
                    .header("Access-Control-Allow-Origin", "*"),
                Err(_) => Reply::error(502, NO_CAMERA.2),
            });
        }
        let mut client = request.into_writer();
        // An error means the viewer left or the camera stopped, and the connection closes either way.
        let _ = self.feed.stream(&mut Sent {
            client: &mut client,
            any: false,
        });
    }

    fn read_conf(&self) -> Result<Conf, Refusal> {
        std::fs::read_to_string(&self.conf)
            .ok()
            .and_then(|text| Conf::parse(&text, PORT))
            .ok_or(NO_CAMERA)
    }

    fn write_conf(&self, text: &str) -> Result<(), Refusal> {
        files::replace(&self.conf, text.as_bytes(), 0o644).map_err(|_| UNSAVED)
    }

    fn camera(&self) -> Result<(Conf, String, Vec<Control>), Refusal> {
        let conf = self.read_conf()?;
        let device = conf.get("device").unwrap_or("").to_string();
        // crowsnest.conf names a printer path, which the tests move.
        if device.is_empty() || !host(&device).exists() {
            return Err(NO_CAMERA);
        }
        let controls = device::controls(&device).map_err(|_| NO_CAMERA)?;
        Ok((conf, device, controls))
    }

    fn state(&self) -> Answer {
        let zoom = self.feed.zoom();
        let (conf, device, controls) = match self.camera() {
            Ok(camera) => camera,
            Err(_) => return Ok(json!({"camera": null})),
        };
        let sizes = device::sizes(&device).unwrap_or_default();
        let saved = conf.controls();
        let state = print_state();
        Ok(json!({
            "camera": {
                "size": conf.get("resolution"),
                "fps": conf.get("max_fps").and_then(|fps| fps.parse::<u32>().ok()),
                "sizes": sizes.iter().map(|(size, fps)| json!({"size": size_text(*size), "fps": fps})).collect::<Vec<_>>(),
                "rates": FRAME_RATES,
            },
            "controls": controls.iter().map(Control::json).collect::<Vec<_>>(),
            "changed": controls.iter().any(|control| saved.iter().any(|(name, _)| *name == control.name)),
            "zoom": zoom.json(),
            "busy": state.as_ref().is_none_or(busy_state),
            "zoom_locked": timelapse_runs(state.as_ref()),
        }))
    }

    fn control(&self, body: &Map<String, Value>) -> Answer {
        let (mut conf, device, controls) = self.camera()?;
        let control = controls
            .iter()
            .find(|control| body.get("id") == Some(&json!(control.id)))
            .ok_or(WRONG)?;
        let value = body.get("value").and_then(|value| control.asked(value)).ok_or(WRONG)?;
        device::set(&device, &[(control.name.clone(), value)]).map_err(|_| REFUSED)?;
        let mut saved = conf.controls();
        match saved.iter_mut().find(|(name, _)| *name == control.name) {
            Some((_, old)) => *old = value.to_string(),
            None => saved.push((control.name.clone(), value.to_string())),
        }
        // crowsnest sets them in this order, and a camera takes an exposure only once it isn't automatic.
        saved.sort_by_key(|(name, _)| !name.contains("auto"));
        conf.set_controls(&saved);
        self.write_conf(&conf.text())?;
        self.state()
    }

    fn reset(&self) -> Answer {
        let (mut conf, device, controls) = self.camera()?;
        let known = |name: &str| controls.iter().find(|control| control.name == name);
        let (ours, others): (Vec<_>, Vec<_>) = conf.controls().into_iter().partition(|(name, _)| known(name).is_some());
        conf.set_controls(&others);
        self.write_conf(&conf.text())?;
        // An exposure goes back before automatic exposure takes it over.
        let mut back: Vec<(String, i64)> = ours
            .iter()
            .filter_map(|(name, _)| known(name))
            .map(|control| (control.name.clone(), control.default))
            .collect();
        back.sort_by_key(|(name, _)| name.contains("auto"));
        device::set(&device, &back).map_err(|_| REFUSED)?;
        self.state()
    }

    fn stream(&self, body: &Map<String, Value>) -> Answer {
        let (mut conf, device, _) = self.camera()?;
        let sizes = device::sizes(&device).map_err(|_| NO_CAMERA)?;
        let size = body.get("size").and_then(Value::as_str).unwrap_or("");
        let fps = body.get("fps").and_then(Value::as_u64).unwrap_or(0);
        let most = sizes
            .iter()
            .find(|(known, _)| size_text(*known) == size)
            .ok_or(WRONG)?
            .1;
        if fps == 0 || fps > u64::from(most.max(FRAME_RATES[0])) {
            return Err(WRONG);
        }
        ensure_no_print()?;
        let before = conf.text();
        conf.set("resolution", Some(size));
        conf.set("max_fps", Some(&fps.to_string()));
        let after = conf.text();
        if after == before {
            return self.state();
        }
        self.write_conf(&after)?;
        if let Err(refusal) = self.restart() {
            // Only what was written here is undone.
            if std::fs::read_to_string(&self.conf).is_ok_and(|now| now == after) {
                self.write_conf(&before)?;
            }
            // Without a restart, the camera still runs with them.
            if refusal != BUSY {
                let _ = self.restart();
            }
            return Err(refusal);
        }
        self.state()
    }

    /// Restart crowsnest and wait for a picture. [`BUSY`] means it wasn't restarted.
    fn restart(&self) -> Result<(), Refusal> {
        ensure_no_print()?;
        moonraker()
            .post_json(
                "/machine/services/restart",
                Some(&json!({"service": "crowsnest"})),
                Duration::from_secs(20),
            )
            .map_err(|_| RESTART)?;
        let deadline = Instant::now() + clock::seconds(RESTART_SECONDS);
        loop {
            std::thread::sleep(clock::seconds(1.0));
            let answered = self.feed.answers();
            if answered.is_ok() || Instant::now() >= deadline {
                return answered.map_err(|_| RESTART);
            }
        }
    }

    fn set_zoom(&self, body: &Map<String, Value>) -> Answer {
        let zoom = Zoom::from(body).ok_or(WRONG)?;
        if zoom != self.feed.zoom() {
            if timelapse_runs(print_state().as_ref()) {
                return Err(TIMELAPSE);
            }
            zoom::write(&self.zoom, zoom).map_err(|_| UNSAVED)?;
            self.feed.set_zoom(zoom);
        }
        self.state()
    }
}

/// A viewer's connection. One that ends before anything was sent is answered 502, so nginx turns to the streamer.
struct Sent<'a> {
    client: &'a mut Box<dyn io::Write + Send>,
    any: bool,
}

impl io::Write for Sent<'_> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        self.any = true;
        self.client.write(bytes)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.client.flush()
    }
}

impl Drop for Sent<'_> {
    fn drop(&mut self) {
        if !self.any {
            let _ = self
                .client
                .write_all(b"HTTP/1.0 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
            let _ = self.client.flush();
        }
    }
}
