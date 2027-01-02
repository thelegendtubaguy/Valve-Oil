//! What Valve Oil keeps of the spool tags in a QIDI Box's slots: which slot was read from a tag, which slots the start-up
//! read leaves out, and the blank tags that wait for the operator to say which filament their spool is.
//!
//! The caller keeps what is known as `{"slots": {"<slot>": {...}}, "ignored": [tag]}` between calls, and saves its parts
//! once they change. A slot has, each only while it is so,
//!
//! - `tagless`, how many of its reads in a row found no tag with its filament in, and `seen`, its inlet then
//! - `mark`, `{"format", "loaded"}` of the tag its spool was read from, and `was`, its inlet at the last look
//! - `blank`, `{"tag"}` of the blank tag its spool has, and once answered its `filament`, `colors`, and `name`
//! - `written`, that its tag was written or began to be, but not read back, and `rereads`, the reads started for that
//!
//! An inlet is 0 with filament, 1 without, and null when it isn't known.

use crate::box_command::label;
use crate::box_status::json::{Json, Out, NULL};
use crate::box_status::{numbered, slice, slice_mut};

const SLOTS: usize = 16;
/// This many tagless reads in a row leave a slot out of the start-up read. Two, so that a tagged spool whose read
/// missed once is read again at the next start.
const LEFT_OUT: i64 = 2;
/// How many blank tags that aren't asked about again are kept.
const IGNORED: usize = 64;
/// How many more reads a tag that was written but not read back gets.
const REREADS: i64 = 1;
const FILAMENT: Option<i64> = Some(0);
const CLEAR: Option<i64> = Some(1);
const TRUE: Json = Json::TRUE;
/// The colors a slot keeps of a QIDI tag, which has no room for more.
const BLOCK_COLORS: usize = 4;

/// What is known of one slot.
#[derive(Clone, Copy)]
struct Slot<'a> {
    tagless: i64,
    seen: Json<'a>,
    format: Option<&'a [u8]>,
    is_loaded: bool,
    was: Json<'a>,
    blank: Json<'a>,
    is_written: bool,
    rereads: i64,
}

impl<'a> Slot<'a> {
    fn of(known: Json<'a>) -> Self {
        let mark = known.get(b"mark");
        Self {
            tagless: known.get(b"tagless").int().unwrap_or(0).clamp(0, LEFT_OUT),
            seen: known.get(b"seen"),
            format: mark.get(b"format").string(),
            is_loaded: mark.get(b"loaded") == TRUE,
            was: known.get(b"was"),
            blank: known.get(b"blank"),
            is_written: known.get(b"written") == TRUE,
            rereads: known.get(b"rereads").int().unwrap_or(0),
        }
    }

    fn answer(&self) -> Option<&'a [u8]> {
        self.blank.get(b"filament").string().filter(|id| !id.is_empty())
    }
}

/// The call, and what it changes.
struct Tags<'a> {
    call: Json<'a>,
    slots: [Slot<'a>; SLOTS],
    /// A tag to add to the ignored ones.
    ignores: Option<&'a [u8]>,
    /// The blank tag `slot` was answered for, whose filament the call has.
    answered: Option<usize>,
}

/// Opens an answer's list, and says what goes in it.
struct Lines {
    any: bool,
}

impl Lines {
    /// `"<kind>":["<line>", ...`, one line at a time, `end`ed after the last.
    fn add(&mut self, out: &mut Out, kind: &[u8], parts: &[&[u8]]) {
        if self.any {
            out.put(b",");
        } else {
            out.put(b",\"");
            out.put(kind);
            out.put(b"\":[");
            self.any = true;
        }
        out.put(b"\"");
        for part in parts {
            out.put(part);
        }
        out.put(b"\"");
    }

    fn end(&mut self, out: &mut Out) {
        if self.any {
            out.put(b"]");
            self.any = false;
        }
    }
}

impl<'a> Tags<'a> {
    fn inlet(&self, slot: usize) -> Option<i64> {
        self.call.get(b"inlets").items().nth(slot).and_then(Json::int)
    }

