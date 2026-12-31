//! `vo-services remote-screen`: serves the QIDI touchscreen to the Printer screen card (vo-remote-screen.service).
//!
//! It listens on 127.0.0.1:7130 for one WebSocket route, `GET /ws`, which nginx proxies from `/vo-remote-screen/`
//! once Moonraker authorizes the client. A viewer gets a `hello` message with the screen's upright size, whether it can
//! press, and `"rects": true`, or an `error` message saying why the screen is unavailable. The framebuffer is open and
//! read only while someone watches, and a frame is sent only when the screen changes. Touch messages are written to the
//! touchscreen's evdev node, which qidiclient reads as real presses. Each connection is a thread, with a second one
//! sending its frames; one more polls the screen while anyone watches, 10 times a second for a while after a change or
//! a touch, and about 3 times a second while the screen stays the same.
//!
//! A frame is the whole screen as a JPEG, or, for a viewer that answered the hello with `{"type": "hello", "rects":
//! true}`, only the parts that changed ([`framebuffer::Encoder::encode_rects`]). A viewer that didn't, such as the
//! Fluidd fork's card, gets whole screens. A viewer that falls behind on parts is sent the whole screen instead.

mod framebuffer;
mod touch;

use std::collections::VecDeque;
use std::net::TcpListener;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{lock, paths, signals::Stop};
use vo_http::websocket::{self, Connection, Ended, Handshake, Peer, OP_CLOSE, OP_PING, OP_PONG, OP_TEXT};

use framebuffer::{Encoder, Framebuffer, Rect, Unavailable};
use touch::Touchscreen;

const LISTEN: &str = "127.0.0.1:7130";
const FRAMEBUFFER: &str = "/dev/fb0";
const POLL_INTERVAL: Duration = Duration::from_millis(100);
/// How often a screen is polled once it has stayed the same, and nobody touched it, for QUIET.
const QUIET_POLL_INTERVAL: Duration = Duration::from_millis(300);
const QUIET: Duration = Duration::from_secs(2);
/// Changed parts covering more of the screen than this go as the whole screen.
const RECTS_MAX_SHARE: f64 = 0.5;
/// A viewer with this many frames of parts unsent is sent the whole screen instead.
const MAX_QUEUED: usize = 8;
const MIN_FRAME_INTERVAL: Duration = Duration::from_millis(120);
/// Each poll compares every SAMPLE_STEP-th row, starting one row later each time, and a changed one leads to the rows
/// around it ([`framebuffer::Framebuffer::capture`]).
const SAMPLE_STEP: usize = 8;
const MAX_VIEWERS: usize = 4;
const PING_INTERVAL: Duration = Duration::from_secs(15);
const MAX_MESSAGE: u64 = 4096;
/// qidiclient reads queued touch events in batches and acts on the final state, so a press released in the same
/// batch is lost. Presses last at least MIN_PRESS and start at least MIN_GAP after the previous release.
const MIN_PRESS: Duration = Duration::from_millis(80);
const MIN_GAP: Duration = Duration::from_millis(50);
const USAGE: &str = "usage: vo-services remote-screen";

fn log(message: &str) {
    println!("{message}");
}

pub fn main(args: &[String]) -> u8 {
    if !args.is_empty() {
        eprintln!("{USAGE}");
        return 2;
    }
    let stop = match Stop::install() {
        Ok(stop) => stop,
        Err(error) => {
            eprintln!("cannot catch signals: {error}");
            return 1;
        }
    };
    let listener = match TcpListener::bind(&*vo_common::net::local(LISTEN)) {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("cannot listen on {LISTEN}: {error}");
            return 1;
        }
    };
    log(&format!("listening on {LISTEN}"));
    let server = Arc::new(Server::default());
    let accepting = Arc::clone(&server);
    websocket::listen(listener, move |handshake| Arc::clone(&accepting).handle(handshake));
    while !stop.wait(Duration::from_secs(3600)) {}
    // Never leave the touchscreen pressed when the service stops.
    if let Some(touch) = lock(&server.state).touch.clone() {
        let _ = touch.release(None);
    }
    0
}

