//! How two printers of a group get a key of their own when they first talk.
//!
//! Each makes an X25519 key for this alone and sends the public half. Both sign the two halves together with both
//! printers' IDs and public keys, with the Ed25519 keys whose public halves are in the list of printers. So a device in
//! between can't put its own key in place, pass one printer off as another, or use what was sent once again.
//!
//! 1. `key/ask` has the asking printer's ID and half. The answer has the other one's half and signature.
//! 2. `key/done` has the asking printer's signature, and only then does the other one keep the key.
//!
//! Any device can ask, so a printer answers only so many in a while and keeps few that aren't done, for some seconds. It
//! writes nothing before the signature is checked.

use std::collections::VecDeque;
use std::time::Instant;

use ring::agreement::{agree_ephemeral, EphemeralPrivateKey, UnparsedPublicKey, X25519};
use serde_json::{json, Value};
use vo_common::clock;
use vo_common::random::{hex, unhex};

use super::pairing::{hash, key};
use super::seal::{derive, signed, Id, Public, Secret, Signer};

/// How long an exchange may take, in seconds.
const LASTS: f64 = 10.0;
const MAX_WAITING: usize = 16;
/// The most answered within [`LASTS`]. Each costs a key and a signature.
const MAX_ASKED: u32 = 40;

const ASKS: &[u8] = b"valve-oil peers 1 member asks";
const ANSWERS: &[u8] = b"valve-oil peers 1 member answers";

/// A printer in the exchange, and its half of the key.
#[derive(Clone, Copy)]
struct Side {
    id: Id,
    public: Public,
    part: [u8; 32],
}

/// The same bytes on both printers only when both saw the same.
fn seen(asks: &Side, answers: &Side) -> [u8; 32] {
    let of = |side: &Side| [&side.id.0[..], &side.public, &side.part].concat();
    hash(b"valve-oil peers 1 member key", &[&of(asks), &of(answers)])
}

fn agree(private: EphemeralPrivateKey, other: &[u8; 32], seen: &[u8; 32]) -> Option<Secret> {
    agree_ephemeral(private, &UnparsedPublicKey::new(&X25519, other), |shared| {
        Secret::from(derive(shared, seen, &[b"valve-oil peers 1 member key"]))
    })
    .ok()
}

fn sign(signer: &Signer, label: &[u8], seen: &[u8; 32]) -> String {
    hex(&signer.sign(&hash(label, &[seen])))
}

fn is_signed(public: &Public, label: &[u8], seen: &[u8; 32], signature: &Value) -> bool {
    let signature = signature.as_str().and_then(unhex::<64>);
    signature.is_some_and(|signature| signed(public, &hash(label, &[seen]), &signature))
}

/// The asking printer, until it has the other's answer.
pub struct Asking {
    private: EphemeralPrivateKey,
    me: Side,
    to: Id,
}

impl Asking {
    pub fn new(me: Id, signer: &Signer, to: Id) -> Asking {
        let (private, part) = key();
        let public = signer.public();
        let me = Side { id: me, public, part };
        Asking { private, me, to }
    }

    pub fn ask(&self) -> Value {
        json!({"from": self.me.id.to_string(), "to": self.to.to_string(), "part": hex(&self.me.part)})
    }

    /// The second request and the key, or None for an answer the printer with `public` didn't sign.
    pub fn finish(self, signer: &Signer, public: Public, answer: &Value) -> Option<(Value, Secret)> {
        let them = Side {
            id: self.to,
            public,
            part: unhex(answer["part"].as_str()?)?,
        };
        let seen = seen(&self.me, &them);
        if !is_signed(&public, ANSWERS, &seen, &answer["sign"]) {
            return None;
        }
        let mut done = self.ask();
        done["sign"] = json!(sign(signer, ASKS, &seen));
        Some((done, agree(self.private, &them.part, &seen)?))
    }
}

struct Waiting {
    asks: Side,
    private: EphemeralPrivateKey,
    seen: [u8; 32],
    since: Instant,
}

/// The exchanges other printers began, in memory alone.
#[derive(Default)]
pub struct Meetings {
    waiting: VecDeque<Waiting>,
    /// Since when they're counted, and how many.
    counted: Option<(Instant, u32)>,
}

/// The two printers a request names, when it is for `me`.
pub fn from(request: &Value, me: Id) -> Option<Id> {
    let to = Id::parse(request["to"].as_str()?)?;
    Id::parse(request["from"].as_str()?).filter(|_| to == me)
}

