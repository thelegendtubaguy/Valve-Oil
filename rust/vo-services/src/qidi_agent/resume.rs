//! Restarts Klipper's firmware after the Klipper errors QIDI's app resumes a print from, and offers the resume.
//!
//! When Klipper's state message changes to one naming one of [`RESUME_ERRORS`] while a print is printing or paused past
//! its first layer, it waits for Klipper to have stopped (Moonraker's klippy_state shutdown or error; the app waits for
//! its own "error" state), marks the job the stop ended interrupted, sends FIRMWARE_RESTART, waits 2 s and then for
//! Klipper to be ready. The touchscreen and VO UI then offer the resume, and the heaters stay off until the operator
//! chooses it. The app resumes the print by itself, which starts the printer moving and heating while an operator may be
//! at it, as when a Box drops off USB as filament goes into it during a runout pause. Nothing here ever does.
//! Klipper gives no layer in a print resumed after a power cut, as the resume skips the start G-code that sets the
//! total. Then the recorded layer of the print it goes on with decides. For any other print without a layer the record can
//! be an earlier print's, since QIDI's Moonraker keeps one that ended with an error, so it doesn't count.
//! Unlike the app, when Klipper comes back stopped with "Failed automated reset of MCU", as it does when a board whose
//! USB link dropped without losing power still holds Klipper's configuration, it sends FIRMWARE_RESTART once more, as
//! that error asks. A wait that runs past its limit gives up, so Klipper left stopped or never ready again is left as it
//! is. The limits count polls, as the app's did, not time.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;

use serde_json::{Map, Value};
use vo_common::clock;

use super::{log, print_state, Agent, Inner};

pub const OBJECTS: &[(&str, &[&str])] = &[
    ("webhooks", &["state", "state_message"]),
    ("print_stats", &["state", "info", "filename"]),
];

const RESUME_ERRORS: [&str; 3] = [
    "Lost communication with MCU",
    "Heater extruder not heating at expected rate",
    "Move queue overflow",
];
const RESUME_POLL_SECONDS: f64 = 1.0;
/// How long each wait may take before it is given up: Klipper stopping, and starting again.
const RESUME_STOP_SECONDS: f64 = 60.0;
const RESUME_START_SECONDS: f64 = 300.0;
/// Klipper states in which no print can be running.
const STOPPED: [&str; 2] = ["error", "shutdown"];
/// Klipper's error when it had to reset a board that still held its configuration; it asks for FIRMWARE_RESTART again.
const FAILED_RESET: &str = "Failed automated reset of MCU";

/// Statuses Moonraker gives a job Klipper's stop ended; only these are marked interrupted. It is "error" when the
/// stop came inside a macro, whose next command then failed.
const STOPPED_JOB: [&str; 3] = ["klippy_shutdown", "klippy_disconnect", "error"];

#[derive(Default)]
pub struct Watch {
    message: Option<String>,
    running: Option<Arc<AtomicBool>>,
}

/// Take an update already merged into the status. `before` is the print's state until then.
pub fn update(agent: &Arc<Agent>, inner: &mut Inner, before: Option<&str>, changes: &Map<String, Value>) {
    let Some(message) = changes
        .get("webhooks")
        .and_then(|webhooks| webhooks.get("state_message"))
        .and_then(Value::as_str)
    else {
        return;
    };
    if inner.resume.message.as_deref() == Some(message) {
        return;
    }
    inner.resume.message = Some(message.to_string());
    if !RESUME_ERRORS.iter().any(|error| message.contains(error)) {
        return;
    }
    let in_progress = |state: Option<&str>| matches!(state, Some("printing" | "paused"));
    let state = inner.print_state();
    // Klipper's stop can fail the print's line in the same update.
    if !in_progress(state) && !(state == Some("error") && in_progress(before)) {
        return;
    }
    let stats = inner.status.get("print_stats");
    let layer = stats
        .and_then(|stats| stats.get("info")?.get("current_layer"))
        .and_then(print_state::integer);
    // Klipper names a resumed print by its cached copy's full path, and any other by its path under gcodes.
    let resumed = stats
        .and_then(|stats| stats.get("filename")?.as_str())
        .is_some_and(|name| name.starts_with('/'));
    if inner
        .resume
        .running
        .as_ref()
        .is_some_and(|running| running.load(Ordering::SeqCst))
    {
        return;
    }
    let running = Arc::new(AtomicBool::new(true));
    inner.resume.running = Some(Arc::clone(&running));
    let agent = Arc::clone(agent);
    let message = message.to_string();
    thread::spawn(move || {
        let layer = match layer {
            Some(layer) => layer,
            None if resumed => recorded_layer(&agent),
            None => 0,
        };
        if layer > 1 {
            log(&format!(
                "Klipper stopped during a print at layer {layer}; restarting it and offering the resume: {message}"
            ));
            restart(&agent);
        } else {
            log(&format!(
                "Klipper stopped during a print before layer 2; not restarting it: {message}"
            ));
        }
        running.store(false, Ordering::SeqCst);
    });
}

