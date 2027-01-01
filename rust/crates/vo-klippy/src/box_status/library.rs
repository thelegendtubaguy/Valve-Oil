//! The filament library as the Box status looks filaments up in it, in the shape of QIDI's `filament-0.4.json`, one
//! object of `{display name: entry}`. The caller keeps its text and an index of it, made once for each text.

use super::json::Json;

/// Where one filament is in the library's text, `struct vo_box_filament`.
#[repr(C)]
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Entry {
    /// Its display name, without quotes.
    pub name: u32,
    pub name_len: u32,
    pub entry: u32,
    pub entry_len: u32,
    /// Its `filament_id`, without quotes.
    pub id: u32,
    pub id_len: u32,
}

#[derive(Clone, Copy)]
pub(crate) struct Library<'a> {
    pub text: &'a [u8],
    pub index: &'a [Entry],
}

/// One filament of the library.
#[derive(Clone, Copy)]
pub(crate) struct Filament<'a> {
    name: &'a [u8],
    entry: Json<'a>,
}

/// Where `part` is in `text`, which it is a slice of.
fn place(text: &[u8], part: &[u8]) -> Option<(u32, u32)> {
    let at = (part.as_ptr() as usize).checked_sub(text.as_ptr() as usize)?;
    Some((u32::try_from(at).ok()?, u32::try_from(part.len()).ok()?))
}

/// Fills `index` from the library's text and says how many filaments it has, which can be more than `index` takes.
/// What isn't a filament with an ID is left out, as is one whose ID another has.
pub(crate) fn read(text: &[u8], index: &mut [Entry]) -> u32 {
    let mut count = 0usize;
    for (name, entry) in Json::new(text).into_iter().flat_map(Json::members) {
        let Some(id) = entry.get(b"filament_id").string() else {
            continue;
        };
        let known = Library {
            text,
            index: index.get(..count).unwrap_or(&[]),
        };
        if id.is_empty() || known.by_id(id).is_some() {
            continue;
        }
        let (Some(name), Some(value), Some(id)) = (place(text, name), place(text, entry.text()), place(text, id))
        else {
            continue;
        };
        if let Some(into) = index.get_mut(count) {
            *into = Entry {
                name: name.0,
                name_len: name.1,
                entry: value.0,
                entry_len: value.1,
                id: id.0,
                id_len: id.1,
            };
        }
        count += 1;
    }
    u32::try_from(count).unwrap_or(u32::MAX)
}

impl<'a> Library<'a> {
    fn part(self, at: u32, len: u32) -> &'a [u8] {
        let at = at as usize;
        self.text.get(at..at.saturating_add(len as usize)).unwrap_or(&[])
    }

    pub(crate) fn by_id(self, id: &[u8]) -> Option<Filament<'a>> {
        // The lengths first, so nothing but the filament found is read.
        let found = self
            .index
            .iter()
            .find(|found| found.id_len as usize == id.len() && self.part(found.id, found.id_len) == id)?;
        Some(Filament {
            name: self.part(found.name, found.name_len),
            entry: Json::new(self.part(found.entry, found.entry_len))?,
        })
    }
}

impl<'a> Filament<'a> {
    pub(crate) fn vendor(self) -> &'a [u8] {
        self.entry.get(b"filament_vendor").string().unwrap_or(&[])
    }

    pub(crate) fn kind(self) -> &'a [u8] {
        self.entry.get(b"type").string().unwrap_or(&[])
    }

    /// The display name without the vendor it starts with.
    pub(crate) fn short_name(self) -> &'a [u8] {
        self.name
            .strip_prefix(self.vendor())
            .and_then(|rest| rest.strip_prefix(b" "))
            .filter(|_| !self.vendor().is_empty())
            .unwrap_or(self.name)
    }

    /// The nozzle's lowest and highest temperature, 0 for one it doesn't give.
    pub(crate) fn nozzle(self) -> (i64, i64) {
        let mut range = self.entry.get(b"nozzle_temperature").items();
        let mut next = || range.next().and_then(Json::int).unwrap_or(0);
        (next(), next())
    }

    /// The Box's lowest and highest temperature, 0 for one it doesn't give.
    pub(crate) fn chamber(self) -> (i64, i64) {
        let first = |name: &[u8]| self.entry.get(name).items().next().and_then(Json::int).unwrap_or(0);
        (
            first(b"box_temperature_range_low"),
            first(b"box_temperature_range_high"),
        )
    }
}
