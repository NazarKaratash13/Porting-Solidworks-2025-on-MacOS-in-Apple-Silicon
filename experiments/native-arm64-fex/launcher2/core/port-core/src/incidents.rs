//! What went wrong in SOLIDWORKS sessions (written by the engine's incidents.py), and the report made of one.
//!
//! `logs/incidents/<date>-<time>-<kind>/incident.json` is an incident. What the user decided about it is in the
//! file `state` beside it. A report is a Sentry envelope: the event, and as attachments what the user saw in the
//! preview. The core only builds it; the app sends it, and only with the user's consent. The address (DSN) lets
//! anyone hand in reports and nobody read them, so it can be part of the app.
//!
//! Every text goes through [`redact`] first. The event names no user and asks Sentry not to keep the IP address.

use crate::state::{self, Roots};
use crate::{redact, CoreError, CoreResult};
use serde::Serialize;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

const PICTURE_LIMIT: u64 = 8 << 20;
const TEXT_LIMIT: usize = 512 << 10;

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Incident {
    /// The name of its folder.
    pub id: String,
    /// "crash", "hang", "exit", "display", "helper-crash".
    pub kind: String,
    pub time: String,
    pub title: String,
    /// "new", "sent" or "dismissed".
    pub state: String,
    /// Another incident with the same cause was sent from this version of the port.
    pub known: bool,
}

fn folder(roots: &Roots) -> PathBuf {
    roots.logs.join("incidents")
}

/// The folder of an incident; its id must be a name the engine gives, not a path.
fn incident_folder(roots: &Roots, id: &str) -> CoreResult<PathBuf> {
    let valid = id.len() > 16
        && id.bytes().enumerate().all(|(i, b)| match i {
            8 | 15 => b == b'-',
            0..=14 => b.is_ascii_digit(),
            _ => b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-',
        });
    let path = folder(roots).join(id);
    if !valid || !path.join("incident.json").is_file() {
        return Err(CoreError::new("not_found", id.to_string()));
    }
    Ok(path)
}

fn read(path: &Path) -> CoreResult<Value> {
    let bytes = std::fs::read(path.join("incident.json")).map_err(|e| CoreError::io("incident", e))?;
    Ok(serde_json::from_slice(&bytes)?)
}

fn state_of(path: &Path) -> String {
    match std::fs::read_to_string(path.join("state")).unwrap_or_default().trim() {
        s @ ("sent" | "dismissed") => s.to_string(),
        _ => "new".into(),
    }
}

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("")
}

/// All incidents, the newest first.
pub fn list(roots: &Roots) -> Vec<Incident> {
    let Ok(entries) = std::fs::read_dir(folder(roots)) else { return Vec::new() };
    let mut found: Vec<(Incident, (String, String))> = entries
        .flatten()
        .filter_map(|e| {
            let id = e.file_name().into_string().ok()?;
            let path = incident_folder(roots, &id).ok()?;
            let v = read(&path).ok()?;
            let cause = (v["fingerprint"].to_string(), text(&v, "port").to_string());
            let incident =
                Incident { id, kind: text(&v, "kind").into(), time: text(&v, "time").into(), title: text(&v, "title").into(), state: state_of(&path), known: false };
            Some((incident, cause))
        })
        .collect();
    let sent: Vec<_> = found.iter().filter(|(i, _)| i.state == "sent").map(|(_, c)| c.clone()).collect();
    for (incident, cause) in &mut found {
        incident.known = sent.contains(cause);
    }
    found.sort_by(|a, b| b.0.id.cmp(&a.0.id));
    found.into_iter().map(|(i, _)| i).collect()
}

pub fn mark(roots: &Roots, id: &str, new: &str) -> CoreResult<()> {
    if !["new", "sent", "dismissed"].contains(&new) {
        return Err(CoreError::bad_args(format!("state {new}")));
    }
    state::write_atomic(&incident_folder(roots, id)?.join("state"), new.as_bytes())
}

/// The same JSON with every text redacted.
fn redacted(v: &Value, names: &[String]) -> Value {
    match v {
        Value::String(s) => Value::String(redact::redact(s, names)),
        Value::Array(a) => Value::Array(a.iter().map(|v| redacted(v, names)).collect()),
        Value::Object(o) => Value::Object(o.iter().map(|(k, v)| (k.clone(), redacted(v, names))).collect()),
        other => other.clone(),
    }
}

/// The attachments of a report: (file name, text), as they will be sent.
fn attachments(path: &Path, incident: &Value, names: &[String]) -> CoreResult<Vec<(&'static str, String)>> {
    let mut out = vec![("incident.json", serde_json::to_string_pretty(incident)?)];
    if let Ok(sample) = std::fs::read(path.join("sample.txt")) {
        let sample = String::from_utf8_lossy(&sample[..sample.len().min(TEXT_LIMIT)]).into_owned();
        out.push(("sample.txt", redact::redact(&sample, names)));
    }
    Ok(out)
}

