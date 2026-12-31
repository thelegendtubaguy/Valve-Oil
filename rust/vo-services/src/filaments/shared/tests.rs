use std::cell::{Cell, RefCell};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::time::Instant;

use super::super::follow::Library;
use super::super::tests::{open, printer_data};
use super::super::Service;
use super::*;
use crate::filaments::library::tests::entry;
use crate::share::{seeded, Ask, Owner, SEED};

/// A printer, with what vo-peers keeps for it.
struct Printer {
    me: String,
    dir: PathBuf,
    service: Service,
    /// The tests' own connection to the library, until its file is replaced.
    reading: RefCell<Option<Rc<Connection>>>,
    /// Where it is in each other printer's log.
    cursors: HashMap<String, (String, i64)>,
    /// Where its own log was after the last changes taken.
    own: (String, i64),
}

/// A printer with this release's service started.
fn printer(number: u32) -> Printer {
    let printer = updated(number);
    printer.service.settle();
    printer
}

/// A printer whose library an earlier release made, with this release's service about to start.
fn updated(number: u32) -> Printer {
    let me = format!("{number:08x}-0000-4000-8000-000000000000");
    let dir = printer_data(&format!("shared-{number}"));
    fs::write(dir.join("ids.json"), r#"{"QFC09": {"vendor": "QIDI", "type": "ABS"}}"#).unwrap();
    let service = started(&dir);
    let printer = Printer {
        me,
        dir,
        service,
        reading: RefCell::default(),
        cursors: HashMap::new(),
        own: Default::default(),
    };
    printer.slots(&[]);
    printer.shares(true);
    printer
}

/// The service without the VO screen's copy, whose writing to storage is most of what these tests would take.
fn started(dir: &Path) -> Service {
    let mut service = open(dir);
    service.paths.copy = dir.join("none/qidi-filaments.json");
    service
}

fn printers<const N: usize>() -> [Printer; N] {
    std::array::from_fn(|at| printer(at as u32 + 1))
}

impl Printer {
    fn slots(&self, slots: &[(u32, &str)]) {
        let lines: String = slots
            .iter()
            .map(|(slot, id)| format!("filament_slot{slot} = '{id}'\n"))
            .collect();
        fs::write(self.dir.join("saved_variables.cfg"), format!("[Variables]\n{lines}")).unwrap();
    }

    fn shares(&self, shares: bool) {
        let since = if shares { json!({"filaments": "x"}) } else { json!({}) };
        let group = json!({"id": self.me, "name": "Printer", "printers": [], "since": since});
        fs::write(self.dir.join("group.json"), group.to_string()).unwrap();
    }

    /// Whether a print runs or is paused, or Moonraker is away.
    fn busy(&self, busy: bool) {
        let file = self.dir.join("busy");
        if busy {
            fs::write(file, "").unwrap();
        } else {
            let _ = fs::remove_file(file);
        }
    }

    fn restart(&mut self) {
        self.service = started(&self.dir);
    }

    fn connection(&self) -> Rc<Connection> {
        let open = || Rc::new(library::open(&self.dir.join("filaments.db")).unwrap());
        Rc::clone(self.reading.borrow_mut().get_or_insert_with(open))
    }

    /// The library's file with nothing having it open, so SQLite left all of it there.
    fn closed(&self) -> PathBuf {
        *self.reading.borrow_mut() = None;
        assert!(!self.dir.join("filaments.db-wal").exists());
        self.dir.join("filaments.db")
    }

    fn copy(&self) -> Vec<u8> {
        fs::read(self.closed()).unwrap()
    }

    fn put_back(&self, copy: &[u8]) {
        fs::write(self.closed(), copy).unwrap();
    }

    fn post(&self, route: &str, body: Value) -> (u16, Value) {
        self.service.post(&[route.to_string()], body.as_object().unwrap())
    }

    /// Save a filament and answer its ID. `vendor` tells the test's filaments apart.
    fn save(&self, id: Option<&str>, name: &str, vendor: &str, max: i64) -> String {
        let entry = entry(id.unwrap_or(""), vendor, "PETG", [200, max]);
        let (status, body) = self.post("save", json!({"id": id, "name": name, "entry": entry}));
        assert_eq!(status, 200, "{body}");
        body["filament"]["id"].as_str().unwrap().to_string()
    }

    fn add(&self, name: &str, vendor: &str) -> String {
        self.save(None, name, vendor, 250)
    }

    fn edit(&self, max: i64) -> String {
        self.save(Some("QFB01"), "Generic PETG", "Generic", max)
    }

    /// Change a filament's nozzle temperature, and its name when one is given that is free.
    fn retune(&self, id: &str, name: Option<&str>, max: i64) {
        let kept = library::merged(&self.connection()).unwrap();
        let mut kept = kept.into_iter().find(|filament| filament.id == id).unwrap();
        kept.entry["nozzle_temperature"] = json!([200, max]);
        let name = name.unwrap_or(&kept.name);
        self.post("save", json!({"id": id, "name": name, "entry": kept.entry}));
    }

    fn delete(&self, id: &str) {
        let (status, body) = self.post("delete", json!({ "id": id }));
        assert_eq!(status, 200, "{body}");
    }

    /// The operator's filaments in the library as `name (vendor) max`, by ID.
    fn library(&self) -> BTreeMap<String, String> {
        let filaments = library::merged(&self.connection()).unwrap().into_iter();
        let shown = filaments
            .filter(|filament| filament.origin != "valve_oil")
            .map(|filament| {
                let max = library::nozzle_max(&filament.entry).unwrap();
                let vendor = filament.entry["filament_vendor"].as_str().unwrap();
                assert_eq!(filament.entry["filament_id"], json!(filament.id));
                (filament.id, format!("{} ({vendor}) {max}", filament.name))
            });
        shown.collect()
    }

    fn names(&self) -> Vec<String> {
        let mut names: Vec<String> = self.library().into_values().collect();
        names.sort();
        names
    }

    /// The UUID of the filament with an ID here.
    fn item(&self, id: &str) -> String {
        Rows(&self.connection()).local(id).unwrap().pop().unwrap().id
    }

    /// The ID here of another printer's filament.
    fn id_of(&self, other: &Printer, id: &str) -> Option<String> {
        let connection = self.connection();
        let item = root(&Rows(&connection), &other.item(id)).unwrap();
        Rows(&connection).get(&item).unwrap()?.local
    }

    /// Every item's last change, by ID.
    fn log(&self) -> BTreeMap<String, Change> {
        let connection = self.connection();
        let items = Rows(&connection).after(0, 100_000).unwrap().into_iter();
        let changes = items.map(|item| {
            let mut value = value(&connection, &item).unwrap();
            if let Some(names) = value["names"].as_array_mut() {
                names.sort_by_key(|pair| pair.to_string());
            }
            let change = Change {
                order: item.order,
                by: item.by(&self.me).to_string(),
                deleted: item.deleted,
                value,
                id: item.id,
            };
            (change.id.clone(), change)
        });
        changes.collect()
    }

    fn waiting(&self) -> usize {
        Rows(&self.connection()).waiting().unwrap().len()
    }

    fn questions(&self) -> Vec<Value> {
        self.service.questions().unwrap()["questions"]
            .as_array()
            .unwrap()
            .clone()
    }

    fn answer(&self, question: &Value, verdict: Verdict) {
        self.service.answer(&[(id_of(question), verdict)]).unwrap();
    }

    /// The status an answer is refused with.
    fn refuses(&self, question: &Value, verdict: Verdict) -> u16 {
        self.service.answer(&[(id_of(question), verdict)]).unwrap_err().0
    }

    /// Start a spool of a filament in a slot, and answer its number.
    fn spool(&self, slot: u32, id: &str) -> i64 {
        let filament = json!({"library": id, "vendor": "x", "name": "x", "material": "x", "colors": []});
        let body = json!({"slot": slot, "action": "new", "spool": null, "tag": null, "filament": filament});
        let described = |id: &str| self.service.described(id);
        let answer = self.service.spools.slot(body.as_object().unwrap(), described);
        answer.unwrap()["spool"]["id"].as_i64().unwrap()
    }

    /// The filament a spool is of.
    fn of_spool(&self, spool: i64) -> Value {
        self.service.spools.kept(spool).unwrap()["filament"].clone()
    }

    /// The tag's filament here, as Klipper finds it.
    fn tagged(&self, id: &str, name: &str) -> Vec<(String, bool)> {
        let connection = self.connection();
        let mut statement = connection
            .prepare("SELECT id, own FROM tag_names WHERE tag_id = ?1 AND tag_name = ?2 ORDER BY id")
            .unwrap();
        let rows = statement
            .query_map([id, name], |row| Ok((row.get(0)?, row.get(1)?)))
            .unwrap();
        rows.collect::<Result<_, _>>().unwrap()
    }

    /// Ask another printer for its changes as vo-peers does, up to a number of pages of `limit` changes. The last one
    /// is lost after it was taken when the connection is `cut`.
    fn fetch(&mut self, other: &Printer, limit: usize, pages: usize, cut: bool) {
        let ask = Ask {
            log: self.own.0.clone(),
            after: self.own.1,
            limit: Some(0),
        };
        let own = self.service.changes(&ask).unwrap();
        if own["from"] != json!(self.own.1) {
            self.cursors.clear();
        }
        self.own = place(&own);
        for page in 1..=pages {
            let (log, after) = self.cursors.get(&other.me).cloned().unwrap_or_default();
            let limit = Some(limit);
            let answer = other.service.changes(&Ask { log, after, limit }).unwrap();
            let sent: Value = serde_json::from_str(&answer.to_string()).unwrap();
            let changes = sent["changes"].as_array().unwrap().iter();
            let changes: Vec<Change> = changes.map(|change| Change::parse(change).unwrap()).collect();
            self.service.take(&changes).unwrap();
            if cut && page == pages {
                return;
            }
            self.cursors.insert(other.me.clone(), place(&answer));
            let end = Ask {
                limit: Some(0),
                ..Ask::default()
            };
            self.own = place(&self.service.changes(&end).unwrap());
            if answer["more"] == false {
                return;
            }
        }
    }
}

fn id_of(question: &Value) -> String {
    question["id"].as_str().unwrap().to_string()
}

fn place(answer: &Value) -> (String, i64) {
    (
        answer["log"].as_str().unwrap().to_string(),
        answer["last"].as_i64().unwrap(),
    )
}

/// Let every printer ask every other one until nothing new comes.
fn sync(printers: &mut [Printer]) {
    for _ in 0..20 {
        let before: Vec<_> = printers.iter().map(Printer::log).collect();
        for to in 0..printers.len() {
            for from in 0..printers.len() {
                if from != to {
                    let (one, other) = pair(printers, to, from);
                    one.fetch(other, 200, usize::MAX, false);
                }
            }
        }
        if before == printers.iter().map(Printer::log).collect::<Vec<_>>() {
            return;
        }
    }
    panic!("the printers never agree");
}

fn pair(printers: &mut [Printer], one: usize, other: usize) -> (&mut Printer, &Printer) {
    if one < other {
        let (left, right) = printers.split_at_mut(other);
        (&mut left[one], &right[0])
    } else {
        let (left, right) = printers.split_at_mut(one);
        (&mut right[0], &left[other])
    }
}

#[test]
fn filaments_there_already_get_a_uuid_once_and_keep_it() {
    let mut max4 = updated(1);
    let (own, edited, retired) = (
        entry("QFJ00", "Acme", "PLA", [200, 220]),
        entry("QFA00", "QIDI", "PLA", [190, 245]),
        entry("QFC09", "QIDI", "ABS", [240, 270]),
    );
    let connection = max4.connection();
    for (id, origin, name, entry) in [
        ("QFJ00", "own", "Acme PLA", own),
        ("QFA00", "edited", "QIDI PLA Basic", edited),
        ("QFC09", "retired", "Dropped ABS", retired),
    ] {
        let row = "INSERT INTO operator (id, origin, position, name, entry) VALUES (?1, ?2, 0, ?3, ?4)";
        connection
            .execute(row, params![id, origin, name, entry_text(&entry)])
            .unwrap();
    }
    // The update, also while a print runs.
    max4.busy(true);
    max4.service.settle();
    max4.busy(false);
    let uuid = max4.item("QFJ00");
    assert!(uuid_bytes(&uuid).is_some());
    assert!(max4.item("QFA00").starts_with("shipped:QFA00:"));
    assert_eq!(max4.log().len(), 2, "what Valve Oil dropped isn't shared");
    // A second update makes no new ones and writes nothing.
    let version = || {
        connection
            .query_row("PRAGMA data_version", [], |row| row.get::<_, i64>(0))
            .unwrap()
    };
    let (before, log) = (version(), max4.log());
    max4.restart();
    max4.service.settle();
    max4.service.settle();
    assert_eq!((version(), max4.log()), (before, log));
    // A rename, an edit, and an install with other shipped filaments keep it.
    max4.save(Some("QFJ00"), "Acme PLA+", "Acme", 230);
    let install = |name: &str| {
        connection.execute_batch(library::tests::SCHEMA).unwrap();
        connection
            .execute("UPDATE shipped SET name = ?1 WHERE id = 'QFG05'", [name])
            .unwrap();
    };
    install("QIDI PPS");
    max4.restart();
    max4.service.settle();
    install("QIDI PPS-CF");
    max4.restart();
    max4.service.settle();
    assert_eq!(max4.item("QFJ00"), uuid);
    assert_eq!(max4.log().len(), 2);
    assert_eq!(
        max4.log()[&uuid].value["names"],
        json!([["QFJ00", "Acme PLA"], ["QFJ00", "Acme PLA+"]])
    );
}

#[test]
fn what_an_earlier_release_changed_is_taken_as_changes() {
    let mut both = printers::<2>();
    let (kept, gone) = (both[0].add("Kept", "a"), both[0].add("Gone", "b"));
    both[0].edit(265);
    let (kept_item, gone_item) = (both[0].item(&kept), both[0].item(&gone));
    sync(&mut both);
    // The release before writes `operator` alone, and gives the freed ID to another filament.
    let connection = both[0].connection();
    connection
        .execute("DELETE FROM operator WHERE id = ?1", [&gone])
        .unwrap();
    connection
        .execute("DELETE FROM operator WHERE id = 'QFB01'", [])
        .unwrap();
    let new = entry_text(&entry(&gone, "c", "PETG", [200, 250]));
    let row = "INSERT INTO operator (id, origin, position, name, entry) VALUES (?1, 'own', 9, 'New', ?2)";
    connection.execute(row, params![gone, new]).unwrap();
    connection
        .execute("UPDATE operator SET name = 'Kept too' WHERE id = ?1", [&kept])
        .unwrap();
    both[0].restart();
    both[0].service.settle();
    assert_eq!(both[0].item(&kept), kept_item);
    assert_ne!(both[0].item(&gone), gone_item);
    sync(&mut both);
    assert_eq!(both[1].names(), ["Kept too (a) 250", "New (c) 250"]);
    assert!(both[1].log()[&gone_item].deleted);
}

#[test]
fn printers_that_gave_one_id_to_two_filaments_keep_both() {
    let mut both = printers::<2>();
    assert_eq!(both[0].add("Red", "a"), "QFJ00");
    assert_eq!(both[1].add("Blue", "b"), "QFJ00");
    both[0].slots(&[(0, "QFJ00")]);
    both[1].slots(&[(0, "QFJ00")]);
    sync(&mut both);
    assert_eq!(both[0].names(), ["Blue (b) 250", "Red (a) 250"]);
    assert_eq!(both[1].names(), both[0].names());
    // Each printer's slot has the filament it had.
    assert_eq!(both[0].library()["QFJ00"], "Red (a) 250");
    assert_eq!(both[1].library()["QFJ00"], "Blue (b) 250");
    // A tag from either is its own filament on both.
    assert_eq!(both[0].tagged("QFJ00", "Blue"), [("QFJ01".into(), false)]);
    assert_eq!(both[1].tagged("QFJ00", "Blue"), [("QFJ00".into(), true)]);
    assert_eq!(both[1].tagged("QFJ00", "Red"), [("QFJ01".into(), false)]);
    // One written where it has the other ID, and one from before a rename.
    both[0].save(Some("QFJ00"), "Dark red", "a", 250);
    sync(&mut both);
    for (id, name) in [
        ("QFJ00", "Red"),
        ("QFJ01", "Red"),
        ("QFJ00", "Dark red"),
        ("QFJ01", "Dark red"),
    ] {
        assert_eq!(both[0].tagged(id, name)[0].0, "QFJ00", "{id} {name}");
        assert_eq!(both[1].tagged(id, name)[0].0, "QFJ01", "{id} {name}");
    }
    assert_eq!(both[0].log(), both[1].log());
}

#[test]
fn a_change_waits_while_the_printer_is_busy() {
    let mut both = printers::<2>();
    let id = both[0].add("Red", "a");
    sync(&mut both);
    both[1].busy(true);
    both[0].save(Some(&id), "Red", "a", 270);
    both[0].add("Blue", "b");
    let connection = both[1].connection();
    let library = || {
        connection.query_row("SELECT COUNT(*) FROM operator WHERE entry LIKE '%270%'", [], |row| {
            row.get(0)
        })
    };
    sync(&mut both);
    assert_eq!(both[1].names(), ["Red (a) 250"]);
    assert_eq!(both[1].waiting(), 2);
    // It is passed on meanwhile, and a restart loses nothing.
    assert_eq!(both[1].log(), both[0].log());
    both[1].restart();
    both[1].service.settle();
    assert_eq!(library(), Ok(0));
    both[1].busy(false);
    both[1].service.settle();
    assert_eq!(both[1].names(), ["Blue (b) 250", "Red (a) 270"]);
    assert_eq!(both[1].waiting(), 0);
    // What the operator saves here during a print wins over what waits.
    both[1].busy(true);
    both[0].save(Some(&id), "Red", "a", 280);
    sync(&mut both);
    both[1].save(Some("QFJ00"), "Red", "a", 260);
    both[1].busy(false);
    sync(&mut both);
    assert_eq!(both[0].names(), ["Blue (b) 250", "Red (a) 260"]);
    assert_eq!(both[1].names(), both[0].names());
}

#[test]
fn a_deletion_waits_for_the_slot_and_the_same_name_is_another_filament() {
    let mut both = printers::<2>();
    let id = both[0].add("Shop PETG", "a");
    sync(&mut both);
    both[1].slots(&[(16, &id)]);
    let old = both[0].item(&id);
    both[0].delete(&id);
    both[0].add("Shop PETG", "b");
    sync(&mut both);
    assert_eq!(both[1].names(), ["Shop PETG (a) 250"]);
    assert!(both[1].questions().is_empty(), "the old one only waits for its slot");
    // A file that is just being written says nothing about the slots.
    fs::write(both[1].dir.join("saved_variables.cfg"), "").unwrap();
    both[1].service.settle();
    assert_eq!(both[1].names(), ["Shop PETG (a) 250"]);
    both[1].slots(&[]);
    both[1].service.settle();
    assert_eq!(both[1].names(), ["Shop PETG (b) 250"]);
    assert!(both[1].log()[&old].deleted);
    assert_eq!(both[0].log(), both[1].log());
}

#[test]
fn a_filament_deleted_elsewhere_leaves_the_spools_first() {
    let mut both = printers::<2>();
    let id = both[0].add("Red", "a");
    sync(&mut both);
    let spool = both[1].spool(0, &id);
    assert_eq!(both[1].of_spool(spool)["external_id"], json!(id));
    both[0].delete(&id);
    sync(&mut both);
    assert!(both[1].library().is_empty());
    let kept = both[1].of_spool(spool);
    assert!(kept.get("external_id").is_none());
    assert_eq!(kept["name"], "Red");
}

#[test]
fn an_edit_reaches_a_printer_that_doesnt_ship_the_filament() {
    let mut both = printers::<2>();
    let connection = both[1].connection();
    connection
        .execute("DELETE FROM shipped WHERE id = 'QFB01'", [])
        .unwrap();
    both[0].edit(265);
    sync(&mut both);
    assert_eq!(both[1].library()["QFB01"], "Generic PETG (Generic) 265");
    // Reset, it goes there once no slot has it, and at once where Valve Oil's own values are left.
    both[0].slots(&[(0, "QFB01")]);
    both[1].slots(&[(0, "QFB01")]);
    assert_eq!(both[0].post("reset", json!({"id": "QFB01"})).0, 200);
    sync(&mut both);
    assert!(both[0].library().is_empty());
    assert_eq!(both[1].names().len(), 1);
    // Edited again meanwhile, it is that edit.
    both[0].edit(270);
    sync(&mut both);
    assert_eq!(both[1].library()["QFB01"], "Generic PETG (Generic) 270");
    both[1].slots(&[]);
    assert_eq!(both[0].post("reset", json!({"id": "QFB01"})).0, 200);
    sync(&mut both);
    assert!(both[1].library().is_empty());
    assert_eq!(both[0].log(), both[1].log());
}

#[test]
fn one_edit_is_taken_two_are_asked_about_and_the_same_two_are_one() {
    let mut both = printers::<2>();
    both[0].edit(265);
    sync(&mut both);
    assert_eq!(both[1].names(), ["Generic PETG (Generic) 265"]);
    // The same edit changed on two printers apart is one of the two.
    both[0].edit(270);
    both[1].edit(275);
    sync(&mut both);
    assert_eq!(both[0].names(), both[1].names());
    assert!(both[0].questions().is_empty() && both[1].questions().is_empty());

    // Two edits made before the printers met, with the same values.
    let mut both = printers::<2>();
    both[0].edit(265);
    both[1].edit(265);
    sync(&mut both);
    assert!(both[0].questions().is_empty() && both[1].questions().is_empty());
    assert_eq!(both[0].item("QFB01"), both[1].item("QFB01"));
    both[1].edit(270);
    sync(&mut both);
    assert_eq!(both[0].names(), ["Generic PETG (Generic) 270"]);

    // And with other values.
    let mut both = printers::<2>();
    both[0].edit(265);
    both[1].edit(275);
    both[1].add("Red", "a");
    sync(&mut both);
    assert_eq!(both[0].names(), ["Generic PETG (Generic) 265", "Red (a) 250"]);
    let asked = both[0].questions().pop().unwrap();
    assert!(asked["id"].as_str().unwrap().starts_with("shipped:QFB01:"));
    assert_eq!((&asked["same"], &asked["printer"]), (&json!(false), &json!(both[1].me)));
    assert_eq!(asked["mine"]["entry"]["nozzle_temperature"], json!([200, 265]));
    assert_eq!(asked["theirs"]["entry"]["nozzle_temperature"], json!([200, 275]));
    assert_eq!(both[0].refuses(&asked, Verdict::Keep(Some("Other".into()))), 400);
    both[0].answer(&asked, Verdict::JoinTheirs);
    sync(&mut both);
    for printer in &both {
        assert_eq!(printer.names(), ["Generic PETG (Generic) 275", "Red (a) 250"]);
        assert!(printer.questions().is_empty());
    }
}

#[test]
fn identical_filaments_are_marked_and_joined_at_once() {
    let mut all = printers::<3>();
    let names: Vec<String> = (0..20).map(|number| format!("Filament {number}")).collect();
    for name in &names {
        all[0].add(name, "a");
        all[1].add(name, "a");
    }
    all[1].add("Only here", "b");
    let (one, two) = (all[0].library(), all[1].library());
    let both = &mut all[..2];
    sync(both);
    // Everything else is shared before the answer, and nothing here was overwritten.
    assert_eq!(both[0].library().len(), 21);
    assert!(one.iter().all(|(id, filament)| both[0].library()[id] == *filament));
    let asked = both[0].questions();
    assert_eq!((asked.len(), both[1].questions().len()), (20, 20));
    assert!(asked
        .iter()
        .all(|question| question["same"] == true && question.get("join").is_none()));
    let answers: Vec<_> = asked
        .iter()
        .map(|question| (id_of(question), Verdict::JoinMine))
        .collect();
    let left = both[0].service.answer(&answers).unwrap();
    assert_eq!(left["questions"], json!([]));
    // The same pairs are joined on the other printer before it hears of that.
    both[1].service.answer(&asked_ids(&both[1])).unwrap();
    sync(both);
    for id in one.keys() {
        assert_eq!(both[0].library()[id], both[1].library()[id]);
        assert_eq!(both[0].item(id), both[1].item(id));
    }
    assert_eq!(both[1].library(), two);
    // A later change reaches both, and so does a deletion.
    both[1].save(Some("QFJ03"), "Filament 3", "a", 260);
    both[0].delete("QFJ04");
    sync(&mut all);
    for printer in &all {
        assert_eq!(printer.library().len(), 20);
        assert_eq!(printer.names().iter().filter(|name| name.ends_with("260")).count(), 1);
        assert!(printer.questions().is_empty());
    }
}

fn asked_ids(printer: &Printer) -> Vec<(String, Verdict)> {
    let asked = printer.questions().into_iter();
    asked.map(|question| (id_of(&question), Verdict::JoinTheirs)).collect()
}

#[test]
fn a_question_is_answered_with_either_values_or_another_name() {
    for verdict in [
        Verdict::JoinMine,
        Verdict::JoinTheirs,
        Verdict::Keep(Some("Shop PETG 2".into())),
    ] {
        let mut both = printers::<2>();
        let (mine, theirs) = (both[0].add("Shop PETG", "a"), both[1].save(None, "Shop PETG", "b", 270));
        both[0].slots(&[(0, &mine)]);
        both[1].slots(&[(0, &theirs)]);
        sync(&mut both);
        // Nothing of either is overwritten, and either printer asks.
        assert_eq!(both[0].names(), ["Shop PETG (a) 250"]);
        assert_eq!(both[1].names(), ["Shop PETG (b) 270"]);
        assert_eq!(both[1].questions()[0]["theirs"]["name"], "Shop PETG");
        let asked = both[0].questions().pop().unwrap();
        assert_eq!(
            (&asked["mine"]["id"], &asked["theirs"]["id"]),
            (&json!(mine), &Value::Null)
        );
        assert_eq!(asked["mine"]["in_use"], json!(["slot0"]));
        for name in [None, Some(" "), Some("Shop PETG"), Some("Generic PETG")] {
            let keep = Verdict::Keep(name.map(str::to_string));
            assert_eq!(both[0].refuses(&asked, keep), 400, "{name:?}");
        }
        // During a print the answer is kept, and taken over afterwards.
        both[0].busy(true);
        both[0].answer(&asked, verdict.clone());
        assert!(both[0].questions().is_empty());
        assert_eq!(both[0].names(), ["Shop PETG (a) 250"]);
        both[0].busy(false);
        sync(&mut both);
        both[0].service.settle();
        let expected: &[&str] = match verdict {
            Verdict::JoinMine => &["Shop PETG (a) 250"],
            Verdict::JoinTheirs => &["Shop PETG (b) 270"],
            Verdict::Keep(_) => &["Shop PETG (a) 250", "Shop PETG 2 (b) 270"],
        };
        for printer in &both {
            assert_eq!(printer.names(), expected);
            assert!(printer.questions().is_empty());
        }
        // The slots still have it, and an answer to a question that is gone changes nothing.
        assert!(both[0].library().contains_key(&mine) && both[1].library().contains_key(&theirs));
        let log = both[0].log();
        assert_eq!(both[0].refuses(&asked, Verdict::JoinMine), 409);
        assert_eq!(both[0].log(), log);
    }
}

#[test]
fn a_name_that_lost_to_another_one_still_finds_its_tags_everywhere() {
    let mut all = printers::<3>();
    let id = all[0].add("Red", "a");
    sync(&mut all);
    let item = all[0].item(&id);
    for (printer, name) in all.iter().zip(["Rot", "Rouge"]) {
        printer.save(Some(&id), name, "a", 250);
    }
    let last = |printer: &Printer| {
        let change = &printer.log()[&item];
        (change.order, change.by.clone())
    };
    let (won, lost, name) = if last(&all[0]) > last(&all[1]) {
        (0, 1, "Rouge")
    } else {
        (1, 0, "Rot")
    };
    // The third only ever hears from the one whose name won, which hears of the other name after that.
    for (to, from) in [(2, won), (won, lost), (2, won)] {
        let (one, other) = pair(&mut all, to, from);
        one.fetch(other, 200, usize::MAX, false);
    }
    assert_eq!(all[2].tagged(&id, name), [(id, false)]);
}

#[test]
fn an_answer_is_only_for_what_was_shown() {
    let max = |filament: &Value| filament["entry"]["nozzle_temperature"][1].as_i64().unwrap();
    let by = |all: &[Printer], from: usize| {
        let mut asked = all[0].questions().into_iter();
        asked.find(|asked| asked["printer"] == *all[from].me).unwrap()
    };
    let edited = || {
        let mut all = printers::<3>();
        for (printer, max) in all.iter().zip([265, 275, 285]) {
            printer.edit(max);
        }
        sync(&mut all);
        all
    };
    // Two other printers' edits of one filament are two questions.
    let mut all = edited();
    let (second, third) = (by(&all, 1), by(&all, 2));
    assert_eq!((max(&second["theirs"]), max(&third["theirs"])), (275, 285));
    // The second printer changes its own meanwhile.
    all[1].edit(276);
    sync(&mut all);
    let log = all[0].log();
    assert_eq!(all[0].refuses(&second, Verdict::JoinTheirs), 409);
    // With one that is outdated none is taken.
    let answers = [
        (id_of(&third), Verdict::JoinTheirs),
        (id_of(&second), Verdict::JoinMine),
    ];
    assert_eq!(all[0].service.answer(&answers).unwrap_err().0, 409);
    assert_eq!(all[0].log(), log);
    let second = by(&all, 1);
    assert_eq!(max(&second["theirs"]), 276);
    all[0].answer(&second, Verdict::JoinTheirs);
    // That changed what is here, so the other question is another one now, also during a print.
    all[0].busy(true);
    assert_eq!(all[0].refuses(&third, Verdict::JoinMine), 409);
    let third = by(&all, 2);
    assert_eq!((max(&third["mine"]), max(&third["theirs"])), (276, 285));
    all[0].answer(&third, Verdict::JoinMine);
    all[0].busy(false);
    sync(&mut all);
    for printer in &all {
        assert_eq!(printer.names(), ["Generic PETG (Generic) 276"]);
        assert!(printer.questions().is_empty());
    }
    // Both answered at once: one picks the second printer's values, the other keeps what is here over the third's.
    for second_first in [true, false] {
        let mut all = edited();
        let mut answers = vec![
            (id_of(&by(&all, 1)), Verdict::JoinTheirs),
            (id_of(&by(&all, 2)), Verdict::JoinMine),
        ];
        if !second_first {
            answers.reverse();
        }
        all[0].service.answer(&answers).unwrap();
        sync(&mut all);
        for printer in &all {
            assert_eq!(printer.names(), ["Generic PETG (Generic) 275"]);
        }
    }
}

#[test]
fn a_joined_filament_reaches_the_slots_of_a_printer_that_was_off() {
    let mut all = printers::<3>();
    let first = all[0].add("Shop PETG", "a");
    sync(&mut all);
    // The third is off, with the filament in a slot. The second made another one under that name.
    let there = all[2].library().into_keys().next().unwrap();
    all[2].slots(&[(3, &there)]);
    let other = {
        let printer = &all[1];
        printer.delete(&printer.library().into_keys().next().unwrap());
        printer.shares(true);
        printer.add("Shop PETG", "b")
    };
    all[0].slots(&[(0, &first)]);
    // The first keeps the deleted one for its slot, and gets it back by saving it.
    sync(&mut all[..2]);
    all[0].save(Some(&first), "Shop PETG", "a", 260);
    sync(&mut all[..2]);
    let asked = all[1].questions().pop().unwrap();
    all[1].answer(&asked, Verdict::JoinMine);
    sync(&mut all);
    for printer in &all {
        assert_eq!(printer.names(), ["Shop PETG (b) 250"]);
        assert!(printer.questions().is_empty());
    }
    assert!(all[2].library().contains_key(&there));
    assert!(all[1].library().contains_key(&other));
}

#[test]
fn two_filaments_a_printer_has_under_other_names_are_joined_there_too() {
    let mut all = printers::<3>();
    let (one, two) = (all[0].add("One", "a"), all[0].add("Two", "b"));
    sync(&mut all);
    // Renamed on the second alone, both have one name there and on the first.
    all[1].delete(&two);
    all[1].add("Three", "c");
    all[0].save(Some(&one), "Three", "a", 250);
    sync(&mut all[..2]);
    let ids: Vec<String> = all[2].library().into_keys().collect();
    // The third takes both of a pair that it has under two IDs: the one in a slot stays, also for the spools of both.
    let uuids = [all[2].item(&ids[0]), all[2].item(&ids[1])];
    let (stays, gives_way) = if uuids[0] < uuids[1] { (0, 1) } else { (1, 0) };
    all[2].slots(&[(0, &ids[gives_way])]);
    let spools = [all[2].spool(0, &ids[0]), all[2].spool(1, &ids[1])];
    let join = Change {
        id: uuids[gives_way].clone(),
        order: 1 << 40,
        by: all[0].me.clone(),
        deleted: false,
        value: json!({"joined": uuids[stays]}),
    };
    all[2].service.take(&[join]).unwrap();
    assert_eq!(all[2].library().len(), 1);
    assert_eq!(all[2].item(&ids[gives_way]), uuids[stays]);
    for spool in spools {
        assert_eq!(all[2].of_spool(spool)["external_id"], json!(ids[gives_way]));
    }
}

#[test]
fn an_own_filament_and_an_edit_with_one_name_can_only_be_kept_apart() {
    let mut both = printers::<2>();
    both[0].add("Shop PETG", "a");
    both[1].save(Some("QFB01"), "Shop PETG", "Generic", 260);
    sync(&mut both);
    for (printer, verdict) in [(0, Verdict::JoinMine), (1, Verdict::JoinTheirs)] {
        let asked = both[printer].questions().pop().unwrap();
        assert_eq!(asked["join"], false);
        assert_eq!(both[printer].refuses(&asked, verdict), 400);
    }
    let asked = both[1].questions().pop().unwrap();
    both[1].answer(&asked, Verdict::Keep(Some("Shop PETG 2".into())));
    sync(&mut both);
    for printer in &both {
        assert_eq!(printer.names(), ["Shop PETG (Generic) 260", "Shop PETG 2 (a) 250"]);
    }
}

#[test]
fn names_that_change_places_are_no_question() {
    let mut both = printers::<2>();
    let (one, two) = (both[0].add("One", "a"), both[0].add("Two", "b"));
    sync(&mut both);
    both[0].save(Some(&one), "Between", "a", 250);
    both[0].save(Some(&two), "One", "b", 250);
    both[0].save(Some(&one), "Two", "a", 250);
    both[1].busy(true);
    sync(&mut both);
    assert!(both[1].questions().is_empty());
    both[1].busy(false);
    both[1].service.settle();
    assert_eq!(both[1].names(), ["One (b) 250", "Two (a) 250"]);
}

#[test]
fn a_deletion_while_not_shared_is_none_for_the_others() {
    let mut both = printers::<2>();
    let (kept, gone) = (both[0].add("Kept", "a"), both[0].add("Gone", "b"));
    sync(&mut both);
    let (kept, gone) = (
        both[1].id_of(&both[0], &kept).unwrap(),
        both[1].id_of(&both[0], &gone).unwrap(),
    );
    both[1].shares(false);
    both[1].delete(&gone);
    both[1].save(Some(&kept), "Kept", "a", 260);
    both[1].shares(true);
    // As vo-peers does for a kind that is turned on again.
    both[1].cursors.clear();
    sync(&mut both);
    for printer in &both {
        assert_eq!(printer.names(), ["Gone (b) 250", "Kept (a) 260"]);
    }
}

#[test]
fn klipper_reads_the_library_again_only_for_a_change() {
    let mut both = printers::<2>();
    let id = both[0].add("Red", "a");
    sync(&mut both);
    let connection = both[1].connection();
    let version = || {
        connection
            .query_row("PRAGMA data_version", [], |row| row.get::<_, i64>(0))
            .unwrap()
    };
    let before = version();
    both[1].cursors.clear();
    sync(&mut both);
    both[1].service.settle();
    both[1].restart();
    both[1].service.settle();
    both[1].questions();
    assert_eq!(both[1].refuses(&json!({"id": "nothing"}), Verdict::JoinMine), 409);
    assert_eq!(version(), before);
    both[0].save(Some(&id), "Red", "a", 260);
    sync(&mut both);
    assert_ne!(version(), before);
}

#[test]
fn an_arriving_filament_takes_no_id_a_slot_has() {
    let mut both = printers::<2>();
    both[1].slots(&[(0, "QFJ00")]);
    both[0].add("Red", "a");
    sync(&mut both);
    assert_eq!(both[1].library().into_keys().collect::<Vec<_>>(), ["QFJ01"]);
}

#[test]
fn a_library_put_back_from_an_earlier_release_shares_too() {
    let mut both = [printer(1), updated(2)];
    let bare = both[1].copy();
    both[0].add("Red", "a");
    both[1].add("Blue", "b");
    sync(&mut both);
    both[1].put_back(&bare);
    assert!(both[1].questions().is_empty());
    sync(&mut both);
    assert_eq!(both[1].names(), ["Blue (b) 250", "Red (a) 250"]);
}

// Four printers, and everything that can go wrong between them.

struct Random(Cell<Option<u64>>);

impl Random {
    fn below(&self, end: usize) -> usize {
        (seeded(&self.0).unwrap() % end as u64) as usize
    }

    fn one_in(&self, chances: usize) -> bool {
        self.below(chances) == 0
    }

    fn of<'a, T>(&self, all: &'a [T]) -> Option<&'a T> {
        (!all.is_empty()).then(|| &all[self.below(all.len())])
    }
}