#[derive(Default)]
struct Server {
    state: Mutex<State>,
    /// Wakes the capture thread when the last viewer leaves.
    changed: Condvar,
    next_id: AtomicU64,
}

#[derive(Default)]
struct State {
    viewers: Vec<Arc<Viewer>>,
    /// Connections between their checks and their hello, which count toward the limit.
    joining: usize,
    framebuffer: Option<Arc<Framebuffer>>,
    touch: Option<Arc<Touchscreen>>,
    touch_error: Option<String>,
    /// The newest frame, as the binary WebSocket message each viewer is sent.
    latest: Option<Arc<Vec<u8>>>,
    /// Changes each time the devices close, so a capture thread of an earlier session stops.
    session: u64,
    capturing: bool,
    /// Wakes the capture thread before its next poll: a touch, or a viewer that needs the whole screen.
    wake: bool,
    touched_at: Option<Instant>,
}

impl Server {
    fn handle(self: Arc<Self>, handshake: Handshake) {
        {
            let mut state = lock(&self.state);
            if state.viewers.len() + state.joining >= MAX_VIEWERS {
                drop(state);
                return handshake.refuse();
            }
            state.joining += 1;
        }
        let peer = handshake.peer(self.next_id.fetch_add(1, Ordering::Relaxed));
        let (Ok(peer), Ok(mut connection)) = (peer, handshake.accept()) else {
            lock(&self.state).joining -= 1;
            return;
        };
        let viewer = Arc::new(Viewer {
            peer,
            outbox: Mutex::default(),
            ready: Condvar::new(),
            rects: AtomicBool::new(false),
            wants_whole: AtomicBool::new(false),
        });
        if !self.join(&viewer) {
            return;
        }
        let sender = {
            let viewer = Arc::clone(&viewer);
            std::thread::spawn(move || viewer.send_loop())
        };
        let ended = self.receive_loop(&viewer, &mut connection);
        if let Some(error) = ended.err().as_ref().and_then(Ended::failure) {
            log(&format!("viewer error: {error}"));
        }
        viewer.close();
        let _ = sender.join();
        self.leave(&viewer);
    }

    /// Open the devices if no one is watching yet, say hello, and add the viewer. False when the screen is
    /// unavailable, which the viewer has been told.
    fn join(self: &Arc<Self>, viewer: &Arc<Viewer>) -> bool {
        let mut state = lock(&self.state);
        state.joining -= 1;
        if let Err(Unavailable(message)) = open_devices(&mut state) {
            drop(state);
            let _ = viewer.peer.send_json(&json!({"type": "error", "message": message}));
            let _ = viewer.peer.send(OP_CLOSE, &1011u16.to_be_bytes());
            return false;
        }
        let geometry = state
            .framebuffer
            .as_ref()
            .map(|framebuffer| framebuffer.geometry)
            .unwrap();
        let hello = json!({
            "type": "hello",
            "width": geometry.display_width,
            "height": geometry.display_height,
            "touch": state.touch.is_some(),
            "touch_error": state.touch_error,
            "rects": true,
        });
        // Written under the lock, so no frame reaches the viewer before it.
        if viewer.peer.send_json(&hello).is_err() {
            if state.viewers.is_empty() {
                close_devices(&mut state);
            }
            return false;
        }
        state.viewers.push(Arc::clone(viewer));
        log(&format!("viewer connected ({} watching)", state.viewers.len()));
        match &state.latest {
            Some(latest) => viewer.offer_whole(Arc::clone(latest)),
            None => {
                viewer.wants_whole.store(true, Ordering::SeqCst);
                state.wake = true;
                self.changed.notify_all();
            }
        }
        if !state.capturing {
            state.capturing = true;
            let session = state.session;
            let framebuffer = Arc::clone(state.framebuffer.as_ref().unwrap());
            let server = Arc::clone(self);
            std::thread::spawn(move || server.capture(session, framebuffer));
        }
        true
    }

