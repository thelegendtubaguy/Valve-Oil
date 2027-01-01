//! Walks a tag at a reader. It selects it, opens it with the keys its maker uses, reads what it holds, and writes it.
//!
//! The walk is the same for the Box's readers and a USB reader. It asks for one exchange at a time (`Op`) through a
//! `Port` and goes on when the answer is there, so nothing waits in it. Klippy's timer or the serial thread runs it.

use core::cell::Cell;
use core::ffi::{c_char, CStr};
use core::future::Future;
use core::pin::Pin;
use core::ptr;
use core::task::{Context, Poll};

use super::ident::Ident;
use super::layout::{self, Block, Decoded, Key, Layout, BAMBU_BLOCKS, SNAPMAKER_BLOCKS};
use super::text::Text;

/// One exchange, or something only Klippy can do.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Op {
    /// Wake a tag, halted or not, and select it.
    Select,
    /// Log in to a MIFARE Classic block's sector with key A or, with `second`, key B.
    Login {
        block: u8,
        key: Key,
        second: bool,
        uid: [u8; 4],
    },
    /// Read 16 bytes from a MIFARE Classic block, or from a Type 2 page on.
    Read { block: u8 },
    /// Ask an NTAG for its version, which leaves it active.
    Version,
    /// Send a write command or its data.
    Write { len: u8, frame: [u8; 18] },
    /// QIDI's own read, all that QIDI's Box firmware has.
    QidiRead,
    /// Go on after so many seconds.
    Wait(f64),
    /// Klippy looks at what was read and answers.
    Tell(i32),
}

/// An exchange's answer. `status` is the reader's, 1 for an exchange without an error.
#[derive(Clone, Copy, Debug)]
pub struct Answer {
    pub status: u8,
    pub error: u8,
    pub logged_in: bool,
    pub bits: u16,
    pub len: u8,
    pub data: [u8; 44],
}

/// `status` of a select when the reader doesn't answer the Box.
pub const NOT_RESPONDING: u8 = 2;
/// `status` when no answer came at all.
pub const NO_ANSWER: u8 = 3;

impl Answer {
    pub const NONE: Self = Self {
        status: NO_ANSWER,
        error: 0,
        logged_in: false,
        bits: 0,
        len: 0,
        data: [0; 44],
    };

    pub fn bytes(&self) -> &[u8] {
        self.data.get(..usize::from(self.len)).unwrap_or(&[])
    }

    fn sixteen(&self) -> Option<Block> {
        if self.status == 1 {
            self.bytes().first_chunk().copied()
        } else {
            None
        }
    }
}

/// Where a walk leaves its next exchange and finds the answer.
pub struct Port {
    pub op: Cell<Option<Op>>,
    pub answer: Cell<Option<Answer>>,
    pub now: Cell<f64>,
    /// An exchange went unanswered, so the ones after it aren't sent.
    pub gone: Cell<bool>,
    /// The walk before left its tag active, which makes it miss the next wake-up.
    pub active: Cell<bool>,
}

impl Port {
    pub const fn new() -> Self {
        Self {
            op: Cell::new(None),
            answer: Cell::new(None),
            now: Cell::new(0.0),
            gone: Cell::new(false),
            active: Cell::new(false),
        }
    }

    pub async fn run(&self, op: Op) -> Answer {
        if self.gone.get() && !matches!(op, Op::Wait(_) | Op::Tell(_)) {
            return Answer::NONE;
        }
        self.op.set(Some(op));
        let answer = Exchange(self).await;
        if answer.status == NO_ANSWER {
            self.gone.set(true);
        }
        answer
    }
}

struct Exchange<'a>(&'a Port);

impl Future for Exchange<'_> {
    type Output = Answer;

    fn poll(self: Pin<&mut Self>, _: &mut Context<'_>) -> Poll<Answer> {
        self.0.answer.take().map_or(Poll::Pending, Poll::Ready)
    }
}

/// What kind of tag it is, `TAGS` in `box_rfid.py`.
pub const MIFARE_CLASSIC: i32 = 1;
pub const TYPE2: i32 = 2;
pub const OTHER: i32 = 3;

/// What `Shared::memory` holds of a tag, `HELD` in `box_rfid.py`.
pub const HELD_AREA: i32 = 1;
pub const HELD_BLOCK: i32 = 2;
pub const HELD_PAGES: i32 = 3;
pub const HELD_BAMBU: i32 = 4;
pub const HELD_SNAPMAKER: i32 = 5;
pub const HELD_SECTORS: i32 = 6;

