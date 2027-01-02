//! What the bytes on a spool's tag say, for each layout Valve Oil reads or writes. The layouts are described in
//! `openspec/observations/qidi-box/material-metadata.md`.
//!
//! Creality's, Elegoo's, TigerTag's, and Bambu Lab's tags name their filament by numbers, which stay numbers here
//! (`Decoded::codes` and `code`). Their names are in Valve Oil's filament catalog, which Klippy has.

use core::cell::Cell;

use super::crypto::{aes128_decrypt, aes128_encrypt, hmac};
use super::json;
use super::text::{same, starts_with, Text};

/// The layout of a tag's data. Klippy knows them by these numbers (`LAYOUTS` in `box_rfid.py`).
#[repr(i32)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Layout {
    None = 0,
    Qidi,
    QidiName,
    QidiLegacy,
    Anycubic,
    Elegoo,
    Bambu,
    Creality,
    Tigertag,
    Opentag3d,
    Openspool,
    Snapmaker,
    Blank,
    Unknown,
    Locked,
    ReadFailed,
    Unsupported,
}

pub const MAX_COLORS: usize = 5;
pub type Color = [u8; 3];

/// What a vendor's tag says of its spool.
#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Decoded {
    pub brand: Text,
    pub material: Text,
    /// The filament's type, empty when the tag gives none.
    pub kind: Text,
    /// Another name to look for under the brand.
    pub alias: Text,
    /// A material code that is text, Creality's or Bambu Lab's.
    pub code: Text,
    /// Material codes that are numbers, by layout: Elegoo's material and subtype, or TigerTag's material, brand, and
    /// aspect.
    pub codes: [u32; 3],
    pub color_count: u32,
    pub colors: [Color; MAX_COLORS],
    /// Zero, so that tags that say the same are the same byte for byte.
    pub spare: u8,
}

impl Decoded {
    pub const EMPTY: Self = Self {
        brand: Text::EMPTY,
        material: Text::EMPTY,
        kind: Text::EMPTY,
        alias: Text::EMPTY,
        code: Text::EMPTY,
        codes: [0; 3],
        color_count: 0,
        colors: [[0; 3]; MAX_COLORS],
        spare: 0,
    };

    fn add_color(&mut self, color: Color) {
        if let Some(slot) = self.colors.get_mut(self.color_count as usize) {
            *slot = color;
            self.color_count += 1;
        }
    }
}

pub type Block = [u8; 16];

const BAMBU_SALT: [u8; 16] = [
    0x9a, 0x75, 0x9c, 0xf2, 0xc4, 0xf7, 0xca, 0xff, 0x22, 0x2c, 0xb9, 0x76, 0x9b, 0x41, 0xbc, 0x96,
];
const CREALITY_KEYGEN: Block = *b"q3bu^t1nqfZ(pf$1";
const CREALITY_DATA_KEY: Block = *b"H@CFkRnz@KAtBJp2";
const SNAPMAKER_SALT: &[u8] = b"Snapmaker_qwertyuiop[,.;]";
const SNAPMAKER_TYPES: [&str; 5] = ["PLA", "PETG", "ABS", "TPU", "PVA"];
const SNAPMAKER_SUBTYPES: [&str; 8] = ["Basic", "Matte", "SnapSpeed", "Silk", "Support", "HF", "95A", "95A HF"];
/// TigerTag's and TigerTag+'s format IDs, and the type that is filament.
const TIGERTAG_IDS: [u32; 2] = [0x5bf5_9264, 0xbc0f_cb97];
const TIGERTAG_FILAMENT: u8 = 0x8e;
const ANYCUBIC_HEADER: [u8; 4] = [0x7b, 0x00, 0x65, 0x00];
const ELEGOO_HEADER: [u8; 4] = [0x36, 0xee, 0xee, 0xee];
const OPENTAG3D_MIME: &[u8] = b"application/opentag3d";
const OPENSPOOL_MIME: &[u8] = b"application/json";
/// The record type of a MIME type.
const TNF_MIME: u8 = 2;

