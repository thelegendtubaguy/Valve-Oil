//! The ring and the decoder, fed blocks encoded as Klipper encodes them, against Python's semantics.

use super::*;
use crate::round::round6_exact;
use core::mem::offset_of;

/// xorshift64*, so the values are the same on every run.
pub(crate) struct Rng(pub(crate) u64);

impl Rng {
    pub(crate) fn next_u64(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_f491_4f6c_dd1d)
    }

    /// A value in [-limit, limit).
    pub(crate) fn within(&mut self, limit: f64) -> f64 {
        let unit = (self.next_u64() >> 11) as f64 / (1u64 << 53) as f64;
        (unit * 2.0 - 1.0) * limit
    }
}

/// `lis2dw.LIS2DW_SCALE`.
const LIS2DW_SCALE: f64 = 9.80665 * 1.952 / 4.0;
/// A msgid of two VLQ bytes and an oid of one, as `sensor_bulk_data` has on a Max 4.
const MSGID: u32 = 0x65;
const OID: u32 = 3;
const PREFIX_LEN: u32 = 3;

/// Klipper's `encode_int` (msgblock.c).
pub(crate) fn encode_int(out: &mut Vec<u8>, v: u32) {
    let sv = v as i32;
    let bytes = if (-(1 << 5)..3 << 5).contains(&sv) {
        1
    } else if (-(1 << 12)..3 << 12).contains(&sv) {
        2
    } else if (-(1 << 19)..3 << 19).contains(&sv) {
        3
    } else if (-(1 << 26)..3 << 26).contains(&sv) {
        4
    } else {
        5
    };
    for shift in (1..bytes).rev() {
        out.push(((v >> (7 * shift)) & 0x7f) as u8 | 0x80);
    }
    out.push((v & 0x7f) as u8);
}

/// Klipper's `msgblock_crc16_ccitt`.
fn crc16(bytes: &[u8]) -> u16 {
    let mut crc: u16 = 0xffff;
    for &byte in bytes {
        let mut data = byte ^ (crc & 0xff) as u8;
        data ^= data << 4;
        crc = ((u16::from(data) << 8) | (crc >> 8)) ^ u16::from(data >> 4) ^ (u16::from(data) << 3);
    }
    crc
}

/// A block around a message: length, sequence byte, the message, CRC, and sync.
pub(crate) fn frame_block(message: &[u8]) -> Vec<u8> {
    let mut block = vec![(message.len() + 5) as u8, 0x10];
    block.extend_from_slice(message);
    let crc = crc16(&block);
    block.extend_from_slice(&crc.to_be_bytes());
    block.push(0x7e);
    block
}

fn prefix(msgid: u32, oid: u32) -> Vec<u8> {
    let mut prefix = Vec::new();
    encode_int(&mut prefix, msgid);
    encode_int(&mut prefix, oid);
    prefix
}

/// `sensor_bulk_data oid=%c sequence=%hu data=%*s`, with the given msgid and oid bytes.
fn block_with(prefix: &[u8], sequence: u32, data: &[u8]) -> Vec<u8> {
    let mut message = prefix.to_vec();
    encode_int(&mut message, sequence);
    message.push(data.len() as u8);
    message.extend_from_slice(data);
    frame_block(&message)
}

fn block(sequence: u32, data: &[u8]) -> Vec<u8> {
    block_with(&prefix(MSGID, OID), sequence, data)
}

fn sample_bytes(samples: &[[i16; 3]]) -> Vec<u8> {
    samples.iter().flatten().flat_map(|value| value.to_le_bytes()).collect()
}

/// A frame as Python's `params` hold it.
struct Frame {
    sequence: u32,
    data: Vec<u8>,
}

impl Frame {
    fn block(&self) -> Vec<u8> {
        block(self.sequence, &self.data)
    }
}

/// `FixedFreqReader.pull_samples` and `LIS2DW._convert_samples`, as Python runs them, with its last chip clock.
fn reference(args: &DecodeArgs, frames: &[Frame]) -> (Vec<[f64; 4]>, i64) {
    let samples_per_block = i64::from(args.samples_per_block);
    let round = |value: f64| if args.round6 != 0 { round6_exact(value) } else { value };
    let mut out = Vec::new();
    let (mut seq, mut i) = (0i64, 0i64);
    for frame in frames {
        let mut seq_diff = (i64::from(frame.sequence) - args.last_sequence) & 0xffff;
        seq_diff -= (seq_diff & 0x8000) << 1;
        seq = args.last_sequence + seq_diff;
        let msg_cdiff = (seq * samples_per_block) as f64 - args.chip_base;
        for (index, sample) in frame.data.chunks_exact(6).enumerate() {
            i = index as i64;
            let ptime = args.time_base + (msg_cdiff + index as f64) * args.inv_freq;
            let raw: Vec<i16> = sample
                .chunks_exact(2)
                .map(|pair| i16::from_le_bytes([pair[0], pair[1]]))
                .collect();
            let value = |k: usize| round(f64::from(raw[args.axis_index[k] as usize]) * args.axis_scale[k]);
            out.push([round(ptime), value(0), value(1), value(2)]);
        }
    }
    (out, seq * samples_per_block + i)
}

