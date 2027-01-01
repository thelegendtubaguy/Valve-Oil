//! The QIDI Box's G-code commands, checked and turned into what Klipper is to do. The caller gives a command with its
//! parameters as Klipper split them, and gets back the G-code to run, what to say, why it failed, or the checked values.
//!
//! The commands that `multi_color_controller.py` registers do what QIDI's compiled module did, as
//! `installer/tests/gcode_flow/test_box_status.py` compares them, and failures read as Klipper's own.

use crate::box_status::json::{Json, Out, NULL};
use crate::box_status::{numbered, slice, slice_mut};
use crate::tag::layout;
use crate::tag::slot::{ACCEPTED, UNRECOGNIZED};

/// The external spool's slot.
const EXTERNAL_SLOT: i64 = 16;
const BOXES: usize = 4;
const SLOTS: usize = 4 * BOXES;
/// A nozzle temperature that suits a filament the library doesn't know.
const UNKNOWN_TOP: i64 = 240;
const DEFAULT_FILAMENT: &[u8] = b"QFA00";
/// As many colors as the spool library keeps for a slot.
const MAX_COLORS: usize = 16;
/// The longest turn of a spool, mm.
const MAX_TURN: (f64, &[u8]) = (2000., b"2000.0");

/// A number's limits, each with its text for the error.
type Limit = (f64, &'static [u8]);

/// One command, `{"name", "line", "params", "saved", "list"}`. `saved` has the saved variables it may read, and `list`
/// what the filament library is called.
struct Call<'a> {
    name: &'a [u8],
    line: &'a [u8],
    params: Json<'a>,
    saved: Json<'a>,
    library: Json<'a>,
    list: &'a [u8],
}

/// Why a command stopped, with its answer already written.
struct Stopped;
type Checked<T> = Result<T, Stopped>;

fn answer(out: &mut Out, kind: &[u8], parts: &[&[u8]]) {
    out.put(b"{\"");
    out.put(kind);
    out.put(b"\":\"");
    for part in parts {
        out.put(part);
    }
    out.put(b"\"}");
}

fn fail<T>(out: &mut Out, parts: &[&[u8]]) -> Checked<T> {
    answer(out, b"fail", parts);
    Err(Stopped)
}

/// A slot's name on the Box, such as 1A.
pub(crate) fn label(slot: i64) -> [u8; 2] {
    let slot = slot.clamp(0, EXTERNAL_SLOT - 1) as u8;
    [b'1' + slot / 4, b'A' + slot % 4]
}

/// A JSON string's text as UTF-16, its escapes undone, to compare texts that were escaped differently.
pub(crate) fn units(text: &[u8]) -> impl Iterator<Item = u16> + '_ {
    let mut rest = core::str::from_utf8(text).unwrap_or("").chars();
    let mut low = None;
    core::iter::from_fn(move || {
        if let Some(unit) = low.take() {
            return Some(unit);
        }
        let mut pair = [0; 2];
        let found = match rest.next()? {
            '\\' => match rest.next()? {
                'u' => {
                    let digits = (0..4).try_fold(0u16, |value, _| {
                        Some(value << 4 | u16::try_from(rest.next()?.to_digit(16)?).ok()?)
                    });
                    return digits;
                }
                'n' => '\n',
                't' => '\t',
                'r' => '\r',
                'b' => '\u{8}',
                'f' => '\u{c}',
                other => other,
            },
            other => other,
        };
        if let [first, second] = *found.encode_utf16(&mut pair) {
            low = Some(second);
            return Some(first);
        }
        pair.first().copied()
    })
}

fn is_color(text: &[u8]) -> bool {
    text.iter().all(u8::is_ascii_hexdigit)
}

/// An ID shaped like QFA00, the only shape a tag has room for.
pub(crate) fn is_filament_id(id: &[u8]) -> bool {
    matches!(id, [b'Q', b'F', kind, tens, ones]
        if kind.is_ascii_uppercase() && tens.is_ascii_digit() && ones.is_ascii_digit())
}

