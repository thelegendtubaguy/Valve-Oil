//! What each QIDI Box flow did: `printer_data/valve_oil/box_flows.db` (`flows.sql`), which this service alone reads and
//! writes. Klipper's `box_flow_record.py` makes the records and describes them.
//!
//! [`Flows::follow`] keeps one connection to Klipper's API socket, saves each record it sends, and answers it, so
//! Klipper drops its copy. Every flow keeps its row for good. The whole record, for the replay, is kept for the newest
//! [`TRACES`] flows and the newest [`TROUBLE`] that went wrong.
//!
//! - `GET /api/flows?before=&limit=&slot=&kind=&result=`: a page of flows, the newest first. `kind` and `result` take
//!   several, with commas between them.
//! - `GET /api/flows/<id>`: one flow's whole record.
//! - `GET /api/flows/lengths`: each slot's newest [`LOADS`] loads, with their distances from the hub to the toolhead.

use std::collections::BTreeMap;
use std::path::PathBuf;
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use rusqlite::types::Value as Sql;
use rusqlite::{params, params_from_iter, Connection, ErrorCode, OptionalExtension, Row, Transaction};
use serde_json::{json, Map, Value};
use vo_common::clock::seconds;
use vo_moonraker::rpc;

use super::log;

const SCHEMA: &str = include_str!("flows.sql");
const TRACES: i64 = 500;
const TROUBLE: i64 = 100;
const LOADS: usize = 50;
const PAGE: usize = 50;
const PAGE_MOST: usize = 200;
/// The largest record taken. Klipper's own limit on a record's entries keeps one far below it.
const RECORD_BYTES: usize = 1024 * 1024;

const FOLLOW: &str = "vo_box_flows/follow";
const STORED: &str = "vo_box_flows/stored";
/// What Klipper sends each record as.
const NOTICE: &str = "vo_box_flow";
const ANSWER: Duration = Duration::from_secs(10);
const WAIT_SECONDS: f64 = 1.0;
const WAIT_MOST_SECONDS: f64 = 30.0;

const COLUMNS: &str = "SELECT f.seq, f.id, f.start, f.seconds, f.kind, f.slot, f.from_slot, f.result, \
     (SELECT word FROM words WHERE id = f.filament), (SELECT word FROM words WHERE id = f.color), \
     (SELECT word FROM words WHERE id = f.print), f.push, f.pull, f.load, \
     (SELECT word FROM words WHERE id = f.code), (SELECT word FROM words WHERE id = f.message), \
     (SELECT word FROM words WHERE id = f.step), EXISTS (SELECT 1 FROM trace t WHERE t.seq = f.seq) FROM flow f";
/// Every flow is saved with its trace and rows are never deleted, so `seq` counts the newest without gaps.
const TRIM: &str = "DELETE FROM trace WHERE seq <= (SELECT max(seq) FROM trace) - ?1 \
     AND (NOT trouble OR seq <= (SELECT seq FROM trace WHERE trouble ORDER BY seq DESC LIMIT 1 OFFSET ?2))";

type Answer = (u16, Value);

#[derive(Default)]
struct State {
    connection: Option<Connection>,
    /// Whether the last call failed, so one that keeps failing is logged once.
    failing: bool,
}

pub struct Flows {
    path: PathBuf,
    state: Mutex<State>,
}

impl Flows {
    pub fn new(path: PathBuf) -> Flows {
        Flows {
            path,
            state: Mutex::default(),
        }
    }

    /// Run `work` on the open database, one call at a time. A damaged file is set aside and a new one started.
    fn with<T>(&self, work: impl Fn(&mut Connection) -> rusqlite::Result<T>) -> rusqlite::Result<T> {
        let mut state = self.state.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        let mut result = self.run(&mut state, &work);
        if let Err(error) = &result {
            if damaged(error) {
                log(&format!("The Box flow records are damaged and set aside: {error}"));
                state.connection = None;
                self.set_aside();
                result = self.run(&mut state, &work);
            }
        }
        match &result {
            Ok(_) => {
                state.failing = false;
                // The pages it read, which the next call reads again from the kernel's cache of the file.
                if let Some(connection) = &state.connection {
                    let _ = connection.release_memory();
                }
            }
            Err(error) => {
                if !state.failing {
                    log(&format!("Couldn't read or save the Box flow records: {error}"));
                }
                state.failing = true;
                state.connection = None;
            }
        }
        result
    }