/// What a walk found, `struct vo_tag`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Tag {
    /// 0 for no tag, 1 for one, 2 when the reader doesn't answer.
    pub status: i32,
    pub kind: i32,
    pub layout: Layout,
    /// The page a read failed at, or -1.
    pub page: i32,
    /// The tag is new, and may be written.
    pub blank: i32,
    /// `block` is a QIDI block the tag holds.
    pub has_block: i32,
    /// What the tag's data in memory is, and how much of it.
    pub held: i32,
    pub held_len: u32,
    /// The tag by a hash of its UID.
    pub id: u32,
    pub uid_len: u32,
    pub sak: u8,
    pub uid: [u8; 10],
    pub ident: [u8; 20],
    pub block: Block,
    /// The filament name after a QIDI block, or empty.
    pub name: Text,
    pub decoded: Decoded,
}

impl Tag {
    pub const NONE: Self = Self {
        status: 0,
        kind: 0,
        layout: Layout::None,
        page: -1,
        blank: 0,
        has_block: 0,
        held: 0,
        held_len: 0,
        id: 0,
        uid_len: 0,
        sak: 0,
        uid: [0; 10],
        ident: [0; 20],
        block: [0; 16],
        name: Text::EMPTY,
        decoded: Decoded::EMPTY,
    };

    fn found(ident: &Ident) -> Self {
        let (uid, uid_len) = ident.uid();
        let sak = ident.sak();
        let kind = match sak {
            _ if sak & 0x08 != 0 => MIFARE_CLASSIC,
            _ if sak & 0x7f != 0 => OTHER,
            _ => TYPE2,
        };
        Self {
            status: 1,
            kind,
            id: ident.id(),
            uid_len: uid_len as u32,
            sak,
            uid,
            ident: ident.0,
            ..Self::NONE
        }
    }

    pub fn is_tag(&self) -> bool {
        self.status == 1
    }

    fn with(self, layout: Layout) -> Self {
        Self { layout, ..self }
    }

    fn vendor(self, layout: Layout, decoded: Decoded) -> Self {
        Self {
            layout,
            decoded,
            ..self
        }
    }

    fn qidi(self, area: &[u8; 48]) -> Self {
        let (block, field) = split_area(area);
        Self {
            layout: Layout::Qidi,
            block,
            has_block: 1,
            name: layout::name(&field).map_or(Text::EMPTY, |name| Text::of(&[name])),
            ..self
        }
    }

    fn holding(self, held: i32, len: usize) -> Self {
        Self {
            held,
            held_len: len as u32,
            ..self
        }
    }
}

/// MIFARE blocks 4 to 6, or Type 2 pages 4 to 15, as a QIDI block and the name after it.
fn split_area(area: &[u8; 48]) -> (Block, [u8; 32]) {
    (
        core::array::from_fn(|i| area[i]),
        core::array::from_fn(|i| area[16 + i]),
    )
}

fn is_zero(bytes: &[u8]) -> bool {
    bytes.iter().all(|&byte| byte == 0)
}

/// What a tag's data is read into: an NTAG216's pages, or a MIFARE Classic 1K's blocks.
pub const MEMORY: usize = 1024;
pub type Memory = [u8; MEMORY];

const DEFAULT_KEY: Key = [0xff; 6];
const MAD_KEY: Key = [0xa0, 0xa1, 0xa2, 0xa3, 0xa4, 0xa5];
const NDEF_KEY: Key = [0xd3, 0xf7, 0xd3, 0xf7, 0xd3, 0xf7];
/// Sector 1's on blank tags, and on some of QIDI's.
const QIDI_KEYS: [Key; 2] = [DEFAULT_KEY, NDEF_KEY];

/// Pages 4 to 35, which hold all the vendors' data but a longer OpenSpool record.
const PAGES: usize = 32;
/// Bytes from page 4 to the end of an NTAG216's user memory.
const USER_BYTES: usize = 888;
/// A QIDI block and the name after it.
pub const AREA: usize = 48;
/// An empty NDEF message, page 4's of a new NTAG.
const EMPTY_MESSAGE: [u8; 4] = [0x03, 0x00, 0xfe, 0x00];

/// An NTAG213's, 215's, and 216's size byte in GET_VERSION, its number, its pages, and its CFG0 page.
const NTAGS: [(u8, i32, usize, u8); 3] = [(0x0f, 213, 45, 0x29), (0x11, 215, 135, 0x83), (0x13, 216, 231, 0xe3)];

/// Why a keyed read gave nothing.
enum Missed {
    /// No key opens its first sector.
    Locked,
    /// The tag left the reader.
    Lost,
}

/// One tag at one reader.
#[derive(Clone, Copy)]
pub struct Card<'a>(pub &'a Port);

