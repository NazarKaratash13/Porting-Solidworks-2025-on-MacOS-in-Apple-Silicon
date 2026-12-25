//! `--probe ID,ID,...`: one look into a few windows of a running SOLIDWORKS, for display faults the
//! walk's pictures do not explain. Makes a new part, runs each command (swCommands_e number), and
//! prints what its windows are made of: rectangles in real pixels, DPI of each window, toolbar
//! button sizes, and the graphics modules loaded. It changes no settings and saves nothing.
//! Waits for a line on standard input after each command, so a picture can be taken meanwhile.

use std::sync::mpsc;
use std::time::Duration;

use windows::Win32::Foundation::{CloseHandle, HWND, LPARAM, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::ScreenToClient;
use windows::Win32::System::Com::{CoInitializeEx, COINIT_APARTMENTTHREADED};
use windows::Win32::System::Diagnostics::ToolHelp::{CreateToolhelp32Snapshot, Module32FirstW, Module32NextW, MODULEENTRY32W, TH32CS_SNAPMODULE, TH32CS_SNAPMODULE32};
use windows::Win32::UI::HiDpi::{GetAwarenessFromDpiAwarenessContext, GetDpiForWindow, GetWindowDpiAwarenessContext, SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
use windows::Win32::UI::WindowsAndMessaging::{GetClientRect, GetParent, GetWindowLongW, IsWindowVisible, SendMessageTimeoutW, GWL_EXSTYLE, GWL_STYLE, SMTO_ABORTIFHUNG};

use crate::com::{self, Arg, Disp};
use crate::win;

const TB_BUTTONCOUNT: u32 = 0x0418;
const TB_GETBUTTONSIZE: u32 = 0x043A;
const TB_GETPADDING: u32 = 0x0456;

fn ask(h: HWND, message: u32) -> usize {
    let mut out = 0usize;
    unsafe {
        let _ = SendMessageTimeoutW(h, message, WPARAM(0), LPARAM(0), SMTO_ABORTIFHUNG, 1000, Some(&mut out));
    }
    out
}

fn window(h: HWND) {
    let class = win::class_of(h);
    let parent = unsafe { GetParent(h) }.unwrap_or_default();
    let rect = win::rect_of(h);
    let mut client = RECT::default();
    let _ = unsafe { GetClientRect(h, &mut client) };
    // Where it sits inside its parent's client area, in the parent's own pixels.
    let mut at = windows::Win32::Foundation::POINT { x: rect[0], y: rect[1] };
    if !parent.is_invalid() {
        let _ = unsafe { ScreenToClient(parent, &mut at) };
    }
    let dpi = unsafe { GetDpiForWindow(h) };
    let aware = unsafe { GetAwarenessFromDpiAwarenessContext(GetWindowDpiAwarenessContext(h)) }.0;
    let style = unsafe { GetWindowLongW(h, GWL_STYLE) } as u32;
    let ex = unsafe { GetWindowLongW(h, GWL_EXSTYLE) } as u32;
    let text: String = win::text_of(h).chars().take(60).collect();
    let mut line = format!(
        "hwnd={} parent={} class={class} style={style:#010x} ex={ex:#x} rect={rect:?} client={}x{} in_parent=({},{}) dpi={dpi} aware={aware} text={text:?}",
        win::handle(h),
        win::handle(parent),
        client.right,
        client.bottom,
        at.x,
        at.y
    );
    if class.eq_ignore_ascii_case("ToolbarWindow32") {
        let size = ask(h, TB_GETBUTTONSIZE);
        let padding = ask(h, TB_GETPADDING);
        line += &format!(
            " buttons={} button={}x{} padding={}x{}",
            ask(h, TB_BUTTONCOUNT),
            size & 0xffff,
            (size >> 16) & 0xffff,
            padding & 0xffff,
            (padding >> 16) & 0xffff
        );
    }
    println!("{line}");
}

fn modules(pid: u32) {
    let Ok(snapshot) = (unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, pid) }) else {
        println!("modules: no list");
        return;
    };
    let mut entry = MODULEENTRY32W { dwSize: std::mem::size_of::<MODULEENTRY32W>() as u32, ..Default::default() };
    let mut more = unsafe { Module32FirstW(snapshot, &mut entry) }.is_ok();
    while more {
        let name = String::from_utf16_lossy(&entry.szModule).trim_end_matches('\0').to_lowercase();
        if ["wpf", "presentation", "d3d", "wined3d", "dwrite", "comctl32", "gdiplus", "uxtheme", "refplane", "sketchwpf", "milcore"].iter().any(|k| name.contains(k)) {
            let path = String::from_utf16_lossy(&entry.szExePath);
            println!("module {}", path.trim_end_matches('\0'));
        }
        more = unsafe { Module32NextW(snapshot, &mut entry) }.is_ok();
    }
    let _ = unsafe { CloseHandle(snapshot) };
}

