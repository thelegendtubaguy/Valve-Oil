//! Valve Oil's status service (`installer/system/vo_status.py`) on 127.0.0.1:7133: `GET api/<route>` and
//! `POST api/<route>` with a JSON body, every request carrying `X-Valve-Oil: status` as VO UI's do. Updates,
//! uninstall, Wi-Fi, and the printer's model name come from here.

use serde_json::Value;
use std::time::Duration;

pub const ADDRESS: &str = "127.0.0.1:7133";
const TIMEOUT: Duration = Duration::from_secs(15);

/// An answer: the HTTP status and the JSON body (Null when there was none).
#[derive(Debug, Clone, PartialEq)]
pub struct Answer {
    pub status: u16,
    pub body: Value,
}

/// `GET api/<route>`.
pub fn get(route: &str) -> Result<Answer, String> {
    request(&vo_common::net::local(ADDRESS), "status", TIMEOUT, "GET", route, None)
}

/// `POST api/<route>` with a JSON body.
pub fn post(route: &str, body: &Value) -> Result<Answer, String> {
    request(&vo_common::net::local(ADDRESS), "status", TIMEOUT, "POST", route, Some(body))
}

/// One request to a Valve Oil service at `address`, whose name its `X-Valve-Oil` header carries. Blocks for up to
/// `timeout`; call it off the drawing thread.
pub fn request(
    address: &str,
    service: &str,
    timeout: Duration,
    method: &str,
    route: &str,
    body: Option<&Value>,
) -> Result<Answer, String> {
    let (status, body) = exchange(address, service, timeout, method, route, body)?;
    let body = if body.iter().all(u8::is_ascii_whitespace) {
        Value::Null
    } else {
        serde_json::from_slice(&body).map_err(|e| format!("{service} service: {e}"))?
    };
    Ok(Answer { status, body })
}

/// The bytes at `route` of a service, such as a picture's, or None when it answers that there are none.
pub fn bytes(address: &str, service: &str, timeout: Duration, route: &str) -> Result<Option<Vec<u8>>, String> {
    let (status, body) = exchange(address, service, timeout, "GET", route, None)?;
    Ok((status == 200).then_some(body))
}

/// An answer's status and its body's bytes.
fn exchange(
    address: &str,
    service: &str,
    timeout: Duration,
    method: &str,
    route: &str,
    body: Option<&Value>,
) -> Result<(u16, Vec<u8>), String> {
    let client = vo_moonraker::http::Client::new(&format!("http://{address}"));
    let answer = client.exchange(method, &format!("/api/{route}"), ("X-Valve-Oil", service), body, timeout);
    answer.map_err(|e| format!("{service} service: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    /// A service that answers one request with `answer`, and what it was asked. It asks from a stack as small as the
    /// app's threads have.
    fn asked(answer: &'static [u8], body: Option<Value>) -> (Result<Answer, String>, String) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap().to_string();
        let method = if body.is_some() { "POST" } else { "GET" };
        let ask = move || request(&address, "status", TIMEOUT, method, "check-now", body.as_ref());
        let ask = std::thread::Builder::new().stack_size(128 * 1024).spawn(ask).unwrap();
        let (mut conn, _) = listener.accept().unwrap();
        let (mut got, mut buf) = (Vec::new(), [0u8; 4096]);
        // The whole request, with a POST's two-byte body, before answering.
        while !got.ends_with(if method == "POST" { b"\r\n\r\n{}" } else { b"\r\n\r\n" }) {
            let n = conn.read(&mut buf).unwrap();
            assert!(n > 0, "the request ended early");
            got.extend_from_slice(&buf[..n]);
        }
        conn.write_all(answer).unwrap();
        drop(conn);
        (ask.join().unwrap(), String::from_utf8(got).unwrap())
    }

    #[test]
    fn sends_the_header_vo_ui_sends() {
        let (answer, sent) = asked(b"HTTP/1.0 200 OK\r\n\r\n{\"ok\":true}", Some(json!({})));
        assert_eq!(answer.unwrap().body, json!({"ok": true}));
        assert!(sent.starts_with("POST /api/check-now HTTP/1.1\r\n"));
        assert!(sent.to_lowercase().contains("x-valve-oil: status\r\n"));
        // The services refuse a POST without it.
        assert!(sent.to_lowercase().contains("content-type: application/json\r\n"), "{sent}");
        assert!(sent.ends_with("\r\n\r\n{}"));
    }

    #[test]
    fn an_answer_is_its_status_and_its_body_whatever_the_status() {
        let refused =
            b"HTTP/1.1 409 Conflict\r\nTransfer-Encoding: chunked\r\n\r\n6\r\n{\"a\":1\r\n1\r\n}\r\n0\r\n\r\n";
        assert_eq!(asked(refused, None).0, Ok(Answer { status: 409, body: json!({"a": 1}) }));
        let empty = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n";
        assert_eq!(asked(empty, None).0, Ok(Answer { status: 200, body: Value::Null }));
        assert!(asked(b"garbage", None).0.is_err());
    }
}