impl Card<'_> {
    async fn select(self) -> Result<Ident, u8> {
        let answer = self.0.run(Op::Select).await;
        self.0.active.set(answer.status == 1);
        match answer.bytes().first_chunk() {
            Some(&ident) if answer.status == 1 => Ok(Ident(ident)),
            _ => Err(match answer.status {
                NO_ANSWER => NOT_RESPONDING,
                1 => 0,
                status => status,
            }),
        }
    }

    /// Selects the tag again. A tag left active, by a login or a read, drops the first wake-up to idle and answers the
    /// second. One left idle answers the first.
    pub async fn reselect(self) -> Result<Ident, u8> {
        match self.select().await {
            Err(_) => self.select().await,
            found => found,
        }
    }

    /// The select a walk starts with. The walk before may have left its tag active, and a tag turning past the reader
    /// is there for only a few looks, so none is lost on it (Plus 5, 2026-12-26).
    async fn first_select(self) -> Result<Ident, u8> {
        if self.0.active.get() {
            self.reselect().await
        } else {
            self.select().await
        }
    }

    /// The tag at the reader, if any.
    pub async fn look(self, twice: bool) -> Tag {
        let found = if twice {
            self.reselect().await
        } else {
            self.select().await
        };
        found.map_or_else(
            |status| Tag {
                status: i32::from(status),
                ..Tag::NONE
            },
            |ident| Tag::found(&ident),
        )
    }

    /// QIDI's own read: a tag with the block it gives, which is zeros for one it can't read.
    pub async fn qidi_read(self) -> Tag {
        let answer = self.0.run(Op::QidiRead).await;
        let block = answer.sixteen();
        Tag {
            status: i32::from(answer.status.min(NOT_RESPONDING)),
            layout: if block.is_some() { Layout::Qidi } else { Layout::None },
            has_block: i32::from(block.is_some()),
            block: block.unwrap_or([0; 16]),
            ..Tag::NONE
        }
    }

    async fn login(self, ident: &Ident, block: u8, key: Key, second: bool) -> bool {
        let uid = ident.login_uid();
        let answer = self
            .0
            .run(Op::Login {
                block,
                key,
                second,
                uid,
            })
            .await;
        answer.status == 1 && answer.logged_in
    }

    async fn read(self, block: u8) -> Option<Block> {
        self.0.run(Op::Read { block }).await.sixteen()
    }

    /// Opens a block's sector with the first of `keys` that does. The first goes to the tag as it is. A refused login
    /// leaves the tag idle, so it is selected again for each one after.
    async fn open(self, ident: Ident, block: u8, keys: &[Key]) -> Option<Ident> {
        let mut ident = ident;
        for (attempt, &key) in keys.iter().enumerate() {
            if attempt > 0 {
                ident = self.select().await.ok()?;
            }
            if self.login(&ident, block, key, false).await {
                return Some(ident);
            }
        }
        None
    }

    /// Blocks 4 to 6 of the open sector.
    async fn area(self) -> Option<[u8; AREA]> {
        let mut area = [0; AREA];
        for (block, into) in (4..).zip(area.as_chunks_mut::<16>().0) {
            *into = self.read(block).await?;
        }
        Some(area)
    }

    /// Blocks 4 to 6 of a tag that opens with Creality's key from its UID, as key A or key B.
    async fn creality_area(self, ident: &Ident) -> Option<[u8; AREA]> {
        let (uid, len) = ident.uid();
        let key = layout::creality_key(uid.get(..len)?);
        for second in [false, true] {
            let ident = self.reselect().await.ok()?;
            if self.login(&ident, 4, key, second).await {
                return self.area().await;
            }
        }
        None
    }

    /// `N` blocks whose sectors open with keys from the tag's UID. Each key is tried again from a fresh select, in case
    /// the reader can't switch sectors while logged in, and `spare` after it, as for copies on blank tags.
    async fn keyed_blocks<const N: usize>(
        self,
        ident: Ident,
        blocks: [u8; N],
        key: impl Fn(usize) -> Key,
        spare: Option<Key>,
    ) -> Result<[Block; N], Missed> {
        let (mut ident, mut sector, mut out) = (ident, None, [[0; 16]; N]);
        for (&block, into) in blocks.iter().zip(&mut out) {
            let its = usize::from(block / 4);
            if sector != Some(its) {
                let key = key(its);
                let keys = [key, key, spare.unwrap_or(key)];
                let tried = if spare.is_some() { &keys[..] } else { &keys[..2] };
                ident = match self.open(ident, block, tried).await {
                    Some(ident) => ident,
                    None if sector.is_some() => return Err(Missed::Lost),
                    None => return Err(Missed::Locked),
                };
                sector = Some(its);
            }
            *into = self.read(block).await.ok_or(Missed::Lost)?;
        }
        Ok(out)
    }

    /// Reads `into`, in whole reads of four pages, from page `first` on. The page a read failed at.
    async fn pages(self, first: usize, into: &mut [u8]) -> Result<(), u8> {
        for (i, chunk) in into.chunks_mut(16).enumerate() {
            let page = u8::try_from(first + 4 * i).unwrap_or(u8::MAX);
            let data = self.read(page).await.ok_or(page)?;
            for (into, byte) in chunk.iter_mut().zip(data) {
                *into = byte;
            }
        }
        Ok(())
    }

    /// Reads on from what `user` has, `len` bytes from page 4 on, to the end of its JSON message, if it holds one that
    /// runs past. How much it has then.
    async fn rest(self, user: &mut [u8], len: usize) -> Result<usize, u8> {
        let end = user
            .get(..len)
            .and_then(layout::json_end)
            .unwrap_or(0)
            .min(USER_BYTES)
            .next_multiple_of(4)
            .min(user.len());
        match user.get_mut(len..end) {
            Some(more) if !more.is_empty() => {
                self.pages(4 + len / 4, more).await?;
                Ok(end)
            }
            _ => Ok(len),
        }
    }

    /// Selects the tag and reads it as its type needs.
    pub async fn read_tag(self, memory: &mut Memory) -> Tag {
        let ident = match self.first_select().await {
            Ok(ident) => ident,
            Err(status) => {
                return Tag {
                    status: i32::from(status),
                    ..Tag::NONE
                }
            }
        };
        let tag = Tag::found(&ident);
        match tag.kind {
            MIFARE_CLASSIC => self.read_classic(ident, tag, memory).await,
            TYPE2 => self.read_type2(tag, memory).await,
            _ => tag.with(Layout::Unsupported),
        }
    }

    async fn read_classic(self, ident: Ident, tag: Tag, memory: &mut Memory) -> Tag {
        let failed = tag.with(Layout::ReadFailed);
        let (mut ident, mut block, mut blank) = (ident, None, false);
        let area = if let Some(opened) = self.open(ident, 4, &QIDI_KEYS).await {
            ident = opened;
            let area = self.area().await;
            if let Some(area) = &area {
                let (first, _) = split_area(area);
                if layout::is_qidi(&first) && !layout::is_text(&first) {
                    return tag.qidi(area);
                }
                (block, blank) = (Some(first), is_zero(area));
            }
            // A copy of a Creality tag has the default key.
            area
        } else {
            let area = self.creality_area(&ident).await;
            if area.is_none() {
                // The refused login left the tag idle.
                ident = match self.reselect().await {
                    Ok(ident) => ident,
                    Err(_) => return failed,
                };
            }
            area
        };
        if let Some(area) = &area {
            if let Some(decoded) = layout::creality(area) {
                keep(memory, area);
                return tag.vendor(Layout::Creality, decoded).holding(HELD_AREA, AREA);
            }
            if block.is_none() {
                ident = match self.reselect().await {
                    Ok(ident) => ident,
                    Err(_) => return failed,
                };
            }
        }
        let uid = ident.login_uid();
        let bambu = self
            .keyed_blocks(
                ident,
                BAMBU_BLOCKS,
                |sector| layout::bambu_key(uid, sector),
                Some(DEFAULT_KEY),
            )
            .await;
        let unknown = |memory: &mut Memory, block: &Block| {
            keep(memory, block);
            let unknown = tag.with(Layout::Unknown).holding(HELD_BLOCK, 16);
            Tag {
                blank: i32::from(blank),
                ..unknown
            }
        };
        match (bambu, block) {
            (Err(Missed::Lost), _) => return failed,
            (Ok(blocks), _) => {
                if let Some(decoded) = layout::bambu(&blocks) {
                    keep(memory, blocks.as_flattened());
                    return tag.vendor(Layout::Bambu, decoded).holding(HELD_BAMBU, 80);
                }
                return unknown(memory, &block.unwrap_or(blocks[2]));
            }
            (Err(Missed::Locked), Some(block)) => return unknown(memory, &block),
            (Err(Missed::Locked), None) => (),
        }
        // No key of QIDI's, Creality's, or Bambu Lab's opens it. A Snapmaker tag has keys of its own.
        let Ok(ident) = self.reselect().await else {
            return failed;
        };
        let uid = ident.first_uid();
        let snapmaker = self
            .keyed_blocks(
                ident,
                SNAPMAKER_BLOCKS,
                |sector| layout::snapmaker_key(uid, sector),
                None,
            )
            .await;
        match snapmaker {
            Err(Missed::Lost) => failed,
            Err(Missed::Locked) => tag.with(Layout::Locked),
            Ok(blocks) => match layout::snapmaker(&blocks) {
                Some(decoded) => {
                    keep(memory, blocks.as_flattened());
                    tag.vendor(Layout::Snapmaker, decoded).holding(HELD_SNAPMAKER, 48)
                }
                None => unknown(memory, &blocks[1]),
            },
        }
    }

    async fn read_type2(self, tag: Tag, memory: &mut Memory) -> Tag {
        let read = match self.pages(4, &mut memory[..4 * PAGES]).await {
            Ok(()) => self.rest(memory, 4 * PAGES).await,
            Err(page) => Err(page),
        };
        let len = match read {
            Ok(len) => len,
            Err(page) => {
                return Tag {
                    page: i32::from(page),
                    ..tag.with(Layout::ReadFailed)
                }
            }
        };
        let user = memory.get(..len).unwrap_or(memory);
        let tag = tag.holding(HELD_PAGES, len);
        if let Some((layout, decoded)) = layout::type2(user) {
            return tag.vendor(layout, decoded);
        }
        match user.first_chunk::<AREA>() {
            Some(area) if layout::is_qidi(&split_area(area).0) => tag.qidi(area),
            _ => Tag {
                blank: i32::from(layout::is_blank(user)),
                ..tag.with(Layout::Unknown)
            },
        }
    }

    async fn ntag(self) -> (Answer, Option<(i32, usize, u8)>) {
        let answer = self.0.run(Op::Version).await;
        let known = match answer.bytes() {
            &[_, _, _, _, _, _, size, _, ..] if answer.status == 1 => NTAGS
                .iter()
                .find(|ntag| ntag.0 == size)
                .map(|&(_, number, pages, config)| (number, pages, config)),
            _ => None,
        };
        (answer, known)
    }

    /// What the selected tag holds, and whether `size` bytes from MIFARE block 4 or page 4 on may be written to it,
    /// an OpenSpool record with `openspool`. It leaves the tag in any state.
    pub async fn inspect(self, ident: Ident, size: usize, openspool: bool, memory: &mut Memory) -> (Tag, Check) {
        let tag = Tag::found(&ident);
        match tag.kind {
            MIFARE_CLASSIC => self.inspect_classic(ident, tag, openspool, memory).await,
            TYPE2 => self.inspect_type2(tag, size, openspool, memory).await,
            _ => (
                tag.with(Layout::Unsupported),
                Check::refused(c"not a MIFARE Classic or NFC Type 2 tag"),
            ),
        }
    }

    async fn inspect_classic(self, ident: Ident, tag: Tag, openspool: bool, memory: &mut Memory) -> (Tag, Check) {
        if openspool {
            let check = Check::refused(c"is a MIFARE Classic tag; OpenSpool needs an NTAG215 or NTAG216");
            return (tag.with(Layout::Unsupported), Check { no_room: 1, ..check });
        }
        if self.open(ident, 4, &QIDI_KEYS).await.is_none() {
            if let Some(decoded) = self.creality_area(&ident).await.as_ref().and_then(layout::creality) {
                return (tag.vendor(Layout::Creality, decoded), Check::refused(c"holds %s data"));
            }
            for (layout, key, why) in [
                (
                    Layout::Bambu,
                    layout::bambu_key(ident.login_uid(), 1),
                    c"a Bambu Lab tag",
                ),
                (
                    Layout::Snapmaker,
                    layout::snapmaker_key(ident.first_uid(), 1),
                    c"holds Snapmaker data",
                ),
            ] {
                if let Ok(ident) = self.reselect().await {
                    if self.login(&ident, 4, key, false).await {
                        return (tag.with(layout), Check::refused(why));
                    }
                }
            }
            let check = Check::refused(c"locked: the default key doesn't open it");
            return (tag.with(Layout::Locked), check);
        }
        let Some(area) = self.area().await else {
            return (tag.with(Layout::ReadFailed), Check::refused(c"the tag left the field"));
        };
        if layout::is_text(&split_area(&area).0) {
            let check = Check::refused(c"a copy of a Bambu Lab tag");
            return (tag.with(Layout::Bambu), check);
        }
        if let Some(decoded) = layout::creality(&area) {
            return (tag.vendor(Layout::Creality, decoded), Check::refused(c"holds %s data"));
        }
        classify(tag, &area, is_zero(&area), memory)
    }

    async fn inspect_type2(self, tag: Tag, size: usize, openspool: bool, memory: &mut Memory) -> (Tag, Check) {
        let (_, ntag) = self.ntag().await;
        let chip = ntag.map_or(0, |(number, _, _)| number);
        let failed = |why, number: u8| {
            let check = Check {
                chip,
                number: i32::from(number),
                ..Check::refused(why)
            };
            (tag.with(Layout::ReadFailed), check)
        };
        if self.reselect().await.is_err() {
            return failed(c"the tag left the field (select after GET_VERSION)", 0);
        }
        const LEFT: &CStr = c"the tag left the field (read of page %d)";
        let mut head = [0; 16];
        let mut config = None;
        let read = async {
            self.pages(0, &mut head).await?;
            self.pages(4, &mut memory[..4 * PAGES]).await?;
            let len = self.rest(memory, 4 * PAGES).await?;
            if let Some((_, _, page)) = ntag {
                // The dynamic lock bytes, CFG0, whose last byte is the first page a password guards, CFG1, and PWD.
                config = Some(self.read(page - 1).await.ok_or(page - 1)?);
            }
            Ok::<usize, u8>(len)
        }
        .await;
        let len = match read {
            Ok(len) => len,
            Err(page) => return failed(LEFT, page),
        };
        let user = memory.get(..len).unwrap_or(memory);
        let decoded = layout::type2(user);
        let vendor = |layout, decoded| {
            let check = if layout == Layout::Openspool {
                Check::ALLOWED
            } else {
                Check::refused(c"holds %s data")
            };
            (tag.vendor(layout, decoded), Check { chip, ..check })
        };
        if let Some((layout, decoded)) = decoded {
            if layout != Layout::Openspool {
                return vendor(layout, decoded);
            }
        }
        let locked = |why, number: u8| {
            let check = Check {
                chip,
                number: i32::from(number),
                ..Check::refused(why)
            };
            (tag.with(Layout::Locked), check)
        };
        if head[10] & 0xf0 != 0 || head[11] != 0 {
            return locked(c"lock bits are set on pages 4-15", 0);
        }
        if let Some(config) = config {
            if size > AREA && !is_zero(&config[..3]) {
                return locked(c"lock bits are set past page 15", 0);
            }
            if usize::from(config[7]) < 4 + size.div_ceil(4) {
                return locked(c"password protected from page %d", config[7]);
            }
        }
        let (tag, check) = match decoded {
            Some((layout, decoded)) => vendor(layout, decoded),
            None => {
                let area = user.first_chunk::<AREA>().copied().unwrap_or([0; AREA]);
                let blank = layout::is_blank(user);
                classify(tag, &area, blank, memory)
            }
        };
        let check = Check { chip, ..check };
        // The capability container, page 3, gives the size of the NDEF area in 8-byte units.
        if openspool && check.writable != 0 && (chip == 0 || head[12] != 0xe1 || usize::from(head[14]) * 8 < size) {
            let refused = Check::refused(c"has no room for an OpenSpool record; use an NTAG215 or NTAG216");
            return (
                tag,
                Check {
                    chip,
                    no_room: 1,
                    ..refused
                },
            );
        }
        (tag, check)
    }

    /// Sends a write frame, which a tag answers with four bits, 0xA.
    async fn write_frame(self, parts: [&[u8]; 2], acks: &mut Acks) {
        let mut frame = [0; 18];
        let mut len = 0;
        for (into, &byte) in frame.iter_mut().zip(parts.iter().copied().flatten()) {
            *into = byte;
            len += 1;
        }
        let answer = self.0.run(Op::Write { len, frame }).await;
        acks.add(&answer);
    }

    /// Writes `data` to the selected tag when `inspect` allows it, and reads it back from a fresh select. What it held
    /// before, how it went, and what an OpenSpool record reads back as.
    pub async fn write(
        self,
        ident: Ident,
        data: &[u8],
        openspool: bool,
        memory: &mut Memory,
        acks: &mut Acks,
    ) -> (Tag, Check, Decoded) {
        let nothing = Decoded::EMPTY;
        let (tag, check) = self.inspect(ident, data.len(), openspool, memory).await;
        let lost = Check {
            writable: 0,
            lost: 1,
            ..Check {
                chip: check.chip,
                ..Check::refused(c"the tag left the field")
            }
        };
        acks.count = 0;
        if tag.layout == Layout::ReadFailed {
            return (tag, lost, nothing);
        }
        if check.writable == 0 {
            return (tag, check, nothing);
        }
        let ident = match self.reselect().await {
            Ok(ident) if ident.id() == tag.id => ident,
            _ => return (tag, lost, nothing),
        };
        if tag.kind == MIFARE_CLASSIC {
            if self.open(ident, 4, &QIDI_KEYS).await.is_none() {
                return (tag, lost, nothing);
            }
            for (block, content) in (4..).zip(data.as_chunks::<16>().0) {
                self.write_frame([&[0xa0, block], &[]], acks).await;
                self.write_frame([content, &[]], acks).await;
            }
        } else {
            // An OpenSpool message's length is in page 4. It is emptied first and written last, so a tag that leaves
            // before that reads as blank, which a write may take.
            if openspool {
                self.write_frame([&[0xa2, 4], &EMPTY_MESSAGE], acks).await;
            }
            for (page, content) in (4..).zip(data.as_chunks::<4>().0).skip(usize::from(openspool)) {
                self.write_frame([&[0xa2, page], content], acks).await;
            }
            if let (true, Some(content)) = (openspool, data.first_chunk::<4>()) {
                self.write_frame([&[0xa2, 4], content], acks).await;
            }
        }
        // A frame that went unanswered may have been the last one the Box missed. The tag may still be there.
        self.0.gone.set(false);
        let read_back = self.read_back(&tag, data.len(), memory).await;
        let written = Check { written: 1, ..check };
        let Some(()) = read_back else {
            let check = Check {
                reason: c"the tag left the field before the read-back".as_ptr(),
                ..written
            };
            return (tag, check, nothing);
        };
        let back = memory.get(..data.len()).unwrap_or(memory);
        if back != data {
            let check = Check {
                reason: c"the read-back differs".as_ptr(),
                ..written
            };
            return (tag.holding(HELD_AREA, data.len()), check, nothing);
        }
        let decoded = if openspool { layout::openspool(back) } else { None };
        let verified = Check { verified: 1, ..written };
        (tag, verified, decoded.unwrap_or(nothing))
    }

    /// Reads `size` bytes from the write area of the tag `tag` into memory, or None when it isn't at the reader.
    async fn read_back(self, tag: &Tag, size: usize, memory: &mut Memory) -> Option<()> {
        let ident = self.reselect().await.ok().filter(|ident| ident.id() == tag.id)?;
        if tag.kind == MIFARE_CLASSIC {
            self.open(ident, 4, &QIDI_KEYS).await?;
            keep(memory, &self.area().await?);
            return Some(());
        }
        self.pages(4, memory.get_mut(..size)?).await.ok()
    }

    /// Reads everything a report of the selected tag needs into memory, without its UID or Bambu Lab's serial number.
    pub async fn read_all(self, ident: Ident, memory: &mut Memory) -> (Tag, Report) {
        let tag = Tag::found(&ident);
        *memory = [0; MEMORY];
        match tag.kind {
            MIFARE_CLASSIC => self.read_all_classic(ident, tag, memory).await,
            TYPE2 => self.read_all_type2(tag, memory).await,
            _ => (tag, Report::EMPTY),
        }
    }

    async fn read_all_classic(self, ident: Ident, tag: Tag, memory: &mut Memory) -> (Tag, Report) {
        let mut report = Report::EMPTY;
        let (uid, len) = ident.uid();
        let creality = layout::creality_key(uid.get(..len).unwrap_or(&uid));
        let sectors = memory.as_chunks_mut::<64>().0.iter_mut().zip(&mut report.keys);
        for (sector, (into, opened)) in sectors.enumerate() {
            let first = 4 * sector as u8;
            let keys = [
                DEFAULT_KEY,
                MAD_KEY,
                NDEF_KEY,
                layout::bambu_key(ident.login_uid(), sector),
                layout::snapmaker_key(ident.first_uid(), sector),
                creality,
                creality,
            ];
            for (name, &key) in (1..).zip(&keys) {
                let Ok(ident) = self.reselect().await else {
                    continue;
                };
                if !self.login(&ident, first, key, name == KEY_CREALITY_B).await {
                    continue;
                }
                *opened = name;
                for (block, into) in (first..).zip(into.as_chunks_mut::<16>().0) {
                    if let Some(data) = self.read(block).await {
                        *into = data;
                        report.blocks |= 1 << block;
                    }
                }
                break;
            }
        }
        let blocks = memory.as_chunks::<16>().0;
        let read = |wanted: &[u8]| wanted.iter().all(|&block| report.blocks >> block & 1 != 0);
        let block = |block: u8| blocks.get(usize::from(block)).copied().unwrap_or([0; 16]);
        let bambu = read(&BAMBU_BLOCKS)
            .then(|| layout::bambu(&BAMBU_BLOCKS.map(block)))
            .flatten();
        let snapmaker = || {
            read(&SNAPMAKER_BLOCKS)
                .then(|| layout::snapmaker(&SNAPMAKER_BLOCKS.map(block)))
                .flatten()
        };
        let creality = || {
            read(&[4, 5, 6])
                .then(|| layout::creality(memory[64..].first_chunk()?))
                .flatten()
        };
        let decoded = bambu
            .map(|decoded| (Layout::Bambu, decoded))
            .or_else(|| snapmaker().map(|decoded| (Layout::Snapmaker, decoded)))
            .or_else(|| creality().map(|decoded| (Layout::Creality, decoded)));
        // Block 0 starts with the UID, and Bambu Lab's block 9 is the spool's serial number. On a Snapmaker tag that
        // holds temperatures.
        memory[..5].fill(0);
        let private =
            decoded.is_some_and(|(layout, _)| layout != Layout::Snapmaker) || report.keys.contains(&KEY_BAMBU);
        if private {
            memory[9 * 16..10 * 16].fill(0);
        }
        let tag = decoded.map_or(tag, |(layout, decoded)| tag.vendor(layout, decoded));
        (tag.holding(HELD_SECTORS, MEMORY), report)
    }

    async fn read_all_type2(self, tag: Tag, memory: &mut Memory) -> (Tag, Report) {
        let mut report = Report::EMPTY;
        let (version, ntag) = self.ntag().await;
        if version.status == 1 {
            for (into, &byte) in report.version.iter_mut().zip(version.bytes()) {
                *into = byte;
                report.version_len += 1;
            }
        }
        let bytes = 4 * ntag.map_or(16, |(_, pages, _)| pages);
        let _ = self.reselect().await;
        let failed = self.pages(0, memory.get_mut(..bytes).unwrap_or_default()).await.err();
        let len = failed.map_or(bytes, |page| 4 * usize::from(page));
        // The UID and its check bytes.
        memory[..9].fill(0);
        let page = failed.map_or(-1, i32::from);
        let tag = Tag { page, ..tag }.holding(HELD_PAGES, len);
        let decoded = memory
            .get(16..len)
            .filter(|user| user.len() >= 4 * PAGES)
            .and_then(layout::type2);
        let tag = decoded.map_or(tag, |(layout, decoded)| tag.vendor(layout, decoded));
        (tag, report)
    }
}

