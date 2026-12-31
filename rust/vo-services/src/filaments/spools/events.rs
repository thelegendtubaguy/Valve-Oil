//! The `spool` WebSocket, which tells Moonraker of every change to a spool as Spoolman does.

use std::io::Write;
use std::net::{Shutdown, TcpStream};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc::{sync_channel, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{json, Value};
use vo_common::jobs::now_utc;
use vo_common::pyjson;
use vo_http::websocket::{self, Connection};

/// The messages a client may fall behind by before it is dropped.
const WAITING: usize = 64;
/// How long a client may take no bytes before it is dropped.
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
/// The longest message a client may send. Moonraker sends only pings and a close.
const MAX_MESSAGE: u64 = 4096;

struct Client {
    id: u64,
    messages: SyncSender<Arc<Vec<u8>>>,
    stream: TcpStream,
}

/// The clients that are told of changes.
#[derive(Default)]
pub struct Hub {
    clients: Mutex<Vec<Client>>,
    next_id: AtomicU64,
}

impl Hub {
    /// Tell every client of a change, without waiting for any. One too far behind is dropped.
    pub fn send(&self, kind: &str, spool: Value) {
        let mut clients = self.clients.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if clients.is_empty() {
            return;
        }
        let event = json!({"type": kind, "resource": "spool", "date": now_utc(), "payload": spool});
        let frame = Arc::new(websocket::frame(websocket::OP_TEXT, pyjson::dumps(&event).as_bytes()));
        clients.retain(|client| {
            let kept = client.messages.try_send(Arc::clone(&frame)).is_ok();
            if !kept {
                let _ = client.stream.shutdown(Shutdown::Both);
            }
            kept
        });
    }

    /// Serve a client until it leaves, answering its pings.
    pub fn serve(&self, mut connection: Connection) {
        let (Ok(mut writer), Ok(stream)) = (connection.stream.try_clone(), connection.stream.try_clone()) else {
            return;
        };
        let _ = writer.set_write_timeout(Some(WRITE_TIMEOUT));
        let (messages, waiting) = sync_channel::<Arc<Vec<u8>>>(WAITING);
        let writing = std::thread::spawn(move || {
            while let Ok(message) = waiting.recv() {
                if writer.write_all(&message).is_err() {
                    break;
                }
            }
            // Ends the reading too.
            let _ = writer.shutdown(Shutdown::Both);
        });
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        self.clients
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .push(Client {
                id,
                messages: messages.clone(),
                stream,
            });
        while let Ok((opcode, payload)) = connection.read_message(MAX_MESSAGE) {
            let answer = match opcode {
                websocket::OP_PING => websocket::OP_PONG,
                websocket::OP_CLOSE => websocket::OP_CLOSE,
                _ => continue,
            };
            let sent = messages.try_send(Arc::new(websocket::frame(answer, &payload)));
            if sent.is_err() || opcode == websocket::OP_CLOSE {
                break;
            }
        }
        self.clients
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .retain(|client| client.id != id);
        // The writer sends what is left, such as the answer to a close, and ends.
        drop(messages);
        let _ = writing.join();
    }
}
