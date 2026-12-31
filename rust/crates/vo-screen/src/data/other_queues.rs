//! The prints queued on paired printers of this model, as the pairing service lists them (`GET v1/queue`), and this
//! printer's slots for one: VO UI's `state/other-queues.ts`. Their files aren't here yet, so what the screen shows of one
//! comes with the list. The app holds the list only while a page shows it, and only the pictures on the screen.

use super::bed_dry;
use super::files::{file_tools, match_slots, slots_for_tool, FileTool};
use super::job::FileMeta;
use super::peers::{self, Paired, Peers};
use super::print_queue::{self, Choices, Filament};
use super::qbox::Slot;
use super::state::State;
use crate::gfx::image::Image;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::rc::Rc;

/// A picture: the printer's ID, the print's, and the size it's drawn at.
pub type Picture = (String, String, u32);

#[derive(Clone, Debug, Default, PartialEq)]
pub struct OtherPrint {
    pub id: String,
    pub file: String,
    pub plate: Option<u64>,
    pub copies: u32,
    /// What each tool's slot held on its printer.
    pub filaments: BTreeMap<u32, Filament>,
    pub meta: FileMeta,
    pub picture: bool,
}

impl OtherPrint {
    fn parse(v: &Value) -> Option<OtherPrint> {
        let (id, file) = (v["id"].as_str()?, v["file"].as_str()?);
        (peers::safe_id(id) && !file.is_empty()).then(|| OtherPrint {
            id: id.to_string(),
            file: file.to_string(),
            plate: v["plateindex"].as_u64(),
            copies: v["copies"].as_u64().unwrap_or(1) as u32,
            filaments: print_queue::filaments(&v["filaments"]),
            meta: FileMeta::parse(file, &v["metadata"]),
            picture: v["picture"] == true,
        })
    }

    /// The tools it uses, with the filaments chosen for it on its printer, or the file's own when it has none.
    pub fn tools(&self) -> Vec<FileTool> {
        let file = file_tools(&self.meta).0;
        if self.filaments.is_empty() {
            return file;
        }
        let tool = |(tool, f): (&u32, &Filament)| {
            let own = file.iter().find(|t| t.tool == *tool);
            let kind = if f.kind.is_empty() { own.map(|t| t.kind.clone()).unwrap_or_default() } else { f.kind.clone() };
            FileTool { tool: *tool, kind, color: f.look.first().or(own.and_then(|t| t.color)) }
        };
        self.filaments.iter().map(tool).collect()
    }

    /// Whether a slot holds the very filament the tool had, in its color.
    fn holds(&self, slot: &Slot, tool: u32) -> bool {
        let text = |s: &Option<String>| s.clone().unwrap_or_default();
        self.filaments.get(&tool).is_some_and(|f| {
            text(&slot.name) == f.name && text(&slot.vendor) == f.vendor && slot.look.same_colors(&f.look)
        })
    }

    /// The slots it opens with. The very filament in its color comes first, then its type in that color. Another color is
    /// the operator's choice, so without either a tool has no slot. A print queued without a Box doesn't say what it had,
    /// and is matched as any file.
    pub fn match_slots(&self, slots: &[Slot]) -> BTreeMap<u32, usize> {
        let tools = self.tools();
        if self.filaments.is_empty() {
            return match_slots(&tools, slots);
        }
        let mut out: BTreeMap<u32, usize> = BTreeMap::new();
        let colored = |slot: &Slot, tool: u32| {
            self.filaments.get(&tool).is_some_and(|f| !f.look.is_empty() && slot.look.same_colors(&f.look))
        };
        for fits in [&|slot: &Slot, tool| self.holds(slot, tool), &colored as &dyn Fn(&Slot, u32) -> bool] {
            for tool in &tools {
                if out.contains_key(&tool.tool) {
                    continue;
                }
                let free = |slot: &&Slot| !out.values().any(|taken| *taken == slot.index);
                let slot = slots_for_tool(tool, slots).into_iter().filter(free).find(|slot| fits(slot, tool.tool));
                if let Some(index) = slot.map(|slot| slot.index) {
                    out.insert(tool.tool, index);
                }
            }
        }
        out
    }

    /// The slots a tool can print from, those with the same filament and color first.
    pub fn slots<'a>(&self, tool: &FileTool, slots: &'a [Slot]) -> Vec<&'a Slot> {
        let mut fits = slots_for_tool(tool, slots);
        fits.sort_by_key(|slot| !self.holds(slot, tool.tool));
        fits
    }
}

/// A printer's queue, by its ID.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct OtherQueue {
    pub printer: String,
    pub prints: Vec<OtherPrint>,
}

pub fn parse(v: &Value) -> Vec<OtherQueue> {
    let queue = |v: &Value| {
        let printer = v["id"].as_str().filter(|id| peers::safe_id(id))?.to_string();
        Some(OtherQueue {
            printer,
            prints: v["prints"].as_array().into_iter().flatten().filter_map(OtherPrint::parse).collect(),
        })
    };
    v["printers"].as_array().into_iter().flatten().filter_map(queue).collect()
}

/// The other printers' queues while a page shows them.
#[derive(Default)]
pub struct Others {
    pub queues: Vec<OtherQueue>,
    pub pictures: HashMap<Picture, Rc<Image>>,
}

/// The print the print options are for, when it's another printer's.
#[derive(Clone, Debug, PartialEq)]
pub struct From {
    pub printer: String,
    pub name: String,
    pub print: OtherPrint,
}