pub type Key = [u8; 6];

fn key_of(digest: &[u8; 32], at: usize) -> Key {
    core::array::from_fn(|i| digest.get(at + i).copied().unwrap_or(0))
}

/// Bambu Lab's key A for a sector: HKDF-SHA256 (RFC 5869) of the last cascade level's four UID bytes.
pub fn bambu_key(uid: [u8; 4], sector: usize) -> Key {
    let secret = hmac(&BAMBU_SALT, [&uid, &[], &[]]);
    let mut out = [0; 96];
    let mut before = [0; 32];
    for (i, into) in out.as_chunks_mut::<32>().0.iter_mut().enumerate() {
        let chained: &[u8] = if i == 0 { &[] } else { &before };
        *into = hmac(&secret, [chained, b"RFID-A\0", &[i as u8 + 1]]);
        before = *into;
    }
    core::array::from_fn(|i| out.get(6 * sector + i).copied().unwrap_or(0))
}

/// Snapmaker U1's key A for a sector: HKDF-SHA256 of the first four UID bytes, expanded under the sector's name.
pub fn snapmaker_key(uid: [u8; 4], sector: usize) -> Key {
    let secret = hmac(SNAPMAKER_SALT, [&uid, &[], &[]]);
    let (tens, ones) = (sector as u8 / 10, sector as u8 % 10);
    let digits = [b'0' + tens, b'0' + ones];
    let digits = if tens == 0 { &digits[1..] } else { &digits[..] };
    key_of(&hmac(&secret, [b"key_a_", digits, &[1]]), 0)
}

/// Creality's key for sector 1: the UID, repeated, encrypted.
pub fn creality_key(uid: &[u8]) -> Key {
    let mut repeated = uid.iter().copied().cycle();
    let block = core::array::from_fn(|_| repeated.next().unwrap_or(0));
    let key = aes128_encrypt(&CREALITY_KEYGEN, &block);
    core::array::from_fn(|i| key[i])
}

/// A Creality tag's record, blocks 4 to 6 as stored: a five-digit material code and an RGB color in ASCII.
pub fn creality(area: &[u8; 48]) -> Option<Decoded> {
    let mut record = [0; 48];
    for (into, stored) in record.as_chunks_mut::<16>().0.iter_mut().zip(area.as_chunks::<16>().0) {
        *into = aes128_decrypt(&CREALITY_DATA_KEY, stored);
    }
    let (code, color) = (&record[12..17], &record[18..24]);
    if !record.is_ascii() || !code.iter().all(u8::is_ascii_digit) {
        return None;
    }
    let mut decoded = Decoded {
        code: Text::ascii(code),
        ..Decoded::EMPTY
    };
    decoded.add_color(hex_color(core::str::from_utf8(color).ok()?)?);
    Some(decoded)
}

/// RRGGBB, in either case.
fn hex_color(text: &str) -> Option<Color> {
    let digits = text.as_bytes();
    if digits.len() != 6 {
        return None;
    }
    let digit = |i: usize| char::from(digits[i]).to_digit(16).map(|value| value as u8);
    let byte = |i: usize| Some(digit(i)? << 4 | digit(i + 1)?);
    Some([byte(0)?, byte(2)?, byte(4)?])
}

/// The blocks a Bambu Lab tag is read from: its material IDs, type, detailed type, color, and extra colors.
pub const BAMBU_BLOCKS: [u8; 5] = [1, 2, 4, 5, 16];

