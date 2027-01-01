//! Reads one slot's tag while its spool turns. It looks for a tag every 0.3 s for up to 30 s and takes the first that
//! gives the same block twice.
//!
//! A reader serves two slots, and only the spool of the slot being read turns. So a run that says its spool turns
//! (`Turn`) takes only a tag that was away from the reader meanwhile, and a blank tag counts as the slot's only when it
//! came past. A tag that turns with it and is no use ends the read, as nothing better comes.

use core::cell::Cell;
use core::sync::atomic::{AtomicU32, Ordering};

use super::card::{Acks, Card, Check, Memory, Op, Port, Tag, AREA};
use super::layout::{Block, Layout};
use super::text::Text;

/// Seconds from one look to the next, and until the read gives up, as QIDI's reads go.
pub const LOOK_EVERY: f64 = 0.3;
pub const READ_TIME: f64 = 30.0;
/// Looks in a row without a tag after which it has turned away, wherever the spool is.
const GONE_LOOKS: u32 = 20;
/// A slot's own tag is away from the reader for this many looks in a row, about 1.5 s, and for this many mm of the run
/// to the hub or back. A tag passes in 10 to 30 mm of a turn of 450 to 650 mm (Plus 5, 2026-11-16).
const TURNED_LOOKS: u32 = 5;
const TURNED_LENGTH: f64 = 100.0;
/// Looks a blank tag is away for when the spool has taken it past the reader.
const PAST_LOOKS: u32 = 3;

/// Klippy looks at what was found and answers with the block it is worth.
pub const LOOKED: i32 = 1;
/// A write to the slot's blank tag ended, as the check says.
pub const WROTE: i32 = 2;

/// How the spool turns, which Klippy says while the read runs. Each number stands alone, so relaxed does.
pub struct Turn {
    /// Looks in a row the spool needs to take a tag away, or 0 when it isn't said to turn.
    pub away: AtomicU32,
    pub turning: AtomicU32,
}

/// The looks in a row a spool that turns at `speed` takes at most for `TURNED_LENGTH`, from a standstill.
pub fn looks_away(speed: f64, accel: f64) -> u32 {
    let looks = (TURNED_LENGTH / speed + speed / (2.0 * accel)) / LOOK_EVERY;
    // `core` has no `ceil`. A cast rounds down, and gives 0 for a NaN.
    let whole = looks as u32;
    whole
        .saturating_add(u32::from(f64::from(whole) < looks))
        .clamp(TURNED_LOOKS, MAX_LOOKS as u32)
}

/// What to write to one blank tag, with a QIDI block and the filament's name.
#[derive(Clone, Copy)]
pub struct Waiting {
    pub id: u32,
    pub area: [u8; AREA],
}

/// How a slot's read ended, `ENDS` in `box_rfid.py`.
pub const ACCEPTED: i32 = 1;
pub const NO_TAG: i32 = 2;
pub const UNRECOGNIZED: i32 = 3;

/// A slot read's result, `struct vo_tag_slot`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct SlotRead {
    pub end: i32,
    /// Both looks that gave the block found the same tag, which is `tag`.
    pub confirmed: i32,
    /// A blank tag came past, `blank_id`.
    pub blank: i32,
    pub blank_id: u32,
    /// A usable tag was read that stayed at the reader, so it is probably the other slot's.
    pub stayed: i32,
    pub looks: u32,
    /// The block the slot takes.
    pub block: Block,
}

impl SlotRead {
    pub const EMPTY: Self = Self {
        end: 0,
        confirmed: 0,
        blank: 0,
        blank_id: 0,
        stayed: 0,
        looks: 0,
        block: [0; 16],
    };
}

#[derive(Clone, Copy, Debug)]
struct Look {
    /// The tag it found.
    id: Option<u32>,
    blank: bool,
    turning: bool,
}

/// The looks of a read, more than one has in its 30 s.
const MAX_LOOKS: usize = 128;

struct Looks {
    each: [Look; MAX_LOOKS],
    count: usize,
}

impl Looks {
    const fn new() -> Self {
        let none = Look {
            id: None,
            blank: false,
            turning: false,
        };
        Self {
            each: [none; MAX_LOOKS],
            count: 0,
        }
    }

    fn all(&self) -> &[Look] {
        self.each.get(..self.count).unwrap_or(&self.each)
    }

    fn add(&mut self, look: Look) {
        if let Some(into) = self.each.get_mut(self.count) {
            *into = look;
            self.count += 1;
        }
    }