/// A spool's colors without white space and `#`, leaving out empty ones.
fn colors(text: &[u8]) -> impl Iterator<Item = &[u8]> {
    text.split(|&byte| byte == b',')
        .map(bare)
        .filter(|color| !color.is_empty())
}

fn bare(color: &[u8]) -> &[u8] {
    let mut color = color.trim_ascii();
    while let [b'#', rest @ ..] = color {
        color = rest;
    }
    color
}

impl<'a> Call<'a> {
    fn param(&self, name: &[u8]) -> Option<&'a [u8]> {
        self.params.get(name).string()
    }

    fn need(&self, out: &mut Out, name: &[u8]) -> Checked<&'a [u8]> {
        match self.param(name) {
            Some(value) => Ok(value),
            None => fail(out, &[b"Error on '", self.line, b"': missing ", name]),
        }
    }

    fn unreadable<T>(&self, out: &mut Out, value: &[u8]) -> Checked<T> {
        fail(out, &[b"Error on '", self.line, b"': unable to parse ", value])
    }

    /// A whole number as Python's `int()` reads it, or None without one.
    fn int(&self, out: &mut Out, name: &[u8]) -> Checked<Option<i64>> {
        let Some(text) = self.param(name) else {
            return Ok(None);
        };
        let whole = core::str::from_utf8(text.trim_ascii()).ok();
        match whole.and_then(|text| text.parse().ok()) {
            Some(value) => Ok(Some(value)),
            None => self.unreadable(out, text),
        }
    }

    fn within(&self, out: &mut Out, name: &[u8], value: f64, (min, max): (Limit, Limit)) -> Checked<()> {
        let (what, limit): (&[u8], _) = if value < min.0 {
            (b" must have minimum of ", min.1)
        } else if value > max.0 {
            (b" must have maximum of ", max.1)
        } else {
            return Ok(());
        };
        fail(out, &[b"Error on '", self.line, b"': ", name, what, limit])
    }

    fn int_within(&self, out: &mut Out, name: &[u8], limits: (Limit, Limit)) -> Checked<Option<i64>> {
        let value = self.int(out, name)?;
        if let Some(value) = value {
            self.within(out, name, value as f64, limits)?;
        }
        Ok(value)
    }

    fn slot(&self, out: &mut Out, last: Limit) -> Checked<i64> {
        self.need(out, b"SLOT")?;
        Ok(self.int_within(out, b"SLOT", ((0., b"0"), last))?.unwrap_or(0))
    }

    /// A number between its limits, or its default's text.
    fn float(&self, out: &mut Out, name: &[u8], default: &'static [u8], limits: (Limit, Limit)) -> Checked<&'a [u8]> {
        let Some(text) = self.param(name) else {
            return Ok(default);
        };
        let Some(value) = decimal(text.trim_ascii()) else {
            return self.unreadable(out, text);
        };
        self.within(out, name, value, limits)?;
        Ok(text.trim_ascii())
    }

    /// Whole numbers that only say so when one is missing, so the print whose file has the command goes on, as with
    /// QIDI's.
    fn ints<const N: usize>(&self, out: &mut Out, names: [&[u8]; N]) -> Checked<[i64; N]> {
        let mut values = [0; N];
        let mut missing = false;
        for (value, name) in values.iter_mut().zip(names) {
            match self.int(out, name)? {
                Some(found) => *value = found,
                None => missing = true,
            }
        }
        if !missing {
            return Ok(values);
        }
        out.put(b"{\"say\":\"");
        out.put(self.name);
        out.put(b" needs ");
        for (number, name) in names.iter().enumerate() {
            out.put(if number > 0 { b" and " } else { b"" });
            out.put(name);
            out.put(b"=");
        }
        out.put(b"\"}");
        Err(Stopped)
    }

    /// The library's filament of this ID, as (name, entry).
    fn by_id(&self, id: &[u8]) -> Option<(&'a [u8], Json<'a>)> {
        let id = id.trim_ascii();
        self.library
            .members()
            .find(|(_, entry)| entry.get(b"filament_id").string() == Some(id))
    }

    /// The library's filament called `vendor` and `filament` together.
    fn by_name(&self, vendor: &[u8], filament: &[u8]) -> Option<Json<'a>> {
        let joined = || units(vendor).chain([u16::from(b' ')]).chain(units(filament));
        let space = |unit: &u16| char::from_u32(u32::from(*unit)).is_some_and(char::is_whitespace);
        let blank = joined().take_while(space).count();
        let len = joined()
            .enumerate()
            .filter(|(_, unit)| !space(unit))
            .map(|(at, _)| at + 1)
            .last()
            .unwrap_or(0);
        let wanted = || joined().take(len).skip(blank);
        self.library
            .members()
            .find(|(name, _)| units(name).eq(wanted()))
            .map(|(_, entry)| entry)
    }
}

