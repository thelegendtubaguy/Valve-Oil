//! The little of WebSocket (RFC 6455) Valve Oil's services need: the upgrade request, the accept key, and frames.
//!
//! The remote screen and the SSH console serve their one route with [`listen`], which limits a request's head. A
//! [`crate::Server`]'s request becomes a WebSocket through [`crate::Request::websocket`].

use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::net::{Shutdown, TcpListener, TcpStream};
use std::os::fd::AsRawFd;
use std::sync::mpsc::{sync_channel, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex, TryLockError};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::Value;
use vo_common::{lock, pyjson};

pub const OP_TEXT: u8 = 0x1;
pub const OP_BINARY: u8 = 0x2;
pub const OP_CLOSE: u8 = 0x8;
pub const OP_PING: u8 = 0x9;
pub const OP_PONG: u8 = 0xA;
const GUID: &str = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

/// A connection's socket with what has been read from it but not yet used.
pub struct Connection {
    pub stream: TcpStream,
    buffer: Vec<u8>,
    /// The server's hold on a connection taken from it, which shuts the socket down when dropped.
    _server: Option<Box<dyn crate::ReadWrite + Send>>,
}

/// Why a session ended other than by the peer.
#[derive(Debug)]
pub enum Ended {
    Io(io::Error),
    Protocol,
}

impl Ended {
    /// What failed; None when the client left or sent what isn't a message.
    pub fn failure(&self) -> Option<&io::Error> {
        use io::ErrorKind::{BrokenPipe, ConnectionAborted, ConnectionReset, NotConnected, UnexpectedEof};
        match self {
            Ended::Io(error)
                if !matches!(
                    error.kind(),
                    UnexpectedEof | ConnectionReset | ConnectionAborted | BrokenPipe | NotConnected
                ) =>
            {
                Some(error)
            }
            _ => None,
        }
    }
}

impl From<io::Error> for Ended {
    fn from(error: io::Error) -> Ended {
        Ended::Io(error)
    }
}

impl Connection {
    /// A connection a [`crate::Server`] handed over, read and written through `stream`, another descriptor of the
    /// same socket.
    pub(crate) fn taken(stream: TcpStream, server: Box<dyn crate::ReadWrite + Send>) -> Connection {
        Connection {
            stream,
            buffer: Vec::new(),
            _server: Some(server),
        }
    }

    /// The request head, through its blank line; None for one that is too long, comes too slowly, or isn't.
    fn read_head(&mut self, timeout: Duration) -> Option<Vec<u8>> {
        let deadline = Instant::now() + timeout;
        let mut chunk = [0u8; 4096];
        loop {
            if let Some(end) = self.buffer.windows(4).position(|window| window == b"\r\n\r\n") {
                if end > HEAD_LIMIT {
                    return None;
                }
                let rest = self.buffer.split_off(end + 4);
                return Some(std::mem::replace(&mut self.buffer, rest));
            }
            // asyncio's readuntil gives up once the separator can't start within the limit.
            if self.buffer.len() + 1 > HEAD_LIMIT + 4 {
                return None;
            }
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || self.stream.set_read_timeout(Some(left)).is_err() {
                return None;
            }
            match self.stream.read(&mut chunk) {
                Ok(0) | Err(_) => return None,
                Ok(count) => self.buffer.extend_from_slice(&chunk[..count]),
            }
        }
    }

    fn read_exact(&mut self, out: &mut [u8]) -> io::Result<()> {
        let buffered = out.len().min(self.buffer.len());
        out[..buffered].copy_from_slice(&self.buffer[..buffered]);
        self.buffer.drain(..buffered);
        self.stream.read_exact(&mut out[buffered..])
    }

