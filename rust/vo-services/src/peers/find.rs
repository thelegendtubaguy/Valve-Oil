//! Finding other Valve Oil printers by the announcements every QIDI printer sends (`qidi_agent/lan.rs`).
//!
//! An announcement says nothing of Valve Oil, so an address is asked for its greeting when a printer first announces
//! itself there, and again after an hour. A printer on QIDI's software has none and is never shown. Anything on the
//! network can send any number of announcements, so at most one address a second is asked, only so many are remembered,
//! the rest of the service hears of each every few seconds at most, and no more packets are read than printers send.
//!
//! One thread listens on both ports and asks. A port that is taken, or a printer without a network, is tried again.

use std::collections::BTreeMap;
use std::io;
use std::net::{Ipv4Addr, UdpSocket};
use std::os::fd::{AsRawFd, FromRawFd};
use std::sync::{Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde_json::Value;
use vo_common::{clock, net, paths};

use super::seal::Id;
use super::web::{allowed, Error, Web};
use super::{group, log, own, ANNOUNCED_TO, PORT_BROADCAST, PORT_MULTICAST};

/// How long until an address is asked again, in seconds, and one that didn't answer, as while a printer starts.
const ASK_AGAIN: f64 = 3600.0;
const ASK_AGAIN_AWAY: f64 = 60.0;
/// The least time between two askings, in seconds.
const ASK_GAP: f64 = 1.0;
/// How long a printer that stopped announcing itself stays found, in seconds.
const FORGET: f64 = 180.0;
/// How long the listener waits before it looks at the network again, in seconds.
const LOOK: f64 = 30.0;
/// The least time between two times the service hears of the same address, in seconds. Printers announce themselves every
/// 5 seconds.
const TELL_GAP: f64 = 4.0;
/// The least time between two packets read. What comes faster is dropped by the system.
const PACKET_GAP: Duration = Duration::from_millis(20);
const MAX_ADDRESSES: usize = 64;
const MAX_GREETING: usize = 4096;
const GREETING_WAIT: Duration = Duration::from_secs(5);

/// What a Valve Oil printer tells any device.
#[derive(Clone, Debug, PartialEq)]
pub struct Greeting {
    pub id: Id,
    pub name: String,
    pub model: String,
    pub version: String,
    /// Whether it can pair.
    pub pair: bool,
    /// Whether its messages are ones this release knows.
    pub known: bool,
}

impl Greeting {
    fn parse(value: &Value) -> Option<Greeting> {
        Some(Greeting {
            id: Id::parse(value["id"].as_str()?)?,
            name: group::text(&value["name"]),
            model: group::text(&value["model"]),
            version: group::text(&value["version"]),
            pair: value["pair"].as_bool()?,
            known: value["protocol"].as_u64()? == super::PROTOCOL,
        })
    }

    /// Ask the printer at `address` for its greeting.
    pub fn ask(web: &Web, address: Ipv4Addr) -> Result<Option<Greeting>, String> {
        match web.greeting(address, "hello", MAX_GREETING, GREETING_WAIT) {
            Ok(value) => Ok(Greeting::parse(&value)),
            Err(Error::Status(status, _)) if status < 500 => Ok(None),
            Err(Error::Status(status, _)) => Err(format!("HTTP {status}")),
            Err(Error::Away(why)) => Err(why),
        }
    }
}

struct Heard {
    serial: String,
    greeting: Option<Greeting>,
    asked: Instant,
    /// How long `greeting` serves, in seconds.
    serves: f64,
    heard: Instant,
    /// When the service last heard of it.
    told: Option<Instant>,
}

#[derive(Default)]
pub struct Finder(Mutex<BTreeMap<Ipv4Addr, Heard>>);

/// The address and serial number an announcement names, or None for another packet.
fn announcement(packet: &[u8]) -> Option<(Ipv4Addr, String)> {
    let text = std::str::from_utf8(packet).ok()?;
    let mut lines = text.split("\r\n");
    if lines.next()? != "NOTIFY * HTTP/1.1" {
        return None;
    }
    let (mut address, mut serial, mut printer) = (None, String::new(), false);
    for line in lines {
        let Some((name, value)) = line.split_once(':') else {
            continue;
        };
        let value = value.trim();
        match name.trim().to_ascii_lowercase().as_str() {
            "location" => address = value.parse().ok(),
            "usn" => serial = value.chars().take(64).collect(),
            "devmodel.qidi.com" => printer = true,
            _ => {}
        }
    }
    address
        .filter(|address| printer && allowed(*address))
        .map(|address| (address, serial))
}

impl Finder {
    fn lock(&self) -> MutexGuard<'_, BTreeMap<Ipv4Addr, Heard>> {
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// The Valve Oil printers that announce themselves now, by address.
    pub fn found(&self) -> Vec<(Ipv4Addr, Greeting)> {
        let table = self.lock();
        let fresh = table
            .iter()
            .filter(|(_, heard)| heard.heard.elapsed() < clock::seconds(FORGET));
        fresh
            .filter_map(|(address, heard)| Some((*address, heard.greeting.clone()?)))
            .collect()
    }

    /// Take an announcement. Returns whether the address was asked for its greeting, so it needn't be now.
    fn knows(&self, address: Ipv4Addr, serial: &str) -> bool {
        let mut table = self.lock();
        let Some(heard) = table.get_mut(&address) else {
            return false;
        };
        heard.heard = Instant::now();
        heard.serial == serial && heard.asked.elapsed() < clock::seconds(heard.serves)
    }

    fn keep(&self, address: Ipv4Addr, serial: String, greeting: Option<Greeting>, serves: f64) {
        let mut table = self.lock();
        if table.len() >= MAX_ADDRESSES && !table.contains_key(&address) {
            let oldest = table
                .iter()
                .min_by_key(|(_, heard)| heard.heard)
                .map(|(address, _)| *address);
            if let Some(oldest) = oldest {
                table.remove(&oldest);
            }
        }
        let now = Instant::now();
        let heard = Heard {
            serial,
            greeting,
            serves,
            asked: now,
            heard: now,
            told: None,
        };
        table.insert(address, heard);
    }

    /// The printer at an address that announced itself, when the service is to hear of it.
    fn tells(&self, address: Ipv4Addr) -> Option<Greeting> {
        let mut table = self.lock();
        let heard = table.get_mut(&address)?;
        let greeting = heard.greeting.clone()?;
        if heard.told.is_some_and(|told| told.elapsed() < clock::seconds(TELL_GAP)) {
            return None;
        }
        heard.told = Some(Instant::now());
        Some(greeting)
    }

    /// Listen for as long as the service runs. `heard` is told of each printer with a greeting as it announces
    /// itself, and `looked` every so often, also without a network.
    pub fn run(&self, web: &Web, heard: impl Fn(Ipv4Addr, &Greeting), looked: impl Fn()) -> ! {
        let mut listening = Listening::default();
        let mut asked: Option<Instant> = None;
        loop {
            listening.open();
            let until = Instant::now() + clock::seconds(LOOK);
            while let Some(packet) = listening.next(until) {
                std::thread::sleep(PACKET_GAP);
                let Some((address, serial)) = announcement(&packet) else {
                    continue;
                };
                if listening.own.contains(&address) {
                    continue;
                }
                if !self.knows(address, &serial) {
                    if asked.is_some_and(|asked| asked.elapsed() < clock::seconds(ASK_GAP)) {
                        continue;
                    }
                    asked = Some(Instant::now());
                    let (greeting, serves) = match Greeting::ask(web, address) {
                        Ok(greeting) => (greeting, ASK_AGAIN),
                        Err(_) => (None, ASK_AGAIN_AWAY),
                    };
                    self.keep(address, serial, greeting, serves);
                }
                if let Some(greeting) = self.tells(address) {
                    heard(address, &greeting);
                }
            }
            looked();
        }
    }
}

/// The two sockets, opened again when the printer's addresses change.
#[derive(Default)]
struct Listening {
    own: Vec<Ipv4Addr>,
    broadcast: Option<UdpSocket>,
    multicast: Option<UdpSocket>,
    failed: String,
}

impl Listening {
    fn open(&mut self) {
        let own = own::addresses();
        if own != self.own {
            // Multicast is joined on the interface with the address.
            self.multicast = None;
            self.own = own;
        }
        let mut failed = String::new();
        if self.broadcast.is_none() {
            match socket(PORT_BROADCAST) {
                Ok(socket) => self.broadcast = Some(socket),
                Err(error) => failed = format!("UDP port {PORT_BROADCAST}: {error}"),
            }
        }
        if self.multicast.is_none() && !self.own.is_empty() {
            match socket(PORT_MULTICAST) {
                Ok(socket) => {
                    for address in &self.own {
                        let _ = socket.join_multicast_v4(&ANNOUNCED_TO, address);
                    }
                    self.multicast = Some(socket);
                }
                Err(error) => failed = format!("UDP port {PORT_MULTICAST}: {error}"),
            }
        }
        if failed != self.failed {
            if !failed.is_empty() {
                log(&format!("Printers may not be found by themselves. {failed}"));
            }
            self.failed = failed;
        }
    }

    /// The next packet, or None once it is `until`.
    fn next(&self, until: Instant) -> Option<Vec<u8>> {
        loop {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return None;
            }
            let sockets = [&self.broadcast, &self.multicast];
            let mut waiting = sockets.map(|socket| libc::pollfd {
                // A negative descriptor is passed over.
                fd: socket.as_ref().map_or(-1, |socket| socket.as_raw_fd()),
                events: libc::POLLIN,
                revents: 0,
            });
            let millis = left.as_millis().clamp(1, libc::c_int::MAX as u128) as libc::c_int;
            // SAFETY: two valid pollfds, for as long as the call lasts.
            let ready = unsafe { libc::poll(waiting.as_mut_ptr(), waiting.len() as libc::nfds_t, millis) };
            if ready < 0 {
                // Interrupted, or a system that can't poll now. Either way without spinning.
                std::thread::sleep(Duration::from_millis(100));
                continue;
            }
            for (socket, waited) in sockets.iter().zip(waiting) {
                let (Some(socket), true) = (socket, waited.revents != 0) else {
                    continue;
                };
                let mut packet = vec![0u8; 2048];
                match socket.recv(&mut packet) {
                    Ok(length) => {
                        packet.truncate(length);
                        return Some(packet);
                    }
                    // An error the socket reported, which reading it cleared.
                    Err(_) => std::thread::sleep(Duration::from_millis(100)),
                }
            }
        }
    }
}

