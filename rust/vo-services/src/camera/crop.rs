//! Crops a camera's JPEG without decoding the picture: the camera's zoom.
//!
//! A baseline JPEG is a row of blocks (MCUs), each a run of Huffman codes. A crop on block edges keeps the codes of the
//! blocks inside it as they are, except each component's first coefficient, which is stored as the difference from the
//! block before and is written again for its new neighbour. Nothing is transformed or quantized, so the picture loses
//! nothing and a frame costs a small part of what decoding and encoding it would.

use std::sync::Arc;

/// Why a frame can't be cropped. The caller serves it whole.
#[derive(Debug, PartialEq, Eq)]
pub struct Unsupported(pub &'static str);

type Result<T> = std::result::Result<T, Unsupported>;

/// The part of the picture to keep, in pixels.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Area {
    pub x: usize,
    pub y: usize,
    pub width: usize,
    pub height: usize,
}

const LOOK: usize = 9;
/// How many bits [`Table::run`] reads at once.
const RUN: usize = 12;

/// A Huffman table to read codes with, and to write a first coefficient's size.
struct Table {
    /// By the next `LOOK` bits: the code's length and symbol, or 0 for a longer code.
    look: Vec<(u8, u8)>,
    /// For the coefficients after the first, by the next `RUN` bits: how many bits the whole codes and values in them
    /// take, how many coefficients those are, and whether the block ends there. No bits when not even one code fits.
    run: Vec<(u8, u8, bool)>,
    /// By length: the first code, and how far its symbol is from it. `end` is one past the last code.
    first: [i32; 17],
    end: [i32; 17],
    offset: [i32; 17],
    symbols: Vec<u8>,
    /// By symbol: the code and its length, 0 for one the table lacks.
    codes: Vec<(u16, u8)>,
}

impl Table {
    fn new(counts: &[u8], symbols: &[u8]) -> Result<Table> {
        let mut table = Table {
            look: vec![(0, 0); 1 << LOOK],
            run: Vec::new(),
            first: [0; 17],
            end: [0; 17],
            offset: [0; 17],
            symbols: symbols.to_vec(),
            codes: vec![(0, 0); 256],
        };
        let (mut code, mut index) = (0i32, 0usize);
        for length in 1..=16usize {
            let count = usize::from(counts[length - 1]);
            if code as usize + count > 1 << length {
                return Err(Unsupported("a Huffman table"));
            }
            table.first[length] = code;
            table.offset[length] = index as i32 - code;
            for _ in 0..count {
                let symbol = *symbols.get(index).ok_or(Unsupported("a Huffman table"))?;
                table.codes[usize::from(symbol)] = (code as u16, length as u8);
                if length <= LOOK {
                    let from = (code as usize) << (LOOK - length);
                    table.look[from..from + (1 << (LOOK - length))].fill((length as u8, symbol));
                }
                code += 1;
                index += 1;
            }
            table.end[length] = code;
            code <<= 1;
        }
        Ok(table)
    }

    /// With `run` filled in, for a table of coefficients after the first.
    fn with_runs(mut self) -> Table {
        self.run = (0..1usize << RUN)
            .map(|bits| {
                let (mut used, mut passed) = (0, 0);
                while used < RUN {
                    let (length, symbol) = self.look[((bits << used) & ((1 << RUN) - 1)) >> (RUN - LOOK)];
                    let total = usize::from(length) + usize::from(symbol & 15);
                    if length == 0 || used + total > RUN {
                        break;
                    }
                    used += total;
                    if symbol == 0 {
                        return (used as u8, passed, true);
                    }
                    passed += (symbol >> 4) + 1;
                }
                (used as u8, passed, false)
            })
            .collect();
        self
    }
}

/// Whether any of the eight bytes is 0xFF.
#[inline]
fn has_ff(bytes: u64) -> bool {
    let inverted = !bytes;
    inverted.wrapping_sub(0x0101_0101_0101_0101) & bytes & 0x8080_8080_8080_8080 != 0
}