    fn inlet_text(&self, slot: usize) -> Json<'a> {
        self.call.get(b"inlets").items().nth(slot).unwrap_or(NULL)
    }

    fn text(&self, name: &[u8]) -> &'a [u8] {
        self.call.get(name).string().unwrap_or(&[])
    }

    fn is(&self, name: &[u8]) -> bool {
        self.call.get(name) == TRUE
    }

    fn is_ignored(&self, tag: &[u8]) -> bool {
        let known = self.call.get(b"state").get(b"ignored");
        known.items().any(|item| item.string() == Some(tag))
    }

    /// Ends the question or the answer for a slot's blank tag.
    fn drop_blank(&mut self, out: &mut Out, log: &mut Lines, slot: usize, why: &[&[u8]]) {
        if let Some(known) = self.slots.get_mut(slot).filter(|known| !known.blank.is_null()) {
            known.blank = NULL;
            let place = label(slot as i64);
            log.add(
                out,
                b"log",
                &[
                    b"slot ",
                    &place,
                    b"'s blank tag question dropped: ",
                    why.first().unwrap_or(&b"".as_slice()),
                    why.get(1).unwrap_or(&b"".as_slice()),
                ],
            );
        }
    }

    /// Once a second. Filament that left its slot, or was put in it, changes what is known of the slot.
    fn watch(&mut self, out: &mut Out) {
        let mut log = Lines { any: false };
        for slot in 0..SLOTS {
            let (inlet, text) = (self.inlet(slot), self.inlet_text(slot));
            let place = label(slot as i64);
            let Some(known) = self.slots.get_mut(slot) else {
                break;
            };
            if known.tagless > 0 {
                if known.seen.is_null() {
                    known.seen = text;
                } else if known.seen != text {
                    known.tagless = 0;
                    log.add(
                        out,
                        b"log",
                        &[&place, b" changed filament; the start-up read reads it again"],
                    );
                }
            }
            if known.format.is_some() {
                // A spool read on an empty slot's rollers counts as in once its inlet goes from clear to filament. A Box
                // says that an inlet is clear only a moment after Klipper starts, and until then it reads as filament.
                let was = known.was.int();
                known.was = text;
                if known.is_loaded && inlet == CLEAR {
                    known.format = None;
                } else if was == CLEAR && inlet == FILAMENT {
                    known.is_loaded = true;
                }
            }
            if inlet == CLEAR {
                self.drop_blank(out, &mut log, slot, &[b"its filament left the slot"]);
            }
        }
        log.end(out);
    }

    /// A read of `slot` ended. It took a tag when it was `accepted`. `blank` is the one blank tag that turned with the
    /// slot's spool, and `stayed` says that the read found only a tag that didn't.
    fn read(&mut self, out: &mut Out, slot: usize) {
        let (accepted, inlet, seen) = (self.is(b"accepted"), self.inlet(slot), self.inlet_text(slot));
        let place = label(slot as i64);
        let (colors, blank) = (self.call.get(b"color"), self.call.get(b"blank").string());
        let (format, stayed) = (self.text(b"layout"), self.is(b"stayed"));
        let Some(&known) = self.slots.get(slot) else {
            return;
        };
        let mut log = Lines { any: false };
        if stayed {
            log.add(
                out,
                b"log",
                &[b"slot ", &place, b"'s read found only a tag that stayed at the reader"],
            );
        }
        let mut now = known;
        now.is_written = false;
        if accepted {
            now.format = Some(if format.is_empty() { b"qidi" } else { format });
            (now.is_loaded, now.was) = (inlet == FILAMENT, seen);
            (now.tagless, now.seen) = (0, NULL);
        } else {
            now.format = None;
            if inlet == FILAMENT {
                (now.tagless, now.seen) = ((known.tagless + 1).min(LEFT_OUT), seen);
            } else {
                now.tagless = 0;
            }
        }
        let asked = known.blank.get(b"tag").string();
        if let Some(tag) = blank.filter(|tag| {
            // An answer stays with its tag.
            !accepted && inlet == FILAMENT && asked != Some(tag) && known.answer().is_none() && !self.is_ignored(tag)
        }) {
            now.blank = self.call.get(b"blank");
            log.add(out, b"log", &[b"slot ", &place, b"'s spool has a blank tag ", tag]);
        }
        if let Some(into) = self.slots.get_mut(slot) {
            *into = now;
        }
        if accepted {
            self.drop_blank(out, &mut log, slot, &[b"a read found a tag"]);
        }
        log.end(out);
        // The read set the slot to the tag's colors, which are the first of more in the answer.
        let more = known.blank.get(b"colors");
        if accepted
            && more.items().count() > BLOCK_COLORS
            && colors.items().count() == BLOCK_COLORS
            && more.items().zip(colors.items()).all(|(more, color)| more == color)
        {
            out.put(b",\"colors\":");
            out.put(more.text());
        }
        if stayed {
            let other = label((slot ^ 1) as i64);
            out.put(b",\"say\":\"Slot ");
            for part in [
                place.as_slice(),
                b"'s spool tag wasn't read. The tag at the reader didn't turn with the spool, so it's probably slot ",
                &other,
                b"'s. Slot ",
                &place,
                b" keeps its filament and spool.\"",
            ] {
                out.put(part);
            }
        }
        // The read ends with its feed, which may be before the written tag comes past again (Plus 5, 2026-12-20).
        let Some(now) = self.slots.get_mut(slot) else {
            return;
        };
        if accepted || now.blank.is_null() {
            now.rereads = 0;
        } else if known.is_written && now.rereads < REREADS {
            now.rereads += 1;
            out.put(b",\"reread\":true");
        }
    }

    /// A write of `slot`'s blank tag ended. One the tag refused ends its question, and the tag isn't asked about again,
    /// since it can't take the answer.
    fn written(&mut self, out: &mut Out, slot: usize) {
        let (lost, written, verified) = (self.is(b"lost"), self.is(b"written"), self.is(b"verified"));
        let (reason, place) = (self.text(b"reason"), label(slot as i64));
        let Some(known) = self.slots.get_mut(slot) else {
            return;
        };
        known.is_written |= lost || written && !verified;
        let mut log = Lines { any: false };
        let mut say = |out: &mut Out, parts: [&[u8]; 2]| {
            log.add(out, b"log", &[b"slot ", &place, b"'s blank tag ", parts[0], parts[1]]);
        };
        if lost {
            say(out, [b"left the reader mid-write; written as it next comes past", b""]);
        } else if written && verified {
            say(out, [b"written and read back", b""]);
        } else if written {
            say(out, [b"written but not read back: ", reason]);
        } else {
            let blank = known.blank;
            self.ignores = blank.get(b"tag").string();
            self.drop_blank(out, &mut log, slot, &[b"the tag can't be written: ", reason]);
            log.end(out);
            let named = blank.get(b"name").string().filter(|name| !name.is_empty());
            out.put(b",\"say\":\"Slot ");
            let filament = named.or(blank.get(b"filament").string()).unwrap_or(b"its filament");
            for part in [
                place.as_slice(),
                b"'s spool tag can't be written (",
                reason,
                b"). The slot stays set to ",
                filament,
                b".\"",
            ] {
                out.put(part);
            }
        }
        log.end(out);
    }

    /// The operator's answer for `slot`'s blank tag: its `filament`, `colors`, and `name`, or to `ignore` the tag.
    fn answer(&mut self, out: &mut Out, slot: usize) {
        let place = label(slot as i64);
        let fail = |out: &mut Out, text: &[u8]| {
            out.put(b",\"fail\":\"Slot ");
            out.put(&place);
            out.put(text);
            out.put(b"\"");
        };
        let asked = self.slots.get(slot).and_then(|known| known.blank.get(b"tag").string());
        let Some(tag) = asked else {
            return fail(out, b" has no blank spool tag waiting for its filament.");
        };
        if self.is(b"ignore") {
            self.ignores = Some(tag);
            if let Some(known) = self.slots.get_mut(slot) {
                known.blank = NULL;
            }
            out.put(b",\"say\":\"Slot ");
            out.put(&place);
            out.put(b"'s blank spool tag won't be asked about again. VO_BOX_RFID_WRITE SLOT=");
            out.int(slot as i64);
            out.put(b" FILAMENT=<ID> writes it.\"");
            return;
        }
        // The slots a running print uses, or null when it can't be told.
        let used = self.call.get(b"used");
        if self.is(b"printing") && (used.is_null() || used.items().any(|item| item.int() == Some(slot as i64))) {
            return fail(
                out,
                b" isn't set while a print that may use it runs. Answer once it ends.",
            );
        }
        self.answered = Some(slot);
        if let Some(known) = self.slots.get_mut(slot) {
            known.rereads = 0;
        }
        let blocker = self.blocker(slot);
        out.put(b",\"say\":\"Slot ");
        for part in [
            place.as_slice(),
            b" is set to ",
            self.text(b"name"),
            b". Its spool tag is written the next time it comes past the reader",
        ] {
            out.put(part);
        }
        if let Some(why) = blocker {
            out.put(b", in the slot's next read (not now: ");
            out.put(why);
            out.put(b").\"");
        } else {
            out.put(b", in a read of the slot that starts now.\",\"read\":true");
        }
    }

    /// Why `slot`'s read can't start now.
    fn blocker(&self, slot: usize) -> Option<&'static [u8]> {
        let loaded = |name: &[u8]| {
            let digits = self.call.get(name).string()?.strip_prefix(b"slot")?;
            let found: usize = core::str::from_utf8(digits).ok()?.parse().ok()?;
            (found < SLOTS).then_some(found)
        };
        let loaded = [loaded(b"slot_sync"), loaded(b"last_load_slot")];
        if self.is(b"prints") {
            Some(b"a print is running")
        } else if loaded.contains(&Some(slot)) {
            Some(b"its filament is loaded to the toolhead")
        } else if loaded != [None, None] || self.call.get(b"hub").int() == FILAMENT {
            Some(b"filament is loaded from the Box or at its hub")
        } else if self.is(b"busy") {
            Some(b"the Box is busy")
        } else if self.inlet(slot) != FILAMENT {
            Some(b"its inlet sensor sees no filament")
        } else {
            None
        }
    }

    /// `"state": {...}`, as it is now.
    fn put_state(&self, out: &mut Out) {
        out.put(b"{\"state\":{\"slots\":{");
        for (slot, known) in self.slots.iter().enumerate() {
            let begin = out.mark();
            out.put(b"\"");
            out.put(numbered(&mut [0; 24], b"", slot));
            out.put(b"\":{");
            let empty = out.mark();
            if known.tagless > 0 {
                out.put(b"\"tagless\":");
                out.int(known.tagless);
                out.put(b",\"seen\":");
                out.put(known.seen.text());
                out.put(b",");
            }
            if let Some(format) = known.format {
                out.put(b"\"mark\":{\"format\":\"");
                out.put(format);
                out.put(b"\",\"loaded\":");
                out.put(if known.is_loaded { b"true" } else { b"false" });
                out.put(b"},\"was\":");
                out.put(known.was.text());
                out.put(b",");
            }
            if !known.blank.is_null() {
                out.put(b"\"blank\":");
                self.put_blank(out, slot, known.blank);
                out.put(b",");
            }
            if known.is_written {
                out.put(b"\"written\":true,");
            }
            if known.rereads > 0 {
                out.put(b"\"rereads\":");
                out.int(known.rereads);
            }
            if out.mark() == empty {
                out.back_to(begin);
            } else {
                out.close(b"},");
            }
        }
        out.close(b"},\"ignored\":[");
        let known = self.call.get(b"state").get(b"ignored");
        let count = known.items().filter(|item| item.string().is_some()).count() + usize::from(self.ignores.is_some());
        let kept = known.items().filter(|item| item.string().is_some());
        for tag in kept.skip(count.saturating_sub(IGNORED)) {
            out.put(tag.text());
            out.put(b",");
        }
        if let Some(tag) = self.ignores {
            out.put(b"\"");
            out.put(tag);
            out.put(b"\"");
        }
        out.close(b"]}");
    }

    fn put_blank(&self, out: &mut Out, slot: usize, blank: Json) {
        let tag = blank.get(b"tag").string().or(blank.string()).unwrap_or(&[]);
        if self.answered != Some(slot) && blank.string().is_none() {
            out.put(blank.text());
            return;
        }
        out.put(b"{\"tag\":\"");
        out.put(tag);
        out.put(b"\"");
        if self.answered == Some(slot) {
            for name in [b"filament".as_slice(), b"colors", b"name"] {
                out.put(b",\"");
                out.put(name);
                out.put(b"\":");
                out.put(self.call.get(name).text());
            }
        }
        out.put(b"}");
    }
}