fn keep(memory: &mut Memory, data: &[u8]) {
    for (into, &byte) in memory.iter_mut().zip(data) {
        *into = byte;
    }
}

/// What MIFARE blocks 4 to 6 or pages 4 to 15 hold, when no vendor's.
fn classify(tag: Tag, area: &[u8; AREA], blank: bool, memory: &mut Memory) -> (Tag, Check) {
    let (block, field) = split_area(area);
    let name = layout::name(&field);
    if blank {
        return (tag.with(Layout::Blank), Check::ALLOWED);
    }
    let known = name.is_some() || is_zero(&field);
    let qidi = tag.qidi(area);
    if known && layout::is_qidi_original(&block) {
        return (qidi.with(Layout::QidiLegacy), Check::ALLOWED);
    }
    if known && layout::is_qidi(&block) && !layout::is_text(&block) && block[2] >> 4 != 0 {
        let layout = if name.is_some() { Layout::QidiName } else { Layout::Qidi };
        return (qidi.with(layout), Check::ALLOWED);
    }
    keep(memory, area);
    (
        tag.with(Layout::Unknown).holding(HELD_AREA, AREA),
        Check::refused(c"holds data this tool doesn't write over"),
    )
}

/// Whether a tag may be written, and how a write went, `struct vo_tag_check`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Check {
    pub writable: i32,
    /// The tag can't hold an OpenSpool record.
    pub no_room: i32,
    /// Why it isn't writable, or how the write failed: a C string that is never freed, or null. A `%d` in it stands
    /// for `number`, and a `%s` for the name of the tag's maker.
    pub reason: *const c_char,
    pub number: i32,
    /// 213, 215, or 216 for an NTAG, else 0.
    pub chip: i32,
    pub written: i32,
    pub verified: i32,
    /// The tag left before it was written.
    pub lost: i32,
}

