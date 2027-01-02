//! SHA-256, HMAC, and AES-128, for the keys spool tags open with and the record a Creality tag holds. `core` has none.

const fn rotated(value: u8, by: u32) -> u8 {
    value.rotate_left(by)
}

/// Multiplies in AES's field.
const fn times(mut a: u8, mut b: u8) -> u8 {
    let mut out = 0;
    while b != 0 {
        if b & 1 != 0 {
            out ^= a;
        }
        a = (a << 1) ^ if a & 0x80 == 0 { 0 } else { 0x1b };
        b >>= 1;
    }
    out
}

/// FIPS 197's S-box and its inverse.
const fn boxes() -> ([u8; 256], [u8; 256]) {
    let (mut forward, mut back) = ([0; 256], [0; 256]);
    let (mut value, mut inverse) = (1u8, 1u8);
    loop {
        value ^= times(value, 2);
        inverse ^= inverse << 1;
        inverse ^= inverse << 2;
        inverse ^= inverse << 4;
        if inverse & 0x80 != 0 {
            inverse ^= 0x09;
        }
        let out =
            inverse ^ rotated(inverse, 1) ^ rotated(inverse, 2) ^ rotated(inverse, 3) ^ rotated(inverse, 4) ^ 0x63;
        forward[value as usize] = out;
        back[out as usize] = value;
        if value == 1 {
            break;
        }
    }
    forward[0] = 0x63;
    back[0x63] = 0;
    (forward, back)
}

const BOXES: ([u8; 256], [u8; 256]) = boxes();
static SBOX: [u8; 256] = BOXES.0;
static INVERSE_SBOX: [u8; 256] = BOXES.1;

type Block = [u8; 16];

fn xor(a: &Block, b: &Block) -> Block {
    core::array::from_fn(|i| a[i] ^ b[i])
}

/// Each column mixed with the circulant of `factors`.
fn mixed(state: &Block, factors: [u8; 4]) -> Block {
    core::array::from_fn(|i| {
        let (column, row) = (i & 12, i & 3);
        (0..4).fold(0, |sum, k| sum ^ times(state[column | k], factors[(k + 4 - row) & 3]))
    })
}

fn round_keys(key: &Block) -> [Block; 11] {
    let mut keys = [*key; 11];
    let mut constant = 1;
    for round in 1..11 {
        let before = keys[round - 1];
        let mut word = [
            SBOX[before[13] as usize] ^ constant,
            SBOX[before[14] as usize],
            SBOX[before[15] as usize],
            SBOX[before[12] as usize],
        ];
        constant = times(constant, 2);
        for (i, byte) in keys[round].iter_mut().enumerate() {
            word[i & 3] ^= before[i];
            *byte = word[i & 3];
        }
    }
    keys
}

pub fn aes128_encrypt(key: &Block, data: &Block) -> Block {
    let keys = round_keys(key);
    let mut state = xor(data, &keys[0]);
    for (round, key) in keys.iter().enumerate().skip(1) {
        // SubBytes and ShiftRows
        state = core::array::from_fn(|i| SBOX[state[(i + 4 * (i & 3)) & 15] as usize]);
        if round < 10 {
            state = mixed(&state, [2, 3, 1, 1]);
        }
        state = xor(&state, key);
    }
    state
}

pub fn aes128_decrypt(key: &Block, data: &Block) -> Block {
    let keys = round_keys(key);
    let mut state = xor(data, &keys[10]);
    for (round, key) in keys.iter().enumerate().take(10).rev() {
        state = core::array::from_fn(|i| INVERSE_SBOX[state[(i + 16 - 4 * (i & 3)) & 15] as usize]);
        state = xor(&state, key);
        if round > 0 {
            state = mixed(&state, [14, 11, 13, 9]);
        }
    }
    state
}

const ROUND_CONSTANTS: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98,
    0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8,
    0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
    0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
    0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
    0xc67178f2,
];

fn compress(state: &mut [u32; 8], block: &[u8; 64]) {
    let mut words = [0u32; 64];
    let (chunks, _) = block.as_chunks::<4>();
    for (word, bytes) in words.iter_mut().zip(chunks) {
        *word = u32::from_be_bytes(*bytes);
    }
    for i in 16..64 {
        let (a, b) = (words[i - 15], words[i - 2]);
        let s0 = a.rotate_right(7) ^ a.rotate_right(18) ^ (a >> 3);
        let s1 = b.rotate_right(17) ^ b.rotate_right(19) ^ (b >> 10);
        words[i] = words[i - 16]
            .wrapping_add(s0)
            .wrapping_add(words[i - 7])
            .wrapping_add(s1);
    }
    let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = *state;
    for (word, constant) in words.iter().zip(&ROUND_CONSTANTS) {
        let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
        let first = h
            .wrapping_add(s1)
            .wrapping_add((e & f) ^ (!e & g))
            .wrapping_add(*constant)
            .wrapping_add(*word);
        let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
        let second = s0.wrapping_add((a & b) ^ (a & c) ^ (b & c));
        (h, g, f, e, d, c, b, a) = (g, f, e, d.wrapping_add(first), c, b, a, first.wrapping_add(second));
    }
    for (total, value) in state.iter_mut().zip([a, b, c, d, e, f, g, h]) {
        *total = total.wrapping_add(value);
    }
}

/// The digest of `parts`, one after another.
pub fn sha256(parts: &[&[u8]]) -> [u8; 32] {
    let mut state = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
    ];
    let mut bytes = parts.iter().copied().flatten().copied().chain([0x80]);
    let mut total = 0u64;
    loop {
        let mut block = [0u8; 64];
        let mut filled = 0;
        for (into, byte) in block.iter_mut().zip(&mut bytes) {
            *into = byte;
            filled += 1;
        }
        total += filled;
        // The length goes in the last eight bytes, after the 0x80, which `total` counts too.
        let last = filled <= 56;
        if last {
            let bits = (8 * (total - 1)).to_be_bytes();
            for (into, byte) in block.iter_mut().skip(56).zip(bits) {
                *into = byte;
            }
        }
        compress(&mut state, &block);
        if last {
            break;
        }
    }
    let mut out = [0; 32];
    let (chunks, _) = out.as_chunks_mut::<4>();
    for (bytes, word) in chunks.iter_mut().zip(state) {
        *bytes = word.to_be_bytes();
    }
    out
}

/// HMAC-SHA256 of `parts`, for a key of at most a block.
pub fn hmac(key: &[u8], parts: [&[u8]; 3]) -> [u8; 32] {
    let pad = |with: u8| core::array::from_fn::<u8, 64, _>(|i| key.get(i).copied().unwrap_or(0) ^ with);
    let [a, b, c] = parts;
    sha256(&[&pad(0x5c), &sha256(&[&pad(0x36), a, b, c])])
}
