//! The camera's stream and stills, cropped to the zoom. One connection to the camera's streamer serves everyone who
//! watches, and each frame is cropped once. It closes when the last one leaves.

use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use vo_common::clock;

use super::crop::{self, Cropper};
use super::zoom::Zoom;

const STREAMER: &str = "127.0.0.1:8080";
const TIMEOUT: Duration = Duration::from_secs(5);
/// A crop reads most of the frame, at 14 ms for a 1080p one on the printers, so a zoomed stream has at most ten a second.
const BETWEEN: Duration = Duration::from_millis(95);
const MOST_BYTES: usize = 8 * 1024 * 1024;
const BOUNDARY: &str = "boundarydonotcross";
/// How long a timelapse waits for a frame newer than its request, before it gets the last one captured. With nobody
/// watching the camera, its streamer took 128 to 250 ms on the Plus 5.
const FRESH: Duration = Duration::from_millis(900);
/// How long [`Feed::wake`] keeps the camera at its full rate, in seconds, unless a frame is taken before.
const AWAKE: f64 = 10.0;

fn locked<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// A picture, the zoom it was cropped to, and when it was asked for.
type Kept = Option<(Instant, Zoom, Arc<Vec<u8>>)>;

/// The kept picture, while it is at most [`BETWEEN`] old and shows `zoom`.
fn recent(kept: &Kept, zoom: Zoom) -> Option<Arc<Vec<u8>>> {
    kept.as_ref()
        .filter(|(at, shown, _)| at.elapsed() < BETWEEN && *shown == zoom)
        .map(|(_, _, picture)| Arc::clone(picture))
}

#[derive(Default)]
struct State {
    watching: usize,
    reading: bool,
    /// The stream's newest frame.
    frame: Kept,
    number: u64,
}

/// The last still, for whoever asks again within [`BETWEEN`]. Valve Oil UI and Fluidd show most cameras as stills, many a
/// second for each viewer.
#[derive(Default)]
struct Stills {
    cropper: Cropper,
    last: Kept,
}

pub struct Feed {
    state: Mutex<State>,
    news: Condvar,
    zoom: Mutex<Zoom>,
    stills: Mutex<Stills>,
    /// Until when [`Feed::hold`] keeps the camera awake, while it does.
    awake: Mutex<Option<Instant>>,
}

/// One who watches. The reading ends after the last.
struct Watching<'a>(&'a Feed);

impl Drop for Watching<'_> {
    fn drop(&mut self) {
        locked(&self.0.state).watching -= 1;
    }
}

fn ask(what: &str) -> io::Result<BufReader<TcpStream>> {
    get(&format!("/?action={what}"))
}

fn get(path: &str) -> io::Result<BufReader<TcpStream>> {
    let mut stream = TcpStream::connect(&*vo_common::net::local(STREAMER))?;
    stream.set_read_timeout(Some(TIMEOUT))?;
    stream.set_write_timeout(Some(TIMEOUT))?;
    stream.write_all(format!("GET {path} HTTP/1.0\r\nHost: {STREAMER}\r\n\r\n").as_bytes())?;
    let mut reader = BufReader::with_capacity(64 * 1024, stream);
    let mut status = String::new();
    line(&mut reader, &mut status)?;
    if status.split_whitespace().nth(1) != Some("200") {
        return Err(io::Error::other("the camera's streamer refused"));
    }
    Ok(reader)
}

fn line(reader: &mut impl BufRead, text: &mut String) -> io::Result<()> {
    text.clear();
    match reader.take(8192).read_line(text)? {
        0 => Err(io::ErrorKind::UnexpectedEof.into()),
        _ => Ok(()),
    }
}

/// What a frame's headers say.
#[derive(Default)]
struct Headers {
    length: Option<usize>,
    /// When the camera captured it, by the monotonic clock, with `extra_headers`.
    grabbed: Option<f64>,
}