/// Reads the scan's bits, without the zero stuffed after each 0xFF.
struct Bits<'a> {
    data: &'a [u8],
    at: usize,
    held: u64,
    count: u32,
}

impl Bits<'_> {
    #[inline]
    fn fill(&mut self) {
        if let Some(next) = self.data.get(self.at..self.at + 8) {
            let next = u64::from_be_bytes([next[0], next[1], next[2], next[3], next[4], next[5], next[6], next[7]]);
            // No byte of these is 0xFF, so none is stuffed and none a marker.
            if !has_ff(next) {
                let bytes = (64 - self.count) / 8;
                if bytes > 0 {
                    self.held |= next >> (64 - 8 * bytes) << (64 - 8 * bytes - self.count);
                    self.count += 8 * bytes;
                    self.at += bytes as usize;
                }
                return;
            }
        }
        while self.count <= 56 {
            let mut byte = 0;
            if let Some(&next) = self.data.get(self.at) {
                if next != 0xFF {
                    byte = next;
                    self.at += 1;
                } else if self.data.get(self.at + 1) == Some(&0) {
                    byte = next;
                    self.at += 2;
                }
                // At a marker the scan's part is over: zeros, as decoders read a cut-off picture.
            }
            self.held |= u64::from(byte) << (56 - self.count);
            self.count += 8;
        }
    }

    #[inline]
    fn take(&mut self, bits: u32) {
        self.held <<= bits;
        self.count -= bits;
    }

    /// The next symbol and its code's length, still in `held`.
    #[inline]
    fn symbol(&self, table: &Table) -> Result<(u32, u8)> {
        let (length, symbol) = table.look[(self.held >> (64 - LOOK)) as usize];
        if length != 0 {
            return Ok((u32::from(length), symbol));
        }
        for length in LOOK + 1..=16 {
            let code = (self.held >> (64 - length)) as i32;
            if code < table.end[length] && code >= table.first[length] {
                return Ok((length as u32, table.symbols[(code + table.offset[length]) as usize]));
            }
        }
        Err(Unsupported("a damaged frame"))
    }

    /// Go to the next restart marker, dropping what is left before it.
    fn restart(&mut self) -> Result<()> {
        self.held = 0;
        self.count = 0;
        loop {
            let rest = self.data.get(self.at..).unwrap_or_default();
            let ff = rest
                .iter()
                .position(|byte| *byte == 0xFF)
                .ok_or(Unsupported("a damaged frame"))?;
            let marker = *rest.get(ff + 1).ok_or(Unsupported("a damaged frame"))?;
            self.at += ff + if marker == 0xFF { 1 } else { 2 };
            if (0xD0..=0xD7).contains(&marker) {
                return Ok(());
            }
        }
    }
}

/// Writes the scan's bits, with a zero after each 0xFF.
struct Out<'a> {
    data: &'a mut Vec<u8>,
    held: u64,
    count: u32,
}

impl Out<'_> {
    #[inline]
    fn put(&mut self, bits: u64, length: u32) {
        self.held = (self.held << length) | bits;
        self.count += length;
        if self.count >= 32 {
            let bytes = (self.held >> (self.count - 32)) as u32;
            if !has_ff(u64::from(bytes)) {
                self.count -= 32;
                self.data.extend_from_slice(&bytes.to_be_bytes());
            }
        }
        while self.count >= 32 {
            self.byte();
        }
    }

    #[inline]
    fn byte(&mut self) {
        self.count -= 8;
        let byte = (self.held >> self.count) as u8;
        self.data.push(byte);
        if byte == 0xFF {
            self.data.push(0);
        }
    }

    fn end(&mut self) {
        let spare = (8 - self.count % 8) % 8;
        self.held = (self.held << spare) | ((1 << spare) - 1);
        self.count += spare;
        while self.count > 0 {
            self.byte();
        }
    }
}