impl Check {
    pub const ALLOWED: Self = Self {
        writable: 1,
        no_room: 0,
        reason: ptr::null(),
        number: 0,
        chip: 0,
        written: 0,
        verified: 0,
        lost: 0,
    };

    const fn refused(why: &'static CStr) -> Self {
        Self {
            writable: 0,
            reason: why.as_ptr(),
            ..Self::ALLOWED
        }
    }
}

/// How a tag answered one write frame.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Ack {
    /// Nonzero for an answer.
    pub answered: u8,
    pub error: u8,
    pub bits: u16,
    pub data: [u8; 4],
}

/// An OpenSpool record's pages on an NTAG216, and the one that empties the message first.
pub const MAX_ACKS: usize = 224;

/// The answers to a write's frames, `struct vo_tag_acks`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Acks {
    pub count: u32,
    pub each: [Ack; MAX_ACKS],
}

impl Acks {
    pub const NONE: Self = Self {
        count: 0,
        each: [Ack {
            answered: 0,
            error: 0,
            bits: 0,
            data: [0; 4],
        }; MAX_ACKS],
    };

    fn add(&mut self, answer: &Answer) {
        if let Some(ack) = self.each.get_mut(self.count as usize) {
            *ack = Ack {
                answered: u8::from(answer.status != NO_ANSWER),
                error: answer.error,
                bits: answer.bits,
                data: core::array::from_fn(|i| answer.bytes().get(i).copied().unwrap_or(0)),
            };
            self.count += 1;
        }
    }
}

/// The keys a report names a sector's by, from 1 on (`KEYS` in `box_rfid.py`).
const KEY_BAMBU: u8 = 4;
const KEY_CREALITY_B: u8 = 7;

/// What a report has besides the tag and its memory, `struct vo_tag_report`.
#[repr(C)]
#[derive(Clone, Copy, Debug)]
pub struct Report {
    /// The MIFARE Classic blocks that were read, a bit each.
    pub blocks: u64,
    /// Which key opened each sector, or 0 for none.
    pub keys: [u8; 16],
    pub version_len: u32,
    pub version: [u8; 16],
}

impl Report {
    pub const EMPTY: Self = Self {
        blocks: 0,
        keys: [0; 16],
        version_len: 0,
        version: [0; 16],
    };
}