    fn run<T>(&self, state: &mut State, work: &impl Fn(&mut Connection) -> rusqlite::Result<T>) -> rusqlite::Result<T> {
        if state.connection.is_none() {
            state.connection = Some(self.open()?);
        }
        work(state.connection.as_mut().expect("just opened"))
    }

    fn open(&self) -> rusqlite::Result<Connection> {
        let connection = Connection::open(&self.path)?;
        connection.busy_timeout(Duration::from_secs(5))?;
        // The support bundle reads the file while this service has it open.
        connection.pragma_update(None, "journal_mode", "WAL")?;
        connection.pragma_update(None, "synchronous", "NORMAL")?;
        connection.pragma_update(None, "cache_size", -256)?;
        connection.execute_batch(SCHEMA)?;
        Ok(connection)
    }

    fn set_aside(&self) {
        let named = |ending: &str| {
            let mut name = self.path.clone().into_os_string();
            name.push(ending);
            PathBuf::from(name)
        };
        let _ = std::fs::rename(&self.path, named(".damaged"));
        // A new file mustn't take over the damaged one's journal.
        for ending in ["-wal", "-shm"] {
            let _ = std::fs::remove_file(named(ending));
        }
    }

    /// Save a record as Klipper sent it. One saved before is left as it is, and text that isn't a record is dropped.
    fn save(&self, text: &str) -> rusqlite::Result<()> {
        let record = Some(text)
            .filter(|text| text.len() <= RECORD_BYTES)
            .and_then(|text| serde_json::from_str::<Value>(text).ok());
        let flow = record.as_ref().and_then(Flow::read);
        let Some(flow) = flow else {
            log("Klipper sent a Box flow record that can't be read, so it isn't kept.");
            return Ok(());
        };
        let packed = crate::deflate::deflated(text.as_bytes());
        self.with(|connection| {
            let transaction = connection.transaction()?;
            if let Some(seq) = flow.insert(&transaction)? {
                transaction.execute(
                    "INSERT INTO trace (seq, trouble, record) VALUES (?1, ?2, ?3)",
                    params![seq, flow.trouble(), packed],
                )?;
                transaction.execute(TRIM, params![TRACES, TROUBLE])?;
            }
            transaction.commit()
        })
    }

    pub fn get(&self, route: &[String], query: &[(String, String)]) -> Answer {
        let route: Vec<&str> = route.iter().map(String::as_str).collect();
        let answer = match route[..] {
            [] => match Filter::read(query) {
                Some(filter) => self.with(|connection| filter.page(connection)),
                None => return (400, json!({"error": "invalid"})),
            },
            ["lengths"] => self.with(|connection| lengths(connection)),
            [id] => match self.with(|connection| record(connection, id)) {
                Ok(Some(record)) => Ok(record),
                Ok(None) => return (404, json!({"error": "not_kept"})),
                Err(error) => Err(error),
            },
            _ => return (404, json!({"error": "Not found."})),
        };
        match answer {
            Ok(body) => (200, body),
            Err(_) => (503, json!({"error": "unavailable"})),
        }
    }

    /// Save the records Klipper at `socket` makes, for as long as the service runs.
    pub fn follow(self: &Arc<Self>, socket: PathBuf) {
        let (first, most) = (seconds(WAIT_SECONDS), seconds(WAIT_MOST_SECONDS));
        let mut wait = first;
        loop {
            let began = Instant::now();
            // A socket that isn't there, a lost connection, or a record that couldn't be saved.
            self.follow_once(&socket);
            if began.elapsed() > most {
                wait = first;
            }
            thread::sleep(wait);
            wait = (wait * 2).min(most);
        }
    }

