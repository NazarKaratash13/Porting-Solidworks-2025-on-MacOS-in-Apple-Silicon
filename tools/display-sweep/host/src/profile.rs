//! Where SOLIDWORKS spends a startup or an open: the call graphs of macOS `sample`, sorted into a few
//! kinds of work that each point to a different fix.
//!
//! `sample` sees ARM64 host code only. Its named modules are the macOS and Wine unix libraries
//! (ntdll.so, win32u.so, winemac.so), FEX (libarm64ecfex.so) and CADMetalGL. Frames it cannot name
//! ("???") are either x64 code that FEX translated (anonymous memory) or the ARM64EC PE DLLs of Wine
//! (kernelbase.dll, user32.dll… mapped from files). A `vmmap` of the process tells the two apart.

use std::collections::{BTreeMap, HashMap};

/// What one sample of one thread was doing.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Kind {
    /// x64 code of SOLIDWORKS run from the FEX code cache.
    X64,
    /// FEX translating x64 code (the JIT itself) and its dispatcher.
    Fex,
    /// ARM64EC PE DLLs of Wine (kernelbase, user32, gdi32, ole32…).
    WinePe,
    /// The unix side of Wine: ntdll.so, win32u.so, winemac.so.
    WineUnix,
    /// CADMetalGL, Metal and the GPU driver.
    Graphics,
    /// macOS libraries and the kernel, when busy.
    System,
    /// Waiting for the Wine server to answer a request.
    WaitServer,
    /// Waiting for a file: read, open, stat, directory listing.
    WaitDisk,
    /// Waiting for a name lookup or the network (getaddrinfo, a license or update server).
    WaitNetwork,
    /// Waiting for another thread, an event or a timer.
    WaitOther,
    /// Unnamed code with no vmmap to say what it is.
    Unknown,
}

impl Kind {
    pub fn label(self) -> &'static str {
        match self {
            Kind::X64 => "x64-код SOLIDWORKS (переведённый FEX)",
            Kind::Fex => "FEX: перевод x64 (JIT)",
            Kind::WinePe => "DLL Wine (ARM64EC)",
            Kind::WineUnix => "Wine, unix-часть (ntdll.so, win32u.so…)",
            Kind::Graphics => "графика (CADMetalGL, Metal)",
            Kind::System => "macOS",
            Kind::WaitServer => "ожидание wineserver",
            Kind::WaitDisk => "ожидание диска/файлов",
            Kind::WaitNetwork => "ожидание сети/DNS (getaddrinfo…)",
            Kind::WaitOther => "ожидание других потоков, событий, таймеров",
            Kind::Unknown => "неопознанный код",
        }
    }
    pub fn waiting(self) -> bool {
        matches!(self, Kind::WaitServer | Kind::WaitDisk | Kind::WaitNetwork | Kind::WaitOther)
    }
}

const FILE_CALLS: &[&str] = &[
    "read", "__read_nocancel", "pread", "__pread_nocancel", "readv", "open", "__open", "__open_nocancel", "openat",
    "__openat", "__openat_nocancel", "stat", "stat64", "lstat", "__stat64", "__lstat64", "fstat", "__fstat64",
    "fstatat", "fstatat64", "__fstatat64", "getattrlist", "getattrlistbulk", "__getdirentries64", "getdirentries",
    "fsync", "fcntl", "__fcntl", "close", "__close_nocancel", "access", "__access_extended", "getxattr", "fgetxattr",
    "lseek", "__mmap", "mmap", "realpath", "__realpath",
];
const WAIT_CALLS: &[&str] = &[
    "__psynch_cvwait", "__psynch_mutexwait", "__psynch_rw_rdlock", "__psynch_rw_wrlock", "mach_msg2_trap",
    "mach_msg_trap", "mach_msg_overwrite_trap", "__semwait_signal", "semaphore_wait_trap", "semaphore_timedwait_trap",
    "__select", "select", "poll", "__poll", "kevent", "kevent64", "kevent_id", "__workq_kernreturn", "__ulock_wait",
    "__ulock_wait2", "__sigsuspend", "__sigwait", "__wait4", "nanosleep", "__nanosleep", "usleep", "__recvmsg",
    "recvmsg", "recvfrom", "__recvfrom", "__recvfrom_nocancel", "__sendmsg", "sendmsg", "write", "__write_nocancel",
    "__disable_threadsignal", "__pthread_kill",
];
/// Frames of Wine's client side of a server request (ntdll.so).
const SERVER_FRAMES: &[&str] = &["server_call", "wine_server_call", "wait_reply", "read_reply_data", "send_request",
    "server_select", "wait_select_reply", "server_wait", "server_queue_process_apc"];