/// A LIS2DW with `axes_map: y, z, -x`.
fn lis2dw_args(last_sequence: i64) -> DecodeArgs {
    DecodeArgs {
        last_sequence,
        samples_per_block: 8,
        bytes_per_sample: 6,
        time_base: 5000.123456789,
        chip_base: 12345.5,
        inv_freq: 1.0 / 1600.25,
        axis_index: [1, 2, 0],
        axis_scale: [LIS2DW_SCALE, LIS2DW_SCALE, -LIS2DW_SCALE],
        round6: 1,
    }
}

/// `clock_args`'s samples per block, more than a block's samples, so a frame's first time tells its sequence.
const CLOCK_SPB: i64 = 16;

/// Times that read as `seq * CLOCK_SPB + i` and raw values as they are.
fn clock_args(last_sequence: i64) -> DecodeArgs {
    DecodeArgs {
        last_sequence,
        samples_per_block: CLOCK_SPB as i32,
        bytes_per_sample: 6,
        time_base: 0.0,
        chip_base: 0.0,
        inv_freq: 1.0,
        axis_index: [0, 1, 2],
        axis_scale: [1.0; 3],
        round6: 0,
    }
}

fn assert_rows(got: &[[f64; 4]], want: &[[f64; 4]]) {
    assert_eq!(got.len(), want.len());
    for (row, (got, want)) in got.iter().zip(want).enumerate() {
        let got_bits = got.map(f64::to_bits);
        let want_bits = want.map(f64::to_bits);
        assert_eq!(got_bits, want_bits, "row {row}: {got:?} against {want:?}");
    }
}

/// Ring memory as Klippy would hold it.
struct TestRing {
    mem: Vec<u64>,
}

impl TestRing {
    fn new(slots: u32) -> Self {
        Self::with_prefix(slots, PREFIX_LEN)
    }

    fn with_prefix(slots: u32, prefix_len: u32) -> Self {
        let bytes = vo_bulk_ring_bytes(slots);
        let mut mem = vec![0u64; bytes / 8];
        let status = unsafe { vo_bulk_ring_init(mem.as_mut_ptr().cast(), bytes, slots, prefix_len) };
        assert_eq!(status, 0);
        Self { mem }
    }

    fn ptr(&mut self) -> *mut c_void {
        self.mem.as_mut_ptr().cast()
    }

    fn sink(&mut self, block: &[u8]) {
        unsafe { vo_bulk_ring_sink(self.ptr(), 1.5, block.as_ptr(), block.len() as i32) };
    }

    fn sink_all(&mut self, frames: &[Frame]) {
        for frame in frames {
            self.sink(&frame.block());
        }
    }

    fn pending(&mut self) -> u32 {
        unsafe { vo_bulk_ring_pending(self.ptr()) }
    }

    fn dropped(&mut self) -> u64 {
        unsafe { vo_bulk_ring_dropped(self.ptr()) }
    }

    fn clear(&mut self) {
        unsafe { vo_bulk_ring_clear(self.ptr()) };
    }

    fn decode(&mut self, args: &DecodeArgs, out_samples: u32) -> (DecodeResult, Vec<[f64; 4]>) {
        let mut out = vec![[f64::NAN; 4]; out_samples as usize];
        let mut result = DecodeResult {
            samples: u32::MAX,
            frames: u32::MAX,
            last_chip_clock: -1,
        };
        let status = unsafe { vo_bulk_decode(self.ptr(), args, out.as_mut_ptr().cast(), out_samples, &mut result) };
        assert_eq!(status, 0);
        out.truncate(result.samples as usize);
        (result, out)
    }
}

#[test]
fn structs_match_the_c_layout() {
    assert_eq!(size_of::<DecodeArgs>(), 88);
    assert_eq!(offset_of!(DecodeArgs, last_sequence), 0);
    assert_eq!(offset_of!(DecodeArgs, samples_per_block), 8);
    assert_eq!(offset_of!(DecodeArgs, bytes_per_sample), 12);
    assert_eq!(offset_of!(DecodeArgs, time_base), 16);
    assert_eq!(offset_of!(DecodeArgs, chip_base), 24);
    assert_eq!(offset_of!(DecodeArgs, inv_freq), 32);
    assert_eq!(offset_of!(DecodeArgs, axis_index), 40);
    assert_eq!(offset_of!(DecodeArgs, axis_scale), 56);
    assert_eq!(offset_of!(DecodeArgs, round6), 80);
    assert_eq!(size_of::<DecodeResult>(), 16);
    assert_eq!(offset_of!(DecodeResult, samples), 0);
    assert_eq!(offset_of!(DecodeResult, frames), 4);
    assert_eq!(offset_of!(DecodeResult, last_chip_clock), 8);
}

#[test]
fn ring_bytes() {
    assert_eq!(vo_bulk_ring_bytes(0), 0);
    assert_eq!(vo_bulk_ring_bytes(1), 128);
    assert_eq!(vo_bulk_ring_bytes(256), 64 + 256 * 64);
    assert_eq!(vo_bulk_ring_bytes(1 << 24), 64 + (64 << 24));
    assert_eq!(vo_bulk_ring_bytes((1 << 24) + 1), 0);
    assert_eq!(vo_bulk_ring_bytes(u32::MAX), 0);
}