/// A Bambu Lab tag's `BAMBU_BLOCKS`. `code` is its filament ID, and the material its detailed type.
pub fn bambu(blocks: &[Block]) -> Option<Decoded> {
    let &[ids, kind, detailed, color, extra] = blocks else {
        return None;
    };
    // Every Bambu Lab tag names its filament's type here.
    if !is_text(&kind) {
        return None;
    }
    let (kind, detailed) = (Text::ascii(&kind), Text::ascii(&detailed));
    let mut decoded = Decoded {
        brand: Text::of(&["Bambu"]),
        material: if detailed.is_empty() { kind } else { detailed },
        kind,
        code: Text::ascii(&ids[8..]),
        ..Decoded::EMPTY
    };
    decoded.add_color([color[0], color[1], color[2]]);
    if extra[..2] == [2, 0] && u16::from_le_bytes([extra[2], extra[3]]) >= 2 {
        decoded.add_color([extra[7], extra[6], extra[5]]);
    }
    Some(decoded)
}

/// The blocks a Snapmaker tag is read from: its vendor, its type and subtype, and its colors.
pub const SNAPMAKER_BLOCKS: [u8; 3] = [1, 4, 5];

/// A Snapmaker tag's `SNAPMAKER_BLOCKS`.
pub fn snapmaker(blocks: &[Block]) -> Option<Decoded> {
    let &[vendor, filament, colors] = blocks else {
        return None;
    };
    let named = |names: &'static [&'static str], at: usize| {
        let number = usize::from(u16::from_le_bytes([filament[at], filament[at + 1]]));
        names.get(number.checked_sub(1)?).copied()
    };
    let kind = named(&SNAPMAKER_TYPES, 2)?;
    let subtype = named(&SNAPMAKER_SUBTYPES, 4);
    let vendor = Text::ascii(&vendor);
    let mut decoded = Decoded {
        brand: if vendor.is_empty() {
            Text::of(&["Snapmaker"])
        } else {
            vendor
        },
        material: match subtype {
            Some(subtype) => Text::of(&[kind, " ", subtype]),
            None => Text::of(&[kind]),
        },
        kind: Text::of(&[kind]),
        ..Decoded::EMPTY
    };
    let count = usize::from(filament[8]).clamp(1, MAX_COLORS);
    for &color in colors.as_chunks::<3>().0.iter().take(count) {
        decoded.add_color(color);
    }
    Some(decoded)
}

/// An NFC Type 2 tag's data from page 4 on, in the first vendor layout it fits.
pub fn type2(memory: &[u8]) -> Option<(Layout, Decoded)> {
    anycubic(memory)
        .map(|decoded| (Layout::Anycubic, decoded))
        .or_else(|| elegoo(memory).map(|decoded| (Layout::Elegoo, decoded)))
        .or_else(|| tigertag(memory).map(|decoded| (Layout::Tigertag, decoded)))
        .or_else(|| opentag3d(memory).map(|decoded| (Layout::Opentag3d, decoded)))
        .or_else(|| openspool(memory).map(|decoded| (Layout::Openspool, decoded)))
}

fn anycubic(memory: &[u8]) -> Option<Decoded> {
    memory.strip_prefix(&ANYCUBIC_HEADER)?;
    let &[_, blue, green, red] = memory.get(64..68)?.first_chunk()?;
    let mut decoded = Decoded {
        brand: Text::of(&["Anycubic"]),
        material: Text::ascii(memory.get(44..64)?),
        ..Decoded::EMPTY
    };
    decoded.add_color([red, green, blue]);
    Some(decoded)
}

fn elegoo(memory: &[u8]) -> Option<Decoded> {
    let record: &[u8; 20] = memory.get(48..)?.first_chunk()?;
    record.strip_prefix(&ELEGOO_HEADER)?;
    let mut decoded = Decoded {
        brand: Text::of(&["Elegoo"]),
        codes: [
            u32::from_be_bytes([record[8], record[9], record[10], record[11]]),
            u32::from(u16::from_be_bytes([record[12], record[13]])),
            0,
        ],
        ..Decoded::EMPTY
    };
    decoded.add_color([record[16], record[17], record[18]]);
    Some(decoded)
}

