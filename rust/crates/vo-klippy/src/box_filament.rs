//! Which of the filament library's entries a maker's spool tag is for.
//!
//! The brand's filament of the tag's name comes first, then the brand's plain filament of that type, then Generic's. An
//! entry whose nozzle maximum is over what the printer's nozzle may heat to is never one of them, since a Box load and
//! a print's flush heat to it with no limit of their own.

use crate::box_command::{decimal, is_filament_id, units};
use crate::box_status::json::{Json, Out, NULL};
use crate::box_status::{slice, slice_mut};
use crate::tag::layout::{Decoded, Layout};
use crate::tag::text::{same, Text};

/// A JSON string's characters.
fn characters(text: &[u8]) -> impl Iterator<Item = char> + '_ {
    char::decode_utf16(units(text)).map(|unit| unit.unwrap_or(char::REPLACEMENT_CHARACTER))
}

fn text_of(value: Json) -> Option<Text> {
    let mut text = Text::EMPTY;
    characters(value.string()?).for_each(|character| text.push(character));
    Some(text)
}

/// A number as `decimal` reads it, or a string of one.
fn number(value: Json) -> Option<f64> {
    decimal(value.string().unwrap_or(value.text()).trim_ascii())
}

/// What the tag calls its spool, with the makers' numbers looked up.
struct Spool {
    brand: Text,
    material: Text,
    kind: Text,
}

/// The catalog's name for a number of a table, such as Elegoo's materials, in `digits` hexadecimal ones.
fn by_hex<'a>(table: Json<'a>, number: u32, digits: usize) -> Json<'a> {
    let mut name = [0; 8];
    for (at, digit) in name.iter_mut().enumerate() {
        *digit = b"0123456789abcdef"[(number >> (28 - 4 * at)) as usize & 15];
    }
    table.get(name.get(8 - digits..).unwrap_or(&[]))
}

fn by_number<'a>(table: Json<'a>, number: u32) -> Json<'a> {
    let mut name = [0; 12];
    let mut out = Out::new(&mut name);
    out.int(number.into());
    let len = out.len().unwrap_or(0);
    table.get(name.get(..len).unwrap_or(&[]))
}

/// What the tag says, or None when it holds no maker's data, or a number nobody knows.
fn spool(decoded: &Decoded, layout: i32, catalog: Json) -> Option<Spool> {
    let is = |other: Layout| layout == other as i32;
    if !(Layout::Anycubic as i32..=Layout::Snapmaker as i32).contains(&layout) || decoded.color_count == 0 {
        return None;
    }
    let mut spool = Spool {
        brand: decoded.brand,
        material: decoded.material,
        kind: decoded.kind,
    };
    if is(Layout::Creality) {
        let known = catalog.get(b"creality_materials").get(decoded.code.as_str().as_bytes());
        let mut names = known.items().map(text_of);
        spool.brand = names.next().flatten().unwrap_or(Text::of(&["Creality"]));
        spool.material = names.next().flatten().unwrap_or(decoded.code);
        spool.kind = names.next().flatten().unwrap_or(Text::EMPTY);
    } else if is(Layout::Bambu) {
        if let Some(name) = text_of(catalog.get(b"bambu_ids").get(decoded.code.as_str().as_bytes())) {
            spool.material = Text::of(&[name.as_str().get("Bambu ".len()..).unwrap_or("")]);
        }
    } else if is(Layout::Elegoo) {
        let name = text_of(by_hex(catalog.get(b"elegoo_materials"), decoded.codes[0], 8))?;
        spool.material = text_of(by_hex(catalog.get(b"elegoo_subtypes"), decoded.codes[1], 4))
            .filter(|found| !found.is_empty())
            .unwrap_or(name);
    } else if is(Layout::Tigertag) {
        let mut names = by_number(catalog.get(b"tigertag_materials"), decoded.codes[0])
            .items()
            .map(text_of);
        let name = names.next().flatten()?;
        spool.kind = names.next().flatten().unwrap_or(Text::EMPTY);
        spool.brand = text_of(by_number(catalog.get(b"tigertag_brands"), decoded.codes[1]))?;
        let aspect =
            text_of(by_number(catalog.get(b"tigertag_aspects"), decoded.codes[2])).filter(|found| !found.is_empty());
        spool.material = match aspect {
            Some(aspect) => Text::of(&[name.as_str(), " ", aspect.as_str()]),
            None => name,
        };
    }
    Some(spool)
}

/// The entries a tag may name, as (name, entry, ID). Their IDs are ones a tag has room for, and the nozzle reaches their
/// maximum, `limit`. One whose maximum can't be read is taken as one it reaches.
fn usable<'a>(library: Json<'a>, limit: f64) -> impl Iterator<Item = (&'a [u8], Json<'a>, &'a [u8])> {
    library.members().filter_map(move |(name, entry)| {
        let id = entry.get(b"filament_id").string().filter(|id| is_filament_id(id))?;
        let most = entry.get(b"nozzle_temperature").items().nth(1).and_then(number);
        // As QIDI's flows cut it to a whole number.
        let fits = most.is_none_or(|most| (most as i64) as f64 <= limit);
        fits.then_some((name, entry, id))
    })
}