/// Frames of a name lookup or a network wait (libsystem_info, mDNSResponder client, sockets).
const NETWORK_FRAMES: &[&str] = &["getaddrinfo", "gethostbyname", "getnameinfo", "DNSService", "si_addrinfo",
    "si_host_byname", "_mdns_", "nw_connection"];

fn is(list: &[&str], name: &str) -> bool {
    list.contains(&name)
}

/// The regions of the process: start, end, and the file mapped there (if any), with the export
/// tables of the mapped DLLs to name a sampled address ("ucrtbase.dll!malloc+0x24").
#[derive(Debug, Default)]
pub struct Memory {
    regions: Vec<(u64, u64, Option<String>)>,
    /// Lowest address of each mapped file: the image base of a DLL.
    bases: HashMap<String, u64>,
    exports: std::cell::RefCell<HashMap<String, Vec<(u32, String)>>>,
}

impl Memory {
    /// `vmmap -interleaved <pid>` output.
    pub fn parse(text: &str) -> Memory {
        let mut regions = Vec::new();
        for line in text.lines() {
            let mut tokens = line.split_whitespace();
            let Some(range) = tokens.find(|t| {
                t.split_once('-').is_some_and(|(a, b)| !a.is_empty() && !b.is_empty() && a.chars().chain(b.chars()).all(|c| c.is_ascii_hexdigit()))
            }) else { continue };
            let (a, b) = range.split_once('-').unwrap();
            let (Ok(start), Ok(end)) = (u64::from_str_radix(a, 16), u64::from_str_radix(b, 16)) else { continue };
            let path = line.find(" /").map(|at| line[at + 1..].trim().to_string());
            regions.push((start, end, path));
        }
        regions.sort_by_key(|r| r.0);
        let mut bases: HashMap<String, u64> = HashMap::new();
        for (start, _, path) in &regions {
            if let Some(p) = path {
                let base = bases.entry(p.clone()).or_insert(*start);
                *base = (*base).min(*start);
            }
        }
        Memory { regions, bases, exports: Default::default() }
    }

    pub fn is_empty(&self) -> bool {
        self.regions.is_empty()
    }

    fn region(&self, address: u64) -> Option<&(u64, u64, Option<String>)> {
        let at = self.regions.partition_point(|r| r.0 <= address);
        let region = self.regions.get(at.checked_sub(1)?)?;
        (address < region.1).then_some(region)
    }

    /// File name of the mapping that holds `address`; Some("") for anonymous memory; None if no
    /// region holds it.
    pub fn file(&self, address: u64) -> Option<String> {
        self.region(address).map(|(_, _, path)| path.as_deref().map(|p| p.rsplit('/').next().unwrap_or(p).to_string()).unwrap_or_default())
    }

    /// "ucrtbase.dll!malloc" for an address in a mapped PE DLL: the nearest export below it. Wine
    /// keeps internal functions between exports, so a large offset means "somewhere after".
    pub fn function(&self, address: u64) -> Option<String> {
        let (_, _, Some(path)) = self.region(address)? else { return None };
        let base = *self.bases.get(path)?;
        let rva = u32::try_from(address.checked_sub(base)?).ok()?;
        let name = path.rsplit('/').next().unwrap_or(path);
        let mut cache = self.exports.borrow_mut();
        let list = cache.entry(path.clone()).or_insert_with(|| {
            sweep_core::pe::read(std::path::Path::new(path)).map(|i| i.exports.addresses).unwrap_or_default()
        });
        let at = list.partition_point(|(r, _)| *r <= rva);
        Some(match at.checked_sub(1).map(|i| &list[i]) {
            Some((r, export)) if rva - r < 0x4000 => format!("{name}!{export}"),
            Some((_, export)) => format!("{name}!(после {export})"),
            None => format!("{name}!?"),
        })
    }
}

#[derive(Debug, Clone)]
struct Frame {
    symbol: String,
    module: Option<String>,
    address: Option<u64>,
}

fn parse_frame(text: &str) -> Frame {
    let address = text.rfind("[0x").and_then(|at| {
        let rest = &text[at + 3..];
        let end = rest.find(']')?;
        u64::from_str_radix(&rest[..end], 16).ok()
    });
    let module = text.find("(in ").and_then(|at| {
        let rest = &text[at + 4..];
        rest.find(')').map(|end| rest[..end].to_string())
    });
    let symbol_end = [text.find("  ("), text.find(" (in "), text.find("  [")].into_iter().flatten().min().unwrap_or(text.len());
    Frame { symbol: text[..symbol_end].trim().to_string(), module, address }
}

