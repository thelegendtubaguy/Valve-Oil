//! JSON-RPC 2.0 over a Unix socket, each message ended by ETX (0x03), as Moonraker's and Klipper's sockets speak it.
//!
//! [`Connection::connect`] starts a reader thread. Answers go to the [`Connection::call`] waiting for them, or to
//! [`Connection::call_then`]'s function on the reader thread for a caller that doesn't wait; a request
//! from Moonraker runs [`Handler::request`] on a thread of its own and its result or error is sent back, and a
//! notification runs [`Handler::notification`] on the reader thread. Messages out are written as Python's
//! `json.dumps(message, separators=(",", ":"))` writes them.

use std::collections::HashMap;
use std::fmt;
use std::io::{self, Read, Write};
use std::os::unix::net::UnixStream;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::lock;
use vo_common::pyjson;

/// The byte that ends each message.
pub const ETX: u8 = 0x03;

/// A JSON-RPC error object, the answer to a call that failed.
#[derive(Clone, Debug, PartialEq)]
pub struct RpcError {
    pub code: i64,
    pub message: String,
}

impl RpcError {
    pub fn new(code: i64, message: impl Into<String>) -> RpcError {
        RpcError {
            code,
            message: message.into(),
        }
    }
}

/// Why a call has no result.
#[derive(Debug)]
pub enum Error {
    Io(io::Error),
    /// The connection closed before the answer came.
    Closed,
    /// No answer within the time given.
    Timeout,
    /// The other side answered with an error.
    Rpc(RpcError),
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(error) => write!(formatter, "{error}"),
            Error::Closed => write!(formatter, "Moonraker connection closed"),
            Error::Timeout => write!(formatter, "no answer in time"),
            Error::Rpc(error) => write!(formatter, "{} {}", error.code, error.message),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Error {
        Error::Io(error)
    }
}

/// What a connection does with the requests and notifications it receives.
pub trait Handler: Send + Sync + 'static {
    /// Answer a request. An error the handler didn't choose should be `-32603`, as QIDI's app answered.
    fn request(&self, connection: &Connection, method: &str, params: Value) -> Result<Value, RpcError> {
        let _ = (connection, params);
        Err(RpcError::new(-32601, format!("Method not found: {method}")))
    }

    /// Take a notification.
    fn notification(&self, connection: &Connection, method: &str, params: Option<Value>) {
        let _ = (connection, method, params);
    }

    /// Whether [`Handler::notification`] takes notifications of `method`. Moonraker sends an agent every notification
    /// (process stats each second, history, files, services), and those it doesn't take are dropped after reading only
    /// their method, rather than built whole.
    fn takes(&self, method: &str) -> bool {
        let _ = method;
        true
    }
}

/// A handler that answers nothing, for a connection that only makes calls.
pub struct NoHandler;
impl Handler for NoHandler {}

/// What takes a call's answer: the waiting [`Connection::call`], or [`Connection::call_then`]'s function.
type Answer = Box<dyn FnOnce(Result<Value, Error>) + Send>;
type Pending = HashMap<u64, Answer>;

/// A large answer (Moonraker's temperature store, Klipper's configuration, a long file list) grows the read buffer;
/// past this, the buffer gives the memory back once the answer is read, as such answers come a few times a day.
const KEEP_BUFFER: usize = 128 * 1024;

struct Inner {
    writer: Mutex<UnixStream>,
    pending: Mutex<Pending>,
    next_id: AtomicU64,
    closed: Mutex<bool>,
    closed_signal: Condvar,
}

/// One connection. Clones share it.
#[derive(Clone)]
pub struct Connection {
    inner: Arc<Inner>,
}