fn tigertag(memory: &[u8]) -> Option<Decoded> {
    let record: &[u8; 44] = memory.first_chunk()?;
    let id = u32::from_be_bytes([record[0], record[1], record[2], record[3]]);
    if !TIGERTAG_IDS.contains(&id) || record[12] != TIGERTAG_FILAMENT {
        return None;
    }
    let number = |at: usize| u32::from(u16::from_be_bytes([record[at], record[at + 1]]));
    let mut decoded = Decoded {
        codes: [number(8), number(14), u32::from(record[10])],
        ..Decoded::EMPTY
    };
    decoded.add_color([record[16], record[17], record[18]]);
    for at in [36, 40] {
        let color = [record[at], record[at + 1], record[at + 2]];
        if color != [0; 3] {
            decoded.add_color(color);
        }
    }
    Some(decoded)
}

/// Where the first NDEF message in a tag's data starts, and where it ends, which may be past the data read.
pub fn ndef_message(memory: &[u8]) -> Option<(usize, usize)> {
    let mut at = 0;
    loop {
        let (&kind, &short) = (memory.get(at)?, memory.get(at + 1)?);
        match kind {
            0x00 => at += 1,
            0xfe => return None,
            _ => {
                let mut length = usize::from(short);
                at += 2;
                if length == 0xff {
                    length = memory
                        .get(at..at + 2)
                        .unwrap_or(memory.get(at..).unwrap_or(&[]))
                        .iter()
                        .fold(0, |sum, &byte| sum << 8 | usize::from(byte));
                    at += 2;
                }
                if kind == 0x03 {
                    return Some((at, at + length));
                }
                at += length;
            }
        }
    }
}

struct Record<'a> {
    format: u8,
    kind: &'a [u8],
    payload: &'a [u8],
    last: bool,
}

/// Takes the next record off an NDEF message. A field cut short is as much of it as there is.
fn next_record<'a>(message: &mut &'a [u8]) -> Option<Record<'a>> {
    fn take<'a>(message: &mut &'a [u8], count: usize) -> &'a [u8] {
        let (taken, rest) = message.split_at(count.min(message.len()));
        *message = rest;
        taken
    }
    let (&[header, kind_length], mut rest) = message.split_first_chunk()?;
    if rest.is_empty() {
        return None;
    }
    let short = header & 0x10 != 0;
    let length = take(&mut rest, if short { 1 } else { 4 })
        .iter()
        .fold(0usize, |sum, &byte| sum << 8 | usize::from(byte));
    let id_length = if header & 0x08 == 0 {
        0
    } else {
        usize::from(take(&mut rest, 1).first().copied()?)
    };
    let kind = take(&mut rest, usize::from(kind_length));
    take(&mut rest, id_length);
    let payload = take(&mut rest, length);
    *message = rest;
    Some(Record {
        format: header & 0x07,
        kind,
        payload,
        last: header & 0x40 != 0,
    })
}

/// The payload of the first record of a MIME type in a tag's first NDEF message.
fn mime_payload<'a>(memory: &'a [u8], mime: &[u8]) -> Option<&'a [u8]> {
    let (start, end) = ndef_message(memory)?;
    let mut message = memory.get(start..end.min(memory.len()))?;
    loop {
        let record = next_record(&mut message)?;
        if record.format == TNF_MIME && record.kind == mime {
            return Some(record.payload);
        }
        if record.last {
            return None;
        }
    }
}

/// Where a tag's first NDEF message ends when its first record is JSON, as OpenSpool's is. No other tag is read on.
pub fn json_end(memory: &[u8]) -> Option<usize> {
    let (start, end) = ndef_message(memory)?;
    let mut message = memory.get(start..end.min(memory.len()))?;
    let record = next_record(&mut message)?;
    (record.format == TNF_MIME && record.kind == OPENSPOOL_MIME).then_some(end)
}