/// Samples of one window (a startup or an open), by thread.
#[derive(Debug, Default, Clone)]
pub struct Profile {
    /// thread → kind → samples (about one per millisecond).
    pub threads: BTreeMap<String, BTreeMap<Kind, u64>>,
    /// Busy samples by module or DLL name, all threads.
    pub busy_modules: HashMap<String, u64>,
    /// Busy samples by function ("ntdll.so!NtReadFile", "ucrtbase.dll!malloc"), all threads.
    pub functions: HashMap<String, u64>,
    /// Waits for files by system call and the Wine function that made it ("read ← NtReadFile").
    pub disk: HashMap<String, u64>,
}

impl Profile {
    /// Add the "Call graph:" of one `sample` report.
    pub fn add_report(&mut self, text: &str, memory: &Memory) {
        let mut lines = text.lines().skip_while(|l| !l.starts_with("Call graph:")).skip(1);
        // Nodes of the current thread: (depth, count, frame, children total, parent).
        let mut nodes: Vec<(usize, u64, Frame, u64, Option<usize>)> = Vec::new();
        let mut thread = String::new();
        let mut stack: Vec<usize> = Vec::new();
        loop {
            let line = lines.next();
            let header = line.and_then(|l| {
                let t = l.strip_prefix("    ")?;
                t.chars().next().filter(char::is_ascii_digit).map(|_| t)
            });
            let end = line.is_none_or(|l| l.trim().is_empty());
            if end || header.is_some() {
                self.finish_thread(&thread, &nodes, memory);
                nodes.clear();
                stack.clear();
                if end {
                    break;
                }
                let t = header.unwrap();
                thread = t.split_whitespace().nth(1).unwrap_or("thread").to_string();
                continue;
            }
            let line = line.unwrap();
            let Some(depth) = line.find(|c: char| c.is_ascii_digit()) else { continue };
            let rest = &line[depth..];
            let digits = rest.find(|c: char| !c.is_ascii_digit()).unwrap_or(rest.len());
            let Ok(count) = rest[..digits].parse::<u64>() else { continue };
            let frame = parse_frame(rest[digits..].trim());
            while stack.last().is_some_and(|&i| nodes[i].0 >= depth) {
                stack.pop();
            }
            let parent = stack.last().copied();
            if let Some(p) = parent {
                nodes[p].3 += count;
            }
            nodes.push((depth, count, frame, 0, parent));
            stack.push(nodes.len() - 1);
        }
    }

    fn finish_thread(&mut self, thread: &str, nodes: &[(usize, u64, Frame, u64, Option<usize>)], memory: &Memory) {
        for (index, (_, count, frame, children, _)) in nodes.iter().enumerate() {
            let own = count.saturating_sub(*children);
            if own == 0 {
                continue;
            }
            let (kind, module, function) = classify(nodes, index, frame, memory);
            *self.threads.entry(thread.to_string()).or_default().entry(kind).or_default() += own;
            if !kind.waiting() {
                *self.busy_modules.entry(module).or_default() += own;
                *self.functions.entry(function).or_default() += own;
            } else if kind == Kind::WaitDisk {
                *self.disk.entry(function).or_default() += own;
            }
        }
    }

    /// The thread that worked most (not waiting): for a startup or an open, SOLIDWORKS's main thread.
    pub fn main_thread(&self) -> Option<(&String, &BTreeMap<Kind, u64>)> {
        self.threads.iter().max_by_key(|(_, kinds)| kinds.iter().filter(|(k, _)| !k.waiting()).map(|(_, n)| n).sum::<u64>())
    }

    /// Busy samples of every thread together, by kind.
    pub fn busy_total(&self) -> BTreeMap<Kind, u64> {
        let mut out = BTreeMap::new();
        for kinds in self.threads.values() {
            for (k, n) in kinds {
                if !k.waiting() {
                    *out.entry(*k).or_default() += n;
                }
            }
        }
        out
    }
}