    /// The next message from the client: final, masked, without extensions, and at most `limit` bytes.
    pub fn read_message(&mut self, limit: u64) -> Result<(u8, Vec<u8>), Ended> {
        let mut head = [0u8; 2];
        self.read_exact(&mut head)?;
        let opcode = head[0] & 0x0F;
        let mut length = u64::from(head[1] & 0x7F);
        if head[0] & 0x80 == 0 || head[1] & 0x80 == 0 || head[0] & 0x70 != 0 {
            return Err(Ended::Protocol);
        }
        if length == 126 {
            let mut extended = [0u8; 2];
            self.read_exact(&mut extended)?;
            length = u64::from(u16::from_be_bytes(extended));
        } else if length == 127 {
            let mut extended = [0u8; 8];
            self.read_exact(&mut extended)?;
            length = u64::from_be_bytes(extended);
        }
        if length > limit {
            return Err(Ended::Protocol);
        }
        let mut mask = [0u8; 4];
        self.read_exact(&mut mask)?;
        let mut payload = vec![0u8; length as usize];
        self.read_exact(&mut payload)?;
        for (index, byte) in payload.iter_mut().enumerate() {
            *byte ^= mask[index % 4];
        }
        Ok((opcode, payload))
    }
}

/// How long a client may take no bytes before it is dropped.
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
/// The messages a client may fall behind by before it is dropped.
pub const WAITING: usize = 64;
/// The longest message a client of a [`Hub`] may send. It sends only pings, pongs, and a close.
const MAX_MESSAGE: u64 = 4096;

struct Client {
    id: u64,
    messages: SyncSender<Arc<Vec<u8>>>,
    stream: TcpStream,
}

/// The clients of a route that tells all of them the same. A thread of its own writes to each, so none waits for another.
pub struct Hub {
    clients: Mutex<(Vec<Client>, u64)>,
    most: usize,
    ping: Duration,
}

impl Hub {
    /// A hub for `most` clients at once, each of which gets a ping when it was told nothing for `ping`.
    pub fn new(most: usize, ping: Duration) -> Hub {
        Hub {
            clients: Mutex::default(),
            most,
            ping,
        }
    }

    /// Send every client the text `message` makes, without waiting for any. One too far behind is dropped.
    pub fn send(&self, message: impl FnOnce() -> String) {
        let clients = &mut lock(&self.clients).0;
        if clients.is_empty() {
            return;
        }
        let frame = Arc::new(frame(OP_TEXT, message().as_bytes()));
        clients.retain(|client| {
            let kept = client.messages.try_send(Arc::clone(&frame)).is_ok();
            if !kept {
                let _ = client.stream.shutdown(Shutdown::Both);
            }
            kept
        });
    }

    /// Serve a client until it leaves, starting with the texts in `first` and answering its pings. `joined` runs once it
    /// gets what [`Hub::send`] sends.
    pub fn serve(&self, mut connection: Connection, first: Vec<String>, joined: impl FnOnce()) {
        let (Ok(mut writer), Ok(stream)) = (connection.stream.try_clone(), connection.stream.try_clone()) else {
            return;
        };
        let _ = writer.set_write_timeout(Some(WRITE_TIMEOUT));
        let (messages, waiting) = sync_channel::<Arc<Vec<u8>>>(WAITING);
        for message in first {
            let _ = messages.try_send(Arc::new(frame(OP_TEXT, message.as_bytes())));
        }
        let id = {
            let (clients, next) = &mut *lock(&self.clients);
            if clients.len() >= self.most {
                return;
            }
            *next += 1;
            clients.push(Client {
                id: *next,
                messages: messages.clone(),
                stream,
            });
            *next
        };
        joined();
        let ping = self.ping;
        let writing = thread::spawn(move || {
            loop {
                let message = match waiting.recv_timeout(ping) {
                    Ok(message) => message,
                    Err(RecvTimeoutError::Timeout) => Arc::new(frame(OP_PING, b"")),
                    Err(RecvTimeoutError::Disconnected) => break,
                };
                if writer.write_all(&message).is_err() {
                    break;
                }
            }
            // Ends the reading too.
            let _ = writer.shutdown(Shutdown::Both);
        });
        while let Ok((opcode, payload)) = connection.read_message(MAX_MESSAGE) {
            let answer = match opcode {
                OP_PING => OP_PONG,
                OP_CLOSE => OP_CLOSE,
                _ => continue,
            };
            let sent = messages.try_send(Arc::new(frame(answer, &payload)));
            if sent.is_err() || opcode == OP_CLOSE {
                break;
            }
        }
        lock(&self.clients).0.retain(|client| client.id != id);
        // The writer sends what is left, such as the answer to a close, and ends.
        drop(messages);
        let _ = writing.join();
    }
}

