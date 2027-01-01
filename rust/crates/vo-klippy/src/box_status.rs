//! The QIDI Box's status as its clients read it, `printer.multi_color_controller`, from the saved variables, the
//! filament library and the Box's sensors.
//!
//! Klipper compares and sends this status once a second to every client, and it has 450 values. So the library keeps a
//! hash of each value it gave, and `vo_box_status_update` writes only the ones that changed, as JSON the caller merges
//! into the status it has. The names, types and rules are QIDI's `multi_color_controller.so`'s, as it was seen running
//! (`installer/tests/gcode_flow/test_box_status.py` compares the two).
//!
//! Nothing here can fail for what an operator saved. A value that isn't what its name says counts as unset.

pub(crate) mod json;
mod library;

use core::ffi::c_void;
use core::iter;

use json::{Json, Out, NULL};
pub use library::Entry;
use library::{Filament, Library};

/// "VBOX", which `vo_box_status_init` writes and `vo_box_status_update` checks.
const MAGIC: u32 = 0x5642_4f58;
/// How many Boxes the status has fields for, and the slots of one.
pub const BOXES: usize = 4;
const SLOTS: usize = 4;
/// More than the fields there are.
const FIELDS: usize = 480;
/// The external spool, saved as the slot after the last Box's.
const EXTERNAL: usize = BOXES * SLOTS;
/// A slot with no filament or color set.
const DEFAULT_FILAMENT: &[u8] = b"QFA00";
const DEFAULT_COLOR: &[u8] = b"FAFAFA";
/// A Box's temperature is shown again once it moved this far, in hundredths of a degree, so the sensor's last digit
/// doesn't send the status to every client once a second.
const TEMP_STEP: u32 = 10;

/// One Box's readings, `struct vo_box_reading`.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Reading {
    /// Hundredths of a degree.
    pub temperature: i32,
    pub target: i32,
    pub humidity: i32,
    /// Nonzero for a slot with filament at its inlet.
    pub inserted: [u8; SLOTS],
}

/// What `vo_box_status_update` shows, `struct vo_box_status_in`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Input {
    /// The saved variables, a JSON object.
    pub saved: *const u8,
    /// The filament library's text and its index, which `vo_box_library_read` made from it.
    pub library: *const u8,
    pub index: *const Entry,
    pub saved_len: u32,
    pub library_len: u32,
    pub filaments: u32,
    /// The hub sensor, 1 without filament.
    pub hub: i32,
    /// Nonzero with filament at the toolhead.
    pub toolhead: i32,
    /// Nonzero on a printer with a USB Box. Without one, `box_count` counted RS-485 Boxes.
    pub has_box: i32,
    /// A number the caller changes with `saved` or `library`.
    pub version: u32,
    pub boxes: [Reading; BOXES],
}

/// What a status was made from.
#[derive(Clone, Copy, Default, PartialEq, Eq)]
struct Seen {
    version: u32,
    hub: i32,
    toolhead: i32,
    boxes: [Reading; BOXES],
}

#[repr(C)]
struct State {
    magic: u32,
    /// Nonzero once a status was made from `seen`.
    is_made: u32,
    seen: Seen,
    /// Each field's hash as last given, 0 for one never given.
    given: [u64; FIELDS],
}

fn hash(value: &[u8]) -> u64 {
    let hash = value.iter().fold(0xcbf2_9ce4_8422_2325u64, |hash, &byte| {
        (hash ^ u64::from(byte)).wrapping_mul(0x0000_0100_0000_01b3)
    });
    hash.max(1)
}

/// Writes the fields that changed. They come in the same order every time, so each has its place in `given`.
struct Fields<'a, 'b> {
    out: Out<'b>,
    given: &'a mut [u64; FIELDS],
    at: usize,
}

impl Fields<'_, '_> {
    /// A field named by `name`'s parts.
    fn put(&mut self, name: &[&[u8]], value: impl FnOnce(&mut Out)) {
        let start = self.out.mark();
        self.out.put(b"\"");
        for part in name {
            self.out.put(part);
        }
        self.out.put(b"\":");
        let from = self.out.mark();
        value(&mut self.out);
        let hash = hash(self.out.since(from));
        match self.given.get_mut(self.at) {
            Some(given) if *given == hash => self.out.back_to(start),
            Some(given) => {
                *given = hash;
                self.out.put(b",");
            }
            None => self.out.fail(),
        }
        self.at += 1;
    }

    fn int(&mut self, name: &[&[u8]], value: i64) {
        self.put(name, |out| out.int(value));
    }