#[test]
fn init_refuses_bad_arguments() {
    let bytes = vo_bulk_ring_bytes(4);
    let mut mem = vec![0u64; bytes / 8 + 1];
    let ring: *mut c_void = mem.as_mut_ptr().cast();
    let misaligned: *mut c_void = mem.as_mut_ptr().cast::<u8>().wrapping_add(4).cast();
    unsafe {
        assert_eq!(vo_bulk_ring_init(core::ptr::null_mut(), bytes, 4, 3), -1);
        assert_eq!(vo_bulk_ring_init(misaligned, bytes, 4, 3), -1);
        assert_eq!(vo_bulk_ring_init(ring, bytes - 1, 4, 3), -1);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 5, 3), -1);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 0, 3), -1);
        assert_eq!(vo_bulk_ring_init(ring, usize::MAX, (1 << 24) + 1, 3), -1);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 4, 0), -1);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 4, 9), -1);
        // Nothing above set the ring up.
        assert_eq!(vo_bulk_ring_pending(ring), 0);
        let one = block(1, &[]);
        vo_bulk_ring_sink(ring, 0.0, one.as_ptr(), one.len() as i32);
        assert_eq!(vo_bulk_ring_dropped(ring), 0);
        assert_eq!(vo_bulk_ring_pending(ring), 0);

        assert_eq!(vo_bulk_ring_init(ring, bytes, 4, 8), 0);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 4, 1), 0);
        assert_eq!(vo_bulk_ring_init(ring, bytes, 3, 3), 0);
    }
}

#[test]
fn vlq_matches_klipper() {
    let mut values: Vec<u32> = (0..=0x2_0000).collect();
    values.extend((0..=0xffffu32).map(|v| v as i16 as i32 as u32));
    for edge in [5, 12, 19, 26] {
        for base in [3i64 << edge, -(1i64 << edge)] {
            for delta in -2..=2 {
                values.push((base + delta) as i32 as u32);
            }
        }
    }
    values.extend([0x7fff_ffff, 0x8000_0000, 0xffff_ffff, 0xdead_beef]);
    for value in values {
        let mut bytes = Vec::new();
        encode_int(&mut bytes, value);
        bytes.push(0xaa);
        assert_eq!(parse_vlq(&bytes), Some((value, &[0xaa][..])), "{value:#x}");
        assert_eq!(
            parse_vlq(&bytes[..bytes.len() - 1]),
            Some((value, &[][..])),
            "{value:#x}"
        );
        if bytes.len() > 2 {
            assert_eq!(parse_vlq(&bytes[..bytes.len() - 2]), None, "{value:#x}");
        }
    }
    assert_eq!(parse_vlq(&[]), None);
}

/// Python's own results (Klipper 0.14's `pull_samples` and `_convert_samples` on CPython 3.15) for five frames read
/// against `last_sequence` 131070, with an `axes_map` of y, z, -x. The third frame has five samples and two bytes
/// more, the fourth is behind `last_sequence`, and the fifth is empty.
const PYTHON_FRAMES: &[(u16, &[u8])] = &[
    (
        0xfffe,
        &[
            0x00, 0x80, 0xff, 0x7f, 0x00, 0x00, 0xb8, 0x98, 0x16, 0xa5, 0x31, 0xb0, 0x3b, 0x3b, 0xb2, 0x9d, 0xec, 0xed,
            0x32, 0x93, 0x01, 0xac, 0x06, 0x5e, 0x1a, 0x56, 0xc4, 0xa3, 0x38, 0xfb, 0x71, 0xae, 0x5a, 0x59, 0x43, 0x9e,
            0x62, 0xbf, 0x4c, 0xf2, 0xac, 0x9f, 0x19, 0x4b, 0x63, 0x99, 0x31, 0xf1,
        ],
    ),
    (
        0xffff,
        &[
            0x00, 0x80, 0xff, 0x7f, 0x00, 0x00, 0x99, 0x56, 0xdb, 0xc9, 0x4f, 0xbc, 0xf1, 0x1d, 0x88, 0xdc, 0xc3, 0xb4,
            0x30, 0xe0, 0xaa, 0x3e, 0xe2, 0xb1, 0x25, 0xa0, 0x84, 0x9e, 0x73, 0xe9, 0x2a, 0x7e, 0xed, 0x5a, 0xd7, 0x20,
            0x63, 0x6e, 0x07, 0x68, 0x21, 0x39, 0x7b, 0x19, 0x31, 0xff, 0x0a, 0xdc,
        ],
    ),
    (
        0x0000,
        &[
            0xfa, 0xfc, 0xe8, 0xa9, 0xba, 0x19, 0x7f, 0x7d, 0xdc, 0x2f, 0xcd, 0x65, 0x6c, 0x13, 0x7a, 0xa5, 0x73, 0xbc,
            0x14, 0x56, 0x75, 0xd4, 0x21, 0x2f, 0xd0, 0xcd, 0x59, 0x7a, 0xe8, 0x57, 0x01, 0x02,
        ],
    ),
    (
        0xfffb,
        &[
            0x00, 0x80, 0xff, 0x7f, 0x00, 0x00, 0x24, 0x2e, 0x4a, 0x33, 0x4c, 0x7e, 0x93, 0x69, 0x34, 0xa3, 0xeb, 0xaf,
            0x35, 0x0a, 0xbd, 0x72, 0x47, 0xa1, 0x10, 0x9f, 0x84, 0x1e, 0x2b, 0x64, 0xb6, 0x11, 0x86, 0x45, 0xaa, 0x31,
            0x8d, 0x8b, 0x63, 0x6c, 0xff, 0x35, 0x0a, 0xd6, 0xf3, 0xbb, 0xc5, 0x7c,
        ],
    ),
    (0x0001, &[]),
];