/// The longest request head taken, and how long it may take to come.
const HEAD_LIMIT: usize = 16384;
const HEAD_TIMEOUT: Duration = Duration::from_secs(10);
/// A page that takes no bytes for this long is dropped rather than holding its threads forever.
const PAGE_WRITE_TIMEOUT: Duration = Duration::from_secs(60);

/// Serve the route `/ws` of `listener` on threads of its own: each request for a WebSocket from the same origin goes to
/// `take` on a thread of its own, and any other is refused. It waits for a slow head only so long and takes one only so
/// long, unlike a [`crate::Server`].
pub fn listen(listener: TcpListener, take: impl Fn(Handshake) + Send + Sync + 'static) {
    let take = Arc::new(take);
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let take = Arc::clone(&take);
            thread::spawn(move || {
                if let Some(handshake) = Handshake::read(stream, HEAD_TIMEOUT) {
                    take(handshake);
                }
            });
        }
    });
}

/// A page's request for a WebSocket that passed its checks and waits for its answer.
pub struct Handshake {
    connection: Connection,
    key: String,
}

impl Handshake {
    fn read(stream: TcpStream, timeout: Duration) -> Option<Handshake> {
        let _ = stream.set_nodelay(true);
        let _ = stream.set_write_timeout(Some(PAGE_WRITE_TIMEOUT));
        let mut connection = Connection {
            stream,
            buffer: Vec::new(),
            _server: None,
        };
        let head = connection.read_head(timeout)?;
        match checked(&head)? {
            Ok(key) => Some(Handshake { connection, key }),
            Err(refusal) => {
                reject(connection.stream, refusal);
                None
            }
        }
    }

    /// The writing side of the connection, under the ID `id`.
    pub fn peer(&self, id: u64) -> io::Result<Peer> {
        Peer::new(id, &self.connection)
    }

    /// Refuse a page there is no room for.
    pub fn refuse(self) {
        reject(self.connection.stream, "503 Service Unavailable");
    }

    /// Answer that the connection is a WebSocket from here on.
    pub fn accept(mut self) -> io::Result<Connection> {
        let accept = accept_key(&self.key);
        self.connection.stream.write_all(
            format!(
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\
                 Sec-WebSocket-Accept: {accept}\r\n\r\n"
            )
            .as_bytes(),
        )?;
        self.connection.stream.set_read_timeout(None)?;
        Ok(self.connection)
    }
}

/// The key of a request head for a WebSocket on `/ws` from the same origin, or the status it is refused with. None when
/// its request line isn't three parts.
fn checked(head: &[u8]) -> Option<Result<String, &'static str>> {
    let text: String = head.iter().map(|&byte| byte as char).collect();
    let mut lines = text.split("\r\n");
    let mut parts = lines.next()?.splitn(3, ' ');
    let (method, target, _) = (parts.next()?, parts.next()?, parts.next()?);
    let mut headers = HashMap::new();
    for (name, value) in lines.filter_map(|line| line.split_once(':')) {
        headers.insert(name.trim().to_lowercase(), value.trim());
    }
    let header = |name: &str| headers.get(name).copied().unwrap_or("");
    let key = header("sec-websocket-key");
    Some(if method != "GET" || split_url(target).1 != "/ws" {
        Err("404 Not Found")
    } else if !key.is_ascii()
        || !is_handshake(
            header("upgrade"),
            header("connection"),
            header("sec-websocket-version"),
            key,
        )
    {
        Err("400 Bad Request")
    } else if !same_origin(header("origin"), header("host")) {
        Err("403 Forbidden")
    } else {
        Ok(key.to_string())
    })
}