fn opentag3d(memory: &[u8]) -> Option<Decoded> {
    let payload = mime_payload(memory, OPENTAG3D_MIME)?;
    if payload.len() < 0x40 {
        return None;
    }
    let mut record = [0; 0x4c];
    for (into, &byte) in record.iter_mut().zip(payload) {
        *into = byte;
    }
    let kind = Text::utf8(&record[0x02..0x07]);
    let modifier = Text::utf8(&record[0x07..0x0c]);
    let brand = Text::utf8(&record[0x0c..0x1c]);
    if kind.is_empty() || brand.is_empty() {
        return None;
    }
    let mut decoded = Decoded {
        brand,
        material: if modifier.is_empty() {
            kind
        } else {
            Text::of(&[kind.as_str(), " ", modifier.as_str()])
        },
        kind,
        ..Decoded::EMPTY
    };
    for (i, &[red, green, blue, alpha]) in record[0x3c..].as_chunks::<4>().0.iter().enumerate() {
        if i == 0 || alpha != 0 {
            decoded.add_color([red, green, blue]);
        }
    }
    Some(decoded)
}

/// An OpenSpool color, with or without a leading # and an alpha.
fn openspool_color(value: json::Value) -> Option<Color> {
    let text = value?.trimmed();
    let digits = text.as_str().trim_start_matches('#');
    hex_color(if digits.len() == 8 { digits.get(..6)? } else { digits })
}

pub fn openspool(memory: &[u8]) -> Option<Decoded> {
    let payload = mime_payload(memory, OPENSPOOL_MIME)?;
    let (mut protocol, mut kind, mut subtype, mut brand) = (None, None, None, None);
    let mut color = None;
    const MORE: ([Color; 3], usize) = ([[0; 3]; 3], 0);
    let extra = Cell::new(MORE);
    json::object(
        payload,
        &mut |name, value| match name {
            "protocol" => protocol = value,
            "type" => kind = value,
            "subtype" => subtype = value,
            "brand" => brand = value,
            "color_hex" => color = value,
            "additional_color_hexes" => extra.set(MORE),
            _ => (),
        },
        &mut |name, value| {
            if name == "additional_color_hexes" {
                let (mut colors, count) = extra.get();
                if let (Some(into), Some(color)) = (colors.get_mut(count), openspool_color(value)) {
                    *into = color;
                    extra.set((colors, count + 1));
                }
            }
        },
    )?;
    let text = |value: json::Value| value.map_or(Text::EMPTY, |text| text.trimmed());
    let (kind, subtype, brand) = (text(kind), text(subtype), text(brand));
    if !same(text(protocol).as_str(), "openspool") || kind.is_empty() {
        return None;
    }
    // "Rapid PLA+" and "PLA+" name the type already, and "Basic" and "Silk" don't.
    let named = starts_with(subtype.as_str(), kind.as_str())
        || subtype
            .as_str()
            .split_whitespace()
            .any(|word| same(word, kind.as_str()));
    let mut decoded = Decoded {
        brand: if brand.is_empty() {
            Text::of(&["Generic"])
        } else {
            brand
        },
        material: if named {
            subtype
        } else if subtype.is_empty() {
            kind
        } else {
            Text::of(&[kind.as_str(), " ", subtype.as_str()])
        },
        kind,
        alias: subtype,
        ..Decoded::EMPTY
    };
    decoded.add_color(openspool_color(color)?);
    let (colors, count) = extra.get();
    for &color in colors.iter().take(count) {
        decoded.add_color(color);
    }
    Some(decoded)
}

/// Whether a block is printable ASCII padded with zeros, as Bambu Lab's text fields are. A QIDI block is binary.
pub fn is_text(block: &Block) -> bool {
    let len = block.iter().position(|&byte| byte == 0).unwrap_or(block.len());
    let (text, padding) = block.split_at(len);
    len >= 2 && text.iter().all(|byte| (0x20..0x7f).contains(byte)) && padding.iter().all(|&byte| byte == 0)
}

pub const MAX_BLOCK_COLORS: usize = 4;

