//! Taking queued prints from another printer, with answers that are lost and printers that go off at every step.

use std::net::Ipv4Addr;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

use serde_json::{json, Map, Value};
use vo_common::lock;

use super::super::queue::Desk;
use super::super::seal::Id;
use super::super::web::Error;
use super::{seeds, Kind, Wires, World, REACHES};

/// What Klipper keeps of its queue through a restart, and what the printer printed. It answers as `print_queue.py`
/// does, whose own tests are in `installer/tests/gcode_flow/test_print_queue.py`.
#[derive(Default)]
struct Kept {
    /// The queued prints: ID, file, and copies.
    entries: Vec<(String, String, u64)>,
    /// The copies set aside: take, print, file, and who has it.
    away: Vec<(String, String, String, String)>,
    taken: String,
    ended: Vec<String>,
    printed: Vec<String>,
    plate: u64,
    printing: bool,
    /// Why it refuses a start.
    refuses: Option<&'static str>,
    /// A start waits for the timelapse until this is false.
    saving: bool,
    waiting: Option<(String, String)>,
    /// Moonraker goes away before it passes on the answer to the next start.
    start_lost: bool,
    /// The operator takes the copy back just before it's asked for the last time.
    takes_back: bool,
}

impl Kept {
    fn begin(&mut self, take: String, file: String) {
        self.taken = take;
        self.printed.push(file);
        self.plate += 1;
        self.printing = true;
    }
}

#[derive(Default)]
pub struct Klipper(Mutex<Kept>);

pub struct Plugged {
    pub klipper: Arc<Klipper>,
    pub wires: Arc<Wires>,
    pub address: Ipv4Addr,
    pub folder: PathBuf,
}

fn refused(message: &str) -> Error {
    let body = json!({"error": {"code": 400, "message": message}});
    Error::Status(400, body.to_string().into_bytes())
}

impl Plugged {
    fn change(&self, kept: &mut Kept, body: &Value) -> Value {
        let text = |name: &str| body[name].as_str().unwrap_or("").to_string();
        let take = text("take");
        if text("action") == "commit" && std::mem::take(&mut kept.takes_back) {
            self.change(kept, &json!({"action": "give_back", "take": take}));
        }
        let found = kept.away.iter().position(|away| away.0 == take);
        match text("action").as_str() {
            "set_aside" => {
                let at = kept.entries.iter().position(|entry| entry.0 == text("id"));
                let file = match (found, at) {
                    (Some(found), _) => kept.away[found].2.clone(),
                    (None, None) => return json!({"ok": false, "reason": "taken"}),
                    (None, Some(at)) => {
                        let (id, file, copies) = kept.entries[at].clone();
                        kept.entries[at].2 = copies - 1;
                        kept.entries.retain(|entry| entry.2 > 0);
                        kept.away.push((take, id, file.clone(), text("printer")));
                        file
                    }
                };
                let info = std::fs::metadata(self.gcodes().join(&file)).unwrap();
                let time = info.modified().unwrap().duration_since(std::time::UNIX_EPOCH).unwrap();
                json!({"ok": true, "file": file, "size": info.len(), "mtime": time.as_nanos() as u64})
            }
            "commit" if found.is_none() => json!({"ok": false, "reason": "taken_back"}),
            action @ ("give_back" | "drop") => {
                if let Some((_, id, file, _)) = found.map(|found| kept.away.remove(found)) {
                    if action == "give_back" {
                        match kept.entries.iter_mut().find(|entry| entry.0 == id) {
                            Some(entry) => entry.2 += 1,
                            None => kept.entries.insert(0, (id, file, 1)),
                        }
                    }
                }
                json!({"ok": true})
            }
            _ => json!({"ok": true}),
        }
    }