fn run_command(id: i32) -> mpsc::Receiver<bool> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        unsafe {
            let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
        }
        let ok = com::active("SldWorks.Application").and_then(|app| app.call("RunCommand", &[Arg::I(id), Arg::S("")])).is_ok();
        let _ = tx.send(ok);
    });
    rx
}

fn wait_for_line() {
    let mut line = String::new();
    let _ = std::io::stdin().read_line(&mut line);
}

fn new_part(app: &Disp) -> Result<(), String> {
    // swDefaultTemplatePart
    let template = app.call("GetUserPreferenceStringValue", &[Arg::I(8)])?.string().unwrap_or_default();
    app.object("NewDocument", &[Arg::S(&template), Arg::I(0), Arg::F(0.0), Arg::F(0.0)]).map(|_| ())
}

pub fn run(ids: &[i32]) -> i32 {
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let _ = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    }
    let app = match com::active("SldWorks.Application") {
        Ok(app) => app,
        Err(e) => {
            println!("probe: {e}");
            return 1;
        }
    };
    if app.object("ActiveDoc", &[]).is_ok() {
        println!("probe: a document is open; nothing is done while the user's work may be there");
        return 1;
    }
    let pid = app.call("GetProcessID", &[]).ok().and_then(|v| v.i64()).unwrap_or(0) as u32;
    if let Err(e) = new_part(&app) {
        println!("probe: new part: {e}");
        return 1;
    }
    std::thread::sleep(Duration::from_secs(3));
    for &id in ids {
        let before = win::visible(pid);
        let answer = run_command(id);
        std::thread::sleep(Duration::from_secs(5));
        // None while the command is still busy, as with a modal dialog.
        let returned = answer.try_recv().ok();
        println!("== command {id}: returned={returned:?}");
        let after = win::visible(pid);
        let groups = win::new_groups(&before, &after);
        for (top, roots) in &groups {
            println!("-- new window group top={top}");
            window(win::hwnd(*top));
            for &root in roots {
                if root != *top {
                    window(win::hwnd(root));
                }
                for child in win::descendants(win::hwnd(root)) {
                    if unsafe { IsWindowVisible(child) }.as_bool() {
                        window(child);
                    }
                }
            }
        }
        modules(pid);
        println!("== picture now, then press Enter");
        wait_for_line();
        // Close what it opened. The command is cancelled through COM only for a panel inside the
        // main window after the command has returned: with a dialog up, that call may not return.
        if returned.is_some() && groups.iter().any(|(top, roots)| roots.iter().any(|root| root != top)) {
            let _ = app.call("RunCommand", &[Arg::I(-1), Arg::S("")]);
        }
        for step in 0..3 {
            std::thread::sleep(Duration::from_millis(600));
            for (top, roots) in &groups {
                for &root in roots.iter().filter(|w| win::alive(**w)) {
                    // A panel inside the main window: Escape at the focus, then on the panel. A
                    // window of its own: Cancel, Close, Escape (an owned dialog has a parent too,
                    // so the test is whether it is its own top level).
                    if root == *top {
                        win::dismiss(root, step);
                    } else if step == 0 {
                        win::escape_at_focus(*top);
                    } else {
                        win::dismiss(root, 2);
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_secs(1));
        let left_open = groups.iter().any(|(_, roots)| roots.iter().any(|&w| win::alive(w) && !win::only_canvas(w)));
        let returned = returned.or_else(|| answer.recv_timeout(Duration::from_secs(8)).ok());
        println!("== closed {id}: left_open={left_open} returned={returned:?}");
        if left_open || returned.is_none() {
            // Another command on top of this one could leave SOLIDWORKS stuck.
            println!("probe: stopped; something of command {id} is still open or running");
            return 1;
        }
        if let Ok(sketches) = app.object("ActiveDoc", &[]).and_then(|d| d.object("SketchManager", &[])) {
            if sketches.object("ActiveSketch", &[]).is_ok() {
                let flat = !sketches.object("ActiveSketch", &[]).ok().and_then(|s| s.call("Is3D", &[]).ok()).and_then(|v| v.bool()).unwrap_or(false);
                let _ = sketches.call(if flat { "InsertSketch" } else { "Insert3DSketch" }, &[Arg::B(true)]);
            }
        }
    }
    println!("probe: done; the new part stays open and unsaved");
    0
}
