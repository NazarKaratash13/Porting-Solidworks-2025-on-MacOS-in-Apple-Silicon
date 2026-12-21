//! Signed update feeds.
//!
//! A feed file (`update.json`) is `{"format": 1|2, "payload": base64(JSON), "signature": base64(Ed25519)}`.
//! Only the signature makes it genuine, not the host. Format 1 is what 0.7.x launchers read, so the first
//! release of this launcher still reaches them through their own updater. Format 2 adds:
//!
//! * `channel` — "stable" or "beta";
//! * `components` — parts of the port updated without a new launcher (engine scripts, graphics overlay,
//!   Wine modules, runtime), each with its own version, archive and checksum.

use crate::version::{self, Version};
use crate::{CoreError, CoreResult};
use base64::Engine as _;
use ed25519_dalek::{Signature, Signer, SigningKey, Verifier, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::io::Read;

#[derive(Debug, Deserialize, Serialize)]
pub struct Feed {
    pub format: u32,
    pub payload: String,
    pub signature: String,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Archive {
    pub url: String,
    pub size: u64,
    pub sha256: String,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Component {
    /// "engine", "overlay", "cadnativeui", "runtime"…
    pub id: String,
    pub version: String,
    pub archive: Archive,
    #[serde(default)]
    pub requires_launcher: Option<String>,
    #[serde(default)]
    pub notes: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Payload {
    pub product: String,
    pub version: String,
    pub archive: Archive,
    #[serde(default)]
    pub minimum_system: Option<String>,
    #[serde(default)]
    pub page: Option<String>,
    #[serde(default)]
    pub notes: BTreeMap<String, String>,
    #[serde(default)]
    pub feeds: Vec<String>,
    #[serde(default)]
    pub channel: Option<String>,
    #[serde(default)]
    pub components: Vec<Component>,
    #[serde(default)]
    pub published: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct CheckRequest {
    pub feed: String,
    pub keys: Vec<String>,
    pub product: String,
    pub current_version: String,
    pub system_version: String,
    #[serde(default)]
    pub installed_components: BTreeMap<String, String>,
    #[serde(default = "en")]
    pub language: String,
    #[serde(default)]
    pub accept_prerelease: bool,
}

fn en() -> String {
    "en".into()
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Release {
    pub version: String,
    /// Newer than the running launcher.
    pub newer: bool,
    pub prerelease: bool,
    pub archive: Archive,
    pub notes: Option<String>,
    pub page: Option<String>,
    pub feeds: Vec<String>,
    pub published: Option<String>,
    /// Components newer than the installed ones that this launcher can take.
    pub components: Vec<Component>,
}

pub fn allowed_url(url: &str) -> bool {
    if let Some(rest) = url.strip_prefix("https://") {
        return !rest.is_empty() && !rest.starts_with('/');
    }
    if let Some(rest) = url.strip_prefix("http://") {
        let host = rest.split(['/', ':']).next().unwrap_or("");
        let host = if rest.starts_with('[') { rest.split(']').next().map(|h| &h[1..]).unwrap_or("") } else { host };
        return matches!(host, "127.0.0.1" | "localhost" | "::1");
    }
    false
}

fn b64(text: &str) -> CoreResult<Vec<u8>> {
    base64::engine::general_purpose::STANDARD
        .decode(text.trim())
        .map_err(|_| CoreError::new("feed_invalid", "bad base64"))
}

fn valid_archive(a: &Archive) -> bool {
    allowed_url(&a.url) && (1..=(8u64 << 30)).contains(&a.size) && a.sha256.len() == 64 && a.sha256.chars().all(|c| matches!(c, '0'..='9' | 'a'..='f'))
}

/// The payload of a feed whose signature one of `keys` made.
pub fn open(feed_text: &str, keys: &[String]) -> CoreResult<Payload> {
    let feed: Feed = serde_json::from_str(feed_text).map_err(|e| CoreError::new("feed_invalid", e.to_string()))?;
    if !(1..=2).contains(&feed.format) {
        return Err(CoreError::new("feed_invalid", format!("format {}", feed.format)));
    }
    let payload = b64(&feed.payload)?;
    let signature = Signature::from_slice(&b64(&feed.signature)?).map_err(|_| CoreError::new("feed_signature", "bad signature"))?;
    let trusted = keys.iter().filter_map(|k| b64(k).ok()).filter_map(|k| <[u8; 32]>::try_from(k).ok()).filter_map(|k| VerifyingKey::from_bytes(&k).ok());
    let mut genuine = false;
    for key in trusted {
        if key.verify(&payload, &signature).is_ok() {
            genuine = true;
            break;
        }
    }
    if !genuine {
        return Err(CoreError::new("feed_signature", "no trusted key signed this feed"));
    }
    let p: Payload = serde_json::from_slice(&payload).map_err(|e| CoreError::new("feed_invalid", e.to_string()))?;
    if Version::parse(&p.version).is_none() || !valid_archive(&p.archive) {
        return Err(CoreError::new("feed_invalid", "bad version or archive"));
    }
    Ok(p)
}

pub fn check(req: &CheckRequest) -> CoreResult<Release> {
    let p = open(&req.feed, &req.keys)?;
    if p.product != req.product {
        return Err(CoreError::new("feed_product", format!("feed is for {}", p.product)));
    }
    if let Some(min) = &p.minimum_system {
        if Version::parse(&req.system_version) < Version::parse(min) {
            return Err(CoreError::new("feed_system", format!("needs macOS {min}")));
        }
    }
    let offered = Version::parse(&p.version).unwrap();
    let prerelease = offered.is_prerelease() || p.channel.as_deref() == Some("beta");
    let newer = version::is_newer(&p.version, &req.current_version) && (req.accept_prerelease || !prerelease);
    let components = p
        .components
        .iter()
        .filter(|c| valid_archive(&c.archive))
        .filter(|c| c.requires_launcher.as_ref().map_or(true, |r| !version::is_newer(r, &req.current_version)))
        .filter(|c| req.installed_components.get(&c.id).map_or(true, |v| version::is_newer(&c.version, v)))
        .cloned()
        .collect();
    Ok(Release {
        notes: pick_notes(&p.notes, &req.language),
        version: p.version,
        newer,
        prerelease,
        archive: p.archive,
        page: p.page.filter(|u| allowed_url(u)),
        feeds: p.feeds.into_iter().filter(|u| allowed_url(u)).collect(),
        published: p.published,
        components,
    })
}

/// Notes in `lang` ("pt-BR", then "pt"), else English, else any.
pub fn pick_notes(notes: &BTreeMap<String, String>, lang: &str) -> Option<String> {
    let base = lang.split('-').next().unwrap_or(lang);
    notes
        .get(lang)
        .or_else(|| notes.get(base))
        .or_else(|| notes.iter().find(|(k, _)| k.split('-').next() == Some(base)).map(|(_, v)| v))
        .or_else(|| notes.get("en"))
        .or_else(|| notes.values().next())
        .cloned()
}

/// SHA-256 and size of a downloaded file, compared with the feed.
pub fn verify_file(path: &str, sha256: &str, size: u64) -> CoreResult<()> {
    let mut file = std::fs::File::open(path).map_err(|e| CoreError::io("download", e))?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    let mut total = 0u64;
    loop {
        let n = file.read(&mut buf).map_err(|e| CoreError::io("download", e))?;
        if n == 0 {
            break;
        }
        total += n as u64;
        hasher.update(&buf[..n]);
    }
    let digest: String = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect();
    if total != size || digest != sha256 {
        return Err(CoreError::new("download_corrupt", format!("got {total} bytes, sha256 {digest}")));
    }
    Ok(())
}

/// Signs a payload into a feed file (tests and `port-cli feed-sign`; releases keep their key elsewhere).
pub fn sign(payload: &Payload, secret: &[u8; 32], format: u32) -> CoreResult<String> {
    let key = SigningKey::from_bytes(secret);
    let bytes = serde_json::to_vec(payload)?;
    let signature = key.sign(&bytes);
    let e = base64::engine::general_purpose::STANDARD;
    Ok(serde_json::to_string_pretty(&Feed { format, payload: e.encode(&bytes), signature: e.encode(signature.to_bytes()) })?)
}

pub fn public_key(secret: &[u8; 32]) -> String {
    base64::engine::general_purpose::STANDARD.encode(SigningKey::from_bytes(secret).verifying_key().to_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn payload(version: &str) -> Payload {
        Payload {
            product: "org.swv3.arm64-fex".into(),
            version: version.into(),
            archive: Archive { url: "https://example.org/a.zip".into(), size: 10, sha256: "a".repeat(64) },
            minimum_system: Some("14.0".into()),
            page: Some("https://example.org/r".into()),
            notes: [("en".to_string(), "Fixes".to_string()), ("ru".to_string(), "Исправления".to_string())].into(),
            feeds: vec!["http://evil.example/x".into(), "https://example.org/u.json".into()],
            channel: None,
            components: vec![Component {
                id: "engine".into(),
                version: "0.8.1".into(),
                archive: Archive { url: "https://example.org/e.zip".into(), size: 5, sha256: "b".repeat(64) },
                requires_launcher: Some("0.8.0".into()),
                notes: BTreeMap::new(),
            }],
            published: None,
        }
    }

    #[test]
    fn signed_feed() {
        let secret = [7u8; 32];
        let feed = sign(&payload("0.8.1"), &secret, 2).unwrap();
        let req = CheckRequest {
            feed: feed.clone(),
            keys: vec![public_key(&secret)],
            product: "org.swv3.arm64-fex".into(),
            current_version: "0.8.0".into(),
            system_version: "27.2.1".into(),
            installed_components: [("engine".to_string(), "0.8.0".to_string())].into(),
            language: "ru-RU".into(),
            accept_prerelease: false,
        };
        let r = check(&req).unwrap();
        assert!(r.newer);
        assert_eq!(r.notes.as_deref(), Some("Исправления"));
        assert_eq!(r.feeds, ["https://example.org/u.json"]);
        assert_eq!(r.components.len(), 1);

        let wrong_key = CheckRequest { keys: vec![public_key(&[8u8; 32])], ..req };
        assert_eq!(check(&wrong_key).unwrap_err().code, "feed_signature");
        let tampered = feed.replace("\"format\": 2", "\"format\": 1");
        assert!(open(&tampered, &[public_key(&secret)]).is_ok(), "format is outside the signature");
    }

    #[test]
    fn urls() {
        assert!(allowed_url("https://github.com/x"));
        assert!(allowed_url("http://127.0.0.1:8000/u.json"));
        assert!(!allowed_url("http://example.org/u.json"));
        assert!(!allowed_url("file:///etc/passwd"));
    }
}