/// `SAVE_VARIABLE`'s literal as Klipper reads it from a line, in double quotes.
fn save(out: &mut Out, name: &[u8], slot: i64, value: &[&[u8]]) {
    out.put(b"\"SAVE_VARIABLE VARIABLE=");
    out.put(name);
    out.int(slot);
    out.put(b" VALUE=\\\"");
    for part in value {
        out.put(part);
    }
    out.put(b"\\\"\"");
}

fn update_filament(call: &Call, out: &mut Out) -> Checked<()> {
    let slot = call.slot(out, (16., b"16"))?;
    let mut color = call.need(out, b"COLOR")?;
    while let [b'#', rest @ ..] = color {
        color = rest;
    }
    let (vendor, filament) = (call.need(out, b"VENDOR")?, call.need(out, b"FILAMENT")?);
    let id = call
        .by_name(vendor, filament)
        .and_then(|entry| entry.get(b"filament_id").string());
    // An ID goes into a line of G-code.
    let plain = |id: &&[u8]| !id.is_empty() && !id.iter().any(|byte| b"\\'\"".contains(byte));
    let Some(id) = id.filter(plain) else {
        let place = label(slot);
        let (what, which): (&[u8], &[u8]) = if slot == EXTERNAL_SLOT {
            (b"The external spool", b"")
        } else {
            (b"Slot ", &place)
        };
        let gap: &[u8] = if vendor.is_empty() || filament.is_empty() {
            b""
        } else {
            b" "
        };
        answer(
            out,
            b"say",
            &[
                what,
                which,
                b"'s filament wasn't changed because ",
                vendor,
                gap,
                filament,
                b" is not in ",
                call.list,
                b".",
            ],
        );
        return Ok(());
    };
    if !is_color(color) {
        return fail(out, &[b"COLOR=", color, b" isn't a color such as FF8800"]);
    }
    out.put(b"{\"run\":[");
    save(out, b"filament_slot", slot, &[b"'", id, b"'"]);
    out.put(b",");
    save(out, b"color_slot", slot, &[b"['", color, b"']"]);
    out.put(b"]}");
    Ok(())
}

fn set_enable(call: &Call, out: &mut Out, name: &[u8]) -> Checked<()> {
    let [value] = call.ints(out, [b"ENABLE"])?;
    out.put(b"{\"run\":[\"SAVE_VARIABLE VARIABLE=");
    out.put(name);
    out.put(b" VALUE=");
    out.int(value);
    out.put(b"\"]}");
    Ok(())
}

fn box_temperature(call: &Call, out: &mut Out) -> Checked<()> {
    let [number, target] = call.ints(out, [b"BOX", b"TEMP"])?;
    out.put(b"{\"run\":[\"SET_HEATER_TEMPERATURE HEATER=heater_box");
    out.int(number);
    out.put(b" TARGET=");
    out.int(target);
    out.put(b"\"]}");
    Ok(())
}