/// Everything a report of this incident holds, for the user to read before it is sent.
pub fn preview(roots: &Roots, id: &str, names: &[String]) -> CoreResult<String> {
    let path = incident_folder(roots, id)?;
    let incident = redacted(&read(&path)?, names);
    let parts = attachments(&path, &incident, names)?;
    Ok(parts.iter().map(|(name, text)| format!("── {name}\n{text}\n")).collect::<Vec<_>>().join("\n"))
}

#[derive(Debug, PartialEq)]
struct Dsn {
    url: String,
    key: String,
}

/// `https://KEY@HOST/PATH/PROJECT` → the address envelopes go to.
fn parse_dsn(dsn: &str) -> CoreResult<Dsn> {
    let bad = || CoreError::bad_args("report address");
    let (key, rest) = dsn.trim().strip_prefix("https://").and_then(|r| r.split_once('@')).ok_or_else(bad)?;
    let (base, project) = rest.rsplit_once('/').ok_or_else(bad)?;
    let (host, path) = base.split_once('/').map_or((base, String::new()), |(h, p)| (h, format!("/{p}")));
    let plain = |s: &str, more: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || more.contains(c));
    if !plain(key, "") || !plain(host, ".-:") || !plain(project, "") || !path.chars().all(|c| c.is_ascii_alphanumeric() || "/-_.".contains(c)) {
        return Err(bad());
    }
    Ok(Dsn { url: format!("https://{host}{path}/api/{project}/envelope/"), key: key.into() })
}

/// 32 hexadecimal digits that are the same each time this report is sent, so a repeated try is no second report.
fn event_id(seed: &[&str]) -> String {
    let mut hash = Sha256::new();
    for part in seed {
        hash.update(part.as_bytes());
        hash.update([0]);
    }
    hash.finalize().iter().take(16).map(|b| format!("{b:02x}")).collect()
}

fn frame(f: &Value) -> Value {
    json!({
        "function": f["function"].as_str().or(f["rva"].as_str()).unwrap_or("?"),
        "module": f["module"].as_str().unwrap_or("unknown"),
        "instruction_addr": f["address"],
        "in_app": f["module"].is_string(),
    })
}

fn event(id: &str, incident: &Value, comment: &str, language: &str) -> Value {
    let kind = text(incident, "kind");
    let mut tags = Map::new();
    for (tag, key) in [("kind", "kind"), ("phase", "phase"), ("program", "program"), ("mac", "mac"), ("chip", "chip")] {
        if !text(incident, key).is_empty() {
            tags.insert(tag.into(), incident[key].clone());
        }
    }
    for setting in incident["settings"].as_array().into_iter().flatten().filter_map(Value::as_str) {
        if let Some((k, v)) = setting.split_once('=') {
            tags.insert(k.into(), v.into());
        }
    }
    tags.insert("launcher_language".into(), language.into());
    let mut e = json!({
        "event_id": id,
        "timestamp": incident["time"],
        "platform": "other",
        "level": match kind { "crash" | "hang" => "fatal", "display" => "warning", _ => "error" },
        "logger": "port",
        "release": format!("solidworks-port@{}", text(incident, "port")),
        "tags": tags,
        "contexts": {
            "os": {"type": "os", "name": "macOS", "version": incident["macos"]},
            "device": {"type": "device", "model": incident["mac"], "arch": "arm64"},
        },
        "sdk": {"name": "port-launcher", "version": crate::CORE_VERSION, "settings": {"infer_ip": "never"}},
        "extra": {"seconds": incident["seconds"], "journal": incident["journal"], "comment": comment},
    });
    if incident["fingerprint"].as_array().is_some_and(|f| !f.is_empty()) {
        e["fingerprint"] = incident["fingerprint"].clone();
    }
    let title = text(incident, "title");
    match incident["frames"].as_array() {
        Some(frames) => {
            // Sentry wants the oldest call first.
            let frames: Vec<Value> = frames.iter().rev().map(frame).collect();
            e["exception"] = json!({"values": [{
                "type": incident["exception"]["text"].as_str().unwrap_or(kind),
                "value": title,
                "mechanism": {"type": "wine", "handled": false},
                "stacktrace": {"frames": frames},
            }]});
        }
        None => e["message"] = json!({"formatted": if title.is_empty() { comment.lines().next().unwrap_or(kind) } else { title }}),
    }
    e
}

/// What the app sends: the file `body` to `url` with the header `X-Sentry-Auth: auth`.
#[derive(Debug, Serialize)]
pub struct Report {
    pub url: String,
    pub auth: String,
    pub body: String,
}