impl Meetings {
    /// Answer `key/ask` of the printer whose key in the list is `public`.
    pub fn answer(
        &mut self,
        me: Id,
        signer: &Signer,
        from: Id,
        public: Public,
        ask: &Value,
        now: Instant,
    ) -> Option<Value> {
        let part = unhex(ask["part"].as_str()?)?;
        let lasts = clock::seconds(LASTS);
        let (since, count) = self
            .counted
            .filter(|(since, _)| now.duration_since(*since) < lasts)
            .unwrap_or((now, 0));
        if count >= MAX_ASKED {
            return None;
        }
        self.counted = Some((since, count + 1));
        let asks = Side { id: from, public, part };
        let (private, part) = key();
        let answers = Side {
            id: me,
            public: signer.public(),
            part,
        };
        let seen = seen(&asks, &answers);
        self.waiting.retain(|waiting| now.duration_since(waiting.since) < lasts);
        if self.waiting.len() >= MAX_WAITING {
            self.waiting.pop_front();
        }
        self.waiting.push_back(Waiting {
            asks,
            private,
            seen,
            since: now,
        });
        Some(json!({"part": hex(&part), "sign": sign(signer, ANSWERS, &seen)}))
    }

    /// Take `key/done`, and give the key.
    pub fn done(&mut self, from: Id, done: &Value, now: Instant) -> Option<Secret> {
        let part: [u8; 32] = unhex(done["part"].as_str()?)?;
        let at = self.waiting.iter().position(|waiting| {
            waiting.asks.id == from
                && waiting.asks.part == part
                && now.duration_since(waiting.since) < clock::seconds(LASTS)
                && is_signed(&waiting.asks.public, ASKS, &waiting.seen, &done["sign"])
        })?;
        let waiting = self.waiting.remove(at)?;
        agree(waiting.private, &part, &waiting.seen)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Printer {
        id: Id,
        signer: Signer,
    }

    fn printer() -> Printer {
        Printer {
            id: Id::new(),
            signer: Signer::new(&Secret::new()),
        }
    }

    #[test]
    fn two_printers_get_the_same_key_and_it_is_given_once() {
        let (one, two, now) = (printer(), printer(), Instant::now());
        let mut meetings = Meetings::default();
        let asking = Asking::new(one.id, &one.signer, two.id);
        let ask = asking.ask();
        assert_eq!(from(&ask, two.id), Some(one.id));
        assert_eq!(from(&ask, one.id), None);
        let public = one.signer.public();
        let answer = meetings.answer(two.id, &two.signer, one.id, public, &ask, now).unwrap();
        let (done, first) = asking.finish(&one.signer, two.signer.public(), &answer).unwrap();
        // Without the signature, or with one of another printer, it isn't given and the right one still is.
        let mut other = done.clone();
        other["sign"] = answer["sign"].clone();
        assert!(meetings.done(one.id, &other, now).is_none());
        assert_eq!(meetings.done(one.id, &done, now), Some(first));
        assert!(meetings.done(one.id, &done, now).is_none());
    }

    #[test]
    fn only_the_printers_in_the_list_can_agree() {
        let (one, two, other, now) = (printer(), printer(), printer(), Instant::now());
        // Another device answers for the printer, or passes the ask on with a key of its own.
        for part in [None, Some("11".repeat(32))] {
            let mut meetings = Meetings::default();
            let asking = Asking::new(one.id, &one.signer, two.id);
            let mut ask = asking.ask();
            let signer = if part.is_some() { &two.signer } else { &other.signer };
            if let Some(part) = part {
                ask["part"] = json!(part);
            }
            let public = one.signer.public();
            let answer = meetings.answer(two.id, signer, one.id, public, &ask, now).unwrap();
            assert!(asking.finish(&one.signer, two.signer.public(), &answer).is_none());
        }
        // One that asks as a printer it isn't.
        let mut meetings = Meetings::default();
        let asking = Asking::new(one.id, &other.signer, two.id);
        let public = one.signer.public();
        let answer = meetings
            .answer(two.id, &two.signer, one.id, public, &asking.ask(), now)
            .unwrap();
        let done = asking.finish(&other.signer, two.signer.public(), &answer);
        assert!(done.is_none_or(|(done, _)| meetings.done(one.id, &done, now).is_none()));
    }

    #[test]
    fn asking_without_end_costs_little() {
        let (one, two, now) = (printer(), printer(), Instant::now());
        let mut meetings = Meetings::default();
        let mut ask = |now: Instant| {
            let ask = Asking::new(one.id, &one.signer, two.id).ask();
            let answered = meetings.answer(two.id, &two.signer, one.id, one.signer.public(), &ask, now);
            assert!(meetings.waiting.len() <= MAX_WAITING);
            answered.is_some()
        };
        assert_eq!((0..100).filter(|_| ask(now)).count(), MAX_ASKED as usize);
        assert!(ask(now + clock::seconds(LASTS)));
        for request in [json!(null), json!({}), json!({"from": 5, "to": "x", "part": []})] {
            assert_eq!(from(&request, two.id), None);
            assert!(meetings.done(one.id, &request, now).is_none());
        }
    }
}