/// A saved slot's number, such as 4 of `slot4`.
fn slot_of(saved: Json) -> Option<usize> {
    let digits = saved.string()?.strip_prefix(b"slot")?;
    let slot = core::str::from_utf8(digits).ok()?.parse().ok()?;
    (slot < SLOTS).then_some(slot)
}

/// `{"run": [G-code], "heated": [Box]}`, each Box of `targets` set to its target and every Box of `heated`.
fn put_heat(out: &mut Out, targets: [Option<i64>; BOXES], heated: [bool; BOXES]) {
    out.put(b"{\"run\":[");
    for (number, target) in (1..).zip(targets) {
        if let Some(target) = target {
            out.put(b"\"SET_HEATER_TEMPERATURE HEATER=heater_box");
            out.int(number);
            out.put(b" TARGET=");
            out.int(target);
            out.put(b"\",");
        }
    }
    out.close(b"]");
    out.put(b",\"heated\":[");
    for (number, _) in (1..).zip(heated).filter(|(_, heated)| *heated) {
        out.int(number);
        out.put(b",");
    }
    out.close(b"]}");
}

fn is_used(call: &Call) -> bool {
    call.saved.get(b"enable_box").int() == Some(1)
}

/// The Boxes a print heated before.
fn heated(call: &Call) -> [bool; BOXES] {
    let mut found = [false; BOXES];
    for (number, found) in (1..).zip(&mut found) {
        *found = call.saved.get(b"heated").items().any(|item| item.int() == Some(number));
    }
    found
}

/// A print's `VT<tool>=` is what its tool's filament wants the Box at. Each Box takes the lowest of its tools', and no
/// more than the filament in it that stands the least. `max_temps` has that of each slot with filament at its inlet,
/// without a Box nothing. A Box whose lowest is 0 keeps its target. With Use QIDI Box off nothing heats.
fn heat_boxes(call: &Call, out: &mut Out) -> Checked<()> {
    let mut targets = [None; BOXES];
    let mut buffer = [0; 24];
    let say = |out: &mut Out, parts: &[&[u8]]| {
        answer(out, b"say", parts);
        Err(Stopped)
    };
    for tool in 0..SLOTS {
        let name = numbered(&mut buffer, b"VT", tool);
        let Some(text) = call.param(name) else {
            continue;
        };
        // What can't be used only says so, and the print goes on.
        let value = core::str::from_utf8(text.trim_ascii())
            .ok()
            .and_then(|text| text.parse::<i64>().ok());
        let Some(value) = value else {
            return say(
                out,
                &[
                    b"BOX_TEMP_SET did nothing because ",
                    name,
                    b"=",
                    text,
                    b" isn't a whole number.",
                ],
            );
        };
        let Some(slot) = slot_of(call.saved.get(numbered(&mut [0; 24], b"value_t", tool))) else {
            return say(
                out,
                &[
                    b"BOX_TEMP_SET did nothing because T",
                    name.get(2..).unwrap_or(&[]),
                    b" has no QIDI Box slot.",
                ],
            );
        };
        if let Some(target) = targets.get_mut(slot / 4) {
            *target = Some(target.map_or(value, |lowest: i64| lowest.min(value)));
        }
    }
    if !is_used(call) {
        targets = [None; BOXES];
    }
    let mut heats = heated(call);
    for ((number, target), heats) in targets.iter_mut().enumerate().zip(&mut heats) {
        let Some(value) = *target else {
            continue;
        };
        let limit = (4 * number..4 * number + 4)
            .filter_map(|slot| {
                call.saved
                    .get(b"max_temps")
                    .get(numbered(&mut [0; 24], b"slot", slot))
                    .int()
            })
            .min();
        let value = value.min(limit.unwrap_or(0));
        *target = (value > 0).then_some(value);
        *heats |= value > 0;
    }
    put_heat(out, targets, heats);
    Ok(())
}

/// With Use QIDI Box off too, since a print that goes on from the external spool turns it off.
fn cool_boxes(call: &Call, out: &mut Out) -> Checked<()> {
    let heats = heated(call);
    put_heat(out, heats.map(|heats| heats.then_some(0)), heats);
    Ok(())
}