/// Whether a block is QIDI's, in its original layout (byte 2's high half 0) or the newer one. Each rule is what QIDI's
/// module goes by.
pub fn is_qidi(block: &Block) -> bool {
    if block[2] >> 4 == 0 {
        return (1..=50).contains(&block[0]) && block[1] != 0;
    }
    block[0].is_ascii_uppercase()
        && block[1] <= 99
        && usize::from(block[2] & 0x0f) <= MAX_BLOCK_COLORS
        && block[15] <= 127
}

/// Whether a block has QIDI's original layout as spools carry it: a material, a color, the maker (0 or 1), and padding
/// of zeros or, from third-party apps, 0xff.
pub fn is_qidi_original(block: &Block) -> bool {
    (1..=50).contains(&block[0])
        && (1..=24).contains(&block[1])
        && block[2] <= 1
        && block[3..].iter().all(|&byte| byte == 0 || byte == 0xff)
}

/// The filament IDs QIDI's original material numbers stand for, from 1 to 50. An unused number is QIDI PLA Basic, as
/// QIDI's module reads it.
const ORIGINAL_FILAMENTS: [&[u8; 5]; 50] = [
    b"QFA02", b"QFA01", b"QFA04", b"QFA05", b"QFA50", b"QFA16", b"QFA00", b"QFA03", b"QFA00", b"QFA00", b"QFB54",
    b"QFB50", b"QFB55", b"QFB53", b"QFU02", b"QFA00", b"QFA00", b"QFB01", b"QFB02", b"QFB51", b"QFA00", b"QFA00",
    b"QFA00", b"QFN20", b"QFN05", b"QFN21", b"QFN12", b"QFA00", b"QFA00", b"QFN04", b"QFN14", b"QFS03", b"QFS01",
    b"QFC02", b"QFA00", b"QFU03", b"QFT01", b"QFT02", b"QFG00", b"QFG03", b"QFG02", b"QFG50", b"QFG51", b"QFP01",
    b"QFG04", b"QFP02", b"QFA00", b"QFA00", b"QFU00", b"QFU01",
];
/// The colors QIDI's original color numbers stand for, from 1 to 24. Any other is the first.
const ORIGINAL_COLORS: [u32; 24] = [
    0xfafafa, 0x060606, 0xd9e3ed, 0x5cf30f, 0x63e492, 0x2850ff, 0xfe98fe, 0xdfd628, 0x228332, 0x99deff, 0x1714b0,
    0xcec0fe, 0xcade4b, 0x1353ab, 0x5ea9fd, 0xa878ff, 0xfe717a, 0xff362d, 0xe2dfcd, 0x898f9b, 0x6e3812, 0xcac59f,
    0xf28636, 0xb87f2b,
];

/// The filament ID and colors a QIDI block gives, in either layout.
pub fn qidi_filament(block: &Block) -> ([u8; 5], [Color; MAX_BLOCK_COLORS], usize) {
    let mut colors = [[0; 3]; MAX_BLOCK_COLORS];
    if block[2] >> 4 == 0 {
        let at = |number: u8| usize::from(number).wrapping_sub(1);
        let id = ORIGINAL_FILAMENTS.get(at(block[0])).copied().unwrap_or(b"QFA00");
        let color = ORIGINAL_COLORS.get(at(block[1])).unwrap_or(&ORIGINAL_COLORS[0]);
        let [_, red, green, blue] = color.to_be_bytes();
        colors[0] = [red, green, blue];
        return (*id, colors, 1);
    }
    let count = usize::from(block[2] & 0x0f).min(MAX_BLOCK_COLORS);
    for (into, &color) in colors.iter_mut().zip(block[3..].as_chunks::<3>().0).take(count) {
        *into = color;
    }
    let number = block[1] % 100;
    (
        [b'Q', b'F', block[0], b'0' + number / 10, b'0' + number % 10],
        colors,
        count,
    )
}

/// The filament name Valve Oil writes after a QIDI block: this, the name's length, and the name, padded with zeros.
const NAME_MAGIC: [u8; 3] = *b"VO\x01";
pub const NAME_LENGTH: usize = 28;
pub type NameField = [u8; 32];

