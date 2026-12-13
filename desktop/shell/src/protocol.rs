//! Minimal loopback HTTP/1.0 client and JSON parser for FSNE boot and app-control routes.
//!
//! Uses direct `TcpStream` to `127.0.0.1:<port>` so corporate HTTP proxies are never consulted.

#![cfg_attr(not(windows), allow(dead_code))]

use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::time::Duration;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BootSnapshot {
    pub ready: bool,
    pub progress: String,
    pub error: Option<String>,
    pub seq: Option<i64>,
    pub pid: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AppSnapshot {
    pub app: String,
    pub instance: String,
    pub state: String,
    pub updating: bool,
    pub desktop_ready: bool,
    pub pid: Option<u32>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BackendExitKind {
    Clean,
    Crashed(u32),
}

pub fn classify_backend_exit(exit_code: Option<u32>) -> BackendExitKind {
    match exit_code {
        Some(0) => BackendExitKind::Clean,
        Some(code) => BackendExitKind::Crashed(code),
        None => BackendExitKind::Crashed(1),
    }
}

pub fn loopback_http(
    port: u16,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: Option<&[u8]>,
    timeout: Duration,
) -> Option<(u16, Vec<u8>)> {
    let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, port));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    stream.set_read_timeout(Some(timeout)).ok()?;
    stream.set_write_timeout(Some(timeout)).ok()?;

    let mut req = format!("{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n");
    for (k, v) in headers {
        req.push_str(k);
        req.push_str(": ");
        req.push_str(v);
        req.push_str("\r\n");
    }
    if let Some(payload) = body {
        req.push_str(&format!("Content-Length: {}\r\n", payload.len()));
    }
    req.push_str("\r\n");

    let mut wire = Vec::with_capacity(req.len() + body.map_or(0, <[u8]>::len));
    wire.extend_from_slice(req.as_bytes());
    if let Some(payload) = body {
        wire.extend_from_slice(payload);
    }
    stream.write_all(&wire).ok()?;
    let _ = stream.flush();

    let mut raw = Vec::with_capacity(4096);
    stream.read_to_end(&mut raw).ok()?;
    parse_http_response(&raw)
}

fn parse_http_response(raw: &[u8]) -> Option<(u16, Vec<u8>)> {
    let sep = raw.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = std::str::from_utf8(&raw[..sep]).ok()?;
    let status_line = head.lines().next()?;
    let mut parts = status_line.split_whitespace();
    let _http = parts.next()?;
    let code: u16 = parts.next()?.parse().ok()?;
    Some((code, raw[sep + 4..].to_vec()))
}

pub fn get_boot_status(port: u16, app_path: &str) -> Option<BootSnapshot> {
    let path = format!("{app_path}__boot");
    let (status, body) = loopback_http(port, "GET", &path, &[], None, Duration::from_secs(2))?;
    if status != 200 {
        return None;
    }
    parse_boot_snapshot(std::str::from_utf8(&body).ok()?)
}

pub fn wait_boot_change(
    port: u16,
    app_path: &str,
    since: Option<i64>,
    timeout_secs: f32,
) -> Option<BootSnapshot> {
    let path = match since {
        Some(seq) => format!("{app_path}__boot/wait?since={seq}&timeout={timeout_secs:.1}"),
        None => format!("{app_path}__boot/wait?timeout={timeout_secs:.1}"),
    };
    let read_timeout = Duration::from_secs_f32(timeout_secs + 2.0);
    let (status, body) = loopback_http(port, "GET", &path, &[], None, read_timeout)?;
    if status != 200 {
        return None;
    }
    parse_boot_snapshot(std::str::from_utf8(&body).ok()?)
}

pub fn get_app_status(port: u16, app_path: &str) -> Option<AppSnapshot> {
    let path = format!("{app_path}api/app");
    let (status, body) = loopback_http(port, "GET", &path, &[], None, Duration::from_secs(2))?;
    if status != 200 {
        return None;
    }
    parse_app_snapshot(std::str::from_utf8(&body).ok()?)
}