/// Read headers to the empty line after them.
fn headers(reader: &mut impl BufRead) -> io::Result<Headers> {
    let (mut text, mut found) = (String::new(), Headers::default());
    loop {
        line(reader, &mut text)?;
        let header = text.trim();
        if header.is_empty() {
            return Ok(found);
        }
        if let Some((name, value)) = header.split_once(':') {
            if name.eq_ignore_ascii_case("content-length") {
                found.length = value.trim().parse().ok();
            } else if name.eq_ignore_ascii_case("x-ustreamer-grab-time") {
                found.grabbed = value.trim().parse().ok();
            }
        }
    }
}

/// Read a picture. When it was captured, if its headers say.
fn picture(reader: &mut impl BufRead, bytes: &mut Vec<u8>) -> io::Result<Option<f64>> {
    let found = headers(reader)?;
    let length = found
        .length
        .filter(|length| *length <= MOST_BYTES)
        .ok_or(io::ErrorKind::InvalidData)?;
    bytes.resize(length, 0);
    reader.read_exact(bytes)?;
    Ok(found.grabbed)
}

/// The first frame captured after `asked`, by the monotonic clock. A streamer that doesn't say when it captured a frame,
/// or says it by another clock, has none.
fn captured_after(asked: f64) -> io::Result<Vec<u8>> {
    let until = Instant::now() + FRESH;
    let mut reader = get("/stream?extra_headers=1")?;
    headers(&mut reader)?;
    let (mut boundary, mut frame) = (String::new(), Vec::new());
    loop {
        let left = until.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Err(io::ErrorKind::TimedOut.into());
        }
        reader.get_ref().set_read_timeout(Some(left))?;
        while !boundary.starts_with("--") {
            line(&mut reader, &mut boundary)?;
        }
        boundary.clear();
        let grabbed = picture(&mut reader, &mut frame)?;
        if grabbed.is_some_and(|grabbed| (asked..asked + 60.0).contains(&grabbed)) {
            return Ok(frame);
        }
    }
}

/// The frame as the zoom shows it, or whole when it can't be cropped.
fn cropped(cropper: &mut Cropper, zoom: Zoom, frame: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(frame.len() / 2);
    match crop::size(frame).filter(|_| zoom.on()) {
        Some((width, height)) if cropper.crop(frame, zoom.area(width, height), &mut out).is_ok() => out,
        _ => frame.to_vec(),
    }
}

impl Feed {
    pub fn new(zoom: Zoom) -> Feed {
        Feed {
            state: Mutex::default(),
            news: Condvar::new(),
            zoom: Mutex::new(zoom),
            stills: Mutex::default(),
            awake: Mutex::default(),
        }
    }

    pub fn zoom(&self) -> Zoom {
        *locked(&self.zoom)
    }

    pub fn set_zoom(&self, zoom: Zoom) {
        *locked(&self.zoom) = zoom;
    }

    /// Whether the camera gives a picture now.
    pub fn answers(&self) -> io::Result<()> {
        picture(&mut ask("snapshot")?, &mut Vec::new()).map(|_| ())
    }

    /// A picture captured after this was asked for, or the last one when none comes in time. Asking wakes the camera, and
    /// having it lets the camera go back to about a frame a second.
    pub fn fresh(&self) -> io::Result<Arc<Vec<u8>>> {
        let taken = captured_after(clock::monotonic());
        if let Some(until) = locked(&self.awake).as_mut() {
            *until = Instant::now();
        }
        match taken {
            Ok(frame) => {
                let mut stills = locked(&self.stills);
                Ok(Arc::new(cropped(&mut stills.cropper, self.zoom(), &frame)))
            }
            Err(error) => {
                println!("no new frame for the timelapse, so it gets the last one: {error}");
                self.still()
            }
        }
    }

    /// Have the camera capture every frame from now on, so [`Feed::fresh`] soon gets one.
    pub fn wake(self: &Arc<Self>) {
        let mut awake = locked(&self.awake);
        if awake.replace(Instant::now() + clock::seconds(AWAKE)).is_none() {
            let feed = Arc::clone(self);
            std::thread::spawn(move || feed.hold());
        }
    }