/// (time, x, y, z) as bits.
const PYTHON_SAMPLES: &[[u64; 4]] = &[
    [
        0x4132d687200b7803,
        0x41032459e3e07a29,
        0x0000000000000000,
        0x410324802ce13f4b,
    ],
    [
        0x4132d68720346dc6,
        0xc0fb3151b3c0c1fd,
        0xc0f7def845f6ba06,
        0x40fee447586ca8a0,
    ],
    [
        0x4132d687205d6388,
        0xc0fd6738c0ef1349,
        0xc0d5a0fdd2b6f199,
        0xc0f1b74bcf893faf,
    ],
    [
        0x4132d6872086594b,
        0xc0f91f9ba8e71477,
        0x40fc1f67adeebb34,
        0x4100459ae426351e,
    ],
    [
        0x4132d68720af4f0e,
        0xc0fb966a78ad2568,
        0xc0b6e1a135a85879,
        0xc0f9c0d3106034f4,
    ],
    [
        0x4132d68720d83409,
        0x40fab9ad92a84381,
        0xc0fd3bda0e89656f,
        0x40f864f7c7314ca9,
    ],
    [
        0x4132d687210129cc,
        0xc0d06502c67168f9,
        0xc0fccfe02b8c75c5,
        0x40f353c2494f69cb,
    ],
    [
        0x4132d687212a1f8e,
        0xc0feb121d1f4f50a,
        0xc0d1b7986188b114,
        0xc0f6764076a93f29,
    ],
    [
        0x4132d68721531551,
        0x41032459e3e07a29,
        0x0000000000000000,
        0x410324802ce13f4b,
    ],
    [
        0x4132d687217c0b13,
        0xc0f031dd3ff79c84,
        0xc0f43f272177ea1c,
        0xc0f9e6cf7eb9e493,
    ],
    [
        0x4132d68721a500d6,
        0xc0e537b511be6e65,
        0xc0f68104fec2480f,
        0xc0e1e93f0dfdef85,
    ],
    [
        0x4132d68721cdf698,
        0x40f2be351ff0cbb0,
        0xc0f75d7552c7b891,
        0x40e307c96c9e236c,
    ],
    [
        0x4132d68721f6db94,
        0xc0fd2868fc5bd0e1,
        0xc0dafae1e74299d9,
        0x40fcabaf2937d1fe,
    ],
    [
        0x4132d687221fd157,
        0x40fb323769c23b79,
        0x40e3a51d6a0dbad4,
        0xc102de36263c74fb,
    ],
    [
        0x4132d6872248c719,
        0x40ff1d6846f26289,
        0x40f11660fa0f9097,
        0xc100822c61b43526,
    ],
    [
        0x4132d6872271bcdc,
        0xc08ef507485e3da3,
        0xc0e58314ca6eb91b,
        0xc0de7c30df7a4e7b,
    ],
    [
        0x4132d687229ab29e,
        0xc0f9c039ec5f394b,
        0x40dec79098288052,
        0x40acf02dc3dee782,
    ],
    [
        0x4132d68722c3a861,
        0x40eca137331e3a7e,
        0x40fe72eb3162ae4b,
        0xc102c4a3630014f9,
    ],
    [
        0x4132d68722ec9e23,
        0xc0fb1368ab7aa25e,
        0xc0f43462995ee137,
        0xc0d73c8e96787ce9,
    ],
    [
        0x4132d6872315831f,
        0xc0ea0c32c9107faa,
        0x40ec3159e618ce2d,
        0xc0f9bf07a45c358b,
    ],
    [
        0x4132d687233e78e2,
        0x41024c198be596c8,
        0x40fa4b028da4ce81,
        0x40ee05bf0663c750,
    ],
    [
        0x4132d6871c34b0e2,
        0x41032459e3e07a29,
        0x0000000000000000,
        0x410324802ce13f4b,
    ],
    [
        0x4132d6871c5d95dd,
        0x40eeae70afee6fb5,
        0x4102e34bd847f562,
        0xc0eb9a0150b5243a,
    ],
    [
        0x4132d6871c868ba0,
        0xc0fbc17c9912556d,
        0xc0f7f3e83227d029,
        0xc0ff93da2007dd44,
    ],
    [
        0x4132d6871caf8162,
        0x410128c60d3ae686,
        0xc0fc54f1c46c764b,
        0xc0c86c720945f9df,
    ],
    [
        0x4132d6871cd87725,
        0x40e2412ebacb4289,
        0x40fdf5e4cc3e3194,
        0x40fcfe8923f9a49c,
    ],
    [
        0x4132d6871d016ce8,
        0x40f4cb6e9cc100e7,
        0x40edb5962da76d98,
        0xc0d5308761ae70c1,
    ],
    [
        0x4132d6871d2a62aa,
        0x4100359a61006078,
        0x40f0267f93dd97f6,
        0x41016a46f3d4280b,
    ],
    [
        0x4132d6871d53586d,
        0xc0f45aab99b8023a,
        0x4102a8d258bef8cf,
        0x40e919ecd2d87f88,
    ],
];