/// A plain HTTP refusal, after which the connection closes.
fn reject(mut stream: TcpStream, status: &str) {
    let _ = stream.write_all(format!("HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").as_bytes());
}

/// A page's WebSocket, written one frame at a time by whichever thread has something to say.
pub struct Peer {
    pub id: u64,
    /// The socket, apart from the writer's lock, so closing never waits on a blocked write.
    socket: TcpStream,
    writer: Mutex<TcpStream>,
}

impl Peer {
    pub fn new(id: u64, connection: &Connection) -> io::Result<Peer> {
        Ok(Peer {
            id,
            socket: connection.stream.try_clone()?,
            writer: Mutex::new(connection.stream.try_clone()?),
        })
    }

    /// Write whole frames.
    pub fn write(&self, frames: &[u8]) -> io::Result<()> {
        lock(&self.writer).write_all(frames)
    }

    pub fn send(&self, opcode: u8, payload: &[u8]) -> io::Result<()> {
        self.write(&frame(opcode, payload))
    }

    pub fn send_json(&self, message: &Value) -> io::Result<()> {
        self.send(OP_TEXT, pyjson::dumps_compact(message).as_bytes())
    }

    /// Ping the page without waiting: the service's timers send it, and a page that stopped reading mustn't hold them
    /// up. A page being written to isn't silent, so it isn't pinged; one whose socket is full is dropped by the write
    /// that filled it.
    pub fn ping(&self) {
        let writer = match self.writer.try_lock() {
            Ok(writer) => writer,
            Err(TryLockError::Poisoned(poisoned)) => poisoned.into_inner(),
            Err(TryLockError::WouldBlock) => return,
        };
        let frame = frame(OP_PING, b"");
        // SAFETY: send(2) reads `frame.len()` bytes from the live frame on the socket the writer owns.
        let sent = unsafe {
            libc::send(
                writer.as_raw_fd(),
                frame.as_ptr().cast(),
                frame.len(),
                libc::MSG_DONTWAIT,
            )
        };
        if sent == frame.len() as isize {
            return;
        }
        let full = sent < 0 && io::Error::last_os_error().kind() == io::ErrorKind::WouldBlock;
        if !full {
            // Gone, or part of a frame written, which the page can't read past.
            drop(writer);
            self.close();
        }
    }

    /// Say goodbye and drop the connection; the page's reader thread then ends.
    pub fn close_with(&self, code: u16) {
        let _ = self.send(OP_CLOSE, &code.to_be_bytes());
        self.close();
    }

    pub fn close(&self) {
        let _ = self.socket.shutdown(Shutdown::Both);
    }
}

/// Whether an upgrade request's `Upgrade`, `Connection`, `Sec-WebSocket-Version`, and `Sec-WebSocket-Key` headers
/// (empty when missing) make it a WebSocket handshake. One that isn't is refused with 400.
pub(crate) fn is_handshake(upgrade: &str, connection: &str, version: &str, key: &str) -> bool {
    upgrade.to_lowercase() == "websocket"
        && connection
            .to_lowercase()
            .split(',')
            .any(|item| item.trim() == "upgrade")
        && version == "13"
        && !key.is_empty()
}

/// Whether a browser's `Origin` names the address the request was sent to (`Host`). Browsers always send it, so
/// refusing other origins keeps unrelated pages from opening the socket. A request without one isn't from a page.
pub fn same_origin(origin: &str, host: &str) -> bool {
    origin.is_empty() || split_url(origin).0.to_lowercase() == host.to_lowercase()
}

