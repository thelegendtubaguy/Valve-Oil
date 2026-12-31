//! Which browsers may go on to a paired printer (`GET /api/v1/route/<id>`, nginx's `auth_request` for
//! `/printer/<id>/`).
//!
//! A browser gets through when this printer's Moonraker lets its address in without a login, as it does every device on
//! a home network. Nothing else counts here, since a login and a token in the request are for the printer behind.

use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use vo_common::{clock, net};

use super::web::{Error, Web};

/// How long Moonraker's answer for an address serves, in seconds. A page asks for dozens of files at once.
const SERVES: f64 = 10.0;
const MAX_KNOWN: usize = 64;
const WAIT: Duration = Duration::from_secs(5);

/// Moonraker's answers for browsers' addresses.
pub struct Trust {
    web: Web,
    url: String,
    known: Mutex<HashMap<IpAddr, (bool, Instant)>>,
}

impl Trust {
    pub fn new(web: Web) -> Trust {
        Trust {
            web,
            url: format!("{}/access/user", net::local(vo_moonraker::URL)),
            known: Mutex::default(),
        }
    }

    /// Whether Moonraker lets a browser at `address` in without a login, or None while it doesn't answer.
    pub fn lets_in(&self, address: IpAddr) -> Option<bool> {
        let known = || self.known.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some((good, at)) = known().get(&address) {
            if at.elapsed() < clock::seconds(SERVES) {
                return Some(*good);
            }
        }
        let text = address.to_string();
        let good = match self
            .web
            .get_local(&self.url, &[("X-Real-IP", &text), ("X-Forwarded-For", &text)], WAIT)
        {
            Ok(_) => true,
            Err(Error::Status(401 | 403, _)) => false,
            Err(_) => return None,
        };
        let mut known = known();
        if known.len() >= MAX_KNOWN {
            known.clear();
        }
        known.insert(address, (good, Instant::now()));
        Some(good)
    }
}
