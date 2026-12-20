//! A small subset of ICU MessageFormat, enough for UI strings:
//!
//! * `{name}` — an argument;
//! * `{count, plural, =0 {none} one {# file} few {# files} other {# files}}` — plural branches,
//!   where `#` is the number and exact `=N` branches win over categories.
//!
//! Translators see the same syntax in every catalog; `port-cli l10n-check` validates it.

use super::plural;
use serde_json::{Map, Value};

#[derive(Debug, Clone, PartialEq)]
pub enum Part {
    Text(String),
    Arg(String),
    Hash,
    Plural { arg: String, branches: Vec<(Selector, Vec<Part>)> },
}

#[derive(Debug, Clone, PartialEq)]
pub enum Selector {
    Exact(i64),
    Category(String),
}

pub fn parse(source: &str) -> Result<Vec<Part>, String> {
    let chars: Vec<char> = source.chars().collect();
    let mut i = 0;
    let parts = parse_parts(&chars, &mut i, false)?;
    if i != chars.len() {
        return Err(format!("unexpected '}}' at {i}"));
    }
    Ok(parts)
}

fn parse_parts(c: &[char], i: &mut usize, in_branch: bool) -> Result<Vec<Part>, String> {
    let mut parts = Vec::new();
    let mut text = String::new();
    while *i < c.len() {
        match c[*i] {
            '}' if in_branch => break,
            '}' => return Err(format!("unbalanced '}}' at {}", *i)),
            '#' if in_branch => {
                flush(&mut text, &mut parts);
                parts.push(Part::Hash);
                *i += 1;
            }
            '{' => {
                flush(&mut text, &mut parts);
                *i += 1;
                parts.push(parse_placeholder(c, i)?);
            }
            ch => {
                text.push(ch);
                *i += 1;
            }
        }
    }
    if in_branch && *i >= c.len() {
        return Err("unterminated plural branch".into());
    }
    flush(&mut text, &mut parts);
    Ok(parts)
}

fn flush(text: &mut String, parts: &mut Vec<Part>) {
    if !text.is_empty() {
        parts.push(Part::Text(std::mem::take(text)));
    }
}

fn read_until(c: &[char], i: &mut usize, stops: &[char]) -> String {
    let start = *i;
    while *i < c.len() && !stops.contains(&c[*i]) {
        *i += 1;
    }
    c[start..*i].iter().collect::<String>().trim().to_string()
}

fn skip_ws(c: &[char], i: &mut usize) {
    while *i < c.len() && c[*i].is_whitespace() {
        *i += 1;
    }
}

fn parse_placeholder(c: &[char], i: &mut usize) -> Result<Part, String> {
    let name = read_until(c, i, &[',', '}']);
    if name.is_empty() || !name.chars().all(|ch| ch.is_alphanumeric() || ch == '_') {
        return Err(format!("bad argument name {name:?}"));
    }
    match c.get(*i) {
        Some('}') => {
            *i += 1;
            Ok(Part::Arg(name))
        }
        Some(',') => {
            *i += 1;
            let kind = read_until(c, i, &[',', '}']);
            if kind != "plural" {
                return Err(format!("unsupported placeholder type {kind:?}"));
            }
            if c.get(*i) != Some(&',') {
                return Err("plural needs branches".into());
            }
            *i += 1;
            let mut branches = Vec::new();
            loop {
                skip_ws(c, i);
                match c.get(*i) {
                    None => return Err("unterminated plural".into()),
                    Some('}') => {
                        *i += 1;
                        break;
                    }
                    _ => {}
                }
                let token = read_until(c, i, &['{', ' ', '\n', '\t']);
                skip_ws(c, i);
                if c.get(*i) != Some(&'{') {
                    return Err(format!("plural branch {token:?} needs {{…}}"));
                }
                *i += 1;
                let body = parse_parts(c, i, true)?;
                *i += 1; // the closing brace of the branch
                let selector = if let Some(n) = token.strip_prefix('=') {
                    Selector::Exact(n.parse().map_err(|_| format!("bad exact branch {token:?}"))?)
                } else if ["zero", "one", "two", "few", "many", "other"].contains(&token.as_str()) {
                    Selector::Category(token)
                } else {
                    return Err(format!("unknown plural category {token:?}"));
                };
                branches.push((selector, body));
            }
            if !branches.iter().any(|(s, _)| *s == Selector::Category("other".into())) {
                return Err("plural needs an 'other' branch".into());
            }
            Ok(Part::Plural { arg: name, branches })
        }
        _ => Err("unterminated placeholder".into()),
    }
}

pub fn render(parts: &[Part], language: &str, args: &Map<String, Value>) -> String {
    let mut out = String::new();
    render_into(&mut out, parts, language, args, None);
    out
}