    fn leave(&self, viewer: &Arc<Viewer>) {
        let mut state = lock(&self.state);
        if let Some(touch) = &state.touch {
            let _ = touch.release(Some(viewer.peer.id));
        }
        state.viewers.retain(|other| !Arc::ptr_eq(other, viewer));
        log(&format!("viewer disconnected ({} watching)", state.viewers.len()));
        if state.viewers.is_empty() {
            close_devices(&mut state);
            self.changed.notify_all();
        }
    }

    fn receive_loop(&self, viewer: &Viewer, connection: &mut Connection) -> Result<(), Ended> {
        loop {
            let (opcode, payload) = connection.read_message(MAX_MESSAGE)?;
            match opcode {
                OP_CLOSE => {
                    let _ = viewer.peer.send(OP_CLOSE, &1000u16.to_be_bytes());
                    return Ok(());
                }
                OP_PING => viewer.peer.send(OP_PONG, &payload)?,
                OP_TEXT => {
                    let text = std::str::from_utf8(&payload).map_err(|_| Ended::Protocol)?;
                    let message: Value = serde_json::from_str(text).map_err(|_| Ended::Protocol)?;
                    match message.get("type").and_then(Value::as_str) {
                        Some("touch") => self.touch(viewer, &message)?,
                        Some("hello") if message.get("rects") == Some(&Value::Bool(true)) => {
                            // Under the lock, so a frame is offered either whole or as parts of one it was offered.
                            let _state = lock(&self.state);
                            viewer.rects.store(true, Ordering::SeqCst);
                        }
                        _ => {}
                    }
                }
                _ => {}
            }
        }
    }

    fn touch(&self, viewer: &Viewer, message: &Value) -> Result<(), Ended> {
        let (touch, geometry) = {
            let mut state = lock(&self.state);
            let devices = match (&state.touch, &state.framebuffer) {
                (Some(touch), Some(framebuffer)) => (Arc::clone(touch), framebuffer.geometry),
                _ => return Ok(()),
            };
            // The screen is about to change: poll it often again.
            state.touched_at = Some(Instant::now());
            state.wake = true;
            self.changed.notify_all();
            devices
        };
        let action = message.get("action").and_then(Value::as_str);
        if action == Some("up") {
            let (owner, pressed_at, _) = touch.timing();
            if owner == Some(viewer.peer.id) {
                if let Some(pressed_at) = pressed_at {
                    std::thread::sleep((pressed_at + MIN_PRESS).saturating_duration_since(Instant::now()));
                }
                touch.release(Some(viewer.peer.id))?;
            }
            return Ok(());
        }
        let (Some(x), Some(y)) = (integer(message.get("x")), integer(message.get("y"))) else {
            return Ok(());
        };
        let (x, y) = geometry.framebuffer_point(x, y);
        match action {
            Some("down") => {
                if let (_, _, Some(released_at)) = touch.timing() {
                    std::thread::sleep((released_at + MIN_GAP).saturating_duration_since(Instant::now()));
                }
                touch.press(viewer.peer.id, x, y)?;
            }
            Some("move") => touch.move_to(viewer.peer.id, x, y)?,
            _ => {}
        }
        Ok(())
    }

    /// Poll the screen while this session's viewers watch, and offer each changed screen to them as a JPEG.
    fn capture(self: Arc<Self>, session: u64, framebuffer: Arc<Framebuffer>) {
        if let Err(Unavailable(message)) = self.capture_loop(session, &framebuffer) {
            // A capture failure ends every session; reconnecting opens the devices again.
            log(&format!("capture stopped: {message}"));
            let mut state = lock(&self.state);
            if state.session == session {
                state.capturing = false;
                for viewer in &state.viewers {
                    viewer.close();
                }
            }
        }
    }