pub fn name(field: &NameField) -> Option<&str> {
    let length = usize::from(field[3]);
    if field[..3] != NAME_MAGIC || !(1..=NAME_LENGTH).contains(&length) {
        return None;
    }
    let (name, padding) = field[4..].split_at(length);
    if padding.iter().any(|&byte| byte != 0) {
        return None;
    }
    core::str::from_utf8(name).ok()
}

/// Whether a Type 2 tag's data is zeros or only empty NDEF fields, as a new tag's is. What follows the terminator after
/// an empty message is left over, since an OpenSpool write empties the message first and writes it last.
pub fn is_blank(memory: &[u8]) -> bool {
    let (mut at, mut emptied) = (0, false);
    while let Some(&kind) = memory.get(at) {
        match kind {
            0x00 => at += 1,
            0xfe => {
                return emptied
                    || memory
                        .get(at + 1..)
                        .is_none_or(|rest| rest.iter().all(|&byte| byte == 0))
            }
            0x01..=0x03 => {
                let length = memory.get(at + 1).copied().unwrap_or(0xff);
                if length == 0xff || kind == 0x03 && length != 0 {
                    return false;
                }
                emptied |= kind == 0x03;
                at += 2 + usize::from(length);
            }
            _ => return false,
        }
    }
    true
}

/// The name field for a name, or None for one that is empty or too long.
pub fn name_field(name: &str) -> Option<NameField> {
    let mut field = [0; 32];
    if !(1..=NAME_LENGTH).contains(&name.len()) {
        return None;
    }
    field[..3].copy_from_slice(&NAME_MAGIC);
    field[3] = name.len() as u8;
    field[4..4 + name.len()].copy_from_slice(name.as_bytes());
    Some(field)
}

/// A QIDI block for a filament ID, QF, a letter, and two digits, with its first four colors.
pub fn qidi_block(id: &[u8], colors: &[Color]) -> Option<Block> {
    let &[b'Q', b'F', letter @ b'A'..=b'Z', tens @ b'0'..=b'9', ones @ b'0'..=b'9'] = id else {
        return None;
    };
    let mut block = [0; 16];
    let count = colors.len().min(MAX_BLOCK_COLORS);
    (block[0], block[1], block[2]) = (letter, 10 * (tens - b'0') + ones - b'0', 0x10 | count as u8);
    for (into, color) in block[3..].as_chunks_mut::<3>().0.iter_mut().zip(colors).take(count) {
        *into = *color;
    }
    Some(block)
}

/// Writes one part of a message after another into memory with room for it, and counts them all.
struct Writer<'a> {
    into: &'a mut [u8],
    len: usize,
}

impl Writer<'_> {
    fn bytes(&mut self, bytes: &[u8]) {
        for &byte in bytes {
            if let Some(into) = self.into.get_mut(self.len) {
                *into = byte;
            }
            self.len += 1;
        }
    }

    /// A JSON string.
    fn string(&mut self, text: &str) {
        self.bytes(b"\"");
        for character in text.chars() {
            match character {
                '"' => self.bytes(b"\\\""),
                '\\' => self.bytes(b"\\\\"),
                '\n' => self.bytes(b"\\n"),
                '\r' => self.bytes(b"\\r"),
                '\t' => self.bytes(b"\\t"),
                '\u{8}' => self.bytes(b"\\b"),
                '\u{c}' => self.bytes(b"\\f"),
                '\0'..' ' => {
                    let hex = |digit: u32| char::from_digit(digit, 16).map_or(b'0', |digit| digit as u8);
                    let code = u32::from(character);
                    self.bytes(&[b'\\', b'u', b'0', b'0', hex(code >> 4), hex(code & 15)]);
                }
                _ => self.bytes(character.encode_utf8(&mut [0; 4]).as_bytes()),
            }
        }
        self.bytes(b"\"");
    }

    fn field(&mut self, name: &str, text: &str) {
        self.bytes(b",");
        self.string(name);
        self.bytes(b":");
        self.string(text);
    }

    fn color(&mut self, color: Color) {
        self.bytes(b"\"");
        for byte in color {
            for digit in [byte >> 4, byte & 15] {
                self.bytes(&[b"0123456789ABCDEF"[usize::from(digit & 15)]]);
            }
        }
        self.bytes(b"\"");
    }
}