/// The layer recorded for the print, as both screens read it for their offer; 0 without one.
fn recorded_layer(agent: &Agent) -> i64 {
    agent
        .config_get("print_state", "current_layer", Value::Null)
        .ok()
        .as_ref()
        .and_then(print_state::integer)
        .unwrap_or(0)
}

fn sleep(seconds: f64) {
    thread::sleep(clock::seconds(seconds));
}

/// Whether Klipper stopped within [`RESUME_STOP_SECONDS`].
fn wait_stopped(agent: &Agent) -> bool {
    let mut waited = 0.0;
    while !agent
        .klippy_state_now()
        .is_some_and(|state| STOPPED.contains(&state.as_str()))
    {
        if waited >= RESUME_STOP_SECONDS {
            return false;
        }
        sleep(RESUME_POLL_SECONDS);
        waited += RESUME_POLL_SECONDS;
    }
    true
}

/// Whether Klipper stopped at its start after resetting a board that still held its configuration.
fn failed_reset(agent: &Agent) -> bool {
    agent
        .call("printer.info", None)
        .ok()
        .and_then(|info| info.get("state_message").cloned())
        .is_some_and(|message| match message {
            Value::String(text) => text.contains(FAILED_RESET),
            Value::Null => false,
            other => other.to_string().contains(FAILED_RESET),
        })
}

enum Restarted {
    Ready,
    Retry,
    GaveUp,
}

fn ready_after_restart(agent: &Agent, retry: bool) -> Restarted {
    let mut waited = 0.0;
    loop {
        let state = agent.klippy_state_now();
        if state.as_deref() == Some("ready") {
            return Restarted::Ready;
        }
        if retry && state.as_deref() == Some("error") && failed_reset(agent) {
            return Restarted::Retry;
        }
        if waited >= RESUME_START_SECONDS {
            return Restarted::GaveUp;
        }
        sleep(RESUME_POLL_SECONDS);
        waited += RESUME_POLL_SECONDS;
    }
}

/// Mark the job and restart Klipper once it has stopped.
fn restart(agent: &Agent) {
    if !wait_stopped(agent) {
        log("Klipper didn't stop; not restarting it");
        return;
    }
    // Before the restart: both screens read the history again when Klipper is ready, and Moonraker sends no
    // notification for this change.
    offer(agent);
    for retry in [true, false] {
        // FIRMWARE_RESTART would end a print that is running. vo_box_monitor checks the same before it restarts
        // Klipper.
        match agent.klippy_state_now() {
            Some(state) if STOPPED.contains(&state.as_str()) => {}
            state => {
                log(&format!(
                    "not restarting Klipper: it is {}",
                    state
                        .as_deref()
                        .filter(|state| !state.is_empty())
                        .unwrap_or("unreachable")
                ));
                return;
            }
        }
        if let Err(error) = agent.gcode("FIRMWARE_RESTART") {
            log(&format!("FIRMWARE_RESTART failed: {error}"));
            return;
        }
        sleep(2.0);
        match ready_after_restart(agent, retry) {
            Restarted::Ready => return,
            Restarted::GaveUp => {
                log("Klipper wasn't ready again after FIRMWARE_RESTART");
                return;
            }
            Restarted::Retry => {
                log("Klipper reset a board as it started and asks for FIRMWARE_RESTART again; sending it once more")
            }
        }
    }
}

/// Marks the job Klipper's stop ended interrupted, so the touchscreen and VO UI offer to resume it.
fn offer(agent: &Agent) {
    let newest = agent
        .call(
            "server.history.list",
            Some(serde_json::json!({"limit": 1, "order": "desc"})),
        )
        .ok()
        .and_then(|history| history.get("jobs")?.as_array()?.first().cloned());
    let Some(job) = newest else {
        log("no job in history to offer the resume for");
        return;
    };
    let status = job.get("status").and_then(Value::as_str).unwrap_or("");
    let Some(id) = job
        .get("job_id")
        .and_then(Value::as_str)
        .filter(|_| STOPPED_JOB.contains(&status))
    else {
        log(&format!(
            "the newest job is {status}, not one Klipper's stop ended; not offering the resume"
        ));
        return;
    };
    let fields = serde_json::json!({"job_id": id, "update_fields": "status", "update_value": "interrupted"});
    match agent.call("server.history.update.one_job_id", Some(fields)) {
        Ok(_) => log(&format!(
            "job {id} marked interrupted; the touchscreen offers the resume"
        )),
        Err(error) => log(&format!("marking job {id} interrupted failed: {error}")),
    }
}