    /// Follow one connection until it closes, or until a record can't be saved. Klipper keeps that record and sends it
    /// again to the next connection.
    fn follow_once(&self, socket: &std::path::Path) {
        let (sender, records) = mpsc::channel();
        let Ok(connection) = rpc::Connection::connect(socket, Arc::new(Taker(Mutex::new(sender)))) else {
            return;
        };
        loop {
            let asked = json!({"response_template": {"method": NOTICE}});
            match connection.call(FOLLOW, Some(asked), ANSWER) {
                Ok(_) => break,
                // Klipper hasn't read its config yet, or it runs without Valve Oil's Box flows until it restarts.
                Err(rpc::Error::Rpc(_)) if starting(&connection) => thread::sleep(seconds(WAIT_SECONDS)),
                Err(rpc::Error::Rpc(_)) => {
                    connection.wait_closed();
                    return;
                }
                Err(_) => {
                    connection.close();
                    return;
                }
            }
        }
        // Ends once the connection's reader has, as it holds the sender.
        for (id, text) in records {
            if self.save(&text).is_err() {
                break;
            }
            if connection.call_then(STORED, Some(json!({ "id": id })), |_| {}).is_err() {
                break;
            }
        }
        connection.close();
    }
}

fn starting(connection: &rpc::Connection) -> bool {
    match connection.call("info", Some(json!({})), ANSWER) {
        Ok(info) => info["state"] == "startup",
        Err(_) => false,
    }
}

/// Passes each record on to the thread that saves them, so a slow disk doesn't hold up the socket.
struct Taker(Mutex<mpsc::Sender<(Value, String)>>);

impl rpc::Handler for Taker {
    fn notification(&self, _connection: &rpc::Connection, _method: &str, params: Option<Value>) {
        let Some(Value::Object(mut params)) = params else {
            return;
        };
        if let (Some(id), Some(Value::String(record))) = (params.remove("id"), params.remove("record")) {
            let sender = self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
            let _ = sender.send((id, record));
        }
    }

    fn takes(&self, method: &str) -> bool {
        method == NOTICE
    }
}

fn damaged(error: &rusqlite::Error) -> bool {
    matches!(
        error.sqlite_error_code(),
        Some(ErrorCode::DatabaseCorrupt | ErrorCode::NotADatabase)
    )
}

/// A record's ID as the database has it.
fn number(id: &str) -> Option<i64> {
    let hex = id.len() == 16 && id.bytes().all(|byte| byte.is_ascii_hexdigit());
    hex.then(|| u64::from_str_radix(id, 16).ok())
        .flatten()
        .map(|id| id as i64)
}

/// What a flow's row takes from its record.
struct Flow<'a> {
    id: i64,
    record: &'a Value,
}

impl Flow<'_> {
    fn read(record: &Value) -> Option<Flow<'_>> {
        let id = number(record["id"].as_str()?)?;
        let whole = record["start"].is_number() && record["duration"].is_number();
        (whole && record["kind"].is_string() && record["result"].is_string()).then_some(Flow { id, record })
    }

    fn trouble(&self) -> bool {
        matches!(
            self.record["result"].as_str(),
            Some("failed" | "recovered" | "klipper_stopped")
        )
    }

    /// The distance `vo_box_motion` measured, the `push` of a load or the `pull` of an unload.
    fn measured(&self, what: &str) -> Option<f64> {
        let marks = self.record["marks"].as_array()?;
        let mark = marks
            .iter()
            .rfind(|mark| mark["name"] == "measured" && mark["what"] == what)?;
        mark["mm"].as_f64()
    }

    /// How long the load's own step took.
    fn load(&self) -> Option<f64> {
        let steps = self.record["steps"].as_array()?;
        steps.iter().rfind(|step| step["name"] == "BOX_LOAD")?["d"].as_f64()
    }

    /// Add the row and give its number, or None when the record is there already.
    fn insert(&self, transaction: &Transaction) -> rusqlite::Result<Option<i64>> {
        let record = self.record;
        let slot = record["slot"].as_i64();
        let from_slot = record["from_slot"].as_i64();
        let there = "SELECT 1 FROM flow WHERE id = ?1";
        if transaction
            .query_row(there, [self.id], |_| Ok(()))
            .optional()?
            .is_some()
        {
            return Ok(None);
        }
        let filament = slot
            .or(from_slot)
            .map_or(&Value::Null, |slot| &record["filaments"][slot.to_string()]);
        let error = &record["error"];
        let word = |value: &Value| match value.as_str().filter(|text| !text.is_empty()) {
            Some(text) => word(transaction, text).map(Some),
            None => Ok(None),
        };
        transaction.execute(
            "INSERT INTO flow (id, start, seconds, kind, slot, from_slot, result, filament, color, print, push, pull, \
             load, code, message, step) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16)",
            params![
                self.id,
                record["start"].as_f64().unwrap_or(0.0) as i64,
                record["duration"].as_f64(),
                record["kind"].as_str(),
                slot,
                from_slot,
                record["result"].as_str(),
                word(&filament["name"])?,
                word(&filament["color"])?,
                word(&record["print"])?,
                self.measured("push"),
                self.measured("pull"),
                self.load(),
                word(&error["code"])?,
                word(&error["message"])?,
                word(&error["step"])?,
            ],
        )?;
        Ok(Some(transaction.last_insert_rowid()))
    }
}