impl Connection {
    /// Connect to the socket at `path` and start reading from it.
    pub fn connect(path: &Path, handler: Arc<dyn Handler>) -> io::Result<Connection> {
        let stream = UnixStream::connect(path)?;
        let reader = stream.try_clone()?;
        let connection = Connection {
            inner: Arc::new(Inner {
                writer: Mutex::new(stream),
                pending: Mutex::new(HashMap::new()),
                next_id: AtomicU64::new(1),
                closed: Mutex::new(false),
                closed_signal: Condvar::new(),
            }),
        };
        let reading = connection.clone();
        thread::spawn(move || reading.read_loop(reader, handler));
        Ok(connection)
    }

    /// Call `method` and wait up to `timeout` for its result.
    pub fn call(&self, method: &str, params: Option<Value>, timeout: Duration) -> Result<Value, Error> {
        let (sender, receiver) = mpsc::channel();
        let id = self.start_call(
            method,
            params,
            Box::new(move |result| {
                let _ = sender.send(result);
            }),
        )?;
        let outcome = match receiver.recv_timeout(timeout) {
            Ok(result) => result,
            Err(mpsc::RecvTimeoutError::Timeout) => Err(Error::Timeout),
            Err(mpsc::RecvTimeoutError::Disconnected) => Err(Error::Closed),
        };
        self.take_pending(id);
        outcome
    }

    /// Call `method` without waiting: `then` gets its result on the reader thread, or [`Error::Closed`] when the
    /// connection closes first. An error sending the call is returned instead, and `then` never runs.
    pub fn call_then(
        &self,
        method: &str,
        params: Option<Value>,
        then: impl FnOnce(Result<Value, Error>) + Send + 'static,
    ) -> Result<(), Error> {
        self.start_call(method, params, Box::new(then)).map(|_| ())
    }

    fn start_call(&self, method: &str, params: Option<Value>, answer: Answer) -> Result<u64, Error> {
        let id = self.inner.next_id.fetch_add(1, Ordering::SeqCst);
        {
            let mut pending = lock(&self.inner.pending);
            if self.is_closed() {
                return Err(Error::Closed);
            }
            pending.insert(id, answer);
        }
        let mut message = Map::new();
        message.insert("jsonrpc".into(), json!("2.0"));
        message.insert("method".into(), json!(method));
        message.insert("id".into(), json!(id));
        if let Some(params) = params {
            message.insert("params".into(), params);
        }
        if let Err(error) = self.send(&Value::Object(message)) {
            self.take_pending(id);
            return Err(Error::Io(error));
        }
        Ok(id)
    }

    fn take_pending(&self, id: u64) -> Option<Answer> {
        lock(&self.inner.pending).remove(&id)
    }

    /// Send a notification, which gets no answer.
    pub fn notify(&self, method: &str, params: Option<Value>) -> io::Result<()> {
        let mut message = Map::new();
        message.insert("jsonrpc".into(), json!("2.0"));
        message.insert("method".into(), json!(method));
        if let Some(params) = params {
            message.insert("params".into(), params);
        }
        self.send(&Value::Object(message))
    }

    /// Whether the connection has closed.
    pub fn is_closed(&self) -> bool {
        *lock(&self.inner.closed)
    }

    /// Wait until the connection closes.
    pub fn wait_closed(&self) {
        let mut closed = lock(&self.inner.closed);
        while !*closed {
            closed = self
                .inner
                .closed_signal
                .wait(closed)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
        }
    }

    /// Close the connection; the reader thread ends and waiting calls fail.
    pub fn close(&self) {
        let writer = lock(&self.inner.writer);
        let _ = writer.shutdown(std::net::Shutdown::Both);
    }

    fn send(&self, message: &Value) -> io::Result<()> {
        let mut bytes = pyjson::dumps_compact(message).into_bytes();
        bytes.push(ETX);
        let mut writer = lock(&self.inner.writer);
        writer.write_all(&bytes)
    }

