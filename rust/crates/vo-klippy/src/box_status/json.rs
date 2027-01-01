//! The little JSON the Box status needs, read in place and written into a buffer. Nothing is copied to read a value,
//! and a string stays as it was written, escapes and all, so what goes out is what came in.
//!
//! What it reads is Python's `json.dumps` and filament files that Python has parsed before, so it checks only what keeps
//! it inside the text.

/// One JSON value's text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Json<'a>(&'a [u8]);

pub(crate) const NULL: Json = Json(b"null");

fn space(byte: u8) -> bool {
    matches!(byte, b' ' | b'\t' | b'\n' | b'\r')
}

/// How much of `text` is white space.
fn blank(text: &[u8]) -> usize {
    text.iter().take_while(|&&byte| space(byte)).count()
}

/// The length of the string `text` starts with, quotes included.
fn string_len(text: &[u8]) -> Option<usize> {
    let mut at = 1;
    loop {
        match text.get(at)? {
            b'"' => return Some(at + 1),
            b'\\' => at += 2,
            _ => at += 1,
        }
    }
}

/// The length of the value `text` starts with.
fn value_len(text: &[u8]) -> Option<usize> {
    match text.first()? {
        b'"' => string_len(text),
        b'{' | b'[' => {
            let (mut at, mut depth) = (0, 0u32);
            loop {
                match text.get(at)? {
                    b'"' => at += string_len(text.get(at..)?)?,
                    byte => {
                        at += 1;
                        match byte {
                            b'{' | b'[' => depth += 1,
                            b'}' | b']' => {
                                depth = depth.checked_sub(1)?;
                                if depth == 0 {
                                    return Some(at);
                                }
                            }
                            _ => {}
                        }
                    }
                }
            }
        }
        _ => {
            let len = text
                .iter()
                .take_while(|&&byte| !space(byte) && !matches!(byte, b',' | b':' | b']' | b'}'))
                .count();
            (len > 0).then_some(len)
        }
    }
}

impl<'a> Json<'a> {
    pub(crate) const TRUE: Self = Self(b"true");

    /// The value in `text`, or None when there is no whole one.
    pub(crate) fn new(text: &'a [u8]) -> Option<Self> {
        let text = text.get(blank(text)..)?;
        Some(Self(text.get(..value_len(text)?)?))
    }

    pub(crate) fn text(self) -> &'a [u8] {
        self.0
    }

    /// A string's text between its quotes, with its escapes.
    pub(crate) fn string(self) -> Option<&'a [u8]> {
        match self.0 {
            [b'"', text @ .., b'"'] => Some(text),
            _ => None,
        }
    }

    pub(crate) fn is_null(self) -> bool {
        self.0 == b"null"
    }

    /// A number as Python's `int()` takes it, cut to a whole one, from a number or a string of one.
    pub(crate) fn int(self) -> Option<i64> {
        let text = self.string().unwrap_or(self.0);
        let (negative, digits) = match text {
            [b'-', digits @ ..] => (true, digits),
            digits => (false, digits),
        };
        let whole = digits.iter().take_while(|byte| byte.is_ascii_digit()).count();
        if whole == 0 || !matches!(digits.get(whole), None | Some(b'.')) {
            return None;
        }
        let value = digits.iter().take(whole).try_fold(0i64, |value, byte| {
            value.checked_mul(10)?.checked_add(i64::from(byte - b'0'))
        })?;
        Some(if negative { -value } else { value })
    }

    /// The values of an array, or of nothing.
    pub(crate) fn items(self) -> Items<'a> {
        Items(match self.0 {
            [b'[', rest @ .., b']'] => rest,
            _ => &[],
        })
    }

    /// The names, without their quotes, and the values of an object, or of nothing.
    pub(crate) fn members(self) -> Members<'a> {
        Members(Items(match self.0 {
            [b'{', rest @ .., b'}'] => rest,
            _ => &[],
        }))
    }

    pub(crate) fn get(self, name: &[u8]) -> Json<'a> {
        self.members()
            .find(|(found, _)| *found == name)
            .map_or(NULL, |(_, value)| value)
    }
}

pub(crate) struct Items<'a>(&'a [u8]);

impl<'a> Items<'a> {
    /// Past white space and one `separator`.
    fn past(&mut self, separator: u8) {
        let mut at = blank(self.0);
        if self.0.get(at) == Some(&separator) {
            at += 1;
        }
        self.0 = self.0.get(at..).unwrap_or(&[]);
    }
}

impl<'a> Iterator for Items<'a> {
    type Item = Json<'a>;

    fn next(&mut self) -> Option<Json<'a>> {
        let value = Json::new(self.0)?;
        let used = blank(self.0) + value.0.len();
        self.0 = self.0.get(used..).unwrap_or(&[]);
        self.past(b',');
        Some(value)
    }
}

pub(crate) struct Members<'a>(Items<'a>);

impl<'a> Iterator for Members<'a> {
    type Item = (&'a [u8], Json<'a>);

    fn next(&mut self) -> Option<(&'a [u8], Json<'a>)> {
        let name = Json::new(self.0 .0)?;
        let used = blank(self.0 .0) + name.0.len();
        self.0 .0 = self.0 .0.get(used..).unwrap_or(&[]);
        self.0.past(b':');
        Some((name.string()?, self.0.next()?))
    }
}

/// Text written into a buffer, which says at the end whether it all fit.
pub(crate) struct Out<'a> {
    buffer: &'a mut [u8],
    len: usize,
    full: bool,
}

impl<'a> Out<'a> {
    pub(crate) fn new(buffer: &'a mut [u8]) -> Self {
        Self {
            buffer,
            len: 0,
            full: false,
        }
    }

    pub(crate) fn put(&mut self, text: &[u8]) {
        let end = self.len + text.len();
        match self.buffer.get_mut(self.len..end) {
            Some(into) if !self.full => {
                into.copy_from_slice(text);
                self.len = end;
            }
            _ => self.full = true,
        }
    }

    pub(crate) fn int(&mut self, value: i64) {
        let mut digits = [0u8; 20];
        let mut at = digits.len();
        let mut rest = value.unsigned_abs();
        loop {
            at -= 1;
            digits[at] = b'0' + (rest % 10) as u8;
            rest /= 10;
            if rest == 0 {
                break;
            }
        }
        if value < 0 {
            self.put(b"-");
        }
        self.put(&digits[at..]);
    }

    /// Takes back a comma at the end, which a list or an object leaves after its last value.
    pub(crate) fn close(&mut self, bracket: &[u8]) {
        if self.len > 0 && self.buffer.get(self.len - 1) == Some(&b',') && !self.full {
            self.len -= 1;
        }
        self.put(bracket);
    }

    /// Where the text ends, to go `back_to` or read `since`.
    pub(crate) fn mark(&self) -> usize {
        self.len
    }

    pub(crate) fn back_to(&mut self, mark: usize) {
        self.len = self.len.min(mark);
    }

    pub(crate) fn since(&self, mark: usize) -> &[u8] {
        self.buffer.get(mark..self.len).unwrap_or(&[])
    }

    pub(crate) fn fail(&mut self) {
        self.full = true;
    }

    /// How much was written, or None when it didn't fit.
    pub(crate) fn len(&self) -> Option<usize> {
        (!self.full).then_some(self.len)
    }
}
