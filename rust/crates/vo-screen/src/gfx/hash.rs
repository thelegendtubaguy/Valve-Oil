//! A fast hash for frame diffs and caches: Firefox's and rustc's FxHash, with each product's high half folded in. Not
//! for anything an attacker controls the keys of: frames and cache keys come from this program.

use std::hash::{BuildHasherDefault, Hasher};

const SEED: u64 = 0x51_7c_c1_b7_27_22_0a_95;

#[derive(Default, Clone, Copy)]
pub struct FxHasher {
    hash: u64,
}

impl FxHasher {
    #[inline]
    fn add(&mut self, word: u64) {
        // Without the fold, a word's last byte reaches only the product's top bits, where the next word's first byte
        // can cancel it: "Layer 106" and "Layer 189" hashed alike, and the caches compare nothing but the hash.
        let product = (self.hash.rotate_left(5) ^ word) as u128 * SEED as u128;
        self.hash = product as u64 ^ (product >> 64) as u64;
    }
}

impl Hasher for FxHasher {
    #[inline]
    fn write(&mut self, bytes: &[u8]) {
        let mut chunks = bytes.chunks_exact(8);
        for c in &mut chunks {
            self.add(u64::from_le_bytes([c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7]]));
        }
        let rest = chunks.remainder();
        if !rest.is_empty() {
            let mut last = [0u8; 8];
            last[..rest.len()].copy_from_slice(rest);
            self.add(u64::from_le_bytes(last) ^ ((rest.len() as u64) << 56));
        }
    }

    #[inline]
    fn write_u8(&mut self, i: u8) {
        self.add(i as u64);
    }

    #[inline]
    fn write_u16(&mut self, i: u16) {
        self.add(i as u64);
    }

    #[inline]
    fn write_u32(&mut self, i: u32) {
        self.add(i as u64);
    }

    #[inline]
    fn write_u64(&mut self, i: u64) {
        self.add(i);
    }

    #[inline]
    fn write_usize(&mut self, i: usize) {
        self.add(i as u64);
    }

    #[inline]
    fn finish(&self) -> u64 {
        self.hash
    }
}

pub type FxBuild = BuildHasherDefault<FxHasher>;
pub type FxHashMap<K, V> = std::collections::HashMap<K, V, FxBuild>;

/// The hash of one value.
pub fn hash_of<T: std::hash::Hash + ?Sized>(value: &T) -> u64 {
    let mut h = FxHasher::default();
    value.hash(&mut h);
    h.finish()
}

/// A cache kept in two generations. A hit in the older one moves to the newer, and when the newer reaches its limit
/// it becomes the older and the older goes. What's been used since the last turn survives it, so a cache that fills
/// with a print's passing numbers drops them a generation at a time, never the lines on screen all at once, and holds
/// at most twice its limit and one value more.
pub struct Gens<K, V> {
    new: FxHashMap<K, V>,
    old: FxHashMap<K, V>,
    limit: usize,
    /// What a value counts toward the limit, and what the newer generation's count.
    size: fn(&V) -> usize,
    held: usize,
}

impl<K: std::hash::Hash + Eq, V: Clone> Gens<K, V> {
    /// At most `limit` values a generation.
    pub fn new(limit: usize) -> Gens<K, V> {
        Gens::sized(limit, |_| 1)
    }

    /// At most `limit` a generation of what `size` counts, such as bytes.
    pub fn sized(limit: usize, size: fn(&V) -> usize) -> Gens<K, V> {
        Gens { new: FxHashMap::default(), old: FxHashMap::default(), limit, size, held: 0 }
    }

    pub fn get(&mut self, key: K) -> Result<V, K> {
        if let Some(v) = self.new.get(&key) {
            return Ok(v.clone());
        }
        match self.old.remove(&key) {
            Some(v) => {
                self.insert(key, v.clone());
                Ok(v)
            }
            None => Err(key),
        }
    }

    pub fn clear(&mut self) {
        self.new.clear();
        self.old.clear();
        self.held = 0;
    }

    pub fn insert(&mut self, key: K, value: V) {
        if self.held >= self.limit {
            self.old = std::mem::take(&mut self.new);
            self.held = 0;
        }
        self.held += (self.size)(&value);
        self.new.insert(key, value);
    }

    #[cfg(test)]
    fn len(&self) -> usize {
        self.new.len() + self.old.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tells_values_apart() {
        assert_eq!(hash_of("41°"), hash_of("41°"));
        assert_ne!(hash_of("41°"), hash_of("42°"));
        assert_ne!(hash_of("ab"), hash_of("ab\0"));
        assert_ne!(hash_of(&(1u32, 2u32)), hash_of(&(2u32, 1u32)));
    }

    #[test]
    fn caches_keep_what_was_used_since_the_last_turn() {
        let mut c: Gens<u32, u32> = Gens::new(3);
        for k in 0..3 {
            c.insert(k, k);
        }
        // Full: the next one turns the generations, and 0..3 are kept in the older one.
        c.insert(3, 3);
        assert_eq!(c.get(1), Ok(1), "a hit in the older generation moves forward");
        c.insert(4, 4);
        // Turned again: 1 was used since the last turn and stays; 0 and 2 weren't and go.
        c.insert(5, 5);
        assert_eq!(c.get(1), Ok(1));
        assert_eq!(c.get(0), Err(0));
        assert_eq!(c.get(2), Err(2));
        assert!(c.len() <= 6, "never more than two generations");
    }

    #[test]
    fn a_cache_can_count_bytes() {
        let mut c: Gens<u32, Vec<u8>> = Gens::sized(100, Vec::len);
        for k in 0..20 {
            c.insert(k, vec![0; 40]);
            assert!(c.len() <= 6, "three of 40 bytes reach 100");
        }
        assert!(c.get(19).is_ok());
        c.clear();
        assert_eq!(c.len(), 0);
    }

    #[test]
    fn a_prints_numbers_hash_apart_in_every_language() {
        // The shaped line cache tells lines apart by their hash alone (`Fonts::shaped`).
        let labels: [fn(u32) -> String; 9] = [
            |n| format!("{n}. réteg"),
            |n| format!("Layer {n}"),
            |n| format!("Couche {n}"),
            |n| format!("Слой {n}"),
            |n| format!("第 {n} 层"),
            |n| format!("レイヤー {n}"),
            |n| format!("/ {n}"),
            |n| format!("Spool {n}"),
            |n| format!("{:09}", n * 7919),
        ];
        let mut seen = FxHashMap::default();
        for label in labels {
            for n in 0..20_000 {
                let text = label(n);
                if let Some(other) = seen.insert(hash_of(text.as_str()), text.clone()) {
                    panic!("{other:?} and {text:?} hash alike");
                }
            }
        }
    }
}