/// The few names all filaments get, so that they clash all the time.
const NAMES: [&str; 4] = ["Shop PETG", "Acme PLA", "Red", "Blue"];

struct World {
    random: Random,
    printers: Vec<Printer>,
    made: usize,
    /// Which filament each vendor the test made stands for, as its UUID.
    vendors: HashMap<String, String>,
    /// An earlier copy of each printer's library.
    copies: Vec<Option<Vec<u8>>>,
    /// The filament each slot was given, by printer.
    slots: Vec<BTreeMap<u32, (String, String)>>,
}

impl World {
    fn new(seed: u64) -> World {
        SEED.set(Some(seed));
        World {
            random: Random(Cell::new(Some(!seed))),
            printers: printers::<4>().into(),
            made: 0,
            vendors: HashMap::new(),
            copies: vec![None, None, None, None],
            slots: vec![BTreeMap::new(); 4],
        }
    }

    /// Add a filament, unless its name is taken.
    fn make(&mut self, at: usize, name: &str, max: i64) {
        self.made += 1;
        let vendor = format!("made-{}", self.made);
        let entry = entry("", &vendor, "PETG", [200, max]);
        let (status, body) = self.printers[at].post("save", json!({"id": null, "name": name, "entry": entry}));
        if status == 200 {
            let id = body["filament"]["id"].as_str().unwrap();
            self.vendors.insert(vendor, self.printers[at].item(id));
        }
    }