    fn start(&self, kept: &mut Kept, body: &Value) -> Result<Value, Error> {
        let (take, file) = (body["take"].as_str().unwrap(), body["file"].as_str().unwrap());
        assert!(self.gcodes().join(file).is_file(), "{file} isn't there");
        if kept.ended.iter().any(|ended| ended == take) || kept.taken == take {
            return Err(refused("This print was already given back."));
        }
        if let Some(why) = kept.refuses {
            return Err(refused(why));
        }
        if kept.printing || body["plate"].as_str() != Some(&*kept.plate.to_string()) {
            return Err(refused("Another print started since the build plate was cleared."));
        }
        match kept.saving {
            true => kept.waiting = Some((take.into(), file.into())),
            false => kept.begin(take.into(), file.into()),
        }
        Ok(json!({"waiting": kept.saving}))
    }

    fn took(&self, kept: &mut Kept, body: &Value) -> Value {
        let take = body["take"].as_str().unwrap().to_string();
        // The timelapse is saved by the next time it's asked.
        let waits = kept.waiting.as_ref().is_some_and(|waiting| waiting.0 == take);
        if waits && body["end"] == true {
            kept.waiting = None;
        } else if waits && !kept.saving {
            let (take, file) = kept.waiting.take().unwrap();
            kept.begin(take, file);
        }
        let state = match (kept.waiting.is_some(), kept.taken == take) {
            (true, _) => "starting",
            (_, true) => "started",
            _ => "none",
        };
        if state == "none" && body["end"] == true {
            kept.ended.push(take);
        }
        kept.saving = false;
        json!({"state": state, "error": ""})
    }
}

impl Desk for Plugged {
    fn idle(&self) -> bool {
        !self.klipper.0.lock().unwrap().printing
    }

    fn status(&self) -> Result<Value, Error> {
        let kept = self.klipper.0.lock().unwrap();
        let entries = kept.entries.iter().map(
            |(id, file, copies)| json!({"id": id, "file": file, "copies": copies, "problem": "", "filaments": {}}),
        );
        Ok(json!({"entries": entries.collect::<Vec<_>>(), "waiting": null, "plate": kept.plate.to_string()}))
    }

    fn ask(&self, what: &str, body: &Value, _wait: Duration) -> Result<Value, Error> {
        self.wires.burning(self.address, || {
            let lost = {
                let loses = *self.wires.loses.lock().unwrap();
                let mut rng = self.wires.rng.lock().unwrap();
                loses > 0 && rand::RngExt::random_range(&mut *rng, 0..loses) == 0
            };
            let mut kept = self.klipper.0.lock().unwrap();
            let answer = match what {
                "change" => Ok(self.change(&mut kept, body)),
                "start" => self.start(&mut kept, body),
                _ => Ok(self.took(&mut kept, body)),
            };
            // Klipper did it, and Moonraker went before it could say so.
            match lost || what == "start" && std::mem::take(&mut kept.start_lost) {
                true => Err(Error::Away("lost".into())),
                false => answer,
            }
        })
    }

    fn metadata(&self, file: &str) -> Value {
        json!({"filename": file, "estimated_time": 60, "thumbnails": [
            {"width": 32, "height": 32, "size": 9, "relative_path": ".thumbs/small.png"},
            {"width": 300, "height": 300, "size": 12, "relative_path": ".thumbs/large.png"},
            {"width": 900, "height": 900, "size": 9_000_000, "relative_path": ".thumbs/huge.png"}]})
    }

    fn scan(&self, _file: &str) {}

    fn gcodes(&self) -> PathBuf {
        self.folder.join("gcodes")
    }
}

/// Two printers or more of one model. The first prints, with `prints` queued, each of one copy.
fn busy(name: &str, size: usize, prints: usize, seed: u64) -> World {
    let world = World::new(name, size, seed);
    for printer in &world.printers {
        std::fs::create_dir_all(printer.folder.join("gcodes/parts/.thumbs")).unwrap();
    }
    let gcodes = world.printers[0].folder.join("gcodes");
    let mut kept = world.printers[0].klipper.0.lock().unwrap();
    kept.printing = false;
    for number in 0..prints {
        let file = format!("parts/{number}.gcode");
        // More than one piece, and one that ends with a piece.
        let size = if number == 0 { 128 * 1024 } else { 70_000 + number };
        std::fs::write(gcodes.join(&file), vec![number as u8; size]).unwrap();
        kept.entries.push((format!("p{number}"), file, 1));
    }
    drop(kept);
    std::fs::write(gcodes.join("parts/.thumbs/large.png"), b"\x89PNG\r\n\x1a\nabcd").unwrap();
    world.all_agree(REACHES * 2);
    world
}