/// A URL's network location and path, as Python's urllib.parse.urlsplit splits them.
fn split_url(url: &str) -> (&str, &str) {
    let mut rest = url;
    if let Some(colon) = rest.find(':') {
        let scheme = &rest[..colon];
        if colon > 0
            && scheme.starts_with(|c: char| c.is_ascii_alphabetic())
            && scheme.chars().all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c))
        {
            rest = &rest[colon + 1..];
        }
    }
    let mut netloc = "";
    if let Some(after) = rest.strip_prefix("//") {
        let end = after.find(['/', '?', '#']).unwrap_or(after.len());
        netloc = &after[..end];
        rest = &after[end..];
    }
    let end = rest.find(['?', '#']).unwrap_or(rest.len());
    (netloc, &rest[..end])
}

/// Sec-WebSocket-Accept for a Sec-WebSocket-Key.
pub(crate) fn accept_key(key: &str) -> String {
    let digest = sha1_smol::Sha1::from(format!("{key}{GUID}")).digest().bytes();
    base64(&digest)
}

fn base64(data: &[u8]) -> String {
    const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for chunk in data.chunks(3) {
        let bytes = [chunk[0], *chunk.get(1).unwrap_or(&0), *chunk.get(2).unwrap_or(&0)];
        let value = u32::from(bytes[0]) << 16 | u32::from(bytes[1]) << 8 | u32::from(bytes[2]);
        for index in 0..4 {
            if index <= chunk.len() {
                out.push(ALPHABET[(value >> (18 - 6 * index) & 0x3F) as usize] as char);
            } else {
                out.push('=');
            }
        }
    }
    out
}

/// A final, unmasked server frame.
pub fn frame(opcode: u8, payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(payload.len() + 10);
    frame_into(&mut out, opcode, payload);
    out
}

