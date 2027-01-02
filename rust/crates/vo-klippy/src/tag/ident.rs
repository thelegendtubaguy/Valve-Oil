//! What a reader's select says of a tag: its ATQA, its UID by cascade level, and its SAK.

use super::crypto::sha256;

/// The Box's 20-byte select answer: ATQA (2), each cascade level's four bytes and their check byte (3 x 5), and each
/// level's SAK (3).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ident(pub [u8; 20]);

/// A SAK's bit for another cascade level to come.
const CASCADE: u8 = 0x04;
/// The first byte of a level that continues.
const CASCADE_TAG: u8 = 0x88;

impl Ident {
    fn saks(&self) -> [u8; 3] {
        [self.0[17], self.0[18], self.0[19]]
    }

    fn level(&self, level: usize) -> [u8; 4] {
        core::array::from_fn(|i| self.0[2 + 5 * level + i])
    }

    /// The tag's cascade levels, 1 to 3.
    pub fn levels(&self) -> usize {
        self.saks()
            .iter()
            .position(|sak| sak & CASCADE == 0)
            .map_or(3, |last| last + 1)
    }

    /// The last level's SAK.
    pub fn sak(&self) -> u8 {
        self.saks()[self.levels() - 1]
    }

    /// The tag's whole UID, without the cascade tags, and its length.
    pub fn uid(&self) -> ([u8; 10], usize) {
        let mut uid = [0; 10];
        let levels = self.levels();
        let bytes = (0..levels).flat_map(|level| {
            let continues = level + 1 < levels;
            self.level(level).into_iter().skip(usize::from(continues))
        });
        for (into, byte) in uid.iter_mut().zip(bytes) {
            *into = byte;
        }
        (uid, 1 + 3 * levels)
    }

    /// The four UID bytes a MIFARE Classic login names, the last level's.
    pub fn login_uid(&self) -> [u8; 4] {
        self.level(self.levels() - 1)
    }

    /// The first four UID bytes, which Snapmaker's and Creality's keys come from.
    pub fn first_uid(&self) -> [u8; 4] {
        let (uid, _) = self.uid();
        [uid[0], uid[1], uid[2], uid[3]]
    }

    /// A short hash of the UID, which tells tags apart without showing it.
    pub fn id(&self) -> u32 {
        let digest = sha256(&[&self.0[2..2 + 5 * self.levels()]]);
        u32::from_be_bytes([digest[0], digest[1], digest[2], digest[3]])
    }

    /// The select answer a Box reader gives for a tag with this UID, 4, 7, or 10 bytes, and SAK.
    pub fn of(uid: &[u8], sak: u8) -> Option<Self> {
        let levels = match uid.len() {
            4 => 1,
            7 => 2,
            10 => 3,
            _ => return None,
        };
        let mut out = [0; 20];
        out[0] = [0x04, 0x44, 0x84][levels - 1];
        let mut rest = uid.iter().copied();
        for level in 0..levels {
            let mut part = [CASCADE_TAG, 0, 0, 0];
            let continues = level + 1 < levels;
            for byte in part.iter_mut().skip(usize::from(continues)) {
                *byte = rest.next()?;
            }
            out[2 + 5 * level..6 + 5 * level].copy_from_slice(&part);
            out[6 + 5 * level] = part.iter().fold(0, |sum, byte| sum ^ byte);
            out[17 + level] = if continues { CASCADE } else { sak & !CASCADE };
        }
        Some(Self(out))
    }
}