pub fn post_window_ready(
    port: u16,
    app_path: &str,
    nonce: &str,
    hwnd: isize,
    pid: u32,
    created: &str,
) -> bool {
    let path = format!("{app_path}api/app/window-ready");
    let payload = format!(
        "{{\"hwnd\":{hwnd},\"pid\":{pid},\"created\":\"{}\"}}",
        escape_json_str(created)
    );
    let headers = [
        ("Content-Type", "application/json"),
        ("X-FSNE-Control", nonce),
    ];
    matches!(
        loopback_http(
            port,
            "POST",
            &path,
            &headers,
            Some(payload.as_bytes()),
            Duration::from_secs(5),
        ),
        Some((200, _))
    )
}

pub fn parse_startup_failure_line(line: &str) -> Option<(String, String)> {
    let json = line.strip_prefix("FSNE_STARTUP_FAILURE ")?;
    let code = extract_json_string(json, "code")?;
    let message = extract_json_string(json, "message")?;
    Some((code, message))
}

pub fn parse_boot_snapshot(json: &str) -> Option<BootSnapshot> {
    let ready = extract_json_bool(json, "ready")?;
    let progress = extract_json_string(json, "progress").unwrap_or_default();
    let error = extract_json_string(json, "error");
    let seq = extract_json_i64(json, "seq");
    let pid = extract_json_i64(json, "pid")
        .filter(|&v| v > 0)
        .and_then(|v| u32::try_from(v).ok());
    Some(BootSnapshot {
        ready,
        progress,
        error,
        seq,
        pid,
    })
}

pub fn parse_app_snapshot(json: &str) -> Option<AppSnapshot> {
    let app = extract_json_string(json, "app")?;
    let instance = extract_json_string(json, "instance")?;
    let state = extract_json_string(json, "state")?;
    let updating = extract_json_bool(json, "updating").unwrap_or(false);
    let desktop_ready = extract_json_bool(json, "desktop_ready").unwrap_or(false);
    let pid = extract_json_i64(json, "pid")
        .filter(|&v| v > 0)
        .and_then(|v| u32::try_from(v).ok());
    Some(AppSnapshot {
        app,
        instance,
        state,
        updating,
        desktop_ready,
        pid,
    })
}

fn escape_json_str(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for ch in input.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use std::fmt::Write;
                let _ = write!(&mut out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out
}

/// Find the value slice immediately following a top-level-like `"key":` token in a flat JSON object.
fn find_json_value<'a>(json: &'a str, key: &str) -> Option<&'a str> {
    let bytes = json.as_bytes();
    let mut i = 0;
    let mut depth: i32 = 0;
    while i < bytes.len() {
        match bytes[i] {
            b'{' | b'[' => {
                depth += 1;
                i += 1;
            }
            b'}' | b']' => {
                depth -= 1;
                i += 1;
            }
            b'"' => {
                let (text, next_i) = parse_json_string_at(json, i)?;
                i = next_i;
                if depth == 1 && text == key {
                    let rest = json[i..].trim_start();
                    if let Some(after_colon) = rest.strip_prefix(':') {
                        return Some(after_colon.trim_start());
                    }
                }
            }
            _ => i += 1,
        }
    }
    None
}

fn parse_json_string_at(json: &str, start: usize) -> Option<(String, usize)> {
    let bytes = json.as_bytes();
    if bytes.get(start) != Some(&b'"') {
        return None;
    }
    let mut out = String::new();
    let mut i = start + 1;
    while i < bytes.len() {
        let ch = json[i..].chars().next()?;
        i += ch.len_utf8();
        match ch {
            '"' => return Some((out, i)),
            '\\' => {
                let esc = json[i..].chars().next()?;
                i += esc.len_utf8();
                match esc {
                    '"' => out.push('"'),
                    '\\' => out.push('\\'),
                    '/' => out.push('/'),
                    'b' => out.push('\u{0008}'),
                    'f' => out.push('\u{000C}'),
                    'n' => out.push('\n'),
                    'r' => out.push('\r'),
                    't' => out.push('\t'),
                    'u' => {
                        let hex = json.get(i..i + 4)?;
                        let code = u16::from_str_radix(hex, 16).ok()?;
                        i += 4;
                        if let Some(decoded) = char::from_u32(u32::from(code)) {
                            out.push(decoded);
                        }
                    }
                    _ => return None,
                }
            }
            other => out.push(other),
        }
    }
    None
}