/// The number of a text many flows share, such as a print's name.
fn word(transaction: &Transaction, text: &str) -> rusqlite::Result<i64> {
    transaction
        .prepare_cached("INSERT OR IGNORE INTO words (word) VALUES (?1)")?
        .execute([text])?;
    transaction
        .prepare_cached("SELECT id FROM words WHERE word = ?1")?
        .query_row([text], |row| row.get(0))
}

/// What a page of the list asks for.
struct Filter {
    before: i64,
    limit: usize,
    slot: Option<i64>,
    kinds: Vec<String>,
    results: Vec<String>,
}

impl Filter {
    fn read(query: &[(String, String)]) -> Option<Filter> {
        let mut filter = Filter {
            before: i64::MAX,
            limit: PAGE,
            slot: None,
            kinds: Vec::new(),
            results: Vec::new(),
        };
        let several = |value: &str| value.split(',').map(str::to_string).collect();
        for (name, value) in query.iter().filter(|(_, value)| !value.is_empty()) {
            match name.as_str() {
                "before" => filter.before = value.parse().ok()?,
                "limit" => filter.limit = value.parse::<usize>().ok()?.clamp(1, PAGE_MOST),
                "slot" => filter.slot = Some(value.parse().ok()?),
                "kind" => filter.kinds = several(value),
                "result" => filter.results = several(value),
                _ => {}
            }
        }
        Some(filter)
    }

    fn page(&self, connection: &Connection) -> rusqlite::Result<Value> {
        let mut sql = format!("{COLUMNS} WHERE f.seq < ?");
        let mut values = vec![Sql::from(self.before)];
        if let Some(slot) = self.slot {
            sql.push_str(" AND (f.slot = ? OR f.from_slot = ?)");
            values.extend([Sql::from(slot), Sql::from(slot)]);
        }
        for (column, names) in [("kind", &self.kinds), ("result", &self.results)] {
            if !names.is_empty() {
                let places = vec!["?"; names.len()].join(", ");
                sql.push_str(&format!(" AND f.{column} IN ({places})"));
                values.extend(names.iter().cloned().map(Sql::from));
            }
        }
        // One more than the page says whether there are more.
        sql.push_str(" ORDER BY f.seq DESC LIMIT ?");
        values.push(Sql::from(self.limit as i64 + 1));
        let mut statement = connection.prepare(&sql)?;
        let rows = statement.query_map(params_from_iter(values), listed)?;
        let mut flows = rows.collect::<rusqlite::Result<Vec<Value>>>()?;
        let more = flows.len() > self.limit;
        flows.truncate(self.limit);
        Ok(json!({"flows": flows, "more": more}))
    }
}

fn listed(row: &Row) -> rusqlite::Result<Value> {
    let message = row.get::<_, Option<String>>(15)?;
    let error = match message {
        Some(message) => json!({
            "code": row.get::<_, Option<String>>(14)?,
            "message": message,
            "step": row.get::<_, Option<String>>(16)?,
        }),
        None => Value::Null,
    };
    Ok(json!({
        "seq": row.get::<_, i64>(0)?,
        "id": format!("{:016x}", row.get::<_, i64>(1)? as u64),
        "start": row.get::<_, i64>(2)?,
        "duration": row.get::<_, f64>(3)?,
        "kind": row.get::<_, String>(4)?,
        "slot": row.get::<_, Option<i64>>(5)?,
        "from_slot": row.get::<_, Option<i64>>(6)?,
        "result": row.get::<_, String>(7)?,
        "filament": row.get::<_, Option<String>>(8)?,
        "color": row.get::<_, Option<String>>(9)?,
        "print": row.get::<_, Option<String>>(10)?,
        "push": row.get::<_, Option<f64>>(11)?,
        "pull": row.get::<_, Option<f64>>(12)?,
        "load": row.get::<_, Option<f64>>(13)?,
        "error": error,
        "replay": row.get::<_, bool>(17)?,
    }))
}

