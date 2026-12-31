//! The bodies paired printers send each other, sealed so only the two of them can read or make one.
//!
//! Every two printers have a random 32-byte secret of their own ([`Secret`]). Each sealed body starts with 32 random
//! bytes its sender just made, and its ChaCha20-Poly1305 key is HKDF-SHA256 of the secret with those bytes, what the
//! body is for, who sends it, and who it is for. So each body has a key of its own, and a nonce can't repeat under one,
//! whatever a restart, a power cut, or an earlier `printers.json` put back does to anything counted. An answer's key also
//! takes the request's random bytes, so it answers that request and no other.
//!
//! What was seen on the network and sent again opens, as it is the same body. [`Incoming`] refuses it. The receiver
//! hands out a random number, and a message carries that number and a count that no other has. The receiver keeps both
//! in memory, so after a restart it hands out another number and nothing sent before it is taken.
//!
//! Each printer also has an Ed25519 key of its own ([`Signer`]), whose public half is in the list of printers. Two that
//! have no secret yet sign what they agree on one with.

use std::fmt;

use ring::aead::{Aad, LessSafeKey, Nonce, UnboundKey, CHACHA20_POLY1305, NONCE_LEN};
use ring::hkdf;
use ring::rand::{SecureRandom, SystemRandom};
use ring::signature::{Ed25519KeyPair, KeyPair, UnparsedPublicKey, ED25519};

/// The random bytes a sealed body starts with.
pub const SALT: usize = 32;
/// What sealing adds to a body.
pub const TAG: usize = 16;
/// The length of a sealed request before what it holds: the format, the sender, the receiver, and the random bytes.
pub const HEAD: usize = 1 + 16 + 16 + SALT;
const FORMAT: u8 = 1;

/// `N` random bytes from the system. The printer can't pair or send anything without them.
pub fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0u8; N];
    SystemRandom::new()
        .fill(&mut bytes)
        .expect("random numbers from the system");
    bytes
}

/// Whether two byte strings are the same, in a time that doesn't tell where they differ.
pub fn same(one: &[u8], other: &[u8]) -> bool {
    let differ = one.iter().zip(other).fold(0u8, |differ, (a, b)| differ | (a ^ b));
    one.len() == other.len() && std::hint::black_box(differ) == 0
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

/// A printer's group identity, a random UUID (version 4).
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Id(pub [u8; 16]);

impl Id {
    pub fn new() -> Id {
        let mut bytes = random::<16>();
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        Id(bytes)
    }

    /// A UUID as [`fmt::Display`] writes it, and no other way of writing one.
    pub fn parse(text: &str) -> Option<Id> {
        let dashes = [8, 13, 18, 23];
        if text.len() != 36 || dashes.iter().any(|at| text.as_bytes()[*at] != b'-') {
            return None;
        }
        let id = Id(unhex(&text.replace('-', ""))?);
        (id.to_string() == text).then_some(id)
    }
}

impl Default for Id {
    fn default() -> Id {
        Id::new()
    }
}

impl fmt::Display for Id {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let text = hex(&self.0);
        write!(
            formatter,
            "{}-{}-{}-{}-{}",
            &text[..8],
            &text[8..12],
            &text[12..16],
            &text[16..20],
            &text[20..]
        )
    }
}

impl fmt::Debug for Id {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "{self}")
    }
}

/// A key two printers share. Printing one shows nothing of it.
#[derive(Clone)]
pub struct Secret([u8; 32]);

impl Secret {
    pub fn new() -> Secret {
        Secret(random())
    }

    pub fn from(bytes: [u8; 32]) -> Secret {
        Secret(bytes)
    }

    pub fn parse(text: &str) -> Option<Secret> {
        unhex(text).map(Secret)
    }

    /// The key itself, for `printers.json` and for the sealed messages that hand one on.
    pub fn text(&self) -> String {
        hex(&self.0)
    }

    pub fn bytes(&self) -> &[u8] {
        &self.0
    }
}