#[test]
fn decodes_as_python_does() {
    let args = DecodeArgs {
        last_sequence: 131_070,
        time_base: f64::from_bits(0x4132_d687_1f9a_dd37),
        chip_base: f64::from_bits(0x412f_ffda_8000_0000),
        inv_freq: f64::from_bits(0x3f44_79aa_f927_ba11),
        ..lis2dw_args(0)
    };
    let mut ring = TestRing::new(8);
    for &(sequence, data) in PYTHON_FRAMES {
        ring.sink(&block(u32::from(sequence), data));
    }
    assert_eq!(ring.pending(), 5);
    let (result, rows) = ring.decode(&args, 64);
    assert_eq!(
        result,
        DecodeResult {
            samples: 29,
            frames: 5,
            last_chip_clock: 1_048_591
        }
    );
    let want: Vec<[f64; 4]> = PYTHON_SAMPLES.iter().map(|row| row.map(f64::from_bits)).collect();
    assert_rows(&rows, &want);
    assert_eq!(ring.pending(), 0);
    assert_eq!(ring.dropped(), 0);
}

fn random_frames(rng: &mut Rng, last_sequence: i64, count: usize) -> Vec<Frame> {
    (0..count)
        .map(|_| {
            let offset = (rng.next_u64() % 0x1_0000) as i64 - 0x8000;
            let sequence = ((last_sequence + offset) & 0xffff) as u32;
            let len = (rng.next_u64() % 50) as usize;
            let data = (0..len).map(|_| rng.next_u64() as u8).collect();
            Frame { sequence, data }
        })
        .collect()
}

#[test]
fn decodes_as_the_reference_does() {
    let mut rng = Rng(0x5eed);
    for round in 0..200 {
        let last_sequence = (rng.next_u64() % 10_000_000) as i64;
        let mut args = DecodeArgs {
            time_base: 1e5 + rng.within(1e6).abs(),
            chip_base: (rng.next_u64() % 100_000_000) as f64 + rng.within(1.0),
            inv_freq: 1.0 / (1600.0 + rng.within(3.0)),
            ..lis2dw_args(last_sequence)
        };
        if round % 3 == 1 {
            args.round6 = 0;
        }
        if round % 5 == 2 {
            args.axis_index = [2, 0, 1];
            args.axis_scale = [-LIS2DW_SCALE, LIS2DW_SCALE, -LIS2DW_SCALE];
        }
        let frames = random_frames(&mut rng, last_sequence, 1 + round % 20);
        let mut ring = TestRing::new(32);
        ring.sink_all(&frames);
        let (result, rows) = ring.decode(&args, 32 * 9);
        let (want, last_chip_clock) = reference(&args, &frames);
        assert_rows(&rows, &want);
        assert_eq!(result.frames as usize, frames.len());
        assert_eq!(result.samples as usize, want.len());
        assert_eq!(result.last_chip_clock, last_chip_clock);
    }
}

#[test]
fn unrounded_values_are_pythons_floats() {
    let args = DecodeArgs {
        round6: 0,
        ..lis2dw_args(70_000)
    };
    let frames = [Frame {
        sequence: 70_001 & 0xffff,
        data: sample_bytes(&[[1, -2, 3], [-32768, 32767, 0]]),
    }];
    let mut ring = TestRing::new(4);
    ring.sink_all(&frames);
    let (_, rows) = ring.decode(&args, 8);
    let (want, _) = reference(&args, &frames);
    assert_rows(&rows, &want);
    // y, z, -x
    assert_eq!(rows[0][1].to_bits(), (-2.0 * LIS2DW_SCALE).to_bits());
    assert_eq!(rows[0][2].to_bits(), (3.0 * LIS2DW_SCALE).to_bits());
    assert_eq!(rows[0][3].to_bits(), (-LIS2DW_SCALE).to_bits());
}

/// The sequences a decode with `clock_args` read.
fn sequences(rows: &[[f64; 4]]) -> Vec<i64> {
    rows.iter()
        .map(|row| row[0] as i64)
        .filter(|clock| clock % CLOCK_SPB == 0)
        .map(|clock| clock / CLOCK_SPB)
        .collect()
}

#[test]
fn sequences_wrap_and_go_back() {
    let one = sample_bytes(&[[0, 0, 0]]);
    let cases: &[(i64, &[u32], &[i64])] = &[
        (65_535, &[0xffff, 0x0000, 0x0001], &[65_535, 65_536, 65_537]),
        (100_000, &[(100_000 - 5) & 0xffff], &[99_995]),
        (100_000, &[(100_000 + 0x7fff) & 0xffff], &[100_000 + 0x7fff]),
        (100_000, &[(100_000 + 0x8000) & 0xffff], &[100_000 - 0x8000]),
        (3, &[0xfffe], &[-2]),
        (0, &[0], &[0]),
        // Python keeps `%hu` as a u32, and only its low 16 bits count.
        (65_536, &[0x1_0005], &[65_541]),
    ];
    for &(last_sequence, sent, read) in cases {
        let mut ring = TestRing::new(4);
        for &sequence in sent {
            ring.sink(&block(sequence, &one));
        }
        let (_, rows) = ring.decode(&clock_args(last_sequence), 16);
        assert_eq!(sequences(&rows), read, "last_sequence {last_sequence}");
    }
}

