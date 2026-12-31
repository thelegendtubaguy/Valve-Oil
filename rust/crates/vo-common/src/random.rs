//! Random bytes and UUIDs, and bytes as hexadecimal digits.

use ring::rand::{SecureRandom, SystemRandom};

/// `N` random bytes from the system, which no service can do without.
pub fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    SystemRandom::new()
        .fill(&mut bytes)
        .expect("random numbers from the system");
    bytes
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Exactly `N` bytes of lower-case hexadecimal digits.
pub fn unhex<const N: usize>(text: &str) -> Option<[u8; N]> {
    let digits = text.as_bytes();
    if digits.len() != N * 2 || !digits.iter().all(|digit| matches!(digit, b'0'..=b'9' | b'a'..=b'f')) {
        return None;
    }
    let mut bytes = [0u8; N];
    for (byte, pair) in bytes.iter_mut().zip(digits.chunks(2)) {
        *byte = u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok()?;
    }
    Some(bytes)
}

/// Random bytes as a UUID's, version 4.
pub fn uuid4(mut bytes: [u8; 16]) -> [u8; 16] {
    bytes[6] = bytes[6] & 0x0f | 0x40;
    bytes[8] = bytes[8] & 0x3f | 0x80;
    bytes
}

/// A new UUID's 32 digits, as Python's `uuid.uuid4().hex`.
pub fn uuid4_hex() -> String {
    hex(&uuid4(random()))
}

/// A UUID as text, with its dashes.
pub fn uuid_text(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(36);
    for (at, byte) in bytes.iter().enumerate() {
        if matches!(at, 4 | 6 | 8 | 10) {
            text.push('-');
        }
        text.push_str(&format!("{byte:02x}"));
    }
    text
}

/// A UUID's bytes from [`uuid_text`], None for any other way of writing it, so a UUID has one form.
pub fn uuid_bytes(text: &str) -> Option<[u8; 16]> {
    let bytes = unhex(&text.replace('-', ""))?;
    (uuid_text(&bytes) == text).then_some(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn uuids_are_version_4_and_have_one_form() {
        let id = uuid4_hex();
        assert_eq!(id.len(), 32);
        assert_eq!(&id[12..13], "4");
        assert!(matches!(&id[16..17], "8" | "9" | "a" | "b"));
        assert_ne!(id, uuid4_hex());
        let bytes = unhex(&id).unwrap();
        let text = uuid_text(&bytes);
        assert_eq!(text.replace('-', ""), id);
        assert_eq!(uuid_bytes(&text), Some(bytes));
        for other in [
            "",
            &id,
            &text.to_uppercase(),
            &text[1..],
            &format!("{text}-"),
            &text.replacen('-', "", 1),
        ] {
            assert_eq!(uuid_bytes(other), None, "{other}");
        }
    }

    #[test]
    fn bytes_are_read_back_from_lower_case_digits_only() {
        assert_eq!(unhex(&hex(&[0, 0xab, 0xff])), Some([0, 0xab, 0xff]));
        for other in ["0abff", "00ABFF", "00abff0", "+0abff", ""] {
            assert_eq!(unhex::<3>(other), None, "{other}");
        }
    }
}