    fn string(&mut self, name: &[&[u8]], value: &[u8]) {
        self.put(name, |out| quoted(out, value));
    }

    fn raw(&mut self, name: &[&[u8]], value: &[u8]) {
        self.put(name, |out| out.put(value));
    }
}

fn quoted(out: &mut Out, text: &[u8]) {
    out.put(b"\"");
    out.put(text);
    out.put(b"\"");
}

/// Hundredths as Python writes the number, `45.0` or `25.13`.
fn decimal(out: &mut Out, hundredths: i32) {
    if hundredths < 0 {
        out.put(b"-");
    }
    let value = hundredths.unsigned_abs();
    out.int(i64::from(value / 100));
    out.put(b".");
    out.int(i64::from(value / 10 % 10));
    if !value.is_multiple_of(10) {
        out.int(i64::from(value % 10));
    }
}

/// One digit as text, for a name.
fn digit(value: usize) -> [u8; 1] {
    [b'0' + (value % 10) as u8]
}

/// `prefix` and a number below 100, a saved variable's name.
pub(crate) fn numbered<'a>(buffer: &'a mut [u8; 24], prefix: &[u8], number: usize) -> &'a [u8] {
    let mut out = Out::new(buffer);
    out.put(prefix);
    out.int(number as i64);
    let len = out.len().unwrap_or(0);
    buffer.get(..len).unwrap_or(&[])
}

/// The filament and color saved for a slot.
#[derive(Clone, Copy)]
struct Spool<'a> {
    id: &'a [u8],
    color: Json<'a>,
    filament: Option<Filament<'a>>,
}

impl<'a> Spool<'a> {
    fn new(saved: Json<'a>, library: Library<'a>, slot: usize) -> Self {
        let mut name = [0; 24];
        let id = saved
            .get(numbered(&mut name, b"filament_slot", slot))
            .string()
            .filter(|id| !id.is_empty())
            .unwrap_or(DEFAULT_FILAMENT);
        Self {
            id,
            color: saved.get(numbered(&mut name, b"color_slot", slot)),
            filament: library.by_id(id.trim_ascii()),
        }
    }

    fn name(&self, unknown: &'static [u8]) -> &'a [u8] {
        self.filament.map_or(unknown, Filament::short_name)
    }

    /// The spool's colors without the `#` they may be saved with, one or more.
    fn colors(&self) -> impl Iterator<Item = &'a [u8]> {
        // The colors of a list, or the one that isn't in a list.
        let all = self.color.items().chain(iter::once(self.color));
        let mut colors = all
            .filter_map(Json::string)
            .filter(|color| !color.is_empty())
            .map(|color| color.strip_prefix(b"#").unwrap_or(color));
        let first = colors.next().unwrap_or(DEFAULT_COLOR);
        iter::once(first).chain(colors)
    }

    fn put_colors(&self, out: &mut Out) {
        for color in self.colors() {
            out.put(b"\"#");
            out.put(color);
            out.put(b"\",");
        }
    }

    fn is_like(&self, other: &Self) -> bool {
        self.name(b"Unknown") == other.name(b"Unknown") && self.colors().eq(other.colors())
    }
}

/// The slots that hold the same filament in the same color, two or more, which a runout can continue from.
fn refills(out: &mut Out, spools: &[Spool; EXTERNAL], inserted: impl Fn(usize) -> bool) {
    out.put(b"[");
    for (slot, spool) in spools.iter().enumerate() {
        let alike = |other: usize| inserted(other) && spools.get(other).is_some_and(|other| spool.is_like(other));
        // Each group once, by its first slot
        if !inserted(slot) || (0..slot).any(alike) || !(slot + 1..EXTERNAL).any(alike) {
            continue;
        }
        // One color is a string, and several are a list.
        let several = spool.colors().nth(1).is_some();
        out.put(if several { b"{\"color\":[" } else { b"{\"color\":" });
        spool.put_colors(out);
        out.close(if several { b"],\"type\":" } else { b",\"type\":" });
        quoted(out, spool.name(b"Unknown"));
        out.put(b",\"slot\":[");
        for other in (slot..EXTERNAL).filter(|&other| alike(other)) {
            quoted(out, &[b'1' + (other / SLOTS) as u8, b'A' + (other % SLOTS) as u8]);
            out.put(b",");
        }
        out.close(b"]");
        out.put(b"},");
    }
    out.close(b"]");
}