/// The flush has to melt the last filament as well as the next one.
fn flush(call: &Call, out: &mut Out) -> Checked<()> {
    let [hotend] = call.ints(out, [b"HOTEND"])?;
    let last = call
        .saved
        .get(b"last_load_filament_id")
        .string()
        .filter(|id| !id.is_empty());
    let (_, entry) = call.by_id(last.unwrap_or(DEFAULT_FILAMENT)).unwrap_or((&[], NULL));
    let top = entry.get(b"nozzle_temperature").items().nth(1).and_then(Json::int);
    out.put(b"{\"run\":[\"CHECK_HOTEND_AND_FLUSH HOTEND=");
    out.int(hotend.max(top.unwrap_or(UNKNOWN_TOP)));
    out.put(b"\"]}");
    Ok(())
}

/// A decimal number, close enough to hold against its limits. `core`'s own parser would add its tables to the library.
pub(crate) fn decimal(text: &[u8]) -> Option<f64> {
    let (negative, text) = match text {
        [b'-', rest @ ..] => (true, rest),
        [b'+', rest @ ..] => (false, rest),
        _ => (false, text),
    };
    let end = text
        .iter()
        .position(|byte| matches!(byte, b'e' | b'E'))
        .unwrap_or(text.len());
    let (mantissa, power) = text.split_at(end);
    let point = mantissa.iter().position(|&byte| byte == b'.');
    let digits = || mantissa.iter().filter(|&&byte| byte != b'.');
    if digits().next().is_none()
        || !digits().all(u8::is_ascii_digit)
        || mantissa.iter().filter(|&&byte| byte == b'.').count() > 1
    {
        return None;
    }
    let mut exponent = match power {
        [] => 0i32,
        [_, power @ ..] => core::str::from_utf8(power).ok()?.parse().ok()?,
    };
    exponent = exponent.checked_sub(i32::try_from(mantissa.len() - point.map_or(mantissa.len(), |at| at + 1)).ok()?)?;
    let whole = digits().fold(0., |value, digit| value * 10. + f64::from(digit - b'0'));
    // Past this the number is 0 or over any limit.
    let scale = (0..exponent.unsigned_abs().min(300)).fold(1., |scale: f64, _| scale * 10.);
    let value = if exponent < 0 { whole / scale } else { whole * scale };
    Some(if negative { -value } else { value })
}

/// A number's text as JSON has it. Python's `float()` takes `.5`, `5.` and `+5` too.
fn put_number(out: &mut Out, text: &[u8]) {
    let (minus, digits) = match text {
        [b'-', rest @ ..] => (true, rest),
        [b'+', rest @ ..] => (false, rest),
        _ => (false, text),
    };
    let zeros = digits.iter().take_while(|&&byte| byte == b'0').count();
    let digits = digits.get(zeros..).unwrap_or(&[]);
    out.put(if minus { b"-" } else { b"" });
    if !digits.first().is_some_and(u8::is_ascii_digit) {
        out.put(b"0");
    }
    let end = digits
        .iter()
        .position(|byte| matches!(byte, b'e' | b'E'))
        .unwrap_or(digits.len());
    let (mantissa, power) = digits.split_at(end);
    out.put(mantissa.strip_suffix(b".").unwrap_or(mantissa));
    out.put(power);
}

fn put_text(out: &mut Out, name: &[u8], text: &[u8]) {
    out.put(b",\"");
    out.put(name);
    out.put(b"\":\"");
    out.put(text);
    out.put(b"\"");
}

/// A command's text, lower-cased into `buffer`.
fn lower<'b>(text: &[u8], buffer: &'b mut [u8; 16]) -> &'b [u8] {
    let text = text.trim_ascii();
    let Some(into) = buffer.get_mut(..text.len()) else {
        return &[];
    };
    into.copy_from_slice(text);
    into.make_ascii_lowercase();
    into
}

