//! Problem reports leave this Mac only when the user sends them. Before that, names of documents, folders,
//! people and computers, addresses and serial numbers are replaced (same rules as 0.7.x Reports.swift).

use regex::Regex;
use std::sync::OnceLock;

const DOCUMENTS: &str = "sld(?:prt|asm|drw|lfp|ftp|blk)|prtdot|asmdot|drwdot|xlsx|xlsm|step|stp|wbpj|wbpz";

struct Rules(Vec<(Regex, &'static str)>);

fn rules() -> &'static Rules {
    static R: OnceLock<Rules> = OnceLock::new();
    R.get_or_init(|| {
        let r = |p: String, t: &'static str| (Regex::new(&p).expect("redaction rule"), t);
        Rules(vec![
            r(format!(r#"(?i)(/Users|/Volumes)/[^"'\n]*?\.({DOCUMENTS})\b"#), "~/<file>.$2"),
            r(r#"(/Users|/Volumes)/[^"'\n\s]*"#.into(), "~/<path>"),
            r(format!(r#"(?i)\b([ABD-Z]):\\[^"'\n]*?\.({DOCUMENTS})\b"#), "$1:\\<file>.$2"),
            r(r#"(?i)\b([ABD-Z]):\\[^"'\n\s]*"#.into(), "$1:\\<path>"),
            r(r#"(?i)\bC:(\\{1,2})users\\{1,2}[^"'\n\s]*"#.into(), "C:${1}users${1}<path>"),
            r(format!(r#"(?i)[^"':\\/\n\s]*\.({DOCUMENTS})\b"#), "<file>.$1"),
            r(r"[\w.+-]+@[\w-]+\.[\w.-]+".into(), "<email>"),
            r(r"\b\d{4}(?:[ -]?\d{4}){3}(?:[ -]?[A-Z0-9]{4}){0,2}\b".into(), "<number>"),
            r(r"\b(?:\d{1,3}\.){3}\d{1,3}\b".into(), "<address>"),
            r(r"(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b".into(), "<mac>"),
        ])
    })
}

/// `names`: the user's account and full name and the computer name, replaced wherever they appear.
pub fn redact(text: &str, names: &[String]) -> String {
    let mut out = text.to_string();
    for (re, template) in &rules().0 {
        out = re.replace_all(&out, *template).into_owned();
    }
    for name in names.iter().filter(|n| n.chars().count() >= 3) {
        if let Ok(re) = Regex::new(&format!(r"(?i)\b{}\b", regex::escape(name))) {
            out = re.replace_all(&out, "<name>").into_owned();
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn removes_personal_data() {
        let text = "open /Users/anna/Projects/Мотор.SLDASM from W:\\Проект\\Вал.sldprt; mail anna@example.com; \
                    serial 9000 0000 0000 1234 ABCD; host 192.168.1.20 on Anna-MacBook; folder /Users/anna/Secret";
        let out = redact(text, &["Anna-MacBook".into(), "anna".into()]);
        assert!(!out.contains("anna"), "{out}");
        assert!(!out.contains("Мотор"), "{out}");
        assert!(!out.contains("Вал"), "{out}");
        assert!(!out.contains("192.168"), "{out}");
        assert!(!out.contains("1234"), "{out}");
        assert!(out.contains("~/<file>.SLDASM"), "{out}");
    }
}