/// The nearest caller of a frame that lives in a unix module of Wine (ntdll.so…): who asked for a
/// file or a wait.
fn wine_caller(nodes: &[(usize, u64, Frame, u64, Option<usize>)], index: usize) -> Option<String> {
    let mut parent = nodes[index].4;
    for _ in 0..16 {
        let p = parent?;
        let frame = &nodes[p].2;
        if frame.module.as_deref().is_some_and(|m| m.ends_with(".so")) && frame.symbol != "???" {
            return Some(frame.symbol.clone());
        }
        parent = nodes[p].4;
    }
    None
}

fn classify(nodes: &[(usize, u64, Frame, u64, Option<usize>)], index: usize, frame: &Frame, memory: &Memory) -> (Kind, String, String) {
    let name = frame.symbol.trim_start_matches('_');
    let raw = frame.symbol.as_str();
    if is(FILE_CALLS, raw) || is(FILE_CALLS, name) {
        let key = match wine_caller(nodes, index) {
            Some(caller) => format!("{raw} ← {caller}"),
            None => raw.to_string(),
        };
        return (Kind::WaitDisk, raw.to_string(), key);
    }
    if is(WAIT_CALLS, raw) || is(WAIT_CALLS, name) {
        // Who waits: a Wine server request shows ntdll.so's server_call above the system call,
        // a host name lookup getaddrinfo (Wine's ws2_32 asks macOS).
        let mut parent = nodes[index].4;
        for _ in 0..24 {
            let Some(p) = parent else { break };
            let symbol = nodes[p].2.symbol.as_str();
            if SERVER_FRAMES.iter().any(|s| symbol == *s || symbol.trim_start_matches('_') == *s) {
                return (Kind::WaitServer, raw.to_string(), raw.to_string());
            }
            if NETWORK_FRAMES.iter().any(|s| symbol.contains(s)) {
                return (Kind::WaitNetwork, raw.to_string(), raw.to_string());
            }
            parent = nodes[p].4;
        }
        return (Kind::WaitOther, raw.to_string(), raw.to_string());
    }
    let module = frame.module.clone().filter(|m| !m.starts_with('<'));
    match module {
        Some(m) => {
            let lower = m.to_ascii_lowercase();
            let kind = if lower.contains("fex") {
                Kind::Fex
            } else if lower.contains("cadmetalgl") || lower.contains("metal") || lower.starts_with("agx") || lower.contains("gpu") || lower.contains("opengl") {
                Kind::Graphics
            } else if lower.ends_with(".so") || lower == "wine" || lower.starts_with("wine") {
                Kind::WineUnix
            } else if lower.ends_with(".dll") || lower.ends_with(".drv") || lower.ends_with(".exe") {
                Kind::WinePe
            } else {
                Kind::System
            };
            let function = if raw == "???" { m.clone() } else { format!("{m}!{raw}") };
            (kind, m, function)
        }
        None => match frame.address.and_then(|a| memory.file(a)) {
            Some(file) if file.is_empty() => (Kind::X64, "x64 (код FEX)".into(), "x64 (код FEX)".into()),
            Some(file) => {
                let lower = file.to_ascii_lowercase();
                let kind = if lower.contains("fex") { Kind::Fex } else if lower.ends_with(".so") { Kind::WineUnix } else { Kind::WinePe };
                let function = frame.address.and_then(|a| memory.function(a)).unwrap_or_else(|| file.clone());
                (kind, file, function)
            }
            None if memory.is_empty() => (Kind::Unknown, "???".into(), "???".into()),
            None => (Kind::X64, "x64 (код FEX)".into(), "x64 (код FEX)".into()),
        },
    }
}

/// "a 30%, b 12%" for the largest entries of a count table.
pub fn top(counts: &HashMap<String, u64>, limit: usize) -> String {
    let total: u64 = counts.values().sum::<u64>().max(1);
    let mut list: Vec<_> = counts.iter().collect();
    list.sort_by(|a, b| b.1.cmp(a.1).then(a.0.cmp(b.0)));
    list.into_iter().take(limit).map(|(k, n)| format!("{k} {}%", (n * 100 + total / 2) / total)).collect::<Vec<_>>().join(", ")
}

/// "x64 54%, wineserver 20%, …" for the largest shares.
pub fn shares(kinds: &BTreeMap<Kind, u64>, limit: usize) -> String {
    let total: u64 = kinds.values().sum();
    if total == 0 {
        return "нет данных".into();
    }
    let mut list: Vec<_> = kinds.iter().filter(|(_, n)| **n > 0).collect();
    list.sort_by(|a, b| b.1.cmp(a.1));
    list.into_iter()
        .take(limit)
        .map(|(k, n)| format!("{} {}%", k.label(), (n * 100 + total / 2) / total))
        .collect::<Vec<_>>()
        .join("; ")
}