fn render_into(out: &mut String, parts: &[Part], lang: &str, args: &Map<String, Value>, hash: Option<i64>) {
    for part in parts {
        match part {
            Part::Text(t) => out.push_str(t),
            Part::Hash => {
                if let Some(n) = hash {
                    out.push_str(&group_digits(n, lang));
                }
            }
            Part::Arg(name) => out.push_str(&value_text(args.get(name), name)),
            Part::Plural { arg, branches } => {
                let n = args.get(arg).and_then(number).unwrap_or(0);
                let category = plural::category(lang, n);
                let body = branches
                    .iter()
                    .find(|(s, _)| *s == Selector::Exact(n))
                    .or_else(|| branches.iter().find(|(s, _)| matches!(s, Selector::Category(c) if c == category)))
                    .or_else(|| branches.iter().find(|(s, _)| matches!(s, Selector::Category(c) if c == "other")));
                if let Some((_, body)) = body {
                    render_into(out, body, lang, args, Some(n));
                }
            }
        }
    }
}

fn number(v: &Value) -> Option<i64> {
    match v {
        Value::Number(n) => n.as_i64().or_else(|| n.as_f64().map(|f| f.round() as i64)),
        Value::String(s) => s.trim().parse().ok(),
        _ => None,
    }
}

fn value_text(v: Option<&Value>, name: &str) -> String {
    match v {
        Some(Value::String(s)) => s.clone(),
        Some(Value::Number(n)) => n.to_string(),
        Some(Value::Bool(b)) => b.to_string(),
        Some(other) => other.to_string(),
        None => format!("{{{name}}}"),
    }
}

/// Thousands separators as people of `lang` write them (only for `#` in plurals; real numbers in the UI
/// are formatted by the app with Foundation).
fn group_digits(n: i64, lang: &str) -> String {
    let digits = n.unsigned_abs().to_string();
    if digits.len() < 5 {
        return if n < 0 { format!("-{digits}") } else { digits };
    }
    let base = lang.split('-').next().unwrap_or("en");
    let sep = match base {
        "ru" | "uk" | "fi" | "fr" | "pl" | "cs" | "sv" | "nb" => '\u{202F}',
        "de" | "it" | "es" | "pt" | "tr" | "nl" | "da" => '.',
        _ => ',',
    };
    let mut out = String::new();
    for (k, ch) in digits.chars().enumerate() {
        if k > 0 && (digits.len() - k) % 3 == 0 {
            out.push(sep);
        }
        out.push(ch);
    }
    if n < 0 { format!("-{out}") } else { out }
}

/// Argument names and plural categories a message uses, for the catalog checker.
pub fn signature(parts: &[Part]) -> (Vec<String>, Vec<Vec<String>>) {
    let mut names = Vec::new();
    let mut plurals = Vec::new();
    walk(parts, &mut names, &mut plurals);
    names.sort();
    names.dedup();
    (names, plurals)
}

fn walk(parts: &[Part], names: &mut Vec<String>, plurals: &mut Vec<Vec<String>>) {
    for part in parts {
        match part {
            Part::Arg(n) => names.push(n.clone()),
            Part::Plural { arg, branches } => {
                names.push(arg.clone());
                plurals.push(
                    branches
                        .iter()
                        .filter_map(|(s, _)| match s {
                            Selector::Category(c) => Some(c.clone()),
                            Selector::Exact(_) => None,
                        })
                        .collect(),
                );
                for (_, b) in branches {
                    walk(b, names, plurals);
                }
            }
            _ => {}
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fmt(lang: &str, src: &str, args: Value) -> String {
        render(&parse(src).unwrap(), lang, args.as_object().unwrap())
    }

    #[test]
    fn plurals_and_args() {
        let ru = "{count, plural, one {# файл} few {# файла} many {# файлов} other {# файла}}";
        assert_eq!(fmt("ru", ru, json!({"count": 1})), "1 файл");
        assert_eq!(fmt("ru", ru, json!({"count": 3})), "3 файла");
        assert_eq!(fmt("ru", ru, json!({"count": 10})), "10 файлов");
        let en = "Open in {version}: {n, plural, =0 {nothing} one {# file} other {# files}}";
        assert_eq!(fmt("en", en, json!({"version": "2025 SP5", "n": 0})), "Open in 2025 SP5: nothing");
        assert_eq!(fmt("en", en, json!({"version": "2025 SP5", "n": 12345})), "Open in 2025 SP5: 12,345 files");
        assert!(parse("{n, plural, one {x}}").is_err());
        assert!(parse("{n, select, a {x} other {y}}").is_err());
        assert!(parse("oops }").is_err());
    }
}