    /// Hold a stream of frame headers alone. ustreamer captures every frame while it has a stream client.
    fn hold(&self) {
        let mut stream = get("/stream?zero_data=1");
        let mut bytes = [0; 4096];
        loop {
            let lost = !stream
                .as_mut()
                .is_ok_and(|stream| matches!(stream.read(&mut bytes), Ok(count) if count > 0));
            let mut awake = locked(&self.awake);
            if lost || awake.is_none_or(|until| Instant::now() >= until) {
                *awake = None;
                return;
            }
        }
    }

    pub fn still(&self) -> io::Result<Arc<Vec<u8>>> {
        let mut stills = locked(&self.stills);
        let zoom = self.zoom();
        // The stream has it cropped already while someone watches that.
        let streamed = recent(&locked(&self.state).frame, zoom);
        if let Some(picture) = streamed.or_else(|| recent(&stills.last, zoom)) {
            return Ok(picture);
        }
        let (at, mut frame) = (Instant::now(), Vec::new());
        picture(&mut ask("snapshot")?, &mut frame)?;
        let shown = Arc::new(cropped(&mut stills.cropper, zoom, &frame));
        stills.last = Some((at, zoom, Arc::clone(&shown)));
        Ok(shown)
    }

    /// Send the stream to `client` until it leaves or the camera stops. An error before the first frame means nothing was
    /// sent yet.
    pub fn stream(self: &Arc<Self>, client: &mut dyn Write) -> io::Result<()> {
        // Dropped after `state`, whose lock it takes.
        locked(&self.state).watching += 1;
        let _watching = Watching(self);
        let mut state = locked(&self.state);
        if !state.reading {
            state.reading = true;
            state.frame = None;
            let feed = Arc::clone(self);
            std::thread::spawn(move || feed.read());
        }
        let mut seen = None;
        loop {
            while state.reading && (state.frame.is_none() || seen == Some(state.number)) {
                state = self.news.wait(state).unwrap_or_else(|poisoned| poisoned.into_inner());
            }
            let Some((_, _, frame)) = state.frame.clone().filter(|_| seen != Some(state.number)) else {
                return Err(io::ErrorKind::UnexpectedEof.into());
            };
            let first = seen.is_none();
            seen = Some(state.number);
            drop(state);
            if first {
                write!(
                    client,
                    "HTTP/1.0 200 OK\r\nAccess-Control-Allow-Origin: *\r\nCache-Control: no-store, no-cache, \
                     must-revalidate\r\nConnection: close\r\nContent-Type: \
                     multipart/x-mixed-replace;boundary={BOUNDARY}\r\n\r\n--{BOUNDARY}\r\n"
                )?;
            }
            // The next boundary goes with the frame, so a browser shows it at once.
            write!(
                client,
                "Content-Type: image/jpeg\r\nContent-Length: {}\r\n\r\n",
                frame.len()
            )?;
            client.write_all(&frame)?;
            write!(client, "\r\n--{BOUNDARY}\r\n")?;
            client.flush()?;
            state = locked(&self.state);
        }
    }

    /// Read the camera's stream while anyone watches.
    fn read(self: Arc<Self>) {
        // Once nobody watches, follow has cleared `reading` itself, and another reading may be on already.
        if let Err(error) = self.follow() {
            println!("the camera's stream ended: {error}");
            locked(&self.state).reading = false;
            self.news.notify_all();
        }
    }

    fn follow(&self) -> io::Result<()> {
        let mut reader = ask("stream")?;
        headers(&mut reader)?;
        let (mut cropper, mut frame, mut last) = (Cropper::default(), Vec::new(), None::<Instant>);
        let mut boundary = String::new();
        loop {
            while !boundary.starts_with("--") {
                line(&mut reader, &mut boundary)?;
            }
            boundary.clear();
            picture(&mut reader, &mut frame)?;
            if last.is_some_and(|last| last.elapsed() < BETWEEN) {
                continue;
            }
            let at = Instant::now();
            last = Some(at);
            let zoom = self.zoom();
            let shown = Arc::new(cropped(&mut cropper, zoom, &frame));
            let mut state = locked(&self.state);
            if state.watching == 0 {
                // Whoever comes next starts another reading, as this one is over once `reading` is cleared.
                state.reading = false;
                return Ok(());
            }
            state.frame = Some((at, zoom, shown));
            state.number += 1;
            self.news.notify_all();
        }
    }
}