fn update(given: &mut [u64; FIELDS], input: &Input, saved: Json, library: Library, out: &mut [u8]) -> Option<usize> {
    let mut fields = Fields {
        out: Out::new(out),
        given,
        at: 0,
    };
    let f = &mut fields;
    let count = if input.has_box == 0 {
        0
    } else {
        saved.get(b"box_count").int().unwrap_or(0).clamp(0, BOXES as i64)
    };
    let present = |number: usize| (number as i64) < count;
    let inserted = |slot: usize| {
        let reading = input
            .boxes
            .get(slot / SLOTS)
            .map_or(0, |reading| reading.inserted[slot % SLOTS]);
        present(slot / SLOTS) && reading != 0
    };
    // Without a Box none of its slots is loaded, whatever was saved.
    let loaded = Some(saved.get(b"last_load_slot"))
        .filter(|slot| count > 0 && !slot.is_null())
        .map_or(b"\"slot16\"".as_slice(), Json::text);
    let mut spools = [Spool {
        id: DEFAULT_FILAMENT,
        color: NULL,
        filament: None,
    }; EXTERNAL];
    // Nor does a slot have the filament saved for it.
    let kept = if count > 0 { saved } else { NULL };
    for (slot, spool) in spools.iter_mut().enumerate() {
        *spool = Spool::new(kept, library, slot);
    }

    f.out.put(b"{");
    let start = f.out.mark();
    f.out.put(b"\"box\":{");
    let empty = f.out.mark();
    f.raw(&[b"last_load_slot"], loaded);
    f.raw(&[b"loaded_slot"], loaded);
    f.int(&[b"is_tool_change"], 0);
    f.put(&[b"auto_refill"], |out| refills(out, &spools, inserted));
    f.string(&[b"identity"], b"box_v1");
    f.int(&[b"box_count"], count);
    f.int(&[b"b_endstop_state"], input.hub.into());
    for (number, reading) in input.boxes.iter().enumerate() {
        box_fields(f, number, present(number), reading, &spools);
    }
    f.int(&[b"buffer_hall0_adc"], 0);
    f.int(&[b"buffer_hall1_adc"], 0);
    f.raw(&[b"buffer_photo0"], b"false");
    f.raw(&[b"buffer_photo1"], b"false");
    f.string(&[b"buffer_version"], b"");
    if f.out.mark() == empty {
        f.out.back_to(start);
    } else {
        f.out.close(b"},");
    }

    f.raw(
        &[b"task"],
        b"{\"flow_id\":null,\"current_queue\":[],\"current_step\":\"\",\"is_paused\":false}",
    );
    f.raw(&[b"box_warning_info"], b"[]");
    let external = Spool::new(saved, library, EXTERNAL);
    f.put(&[b"extra"], |out| external_spool(out, &external));
    f.raw(&[b"filament_dry_extra"], b"{\"dry_state\":0,\"end_time\":0}");
    f.raw(
        &[b"extruder_limit_state"],
        if input.toolhead != 0 { b"true" } else { b"false" },
    );
    for name in [
        b"auto_init_detect".as_slice(),
        b"auto_read_rfid",
        b"auto_reload_detect",
        b"enable_box",
        b"load_retry_num",
    ] {
        let value = saved.get(name);
        f.raw(&[name], if value.is_null() { b"0" } else { value.text() });
    }
    f.int(&[b"box_count"], count);
    f.raw(
        &[b"operation"],
        b"{\"box_button_state\":0,\"operate_state\":0,\"active_slot\":\"slot16\"}",
    );
    let changed = f.out.mark() > 1;
    f.out.close(b"}");
    let len = f.out.len()?;
    Some(if changed { len } else { 0 })
}