struct Component {
    id: u8,
    h: usize,
    v: usize,
    dc: usize,
    ac: usize,
}

fn word(data: &[u8], at: usize) -> Result<usize> {
    match data.get(at..at + 2) {
        Some(bytes) => Ok(usize::from(bytes[0]) << 8 | usize::from(bytes[1])),
        None => Err(Unsupported("a damaged frame")),
    }
}

/// The picture's width and height.
pub fn size(jpeg: &[u8]) -> Option<(usize, usize)> {
    let mut at = 2;
    loop {
        let marker = *jpeg.get(at + 1)?;
        if marker == 0xFF {
            at += 1;
            continue;
        }
        if matches!(marker, 0xC0..=0xC2) {
            return Some((word(jpeg, at + 7).ok()?, word(jpeg, at + 5).ok()?));
        }
        if jpeg.get(at) != Some(&0xFF) || marker == 0xDA {
            return None;
        }
        at += 2 + word(jpeg, at + 2).ok()?;
    }
}

/// Tables by class (0 for first coefficients) and number.
type Numbered = Vec<(usize, usize, Arc<Table>)>;

/// Keeps the Huffman tables between frames, as a camera sends the same ones with each.
#[derive(Default)]
pub struct Cropper {
    known: Vec<(Vec<u8>, Numbered)>,
}

impl Cropper {
    /// The tables of one table segment, by class and number.
    fn tables(&mut self, body: &[u8]) -> Result<&[(usize, usize, Arc<Table>)]> {
        if let Some(index) = self.known.iter().position(|(bytes, _)| bytes == body) {
            return Ok(&self.known[index].1);
        }
        let (mut rest, mut tables) = (body, Vec::new());
        while !rest.is_empty() {
            let counts = rest.get(1..17).ok_or(Unsupported("a Huffman table"))?;
            let total: usize = counts.iter().map(|count| usize::from(*count)).sum();
            let symbols = rest.get(17..17 + total).ok_or(Unsupported("a Huffman table"))?;
            let (class, id) = (usize::from(rest[0] >> 4), usize::from(rest[0] & 15));
            if class > 1 || id > 3 {
                return Err(Unsupported("a Huffman table"));
            }
            let table = Table::new(counts, symbols)?;
            tables.push((class, id, Arc::new(if class == 1 { table.with_runs() } else { table })));
            rest = &rest[17 + total..];
        }
        // A camera with a new table for every frame would fill the memory.
        if self.known.len() >= 8 {
            self.known.clear();
        }
        self.known.push((body.to_vec(), tables));
        Ok(&self.known[self.known.len() - 1].1)
    }

    /// `jpeg` cut to the blocks that hold `area`, into `out`. The kept part starts and ends on block edges, so it can be
    /// up to a block larger than asked on each side, and never larger than the picture.
    pub fn crop(&mut self, jpeg: &[u8], area: Area, out: &mut Vec<u8>) -> Result<Area> {
        crop(self, jpeg, area, out)
    }
}