    fn step(&mut self) {
        let at = self.random.below(4);
        let library: Vec<(String, String)> = self.printers[at].library().into_iter().collect();
        let own: Vec<&String> = library
            .iter()
            .map(|(id, _)| id)
            .filter(|id| id.as_str() >= "QFJ")
            .collect();
        let name = *self.random.of(&NAMES).unwrap();
        let max = 230 + self.random.below(40) as i64;
        let printer = &self.printers[at];
        match self.random.below(22) {
            0..=2 => self.make(at, name, max),
            3..=5 => {
                if let Some(id) = self.random.of(&own) {
                    printer.retune(id, self.random.one_in(2).then_some(name), max);
                }
            }
            6 => {
                if let Some(id) = self.random.of(&own) {
                    printer.post("delete", json!({ "id": id }));
                }
            }
            7 => {
                let entry = entry("QFB01", "Generic", "PETG", [200, max]);
                let name = if self.random.one_in(4) { name } else { "Generic PETG" };
                printer.post("save", json!({"id": "QFB01", "name": name, "entry": entry}));
            }
            8 => drop(printer.post("reset", json!({"id": "QFB01"}))),
            9 => {
                let slot = self.random.below(3) as u32;
                match self.random.of(&own).filter(|_| self.random.one_in(2)) {
                    Some(id) => self.slots[at].insert(slot, (id.to_string(), printer.item(id))),
                    None => self.slots[at].remove(&slot),
                };
                let slots: Vec<(u32, &str)> = self.slots[at]
                    .iter()
                    .map(|(slot, (id, _))| (*slot, id.as_str()))
                    .collect();
                printer.slots(&slots);
                printer.service.settle();
            }
            10 => {
                printer.busy(self.random.one_in(2));
                printer.service.settle();
            }
            11 => {
                self.printers[at].restart();
                self.printers[at].service.settle();
            }
            12 => match self.copies[at].take() {
                Some(copy) => {
                    // Half the time all others had everything of it, and its log is past that again before they ask.
                    let grows = self.random.one_in(2);
                    if grows {
                        sync(&mut self.printers);
                    }
                    self.printers[at].put_back(&copy);
                    if self.random.one_in(2) {
                        self.printers[at].restart();
                    }
                    if grows {
                        self.make(at, &format!("Made {}", self.made), max);
                        (0..30).for_each(|more| drop(self.printers[at].edit(max + more)));
                    }
                    // Its slots' IDs may be other filaments' in that copy.
                    self.slots[at].clear();
                    self.printers[at].slots(&[]);
                }
                None => self.copies[at] = Some(printer.copy()),
            },
            13 => {
                if let Some(question) = self.random.of(&printer.questions()) {
                    let id = question["id"].as_str().unwrap().to_string();
                    let verdict = match self.random.below(3) {
                        0 => Verdict::JoinMine,
                        1 => Verdict::JoinTheirs,
                        _ => Verdict::Keep(Some(name.to_string())),
                    };
                    let _ = printer.service.answer(&[(id, verdict)]);
                }
            }
            // Two that just agreed change the same filament apart.
            14..=15 => {
                let from = (at + 1 + self.random.below(3)) % 4;
                for (to, of) in [(at, from), (from, at), (at, from)] {
                    let (one, other) = pair(&mut self.printers, to, of);
                    one.fetch(other, 200, usize::MAX, false);
                }
                let (one, other) = pair(&mut self.printers, at, from);
                let library: Vec<String> = one.library().into_keys().collect();
                if let Some(id) = self.random.of(&library) {
                    let there = other.id_of(one, id);
                    one.retune(id, None, max);
                    if let Some(there) = there {
                        other.retune(&there, None, max + 1);
                    }
                }
            }
            _ => {
                let from = (at + 1 + self.random.below(3)) % 4;
                let (limit, pages) = (1 + self.random.below(5), 1 + self.random.below(4));
                let cut = self.random.one_in(4);
                let (one, other) = pair(&mut self.printers, at, from);
                one.fetch(other, limit, pages, cut);
            }
        }
    }