fn box_fields(f: &mut Fields, number: usize, present: bool, reading: &Reading, spools: &[Spool; EXTERNAL]) {
    let prefix: &[u8] = &[b'b', b'o', b'x', b'0' + number as u8, b'_'];
    f.int(
        &[prefix, b"aht20_humidity"],
        if present { reading.humidity.into() } else { 0 },
    );
    f.put(&[prefix, b"aht20_temp"], |out| {
        if present {
            decimal(out, reading.temperature);
        } else {
            out.int(0);
        }
    });
    f.put(&[prefix, b"box_target_temp"], |out| {
        if present {
            decimal(out, reading.target);
        } else {
            out.int(0);
        }
    });
    f.int(&[prefix, b"hall_pulses"], 0);
    for slot in 0..SLOTS {
        let value = i64::from(present && reading.inserted[slot] != 0);
        f.int(&[prefix, b"box_inserted_", &digit(slot)], value);
    }
    for name in [
        b"filament_inserted_".as_slice(),
        b"limit_load_change_count_",
        b"limit_4in1_change_count_",
    ] {
        for slot in 0..SLOTS {
            f.int(&[prefix, name, &digit(slot)], 0);
        }
    }
    f.int(&[prefix, b"is_online"], present.into());
    f.int(&[prefix, b"dry_state"], 0);
    f.int(&[prefix, b"end_time"], 0);
    f.string(&[prefix, b"test_date_box_instert_state"], b"0000");
    f.string(&[prefix, b"test_date_filament_instert_state"], b"0000");
    f.string(&[prefix, b"test_date_box_instert_change_count"], b"00,00,00,00");
    f.string(&[prefix, b"test_date_filament_instert_change_count"], b"00,00,00,00");
    for slot in 0..SLOTS {
        let name = &digit(slot);
        let fixed: [(&[u8], usize); 7] = [
            (b"_index", slot),
            (b"_vendor", 1),
            (b"_type", 1),
            (b"_info_from_rfid", 0),
            (b"_read_rfid_state", 0),
            (b"_color_rgb", 1),
            (b"_temp", 1),
        ];
        for (field, value) in fixed {
            f.int(&[prefix, b"slots_", name, field], value as i64);
        }
    }
    for slot in 0..SLOTS {
        if let Some(spool) = spools.get(number * SLOTS + slot) {
            slot_fields(f, prefix, slot, spool);
        }
    }
}

fn slot_fields(f: &mut Fields, prefix: &[u8], slot: usize, spool: &Spool) {
    let (name, info): (&[u8], &[u8]) = (&digit(slot), b"filament_info_");
    let found = spool.filament;
    f.int(&[prefix, info, name, b"_index"], slot as i64);
    f.string(&[prefix, info, name, b"_filament_id"], spool.id);
    f.int(&[prefix, info, name, b"_info_from_rfid"], 0);
    f.int(&[prefix, info, name, b"_read_rfid_state"], 0);
    f.string(
        &[prefix, info, name, b"_vendor_str"],
        found.map_or(b"", Filament::vendor),
    );
    f.string(&[prefix, info, name, b"_filament_str"], spool.name(b"Unknown"));
    f.string(
        &[prefix, info, name, b"_filament_type"],
        found.map_or(b"", Filament::kind),
    );
    f.put(&[prefix, info, name, b"_color_rgb_str"], |out| {
        out.put(b"[");
        spool.put_colors(out);
        out.close(b"]");
    });
    f.int(&[prefix, info, name, b"_filament_per"], 100);
    let (min, max) = found.map_or((0, 0), Filament::nozzle);
    f.int(&[prefix, info, name, b"_min_temp"], min);
    f.int(&[prefix, info, name, b"_max_temp"], max);
    let (min, max) = found.map_or((0, 0), Filament::chamber);
    f.int(&[prefix, info, name, b"_box_min_temp"], min);
    f.int(&[prefix, info, name, b"_box_max_temp"], max);
}

fn external_spool(out: &mut Out, spool: &Spool) {
    let unknown: &[u8] = b"Unknown";
    let found = spool.filament;
    out.put(b"{\"identity\":\"external\",\"filament_info\":{\"filament_id\":");
    quoted(out, spool.id);
    out.put(b",\"filament_str\":");
    quoted(out, spool.name(b"Unknown"));
    out.put(b",\"filament_type\":");
    quoted(out, found.map_or(unknown, Filament::kind));
    out.put(b",\"color_rgb_str\":[");
    spool.put_colors(out);
    out.close(b"],\"vendor_str\":");
    quoted(out, found.map_or(unknown, Filament::vendor));
    let nozzle = found.map_or((190, 240), Filament::nozzle);
    // It isn't in a Box, so it has no Box temperatures.
    let numbers: [(&[u8], i64); 5] = [
        (b",\"min_temp\":", nozzle.0),
        (b",\"max_temp\":", nozzle.1),
        (b",\"box_min_temp\":", 0),
        (b",\"box_max_temp\":", 0),
        (b",\"filament_per\":", 100),
    ];
    for (name, value) in numbers {
        out.put(name);
        out.int(value);
    }
    out.put(b"}}");
}

/// A caller's bytes, or None for null.
///
/// # Safety
/// `data` is null or points to `len` readable values that nothing writes while the result is used.
pub(crate) unsafe fn slice<'a, T>(data: *const T, len: usize) -> Option<&'a [T]> {
    if data.is_null() || !data.is_aligned() || len > isize::MAX as usize / size_of::<T>() {
        return None;
    }
    // SAFETY: checked non-null and aligned, and the caller gives `len` values.
    Some(unsafe { core::slice::from_raw_parts(data, len) })
}

