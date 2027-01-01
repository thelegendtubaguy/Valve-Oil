//! Text for the log and the console, written into a struct Klippy reads it from.
//!
//! `core`'s formatting of floats is about 40 kB, so a number with decimals is scaled and written as an integer.

/// Writes into `out`, whose last byte stays 0. What doesn't fit is left out.
pub(crate) struct Text<'a> {
    out: &'a mut [u8],
    len: usize,
}

impl<'a> Text<'a> {
    pub(crate) fn new(out: &'a mut [u8]) -> Self {
        out.fill(0);
        Self { out, len: 0 }
    }

    fn byte(&mut self, byte: u8) {
        if self.len + 1 < self.out.len() {
            if let Some(place) = self.out.get_mut(self.len) {
                *place = byte;
                self.len += 1;
            }
        }
    }

    pub(crate) fn str(mut self, text: &str) -> Self {
        for byte in text.bytes() {
            self.byte(byte);
        }
        self
    }

    fn digits(&mut self, value: u64, base: u64, at_least: u32) {
        let mut place = 1;
        let mut count = 1;
        while count < at_least || value / place >= base {
            place *= base;
            count += 1;
        }
        while place > 0 {
            let digit = (value / place % base) as u8;
            self.byte(if digit < 10 { b'0' + digit } else { b'a' + digit - 10 });
            place /= base;
        }
    }

    pub(crate) fn int(mut self, value: i32) -> Self {
        if value < 0 {
            self.byte(b'-');
        }
        self.digits(u64::from(value.unsigned_abs()), 10, 1);
        self
    }

    /// `0x3c`, as Python's `0x%02x`.
    pub(crate) fn hex(mut self, value: u32) -> Self {
        self = self.str("0x");
        self.digits(u64::from(value), 16, 2);
        self
    }

    /// Python's `%.3f` for `decimals` 3, but for a value halfway between two, and for one of a billion or more.
    pub(crate) fn fixed(mut self, value: f64, decimals: u32) -> Self {
        let scale = 10_u64.pow(decimals.min(9));
        let scaled = (if value < 0.0 { -value } else { value } * scale as f64 + 0.5) as u64;
        if value < 0.0 {
            self.byte(b'-');
        }
        self.digits(scaled / scale, 10, 1);
        if scale > 1 {
            self.byte(b'.');
            self.digits(scaled % scale, 10, decimals.min(9));
        }
        self
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn written(size: usize, write: impl FnOnce(Text) -> Text) -> String {
        let mut out = vec![b'x'; size];
        write(Text::new(&mut out));
        let end = out.iter().position(|&byte| byte == 0).expect("a zero at the end");
        String::from_utf8(out[..end].to_vec()).unwrap()
    }

    #[test]
    fn numbers_read_as_pythons() {
        let mut value = -0x80_0000;
        while value < 0x80_0000 {
            assert_eq!(written(40, |text| text.int(value)), format!("{value}"));
            // Millivolts and millimetres, at the sizes they have
            for (number, decimals) in [(f64::from(value) * 2.328_306_7e-6, 6), (f64::from(value) / 1277.0, 3)] {
                let expected = format!("{number:.*}", decimals as usize);
                assert_eq!(written(40, |text| text.fixed(number, decimals)), expected);
            }
            value += 997;
        }
        for value in [0, 9, 0x3c, 0x1ff, u32::MAX] {
            assert_eq!(written(40, |text| text.hex(value)), format!("0x{value:02x}"));
        }
        assert_eq!(written(40, |text| text.int(i32::MIN)), "-2147483648");
        assert_eq!(written(40, |text| text.fixed(f64::NAN, 3)), "0.000");
    }

    #[test]
    fn what_does_not_fit_is_left_out() {
        assert_eq!(written(6, |text| text.str("load cell")), "load ");
        assert_eq!(written(1, |text| text.str("load cell")), "");
        Text::new(&mut []).str("load cell");
    }
}
