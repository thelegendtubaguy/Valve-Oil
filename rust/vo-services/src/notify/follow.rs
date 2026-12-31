//! Following the printer over Moonraker's socket while there is a destination or a paired printer shares alerts.

use std::path::PathBuf;
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::{clock, files, jobs, net, paths::host};
use vo_moonraker::http::{self, Client};
use vo_moonraker::rpc::{self, Connection};
use vo_screen::data::i18n::Language;

use super::alerts::{self, Alert, Alerts};
use super::deliver::Courier;
use super::log;
use super::store::Store;
use super::text::{Kind, Voice};
use super::watch::{Event, Seen, Watch, What, OBJECTS};

/// Between tries to reach Moonraker, or Klipper through it, in seconds.
const RETRY: f64 = 10.0;
const CALL_TIMEOUT: Duration = Duration::from_secs(20);
const READ_TIMEOUT: Duration = Duration::from_secs(5);
const SEEN: &str = "seen.json";

enum Input {
    Status(Map<String, Value>),
    /// Klipper is ready, after a start or restart.
    Ready,
    Shutdown,
    /// Klipper's process ended.
    Gone,
    /// Moonraker's connection closed.
    Closed,
    /// The destinations changed, or vo-peers asked for alerts.
    Wanted,
}

struct Handler(Sender<Input>);

impl rpc::Handler for Handler {
    fn notification(&self, _connection: &Connection, method: &str, params: Option<Value>) {
        let input = match method {
            "notify_status_update" => {
                let Some(Value::Array(mut params)) = params else { return };
                if params.is_empty() {
                    return;
                }
                let Value::Object(changes) = params.swap_remove(0) else {
                    return;
                };
                Input::Status(changes)
            }
            "notify_klippy_ready" => Input::Ready,
            "notify_klippy_shutdown" => Input::Shutdown,
            _ => Input::Gone,
        };
        let _ = self.0.send(input);
    }

    fn takes(&self, method: &str) -> bool {
        matches!(
            method,
            "notify_status_update" | "notify_klippy_ready" | "notify_klippy_shutdown" | "notify_klippy_disconnected"
        )
    }
}