/// `brand`'s filament `material`, by name whatever its case, then under its `alias`, then the brand's of the type `kind`,
/// or of the material's first word, then Generic's, and then any Generic or QIDI one of that type.
fn find<'a>(
    library: Json<'a>,
    limit: f64,
    brand: &str,
    material: &str,
    kind: &str,
    alias: &str,
) -> Option<(&'a [u8], &'a [u8])> {
    let base = if kind.is_empty() {
        material.split_whitespace().next().unwrap_or("")
    } else {
        kind
    };
    let named = |brand: &str, name: &str| {
        let wanted = || {
            let full = brand.chars().chain([' ']).chain(name.chars());
            full.flat_map(char::to_lowercase)
        };
        usable(library, limit)
            .filter(|(found, ..)| characters(found).flat_map(char::to_lowercase).eq(wanted()))
            .map(|(found, _, id)| (found, id))
            .last()
    };
    let aliased = || (!alias.is_empty()).then(|| named(brand, alias)).flatten();
    let of_type = |vendor: &str| {
        usable(library, limit)
            .filter(|(_, entry, _)| {
                entry
                    .get(b"filament_vendor")
                    .string()
                    .is_some_and(|found| characters(found).eq(vendor.chars()))
                    && text_of(entry.get(b"type")).is_some_and(|found| same(found.as_str(), base))
            })
            .min_by(|(a, ..), (b, ..)| characters(a).cmp(characters(b)))
            .map(|(found, _, id)| (found, id))
    };
    named(brand, material)
        .or_else(aliased)
        .or_else(|| named(brand, base))
        .or_else(|| named("Generic", base))
        .or_else(|| of_type("Generic"))
        .or_else(|| of_type("QIDI"))
}

/// Text as JSON has it, or null for none.
fn put_text(out: &mut Out, text: &str) {
    if text.is_empty() {
        out.put(b"null");
        return;
    }
    out.put(b"\"");
    let mut bytes = [0; 4];
    for character in text.chars() {
        match character {
            '"' | '\\' => out.put(b"\\"),
            '\0'..'\u{20}' => {
                out.put(b" ");
                continue;
            }
            _ => {}
        }
        out.put(character.encode_utf8(&mut bytes).as_bytes());
    }
    out.put(b"\"");
}

/// What a tag's `decoded` data of a `layout` is called, and the `library`'s filament it is for. `catalog` has the names of
/// the makers' numbers, and `limit` is the nozzle's maximum. Writes `{"brand", "material", "kind", "name", "id"}` to
/// `out`, with null for what there is none of, and returns its length. Returns 0 for a tag without a maker's data, or
/// with a number nobody knows, and -1 for a null pointer or a small `room`.
///
/// # Safety
/// `decoded` points to a readable one, `library` and `catalog` to as many readable bytes as they say, and `out` to `room`
/// writable ones, or are null.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn vo_box_tag_filament(
    decoded: *const Decoded,
    layout: i32,
    library: *const u8,
    library_len: u32,
    catalog: *const u8,
    catalog_len: u32,
    limit: f64,
    out: *mut u8,
    room: u32,
) -> i32 {
    // SAFETY: as the caller says.
    let (decoded, library, catalog, out) = unsafe {
        (
            decoded.as_ref(),
            slice(library, library_len as usize),
            slice(catalog, catalog_len as usize),
            slice_mut(out, room as usize),
        )
    };
    let (Some(decoded), Some(out)) = (decoded, out) else {
        return -1;
    };
    let library = library.and_then(Json::new).unwrap_or(NULL);
    let catalog = catalog.and_then(Json::new).unwrap_or(NULL);
    let Some(spool) = spool(decoded, layout, catalog) else {
        return 0;
    };
    let brand = catalog
        .get(b"brand_aliases")
        .members()
        .find(|(name, _)| characters(name).eq(spool.brand.as_str().chars().flat_map(char::to_lowercase)))
        .and_then(|(_, brand)| text_of(brand))
        .unwrap_or(spool.brand);
    let (brand, material, kind) = (brand.as_str(), spool.material.as_str(), spool.kind.as_str());
    let found = find(library, limit, brand, material, kind, decoded.alias.as_str())
        // Such as a Bambu Lab filament the library has none of, whose tag also gives the plain type.
        .or_else(|| {
            if kind.is_empty() {
                None
            } else {
                find(library, limit, brand, kind, "", "")
            }
        });
    let mut out = Out::new(out);
    for (name, text) in [
        (b"{\"brand\":".as_slice(), &spool.brand),
        (b",\"material\":", &spool.material),
        (b",\"kind\":", &spool.kind),
    ] {
        out.put(name);
        put_text(&mut out, text.as_str());
    }
    for (name, found) in [
        (b",\"name\":".as_slice(), found.map(|found| found.0)),
        (b",\"id\":", found.map(|found| found.1)),
    ] {
        out.put(name);
        match found {
            Some(text) => {
                out.put(b"\"");
                out.put(text);
                out.put(b"\"");
            }
            None => out.put(b"null"),
        }
    }
    out.put(b"}");
    out.len().and_then(|len| i32::try_from(len).ok()).unwrap_or(-1)
}

#[cfg(test)]
mod tests;
