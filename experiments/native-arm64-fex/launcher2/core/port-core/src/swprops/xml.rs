//! `docProps/custom.xml`: every property as text. Edited in place, so what is not asked for stays as it was.

use crate::{CoreError, CoreResult};
use regex::Regex;

/// A property linked to a dimension, the mass or another file keeps its formula under this id plus its own.
const FORMULA: u32 = 0x0100_0000;

#[derive(Debug, Clone, PartialEq)]
pub struct Property {
    pub name: String,
    pub value: String,
    /// What the value is calculated from, if it is not typed text.
    pub formula: Option<String>,
    /// A plain string value.
    pub text: bool,
}

fn broken(what: &str) -> CoreError {
    CoreError::new("document_structure", format!("custom.xml: {what}"))
}

fn unescape(s: &str) -> String {
    let entity = Regex::new(r"&(lt|gt|quot|apos|amp|#x[0-9A-Fa-f]+|#[0-9]+);").unwrap();
    entity
        .replace_all(s, |c: &regex::Captures| match &c[1] {
            "lt" => "<".to_string(),
            "gt" => ">".to_string(),
            "quot" => "\"".to_string(),
            "apos" => "'".to_string(),
            "amp" => "&".to_string(),
            n => {
                let code = match n[1..].strip_prefix('x') {
                    Some(hex) => u32::from_str_radix(hex, 16),
                    None => n[1..].parse(),
                };
                code.ok().and_then(char::from_u32).map(String::from).unwrap_or_else(|| c[0].to_string())
            }
        })
        .into_owned()
}

fn escape(s: &str) -> String {
    s.replace('&', "&amp;").replace('<', "&lt;").replace('>', "&gt;")
}

/// `<vt:lpstr>` with the value; only a value of nothing but spaces is marked, as SOLIDWORKS does.
fn string(value: &str) -> String {
    let space = if !value.is_empty() && value.chars().all(|c| c == ' ') { " xml:space=\"preserve\"" } else { "" };
    format!("<vt:lpstr{space}>{}</vt:lpstr>", escape(value))
}

/// Something SOLIDWORKS would calculate instead of showing as it is.
pub fn is_formula(value: &str) -> bool {
    value.starts_with('"') || value.contains("$PRP") || value.contains("\"SW-")
}

struct Found {
    name: String,
    id: u32,
    attributes: String,
    range: std::ops::Range<usize>,
    body: String,
}

pub struct Document {
    text: String,
    section: std::ops::Range<usize>,
}

impl Document {
    pub fn parse(bytes: Vec<u8>) -> CoreResult<Self> {
        let text = String::from_utf8(bytes).map_err(|_| broken("not UTF-8"))?;
        let start = text.find("name=\"UserDefinedProperties\"").ok_or_else(|| broken("no property section"))?;
        let end = start + text[start..].find("</propertySection>").ok_or_else(|| broken("section does not end"))?;
        Ok(Self { text, section: start..end })
    }

    pub fn into_bytes(self) -> Vec<u8> {
        self.text.into_bytes()
    }

    fn all(&self) -> CoreResult<Vec<Found>> {
        let element = Regex::new(r#"(?s)<property name="([^"]*)" pid="(\d+)"([^>]*)>(.*?)</property>"#).unwrap();
        let section = &self.text[self.section.clone()];
        let found: Vec<Found> = element
            .captures_iter(section)
            .map(|c| {
                let m = c.get(0).unwrap();
                Ok(Found {
                    name: unescape(&c[1]),
                    id: c[2].parse().map_err(|_| broken("id"))?,
                    attributes: c[3].to_string(),
                    range: self.section.start + m.start()..self.section.start + m.end(),
                    body: c[4].to_string(),
                })
            })
            .collect::<CoreResult<_>>()?;
        if found.len() != section.matches("<property ").count() {
            return Err(broken("a property of an unknown form"));
        }
        Ok(found)
    }

    pub fn properties(&self) -> CoreResult<Vec<Property>> {
        let all = self.all()?;
        let value = Regex::new(r"(?s)^<vt:(\w+)[^>]*>(.*?)</vt:\w+>").unwrap();
        let read = |body: &str| value.captures(body).map(|c| (c[1].to_string(), unescape(&c[2])));
        Ok(all
            .iter()
            .filter(|p| !p.name.is_empty())
            .map(|p| {
                let (kind, shown) = read(&p.body).unwrap_or_default();
                let linked = all.iter().find(|f| f.name.is_empty() && f.id == p.id | FORMULA && p.id < FORMULA);
                let formula = match linked {
                    Some(f) => Some(read(&f.body).unwrap_or_default().1),
                    None if is_formula(&shown) || p.attributes.contains("IsEquation=\"True\"") => Some(shown.clone()),
                    None => None,
                };
                Property { name: p.name.clone(), value: shown, text: kind == "lpstr", formula }
            })
            .collect())
    }

    pub fn set(&mut self, name: &str, value: &str) -> CoreResult<()> {
        let known: Vec<Property> = self.properties()?.into_iter().filter(|p| p.name == name).collect();
        let all = self.all()?;
        // A copy for calculated precision follows the value in newer files.
        let copy = |shape: &str| if shape.contains("<FPVals>") { format!("<FPVals>{}</FPVals>", string(value)) } else { String::new() };
        match &known[..] {
            [p] if p.formula.is_some() => return Err(CoreError::new("property_linked", name.to_string())),
            [p] if !p.text => return Err(CoreError::new("property_not_text", name.to_string())),
            [_] => {
                let old = all.iter().find(|p| p.name == name).unwrap();
                let body = format!("{}{}", string(value), copy(&old.body));
                let at = old.range.start + self.text[old.range.clone()].find('>').unwrap() + 1;
                self.text.replace_range(at..old.range.end - "</property>".len(), &body);
            }
            [] => {
                let id = all.iter().map(|p| p.id).filter(|id| *id < FORMULA).max().unwrap_or(1).max(2) + 1;
                let quoted = escape(name).replace('"', "&quot;");
                let sample = all.iter().rev().find(|p| p.body.contains("<vt:lpstr"));
                let typed = all.iter().any(|p| p.attributes.contains("TypeID="));
                let attributes = if typed { " IsEquation=\"False\" TypeID=\"30\"" } else { "" };
                let element = format!(
                    "<property name=\"{quoted}\" pid=\"{id}\"{attributes}>{}{}</property>",
                    string(value),
                    copy(sample.map(|p| p.body.as_str()).unwrap_or(if typed { "<FPVals>" } else { "" })),
                );
                let line = format!("<propertyNameDictionaryElement name=\"{quoted}\" pid=\"{id}\"></propertyNameDictionaryElement>");
                self.text.insert_str(self.section.end, &line);
                let first = self.text[self.section.clone()].find("<propertyNameDictionaryElement");
                self.text.insert_str(first.map(|i| self.section.start + i).unwrap_or(self.section.end), &element);
            }
            _ => return Err(broken("the property is there twice")),
        }
        let text = std::mem::take(&mut self.text);
        *self = Self::parse(text.into_bytes())?;
        Ok(())
    }
}
