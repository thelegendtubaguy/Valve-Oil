//! Reads an OpenSpool record's JSON object, without keeping it.

use super::text::Text;

/// How deep the values a record doesn't use may nest.
const DEPTH: u32 = 16;

/// A value of the object, a string or a number as text, or None for any other kind.
pub type Value = Option<Text>;

struct Reader<'a> {
    rest: &'a [u8],
}

impl Reader<'_> {
    fn space(&mut self) {
        while let [b' ' | b'\t' | b'\r' | b'\n', rest @ ..] = self.rest {
            self.rest = rest;
        }
    }

    fn next(&mut self) -> Option<u8> {
        let (&byte, rest) = self.rest.split_first()?;
        self.rest = rest;
        Some(byte)
    }

    /// The byte after any space, left where it is.
    fn peek(&mut self) -> Option<u8> {
        self.space();
        self.rest.first().copied()
    }

    fn expect(&mut self, byte: u8) -> Option<()> {
        (self.peek()? == byte).then_some(())?;
        self.next().map(|_| ())
    }

    fn hex(&mut self) -> Option<u32> {
        let mut value = 0;
        for _ in 0..4 {
            value = value << 4 | char::from(self.next()?).to_digit(16)?;
        }
        Some(value)
    }

    fn escaped(&mut self) -> Option<char> {
        Some(match self.next()? {
            byte @ (b'"' | b'\\' | b'/') => char::from(byte),
            b'b' => '\u{8}',
            b'f' => '\u{c}',
            b'n' => '\n',
            b'r' => '\r',
            b't' => '\t',
            b'u' => {
                let unit = self.hex()?;
                if !(0xd800..0xdc00).contains(&unit) {
                    return Some(char::from_u32(unit).unwrap_or(char::REPLACEMENT_CHARACTER));
                }
                let [b'\\', b'u', rest @ ..] = self.rest else {
                    return Some(char::REPLACEMENT_CHARACTER);
                };
                let mut after = Reader { rest };
                match after.hex()? {
                    low @ 0xdc00..0xe000 => {
                        self.rest = after.rest;
                        char::from_u32(0x1_0000 + ((unit - 0xd800) << 10 | (low - 0xdc00)))
                            .unwrap_or(char::REPLACEMENT_CHARACTER)
                    }
                    _ => char::REPLACEMENT_CHARACTER,
                }
            }
            _ => return None,
        })
    }

    fn string(&mut self) -> Option<Text> {
        self.expect(b'"')?;
        let mut text = Text::EMPTY;
        loop {
            let end = self
                .rest
                .iter()
                .position(|&byte| byte == b'"' || byte == b'\\' || byte < b' ')?;
            let (plain, rest) = self.rest.split_at_checked(end)?;
            for character in core::str::from_utf8(plain).ok()?.chars() {
                text.push(character);
            }
            self.rest = rest;
            match self.next()? {
                b'"' => return Some(text),
                b'\\' => {
                    let character = self.escaped()?;
                    text.push(character);
                }
                _ => return None,
            }
        }
    }

    fn digits(&mut self) -> Option<()> {
        let count = self.rest.iter().take_while(|byte| byte.is_ascii_digit()).count();
        self.rest = self.rest.get(count..)?;
        (count > 0).then_some(())
    }

    fn number(&mut self) -> Option<Text> {
        let all = self.rest;
        if self.rest.first() == Some(&b'-') {
            self.next();
        }
        let leading_zero = self.rest.first() == Some(&b'0');
        let before = self.rest.len();
        self.digits()?;
        if leading_zero && before - self.rest.len() > 1 {
            return None;
        }
        if self.rest.first() == Some(&b'.') {
            self.next();
            self.digits()?;
        }
        if let [b'e' | b'E', rest @ ..] = self.rest {
            self.rest = match rest {
                [b'+' | b'-', rest @ ..] => rest,
                rest => rest,
            };
            self.digits()?;
        }
        let text = all.get(..all.len() - self.rest.len())?;
        Some(Text::ascii(text))
    }

    /// A value. An array or object gives each of its values to `item`, if it is an array, and is None itself.
    fn value(&mut self, depth: u32, item: &mut dyn FnMut(Value)) -> Option<Value> {
        match self.peek()? {
            b'"' => self.string().map(Some),
            b'-' | b'0'..=b'9' => self.number().map(Some),
            b'[' => {
                self.next();
                if self.peek()? == b']' {
                    self.next();
                    return Some(None);
                }
                loop {
                    let value = self.value(depth.checked_sub(1)?, &mut |_| ())?;
                    item(value);
                    match self.after_value(b']')? {
                        true => return Some(None),
                        false => continue,
                    }
                }
            }
            b'{' => {
                self.object(depth.checked_sub(1)?, &mut |_, _| (), &mut |_, _| ())?;
                Some(None)
            }
            _ => [&b"true"[..], b"false", b"null"].iter().find_map(|word| {
                self.rest = self.rest.strip_prefix(*word)?;
                Some(None)
            }),
        }
    }

    /// Whether `end` or a comma follows a value.
    fn after_value(&mut self, end: u8) -> Option<bool> {
        self.space();
        match self.next()? {
            b',' => Some(false),
            byte => (byte == end).then_some(true),
        }
    }

    fn object(
        &mut self,
        depth: u32,
        field: &mut dyn FnMut(&str, Value),
        item: &mut dyn FnMut(&str, Value),
    ) -> Option<()> {
        self.expect(b'{')?;
        if self.peek()? == b'}' {
            self.next();
            return Some(());
        }
        loop {
            self.space();
            let name = self.string()?;
            self.expect(b':')?;
            let mut first = true;
            let value = self.value(depth, &mut |value| {
                if first {
                    // A list given twice counts once, as its last.
                    field(name.as_str(), None);
                    first = false;
                }
                item(name.as_str(), value);
            })?;
            if first {
                field(name.as_str(), value);
            }
            if self.after_value(b'}')? {
                return Some(());
            }
        }
    }
}

/// Reads the object `json` is and gives each value to `field` by its name, and each value of a list to `item` by the
/// list's name. None when it isn't a JSON object.
pub fn object(json: &[u8], field: &mut dyn FnMut(&str, Value), item: &mut dyn FnMut(&str, Value)) -> Option<()> {
    let mut reader = Reader { rest: json };
    reader.object(DEPTH, field, item)?;
    reader.space();
    reader.rest.is_empty().then_some(())
}