#[test]
fn partial_decode_takes_whole_frames() {
    let args = lis2dw_args(500);
    let mut rng = Rng(9);
    let frames: Vec<Frame> = (0..3)
        .map(|k| Frame {
            sequence: 500 + k,
            data: (0..48).map(|_| rng.next_u64() as u8).collect(),
        })
        .collect();
    let (want, _) = reference(&args, &frames);
    let mut ring = TestRing::new(4);
    ring.sink_all(&frames);

    let (result, first) = ring.decode(&args, 20);
    assert_eq!(
        result,
        DecodeResult {
            samples: 16,
            frames: 2,
            last_chip_clock: 501 * 8 + 7
        }
    );
    assert_eq!(ring.pending(), 1);

    let (result, none) = ring.decode(&args, 7);
    assert_eq!((result.samples, result.frames), (0, 0));
    assert!(none.is_empty());
    assert_eq!(ring.pending(), 1);

    let (result, last) = ring.decode(&args, 8);
    assert_eq!(
        result,
        DecodeResult {
            samples: 8,
            frames: 1,
            last_chip_clock: 502 * 8 + 7
        }
    );
    assert_eq!(ring.pending(), 0);
    assert_rows(&[first, last].concat(), &want);

    let (result, _) = ring.decode(&args, 0);
    assert_eq!((result.samples, result.frames), (0, 0));
}

#[test]
fn clear_and_pending() {
    let mut ring = TestRing::new(4);
    assert_eq!(ring.pending(), 0);
    for sequence in 1..=3 {
        ring.sink(&block(sequence, &sample_bytes(&[[1, 2, 3]])));
    }
    assert_eq!(ring.pending(), 3);
    ring.clear();
    assert_eq!(ring.pending(), 0);
    let (result, _) = ring.decode(&clock_args(0), 16);
    assert_eq!(result.frames, 0);
    ring.sink(&block(9, &sample_bytes(&[[1, 2, 3]])));
    assert_eq!(ring.pending(), 1);
    let (_, rows) = ring.decode(&clock_args(0), 16);
    assert_eq!(sequences(&rows), [9]);
    assert_eq!(ring.dropped(), 0);
}

#[test]
fn full_ring_drops_the_newest_frame() {
    let one = sample_bytes(&[[0, 0, 0]]);
    let mut ring = TestRing::new(2);
    for sequence in 1..=3 {
        ring.sink(&block(sequence, &one));
    }
    assert_eq!(ring.pending(), 2);
    assert_eq!(ring.dropped(), 1);
    let (_, rows) = ring.decode(&clock_args(0), 16);
    assert_eq!(sequences(&rows), [1, 2]);
    ring.sink(&block(4, &one));
    assert_eq!(ring.pending(), 1);
    assert_eq!(ring.dropped(), 1);
    let (_, rows) = ring.decode(&clock_args(0), 16);
    assert_eq!(sequences(&rows), [4]);
}

#[test]
fn positions_wrap() {
    let one = sample_bytes(&[[0, 0, 0]]);
    let mut ring = TestRing::new(3);
    let mut next = 0u32;
    for cycle in 0..60u32 {
        let count = cycle % 5;
        let sent: Vec<i64> = (0..count).map(|k| i64::from(next + k)).collect();
        for _ in 0..count {
            ring.sink(&block(next, &one));
            next += 1;
        }
        let kept = count.min(3);
        assert_eq!(ring.pending(), kept);
        let (result, rows) = ring.decode(&clock_args(i64::from(next)), 16);
        assert_eq!(result.frames, kept);
        assert_eq!(sequences(&rows), sent[..kept as usize]);
    }
    assert_eq!(ring.dropped(), 12);
}

#[test]
fn malformed_blocks_are_dropped() {
    let prefix = prefix(MSGID, OID);
    let with = |tail: &[u8]| frame_block(&[&prefix[..], tail].concat());
    let blocks = [
        Vec::new(),
        vec![4, 0x10, 0, 0],
        frame_block(&prefix[..2]),
        with(&[]),
        // The sequence runs into the trailer.
        with(&[0x81]),
        with(&[0x81, 0x82]),
        // No data length.
        with(&[0x05]),
        // Data shorter and longer than its length says.
        with(&[0x05, 6, 1, 2, 3]),
        with(&[0x05, 2, 1, 2, 3, 4]),
        // More data than a slot holds.
        with(&[&[0x05u8, 62][..], &[0u8; 62][..]].concat()),
    ];
    let mut ring = TestRing::new(4);
    for block in &blocks {
        ring.sink(block);
    }
    let good = block(5, &sample_bytes(&[[1, 2, 3]]));
    unsafe {
        vo_bulk_ring_sink(ring.ptr(), 0.0, core::ptr::null(), 10);
        vo_bulk_ring_sink(ring.ptr(), 0.0, good.as_ptr(), -1);
    }
    assert_eq!(ring.dropped(), blocks.len() as u64 + 2);
    assert_eq!(ring.pending(), 0);
    // A full block's 54 bytes, and an empty frame, still fit.
    ring.sink(&block(6, &[0; 54]));
    ring.sink(&block(7, &[]));
    ring.sink(&good);
    assert_eq!(ring.pending(), 3);
    let (result, rows) = ring.decode(&clock_args(5), 32);
    assert_eq!(
        result,
        DecodeResult {
            samples: 10,
            frames: 3,
            last_chip_clock: 5 * CLOCK_SPB
        }
    );
    assert_eq!(sequences(&rows), [6, 5]);
}