/// What was saved before Klipper started, as far as it can be used. Only a followed slot's mark counts, since no other
/// slot's reads are seen to change it.
fn load<'a>(call: Json<'a>, slots: &mut [Slot<'a>; SLOTS]) {
    for (slot, known) in slots.iter_mut().enumerate() {
        let mut buffer = [0; 24];
        let name = numbered(&mut buffer, b"", slot);
        let (tagless, mark, blank) = (
            call.get(b"tagless").get(name),
            call.get(b"marks").get(name),
            call.get(b"blanks").get(name),
        );
        let is_followed = call
            .get(b"followed")
            .items()
            .any(|item| item.int() == Some(slot as i64));
        *known = Slot::of(NULL);
        known.tagless = tagless
            .int()
            .filter(|_| tagless.string().is_none())
            .unwrap_or(0)
            .clamp(0, LEFT_OUT);
        known.format = mark
            .get(b"format")
            .string()
            .filter(|format| is_followed && !format.is_empty());
        known.is_loaded = mark.get(b"loaded") == TRUE;
        if blank.get(b"tag").string().is_some() {
            known.blank = blank;
        }
    }
}

/// What follows for the tags in the slots from what `call` says happened, a JSON object of `do`, the `state` known before,
/// the 16 slots' `inlets`, and what each needs. Writes `{"state": {...}}` to `out` with what else is to be done, and
/// returns its length:
///
/// - `load`, at Klipper's start, from the saved `tagless`, `marks`, and `blanks`, and the `followed` slots
/// - `watch`, once a second
/// - `read`, `written`, and `answer`, for a `slot`
/// - `blocker`, why a `slot`'s read can't start now, as `why`
/// - `start`, the `followed` slots the start-up read leaves out, as `left_out`
///
/// There may be lines to `log`, one to `say`, a command's `fail`, the slot's `colors` to save, a `read` to start now, or a
/// `reread` a second later. Returns -1 for what it doesn't know or a null pointer, or -2 when `room` is too small.
///
/// # Safety
/// `call` points to `len` readable bytes and `out` to `room` writable ones, or they are null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_tags(call: *const u8, len: u32, out: *mut u8, room: u32) -> i32 {
    // SAFETY: as the caller says.
    let (call, out) = unsafe { (slice(call, len as usize), slice_mut(out, room as usize)) };
    let (Some(call), Some(out)) = (call.and_then(Json::new), out) else {
        return -1;
    };
    let state = call.get(b"state").get(b"slots");
    let mut tags = Tags {
        call,
        slots: core::array::from_fn(|slot| Slot::of(state.get(numbered(&mut [0; 24], b"", slot)))),
        ignores: None,
        answered: None,
    };
    // What is done is written after the state it leaves, so first into the buffer's end.
    let (head, tail) = out.split_at_mut(out.len() / 2);
    let mut more = Out::new(tail);
    let slot = call
        .get(b"slot")
        .int()
        .and_then(|slot| usize::try_from(slot).ok())
        .filter(|slot| *slot < SLOTS);
    match (call.get(b"do").string().unwrap_or(&[]), slot) {
        (b"load", _) => load(call, &mut tags.slots),
        (b"watch", _) => tags.watch(&mut more),
        (b"read", Some(slot)) => tags.read(&mut more, slot),
        (b"written", Some(slot)) => tags.written(&mut more, slot),
        (b"answer", Some(slot)) => tags.answer(&mut more, slot),
        (b"blocker", Some(slot)) => {
            more.put(b",\"why\":");
            match tags.blocker(slot) {
                Some(why) => {
                    more.put(b"\"");
                    more.put(why);
                    more.put(b"\"");
                }
                None => more.put(b"null"),
            }
        }
        (b"start", _) => {
            more.put(b",\"left_out\":[");
            for (slot, known) in tags.slots.iter().enumerate() {
                let is_followed = call
                    .get(b"followed")
                    .items()
                    .any(|item| item.int() == Some(slot as i64));
                if known.tagless >= LEFT_OUT && is_followed && tags.inlet(slot) == FILAMENT {
                    more.int(slot as i64);
                    more.put(b",");
                }
            }
            more.close(b"]");
        }
        _ => return -1,
    }
    let mut out = Out::new(head);
    tags.put_state(&mut out);
    match more.len() {
        Some(_) => out.put(more.since(0)),
        None => out.fail(),
    }
    out.put(b"}");
    out.len().and_then(|len| i32::try_from(len).ok()).unwrap_or(-2)
}

#[cfg(test)]
mod tests;
