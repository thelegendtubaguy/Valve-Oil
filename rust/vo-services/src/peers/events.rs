//! The `events` WebSocket, which sends the pages and the VO screen the state at each change, and the other printers'
//! alerts as they come and when they're over.

use std::io::Write;
use std::net::{Shutdown, TcpStream};
use std::sync::mpsc::{sync_channel, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use serde_json::{json, Value};
use vo_common::{clock, pyjson};
use vo_http::websocket::{self, Connection};

/// The pages that may listen at once.
const MAX_PAGES: usize = 32;
/// The messages a page may fall behind by before it is dropped.
const WAITING: usize = 64;
const WRITE_TIMEOUT: Duration = Duration::from_secs(10);
/// Nginx gives up a connection that says nothing for 60 seconds.
const PING_SECONDS: f64 = 25.0;
const MAX_MESSAGE: u64 = 4096;

type Frame = Arc<Vec<u8>>;

struct Page {
    id: u64,
    messages: SyncSender<Frame>,
    stream: TcpStream,
}

#[derive(Default)]
struct Pages {
    pages: Vec<Page>,
    next: u64,
    /// The state and the alerts that hold, as they were last sent.
    state: Value,
    alerts: Vec<Value>,
}

#[derive(Default)]
pub struct Hub(Mutex<Pages>);

fn frame(message: &Value) -> Frame {
    Arc::new(websocket::frame(websocket::OP_TEXT, pyjson::dumps(message).as_bytes()))
}

impl Pages {
    fn send(&mut self, message: &Value) {
        if self.pages.is_empty() {
            return;
        }
        let frame = frame(message);
        self.pages.retain(|page| {
            let kept = page.messages.try_send(Arc::clone(&frame)).is_ok();
            if !kept {
                let _ = page.stream.shutdown(Shutdown::Both);
            }
            kept
        });
    }

    fn update(&mut self, state: Value, alerts: Vec<Value>) {
        if self.state != state {
            self.send(&json!({"type": "state", "state": state}));
            self.state = state;
        }
        if self.alerts != alerts {
            let before = std::mem::replace(&mut self.alerts, alerts.clone());
            for alert in before.iter().filter(|alert| !holds(alert, &alerts)) {
                self.send(&message(alert, false));
            }
            for alert in alerts.iter().filter(|alert| !holds(alert, &before)) {
                self.send(&message(alert, true));
            }
        }
    }
}

fn holds(alert: &Value, alerts: &[Value]) -> bool {
    alerts
        .iter()
        .any(|other| other["id"] == alert["id"] && other["printer"] == alert["printer"])
}

fn message(alert: &Value, active: bool) -> Value {
    let mut alert = alert.clone();
    alert["active"] = json!(active);
    json!({"type": "alert", "alert": alert})
}

impl Hub {
    fn lock(&self) -> MutexGuard<'_, Pages> {
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Send what is new in the state and the alerts that `made` gives. They're made here, so earlier ones are never sent
    /// after later ones.
    pub fn show(&self, made: impl FnOnce() -> (Value, Vec<Value>)) {
        let mut pages = self.lock();
        let (state, alerts) = made();
        pages.update(state, alerts);
    }

    /// Serve a page until it leaves, starting with the state and alerts `first` gives.
    pub fn serve(&self, mut connection: Connection, first: impl FnOnce() -> (Value, Vec<Value>)) {
        let (Ok(mut writer), Ok(stream)) = (connection.stream.try_clone(), connection.stream.try_clone()) else {
            return;
        };
        let _ = writer.set_write_timeout(Some(WRITE_TIMEOUT));
        let (messages, waiting) = sync_channel::<Frame>(WAITING);
        let id = {
            let mut pages = self.lock();
            if pages.pages.len() >= MAX_PAGES {
                return;
            }
            let (state, alerts) = first();
            pages.update(state, alerts);
            let _ = messages.try_send(frame(&json!({"type": "state", "state": pages.state})));
            for alert in pages.alerts.iter().take(WAITING / 2) {
                let _ = messages.try_send(frame(&message(alert, true)));
            }
            pages.next += 1;
            let id = pages.next;
            pages.pages.push(Page {
                id,
                messages: messages.clone(),
                stream,
            });
            id
        };
        let writing = std::thread::spawn(move || {
            loop {
                let message = match waiting.recv_timeout(clock::seconds(PING_SECONDS)) {
                    Ok(message) => message,
                    Err(RecvTimeoutError::Timeout) => Arc::new(websocket::frame(websocket::OP_PING, b"")),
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
                websocket::OP_PING => websocket::OP_PONG,
                websocket::OP_CLOSE => websocket::OP_CLOSE,
                _ => continue,
            };
            let sent = messages.try_send(Arc::new(websocket::frame(answer, &payload)));
            if sent.is_err() || opcode == websocket::OP_CLOSE {
                break;
            }
        }
        self.lock().pages.retain(|page| page.id != id);
        drop(messages);
        let _ = writing.join();
    }
}