pub struct Follower {
    store: Arc<Store>,
    courier: Arc<Courier>,
    alerts: Alerts,
    seen: PathBuf,
    /// What the file holds.
    kept: Mutex<Option<Value>>,
    client: Client,
    inputs: Mutex<Option<Sender<Input>>>,
    voice: Mutex<Voice>,
    started: Instant,
    /// Whether to look again if anyone wants the printer followed.
    look: Mutex<bool>,
    looked: Condvar,
}

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl Follower {
    pub fn new(store: Arc<Store>, courier: Arc<Courier>, cache: &std::path::Path) -> Follower {
        let seen = cache.join(SEEN);
        let kept = jobs::read_json(&seen, 64 * 1024);
        Follower {
            store,
            courier,
            alerts: Alerts::new(kept.as_ref().and_then(|kept| kept.get("alerts"))),
            seen,
            kept: Mutex::new(kept),
            client: Client::new(&net::local(vo_moonraker::URL)),
            inputs: Mutex::new(None),
            voice: Mutex::new(Voice::default()),
            started: Instant::now(),
            look: Mutex::new(false),
            looked: Condvar::new(),
        }
    }

    /// vo-peers asks for the alerts that hold.
    pub fn alerts(&self, since: Option<&str>) -> Value {
        let followed = self.alerts.asked().is_some();
        self.alerts.ask();
        if !followed {
            self.wanted_changed();
        }
        self.alerts.answer(since)
    }

    /// Look again whether to follow the printer, as the destinations changed or vo-peers asked for alerts.
    pub fn wanted_changed(&self) {
        *lock(&self.look) = true;
        self.looked.notify_all();
        if let Some(inputs) = &*lock(&self.inputs) {
            let _ = inputs.send(Input::Wanted);
        }
    }

    fn wanted(&self) -> bool {
        !self.store.is_empty() || self.alerts.asked().is_some()
    }

    fn wait_until_wanted(&self) {
        while !self.wanted() {
            let mut look = self
                .looked
                .wait_while(lock(&self.look), |look| !*look)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
            *look = false;
        }
    }

    /// Seconds as [`clock::seconds`] counts them.
    fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64() / clock::seconds(1.0).as_secs_f64()
    }

    pub fn run(&self) {
        loop {
            if !self.wanted() {
                // What happens from here on isn't followed, so a later destination starts afresh.
                let _ = files::remove(&self.seen);
                *lock(&self.kept) = None;
                self.alerts.set(Vec::new());
                self.courier.clear();
                self.wait_until_wanted();
            }
            if let Err(error) = self.follow() {
                log(&format!("Moonraker not reachable: {error}"));
            }
            if self.wanted() {
                std::thread::sleep(clock::seconds(RETRY));
            }
        }
    }

    /// Follow the printer until Moonraker closes the connection or nobody wants it followed.
    fn follow(&self) -> std::io::Result<()> {
        let (sender, inputs) = mpsc::channel();
        *lock(&self.inputs) = Some(sender.clone());
        let connection = Connection::connect(&host(vo_moonraker::SOCKET), Arc::new(Handler(sender.clone())))?;
        let closing = connection.clone();
        std::thread::spawn(move || {
            closing.wait_closed();
            let _ = sender.send(Input::Closed);
        });
        let seen = lock(&self.kept).as_ref().and_then(Seen::parse);
        let mut watch = Watch::new(seen);
        let mut subscribed = self.subscribe(&connection, &mut watch);
        while self.wanted() {
            self.tell(&mut watch);
            let mut wait = watch.due().map(|due| due - self.now());
            if !subscribed {
                wait = Some(wait.unwrap_or(RETRY).min(RETRY));
            }
            if self.store.is_empty() {
                // Nobody asks for alerts any more once this is over.
                let left = self.alerts.asked().unwrap_or_default().as_secs_f64() / clock::seconds(1.0).as_secs_f64();
                wait = Some(wait.unwrap_or(left).min(left));
            }
            let input = match wait {
                Some(wait) => inputs.recv_timeout(clock::seconds(wait.max(0.0))),
                None => inputs.recv().map_err(|_| RecvTimeoutError::Disconnected),
            };
            match input {
                Ok(Input::Status(changes)) => watch.changed(&changes),
                Ok(Input::Ready) => subscribed = self.subscribe(&connection, &mut watch),
                Ok(Input::Shutdown) => watch.shut_down(),
                Ok(Input::Gone) => {
                    watch.gone(self.now());
                    subscribed = false;
                }
                Ok(Input::Wanted) => {}
                Ok(Input::Closed) | Err(RecvTimeoutError::Disconnected) => break,
                Err(RecvTimeoutError::Timeout) if !subscribed => {
                    subscribed = self.subscribe(&connection, &mut watch);
                }
                Err(RecvTimeoutError::Timeout) => {}
            }
        }
        connection.close();
        Ok(())
    }

    /// Subscribe to the watch's objects. Fails while Klipper isn't connected to Moonraker.
    fn subscribe(&self, connection: &Connection, watch: &mut Watch) -> bool {
        let objects: Map<String, Value> = OBJECTS
            .iter()
            .map(|(name, fields)| (name.to_string(), json!(fields)))
            .collect();
        let answer = connection.call(
            "printer.objects.subscribe",
            Some(json!({"objects": objects})),
            CALL_TIMEOUT,
        );
        match answer {
            Ok(mut answer) => match answer.get_mut("status").map(Value::take) {
                Some(Value::Object(status)) => {
                    watch.subscribed(status);
                    true
                }
                _ => false,
            },
            Err(_) => false,
        }
    }

    /// Tell what happened, and keep what was told.
    fn tell(&self, watch: &mut Watch) {
        let events = watch.look(self.now());
        self.courier.set_pause(watch.seen().and_then(|seen| seen.pause));
        let mut new = Vec::new();
        for event in &events {
            let kind = Kind::of(&event.what);
            if self.store.all().iter().any(|destination| destination.wants(kind)) {
                self.publish(kind, event, watch.next());
            }
            if self.alerts.asked().is_some() {
                let message = self.voice().why(event);
                new.extend(Alert::new(&event.what, message, watch.file().unwrap_or("")));
            }
        }
        let Some(seen) = watch.seen() else { return };
        let alerts = self.alerts.with(new, seen, watch.file());
        let mut kept = seen.json();
        if self.alerts.asked().is_some() {
            kept["alerts"] = alerts::saved(&alerts);
        }
        let mut last = lock(&self.kept);
        if last.as_ref() != Some(&kept) {
            let saved = self
                .seen
                .parent()
                .map_or(Ok(()), std::fs::create_dir_all)
                .and_then(|()| files::replace(&self.seen, kept.to_string().as_bytes(), 0o600));
            match saved {
                Ok(()) => *last = Some(kept),
                Err(error) => log(&format!("Couldn't save {}: {error}", self.seen.display())),
            }
        }
        drop(last);
        self.alerts.set(alerts);
    }

    /// Send `event`, with the queued print's file that waits for the plate.
    fn publish(&self, kind: Kind, event: &Event, next: Option<&str>) {
        let pause = match &event.what {
            What::Attention { since, .. } => Some(*since),
            _ => None,
        };
        let took = match event.what {
            What::Finished => self.took(),
            _ => None,
        };
        self.courier
            .publish(kind, &self.voice().event(event, took, next), pause);
    }

    /// How long the print that just ended took.
    fn took(&self) -> Option<f64> {
        let answer = self
            .client
            .get_json("/printer/objects/query?print_stats=state,total_duration", READ_TIMEOUT)
            .ok()?;
        let stats = &answer["result"]["status"]["print_stats"];
        (stats["state"] == "complete")
            .then(|| stats["total_duration"].as_f64())
            .flatten()
    }

    /// The printer's name and the VO screen's language, as last read while Moonraker doesn't answer.
    pub fn voice(&self) -> Voice {
        let mut voice = lock(&self.voice);
        if let Some(name) = self.setting("fluidd", "uiSettings.general.instanceName") {
            voice.printer = name.as_str().unwrap_or("").trim().to_string();
        }
        if let Some(language) = self.setting("valve_oil_ui", "vo_screen.language") {
            voice.language = Language::from_value(&language);
        }
        voice.clone()
    }

    /// A value of Moonraker's database, null when it has none, or None without an answer.
    fn setting(&self, namespace: &str, key: &str) -> Option<Value> {
        let path = format!("/server/database/item?namespace={namespace}&key={key}");
        match self.client.get_json(&path, READ_TIMEOUT) {
            Ok(answer) => Some(answer["result"]["value"].clone()),
            Err(http::Error::Status { .. }) => Some(Value::Null),
            Err(_) => None,
        }
    }
}
