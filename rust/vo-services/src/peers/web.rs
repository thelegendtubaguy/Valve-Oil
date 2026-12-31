//! HTTP to the other printers' port 80 and to this printer's own services.
//!
//! A request to another printer goes to its IPv4 address on port 80, which must be a private or link-local one
//! ([`allowed`]), and never on to where an answer points. Answers are read up to a limit, and every wait has an end.

use std::io::Read;
use std::net::Ipv4Addr;
use std::time::{Duration, Instant};

use serde_json::Value;
use ureq::config::Config;
use ureq::http::Uri;
use ureq::unversioned::resolver::{ResolvedSocketAddrs, Resolver};
use ureq::unversioned::transport::{DefaultConnector, NextTimeout};
use vo_common::{net, pyjson};

use super::PORT_WEB;

/// How long another device may take to accept a connection.
const CONNECT: Duration = Duration::from_secs(4);
/// The most of an answer read.
pub const MAX_ANSWER: usize = 1024 * 1024;

/// Why a request has no answer in 2xx.
#[derive(Debug, PartialEq)]
pub enum Error {
    /// No connection, or no whole answer in time.
    Away(String),
    Status(u16, Vec<u8>),
}

/// Whether an address is one a printer has on a home, office, or VPN network, and not one on the internet. Tailscale
/// gives addresses from 100.64.0.0/10.
pub fn allowed(address: Ipv4Addr) -> bool {
    let [first, second, ..] = address.octets();
    address.is_private() || address.is_link_local() || (first == 100 && (64..128).contains(&second))
}

/// The address an operator typed or pasted, as a number or a name on their network.
pub fn typed(text: &str) -> Result<Ipv4Addr, String> {
    let text = text.trim();
    let host = text.strip_prefix("http://").unwrap_or(text);
    let host = host.split('/').next().unwrap_or("");
    let host = host.strip_suffix(":80").unwrap_or(host);
    let name = |character: char| character.is_ascii_alphanumeric() || "-._".contains(character);
    if host.is_empty() || host.len() > 253 || !host.chars().all(name) {
        return Err("Enter the printer's IP address.".into());
    }
    let found = match host.parse::<Ipv4Addr>() {
        Ok(address) => Some(address),
        Err(_) => net::resolve(host, PORT_WEB)
            .unwrap_or_default()
            .iter()
            .find_map(|address| match address.ip() {
                std::net::IpAddr::V4(address) => Some(address),
                std::net::IpAddr::V6(_) => None,
            }),
    };
    match found {
        Some(address) if allowed(address) => Ok(address),
        Some(address) => Err(format!("{address} isn't an address on a local network.")),
        None => Err(format!("{host} wasn't found on the network.")),
    }
}

/// Takes the address in the request as it is, without a thread or a lookup.
#[derive(Debug)]
struct Literal;

impl Resolver for Literal {
    fn resolve(&self, uri: &Uri, _config: &Config, _timeout: NextTimeout) -> Result<ResolvedSocketAddrs, ureq::Error> {
        let host = uri.host().ok_or(ureq::Error::HostNotFound)?;
        let port = uri.port_u16().unwrap_or(PORT_WEB);
        let mut addresses = self.empty();
        for address in net::resolve(host, port)?.into_iter().take(1) {
            addresses.push(address);
        }
        if addresses.is_empty() {
            return Err(ureq::Error::HostNotFound);
        }
        Ok(addresses)
    }
}

/// The start of an answer in 200, whose rest is read as it comes.
pub struct Body(pub Box<dyn Read + Send + Sync>);

impl Read for Body {
    fn read(&mut self, buffer: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(buffer)
    }
}

#[derive(Clone)]
pub struct Web {
    agent: ureq::Agent,
    /// What stands in for the network and the clock in a test of a whole group.
    #[cfg(test)]
    pub net: Option<std::sync::Arc<dyn Net>>,
}

#[cfg(test)]
pub trait Net: Send + Sync {
    fn now(&self) -> std::time::Instant;
    fn address(&self) -> Ipv4Addr;
    fn seed(&self) -> u64;
    fn post(&self, to: Ipv4Addr, path: &str, body: &[u8]) -> Result<Vec<u8>, Error>;
    fn stream(&self, to: Ipv4Addr, path: &str, body: &[u8]) -> Result<Body, Error>;
    fn get_local(&self, url: &str) -> Result<Value, Error>;
}