    fn read_loop(&self, mut reader: UnixStream, handler: Arc<dyn Handler>) {
        let mut buffer = Vec::new();
        let mut chunk = vec![0u8; 65536];
        // Bytes at the buffer's start already searched for an ETX, so a long message isn't searched again with
        // each piece of it that arrives.
        let mut searched = 0;
        loop {
            match reader.read(&mut chunk) {
                Ok(0) | Err(_) => break,
                Ok(count) => buffer.extend_from_slice(&chunk[..count]),
            }
            let mut start = 0;
            while let Some(offset) = buffer[searched..].iter().position(|byte| *byte == ETX) {
                let end = searched + offset;
                let raw = &buffer[start..end];
                if !raw.iter().all(u8::is_ascii_whitespace) {
                    self.dispatch(raw, &handler);
                }
                start = end + 1;
                searched = start;
            }
            buffer.drain(..start);
            searched = buffer.len();
            if buffer.capacity() > KEEP_BUFFER && buffer.len() < chunk.len() {
                buffer.shrink_to(chunk.len());
            }
        }
        let answers: Vec<Answer> = {
            let mut pending = lock(&self.inner.pending);
            *lock(&self.inner.closed) = true;
            pending.drain().map(|(_, answer)| answer).collect()
        };
        // Outside the lock, so an answer's function may use the connection.
        for answer in answers {
            answer(Err(Error::Closed));
        }
        self.inner.closed_signal.notify_all();
    }

    fn dispatch(&self, raw: &[u8], handler: &Arc<dyn Handler>) {
        let Some(mut message) = Message::read(raw, handler.as_ref()) else {
            return;
        };
        if let Some(method) = message.method.take() {
            match message.id.take() {
                Some(id) => {
                    // A request whose params came after a method the handler doesn't take as a notification: read
                    // again whole, as requests are rare.
                    let params = if message.skipped {
                        match serde_json::from_slice::<Value>(raw) {
                            Ok(mut whole) => whole.get_mut("params").map(Value::take),
                            Err(_) => return,
                        }
                    } else {
                        message.params.take()
                    };
                    let params = match params {
                        None | Some(Value::Null) => Value::Object(Map::new()),
                        Some(params) => params,
                    };
                    let connection = self.clone();
                    let handler = Arc::clone(handler);
                    thread::spawn(move || {
                        let mut reply = Map::new();
                        reply.insert("jsonrpc".into(), json!("2.0"));
                        reply.insert("id".into(), id);
                        match handler.request(&connection, &method, params) {
                            Ok(result) => reply.insert("result".into(), result),
                            Err(error) => {
                                reply.insert("error".into(), json!({"code": error.code, "message": error.message}))
                            }
                        };
                        if !connection.is_closed() {
                            let _ = connection.send(&Value::Object(reply));
                        }
                    });
                }
                None if message.skipped || !handler.takes(&method) => {}
                None => handler.notification(self, &method, message.params.take()),
            }
            return;
        }
        let Some(id) = message.id.as_ref().and_then(Value::as_u64) else {
            return;
        };
        let Some(answer) = self.take_pending(id) else {
            return;
        };
        let result = match message.error.take() {
            Some(error) => {
                let error = error.as_object().cloned().unwrap_or_default();
                Err(Error::Rpc(RpcError {
                    code: error.get("code").and_then(Value::as_i64).unwrap_or(0),
                    message: error.get("message").and_then(Value::as_str).unwrap_or("").to_string(),
                }))
            }
            None => Ok(message.result.take().unwrap_or(Value::Null)),
        };
        answer(result);
    }
}

/// A message read in one pass. Once its `method` is read, a notification the handler doesn't take has its `params`
/// skipped rather than built: Moonraker writes `method` before `params`, so process stats and the like each second
/// cost a scan and no allocation.
#[derive(Default)]
struct Message {
    /// The method, when it is text.
    method: Option<String>,
    id: Option<Value>,
    params: Option<Value>,
    result: Option<Value>,
    error: Option<Value>,
    /// `params` was skipped for a method the handler doesn't take.
    skipped: bool,
}