impl PartialEq for Secret {
    fn eq(&self, other: &Secret) -> bool {
        same(&self.0, &other.0)
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "Secret")
    }
}

/// The public half of a printer's own key.
pub type Public = [u8; 32];

/// What a printer signs with, made from the 32 random bytes in `printers.json`.
pub struct Signer(Ed25519KeyPair);

impl Signer {
    pub fn new(seed: &Secret) -> Signer {
        Signer(Ed25519KeyPair::from_seed_unchecked(seed.bytes()).expect("32 bytes for an Ed25519 key"))
    }

    pub fn public(&self) -> Public {
        let mut public = [0u8; 32];
        public.copy_from_slice(self.0.public_key().as_ref());
        public
    }

    pub fn sign(&self, text: &[u8]) -> Vec<u8> {
        self.0.sign(text).as_ref().to_vec()
    }
}

/// Whether the printer with this public key signed `text`.
pub fn signed(public: &Public, text: &[u8], signature: &[u8]) -> bool {
    UnparsedPublicKey::new(&ED25519, public).verify(text, signature).is_ok()
}

/// What a sealed body is for, so one can't stand in for another.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Use {
    Message,
    Release,
    File,
    Pairing,
}

impl Use {
    fn label(self) -> &'static [u8] {
        match self {
            Use::Message => b"valve-oil peers 1 message",
            Use::Release => b"valve-oil peers 1 release",
            Use::File => b"valve-oil peers 1 file",
            Use::Pairing => b"valve-oil peers 1 pairing",
        }
    }
}

struct KeyLength;

impl hkdf::KeyType for KeyLength {
    fn len(&self) -> usize {
        32
    }
}

/// 32 bytes made from `secret` for one purpose.
pub fn derive(secret: &[u8], salt: &[u8], info: &[&[u8]]) -> [u8; 32] {
    let made = hkdf::Salt::new(hkdf::HKDF_SHA256, salt).extract(secret);
    let mut key = [0u8; 32];
    // It fails only for a length HKDF can't make.
    made.expand(info, KeyLength)
        .and_then(|made| made.fill(&mut key))
        .expect("32 bytes from HKDF");
    key
}

/// The key of one body: `from` seals it and `to` opens it. `request` has the random bytes of the request an answer
/// answers, and is empty for a request.
fn key(secret: &Secret, purpose: Use, from: Id, to: Id, request: &[u8], salt: &[u8]) -> LessSafeKey {
    let role: &[u8] = if request.is_empty() { b" request" } else { b" answer" };
    let made = derive(&secret.0, salt, &[purpose.label(), role, &from.0, &to.0, request]);
    LessSafeKey::new(UnboundKey::new(&CHACHA20_POLY1305, &made).expect("a 32-byte key"))
}

/// The nonce of a body's piece: its place, and whether it is the last.
fn nonce(piece: u64, last: bool) -> Nonce {
    let mut bytes = [0u8; NONCE_LEN];
    bytes[..8].copy_from_slice(&piece.to_le_bytes());
    bytes[8] = u8::from(last);
    Nonce::assume_unique_for_key(bytes)
}

/// A sealed body in pieces, each opened as it arrives, and a missing, moved, or cut off one noticed.
pub struct Pieces {
    key: LessSafeKey,
    next: u64,
}

impl Pieces {
    /// Seal the next piece in place, adding its tag.
    pub fn seal(&mut self, piece: &mut Vec<u8>, last: bool) {
        self.key
            .seal_in_place_append_tag(nonce(self.next, last), Aad::empty(), piece)
            .expect("a piece ChaCha20-Poly1305 can seal");
        self.next += 1;
    }

    /// Open the next piece in place, leaving what it holds; None when it isn't that piece.
    pub fn open(&mut self, piece: &mut Vec<u8>, last: bool) -> Option<()> {
        let length = self
            .key
            .open_in_place(nonce(self.next, last), Aad::empty(), piece)
            .ok()?
            .len();
        piece.truncate(length);
        self.next += 1;
        Some(())
    }
}