/// A filament of the library's for an OpenSpool record.
pub struct Spool<'a> {
    pub name: &'a str,
    pub vendor: &'a str,
    pub kind: &'a str,
    /// The nozzle's range, as text, both empty for none.
    pub low: &'a str,
    pub high: &'a str,
}

/// What follows `start` and a space in `text`, whatever the case.
fn after<'a>(text: &'a str, start: &str) -> Option<&'a str> {
    let mut rest = text.chars();
    let begins = start.chars().all(|character| {
        rest.next()
            .is_some_and(|other| character.to_lowercase().eq(other.to_lowercase()))
    });
    (begins && rest.next() == Some(' ')).then(|| rest.as_str().trim())
}

impl<'a> Spool<'a> {
    fn vendor(&self) -> &'a str {
        match self.vendor.trim() {
            "" => "Generic",
            vendor => vendor,
        }
    }

    /// The rest of the name after the vendor and the type.
    fn subtype(&self) -> &'a str {
        let rest = after(self.name, self.vendor()).unwrap_or(self.name);
        let kind = self.kind.trim();
        if same(rest, kind) {
            return "";
        }
        after(rest, kind).unwrap_or(rest)
    }
}

/// Writes the NDEF message from page 4 on, in whole pages, that holds an OpenSpool record of a filament. `openspool`
/// reads it back to the filament's name when that is the vendor, the type, and the rest. The message's length, which is
/// more than `out`'s when that is too small.
pub fn openspool_message(spool: &Spool<'_>, colors: &[Color], out: &mut [u8]) -> usize {
    let record = |writer: &mut Writer<'_>| {
        writer.bytes(b"{\"protocol\":\"openspool\",\"version\":\"1.0\"");
        writer.field("type", spool.kind.trim());
        writer.bytes(b",\"color_hex\":");
        writer.color(colors.first().copied().unwrap_or([0xff; 3]));
        writer.field("brand", spool.vendor());
        if !spool.low.is_empty() {
            writer.field("min_temp", spool.low);
            writer.field("max_temp", spool.high);
        }
        let subtype = spool.subtype();
        if !subtype.is_empty() {
            writer.field("subtype", subtype);
        }
        for (i, &color) in colors.iter().skip(1).take(3).enumerate() {
            writer.bytes(if i == 0 { b",\"additional_color_hexes\":[" } else { b"," });
            writer.color(color);
        }
        writer.bytes(if colors.len() > 1 { b"]}" } else { b"}" });
    };
    let mut counted = Writer { into: &mut [], len: 0 };
    record(&mut counted);
    let payload = counted.len;
    let short = payload < 256;
    let length = 2 + if short { 1 } else { 4 } + OPENSPOOL_MIME.len() + payload;
    let mut writer = Writer { into: out, len: 0 };
    match u8::try_from(length) {
        Ok(length) if length != 0xff => writer.bytes(&[0x03, length]),
        _ => {
            let [.., high, low] = length.to_be_bytes();
            writer.bytes(&[0x03, 0xff, high, low]);
        }
    }
    let [.., a, b, c, d] = payload.to_be_bytes();
    let mime = OPENSPOOL_MIME.len() as u8;
    if short {
        writer.bytes(&[0xd2, mime, d]);
    } else {
        writer.bytes(&[0xc2, mime, a, b, c, d]);
    }
    writer.bytes(OPENSPOOL_MIME);
    record(&mut writer);
    writer.bytes(&[0xfe]);
    while !writer.len.is_multiple_of(4) {
        writer.bytes(&[0]);
    }
    writer.len
}