#[test]
fn other_prefix_lengths() {
    for prefix in [
        prefix(0x20, 1),
        prefix(0x1234, 0x77),
        vec![0x81, 0x82, 0x83, 0x04, 0x85, 0x86, 0x87, 0x08],
    ] {
        let mut ring = TestRing::with_prefix(2, prefix.len() as u32);
        ring.sink(&block_with(&prefix, 42, &sample_bytes(&[[7, 8, 9]])));
        let (result, rows) = ring.decode(&clock_args(40), 4);
        assert_eq!(result.frames, 1, "{prefix:?}");
        assert_eq!(rows, [[(42 * CLOCK_SPB) as f64, 7.0, 8.0, 9.0]]);
    }
}

#[test]
fn last_chip_clock_follows_python() {
    let samples = |count: usize| sample_bytes(&vec![[1, 1, 1]; count]);
    let cases: Vec<(Vec<Frame>, i64)> = vec![
        // The empty frame's sequence, and `i` from the frame before it.
        (
            vec![
                Frame {
                    sequence: 10,
                    data: samples(8),
                },
                Frame {
                    sequence: 11,
                    data: samples(3),
                },
                Frame {
                    sequence: 12,
                    data: Vec::new(),
                },
            ],
            12 * CLOCK_SPB + 2,
        ),
        // Only empty frames.
        (
            vec![
                Frame {
                    sequence: 10,
                    data: Vec::new(),
                },
                Frame {
                    sequence: 11,
                    data: Vec::new(),
                },
            ],
            11 * CLOCK_SPB,
        ),
        // A partial sample doesn't count.
        (
            vec![Frame {
                sequence: 10,
                data: [samples(5), vec![1, 2]].concat(),
            }],
            10 * CLOCK_SPB + 4,
        ),
        // A frame behind the last one.
        (
            vec![
                Frame {
                    sequence: 12,
                    data: samples(2),
                },
                Frame {
                    sequence: 9,
                    data: samples(6),
                },
            ],
            9 * CLOCK_SPB + 5,
        ),
    ];
    for (frames, last_chip_clock) in cases {
        let args = clock_args(10);
        let mut ring = TestRing::new(4);
        ring.sink_all(&frames);
        let (result, _) = ring.decode(&args, 64);
        assert_eq!(result.last_chip_clock, last_chip_clock);
        assert_eq!(reference(&args, &frames).1, last_chip_clock);
    }
}

#[test]
fn decode_refuses_bad_arguments() {
    let mut ring = TestRing::new(4);
    ring.sink(&block(1, &sample_bytes(&[[1, 2, 3]])));
    let mut out = vec![[0.0f64; 4]; 8];
    let out_ptr: *mut f64 = out.as_mut_ptr().cast();
    let sentinel = DecodeResult {
        samples: 77,
        frames: 77,
        last_chip_clock: 77,
    };
    let mut result = sentinel;
    let good = clock_args(0);
    let mut unset = vec![0u64; 64];
    let bad_args = [
        DecodeArgs {
            bytes_per_sample: 4,
            ..good
        },
        DecodeArgs {
            bytes_per_sample: 0,
            ..good
        },
        DecodeArgs {
            bytes_per_sample: -6,
            ..good
        },
        DecodeArgs {
            samples_per_block: 0,
            ..good
        },
        DecodeArgs {
            samples_per_block: -8,
            ..good
        },
        DecodeArgs {
            axis_index: [0, 1, 3],
            ..good
        },
        DecodeArgs {
            axis_index: [-1, 1, 2],
            ..good
        },
        DecodeArgs {
            last_sequence: i64::MAX,
            ..good
        },
        DecodeArgs {
            last_sequence: i64::MIN,
            ..good
        },
        DecodeArgs {
            last_sequence: 1 << 40,
            samples_per_block: i32::MAX,
            ..good
        },
    ];
    unsafe {
        for args in &bad_args {
            assert_eq!(
                vo_bulk_decode(ring.ptr(), args, out_ptr, 8, &mut result),
                -1,
                "{args:?}"
            );
        }
        assert_eq!(
            vo_bulk_decode(core::ptr::null_mut(), &good, out_ptr, 8, &mut result),
            -1
        );
        assert_eq!(
            vo_bulk_decode(unset.as_mut_ptr().cast(), &good, out_ptr, 8, &mut result),
            -1
        );
        let misaligned_ring = ring.ptr().cast::<u8>().wrapping_add(4).cast();
        assert_eq!(vo_bulk_decode(misaligned_ring, &good, out_ptr, 8, &mut result), -1);
        assert_eq!(
            vo_bulk_decode(ring.ptr(), core::ptr::null(), out_ptr, 8, &mut result),
            -1
        );
        assert_eq!(
            vo_bulk_decode(ring.ptr(), &good, core::ptr::null_mut(), 8, &mut result),
            -1
        );
        assert_eq!(vo_bulk_decode(ring.ptr(), &good, out_ptr, 8, core::ptr::null_mut()), -1);
        let misaligned_out = out_ptr.cast::<u8>().wrapping_add(4).cast();
        assert_eq!(vo_bulk_decode(ring.ptr(), &good, misaligned_out, 7, &mut result), -1);
    }
    assert_eq!(result, sentinel);
    assert_eq!(ring.pending(), 1);
    // A large `last_sequence` whose clocks fit is fine.
    let (result, _) = ring.decode(
        &DecodeArgs {
            last_sequence: 1 << 40,
            samples_per_block: 8,
            ..good
        },
        8,
    );
    assert_eq!(result.frames, 1);
}