    /// What has to hold at any time.
    fn check(&self) {
        for (printer, slots) in self.printers.iter().zip(&self.slots) {
            let connection = printer.connection();
            let rows = Rows(&connection);
            let is = |one: &str, other: &str| root(&rows, one).unwrap() == root(&rows, other).unwrap();
            let library = printer.library();
            // A slot keeps its filament.
            for (id, item) in slots.values() {
                assert!(library.contains_key(id), "{id} is in a slot of {}", printer.me);
                assert!(is(&printer.item(id), item), "{id} is another filament");
            }
            // No filament gets another one's values unless they were joined, and no name is there twice.
            let merged = library::merged(&connection).unwrap();
            let names: HashSet<&String> = merged.iter().map(|filament| &filament.name).collect();
            assert_eq!(names.len(), merged.len());
            for filament in merged.iter().filter(|filament| filament.origin == "own") {
                let made = &self.vendors[filament.entry["filament_vendor"].as_str().unwrap()];
                assert!(is(&printer.item(&filament.id), made), "{} was mixed up", filament.name);
            }
        }
    }

    /// Everything is on and idle, and the operator answers every question.
    fn finish(&mut self) {
        let before: Vec<_> = self.printers.iter().map(Printer::log).collect();
        for printer in &self.printers {
            printer.busy(false);
            printer.slots(&[]);
            printer.service.settle();
        }
        self.slots = vec![BTreeMap::new(); 4];
        for round in 0.. {
            assert!(round < 60, "the questions never end");
            sync(&mut self.printers);
            self.printers.iter().for_each(|printer| printer.service.settle());
            sync(&mut self.printers);
            self.check();
            let at = self.random.below(4);
            let asked = self.printers[at].questions();
            for printer in &self.printers {
                assert_eq!(printer.questions().is_empty(), asked.is_empty(), "every printer asks");
            }
            let Some(question) = self.random.of(&asked) else { break };
            let verdict = match (question["join"] == false, self.random.one_in(2)) {
                (true, _) => Verdict::Keep(Some(format!("Kept {round}"))),
                (false, true) => Verdict::JoinMine,
                (false, false) => Verdict::JoinTheirs,
            };
            self.printers[at].answer(question, verdict);
        }
        let (log, names) = (self.printers[0].log(), self.printers[0].names());
        for printer in &self.printers {
            assert_eq!(printer.log(), log);
            assert_eq!(printer.names(), names);
            assert_eq!(printer.waiting(), 0);
        }
        // Nothing any printer had is lost, and no later change gave way to an earlier one.
        for (id, change) in before.iter().flatten() {
            let last = &log[id];
            let joined = |change: &Change| share::joined(&change.value).is_some();
            assert!(joined(last) >= joined(change), "{id} was joined");
            assert!(joined(last) || (last.order, &last.by) >= (change.order, &change.by));
        }
        // What shows is what the log says.
        let live = log
            .values()
            .filter(|change| !change.deleted && share::joined(&change.value).is_none());
        assert_eq!(live.count(), names.len());
    }
}