/// As `slice`, for what the call writes.
///
/// # Safety
/// `data` is null or points to `len` writable, initialized values that nothing else uses while the result is.
pub(crate) unsafe fn slice_mut<'a, T>(data: *mut T, len: usize) -> Option<&'a mut [T]> {
    if data.is_null() || !data.is_aligned() || len > isize::MAX as usize / size_of::<T>() {
        return None;
    }
    // SAFETY: checked non-null and aligned, and the caller gives `len` values.
    Some(unsafe { core::slice::from_raw_parts_mut(data, len) })
}

/// The bytes a status takes, aligned to 8.
#[unsafe(no_mangle)]
pub extern "C" fn vo_box_status_bytes() -> usize {
    size_of::<State>()
}

/// Sets up a status that has given nothing yet, or makes one give everything again. Returns 0, or -1 for a null or
/// misaligned `state` or `bytes` below `vo_box_status_bytes()`.
///
/// # Safety
/// `state` is null or points to `bytes` writable bytes, which no other call uses while this one runs.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_status_init(state: *mut c_void, bytes: usize) -> i32 {
    let status = state.cast::<State>();
    if status.is_null() || !status.is_aligned() || bytes < vo_box_status_bytes() {
        return -1;
    }
    // SAFETY: the caller gives `bytes` bytes, at least a status's, aligned as checked.
    unsafe {
        status.write(State {
            magic: MAGIC,
            is_made: 0,
            seen: Seen::default(),
            given: [0; FIELDS],
        });
    }
    0
}

/// Indexes a filament library's text, a JSON object of QIDI's shape, into `index`. Returns how many filaments it has,
/// or -1 for a null or misaligned pointer. When that is more than `room`, call it again with room for them all.
///
/// # Safety
/// `text` points to `len` readable bytes and `index` to `room` writable entries, or either is null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_library_read(text: *const u8, len: u32, index: *mut Entry, room: u32) -> i32 {
    // SAFETY: the caller gives them or null.
    let (Some(text), Some(index)) = (unsafe { (slice(text, len as usize), slice_mut(index, room as usize)) }) else {
        return -1;
    };
    i32::try_from(library::read(text, index)).unwrap_or(-1)
}

/// Writes what changed since the last call to `out`, a JSON object to merge into the last status, its `box` member
/// into the last `box`. Returns its length, 0 when nothing changed, -1 for a status that isn't set up or a null or
/// misaligned pointer, or -2 when `room` is too small. After -2 the status has to be set up again.
///
/// # Safety
/// `state` is a status `vo_box_status_init` set up, or null, and one thread uses it. `input` is null or valid, and its
/// pointers are null or have as many values as it says. `out` is null or points to `room` writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_status_update(state: *mut c_void, input: *const Input, out: *mut u8, room: u32) -> i32 {
    let status = state.cast::<State>();
    if status.is_null() || !status.is_aligned() || input.is_null() || !input.is_aligned() {
        return -1;
    }
    // SAFETY: the caller gives a status and an input, alone on this thread, and `State`'s fields take any bits.
    let (status, input) = unsafe { (&mut *status, &*input) };
    if status.magic != MAGIC {
        return -1;
    }
    // SAFETY: the caller gives as many values as the input says, or null.
    let (saved, text, index, out) = unsafe {
        (
            slice(input.saved, input.saved_len as usize),
            slice(input.library, input.library_len as usize),
            slice(input.index, input.filaments as usize),
            slice_mut(out, room as usize),
        )
    };
    let (Some(saved), Some(out)) = (saved.and_then(Json::new), out) else {
        return -1;
    };
    let library = Library {
        text: text.unwrap_or(&[]),
        index: index.unwrap_or(&[]),
    };
    let mut input = *input;
    for (reading, seen) in input.boxes.iter_mut().zip(&status.seen.boxes) {
        let moved = reading.temperature.abs_diff(seen.temperature) >= TEMP_STEP;
        if status.is_made != 0 && !moved && reading.temperature != 0 {
            reading.temperature = seen.temperature;
        }
    }
    let seen = Seen {
        version: input.version,
        hub: input.hub,
        toolhead: input.toolhead,
        boxes: input.boxes,
    };
    if status.is_made != 0 && status.seen == seen {
        return 0;
    }
    match update(&mut status.given, &input, saved, library, out) {
        Some(len) => {
            (status.seen, status.is_made) = (seen, 1);
            i32::try_from(len).unwrap_or(-2)
        }
        None => -2,
    }
}

#[cfg(test)]
mod tests;