/// What a tag is to hold: the filament, and the colors. Without them in the command, the slot's own.
fn tag_filament(call: &Call, out: &mut Out, slot: usize, with_name: i64, own: bool) -> Checked<()> {
    let mut format = [0; 16];
    let format = lower(call.param(b"FORMAT").unwrap_or(b"QIDI"), &mut format);
    if !matches!(format, b"qidi" | b"openspool") {
        return fail(out, &[b"FORMAT must be QIDI or OPENSPOOL."]);
    }
    let with_name = call
        .int_within(out, b"NAME", ((0., b"0"), (1., b"1")))?
        .unwrap_or(with_name);
    let given = |out: &mut Out, name: &[u8]| {
        if own {
            Ok(call.param(name).filter(|text| !text.is_empty()))
        } else {
            call.need(out, name).map(Some)
        }
    };
    let asked = given(out, b"FILAMENT")?;
    let id = asked
        .or_else(|| call.saved.get(numbered(&mut [0; 24], b"filament_slot", slot)).string())
        .unwrap_or(&[])
        .trim_ascii();
    let mut upper = [0; 5];
    let known = upper.get_mut(..id.len()).is_some_and(|into| {
        into.copy_from_slice(id);
        into.make_ascii_uppercase();
        true
    });
    let found = if known && is_filament_id(&upper) {
        call.by_id(&upper)
    } else {
        None
    };
    let Some((name, entry)) = found else {
        return fail(out, &[id, b" isn't in ", call.list, b"."]);
    };
    // The command's list, or the saved one, whose colors are strings.
    let asked = given(out, b"COLORS")?;
    let saved = call.saved.get(numbered(&mut [0; 24], b"color_slot", slot));
    let every = || {
        colors(asked.unwrap_or(&[]))
            .chain(
                saved
                    .items()
                    .filter(|_| asked.is_none())
                    .filter_map(Json::string)
                    .map(bare),
            )
            .filter(|color| !color.is_empty())
    };
    let count = every().count();
    if count == 0 || count > MAX_COLORS || !every().all(|color| color.len() == 6 && is_color(color)) {
        return fail(out, &[b"COLORS takes one to 16 RGB colors, such as FF0000,00FF00."]);
    }
    let kind = entry.get(b"type").string().unwrap_or(&[]);
    if format == b"openspool" && kind.trim_ascii().is_empty() {
        return fail(out, &[name, b" has no filament type for an OpenSpool tag."]);
    }
    put_text(out, b"filament", &upper);
    put_text(out, b"name", name);
    put_text(out, b"format", format);
    put_text(out, b"vendor", entry.get(b"filament_vendor").string().unwrap_or(&[]));
    put_text(out, b"type", kind);
    out.put(b",\"with_name\":");
    out.int(with_name);
    let mut nozzle = entry.get(b"nozzle_temperature").items().map(Json::int);
    out.put(b",\"nozzle\":");
    if let (Some(Some(low)), Some(Some(high))) = (nozzle.next(), nozzle.next()) {
        out.put(b"[\"");
        out.int(low);
        out.put(b"\",\"");
        out.int(high);
        out.put(b"\"]");
    } else {
        out.put(b"null");
    }
    out.put(b",\"colors\":[");
    for color in every() {
        let mut upper = [0; 6];
        if let Some(into) = upper.get_mut(..color.len()) {
            into.copy_from_slice(color);
        }
        upper.make_ascii_uppercase();
        out.put(b"\"");
        out.put(&upper);
        out.put(b"\",");
    }
    out.close(b"]");
    Ok(())
}