    fn capture_loop(&self, session: u64, framebuffer: &Framebuffer) -> Result<(), Unavailable> {
        let mut encoder = Encoder::new()?;
        // The last capture; empty before the first.
        let mut frame = Vec::with_capacity(framebuffer.frame_len());
        let mut row = Vec::new();
        let mut start = 0;
        let mut phase = 0;
        let mut sent_at: Option<Instant> = None;
        let mut changed_at = Instant::now();
        while self.watching(session, Duration::ZERO) {
            let whole_wanted = {
                let mut state = lock(&self.state);
                state.wake = false;
                state
                    .viewers
                    .iter()
                    .any(|viewer| viewer.wants_whole.load(Ordering::SeqCst))
            };
            let sampled = frame.is_empty() || framebuffer.differs(start, &frame, phase, SAMPLE_STEP, &mut row);
            let mut published = false;
            if sampled {
                if let Some(sent_at) = sent_at {
                    let delay = (sent_at + MIN_FRAME_INTERVAL).saturating_duration_since(Instant::now());
                    if !delay.is_zero() && !self.watching(session, delay) {
                        return Ok(());
                    }
                }
                let (page, rects) = framebuffer.capture(&mut frame, phase, SAMPLE_STEP)?;
                start = page;
                // None: the whole screen, as nothing was sent before.
                if rects.as_ref().is_none_or(|rects| !rects.is_empty()) {
                    sent_at = Some(Instant::now());
                    changed_at = Instant::now();
                    if !self.publish(session, &mut encoder, framebuffer, &frame, rects)? {
                        return Ok(());
                    }
                    published = true;
                }
            }
            if whole_wanted
                && !published
                && !frame.is_empty()
                && !self.publish(session, &mut encoder, framebuffer, &frame, None)?
            {
                return Ok(());
            }
            phase = (phase + 1) % SAMPLE_STEP;
            let touched_at = lock(&self.state).touched_at;
            let lively = touched_at.map_or(changed_at, |touched_at| touched_at.max(changed_at));
            let interval = if lively.elapsed() < QUIET {
                POLL_INTERVAL
            } else {
                QUIET_POLL_INTERVAL
            };
            if !self.watching(session, interval) {
                return Ok(());
            }
        }
        Ok(())
    }

    /// Offer the frame to this session's viewers: its changed parts to each viewer that takes them and has the frame
    /// before, and the whole screen to the others. `rects` None, or parts covering too much, send it whole to all. False
    /// when the session ended.
    fn publish(
        &self,
        session: u64,
        encoder: &mut Encoder,
        framebuffer: &Framebuffer,
        frame: &[u8],
        rects: Option<Vec<Rect>>,
    ) -> Result<bool, Unavailable> {
        let geometry = framebuffer.geometry;
        let screen = (geometry.width * geometry.height) as f64;
        let rects = rects
            .filter(|rects| rects.iter().map(|rect| rect.area()).sum::<usize>() as f64 <= RECTS_MAX_SHARE * screen);
        let takes_parts =
            |viewer: &Viewer| viewer.rects.load(Ordering::SeqCst) && !viewer.wants_whole.load(Ordering::SeqCst);
        let (whole_needed, parts_needed) = {
            let state = lock(&self.state);
            if state.session != session {
                return Ok(false);
            }
            (
                rects.is_none() || state.viewers.iter().any(|viewer| !takes_parts(viewer)),
                rects.is_some() && state.viewers.iter().any(|viewer| takes_parts(viewer)),
            )
        };
        let whole = if whole_needed {
            Some(Arc::new(encoder.encode(framebuffer.layout(), frame)?))
        } else {
            None
        };
        let parts = match (&rects, parts_needed) {
            (Some(rects), true) => Some(Arc::new(encoder.encode_rects(framebuffer.layout(), frame, rects)?)),
            _ => None,
        };
        let mut state = lock(&self.state);
        if state.session != session {
            return Ok(false);
        }
        state.latest = whole.clone();
        for viewer in &state.viewers {
            match (&parts, &whole) {
                (Some(parts), _) if takes_parts(viewer) => viewer.offer_parts(Arc::clone(parts)),
                (_, Some(whole)) => viewer.offer_whole(Arc::clone(whole)),
                // A viewer that came after the frame was looked at gets the whole screen on the next pass.
                _ => viewer.wants_whole.store(true, Ordering::SeqCst),
            }
        }
        Ok(true)
    }

