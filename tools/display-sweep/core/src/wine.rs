//! What Wine says about its own exports: `.spec` stubs, forwards and FIXME-only C bodies.
//!
//! The built DLLs tell whether a name is exported at all; only the source tells whether the
//! export is a `stub` (raises an exception when called) or a C function whose body is a FIXME.

use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};

use crate::pe::Symbol;

/// The architecture SOLIDWORKS code runs as. x64 code under ARM64EC sees the x86_64/win64 view.
const ARCH: [&str; 3] = ["x86_64", "win64", "arm64ec"];
const MAX_SOURCE: u64 = 4 * 1024 * 1024;
const MAX_BODY_LINES: usize = 600;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Kind {
    /// `@ stub Name`: calling it raises EXCEPTION_WINE_STUB, which usually ends the program.
    Stub,
    /// A C function; the name is the C symbol that implements it.
    Function(String),
    /// Forwarded to another DLL.
    Forward(String, Symbol),
    /// Data, extern or equate: nothing to judge.
    Other,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SpecEntry {
    pub name: Option<String>,
    pub ordinal: Option<u16>,
    pub kind: Kind,
}

/// How complete a C body looks. Ordered from worst to best.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, serde::Serialize, serde::Deserialize)]
pub enum Body {
    /// `FIXME("... stub")` and little else.
    FixmeStub,
    /// Returns E_NOTIMPL, STATUS_NOT_IMPLEMENTED or ERROR_CALL_NOT_IMPLEMENTED.
    NotImplemented,
    /// Has a FIXME but does real work too.
    Partial,
    Implemented,
}

/// Parse one `.spec` file. Lines that do not apply to x64 code are dropped.
pub fn parse_spec(text: &str) -> Vec<SpecEntry> {
    let mut out = Vec::new();
    for raw in text.lines() {
        let line = raw.split('#').next().unwrap_or("").trim();
        if line.is_empty() {
            continue;
        }
        let mut tokens = line.split_whitespace().peekable();
        let Some(ordinal) = tokens.next() else { continue };
        let ordinal = if ordinal == "@" {
            None
        } else if let Ok(n) = ordinal.parse::<u16>() {
            Some(n)
        } else {
            continue;
        };
        let Some(kind) = tokens.next() else { continue };
        let mut noname = false;
        let mut applies = true;
        while let Some(flag) = tokens.peek().copied() {
            if !flag.starts_with('-') {
                break;
            }
            tokens.next();
            if flag == "-noname" {
                noname = true;
            } else if let Some(list) = flag.strip_prefix("-arch=") {
                applies = arch_applies(list);
            }
        }
        if !applies {
            continue;
        }
        let Some(name_token) = tokens.next() else { continue };
        let name = name_token.split('(').next().unwrap_or("").to_string();
        // Arguments may contain spaces: skip to the token that closes them.
        let mut rest: Vec<&str> = tokens.collect();
        if name_token.contains('(') && !name_token.contains(')') {
            if let Some(close) = rest.iter().position(|t| t.contains(')')) {
                rest.drain(..=close);
            }
        }
        let implementation = rest.first().copied();
        let entry_kind = match kind {
            "stub" => Kind::Stub,
            "stdcall" | "cdecl" | "varargs" | "thiscall" | "fastcall" => match implementation {
                Some(target) if target.contains('.') => {
                    let (module, symbol) = target.split_once('.').unwrap();
                    let module = module.to_ascii_lowercase();
                    let module = if module.contains('.') { module } else { format!("{module}.dll") };
                    let symbol = match symbol.strip_prefix('#').and_then(|n| n.parse().ok()) {
                        Some(n) => Symbol::Ordinal(n),
                        None => Symbol::Name(symbol.to_string()),
                    };
                    Kind::Forward(module, symbol)
                }
                Some(target) => Kind::Function(target.to_string()),
                None => Kind::Function(name.clone()),
            },
            _ => Kind::Other,
        };
        if name.is_empty() {
            continue;
        }
        out.push(SpecEntry { name: if noname && ordinal.is_some() { None } else { Some(name) }, ordinal, kind: entry_kind });
    }
    out
}

fn arch_applies(list: &str) -> bool {
    let mut positive = false;
    let mut matched = false;
    for item in list.split(',') {
        if let Some(negated) = item.strip_prefix('!') {
            if ARCH.contains(&negated) {
                return false;
            }
        } else {
            positive = true;
            matched |= ARCH.contains(&item);
        }
    }
    !positive || matched
}

/// Judge a C function body.
pub fn judge_body(body: &str) -> Body {
    let lower = body.to_ascii_lowercase();
    let fixme = lower.contains("fixme(");
    let statements = body.matches(';').count();
    if fixme && lower.contains("stub") && statements <= 6 {
        return Body::FixmeStub;
    }
    let not_impl = ["e_notimpl", "status_not_implemented", "error_call_not_implemented"]
        .iter()
        .any(|marker| lower.contains(marker));
    if not_impl && statements <= 6 {
        return Body::NotImplemented;
    }
    if fixme {
        return Body::Partial;
    }
    Body::Implemented
}

/// Function definitions in one C file: name → body.
pub fn c_functions(text: &str) -> Vec<(String, String)> {
    let lines: Vec<&str> = text.lines().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < lines.len() {
        let line = lines[i];
        let starts_decl = line
            .chars()
            .next()
            .is_some_and(|c| c.is_ascii_alphabetic() || c == '_')
            && !line.starts_with("static const")
            && !line.starts_with("typedef")
            && !line.starts_with("struct ")
            && !line.starts_with("enum ");
        if !starts_decl || !line.contains('(') {
            i += 1;
            continue;
        }
        // Collect the signature up to '{' or ';'.
        let mut signature = String::new();
        let mut j = i;
        let mut opens = None;
        while j < lines.len() && j < i + 12 {
            let text = lines[j];
            signature.push_str(text);
            signature.push('\n');
            if text.trim_end().ends_with(';') && !text.contains('{') {
                break;
            }
            if text.contains('{') || (j > i && lines[j].trim() == "{") {
                opens = Some(j);
                break;
            }
            j += 1;
        }
        let Some(open) = opens else {
            i = j + 1;
            continue;
        };
        let before_paren = signature.split('(').next().unwrap_or("");
        let name = before_paren
            .split(|c: char| !(c.is_ascii_alphanumeric() || c == '_'))
            .rfind(|s| !s.is_empty())
            .unwrap_or("")
            .to_string();
        // Brace-match the body, ignoring braces in strings and character literals roughly.
        let mut depth = 0i32;
        let mut body = String::new();
        let mut k = open;
        let mut closed = false;
        while k < lines.len() && k < open + MAX_BODY_LINES {
            let text = lines[k];
            let mut in_string = false;
            let mut previous = ' ';
            for c in text.chars() {
                if c == '"' && previous != '\\' {
                    in_string = !in_string;
                } else if !in_string && c == '{' {
                    depth += 1;
                } else if !in_string && c == '}' {
                    depth -= 1;
                }
                previous = c;
            }
            body.push_str(text);
            body.push('\n');
            k += 1;
            if depth <= 0 && body.contains('{') {
                closed = true;
                break;
            }
        }
        if closed && !name.is_empty() && name.chars().next().is_some_and(|c| !c.is_ascii_digit()) {
            out.push((name, body));
        }
        i = k.max(i + 1);
    }
    out
}

/// The spec entries and C bodies of a Wine source tree, by DLL file name.
#[derive(Debug, Default)]
pub struct SourceIndex {
    pub specs: HashMap<String, Vec<SpecEntry>>,
    /// C function name → (dll directory, verdict).
    bodies: HashMap<String, Vec<(String, Body)>>,
}

impl SourceIndex {
    /// Read `dlls/*/*.spec` and the C files beside them.
    pub fn load(root: &Path) -> std::io::Result<SourceIndex> {
        let dlls = root.join("dlls");
        let mut index = SourceIndex::default();
        let mut directories: Vec<PathBuf> = fs::read_dir(&dlls)?.filter_map(|e| e.ok().map(|e| e.path())).collect();
        directories.sort();
        for dir in directories {
            if !dir.is_dir() {
                continue;
            }
            let dir_name = dir.file_name().unwrap().to_string_lossy().to_ascii_lowercase();
            let Ok(entries) = fs::read_dir(&dir) else { continue };
            let mut files: Vec<PathBuf> = entries.filter_map(|e| e.ok().map(|e| e.path())).collect();
            files.sort();
            for file in files {
                let Some(ext) = file.extension().and_then(|e| e.to_str()) else { continue };
                if fs::metadata(&file).map(|m| m.len() > MAX_SOURCE).unwrap_or(true) {
                    continue;
                }
                if ext == "spec" {
                    let stem = file.file_stem().unwrap().to_string_lossy().to_ascii_lowercase();
                    let dll = if stem.contains('.') { stem } else { format!("{stem}.dll") };
                    if let Ok(text) = fs::read_to_string(&file) {
                        index.specs.insert(dll, parse_spec(&text));
                    }
                } else if ext == "c" {
                    let Ok(bytes) = fs::read(&file) else { continue };
                    let text = String::from_utf8_lossy(&bytes);
                    for (name, body) in c_functions(&text) {
                        index.bodies.entry(name).or_default().push((dir_name.clone(), judge_body(&body)));
                    }
                }
            }
        }
        Ok(index)
    }

    #[cfg(test)]
    pub fn insert(&mut self, dll: &str, spec: &str, c: &str) {
        self.specs.insert(dll.to_string(), parse_spec(spec));
        let dir = dll.trim_end_matches(".dll").to_string();
        for (name, body) in c_functions(c) {
            self.bodies.entry(name).or_default().push((dir.clone(), judge_body(&body)));
        }
    }

    fn body(&self, dll: &str, function: &str) -> Option<Body> {
        let candidates = self.bodies.get(function)?;
        let dir = dll.trim_end_matches(".dll");
        candidates
            .iter()
            .find(|(d, _)| d == dir)
            .or_else(|| candidates.iter().min_by_key(|(_, b)| std::cmp::Reverse(*b)))
            .map(|(_, b)| *b)
    }

    /// What the source says about one export, following forwards a few levels.
    pub fn judge(&self, dll: &str, symbol: &Symbol) -> SourceVerdict {
        let mut dll = dll.to_string();
        let mut symbol = symbol.clone();
        for _ in 0..5 {
            let Some(entries) = self.specs.get(&dll) else { return SourceVerdict::NoSpec };
            let found = entries.iter().find(|e| match &symbol {
                Symbol::Name(n) => e.name.as_deref() == Some(n.as_str()),
                Symbol::Ordinal(o) => e.ordinal == Some(*o),
            });
            let Some(entry) = found else { return SourceVerdict::NotInSpec };
            match &entry.kind {
                Kind::Stub => return SourceVerdict::Stub { dll },
                Kind::Other => return SourceVerdict::Body(Body::Implemented),
                Kind::Function(c_name) => {
                    return match self.body(&dll, c_name) {
                        Some(body) => SourceVerdict::Body(body),
                        None => SourceVerdict::NoBody,
                    }
                }
                Kind::Forward(module, target) => {
                    dll = module.clone();
                    symbol = target.clone();
                }
            }
        }
        SourceVerdict::NoSpec
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SourceVerdict {
    Stub { dll: String },
    Body(Body),
    /// The spec names a C function this index did not find (generated, assembly or a macro).
    NoBody,
    NotInSpec,
    NoSpec,
}

/// A summary of every spec stub, for the report's totals.
pub fn stub_counts(index: &SourceIndex) -> BTreeMap<String, usize> {
    index
        .specs
        .iter()
        .map(|(dll, entries)| (dll.clone(), entries.iter().filter(|e| e.kind == Kind::Stub).count()))
        .filter(|(_, n)| *n > 0)
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const SPEC: &str = "\
@ stdcall GetWindowRect(long ptr) NtUserGetWindowRect
@ stub DrawCaptionTempA
12 stub -noname SecretThing
@ stdcall -arch=win32 OnlyThirtyTwo(long)
@ stdcall -arch=!i386 SixtyFour(long)
@ stdcall Forwarded(ptr) kernelbase.Forwarded
@ stdcall LayoutThing(long long ptr)
@ stdcall Spacey(long ptr long) # comment here
@ extern SomeData
";

    #[test]
    fn spec_lines_cover_stubs_forwards_arch_and_noname() {
        let entries = parse_spec(SPEC);
        let names: Vec<_> = entries.iter().map(|e| e.name.clone()).collect();
        assert!(!names.contains(&Some("OnlyThirtyTwo".into())));
        assert!(names.contains(&Some("SixtyFour".into())));
        assert_eq!(entries[0].kind, Kind::Function("NtUserGetWindowRect".into()));
        assert_eq!(entries[1].kind, Kind::Stub);
        assert_eq!(entries[2].name, None);
        assert_eq!(entries[2].ordinal, Some(12));
        assert!(entries.iter().any(|e| e.kind == Kind::Forward("kernelbase.dll".into(), Symbol::Name("Forwarded".into()))));
        assert!(entries.iter().any(|e| e.name.as_deref() == Some("Spacey") && e.kind == Kind::Function("Spacey".into())));
    }

    #[test]
    fn c_bodies_are_judged() {
        let c = r#"
BOOL WINAPI NtUserGetWindowRect( HWND hwnd, RECT *rect )
{
    BOOL ret = get_window_rects( hwnd, COORDS_SCREEN, rect, NULL, get_thread_dpi() );
    if (ret) TRACE( "%p %s\n", hwnd, wine_dbgstr_rect(rect) );
    return ret;
}

HRESULT WINAPI LayoutThing( int a, int b, void *c )
{
    FIXME( "(%d %d %p): stub\n", a, b, c );
    return E_NOTIMPL;
}

static const char *strings[] = { "{", "}" };

HRESULT WINAPI Partly( void )
{
    FIXME( "flags ignored\n" );
    do_something();
    do_more();
    return S_OK;
}
"#;
        let functions = c_functions(c);
        let names: Vec<_> = functions.iter().map(|(n, _)| n.as_str()).collect();
        assert_eq!(names, ["NtUserGetWindowRect", "LayoutThing", "Partly"]);
        let verdicts: Vec<_> = functions.iter().map(|(_, b)| judge_body(b)).collect();
        assert_eq!(verdicts, [Body::Implemented, Body::FixmeStub, Body::Partial]);
    }

    #[test]
    fn judge_follows_forwards() {
        let mut index = SourceIndex::default();
        index.insert("user32.dll", SPEC, "HRESULT WINAPI LayoutThing( int a )\n{\n    FIXME(\"stub\\n\");\n    return E_NOTIMPL;\n}\n");
        index.insert("kernelbase.dll", "@ stub Forwarded\n", "");
        assert_eq!(index.judge("user32.dll", &Symbol::Name("DrawCaptionTempA".into())), SourceVerdict::Stub { dll: "user32.dll".into() });
        assert_eq!(index.judge("user32.dll", &Symbol::Name("Forwarded".into())), SourceVerdict::Stub { dll: "kernelbase.dll".into() });
        assert_eq!(index.judge("user32.dll", &Symbol::Name("LayoutThing".into())), SourceVerdict::Body(Body::FixmeStub));
        assert_eq!(index.judge("user32.dll", &Symbol::Ordinal(12)), SourceVerdict::Stub { dll: "user32.dll".into() });
        assert_eq!(index.judge("user32.dll", &Symbol::Name("Nope".into())), SourceVerdict::NotInSpec);
        assert_eq!(index.judge("gdi32.dll", &Symbol::Name("BitBlt".into())), SourceVerdict::NoSpec);
    }
}