/// The checked values of a spool tag command, `{"values": {...}}`.
fn tag_command(call: &Call, out: &mut Out) -> Checked<()> {
    let name = call.name;
    let mut buffer = [0; 16];
    let action = match name {
        b"VO_BOX_RFID_TEST" => lower(call.param(b"ACTION").unwrap_or(b"SCAN"), &mut buffer),
        b"VO_BOX_RFID_WRITE" => b"write",
        _ => b"",
    };
    let is_test = name == b"VO_BOX_RFID_TEST";
    if is_test && !matches!(action, b"scan" | b"write") {
        return fail(out, &[b"ACTION must be SCAN or WRITE."]);
    }
    let slot = call.slot(out, (15., b"15"))?;
    let (default, least, most): (&'static [u8], Limit, Limit) = match (name, action) {
        (b"VO_BOX_RFID_REPORT", _) => (b"60", (1., b"1.0"), (300., b"300.0")),
        (b"VO_BOX_RFID_WRITE", _) => (b"60", (5., b"5.0"), (300., b"300.0")),
        (_, b"scan") => (b"15", (1., b"1.0"), (120., b"120.0")),
        _ => (b"30", (1., b"1.0"), (120., b"120.0")),
    };
    let seconds = call.float(out, b"SECONDS", default, (least, most))?;
    let turn = call.float(out, b"TURN", b"0", ((-MAX_TURN.0, b"-2000.0"), MAX_TURN))?;
    let step = call.float(out, b"STEP", b"10", ((2., b"2.0"), (50., b"50.0")))?;
    let ignore = call.int_within(out, b"IGNORE", ((0., b"0"), (1., b"1")))?.unwrap_or(0);
    // What follows may still fail, in place of what is written by then.
    let start = out.mark();
    out.put(b"{\"values\":{\"slot\":");
    out.int(slot);
    put_text(out, b"label", &label(slot));
    put_text(out, b"action", action);
    for (name, value) in [(b"seconds".as_slice(), seconds), (b"turn", turn), (b"step", step)] {
        out.put(b",\"");
        out.put(name);
        out.put(b"\":");
        put_number(out, value);
    }
    out.put(b",\"ignore\":");
    out.int(ignore);
    let mut only = [0; 16];
    put_text(out, b"only", lower(call.param(b"TAG").unwrap_or(&[]), &mut only));
    if action == b"write" || name == b"VO_BOX_RFID_BLANK_TAG" && ignore == 0 {
        let mut answer = [0; 8192];
        let mut held = Out::new(&mut answer);
        let checked = tag_filament(
            call,
            &mut held,
            slot as usize,
            i64::from(!is_test),
            name == b"VO_BOX_RFID_WRITE",
        );
        if checked.is_err() {
            out.back_to(start);
        }
        match held.len() {
            Some(_) => out.put(held.since(0)),
            None => out.fail(),
        }
        checked?;
    }
    out.put(b"}}");
    Ok(())
}

fn run(call: &Call, out: &mut Out) -> Option<()> {
    // Either way the answer is written.
    let (Ok(()) | Err(Stopped)) = match call.name {
        b"UPDATE_FILAMENT_INFORMATION" => update_filament(call, out),
        b"SET_ENABLE_RFID_READ" => set_enable(call, out, b"auto_read_rfid"),
        b"SET_ENABLE_INIT_READ_RFID" => set_enable(call, out, b"auto_init_detect"),
        b"SET_ENABLE_AUTO_RELOAD" => set_enable(call, out, b"auto_reload_detect"),
        b"SET_BOX_TEMP_CONTROL" => box_temperature(call, out),
        b"BOX_TEMP_SET" => heat_boxes(call, out),
        b"DISABLE_BOX_HEATER" => cool_boxes(call, out),
        b"EXTRUSION_AND_FLUSH" => flush(call, out),
        b"VO_BOX_RFID_REPORT"
        | b"VO_BOX_RFID_WRITE"
        | b"VO_BOX_RFID_BLANK_TAG"
        | b"VO_BOX_RFID_SCAN"
        | b"VO_BOX_RFID_TEST" => tag_command(call, out),
        _ => return None,
    };
    Some(())
}