impl Message {
    /// The message in `raw`, or None when it isn't one JSON object.
    fn read(raw: &[u8], handler: &dyn Handler) -> Option<Message> {
        let mut de = serde_json::Deserializer::from_slice(raw);
        let message = serde::de::DeserializeSeed::deserialize(Seed(handler), &mut de).ok()?;
        de.end().ok()?;
        Some(message)
    }
}

struct Seed<'h>(&'h dyn Handler);

impl<'de> serde::de::DeserializeSeed<'de> for Seed<'_> {
    type Value = Message;

    fn deserialize<D: serde::Deserializer<'de>>(self, deserializer: D) -> Result<Message, D::Error> {
        deserializer.deserialize_map(self)
    }
}

impl<'de> serde::de::Visitor<'de> for Seed<'_> {
    type Value = Message;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("a JSON-RPC message")
    }

    fn visit_map<M: serde::de::MapAccess<'de>>(self, mut map: M) -> Result<Message, M::Error> {
        let mut message = Message::default();
        while let Some(key) = map.next_key::<std::borrow::Cow<'de, str>>()? {
            match key.as_ref() {
                // A method that isn't text makes the message an answer, as before.
                "method" => message.method = map.next_value::<Value>()?.as_str().map(str::to_string),
                "id" => message.id = Some(map.next_value()?),
                "params" => match &message.method {
                    Some(method) if message.id.is_none() && !self.0.takes(method) => {
                        map.next_value::<serde::de::IgnoredAny>()?;
                        message.skipped = true;
                    }
                    _ => message.params = Some(map.next_value()?),
                },
                "result" => message.result = Some(map.next_value()?),
                "error" => message.error = Some(map.next_value()?),
                _ => {
                    map.next_value::<serde::de::IgnoredAny>()?;
                }
            }
        }
        Ok(message)
    }
}

/// A connection to Klipper's API socket, kept between requests and made again when one fails.
pub struct KlipperLink {
    path: PathBuf,
    timeout: Duration,
    stream: Option<UnixStream>,
    /// What was read past the last answer.
    buffer: Vec<u8>,
    next_id: u64,
}

impl KlipperLink {
    /// A link to the socket at `path`, which has `timeout` for each answer.
    pub fn new(path: &Path, timeout: Duration) -> KlipperLink {
        KlipperLink {
            path: path.into(),
            timeout,
            stream: None,
            buffer: Vec::new(),
            next_id: 0,
        }
    }

    /// Ask Klipper and return the answer's `result`. A kept connection Klipper closed since, as a restart does, fails
    /// at once, and the request goes once more on a new one.
    pub fn request(&mut self, method: &str, params: Value) -> Result<Value, Error> {
        let kept = self.stream.is_some();
        match self.send(method, &params) {
            Err(Error::Closed | Error::Io(_)) if kept => self.send(method, &params),
            answer => answer,
        }
    }

    fn send(&mut self, method: &str, params: &Value) -> Result<Value, Error> {
        let answer = self.exchange(method, params);
        if !matches!(answer, Ok(_) | Err(Error::Rpc(_))) {
            // What the connection holds now isn't known: the next request makes a new one.
            self.stream = None;
        }
        answer
    }