    /// The most looks in a row without the tag that `counts` counts, up to `enough`.
    fn away(&self, id: u32, enough: u32, counts: impl Fn(&Look) -> bool) -> bool {
        let mut away = 0;
        self.all().iter().any(|look| {
            if look.id == Some(id) {
                away = 0;
            } else if counts(look) {
                away += 1;
            }
            away >= enough
        })
    }

    /// Whether the tag turned away from the reader: for `away` looks while the spool turned, or for `GONE_LOOKS` with
    /// no tag at the reader at all.
    fn turned(&self, id: u32, away: u32) -> bool {
        let mut gone = 0;
        self.away(id, away, |look| look.turning)
            || self.all().iter().any(|look| {
                gone = if look.id.is_none() { gone + 1 } else { 0 };
                gone >= GONE_LOOKS
            })
    }

    /// Whether the tag was away for `PAST_LOOKS` in a row, so it turns with the spool.
    fn came_past(&self, id: u32) -> bool {
        self.away(id, PAST_LOOKS, |_| true)
    }

    /// The one blank tag that came past. It was away for the first or the last `PAST_LOOKS` looks and for at least half
    /// of all. The other slot's tag is at the reader for most of them, or for none.
    fn blank(&self) -> Option<u32> {
        let looks = self.all();
        let quiet = PAST_LOOKS as usize;
        if looks.len() < 2 * quiet {
            return None;
        }
        let (first, last) = (looks.get(..quiet)?, looks.get(looks.len() - quiet..)?);
        let missed = |looks: &[Look], id| looks.iter().filter(|look| look.id != Some(id)).count();
        let mut found = None;
        for look in looks.iter().filter(|look| look.blank) {
            let Some(id) = look.id.filter(|&id| found != Some(id)) else {
                continue;
            };
            let moved = missed(first, id) == quiet || missed(last, id) == quiet;
            if moved && 2 * missed(looks, id) >= looks.len() {
                if found.is_some() {
                    return None;
                }
                found = Some(id);
            }
        }
        found
    }
}

/// The latest read of one tag, and how many in a row gave its block, which is zeros for a tag that is no use.
#[derive(Clone, Copy)]
struct Seen {
    tag: Tag,
    block: Block,
    times: u32,
}

impl Seen {
    fn is_usable(&self) -> bool {
        self.block != [0; 16]
    }
}

/// The tags one read keeps apart.
const MAX_TAGS: usize = 4;

struct Tags([Option<Seen>; MAX_TAGS]);

impl Tags {
    fn add(&mut self, tag: Tag, block: Block) {
        let same = |known: &Option<Seen>| known.is_some_and(|known| known.tag.id == tag.id);
        let at = self
            .0
            .iter()
            .position(same)
            .or_else(|| self.0.iter().position(Option::is_none))
            .unwrap_or(MAX_TAGS - 1);
        if let Some(into) = self.0.get_mut(at) {
            let before = into.filter(|before| before.tag.id == tag.id && before.block == block);
            let times = before.map_or(1, |before| before.times + 1);
            *into = Some(Seen { tag, block, times });
        }
    }

    fn all(&self) -> impl Iterator<Item = &Seen> {
        self.0.iter().flatten()
    }
}

/// What a slot's read has from Klippy.
#[derive(Clone, Copy)]
pub struct Slot<'a> {
    pub turn: &'a Turn,
    pub waiting: &'a Cell<Option<Waiting>>,
}

/// Where a walk leaves what it found for Klippy.
pub trait Publish {
    fn tag(&self, tag: &Tag, memory: &Memory);
    fn check(&self, check: &Check, acks: &Acks);
}