pub struct Request<'a> {
    pub dsn: &'a str,
    /// An incident; without one the report is the user's own ("Report a problem").
    pub id: Option<&'a str>,
    /// What the user wrote, and for a report of their own the facts about the Mac below it.
    pub comment: &'a str,
    pub names: &'a [String],
    pub picture: Option<&'a Path>,
    pub language: &'a str,
    pub version: &'a str,
}

pub fn report(roots: &Roots, r: &Request) -> CoreResult<Report> {
    let dsn = parse_dsn(r.dsn)?;
    let comment = redact::redact(r.comment, r.names);
    let (incident, parts) = match r.id {
        Some(id) => {
            let path = incident_folder(roots, id)?;
            let incident = redacted(&read(&path)?, r.names);
            let parts = attachments(&path, &incident, r.names)?;
            (incident, parts)
        }
        None => {
            let title = comment.lines().next().unwrap_or("").chars().take(120).collect::<String>();
            let now = crate::dates::now_utc();
            // Reports in the user's own words are not grouped with each other.
            (json!({"kind": "report", "time": now, "port": r.version, "title": title, "fingerprint": ["report", now, title]}), Vec::new())
        }
    };
    let id = event_id(&[r.id.unwrap_or("report"), text(&incident, "time"), &incident["fingerprint"].to_string(), &comment]);
    let mut body = Vec::new();
    let mut item = |header: Value, payload: &[u8]| {
        body.extend_from_slice(header.to_string().as_bytes());
        body.push(b'\n');
        body.extend_from_slice(payload);
        body.push(b'\n');
    };
    let payload = event(&id, &incident, &comment, r.language).to_string();
    // The envelope's own header is a line without a payload: written as one with the first item.
    let first = json!({"type": "event", "content_type": "application/json", "length": payload.len()}).to_string();
    item(json!({"event_id": id}), first.as_bytes());
    body.extend_from_slice(payload.as_bytes());
    body.push(b'\n');
    let mut attach = |name: &str, kind: &str, data: &[u8]| {
        let header = json!({"type": "attachment", "length": data.len(), "filename": name, "content_type": kind});
        body.extend_from_slice(header.to_string().as_bytes());
        body.push(b'\n');
        body.extend_from_slice(data);
        body.push(b'\n');
    };
    if r.id.is_none() {
        attach("report.txt", "text/plain", comment.as_bytes());
    }
    for (name, text) in &parts {
        attach(name, if name.ends_with(".json") { "application/json" } else { "text/plain" }, text.as_bytes());
    }
    if let Some(picture) = r.picture {
        let size = std::fs::metadata(picture).map_err(|e| CoreError::io("picture", e))?.len();
        if size > PICTURE_LIMIT {
            return Err(CoreError::new("picture_too_large", size.to_string()));
        }
        attach("picture.png", "image/png", &std::fs::read(picture).map_err(|e| CoreError::io("picture", e))?);
    }
    let file = roots.data.join("reports").join(format!("{id}.envelope"));
    state::write_atomic(&file, &body)?;
    Ok(Report {
        url: dsn.url,
        auth: format!("Sentry sentry_version=7, sentry_client=port-launcher/{}, sentry_key={}", crate::CORE_VERSION, dsn.key),
        body: file.to_string_lossy().into_owned(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const DSN: &str = "https://abc123@o1.ingest.de.sentry.io/42";

    fn roots(name: &str) -> Roots {
        let dir = std::env::temp_dir().join(format!("port-incidents-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        Roots { data: dir.join("data"), legacy: None, logs: dir.join("logs"), preview: false, home: None }
    }

    fn add(roots: &Roots, id: &str, incident: Value) {
        let path = folder(roots).join(id);
        std::fs::create_dir_all(&path).unwrap();
        std::fs::write(path.join("incident.json"), incident.to_string()).unwrap();
    }

    fn crash() -> Value {
        json!({"kind": "crash", "time": "2026-12-23T00:01:12+00:00", "port": "0.9.1", "program": "SLDWORKS.exe", "phase": "closing",
               "title": "SLDWORKS.exe: ACCESS_VIOLATION", "fingerprint": ["crash", "slduiu.dll+0x20"], "settings": ["graphics=maximum"],
               "exception": {"text": "ACCESS_VIOLATION reading 0x18"}, "journal": [], "log": ["err: open H:\\Проект\\Вал.SLDPRT by anna"],
               "frames": [{"address": "0x8020", "module": "slduiu.dll", "rva": "0x20", "function": null}, {"address": "0x10"}]})
    }

    /// The envelope read back the way a server does: header line, then items with their lengths.
    fn items(report: &Report) -> Vec<(Value, Vec<u8>)> {
        let data = std::fs::read(&report.body).unwrap();
        let line = |at: usize| at + data[at..].iter().position(|b| *b == b'\n').unwrap();
        let mut at = line(0) + 1;
        let mut out = Vec::new();
        while at < data.len() {
            let end = line(at);
            let header: Value = serde_json::from_slice(&data[at..end]).unwrap();
            let length = header["length"].as_u64().unwrap() as usize;
            out.push((header, data[end + 1..end + 1 + length].to_vec()));
            assert_eq!(data[end + 1 + length], b'\n');
            at = end + 2 + length;
        }
        out
    }

    #[test]
    fn addresses() {
        assert_eq!(parse_dsn(DSN).unwrap(), Dsn { url: "https://o1.ingest.de.sentry.io/api/42/envelope/".into(), key: "abc123".into() });
        assert_eq!(parse_dsn("https://k@host/a/b/7").unwrap().url, "https://host/a/b/api/7/envelope/");
        for bad in ["", "http://k@host/1", "https://host/1", "https://k@host", "https://k@/1", "https://k@host/1?x=2", "https://a:b@host/1"] {
            assert!(parse_dsn(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn list_and_marks() {
        let roots = roots("list");
        assert!(list(&roots).is_empty());
        add(&roots, "20261223-000112-crash", crash());
        add(&roots, "20261224-000112-crash", crash());
        add(&roots, "20261224-000113-hang", json!({"kind": "hang", "title": "t", "port": "0.9.1", "fingerprint": ["hang"]}));
        std::fs::create_dir_all(folder(&roots).join(".new-1")).unwrap();
        mark(&roots, "20261223-000112-crash", "sent").unwrap();
        let found = list(&roots);
        assert_eq!(found.iter().map(|i| (i.kind.as_str(), i.state.as_str(), i.known)).collect::<Vec<_>>(),
                   [("hang", "new", false), ("crash", "new", true), ("crash", "sent", true)]);
        for bad in ["", "..", "../../x", "20261223-000112-../..", "20261223-000119-crash"] {
            assert!(mark(&roots, bad, "sent").is_err(), "{bad}");
        }
        assert!(mark(&roots, "20261223-000112-crash", "gone").is_err());
    }

    #[test]
    fn a_report_is_an_envelope_without_personal_data() {
        let roots = roots("report");
        add(&roots, "20261223-000112-crash", crash());
        let names = ["anna".to_string()];
        let picture = roots.logs.join("p.png");
        std::fs::write(&picture, [0x89, b'P', 10, 10]).unwrap();
        let request = Request { dsn: DSN, id: Some("20261223-000112-crash"), comment: "Anna closed /Users/anna/Вал.SLDPRT", names: &names,
                                picture: Some(&picture), language: "ru", version: "0.9.1" };
        let sent = report(&roots, &request).unwrap();
        assert!(sent.auth.ends_with("sentry_key=abc123"));
        let parts = items(&sent);
        assert_eq!(parts.iter().map(|(h, _)| h["filename"].as_str().unwrap_or("event")).collect::<Vec<_>>(), ["event", "incident.json", "picture.png"]);
        assert_eq!(parts[2].1, [0x89, b'P', 10, 10]);
        let event: Value = serde_json::from_slice(&parts[0].1).unwrap();
        assert_eq!(event["exception"]["values"][0]["stacktrace"]["frames"][1]["module"], "slduiu.dll");
        assert_eq!(event["fingerprint"][1], "slduiu.dll+0x20");
        assert_eq!(event["tags"]["graphics"], "maximum");
        assert_eq!(event["sdk"]["settings"]["infer_ip"], "never");
        assert!(event.get("user").is_none());
        let shown = preview(&roots, "20261223-000112-crash", &names).unwrap();
        for text in [String::from_utf8_lossy(&parts[0].1).into_owned(), String::from_utf8_lossy(&parts[1].1).into_owned(), shown] {
            for private in ["Вал", "Проект", "anna", "Anna"] {
                assert!(!text.contains(private), "{private} in {text}");
            }
        }
        // Another try at the same report has the same number.
        assert_eq!(report(&roots, &request).unwrap().body, sent.body);
    }

    #[test]
    fn a_report_in_the_users_own_words() {
        let roots = roots("own");
        std::fs::create_dir_all(&roots.logs).unwrap();
        let mut request = Request { dsn: DSN, id: None, comment: "The tabs are black\nmacOS 26", names: &[], picture: None, language: "en", version: "0.9.1" };
        let parts = items(&report(&roots, &request).unwrap());
        let event: Value = serde_json::from_slice(&parts[0].1).unwrap();
        assert_eq!(event["message"]["formatted"], "The tabs are black");
        assert_eq!(parts[1].0["filename"], "report.txt");
        let large = roots.logs.join("large.png");
        std::fs::File::create(&large).unwrap().set_len(PICTURE_LIMIT + 1).unwrap();
        request.picture = Some(&large);
        assert_eq!(report(&roots, &request).unwrap_err().code, "picture_too_large");
    }
}