fn request(world: &World, by: usize, print: usize) -> Map<String, Value> {
    let plate = world.printers[by].klipper.0.lock().unwrap().plate.to_string();
    let body = json!({"printer": world.printers[0].id.to_string(), "id": format!("p{print}"),
                      "file": format!("parts/{print}.gcode"), "slots": {"0": 1},
                      "mesh_profile": null, "polar_cooler": null, "plate": plate});
    body.as_object().unwrap().clone()
}

fn printed(world: &World, number: usize) -> Vec<String> {
    world.printers[number].klipper.0.lock().unwrap().printed.clone()
}

fn queued(world: &World) -> Vec<String> {
    let kept = world.printers[0].klipper.0.lock().unwrap();
    kept.entries.iter().map(|entry| entry.1.clone()).collect()
}

fn aside(world: &World) -> usize {
    world.printers[0].klipper.0.lock().unwrap().away.len()
}

fn took(world: &World, number: usize) -> Value {
    world.service(number).state()["take"].clone()
}

/// The printers do what is due. One whose power goes off stays off until it's started again.
fn pass(world: &mut World, seconds: u64) {
    let run = std::panic::AssertUnwindSafe(|| world.pass(seconds));
    if std::panic::catch_unwind(run).is_err() {
        // Only the taker's own steps get here. The other one is off already.
        world.stop(1);
    }
    let off: Vec<usize> = (0..world.printers.len())
        .filter(|number| {
            !world
                .wires
                .at
                .lock()
                .unwrap()
                .contains_key(&world.printers[*number].address)
        })
        .collect();
    for number in off {
        world.stop(number);
        world.start(number);
    }
}

#[test]
fn a_free_printer_shows_and_prints_what_a_busy_one_has_queued() {
    let mut world = busy("take", 2, 3, 1);
    *world.wires.loses.lock().unwrap() = 0;
    let shown = world.service(1).queues();
    let prints = shown["printers"][0]["prints"].as_array().unwrap();
    assert_eq!(shown["printers"][0]["name"], "Printer 0");
    assert_eq!(prints.len(), 3);
    assert_eq!(prints[1]["file"], "parts/1.gcode");
    assert_eq!(
        (&prints[1]["metadata"]["estimated_time"], &prints[1]["picture"]),
        (&json!(60), &json!(true))
    );
    assert!(prints[1]["metadata"]["thumbnails"].is_null());
    let id = world.printers[0].id.to_string();
    assert_eq!(world.service(1).queue_picture(&id, "p1").unwrap().status(), 200);
    assert!(world.service(1).queue_picture(&id, "p9").is_none());

    // Another file here has the name, and the same one is there for the next.
    let here = world.printers[1].folder.join("gcodes");
    let there = world.printers[0].folder.join("gcodes/parts");
    std::fs::write(here.join("1.gcode"), "another").unwrap();
    std::fs::copy(there.join("0.gcode"), here.join("0.gcode")).unwrap();
    for (print, file) in [(1, "1 (2).gcode"), (0, "0.gcode")] {
        let body = request(&world, 1, print);
        world.service(1).take_print(&body).unwrap();
        let again = world.service(1).take_print(&body);
        assert_eq!(again.unwrap_err().status, 409);
        pass(&mut world, 60);
        assert_eq!(printed(&world, 1).last().unwrap(), file);
        let content = |path: PathBuf| std::fs::read(path).unwrap();
        assert!(content(here.join(file)) == content(there.join(format!("{print}.gcode"))));
        assert_eq!((took(&world, 1), aside(&world)), (Value::Null, 0));
        world.printers[1].klipper.0.lock().unwrap().printing = false;
    }
    assert_eq!(queued(&world), ["parts/2.gcode"]);
    assert_eq!(std::fs::read(here.join("1.gcode")).unwrap(), b"another");
    assert!(!world.printers[1].folder.join("incoming.part").exists());
}

