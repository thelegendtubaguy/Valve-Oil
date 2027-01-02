//! Text of a bounded length, as C and Python read it.

/// The most bytes a tag's text keeps. The longest name in the filament library is well under it.
const BYTES: usize = 96;

/// UTF-8 text that ends with a zero byte. What doesn't fit is left out, a whole character at a time.
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct Text([u8; BYTES]);

impl Text {
    pub const EMPTY: Self = Self([0; BYTES]);

    pub fn of(parts: &[&str]) -> Self {
        let mut text = Self::EMPTY;
        for character in parts.iter().flat_map(|part| part.chars()) {
            text.push(character);
        }
        text
    }

    /// A tag's text field: ASCII up to the first zero, without the spaces around it. A byte that isn't ASCII shows as
    /// the replacement character.
    pub fn ascii(field: &[u8]) -> Self {
        let mut text = Self::EMPTY;
        for &byte in until_zero(field) {
            text.push(if byte.is_ascii() {
                char::from(byte)
            } else {
                char::REPLACEMENT_CHARACTER
            });
        }
        text.trimmed()
    }

    /// As `ascii`, for a field of UTF-8.
    pub fn utf8(field: &[u8]) -> Self {
        let mut text = Self::EMPTY;
        for chunk in until_zero(field).utf8_chunks() {
            for character in chunk.valid().chars() {
                text.push(character);
            }
            if !chunk.invalid().is_empty() {
                text.push(char::REPLACEMENT_CHARACTER);
            }
        }
        text.trimmed()
    }

    /// Adds `character`, unless it is a zero, which ends the text, or there is no room.
    pub fn push(&mut self, character: char) {
        let len = self.len();
        let mut bytes = [0; 4];
        let bytes = character.encode_utf8(&mut bytes).as_bytes();
        // The last byte stays zero.
        let room = self.0.get_mut(len..BYTES - 1).unwrap_or(&mut []);
        if character == '\0' {
            return;
        }
        if let Some(into) = room.get_mut(..bytes.len()) {
            into.copy_from_slice(bytes);
        } else {
            // Nothing after what is left out may follow.
            room.fill(0);
        }
    }

    fn len(&self) -> usize {
        until_zero(&self.0).len()
    }

    pub fn as_str(&self) -> &str {
        core::str::from_utf8(until_zero(&self.0)).unwrap_or("")
    }

    pub fn trimmed(&self) -> Self {
        Self::of(&[self.as_str().trim()])
    }

    pub fn is_empty(&self) -> bool {
        self.0[0] == 0
    }
}

impl core::fmt::Debug for Text {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        self.as_str().fmt(f)
    }
}

fn until_zero(bytes: &[u8]) -> &[u8] {
    bytes.split(|&byte| byte == 0).next().unwrap_or(&[])
}

fn lowered(text: &str) -> impl Iterator<Item = char> + '_ {
    text.chars().flat_map(char::to_lowercase)
}

/// Whether the two are the same but for case.
pub fn same(a: &str, b: &str) -> bool {
    lowered(a).eq(lowered(b))
}

/// Whether `text` starts with `start`, whatever the case.
pub fn starts_with(text: &str, start: &str) -> bool {
    let mut rest = lowered(text);
    lowered(start).all(|character| rest.next() == Some(character))
}