fn record(connection: &Connection, id: &str) -> rusqlite::Result<Option<Value>> {
    let Some(id) = number(id) else {
        return Ok(None);
    };
    let packed: Option<Vec<u8>> = connection
        .query_row(
            "SELECT t.record FROM trace t JOIN flow f ON f.seq = t.seq WHERE f.id = ?1",
            [id],
            |row| row.get(0),
        )
        .optional()?;
    let text = packed.and_then(|packed| miniz_oxide::inflate::decompress_to_vec_with_limit(&packed, RECORD_BYTES).ok());
    Ok(text.and_then(|text| serde_json::from_slice(&text).ok()))
}

/// Each slot's newest loads, the oldest first: `loads`, how many of them recovered or failed, and the distances and
/// times of those that measured one.
fn lengths(connection: &Connection) -> rusqlite::Result<Value> {
    #[derive(Default)]
    struct Slot {
        loads: usize,
        recovered: usize,
        failed: usize,
        push: Vec<f64>,
        seconds: Vec<f64>,
    }
    let mut slots: BTreeMap<i64, Slot> = BTreeMap::new();
    let mut newest = connection.prepare(
        "SELECT result, push, load FROM flow WHERE slot = ?1 AND kind IN ('load', 'change', 'start') \
         AND result != 'stopped' ORDER BY seq DESC LIMIT ?2",
    )?;
    // The Box slots. The external spool has no hub.
    for number in 0..16 {
        let mut rows = newest.query(params![number, LOADS as i64])?;
        while let Some(row) = rows.next()? {
            let slot = slots.entry(number).or_default();
            slot.loads += 1;
            let result: String = row.get(0)?;
            match result.as_str() {
                "recovered" => slot.recovered += 1,
                "done" => slot.seconds.extend(row.get::<_, Option<f64>>(2)?),
                _ => slot.failed += 1,
            }
            slot.push.extend(row.get::<_, Option<f64>>(1)?);
        }
    }
    let slots: Map<String, Value> = slots
        .into_iter()
        .map(|(number, mut slot)| {
            slot.push.reverse();
            slot.seconds.reverse();
            let value = json!({
                "loads": slot.loads,
                "recovered": slot.recovered,
                "failed": slot.failed,
                "push": slot.push,
                "seconds": slot.seconds,
            });
            (number.to_string(), value)
        })
        .collect();
    Ok(json!({ "slots": slots }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::filaments::library::tests::temp;
    use std::fs;

    fn made(number: u64, change: impl FnOnce(&mut Value)) -> String {
        let mut record = json!({
            "v": 1, "id": format!("{number:016x}"), "kind": "load", "slot": 0, "from_slot": null,
            "filaments": {"0": {"id": "QFA00", "name": "QIDI PLA Basic", "color": "#FF0000"}}, "print": null,
            "start": 1_798_000_000.5, "duration": 106.8, "result": "done", "error": null, "lengths": {},
            "steps": [{"name": "BOX_HEAT", "t": 0.0, "d": 54.0}, {"name": "BOX_LOAD", "t": 54.0, "d": 32.9}],
            "moves": [], "sensors": [], "marks": [{"name": "measured", "what": "push", "mm": 1005.9, "t": 70.6}],
        });
        change(&mut record);
        record.to_string()
    }

    fn get(flows: &Flows, route: &str, query: &str) -> Answer {
        let route: Vec<String> = route
            .split('/')
            .filter(|part| !part.is_empty())
            .map(str::to_string)
            .collect();
        flows.get(&route, &super::super::spools::parameters(query))
    }

    fn ids(answer: &Answer) -> Vec<u64> {
        let flows = answer.1["flows"].as_array().unwrap();
        let id = |flow: &Value| u64::from_str_radix(flow["id"].as_str().unwrap(), 16).unwrap();
        flows.iter().map(id).collect()
    }

    fn traces(flows: &Flows) -> i64 {
        let count =
            |connection: &mut Connection| connection.query_row("SELECT count(*) FROM trace", [], |row| row.get(0));
        flows.with(count).unwrap()
    }

    #[test]
    fn a_saved_flow_is_listed_and_its_record_read_back_whole() {
        let flows = Flows::new(temp("flows-save").join("box_flows.db"));
        // The top bit is set, which SQLite's numbers have as their sign.
        let text = made(0xf000_0000_0000_0001, |record| record["print"] = json!("Benchy.gcode"));
        flows.save(&text).unwrap();
        flows.save(&text).unwrap();
        let (status, body) = get(&flows, "", "");
        assert_eq!(status, 200);
        assert_eq!(
            body,
            json!({"more": false, "flows": [{
                "seq": 1, "id": "f000000000000001", "start": 1_798_000_000, "duration": 106.8, "kind": "load",
                "slot": 0, "from_slot": null, "result": "done", "filament": "QIDI PLA Basic", "color": "#FF0000",
                "print": "Benchy.gcode", "push": 1005.9, "pull": null, "load": 32.9, "error": null, "replay": true,
            }]})
        );
        let (status, record) = get(&flows, "f000000000000001", "");
        assert_eq!((status, record), (200, serde_json::from_str(&text).unwrap()));
        for unknown in ["f000000000000002", "nothing"] {
            assert_eq!(get(&flows, unknown, ""), (404, json!({"error": "not_kept"})));
        }
        assert_eq!(get(&flows, "f000000000000001/more", "").0, 404);
    }

    #[test]
    fn the_newest_traces_stay_and_so_do_older_ones_that_went_wrong() {
        let flows = Flows::new(temp("flows-trim").join("box_flows.db"));
        let result = |number: u64| match number {
            1 => "recovered",
            2 => "failed",
            _ => "done",
        };
        for number in 0..620 {
            flows
                .save(&made(number, |record| record["result"] = json!(result(number))))
                .unwrap();
        }
        assert_eq!(traces(&flows), 502);
        let listed = |number: u64| get(&flows, &format!("{number:016x}"), "").0;
        assert_eq!([listed(0), listed(1), listed(2), listed(119)], [404, 200, 200, 404]);
        assert_eq!([listed(120), listed(619)], [200, 200]);
        // Every flow is still listed, with its distance.
        let mut seen = Vec::new();
        let mut before = String::new();
        loop {
            let page = get(&flows, "", &format!("limit=200&before={before}"));
            seen.extend(ids(&page));
            let last = page.1["flows"].as_array().unwrap().last().unwrap().clone();
            assert_eq!(last["push"], 1005.9);
            before = last["seq"].to_string();
            if page.1["more"] == false {
                assert_eq!(last["replay"], false);
                break;
            }
        }
        assert_eq!(seen, (0..620).rev().collect::<Vec<u64>>());
    }

    #[test]
    fn only_a_hundred_older_flows_that_went_wrong_keep_their_trace() {
        let flows = Flows::new(temp("flows-trouble").join("box_flows.db"));
        for number in 0..650 {
            let result = if number < 120 { "failed" } else { "done" };
            flows
                .save(&made(number, |record| record["result"] = json!(result)))
                .unwrap();
        }
        assert_eq!(traces(&flows), 600);
    }

    #[test]
    fn the_list_is_filtered_by_slot_kind_and_result() {
        let flows = Flows::new(temp("flows-filter").join("box_flows.db"));
        let error = json!({"code": "QDE_004_006", "message": "It didn't reach the toolhead.", "step": "BOX_LOAD"});
        let rows = [
            made(1, |_| {}),
            made(2, |record| {
                record["kind"] = json!("change");
                record["slot"] = json!(5);
                record["from_slot"] = json!(0);
            }),
            made(3, |record| {
                record["result"] = json!("failed");
                record["error"] = error.clone();
            }),
            made(4, |record| record["slot"] = json!(5)),
        ];
        for row in &rows {
            flows.save(row).unwrap();
        }
        let found = |query: &str| ids(&get(&flows, "", query));
        assert_eq!(found("slot=0"), [3, 2, 1]);
        assert_eq!(found("slot=5"), [4, 2]);
        assert_eq!(found("kind=change"), [2]);
        assert_eq!(found("kind=change%2Cload&slot=5"), [4, 2]);
        assert_eq!(found("result=failed,recovered"), [3]);
        assert_eq!(found("result=failed&slot=5"), [] as [u64; 0]);
        assert_eq!(get(&flows, "", "result=failed").1["flows"][0]["error"], error);
        assert_eq!(get(&flows, "", "slot=first").0, 400);
    }

    #[test]
    fn lengths_have_each_slots_loads_in_order() {
        let flows = Flows::new(temp("flows-lengths").join("box_flows.db"));
        let push = |mm: f64| json!([{"name": "measured", "what": "push", "mm": mm}]);
        for number in 0..60 {
            flows
                .save(&made(number, |record| record["marks"] = push(1000.0 + number as f64)))
                .unwrap();
        }
        let other = |number: u64, slot: u64, kind: &str, result: &str| {
            made(number, |record| {
                record["slot"] = json!(slot);
                record["kind"] = json!(kind);
                record["result"] = json!(result);
                record["marks"] = json!([]);
            })
        };
        for row in [
            other(100, 1, "change", "recovered"),
            other(101, 1, "start", "failed"),
            other(102, 1, "load", "stopped"),
            other(103, 1, "unload", "done"),
            other(104, 16, "load", "done"),
        ] {
            flows.save(&row).unwrap();
        }
        let (_, body) = get(&flows, "lengths", "");
        let slots = body["slots"].as_object().unwrap();
        assert_eq!(slots.keys().collect::<Vec<_>>(), ["0", "1"]);
        assert_eq!(slots["0"]["loads"], 50);
        let push = slots["0"]["push"].as_array().unwrap();
        assert_eq!((push.len(), &push[0], &push[49]), (50, &json!(1010.0), &json!(1059.0)));
        assert_eq!(slots["0"]["seconds"].as_array().unwrap().len(), 50);
        assert_eq!(
            slots["1"],
            json!({"loads": 2, "recovered": 1, "failed": 1, "push": [], "seconds": []})
        );
    }

    #[test]
    fn a_damaged_file_is_set_aside_and_a_new_one_started() {
        let dir = temp("flows-damaged");
        let path = dir.join("box_flows.db");
        let garbage = "not a database, and longer than nothing ".repeat(200);
        fs::write(&path, &garbage).unwrap();
        let flows = Flows::new(path);
        assert_eq!(get(&flows, "", ""), (200, json!({"flows": [], "more": false})));
        assert_eq!(fs::read_to_string(dir.join("box_flows.db.damaged")).unwrap(), garbage);
        flows.save(&made(1, |_| {})).unwrap();
        assert_eq!(ids(&get(&flows, "", "")), [1]);
    }

    #[test]
    fn a_full_disk_loses_nothing_that_was_saved() {
        let flows = Flows::new(temp("flows-full").join("box_flows.db"));
        flows.save(&made(1, |_| {})).unwrap();
        // SQLite's own limit on the file's pages answers as a full disk does.
        let limit = |connection: &mut Connection| {
            let pages: i64 = connection.query_row("PRAGMA page_count", [], |row| row.get(0))?;
            connection.query_row(&format!("PRAGMA max_page_count = {pages}"), [], |_| Ok(()))
        };
        flows.with(limit).unwrap();
        let long: Vec<Value> = (0..4000)
            .map(|at| json!({"name": "purge", "t": at, "mm": at * 7919}))
            .collect();
        let large = made(2, |record| record["marks"] = json!(long));
        let error = flows.save(&large).unwrap_err();
        assert_eq!(error.sqlite_error_code(), Some(ErrorCode::DiskFull));
        assert_eq!(ids(&get(&flows, "", "")), [1]);
        // The next call opens the file again, and there is room.
        flows.save(&large).unwrap();
        assert_eq!(ids(&get(&flows, "", "")), [2, 1]);
    }

    #[test]
    fn what_isnt_a_record_is_dropped() {
        let flows = Flows::new(temp("flows-garbage").join("box_flows.db"));
        for text in ["", "[]", "{}", r#"{"id": "1", "kind": "load"}"#] {
            flows.save(text).unwrap();
        }
        assert_eq!(ids(&get(&flows, "", "")), [] as [u64; 0]);
    }
}