#[test]
fn what_keeps_a_print_from_starting_is_said_and_the_print_goes_back() {
    type Change = fn(&World);
    let cases: [(&str, &str, Change); 6] = [
        ("taken", "", |world| {
            world.printers[0].klipper.0.lock().unwrap().entries.clear()
        }),
        ("changed", "", |world| {
            // Sliced again between the two questions, which this Klipper doesn't notice.
            std::fs::remove_file(world.printers[0].folder.join("gcodes/parts/0.gcode")).unwrap();
            std::fs::create_dir(world.printers[0].folder.join("gcodes/parts/0.gcode")).unwrap();
        }),
        ("busy", "", |world| {
            world.printers[1].klipper.0.lock().unwrap().plate += 1
        }),
        ("refused", "The door is open.", |world| {
            world.printers[1].klipper.0.lock().unwrap().refuses = Some("The door is open.");
        }),
        ("away", "", |world| {
            world
                .wires
                .at
                .lock()
                .unwrap()
                .get_mut(&world.printers[0].address)
                .unwrap()
                .1 = 1;
        }),
        ("", "", |world| world.service(1).stop_take(false)),
    ];
    for (reason, message, change) in cases {
        let mut world = busy(&format!("why-{reason}"), 2, 1, 1);
        *world.wires.loses.lock().unwrap() = 0;
        world.service(1).take_print(&request(&world, 1, 0)).unwrap();
        change(&world);
        pass(&mut world, 5);
        let take = took(&world, 1);
        match reason {
            // The operator stopped it, and nothing is left to say.
            "" => assert_eq!(take, Value::Null),
            _ => {
                assert_eq!((&take["reason"], &take["message"]), (&json!(reason), &json!(message)));
                assert_eq!(take["file"], "parts/0.gcode");
            }
        }
        world
            .wires
            .at
            .lock()
            .unwrap()
            .get_mut(&world.printers[0].address)
            .unwrap()
            .1 = 0;
        pass(&mut world, 120);
        assert_eq!((printed(&world, 1).len(), aside(&world)), (0, 0), "{reason}");
        assert_eq!(queued(&world).len(), usize::from(reason != "taken"), "{reason}");
        let here = std::fs::read_dir(world.printers[1].folder.join("gcodes")).unwrap();
        assert_eq!(
            here.filter(|entry| entry.as_ref().unwrap().path().is_file()).count(),
            0,
            "{reason}"
        );
        world.service(1).stop_take(true);
        assert_eq!(took(&world, 1), Value::Null);
    }
}

#[test]
fn a_print_that_waits_for_the_timelapse_starts_or_is_stopped() {
    for stops in [false, true] {
        let mut world = busy("timelapse", 2, 1, 1);
        *world.wires.loses.lock().unwrap() = 0;
        world.printers[1].klipper.0.lock().unwrap().saving = true;
        world.service(1).take_print(&request(&world, 1, 0)).unwrap();
        world.service(1).stop_take(!stops);
        pass(&mut world, 60);
        assert_eq!(
            (printed(&world, 1).len(), queued(&world).len()),
            if stops { (0, 1) } else { (1, 0) }
        );
        assert_eq!((took(&world, 1), aside(&world)), (Value::Null, 0));
    }
}

#[test]
fn a_copy_taken_back_by_hand_isnt_printed_here() {
    let mut world = busy("back", 2, 1, 1);
    *world.wires.loses.lock().unwrap() = 0;
    world.printers[0].klipper.0.lock().unwrap().takes_back = true;
    world.service(1).take_print(&request(&world, 1, 0)).unwrap();
    pass(&mut world, 60);
    assert_eq!(took(&world, 1)["reason"], "taken_back");
    assert_eq!(
        (printed(&world, 1).len(), queued(&world).len(), aside(&world)),
        (0, 1, 0)
    );
}