fn crop(cropper: &mut Cropper, jpeg: &[u8], area: Area, out: &mut Vec<u8>) -> Result<Area> {
    out.clear();
    if jpeg.get(..2) != Some(&[0xFF, 0xD8]) {
        return Err(Unsupported("not a JPEG"));
    }
    out.extend_from_slice(&[0xFF, 0xD8]);
    let mut tables: [[Option<Arc<Table>>; 4]; 2] = Default::default();
    let mut components: Vec<Component> = Vec::new();
    let (mut size, mut size_at, mut interval, mut at) = ((0, 0), 0, 0, 2);
    let scan = loop {
        if jpeg.get(at) != Some(&0xFF) {
            return Err(Unsupported("a damaged frame"));
        }
        let marker = *jpeg.get(at + 1).ok_or(Unsupported("a damaged frame"))?;
        if marker == 0xFF {
            at += 1;
            continue;
        }
        let end = at + 2 + word(jpeg, at + 2)?;
        let body = jpeg.get(at + 4..end).ok_or(Unsupported("a damaged frame"))?;
        match marker {
            0xC0 | 0xC1 => {
                if body.len() < 6 || body[0] != 8 || body.len() < 6 + 3 * usize::from(body[5]) {
                    return Err(Unsupported("this kind of JPEG"));
                }
                size = (word(body, 3)?, word(body, 1)?);
                size_at = out.len() + 5;
                components = body[6..6 + 3 * usize::from(body[5])]
                    .chunks(3)
                    .map(|c| Component {
                        id: c[0],
                        h: usize::from(c[1] >> 4),
                        v: usize::from(c[1] & 15),
                        dc: 0,
                        ac: 0,
                    })
                    .collect();
                if components
                    .iter()
                    .any(|c| !(1..=4).contains(&c.h) || !(1..=4).contains(&c.v))
                {
                    return Err(Unsupported("this kind of JPEG"));
                }
            }
            0xC2..=0xC3 | 0xC5..=0xC7 | 0xC9..=0xCF => return Err(Unsupported("this kind of JPEG")),
            0xC4 => {
                for (class, id, table) in cropper.tables(body)? {
                    tables[*class][*id] = Some(Arc::clone(table));
                }
            }
            0xDD => {
                interval = word(body, 0)?;
                // The kept blocks are one run, so they need no restarts.
                at = end;
                continue;
            }
            0xDA => {
                let count = usize::from(*body.first().ok_or(Unsupported("a damaged frame"))?);
                if count != components.len() || count == 0 || body.len() < 1 + 2 * count {
                    return Err(Unsupported("this kind of JPEG"));
                }
                for (component, pair) in components.iter_mut().zip(body[1..].chunks(2)) {
                    if component.id != pair[0] || pair[1] >> 4 > 3 || pair[1] & 15 > 3 {
                        return Err(Unsupported("this kind of JPEG"));
                    }
                    (component.dc, component.ac) = (usize::from(pair[1] >> 4), usize::from(pair[1] & 15));
                }
                out.extend_from_slice(&jpeg[at..end]);
                break end;
            }
            _ => {}
        }
        out.extend_from_slice(&jpeg[at..end]);
        at = end;
    };
    let (width, height) = size;
    if components.len() == 1 {
        // One component is stored block by block whatever its factors say.
        (components[0].h, components[0].v) = (1, 1);
    }
    let block_w = 8 * components.iter().map(|c| c.h).max().unwrap_or(1);
    let block_h = 8 * components.iter().map(|c| c.v).max().unwrap_or(1);
    if size_at == 0
        || area.width == 0
        || area.height == 0
        || area.x + area.width > width
        || area.y + area.height > height
    {
        return Err(Unsupported("an area outside the picture"));
    }
    let (left, right) = (area.x / block_w, (area.x + area.width).div_ceil(block_w));
    let (top, bottom) = (area.y / block_h, (area.y + area.height).div_ceil(block_h));
    let kept = Area {
        x: left * block_w,
        y: top * block_h,
        width: (right * block_w).min(width) - left * block_w,
        height: (bottom * block_h).min(height) - top * block_h,
    };
    out[size_at..size_at + 2].copy_from_slice(&(kept.height as u16).to_be_bytes());
    out[size_at + 2..size_at + 4].copy_from_slice(&(kept.width as u16).to_be_bytes());

    let blocks: Vec<(usize, &Table, &Table)> = components
        .iter()
        .enumerate()
        .map(|(index, c)| match (&tables[0][c.dc], &tables[1][c.ac]) {
            (Some(dc), Some(ac)) => Ok(std::iter::repeat_n((index, &**dc, &**ac), c.h * c.v)),
            _ => Err(Unsupported("a frame without its Huffman tables")),
        })
        .collect::<Result<Vec<_>>>()?
        .into_iter()
        .flatten()
        .collect();
    let mut bits = Bits {
        data: &jpeg[scan..],
        at: 0,
        held: 0,
        count: 0,
    };
    let mut out = Out {
        data: out,
        held: 0,
        count: 0,
    };
    let across = width.div_ceil(block_w);
    let (mut read, mut wrote) = ([0i32; 4], [0i32; 4]);
    let mut until = interval;
    // Where the camera restarts at the start of a row, the rows above the kept part are passed over unread.
    let mut first = 0;
    if interval != 0 && top > 0 && (across * top) % interval == 0 {
        for _ in 0..across * top / interval {
            bits.restart()?;
        }
        first = top;
    }
    for row in first..bottom {
        for column in 0..across {
            if interval != 0 {
                if until == 0 {
                    bits.restart()?;
                    read = [0; 4];
                    until = interval;
                }
                until -= 1;
            }
            let keep = row >= top && (left..right).contains(&column);
            for &(index, dc, ac) in &blocks {
                bits.fill();
                let (length, category) = bits.symbol(dc)?;
                bits.take(length);
                if category > 11 {
                    return Err(Unsupported("a damaged frame"));
                }
                if category > 0 {
                    let raw = (bits.held >> (64 - u32::from(category))) as i32;
                    bits.take(u32::from(category));
                    read[index] += if raw >> (category - 1) == 0 {
                        raw - (1 << category) + 1
                    } else {
                        raw
                    };
                }
                if keep {
                    let step = read[index] - wrote[index];
                    wrote[index] = read[index];
                    let category = 32 - step.unsigned_abs().leading_zeros();
                    let (code, length) = *dc.codes.get(category as usize).unwrap_or(&(0, 0));
                    if length == 0 {
                        return Err(Unsupported("a frame whose Huffman tables lack a code"));
                    }
                    let value = if step < 0 { step + (1 << category) - 1 } else { step };
                    out.put(u64::from(code) << category | value as u64, u32::from(length) + category);
                }
                let mut index = 1;
                while index < 64 {
                    if bits.count < 32 {
                        bits.fill();
                    }
                    let (used, passed, ended) = ac.run[(bits.held >> (64 - RUN)) as usize];
                    // Codes that reach the block's end are read one by one, as the next one may be another block's.
                    if used != 0 && index + usize::from(passed) < 64 {
                        if keep {
                            out.put(bits.held >> (64 - u32::from(used)), u32::from(used));
                        }
                        bits.take(u32::from(used));
                        if ended {
                            break;
                        }
                        index += usize::from(passed);
                        continue;
                    }
                    let (length, symbol) = bits.symbol(ac)?;
                    let total = length + u32::from(symbol & 15);
                    if keep {
                        out.put(bits.held >> (64 - total), total);
                    }
                    bits.take(total);
                    match symbol {
                        0 => break,
                        _ => index += usize::from(symbol >> 4) + 1,
                    }
                }
                if index > 64 {
                    return Err(Unsupported("a damaged frame"));
                }
            }
        }
    }
    out.end();
    out.data.extend_from_slice(&[0xFF, 0xD9]);
    Ok(kept)
}