/// A socket on `port` that other programs, such as QIDI's own, can listen beside.
fn socket(port: u16) -> io::Result<UdpSocket> {
    // The interface tests listen on this machine alone.
    let (testing, at) = match std::env::var_os(paths::TEST_ROOT_ENV) {
        Some(root) if !root.is_empty() => (true, Ipv4Addr::LOCALHOST),
        _ => (false, Ipv4Addr::UNSPECIFIED),
    };
    let port = match testing {
        true => net::local(&format!("{at}:{port}"))
            .rsplit_once(':')
            .and_then(|(_, port)| port.parse().ok())
            .unwrap_or(port),
        false => port,
    };
    let check = |result: libc::c_int| match result {
        result if result < 0 => Err(io::Error::last_os_error()),
        result => Ok(result),
    };
    // SAFETY: a plain datagram socket, owned by the UdpSocket made from it below.
    let descriptor = check(unsafe { libc::socket(libc::AF_INET, libc::SOCK_DGRAM, 0) })?;
    // SAFETY: the socket just opened, which this UdpSocket owns and closes.
    let socket = unsafe { UdpSocket::from_raw_fd(descriptor) };
    // SAFETY: a zeroed sockaddr_in is a valid one, filled in below.
    let mut address: libc::sockaddr_in = unsafe { std::mem::zeroed() };
    address.sin_family = libc::AF_INET as libc::sa_family_t;
    address.sin_port = port.to_be();
    address.sin_addr = libc::in_addr {
        s_addr: u32::from_ne_bytes(at.octets()),
    };
    #[cfg(target_os = "macos")]
    {
        address.sin_len = std::mem::size_of::<libc::sockaddr_in>() as u8;
    }
    let on: libc::c_int = 1;
    // SAFETY: each call gets a pointer to a value of its type with its size, on the socket opened above.
    unsafe {
        libc::fcntl(descriptor, libc::F_SETFD, libc::FD_CLOEXEC);
        check(libc::setsockopt(
            descriptor,
            libc::SOL_SOCKET,
            libc::SO_REUSEADDR,
            (&on as *const libc::c_int).cast(),
            std::mem::size_of::<libc::c_int>() as libc::socklen_t,
        ))?;
        check(libc::bind(
            descriptor,
            (&address as *const libc::sockaddr_in).cast(),
            std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t,
        ))?;
    }
    socket.set_nonblocking(true)?;
    Ok(socket)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn packet(location: &str) -> Vec<u8> {
        format!(
            "NOTIFY * HTTP/1.1\r\nHOST: 255.255.255.255\r\nServer: UPnP/1.0\r\nLocation: {location}\r\n\
             NT: urn:qiditech-com:device:3dprinter:1\r\nUSN: 0A1B2C\r\nDevModel.qidi.com: QD_MAX4\r\n\
             DevName.qidi.com: 3DP-MAX4-B2C\r\n\r\n"
        )
        .into_bytes()
    }

    #[test]
    fn only_a_printers_announcement_from_the_network_counts() {
        let address = Ipv4Addr::new(192, 168, 1, 20);
        assert_eq!(announcement(&packet("192.168.1.20")), Some((address, "0A1B2C".into())));
        for location in ["0.0.0.0", "8.8.8.8", "127.0.0.1", "printer.local", ""] {
            assert_eq!(announcement(&packet(location)), None, "{location}");
        }
        assert_eq!(
            announcement(b"M-SEARCH * HTTP/1.1\r\nLocation: 192.168.1.20\r\n\r\n"),
            None
        );
        assert_eq!(
            announcement(b"NOTIFY * HTTP/1.1\r\nLocation: 192.168.1.20\r\n\r\n"),
            None
        );
        assert_eq!(announcement(&[0xff, 0xfe]), None);
    }

    #[test]
    fn a_stock_printer_isnt_found_and_isnt_asked_again() {
        let finder = Finder::default();
        let address = Ipv4Addr::new(192, 168, 1, 20);
        assert!(!finder.knows(address, "one"));
        finder.keep(address, "one".into(), None, ASK_AGAIN);
        assert!(finder.knows(address, "one") && finder.tells(address).is_none());
        assert!(finder.found().is_empty());
        // Another printer that has the address now is asked.
        assert!(!finder.knows(address, "two"));
    }

    #[test]
    fn a_flood_of_addresses_keeps_the_table_small() {
        let finder = Finder::default();
        for index in 0..1000u32 {
            finder.keep(Ipv4Addr::from(0x0a00_0000 + index), String::new(), None, ASK_AGAIN);
        }
        assert_eq!(finder.lock().len(), MAX_ADDRESSES);
    }

    #[test]
    fn a_flood_of_announcements_is_told_of_once_in_a_while() {
        let finder = Finder::default();
        let addresses = [20, 21].map(|last| Ipv4Addr::new(192, 168, 1, last));
        for address in addresses {
            let greeting = Greeting {
                id: Id::new(),
                name: "Plus 5".into(),
                model: "plus5".into(),
                version: "26.12.30.1".into(),
                pair: true,
                known: true,
            };
            finder.keep(address, "one".into(), Some(greeting), ASK_AGAIN);
        }
        let told = |address: Ipv4Addr| (0..1000).filter(|_| finder.tells(address).is_some()).count();
        // One printer's flood doesn't hide another.
        assert_eq!(addresses.map(told), [1, 1]);
        finder.lock().get_mut(&addresses[0]).unwrap().told = Some(Instant::now() - clock::seconds(TELL_GAP));
        assert_eq!(addresses.map(told), [1, 0]);
    }

    #[test]
    fn a_greeting_is_a_whole_one() {
        let id = Id::new();
        let value = serde_json::json!({"id": id.to_string(), "name": "Shop\u{7}", "model": "max4",
                                       "version": "26.12.30.1", "pair": true, "protocol": 1,
                                       "later": {"filaments": [1, 2]}});
        let greeting = Greeting::parse(&value).unwrap();
        assert_eq!(
            (greeting.id, greeting.name.as_str(), greeting.known),
            (id, "Shop", true)
        );
        assert_eq!(Greeting::parse(&serde_json::json!({"id": "x"})), None);
        assert_eq!(Greeting::parse(&serde_json::json!("<html>")), None);
    }
}