/// The two printers' names for a request, read from its head before it is opened.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Head {
    pub from: Id,
    pub to: Id,
    pub salt: [u8; SALT],
}

impl Head {
    /// The head of a sealed request, or None for one of another format.
    pub fn read(body: &[u8]) -> Option<Head> {
        let head = body.get(..HEAD)?;
        if head[0] != FORMAT {
            return None;
        }
        Some(Head {
            from: Id(head[1..17].try_into().ok()?),
            to: Id(head[17..33].try_into().ok()?),
            salt: head[33..].try_into().ok()?,
        })
    }
}

/// Seal a request, and return it with the random bytes its answer is bound to.
pub fn request(secret: &Secret, purpose: Use, from: Id, to: Id, text: &[u8]) -> (Vec<u8>, [u8; SALT]) {
    let salt = random::<SALT>();
    let mut held = text.to_vec();
    Pieces {
        key: key(secret, purpose, from, to, &[], &salt),
        next: 0,
    }
    .seal(&mut held, true);
    let mut body = Vec::with_capacity(HEAD + held.len());
    body.push(FORMAT);
    body.extend_from_slice(&from.0);
    body.extend_from_slice(&to.0);
    body.extend_from_slice(&salt);
    body.extend_from_slice(&held);
    (body, salt)
}

/// What a request holds after its `head`, or None when this secret didn't seal it for this printer.
pub fn open_request(secret: &Secret, purpose: Use, head: &Head, held: &[u8]) -> Option<Vec<u8>> {
    let mut held = held.to_vec();
    Pieces {
        key: key(secret, purpose, head.from, head.to, &[], &head.salt),
        next: 0,
    }
    .open(&mut held, true)?;
    Some(held)
}

/// The start of an answer from `from` to the request with `request`'s random bytes: the answer's own random bytes, and
/// what seals its pieces.
pub fn answering(secret: &Secret, purpose: Use, from: Id, to: Id, request: &[u8; SALT]) -> ([u8; SALT], Pieces) {
    let salt = random::<SALT>();
    let key = key(secret, purpose, from, to, request, &salt);
    (salt, Pieces { key, next: 0 })
}

/// What opens the pieces of an answer that starts with `salt`.
pub fn answered(secret: &Secret, purpose: Use, from: Id, to: Id, request: &[u8; SALT], salt: &[u8]) -> Pieces {
    Pieces {
        key: key(secret, purpose, from, to, request, salt),
        next: 0,
    }
}

/// Seal a whole answer.
pub fn answer(secret: &Secret, purpose: Use, from: Id, to: Id, request: &[u8; SALT], text: &[u8]) -> Vec<u8> {
    let (salt, mut pieces) = answering(secret, purpose, from, to, request);
    let mut held = text.to_vec();
    pieces.seal(&mut held, true);
    let mut body = salt.to_vec();
    body.extend_from_slice(&held);
    body
}

/// What a whole answer holds, or None when it isn't this request's from that printer.
pub fn open_answer(
    secret: &Secret,
    purpose: Use,
    from: Id,
    to: Id,
    request: &[u8; SALT],
    body: &[u8],
) -> Option<Vec<u8>> {
    let (salt, held) = body.split_at_checked(SALT)?;
    let mut held = held.to_vec();
    answered(secret, purpose, from, to, request, salt).open(&mut held, true)?;
    Some(held)
}

pub type Number = [u8; 16];

/// How far behind the newest message one may arrive, as a printer sends several at once.
const WINDOW: u64 = 64;

/// The messages taken from one printer.
pub struct Incoming {
    /// Handed out for the sender's next messages, and the same until a message has it.
    offered: Number,
    /// The number of the messages taken now.
    current: Option<Number>,
    /// The highest count taken, and which of those below it were, the highest being the lowest bit.
    highest: u64,
    taken: u64,
}