/// Checks the command in `call`, a JSON object of its `name`, `line` and `params` with the `saved` values it may read
/// and what the filament `list` is called. `library` is the filament library's text, of QIDI's shape. Writes one of
/// these to `out` and returns its length: `{"run": [G-code]}`, for Box heat with the Boxes `heated`, `{"say": text}`, `{"fail": text}`, or
/// `{"values": {...}}`. Returns -1 for a command it doesn't have or a null pointer, or -2 when `room` is too small.
///
/// # Safety
/// `call` and `library` point to as many readable bytes as they say, and `out` to `room` writable ones, or are null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_command(
    call: *const u8,
    len: u32,
    library: *const u8,
    library_len: u32,
    out: *mut u8,
    room: u32,
) -> i32 {
    // SAFETY: as the caller says.
    let (call, library, out) = unsafe {
        (
            slice(call, len as usize),
            slice(library, library_len as usize),
            slice_mut(out, room as usize),
        )
    };
    let (Some(call), Some(out)) = (call.and_then(Json::new), out) else {
        return -1;
    };
    let text = |name: &[u8]| call.get(name).string().unwrap_or(&[]);
    let asked = Call {
        name: text(b"name"),
        line: text(b"line"),
        params: call.get(b"params"),
        saved: call.get(b"saved"),
        library: library.and_then(Json::new).unwrap_or(NULL),
        list: text(b"list"),
    };
    let mut out = Out::new(out);
    match run(&asked, &mut out) {
        Some(()) => out.len().and_then(|len| i32::try_from(len).ok()).unwrap_or(-2),
        None => -1,
    }
}

/// What a slot's read comes to once it ended as `end`, one of `slot.rs`'s numbers, with the 16 bytes of the `block` it took. Writes `{"say": text}` or `{"log": text}` to `out`, and for a
/// tag it took the variables to save too, and returns its length, or -1 for a null pointer or a small `room`. The
/// line of a tag in QIDI's newer layout is on the console, as with QIDI's module.
///
/// # Safety
/// `block` is null or points to 16 readable bytes, and `out` to `room` writable ones or is null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_slot_read(end: i32, block: *const u8, slot: i32, out: *mut u8, room: u32) -> i32 {
    // SAFETY: as the caller says.
    let (block, out) = unsafe { (slice(block, 16), slice_mut(out, room as usize)) };
    let Some(out) = out else {
        return -1;
    };
    let (mut out, slot) = (Out::new(out), i64::from(slot));
    let place = label(slot);
    match (end, block.and_then(|block| <&[u8; 16]>::try_from(block).ok())) {
        (ACCEPTED, Some(block)) => {
            let (id, colors, count) = layout::qidi_filament(block);
            let version = block[2] >> 4;
            let put_colors = |out: &mut Out, quote: &[u8]| {
                out.put(b"[");
                for (number, color) in colors.iter().take(count).enumerate() {
                    out.put(if number > 0 { b", " } else { b"" });
                    out.put(quote);
                    for byte in color.iter().flat_map(|byte| [byte >> 4, byte & 15]) {
                        out.put(&[b"0123456789ABCDEF"[usize::from(byte)]]);
                    }
                    out.put(quote);
                }
                out.put(b"]");
            };
            out.put(if version > 0 { b"{\"say\":\"" } else { b"{\"log\":\"" });
            out.put(b"rfid_respond:filament_id=");
            out.put(&id);
            out.put(b" version=");
            out.int(version.into());
            out.put(b" color_array=");
            put_colors(&mut out, b"'");
            out.put(b" slot=slot");
            out.int(slot);
            out.put(b"\",\"save\":{\"filament_slot");
            out.int(slot);
            out.put(b"\":\"");
            out.put(&id);
            out.put(b"\",\"color_slot");
            out.int(slot);
            out.put(b"\":");
            put_colors(&mut out, b"\"");
            out.put(b"}}");
        }
        (UNRECOGNIZED, _) => answer(&mut out, b"say", &[b"Unrecognized label read in ", &place]),
        _ => answer(&mut out, b"say", &[&place, b" did not recognize the filament"]),
    }
    out.len().and_then(|len| i32::try_from(len).ok()).unwrap_or(-1)
}

#[cfg(test)]
mod tests;