    fn exchange(&mut self, method: &str, params: &Value) -> Result<Value, Error> {
        let deadline = Instant::now() + self.timeout;
        if self.stream.is_none() {
            let stream = UnixStream::connect(&self.path)?;
            stream.set_write_timeout(Some(self.timeout))?;
            self.stream = Some(stream);
            self.buffer.clear();
        }
        let stream = self.stream.as_mut().unwrap();
        self.next_id += 1;
        let id = json!(self.next_id);
        let mut request = pyjson::dumps(&json!({"id": id, "method": method, "params": params})).into_bytes();
        request.push(ETX);
        stream.write_all(&request)?;
        // On the stack: musl maps and unmaps a heap buffer this size on each call.
        let mut chunk = [0u8; 16384];
        loop {
            while let Some(end) = self.buffer.iter().position(|byte| *byte == ETX) {
                let raw: Vec<u8> = self.buffer.drain(..=end).collect();
                let message: Value = serde_json::from_slice(&raw[..raw.len() - 1])
                    .map_err(|error| Error::Io(io::Error::new(io::ErrorKind::InvalidData, error)))?;
                if message.get("id") != Some(&id) {
                    continue;
                }
                if let Some(error) = message.get("error") {
                    return Err(Error::Rpc(RpcError::new(
                        error.get("code").and_then(Value::as_i64).unwrap_or(0),
                        error.get("message").and_then(Value::as_str).unwrap_or(""),
                    )));
                }
                return Ok(message.get("result").cloned().unwrap_or(Value::Null));
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err(Error::Timeout);
            }
            stream.set_read_timeout(Some(left))?;
            match stream.read(&mut chunk) {
                Ok(0) => return Err(Error::Closed),
                Ok(count) => self.buffer.extend_from_slice(&chunk[..count]),
                Err(error) if matches!(error.kind(), io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut) => {
                    return Err(Error::Timeout)
                }
                Err(error) => return Err(Error::Io(error)),
            }
        }
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::os::unix::net::UnixListener;

    /// A stand-in for Moonraker's socket that answers each call by `answer`, takes messages to send the client, and
    /// records what it received.
    pub struct FakeMoonraker {
        pub path: PathBuf,
        pub received: Arc<Mutex<Vec<Value>>>,
        pub to_client: mpsc::Sender<Value>,
    }

    impl FakeMoonraker {
        pub fn start(name: &str, answer: fn(&Value) -> Option<Value>) -> FakeMoonraker {
            let path = std::env::temp_dir().join(format!("vo-mr-{name}-{}.sock", std::process::id()));
            let _ = std::fs::remove_file(&path);
            let listener = UnixListener::bind(&path).unwrap();
            let received = Arc::new(Mutex::new(Vec::new()));
            let (to_client, outgoing) = mpsc::channel::<Value>();
            let log = Arc::clone(&received);
            thread::spawn(move || {
                let (stream, _) = listener.accept().unwrap();
                let mut writer = stream.try_clone().unwrap();
                let mut sender = writer.try_clone().unwrap();
                thread::spawn(move || {
                    for message in outgoing {
                        let mut bytes = serde_json::to_vec(&message).unwrap();
                        bytes.push(ETX);
                        if sender.write_all(&bytes).is_err() {
                            break;
                        }
                    }
                });
                let mut reader = stream;
                let mut buffer = Vec::new();
                let mut chunk = [0u8; 4096];
                while let Ok(count) = reader.read(&mut chunk) {
                    if count == 0 {
                        break;
                    }
                    buffer.extend_from_slice(&chunk[..count]);
                    while let Some(end) = buffer.iter().position(|byte| *byte == ETX) {
                        let raw: Vec<u8> = buffer.drain(..=end).collect();
                        let message: Value = serde_json::from_slice(&raw[..raw.len() - 1]).unwrap();
                        log.lock().unwrap().push(message.clone());
                        if let Some(reply) = answer(&message) {
                            let mut bytes = serde_json::to_vec(&reply).unwrap();
                            bytes.push(ETX);
                            writer.write_all(&bytes).unwrap();
                        }
                    }
                }
            });
            FakeMoonraker {
                path,
                received,
                to_client,
            }
        }
    }

    fn echo(message: &Value) -> Option<Value> {
        let method = message.get("method")?.as_str()?;
        let id = message.get("id")?.clone();
        Some(match method {
            "server.info" => json!({"jsonrpc": "2.0", "id": id, "result": {"klippy_state": "ready"}}),
            "fail" => json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32601, "message": "Method not found"}}),
            "silent" => return None,
            _ => json!({"jsonrpc": "2.0", "id": id, "result": message.get("params").cloned().unwrap_or(Value::Null)}),
        })
    }

    struct Agent {
        notified: Mutex<Vec<(String, Option<Value>)>>,
    }

    impl Handler for Agent {
        fn request(&self, _connection: &Connection, method: &str, params: Value) -> Result<Value, RpcError> {
            match method {
                "box_count" => Ok(json!({"count": params.get("extra").cloned().unwrap_or(json!(0))})),
                _ => Err(RpcError::new(-32601, "Method not found")),
            }
        }

        fn notification(&self, _connection: &Connection, method: &str, params: Option<Value>) {
            self.notified.lock().unwrap().push((method.to_string(), params));
        }

        fn takes(&self, method: &str) -> bool {
            method != "notify_proc_stat_update"
        }
    }

    #[test]
    fn a_notification_not_taken_is_read_without_its_params() {
        let agent = Agent {
            notified: Mutex::new(Vec::new()),
        };
        let read = |raw: &str| Message::read(raw.as_bytes(), &agent).map(|m| (m.method, m.id, m.params, m.skipped));
        assert_eq!(
            read(r#"{"jsonrpc":"2.0","method":"notify_proc_stat_update","params":[{"a":[1,{"b":null}]}]}"#),
            Some((Some("notify_proc_stat_update".into()), None, None, true))
        );
        assert_eq!(
            read(r#"{"jsonrpc":"2.0","method":"notify_status_update","params":[{"x":1}]}"#),
            Some((
                Some("notify_status_update".into()),
                None,
                Some(json!([{"x": 1}])),
                false
            ))
        );
        // Params before the method are read, as nothing says yet whether they're wanted.
        assert_eq!(
            read(r#"{"params":[1],"method":"notify_proc_stat_update"}"#),
            Some((Some("notify_proc_stat_update".into()), None, Some(json!([1])), false))
        );
        assert_eq!(
            read(r#"{"method":"notify_\u0073tatus","id":null}"#),
            Some((Some("notify_status".into()), Some(Value::Null), None, false))
        );
        assert_eq!(read(r#"{"id":3,"result":{}}"#).map(|m| m.1), Some(Some(json!(3))));
        assert_eq!(read(r#"{"method":5}"#).map(|m| m.0), Some(None));
        // A request named like a notification not taken: its params are read again when it turns out to have an id.
        assert_eq!(
            read(r#"{"method":"notify_proc_stat_update","params":[1],"id":9}"#),
            Some((Some("notify_proc_stat_update".into()), Some(json!(9)), None, true))
        );
        assert!(read("[1]").is_none());
        assert!(read(r#"{"id":3} x"#).is_none(), "one object only");
    }

    #[test]
    fn calls_get_their_results_and_errors() {
        let fake = FakeMoonraker::start("calls", echo);
        let connection = Connection::connect(&fake.path, Arc::new(NoHandler)).unwrap();
        let info = connection.call("server.info", None, Duration::from_secs(5)).unwrap();
        assert_eq!(info, json!({"klippy_state": "ready"}));
        let echoed = connection
            .call("server.echo", Some(json!({"a": [1, "é"]})), Duration::from_secs(5))
            .unwrap();
        assert_eq!(echoed, json!({"a": [1, "é"]}));
        match connection.call("fail", None, Duration::from_secs(5)) {
            Err(Error::Rpc(error)) => assert_eq!(error, RpcError::new(-32601, "Method not found")),
            other => panic!("{other:?}"),
        }
        assert!(matches!(
            connection.call("silent", None, Duration::from_millis(100)),
            Err(Error::Timeout)
        ));
        let first = fake.received.lock().unwrap()[0].clone();
        assert_eq!(first, json!({"jsonrpc": "2.0", "method": "server.info", "id": 1}));
    }

    #[test]
    fn calls_answered_later_reach_their_function() {
        let fake = FakeMoonraker::start("then", echo);
        let connection = Connection::connect(&fake.path, Arc::new(NoHandler)).unwrap();
        let (sender, answers) = mpsc::channel();
        for method in ["server.info", "fail", "silent"] {
            let sender = sender.clone();
            connection
                .call_then(method, None, move |result| {
                    sender
                        .send((method, result.map_err(|error| error.to_string())))
                        .unwrap()
                })
                .unwrap();
        }
        let wait = || answers.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(wait(), ("server.info", Ok(json!({"klippy_state": "ready"}))));
        assert_eq!(wait(), ("fail", Err("-32601 Method not found".to_string())));
        connection.close();
        assert_eq!(wait(), ("silent", Err("Moonraker connection closed".to_string())));
        connection.wait_closed();
        assert!(matches!(
            connection.call_then("server.info", None, |_| ()),
            Err(Error::Closed)
        ));
    }

    #[test]
    fn requests_and_notifications_from_moonraker_reach_the_handler() {
        let fake = FakeMoonraker::start("requests", |_| None);
        let agent = Arc::new(Agent {
            notified: Mutex::new(Vec::new()),
        });
        let _connection = Connection::connect(&fake.path, agent.clone()).unwrap();
        // A notification the handler doesn't take is dropped.
        fake.to_client
            .send(json!({"jsonrpc": "2.0", "method": "notify_proc_stat_update", "params": [{"cpu": 1}]}))
            .unwrap();
        fake.to_client
            .send(json!({"jsonrpc": "2.0", "method": "notify_status_update", "params": [{"x": 1}]}))
            .unwrap();
        fake.to_client
            .send(json!({"jsonrpc": "2.0", "method": "box_count", "params": {"extra": 2}, "id": 7}))
            .unwrap();
        fake.to_client
            .send(json!({"jsonrpc": "2.0", "method": "nothing", "id": "eight"}))
            .unwrap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while fake.received.lock().unwrap().len() < 2 && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(10));
        }
        let mut received = fake.received.lock().unwrap().clone();
        received.sort_by_key(|message| message["id"].to_string());
        assert_eq!(
            received,
            [
                json!({"jsonrpc": "2.0", "id": "eight", "error": {"code": -32601, "message": "Method not found"}}),
                json!({"jsonrpc": "2.0", "id": 7, "result": {"count": 2}}),
            ]
        );
        assert_eq!(
            *agent.notified.lock().unwrap(),
            [("notify_status_update".to_string(), Some(json!([{"x": 1}])))]
        );
    }

    #[test]
    fn a_closed_connection_fails_waiting_calls() {
        let fake = FakeMoonraker::start("closed", |_| None);
        let connection = Connection::connect(&fake.path, Arc::new(NoHandler)).unwrap();
        let caller = connection.clone();
        let waiting = thread::spawn(move || caller.call("silent", None, Duration::from_secs(30)));
        thread::sleep(Duration::from_millis(50));
        connection.close();
        assert!(matches!(waiting.join().unwrap(), Err(Error::Closed)));
        connection.wait_closed();
        assert!(matches!(
            connection.call("server.info", None, Duration::from_secs(1)),
            Err(Error::Closed)
        ));
    }

    #[test]
    fn one_question_to_klippers_socket() {
        let fake = FakeMoonraker::start("once", |message| {
            Some(json!({"id": message["id"], "result": {"state": "ready", "asked": message["method"]}}))
        });
        let result = KlipperLink::new(&fake.path, Duration::from_secs(5))
            .request("info", json!({}))
            .unwrap();
        assert_eq!(result, json!({"state": "ready", "asked": "info"}));
        assert_eq!(
            fake.received.lock().unwrap()[0],
            json!({"id": 1, "method": "info", "params": {}})
        );
    }
}