#[cfg(test)]
mod tests {
    use super::*;
    use turbojpeg::{Compressor, Image, PixelFormat, Subsamp};

    /// A picture with flat parts, and noise, whose blocks have codes to their last coefficient.
    fn picture(width: usize, height: usize) -> Vec<u8> {
        let mut noise = 7u32;
        let mut pixels = Vec::new();
        for y in 0..height {
            for x in 0..width {
                noise = noise.wrapping_mul(1_103_515_245).wrapping_add(12345);
                let spread = if (x / 40 + y / 30) % 2 == 0 {
                    0
                } else {
                    (noise >> 16) as usize % 120
                };
                pixels.extend([x * 200 / width + spread / 3, y * 200 / height + spread / 4, spread].map(|v| v as u8));
            }
        }
        pixels
    }

    fn jpeg(width: usize, height: usize, sampling: Subsamp, quality: i32) -> Vec<u8> {
        let pixels = picture(width, height);
        let mut compressor = Compressor::new().unwrap();
        compressor.set_subsamp(sampling).unwrap();
        compressor.set_quality(quality).unwrap();
        let image = Image {
            pixels: &pixels[..],
            width,
            pitch: width * 3,
            height,
            format: PixelFormat::RGB,
        };
        compressor.compress_to_vec(image).unwrap()
    }