#[test]
fn a_start_whose_answer_is_lost_counts_as_klipper_says() {
    for refuses in [None, Some("The door is open.")] {
        let mut world = busy("lost", 2, 1, 1);
        *world.wires.loses.lock().unwrap() = 0;
        {
            let mut kept = world.printers[1].klipper.0.lock().unwrap();
            (kept.start_lost, kept.refuses) = (true, refuses);
        }
        world.service(1).take_print(&request(&world, 1, 0)).unwrap();
        pass(&mut world, 60);
        let started = refuses.is_none();
        assert_eq!(took(&world, 1).is_null(), started);
        assert_eq!(
            (printed(&world, 1).is_empty(), queued(&world).is_empty()),
            (!started, started)
        );
        assert_eq!(aside(&world), 0);
    }
}

#[test]
fn a_print_is_made_once_wherever_a_printer_goes_off() {
    let hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        // One that goes off isn't a failure.
        if info.payload().downcast_ref::<&str>() != Some(&"off") {
            hook(info);
        }
    }));
    let (mut made, mut kept) = (0, 0);
    for loses in [0, 6] {
        for off in 0..2 {
            for step in 0..14 {
                for after in [false, true] {
                    let seed = step as u64 + 100 * u64::from(loses);
                    let mut world = busy(&format!("off-{loses}-{off}-{after}"), 2, 1, seed);
                    *world.wires.loses.lock().unwrap() = loses;
                    if world.service(1).take_print(&request(&world, 1, 0)).is_err() {
                        continue;
                    }
                    *world.wires.fuse.lock().unwrap() = Some((world.printers[off].address, step, after));
                    pass(&mut world, 30);
                    *world.wires.fuse.lock().unwrap() = None;
                    pass(&mut world, 600);
                    let (count, waits) = (printed(&world, 1).len(), queued(&world).len());
                    let case = format!("{loses} {off} {step} {after}");
                    assert_eq!(
                        (count + waits, aside(&world)),
                        (1, 0),
                        "{case}: {count} printed, {waits} queued"
                    );
                    assert!(!lock(&world.service(1).inner).takes.has_words(), "{case}");
                    made += count;
                    kept += waits;
                }
            }
        }
    }
    // Both ends are reached.
    assert!(made > 20 && kept > 10, "{made} printed and {kept} put back");
}

#[test]
fn two_free_printers_that_want_the_same_print_make_it_once() {
    seeds(|seed| {
        let mut world = busy("two", 3, 1, seed);
        *world.wires.loses.lock().unwrap() = 0;
        world.all_agree(REACHES);
        for by in [1, 2] {
            world.service(by).take_print(&request(&world, by, 0)).unwrap();
        }
        pass(&mut world, 60);
        let made = printed(&world, 1).len() + printed(&world, 2).len();
        assert_eq!((made, queued(&world).len(), aside(&world)), (1, 0, 0));
        let reasons = [1, 2].map(|by| took(&world, by)["reason"].clone());
        assert!(reasons.contains(&json!("taken")), "{reasons:?}");
    });
}

#[test]
fn only_printers_of_the_same_model_that_share_their_queue_show_it() {
    let world = busy("model", 2, 1, 1);
    *world.wires.loses.lock().unwrap() = 0;
    let count = |world: &World| world.service(1).queues()["printers"].as_array().unwrap().len();
    assert_eq!(count(&world), 1);
    let id: Id = world.printers[1].id;
    world.service(1).own.set_model("plus5");
    assert_eq!(count(&world), 0);
    world.service(1).own.set_model("max4");
    let off = |number: usize, on: bool| {
        let service = world.service(number);
        lock(&service.inner)
            .book
            .change(|group| group.set_share(Kind::Queue, on))
            .unwrap();
        service.group_changed();
        world.pass(60);
    };
    off(0, false);
    assert_eq!(count(&world), 0);
    // One that asks all the same gets nothing.
    let answer = world.service(0).answer_queue(id, &json!({"call": "queue"}));
    assert!(answer["prints"].is_null());
    let take = json!({"call": "queue_take", "id": "p0", "take": Id::new().to_string()});
    assert_eq!(world.service(0).answer_queue(id, &take)["ok"], false);
    off(0, true);
    assert_eq!(count(&world), 1);
}