    /// Wait up to `timeout`, and say whether the session still has viewers.
    fn watching(&self, session: u64, timeout: Duration) -> bool {
        let state = lock(&self.state);
        let active = |state: &mut State| state.session == session && !state.viewers.is_empty();
        if timeout.is_zero() {
            let mut state = state;
            return active(&mut state);
        }
        let (mut state, _) = self
            .changed
            .wait_timeout_while(state, timeout, |state| active(state) && !state.wake)
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        active(&mut state)
    }
}

fn open_devices(state: &mut State) -> Result<(), Unavailable> {
    if state.framebuffer.is_none() {
        state.framebuffer = Some(Arc::new(Framebuffer::open(&paths::host(FRAMEBUFFER))?));
    }
    if state.touch.is_none() {
        let geometry = state.framebuffer.as_ref().unwrap().geometry;
        match Touchscreen::open(geometry.width, geometry.height) {
            Ok(touch) => {
                state.touch = Some(Arc::new(touch));
                state.touch_error = None;
            }
            Err(Unavailable(message)) => state.touch_error = Some(message),
        }
    }
    Ok(())
}

fn close_devices(state: &mut State) {
    state.framebuffer = None;
    state.touch = None;
    state.latest = None;
    state.session += 1;
    state.capturing = false;
}

/// A JSON integer, as Python's isinstance(value, int) without bool takes it; floats such as 1.0 are not.
fn integer(value: Option<&Value>) -> Option<i64> {
    let number = value?.as_number()?;
    number.as_i64().or_else(|| number.as_u64().map(|_| i64::MAX))
}

/// One viewer's socket, written by its threads one frame at a time, and the frames it hasn't been sent.
struct Viewer {
    peer: Peer,
    outbox: Mutex<Outbox>,
    ready: Condvar,
    /// Whether it takes the changed parts of a screen, as its hello said.
    rects: AtomicBool,
    /// Whether the next frame it is sent must be the whole screen: it has none yet, or fell behind.
    wants_whole: AtomicBool,
}

#[derive(Default)]
struct Outbox {
    /// A whole screen, then the changed parts since it, in order; or the changed parts since the last frame sent.
    frames: VecDeque<Arc<Vec<u8>>>,
    closed: bool,
}

impl Viewer {
    /// A whole screen: a slow viewer skips to it from whatever it hadn't been sent.
    fn offer_whole(&self, frame: Arc<Vec<u8>>) {
        let mut outbox = lock(&self.outbox);
        outbox.frames.clear();
        outbox.frames.push_back(frame);
        self.wants_whole.store(false, Ordering::SeqCst);
        drop(outbox);
        self.ready.notify_one();
    }

    /// The changed parts of a screen, which follow the frames before. A viewer too far behind drops them and is sent
    /// the whole screen next.
    fn offer_parts(&self, frame: Arc<Vec<u8>>) {
        let mut outbox = lock(&self.outbox);
        if outbox.frames.len() >= MAX_QUEUED {
            outbox.frames.clear();
            self.wants_whole.store(true, Ordering::SeqCst);
            return;
        }
        outbox.frames.push_back(frame);
        drop(outbox);
        self.ready.notify_one();
    }

    /// End the session: the sender stops and the receiver's read fails.
    fn close(&self) {
        lock(&self.outbox).closed = true;
        self.ready.notify_one();
        self.peer.close();
    }

    /// Send each offered frame, and a ping after PING_INTERVAL without one.
    fn send_loop(&self) {
        loop {
            let outbox = lock(&self.outbox);
            let (mut outbox, _) = self
                .ready
                .wait_timeout_while(outbox, PING_INTERVAL, |outbox| {
                    outbox.frames.is_empty() && !outbox.closed
                })
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            if outbox.closed {
                return;
            }
            let frame = outbox.frames.pop_front();
            drop(outbox);
            let sent = match frame {
                // Already a binary message ([`framebuffer::Encoder::encode`], [`framebuffer::Encoder::encode_rects`]).
                Some(message) => self.peer.write(&message),
                None => self.peer.send(OP_PING, b""),
            };
            if sent.is_err() {
                self.close();
                return;
            }
        }
    }
}