/// [`frame`] appended to `out`, to reuse a buffer.
pub fn frame_into(out: &mut Vec<u8>, opcode: u8, payload: &[u8]) {
    out.push(0x80 | opcode);
    match payload.len() {
        length if length < 126 => out.push(length as u8),
        length if length < 1 << 16 => {
            out.push(126);
            out.extend_from_slice(&(length as u16).to_be_bytes());
        }
        length => {
            out.push(127);
            out.extend_from_slice(&(length as u64).to_be_bytes());
        }
    }
    out.extend_from_slice(payload);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_accept_key_is_rfc_6455s() {
        assert_eq!(accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");
        assert_eq!(base64(b"ab"), "YWI=");
        assert_eq!(base64(b"a"), "YQ==");
    }

    #[test]
    fn urls_split_as_urlsplit_splits_them() {
        assert_eq!(split_url("/ws?token=abc"), ("", "/ws"));
        assert_eq!(split_url("/ws#x"), ("", "/ws"));
        assert_eq!(split_url("http://Printer.local:81/x"), ("Printer.local:81", "/x"));
        assert_eq!(split_url("https://printer.local"), ("printer.local", ""));
        assert_eq!(split_url("null"), ("", "null"));
        assert_eq!(split_url("//host/ws"), ("host", "/ws"));
    }

    /// What [`checked`] makes of a request with `line` and these headers besides the ones a WebSocket needs.
    fn answer(line: &str, headers: &str) -> Option<Result<String, &'static str>> {
        checked(
            format!(
                "{line}\r\nHost: Printer.local\r\nUPGRADE :  WebSocket \r\nConnection: keep-alive, Upgrade\r\n\
                 Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: k\r\nbad line\r\n{headers}\r\n\r\n"
            )
            .as_bytes(),
        )
    }

    #[test]
    fn a_route_takes_only_a_websocket_from_the_same_origin() {
        let line = "GET /ws HTTP/1.1";
        for headers in ["", "Origin: http://printer.local", "Origin: https://PRINTER.local/"] {
            assert_eq!(answer(line, headers), Some(Ok("k".into())), "{headers}");
        }
        assert_eq!(answer("GET /ws?token=a HTTP/1.1", ""), Some(Ok("k".into())));
        for (line, headers, status) in [
            ("POST /ws HTTP/1.1", "", "404 Not Found"),
            ("GET / HTTP/1.1", "", "404 Not Found"),
            ("GET /ws/extra HTTP/1.1", "", "404 Not Found"),
            // A later header replaces an earlier one.
            (line, "Upgrade: h2c", "400 Bad Request"),
            (line, "Connection: keep-alive", "400 Bad Request"),
            (line, "Sec-WebSocket-Version: 8", "400 Bad Request"),
            (line, "Sec-WebSocket-Key:", "400 Bad Request"),
            (line, "Sec-WebSocket-Key: k\u{e9}", "400 Bad Request"),
            (line, "Origin: http://evil.example", "403 Forbidden"),
            (line, "Origin: http://printer.local:8080", "403 Forbidden"),
            (line, "Origin: http://evil.example/printer.local", "403 Forbidden"),
            (line, "Origin: http://printer.local.evil.example", "403 Forbidden"),
            (line, "Origin: null", "403 Forbidden"),
        ] {
            assert_eq!(answer(line, headers), Some(Err(status)), "{line} {headers}");
        }
        assert_eq!(answer("GET /ws", ""), None);
    }

    #[test]
    fn a_head_that_is_too_long_is_dropped_without_an_answer() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        listen(listener, |handshake| handshake.refuse());
        let ask = |padding: usize| {
            let mut stream = TcpStream::connect(address).unwrap();
            let head = "GET /ws HTTP/1.1\r\nUpgrade: websocket\r\nConnection: upgrade\r\nSec-WebSocket-Version: 13\r\n\
                        Sec-WebSocket-Key: k\r\nX: ";
            let _ = stream.write_all(format!("{head}{}\r\n\r\n", "x".repeat(padding)).as_bytes());
            let mut answer = Vec::new();
            // Ends with a reset when it was dropped with bytes unread.
            let _ = stream.read_to_end(&mut answer);
            String::from_utf8(answer).unwrap()
        };
        assert!(ask(16_000).starts_with("HTTP/1.1 503 Service Unavailable\r\n"));
        assert_eq!(ask(17_000), "");
    }

    #[test]
    fn a_head_that_comes_too_slowly_is_dropped_without_an_answer() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let mut client = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        client.write_all(b"GET /ws HTTP/1.1\r\nUpgrade: websocket\r\n").unwrap();
        let (stream, _) = listener.accept().unwrap();
        assert!(Handshake::read(stream, Duration::from_millis(50)).is_none());
        assert_eq!(client.read(&mut [0; 16]).unwrap(), 0);
    }

    #[test]
    fn handshakes_and_origins_are_checked() {
        assert!(is_handshake("WebSocket", "keep-alive, Upgrade", "13", "k"));
        assert!(!is_handshake("h2c", "Upgrade", "13", "k"));
        assert!(!is_handshake("websocket", "keep-alive", "13", "k"));
        assert!(!is_handshake("websocket", "upgrade", "8", "k"));
        assert!(!is_handshake("websocket", "upgrade", "13", ""));
        assert!(same_origin("", "printer.local"));
        assert!(same_origin("http://Printer.local", "printer.local"));
        assert!(same_origin("https://printer.local:8443", "printer.local:8443"));
        assert!(!same_origin("http://evil.example", "printer.local"));
        assert!(!same_origin("null", "printer.local"));
    }

    #[test]
    fn frames_use_the_shortest_length() {
        assert_eq!(frame(OP_PING, b""), vec![0x89, 0]);
        assert_eq!(frame(OP_BINARY, &[0; 200])[..4], [0x82, 126, 0, 200]);
        assert_eq!(
            frame(OP_BINARY, &[0; 70_000])[..10],
            [0x82, 127, 0, 0, 0, 0, 0, 1, 0x11, 0x70]
        );
    }
}