/// Four printers add, change, and delete filaments that get the same few names and IDs, answer questions, print, lose
/// each other in the middle of a page, restart, and get an earlier library back. Nothing here reads a clock, so the
/// printers' clocks can't matter. In the end all have the same. `VO_SHARED_SEED=<seed>` runs one that failed again.
#[test]
fn four_printers_end_up_the_same_whatever_happens() {
    let one = std::env::var("VO_SHARED_SEED").ok().and_then(|seed| seed.parse().ok());
    let seeds: Vec<u64> = one.map_or_else(|| (0..12).collect(), |seed| vec![seed]);
    let threads = seeds.into_iter().map(|seed| {
        std::thread::spawn(move || {
            let began = Instant::now();
            let run = std::panic::AssertUnwindSafe(|| {
                let mut world = World::new(seed);
                for _ in 0..120 {
                    world.step();
                    world.check();
                }
                world.finish();
            });
            let failed = std::panic::catch_unwind(run).is_err();
            println!("seed {seed} took {:?}", began.elapsed());
            failed.then_some(seed)
        })
    });
    let threads: Vec<_> = threads.collect();
    let failed: Vec<u64> = threads
        .into_iter()
        .filter_map(|thread| thread.join().unwrap())
        .collect();
    assert!(failed.is_empty(), "run again with VO_SHARED_SEED= one of {failed:?}");
}