impl Web {
    pub fn new() -> Web {
        let config = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0)
            .max_redirects_will_error(false)
            .proxy(None)
            .timeout_connect(Some(CONNECT))
            .max_idle_connections(4)
            .max_idle_connections_per_host(1)
            .user_agent("valve-oil")
            .build();
        Web {
            agent: ureq::Agent::with_parts(config, DefaultConnector::new(), Literal),
            #[cfg(test)]
            net: None,
        }
    }

    /// The time everything between the printers goes by.
    pub fn now(&self) -> Instant {
        #[cfg(test)]
        if let Some(net) = &self.net {
            return net.now();
        }
        Instant::now()
    }

    /// GET `path` of another printer, a JSON answer of at most `limit` bytes, or null for one that isn't JSON.
    pub fn greeting(&self, address: Ipv4Addr, path: &str, limit: usize, wait: Duration) -> Result<Value, Error> {
        let request = self
            .agent
            .get(url(address, path)?)
            .config()
            .timeout_global(Some(wait))
            .build();
        let answer = whole(request.call(), limit)?;
        Ok(serde_json::from_slice(&answer).unwrap_or(Value::Null))
    }

    /// POST `body` to `path` of another printer.
    pub fn post(&self, address: Ipv4Addr, path: &str, body: &[u8], wait: Duration) -> Result<Vec<u8>, Error> {
        #[cfg(test)]
        if let Some(net) = &self.net {
            return net.post(address, path, body);
        }
        let request = self
            .agent
            .post(url(address, path)?)
            .config()
            .timeout_global(Some(wait))
            .build()
            .header("Content-Type", "application/octet-stream");
        whole(request.send(body), MAX_ANSWER)
    }

    /// POST `body` to `path` of another printer, and read the answer as it comes. `wait` is for the answer's start and
    /// then for each part of it.
    pub fn stream(&self, address: Ipv4Addr, path: &str, body: &[u8], wait: Duration) -> Result<Body, Error> {
        #[cfg(test)]
        if let Some(net) = &self.net {
            return net.stream(address, path, body);
        }
        let answer = self
            .agent
            .post(url(address, path)?)
            .config()
            .timeout_recv_response(Some(wait))
            .timeout_per_read(Some(wait))
            .build()
            .header("Content-Type", "application/octet-stream")
            .send(body)
            .map_err(away)?;
        match answer.status().as_u16() {
            200 => Ok(Body(Box::new(answer.into_body().into_reader()))),
            // Its body says which number to use after a restart there.
            status => Err(whole(Ok(answer), MAX_ANSWER)
                .err()
                .unwrap_or(Error::Status(status, Vec::new()))),
        }
    }

    /// GET `url` of one of this printer's own services, with `headers`.
    pub fn get_local(&self, url: &str, headers: &[(&str, &str)], wait: Duration) -> Result<Value, Error> {
        #[cfg(test)]
        if let Some(net) = &self.net {
            return net.get_local(url);
        }
        let mut request = self.agent.get(url).config().timeout_global(Some(wait)).build();
        for (name, value) in headers {
            request = request.header(*name, *value);
        }
        json(&whole(request.call(), MAX_ANSWER)?)
    }

    /// POST `body` as JSON to one of this printer's own services.
    pub fn post_local(
        &self,
        url: &str,
        headers: &[(&str, &str)],
        body: &Value,
        wait: Duration,
    ) -> Result<Value, Error> {
        let mut request = self
            .agent
            .post(url)
            .config()
            .timeout_global(Some(wait))
            .build()
            .header("Content-Type", "application/json");
        for (name, value) in headers {
            request = request.header(*name, *value);
        }
        json(&whole(request.send(pyjson::dumps(body).as_bytes()), MAX_ANSWER)?)
    }
}

fn url(address: Ipv4Addr, path: &str) -> Result<String, Error> {
    if !allowed(address) {
        return Err(Error::Away(format!("{address} isn't on a local network")));
    }
    Ok(format!("http://{address}/vo-peer/v1/{path}"))
}

fn away(error: ureq::Error) -> Error {
    Error::Away(error.to_string())
}

fn json(body: &[u8]) -> Result<Value, Error> {
    serde_json::from_slice(body).map_err(|_| Error::Away("the answer wasn't JSON".into()))
}

fn whole(answer: Result<ureq::http::Response<ureq::Body>, ureq::Error>, limit: usize) -> Result<Vec<u8>, Error> {
    let mut answer = answer.map_err(away)?;
    let status = answer.status().as_u16();
    let mut body = Vec::new();
    let read = answer
        .body_mut()
        .as_reader()
        .take(limit as u64 + 1)
        .read_to_end(&mut body);
    if status != 200 {
        body.truncate(limit);
        return Err(Error::Status(status, body));
    }
    read.map_err(|error| Error::Away(error.to_string()))?;
    if body.len() > limit {
        return Err(Error::Away("the answer was too long".into()));
    }
    Ok(body)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::net::TcpListener;

    #[test]
    fn only_local_addresses_are_asked() {
        for good in ["192.168.1.20", "10.0.0.5", "172.16.3.4", "169.254.10.1", "100.100.4.2"] {
            assert!(allowed(good.parse().unwrap()), "{good}");
        }
        for bad in [
            "8.8.8.8",
            "127.0.0.1",
            "0.0.0.0",
            "255.255.255.255",
            "224.0.0.1",
            "172.32.0.1",
            "100.128.0.1",
        ] {
            assert!(!allowed(bad.parse().unwrap()), "{bad}");
            assert!(url(bad.parse().unwrap(), "hello").is_err());
        }
    }

    #[test]
    fn an_address_is_read_as_operators_paste_it() {
        let address = Ok(Ipv4Addr::new(192, 168, 1, 20));
        for text in [
            "192.168.1.20",
            " http://192.168.1.20/ ",
            "192.168.1.20:80",
            "http://192.168.1.20/#/files",
        ] {
            assert_eq!(typed(text), address, "{text}");
        }
        for text in [
            "",
            "http://",
            "192.168.1.20:8080",
            "1.1.1.1",
            "127.0.0.1",
            "a b",
            "[::1]",
        ] {
            assert!(typed(text).is_err(), "{text}");
        }
    }

    #[test]
    fn a_redirect_isnt_followed_and_a_long_answer_is_refused() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let base = format!("http://{}", listener.local_addr().unwrap());
        let serving = std::thread::spawn(move || {
            for head in ["302 Found\r\nLocation: /other", "200 OK"] {
                let (mut stream, _) = listener.accept().unwrap();
                let mut request = [0u8; 1024];
                let _ = stream.read(&mut request).unwrap();
                let body = "7".repeat(MAX_ANSWER + 1);
                let _ = write!(
                    stream,
                    "HTTP/1.1 {head}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
            }
        });
        let web = Web::new();
        let wait = Duration::from_secs(5);
        assert!(matches!(web.get_local(&base, &[], wait), Err(Error::Status(302, _))));
        assert!(matches!(web.get_local(&base, &[], wait), Err(Error::Away(_))));
        serving.join().unwrap();
    }
}
