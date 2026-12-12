//! A page's WebSocket, written one frame at a time by whichever thread has something to say.

use std::io::{self, Write};
use std::net::{Shutdown, TcpStream};
use std::os::fd::AsRawFd;
use std::sync::{Mutex, TryLockError};

use serde_json::Value;
use vo_common::pyjson;

use vo_http::websocket::{self, OP_BINARY, OP_CLOSE, OP_PING, OP_TEXT};

pub struct Peer {
    pub id: u64,
    /// The socket, apart from the writer's lock, so closing never waits on a blocked write.
    socket: TcpStream,
    writer: Mutex<TcpStream>,
}

impl Peer {
    pub fn new(id: u64, socket: TcpStream, writer: TcpStream) -> Peer {
        Peer {
            id,
            socket,
            writer: Mutex::new(writer),
        }
    }

    pub fn write(&self, data: &[u8]) -> io::Result<()> {
        self.writer
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .write_all(data)
    }

    pub fn send(&self, opcode: u8, payload: &[u8]) -> io::Result<()> {
        self.write(&websocket::frame(opcode, payload))
    }

    pub fn send_json(&self, message: &Value) -> io::Result<()> {
        self.send(OP_TEXT, pyjson::dumps_compact(message).as_bytes())
    }

    pub fn send_binary(&self, data: &[u8]) -> io::Result<()> {
        self.send(OP_BINARY, data)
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
        let frame = websocket::frame(OP_PING, b"");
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