#[test]
fn calls_on_no_ring_do_nothing() {
    let one = block(1, &[]);
    let mut unset = vec![0u64; 64];
    for ring in [core::ptr::null_mut(), unset.as_mut_ptr().cast::<c_void>()] {
        unsafe {
            vo_bulk_ring_sink(ring, 0.0, one.as_ptr(), one.len() as i32);
            vo_bulk_ring_clear(ring);
            assert_eq!(vo_bulk_ring_pending(ring), 0);
            assert_eq!(vo_bulk_ring_dropped(ring), 0);
        }
    }
    assert!(unset.iter().all(|&word| word == 0));
}

/// Shares the ring's address with the producer thread.
struct Shared(*mut c_void);

// SAFETY: the ring is made for one producer thread and one consumer thread.
unsafe impl Send for Shared {}

impl Shared {
    fn get(&self) -> *mut c_void {
        self.0
    }
}

#[test]
fn a_producer_and_a_consumer_thread_share_the_ring() {
    let total: u32 = 200_000;
    let mut ring = TestRing::new(64);
    let shared = Shared(ring.ptr());
    let producer = std::thread::spawn(move || {
        let ptr = shared.get();
        for k in 0..total {
            let data = sample_bytes(&[[(k & 0x7fff) as i16, ((k >> 15) & 0x7fff) as i16, 0]]);
            let block = block(k & 0xffff, &data);
            unsafe { vo_bulk_ring_sink(ptr, 0.0, block.as_ptr(), block.len() as i32) };
            if k.is_multiple_of(128) {
                std::thread::yield_now();
            }
        }
    });
    let args = clock_args(0);
    let mut received = Vec::new();
    loop {
        let done = producer.is_finished();
        let (_, rows) = ring.decode(&args, 64);
        received.extend(rows.iter().map(|row| (row[1] as u32) | ((row[2] as u32) << 15)));
        if done && ring.pending() == 0 {
            break;
        }
    }
    producer.join().unwrap();
    assert!(received.windows(2).all(|pair| pair[0] < pair[1]));
    assert!(!received.is_empty());
    assert_eq!(received.len() as u64 + ring.dropped(), u64::from(total));
}

#[test]
fn pack_live_writes_each_sample_as_python_struct_packs_it() {
    let mut rng = Rng(7);
    let rows: Vec<[f64; 4]> = (0..50)
        .map(|i| {
            [
                1000.0 + f64::from(i) / 1600.0,
                rng.within(2e5),
                rng.within(2e5),
                rng.within(1e-3),
            ]
        })
        .collect();
    let mut out = vec![0xaa_u8; rows.len() * LIVE_SAMPLE_BYTES + 3];
    let status = unsafe { vo_bulk_pack_live(rows.as_ptr().cast(), rows.len() as u64, out.as_mut_ptr()) };
    assert_eq!(status, 0);
    for (row, record) in rows.iter().zip(out.chunks_exact(LIVE_SAMPLE_BYTES)) {
        assert_eq!(f64::from_le_bytes(record[..8].try_into().unwrap()), row[0]);
        for axis in 0..3 {
            let bytes = &record[8 + 4 * axis..12 + 4 * axis];
            assert_eq!(f32::from_le_bytes(bytes.try_into().unwrap()), row[axis + 1] as f32);
        }
    }
    // Nothing past the last record.
    assert_eq!(&out[rows.len() * LIVE_SAMPLE_BYTES..], &[0xaa; 3]);
}

#[test]
fn pack_live_refuses_bad_arguments() {
    let rows = [[0.0_f64; 4]; 2];
    let mut out = [0_u8; 2 * LIVE_SAMPLE_BYTES];
    unsafe {
        assert_eq!(vo_bulk_pack_live(core::ptr::null(), 2, out.as_mut_ptr()), -1);
        assert_eq!(vo_bulk_pack_live(rows.as_ptr().cast(), 2, core::ptr::null_mut()), -1);
        let misaligned = rows.as_ptr().cast::<u8>().add(1).cast::<f64>();
        assert_eq!(vo_bulk_pack_live(misaligned, 1, out.as_mut_ptr()), -1);
        assert_eq!(vo_bulk_pack_live(rows.as_ptr().cast(), u64::MAX, out.as_mut_ptr()), -1);
        assert_eq!(vo_bulk_pack_live(rows.as_ptr().cast(), 0, out.as_mut_ptr()), 0);
    }
}