    /// The crop's pixels are the picture's, but for the columns and rows at its edge whose color a decoder blends with
    /// the block beside them.
    fn assert_same(whole: &[u8], cropped: &[u8], kept: Area) {
        let decode = |jpeg: &[u8]| turbojpeg::decompress(jpeg, PixelFormat::RGB).unwrap();
        let (whole, cropped) = (decode(whole), decode(cropped));
        assert_eq!((cropped.width, cropped.height), (kept.width, kept.height));
        for y in 2..kept.height - 2 {
            let from = (kept.y + y) * whole.pitch + (kept.x + 2) * 3;
            let at = y * cropped.pitch + 2 * 3;
            let length = (kept.width - 4) * 3;
            assert!(
                whole.pixels[from..from + length] == cropped.pixels[at..at + length],
                "row {y} of {kept:?}"
            );
        }
    }

    #[test]
    fn a_crop_keeps_the_pixels_as_they_are() {
        let areas = [
            (0, 0, 320, 240),
            (64, 48, 160, 128),
            (160, 112, 160, 128),
            (3, 5, 50, 40),
        ];
        for sampling in [Subsamp::Sub2x1, Subsamp::Sub2x2, Subsamp::None, Subsamp::Gray] {
            for quality in [40, 98] {
                let whole = jpeg(320, 240, sampling, quality);
                assert_eq!(size(&whole), Some((320, 240)));
                let mut cropper = Cropper::default();
                for (x, y, width, height) in areas {
                    let mut out = Vec::new();
                    let kept = cropper.crop(&whole, Area { x, y, width, height }, &mut out).unwrap();
                    assert!(kept.x <= x && kept.x + kept.width >= x + width, "{kept:?}");
                    assert!(kept.y <= y && kept.y + kept.height >= y + height, "{kept:?}");
                    assert_same(&whole, &out, kept);
                }
            }
        }
    }

    /// The Smart 5's camera restarts at each row of blocks.
    #[test]
    fn a_frame_with_restarts_is_cropped_from_any_row() {
        let whole = include_bytes!("testdata/restarts.jpg");
        for area in [(0, 0, 160, 120), (16, 32, 80, 64), (80, 56, 80, 64)] {
            let (mut out, (x, y, width, height)) = (Vec::new(), area);
            let kept = Cropper::default()
                .crop(whole, Area { x, y, width, height }, &mut out)
                .unwrap();
            assert_same(whole, &out, kept);
        }
    }

    #[test]
    fn a_damaged_frame_is_refused_and_never_panics() {
        let whole = jpeg(160, 120, Subsamp::Sub2x1, 80);
        let area = Area {
            x: 32,
            y: 32,
            width: 64,
            height: 64,
        };
        let (mut cropper, mut out) = (Cropper::default(), Vec::new());
        for length in 0..whole.len().min(1200) {
            let _ = cropper.crop(&whole[..length], area, &mut out);
        }
        let mut noise = 3u32;
        for _ in 0..4000 {
            let mut broken = whole.clone();
            for _ in 0..3 {
                noise = noise.wrapping_mul(1_103_515_245).wrapping_add(12345);
                let at = (noise >> 8) as usize % broken.len();
                broken[at] = (noise >> 3) as u8;
            }
            let _ = cropper.crop(&broken, area, &mut out);
            let _ = size(&broken);
        }
        assert!(cropper
            .crop(
                &whole,
                Area {
                    x: 0,
                    y: 0,
                    width: 161,
                    height: 120
                },
                &mut out
            )
            .is_err());
        assert!(cropper.crop(b"", area, &mut out).is_err());
    }
}