fn extract_json_string(json: &str, key: &str) -> Option<String> {
    let val = find_json_value(json, key)?;
    if val.starts_with("null") {
        return None;
    }
    parse_json_string_at(val, 0).map(|(s, _)| s)
}

fn extract_json_bool(json: &str, key: &str) -> Option<bool> {
    let val = find_json_value(json, key)?;
    if val.starts_with("true") {
        Some(true)
    } else if val.starts_with("false") {
        Some(false)
    } else {
        None
    }
}

fn extract_json_i64(json: &str, key: &str) -> Option<i64> {
    let val = find_json_value(json, key)?;
    let end = val
        .find(|c: char| !c.is_ascii_digit() && c != '-')
        .unwrap_or(val.len());
    val[..end].parse().ok()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;
    use std::thread;

    #[test]
    fn parses_boot_and_app_snapshots_ignoring_nested_keys() {
        let boot_json = r#"{"ready":false,"progress":"Opening \"your\" data","error":null,"painted":[],"seq":4,"pid":14820}"#;
        let boot = parse_boot_snapshot(boot_json).unwrap();
        assert_eq!(
            boot,
            BootSnapshot {
                ready: false,
                progress: "Opening \"your\" data".to_string(),
                error: None,
                seq: Some(4),
                pid: Some(14820),
            }
        );

        let app_json = r#"{"app":"fsne","instance":"abc123","state":"ready","updating":false,"desktop_ready":true,"pid":20536,"storage":{"state":"nested","pid":999}}"#;
        let app = parse_app_snapshot(app_json).unwrap();
        assert_eq!(app.app, "fsne");
        assert_eq!(app.instance, "abc123");
        assert_eq!(app.state, "ready");
        assert!(!app.updating);
        assert!(app.desktop_ready);
        assert_eq!(app.pid, Some(20536));
    }

    #[test]
    fn classifies_clean_and_unexpected_backend_exits() {
        assert_eq!(classify_backend_exit(Some(0)), BackendExitKind::Clean);
        assert_eq!(classify_backend_exit(Some(1)), BackendExitKind::Crashed(1));
        assert_eq!(classify_backend_exit(Some(3221225477)), BackendExitKind::Crashed(3221225477));
        assert_eq!(classify_backend_exit(None), BackendExitKind::Crashed(1));
    }

    #[test]
    fn parses_startup_failure_marker() {
        let line = r#"FSNE_STARTUP_FAILURE {"code": "bind_conflict", "message": "Port 8770 is in use."}"#;
        let (code, msg) = parse_startup_failure_line(line).unwrap();
        assert_eq!(code, "bind_conflict");
        assert_eq!(msg, "Port 8770 is in use.");
    }

    #[test]
    fn loopback_client_roundtrips_window_ready() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        let handle = thread::spawn(move || {
            let (mut sock, _) = listener.accept().unwrap();
            let mut req_bytes = Vec::new();
            let mut buf = [0u8; 2048];
            loop {
                let n = sock.read(&mut buf).unwrap();
                if n == 0 {
                    break;
                }
                req_bytes.extend_from_slice(&buf[..n]);
                if let Some(sep) = req_bytes.windows(4).position(|w| w == b"\r\n\r\n") {
                    if req_bytes[sep + 4..].ends_with(b"}") {
                        break;
                    }
                }
            }
            let req = String::from_utf8_lossy(&req_bytes).to_string();
            sock.write_all(b"HTTP/1.0 200 OK\r\nContent-Length: 17\r\n\r\n{\"accepted\":true}")
                .unwrap();
            let _ = sock.flush();
            req
        });

        let ok = post_window_ready(port, "/fsne/", "nonce-xyz", 12345, 678, "133700000");
        assert!(ok);
        let req = handle.join().unwrap();
        assert!(req.contains("POST /fsne/api/app/window-ready HTTP/1.0"));
        assert!(req.contains("X-FSNE-Control: nonce-xyz"));
        assert!(req.contains(r#"{"hwnd":12345,"pid":678,"created":"133700000"}"#));
    }
}