#[cfg(test)]
mod tests {
    use super::*;

    const REPORT: &str = "Analysis of sampling sldworks.exe (pid 4242) every 1 millisecond
Process:         wine [4242]

Call graph:
    100 Thread_11   DispatchQueue_1: com.apple.main-thread  (serial)
    + 100 start  (in dyld) + 6076  [0x19a0f6b98]
    +   100 main  (in wine) + 360  [0x100f89d3c]
    +     60 __psynch_cvwait  (in libsystem_kernel.dylib) + 8  [0x19a43c5ec]
    +     40 getaddrinfo  (in libsystem_info.dylib) + 8  [0x19a500000]
    +       40 mach_msg2_trap  (in libsystem_kernel.dylib) + 8  [0x19a43c000]
    900 Thread_12
    + 900 thread_start  (in libsystem_pthread.dylib) + 8  [0x19a479b80]
    +   900 start_thread  (in ntdll.so) + 40  [0x2000]
    +     400 ???  [0x7000001000]
    +     ! 100 server_call  (in ntdll.so) + 20  [0x2100]
    +     ! : 100 __recvmsg  (in libsystem_kernel.dylib) + 8  [0x19a43d000]
    +     ! 100 ???  [0x6ff000100]
    +     200 Dispatcher::Run  (in libarm64ecfex.so) + 12  [0x9000]
    +     100 __read_nocancel  (in libsystem_kernel.dylib) + 8  [0x19a43e000]
    +     100 ???  [0x7000002000]
    +     50 glDrawArrays  (in libcadmetalgl.dylib) + 8  [0x8000]
    +     50 ntdll_wcslen  (in ntdll.so) + 8  [0x2200]

Total number in stack (recursive counted multiple times):
";

    const VMMAP: &str = "==== Writable regions for process 4242
VM_ALLOCATE              7000000000-7010000000 [256.0M 1M 1M 0K] rwx/rwx SM=PRV
mapped file              6ff000000-6ff100000 [ 1024K 1024K 0K 0K] r-x/r-x SM=COW          /Users/x/Wine/drive_c/windows/system32/kernelbase.dll
";

    #[test]
    fn sample_call_graph_is_sorted_into_kinds() {
        let memory = Memory::parse(VMMAP);
        assert_eq!(memory.file(0x7000001000).as_deref(), Some(""));
        assert_eq!(memory.file(0x6ff000100).as_deref(), Some("kernelbase.dll"));
        assert_eq!(memory.file(0x10), None);
        let mut profile = Profile::default();
        profile.add_report(REPORT, &memory);
        let (name, main) = profile.main_thread().unwrap();
        assert_eq!(name, "Thread_12");
        // 200 own samples of the first ??? (400 minus the two below it) and 100 of the last one.
        assert_eq!(main.get(&Kind::X64), Some(&300));
        assert_eq!(main.get(&Kind::WaitServer), Some(&100));
        assert_eq!(main.get(&Kind::WinePe), Some(&100));
        assert_eq!(main.get(&Kind::Fex), Some(&200));
        assert_eq!(main.get(&Kind::WaitDisk), Some(&100));
        assert_eq!(main.get(&Kind::Graphics), Some(&50));
        assert_eq!(main.get(&Kind::WineUnix), Some(&50));
        assert_eq!(profile.threads["Thread_11"].get(&Kind::WaitOther), Some(&60));
        assert_eq!(profile.threads["Thread_11"].get(&Kind::WaitNetwork), Some(&40));
        let text = shares(main, 3);
        assert!(text.starts_with("x64-код SOLIDWORKS (переведённый FEX) 33%; FEX: перевод x64 (JIT) 22%"), "{text}");
        assert_eq!(profile.busy_modules.get("kernelbase.dll"), Some(&100));
        // The DLL file is not on this computer, so the name falls back to "?".
        assert_eq!(profile.functions.get("kernelbase.dll!?"), Some(&100));
        assert_eq!(profile.functions.get("libarm64ecfex.so!Dispatcher::Run"), Some(&200));
        assert_eq!(profile.disk.get("__read_nocancel ← start_thread"), Some(&100));
    }

    #[test]
    fn without_vmmap_unnamed_code_stays_unknown() {
        let mut profile = Profile::default();
        profile.add_report(REPORT, &Memory::default());
        assert_eq!(profile.threads["Thread_12"].get(&Kind::Unknown), Some(&400));
    }
}