impl Card<'_> {
    /// Reads a slot's tag. The tag it took is the last one it published.
    /// With `qidi` it reads with QIDI's own command, which doesn't say which tag it found.
    pub async fn read_slot(self, slot: Slot<'_>, qidi: bool, publish: &impl Publish, memory: &mut Memory) -> SlotRead {
        let port: &Port = self.0;
        let (mut looks, mut tags) = (Looks::new(), Tags([None; MAX_TAGS]));
        // The last look's block that QIDI's parser would see, and its tag.
        let mut last: Option<(Block, Option<u32>)> = None;
        let started = port.now.get();
        let mut out = SlotRead::EMPTY;
        loop {
            let began = port.now.get();
            port.gone.set(false);
            let (tag, blank) = if qidi {
                (self.qidi_read().await, false)
            } else {
                self.look_and_write(slot, &looks, publish, memory).await
            };
            publish.tag(&tag, memory);
            let answer = port.run(Op::Tell(LOOKED)).await;
            // Whether the look gave a block, and the block, which is zeros for a tag that is no use.
            let block = (answer.status == 1).then(|| answer.bytes().first_chunk().copied().unwrap_or([0; 16]));
            let id = (tag.is_tag() && !qidi).then_some(tag.id);
            let turning = slot.turn.turning.load(Ordering::Relaxed) != 0;
            looks.add(Look { id, blank, turning });
            out.looks += 1;
            let away = slot.turn.away.load(Ordering::Relaxed);
            if away > 0 {
                if let Some(block) = block {
                    tags.add(tag, block);
                }
                let turned = |known: &&Seen| known.times >= 2 && looks.turned(known.tag.id, away);
                if let Some(found) = tags.all().filter(|known| known.is_usable()).find(turned) {
                    publish.tag(&found.tag, memory);
                    (out.end, out.confirmed, out.block) = (ACCEPTED, 1, found.block);
                    return out;
                }
                // The slot's own tag is no use, so nothing better comes. A blank one is asked about, which takes
                // looks enough to tell it from the other slot's.
                let useless = tags.all().filter(|known| !known.is_usable()).find(turned);
                if useless.is_some_and(|known| known.tag.blank == 0 || looks.blank() == Some(known.tag.id)) {
                    out.end = UNRECOGNIZED;
                    break;
                }
            } else if let Some(block) = block {
                match last {
                    Some((before, whose)) if before == block => {
                        let known = super::layout::is_qidi(&block);
                        out.end = if known { ACCEPTED } else { UNRECOGNIZED };
                        out.confirmed = i32::from(whose == id && id.is_some());
                        out.block = block;
                        break;
                    }
                    _ => last = Some((block, id)),
                }
            }
            if port.now.get() - started >= READ_TIME {
                out.end = NO_TAG;
                break;
            }
            port.run(Op::Wait(began + LOOK_EVERY - port.now.get())).await;
        }
        if out.end != ACCEPTED {
            let blank = looks.blank();
            (out.blank, out.blank_id) = (i32::from(blank.is_some()), blank.unwrap_or(0));
            let away = slot.turn.away.load(Ordering::Relaxed);
            out.stayed = i32::from(
                away > 0
                    && tags
                        .all()
                        .any(|known| known.is_usable() && !looks.turned(known.tag.id, away)),
            );
        }
        out
    }

    /// Reads the tag at the reader, and writes it when it is the one that waits for the operator's answer. The tag, and
    /// whether it was blank. One whose write isn't done is left for its next pass, so it reads as one that left.
    async fn look_and_write(
        self,
        slot: Slot<'_>,
        looks: &Looks,
        publish: &impl Publish,
        memory: &mut Memory,
    ) -> (Tag, bool) {
        let tag = self.read_tag(memory).await;
        let blank = tag.blank != 0;
        let waiting = slot.waiting.get().filter(|waiting| waiting.id == tag.id);
        let (Some(waiting), true) = (waiting, tag.is_tag()) else {
            return (tag, blank);
        };
        let block: Block = core::array::from_fn(|i| waiting.area[i]);
        // A write that stopped partway leaves another block, which the slot must not take.
        let partial = tag.has_block != 0 && tag.block != block;
        if !blank && !partial {
            return (tag, false);
        }
        let left = Tag {
            layout: Layout::ReadFailed,
            has_block: 0,
            ..tag
        };
        let unwritten = if partial { left } else { tag };
        if !looks.came_past(tag.id) {
            return (unwritten, blank);
        }
        let ident = match self.reselect().await {
            Ok(ident) if ident.id() == tag.id => ident,
            _ => return (left, blank),
        };
        let mut acks = Acks::NONE;
        let (before, check, _) = self.write(ident, &waiting.area, false, memory, &mut acks).await;
        publish.tag(&before, memory);
        publish.check(&check, &acks);
        self.0.run(Op::Tell(WROTE)).await;
        if check.lost != 0 {
            return (left, blank);
        }
        if check.written == 0 || check.verified == 0 {
            return (unwritten, blank);
        }
        let name = waiting.area[16..]
            .first_chunk()
            .and_then(super::layout::name)
            .map_or(Text::EMPTY, |name| Text::of(&[name]));
        let written = Tag {
            layout: Layout::Qidi,
            has_block: 1,
            blank: 0,
            block,
            name,
            ..tag
        };
        (written, blank)
    }
}