/// The printers whose queues can be read, and what changes with each.
pub fn revisions(peers: &Peers) -> Vec<(String, String)> {
    let waits = |p: &&Paired| p.online && p.queue.as_ref().is_some_and(|q| q.count > 0);
    let queue = |p: &Paired| (p.printer.id.clone(), p.queue.as_ref().map(|q| q.rev.clone()).unwrap_or_default());
    peers.printers.iter().filter(waits).map(queue).collect()
}

/// Whether a print could start here now: none runs, waits for the timelapse, or is being taken, and the bed doesn't dry.
pub fn free(s: &State) -> bool {
    let p = &s.printer;
    s.connected
        && p.ready()
        && !p.job_active()
        && !bed_dry::drying(p)
        && s.peers.as_ref().is_some_and(|peers| peers.take.is_none())
        && print_queue::queue(p).is_some_and(|q| q.waiting.is_none())
}

/// The prints that can be taken now, by printer. One that went off since they were read isn't among them.
pub fn offered(s: &State) -> Vec<(&Paired, &[OtherPrint])> {
    let Some(peers) = s.peers.as_ref().filter(|_| free(s)) else { return Vec::new() };
    let waits = |p: &&Paired| p.online && p.queue.as_ref().is_some_and(|q| q.count > 0);
    let queue = |p: &'_ Paired| s.others.queues.iter().find(|q| q.printer == p.printer.id);
    let with = |p| Some((p, queue(p).map(|q| q.prints.as_slice()).filter(|prints| !prints.is_empty())?));
    peers.printers.iter().filter(waits).filter_map(with).collect()
}

/// What `POST v1/queue/take` gets. `plate` is the queue's word as the operator says that the plate is clear.
pub fn take(from: &From, choices: Choices, plate: &str) -> Value {
    let body = json!({"printer": from.printer, "id": from.print.id, "file": from.print.file, "plate": plate});
    choices.into_params(print_queue::params(body))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::gfx::color::{Color, Look};

    fn print(filaments: Value) -> OtherPrint {
        let metadata = json!({"filament_type": "PLA;PLA;PETG", "filament_colors": ["#FF0000", "#00FF00", "#0000FF"]});
        let v = json!({"printers": [
            {"id": "b", "name": "Garage", "prints": [
                {"id": "p1", "file": "sub/a.gcode", "copies": 2, "filaments": filaments, "metadata": metadata, "picture": true},
                {"id": "../x", "file": "b.gcode"}, {"id": "p3"},
            ]},
            {"name": "no ID", "prints": []},
        ]});
        let mut queues = parse(&v);
        assert_eq!((queues.len(), queues[0].printer.as_str(), queues[0].prints.len()), (1, "b", 1));
        queues.remove(0).prints.remove(0)
    }

    fn slot(index: usize, kind: &str, vendor: &str, name: &str, color: &str) -> Slot {
        let text = |s: &str| Some(s.to_string()).filter(|s| !s.is_empty());
        Slot {
            index,
            present: true,
            kind: text(kind),
            vendor: text(vendor),
            name: text(name),
            look: color
                .split(',')
                .filter_map(Color::parse)
                .fold(Look::default(), |look, c| Look::new(look.colors().iter().copied().chain([c]), false)),
            ..Slot::default()
        }
    }

    #[test]
    fn the_same_filament_comes_first_and_another_color_is_never_chosen() {
        let p = print(json!({
            "0": {"type": "PLA", "name": "Matte", "vendor": "QIDI", "color": "#112233"},
            "2": {"type": "PLA", "name": "Basic", "vendor": "QIDI", "color": "#FF0000"},
        }));
        let tools: Vec<u32> = p.tools().iter().map(|t| t.tool).collect();
        assert_eq!((p.copies, tools), (2, vec![0, 2]), "the tools it was queued with");
        let mut slots = vec![
            slot(0, "PLA", "Elegoo", "PLA", "#112233"),
            slot(1, "PLA", "QIDI", "Matte", "#112233"),
            slot(2, "PLA", "QIDI", "Basic", "#0000FF"),
            slot(3, "PETG", "QIDI", "Basic", "#FF0000"),
        ];
        assert_eq!(p.match_slots(&slots), [(0, 1)].into(), "the red PLA isn't loaded");
        let offered: Vec<usize> = p.slots(&p.tools()[0], &slots).iter().map(|s| s.index).collect();
        assert_eq!(offered, [1, 0, 2]);
        slots.remove(1);
        assert_eq!(p.match_slots(&slots), [(0, 0)].into(), "another maker's in that color");
        slots[0].present = false;
        assert!(p.match_slots(&slots).is_empty());
    }

    #[test]
    fn two_tools_never_share_a_slot_and_one_queued_without_a_box_is_matched_as_a_file() {
        let red = json!({"type": "PLA", "name": "Basic", "vendor": "QIDI", "color": "#FF0000"});
        let p = print(json!({"0": red, "1": red}));
        let slots = [slot(0, "PLA", "QIDI", "Basic", "#FF0000"), slot(1, "PLA", "QIDI", "Basic", "#FFFFFF")];
        assert_eq!(p.match_slots(&slots), [(0, 0)].into());
        assert_eq!(print(json!({})).match_slots(&slots), [(0, 0), (1, 1)].into(), "the nearest color");
    }

    #[test]
    fn a_take_carries_every_slot_and_what_differs_from_this_printers_settings() {
        let from = From { printer: "b".into(), name: "Garage".into(), print: print(json!({})) };
        let slots = [(0, Some(3)), (1, Some(16))].into();
        let choices = Choices { slots, mesh: None, polar_cooler: Some(true) };
        assert_eq!(
            take(&from, choices, "w0rd"),
            json!({"printer": "b", "id": "p1", "file": from.print.file, "plate": "w0rd", "slots": {"0": 3, "1": 16}, "mesh_profile": null, "polar_cooler": 1})
        );
    }
}