impl Incoming {
    pub fn new() -> Incoming {
        Incoming {
            offered: random(),
            current: None,
            highest: 0,
            taken: 0,
        }
    }

    /// Take a message that opened, once, or give the number the sender has to use instead.
    pub fn take(&mut self, number: Option<Number>, count: u64) -> Result<(), Number> {
        if number.is_some() && number == self.current {
            if count > self.highest {
                let past = count - self.highest;
                self.taken = if past < WINDOW { self.taken << past | 1 } else { 1 };
                self.highest = count;
                return Ok(());
            }
            let behind = self.highest - count;
            if behind < WINDOW && self.taken >> behind & 1 == 0 {
                self.taken |= 1 << behind;
                return Ok(());
            }
        } else if number == Some(self.offered) {
            self.current = number;
            self.offered = random();
            self.highest = count;
            self.taken = 1;
            return Ok(());
        }
        Err(self.offered)
    }
}

/// The messages sent to one printer.
#[derive(Default)]
pub struct Outgoing {
    number: Option<Number>,
    count: u64,
}

impl Outgoing {
    /// The number and count of the next message.
    pub fn next(&mut self) -> (Option<Number>, u64) {
        self.count += 1;
        (self.number, self.count)
    }

    /// Use the number the other printer handed out, which another message sent meanwhile may have done already.
    pub fn renew(&mut self, number: Number) {
        if self.number != Some(number) {
            self.number = Some(number);
            self.count = 0;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_request_opens_only_as_what_it_was_sealed_as() {
        let (secret, one, two, three) = (Secret::new(), Id::new(), Id::new(), Id::new());
        let (body, salt) = request(&secret, Use::Message, one, two, b"held");
        let head = Head::read(&body).unwrap();
        assert_eq!((head.from, head.to, head.salt), (one, two, salt));
        let held = &body[HEAD..];
        assert_eq!(open_request(&secret, Use::Message, &head, held).unwrap(), b"held");
        assert!(open_request(&Secret::new(), Use::Message, &head, held).is_none());
        assert!(open_request(&secret, Use::Release, &head, held).is_none());
        // Sent on to a third printer, sent back to the sender, or said to be from another.
        for (from, to) in [(one, three), (two, one), (three, two)] {
            assert!(open_request(&secret, Use::Message, &Head { from, to, salt }, held).is_none());
        }
        // Every changed bit is noticed, also in the head.
        for at in 0..body.len() {
            let mut changed = body.clone();
            changed[at] ^= 1;
            let opened =
                Head::read(&changed).and_then(|head| open_request(&secret, Use::Message, &head, &changed[HEAD..]));
            assert!(opened.is_none(), "byte {at}");
        }
        for length in 0..body.len() {
            let cut = &body[..length];
            assert!(Head::read(cut)
                .and_then(|head| open_request(&secret, Use::Message, &head, &cut[HEAD..]))
                .is_none());
        }
        // The same words are never sealed the same way twice.
        assert_ne!(
            request(&secret, Use::Message, one, two, b"held").0[HEAD..],
            body[HEAD..]
        );
    }

    #[test]
    fn an_answer_opens_only_for_its_request() {
        let (secret, one, two) = (Secret::new(), Id::new(), Id::new());
        let (first, second) = (random::<SALT>(), random::<SALT>());
        let body = answer(&secret, Use::Message, two, one, &first, b"answer");
        assert_eq!(
            open_answer(&secret, Use::Message, two, one, &first, &body).unwrap(),
            b"answer"
        );
        assert!(open_answer(&secret, Use::Message, two, one, &second, &body).is_none());
        assert!(open_answer(&secret, Use::Message, one, two, &first, &body).is_none());
        assert!(open_answer(&secret, Use::Message, two, one, &first, &body[..20]).is_none());
        // A request isn't an answer.
        let (sent, salt) = request(&secret, Use::Message, two, one, b"held");
        assert!(open_answer(&secret, Use::Message, two, one, &salt, &sent[HEAD - SALT..]).is_none());
    }

    #[test]
    fn pieces_open_in_their_order_and_to_their_end() {
        let (secret, one, two, request) = (Secret::new(), Id::new(), Id::new(), random::<SALT>());
        let (salt, mut sealing) = answering(&secret, Use::Release, one, two, &request);
        let mut pieces: Vec<Vec<u8>> = vec![b"one".to_vec(), b"two".to_vec(), b"end".to_vec()];
        for (index, piece) in pieces.iter_mut().enumerate() {
            sealing.seal(piece, index == 2);
        }
        let opening = || answered(&secret, Use::Release, one, two, &request, &salt);
        let mut whole = opening();
        for (index, text) in [b"one", b"two", b"end"].iter().enumerate() {
            let mut piece = pieces[index].clone();
            whole.open(&mut piece, index == 2).unwrap();
            assert_eq!(&piece, text);
        }
        // Out of order, or an earlier piece passed off as the last after a cut.
        assert!(opening().open(&mut pieces[1].clone(), false).is_none());
        assert!(opening().open(&mut pieces[0].clone(), true).is_none());
    }

    #[test]
    fn a_message_is_taken_once() {
        let (mut incoming, mut outgoing) = (Incoming::new(), Outgoing::default());
        let (number, count) = outgoing.next();
        let offered = incoming.take(number, count).unwrap_err();
        // Asking again, as anything sent again would, doesn't use the number up.
        assert_eq!(incoming.take(None, 1), Err(offered));
        outgoing.renew(offered);
        let sent: Vec<_> = (0..100).map(|_| outgoing.next()).collect();
        outgoing.renew(offered);
        assert_eq!(outgoing.next(), (Some(offered), 101));
        // Those sent at the same time may arrive in any order, each once.
        for at in [0, 2, 1, 4, 3, 70, 40, 69] {
            assert_eq!(incoming.take(sent[at].0, sent[at].1), Ok(()), "{at}");
            assert!(incoming.take(sent[at].0, sent[at].1).is_err(), "{at}");
        }
        for at in [0, 1, 4, 6, 40, 70] {
            assert!(incoming.take(sent[at].0, sent[at].1).is_err(), "{at}");
        }
        let third = sent[80];
        assert_eq!(incoming.take(third.0, third.1), Ok(()));
        // A receiver that restarted takes nothing sent before.
        let mut restarted = Incoming::new();
        let number = restarted.take(third.0, third.1 + 1).unwrap_err();
        assert_ne!(number, offered);
        // A sender that restarted gets a number of its own, and its earlier messages stay refused.
        let mut again = Outgoing::default();
        let (number, count) = again.next();
        again.renew(incoming.take(number, count).unwrap_err());
        let renewed = again.next();
        assert_eq!(incoming.take(renewed.0, renewed.1), Ok(()));
        assert!(incoming.take(third.0, third.1 + 5).is_err());
    }

    #[test]
    fn ids_and_keys_read_back_and_a_key_doesnt_print() {
        let signer = Signer::new(&Secret::new());
        let signature = signer.sign(b"text");
        assert!(signed(&signer.public(), b"text", &signature));
        assert!(!signed(&signer.public(), b"next", &signature));
        assert!(!signed(&Signer::new(&Secret::new()).public(), b"text", &signature));
        let id = Id::new();
        assert_eq!(Id::parse(&id.to_string()), Some(id));
        assert_eq!(id.to_string().as_bytes()[14], b'4');
        assert_eq!(Id::parse(&id.to_string().to_uppercase()), None);
        assert_eq!(Id::parse("not-a-uuid"), None);
        assert_eq!(Id::parse(&"é".repeat(18)), None);
        let secret = Secret::new();
        assert_eq!(Secret::parse(&secret.text()), Some(secret.clone()));
        assert_eq!(Secret::parse(&secret.text()[1..]), None);
        assert!(!format!("{secret:?}").contains(&secret.text()[..8]));
    }
}
