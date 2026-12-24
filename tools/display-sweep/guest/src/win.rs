//! What Win32 knows about the windows of one process: which are visible, where, what they say,
//! and whether Wine itself paints anything into them (PrintWindow).

use std::collections::BTreeSet;

use sweep_core::protocol::{unwrap_coordinate, ControlRecord, Rect, WindowRecord};
use windows::core::BOOL;
use windows::Win32::Foundation::{HWND, LPARAM, POINT, RECT, SIZE, WPARAM};
use windows::Win32::Graphics::Gdi::{
    ClientToScreen, CreateCompatibleDC, CreateDIBSection, CreateFontIndirectW, DeleteDC, DeleteObject, GetDC, GetTextExtentPoint32W,
    ReleaseDC, SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HGDIOBJ,
};
use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};
use windows::Win32::UI::Controls::{LVM_GETITEMCOUNT, TB_BUTTONCOUNT, TVM_GETCOUNT};
use windows::Win32::UI::Input::KeyboardAndMouse::VK_ESCAPE;
use windows::Win32::UI::WindowsAndMessaging::{
    EnumChildWindows, EnumWindows, GetAncestor, GetWindow, GW_CHILD, GW_HWNDNEXT, GetClassNameW, GetClientRect, GetParent, GetWindowLongW, GetWindowRect,
    GetDlgCtrlID, GetGUIThreadInfo, GetLayeredWindowAttributes, GetMenu, GUITHREADINFO, GetMenuItemCount, GetWindowThreadProcessId, IsWindow, GWL_EXSTYLE, LAYERED_WINDOW_ATTRIBUTES_FLAGS, IsWindowVisible, PostMessageW, SendMessageTimeoutW, CB_GETCOUNT, GA_ROOT,
    GWL_STYLE, LB_GETCOUNT, SMTO_ABORTIFHUNG, SMTO_BLOCK, WM_CANCELMODE, WM_GETFONT, WM_NULL, NONCLIENTMETRICSW, SPI_GETNONCLIENTMETRICS, SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, SystemParametersInfoW, WM_CLOSE, GUI_INMENUMODE, GUI_INMOVESIZE, GUI_POPUPMENUMODE, WM_COMMAND, WM_GETTEXT, WM_KEYDOWN, WM_KEYUP,
};

const MAX_CONTROLS: usize = 400;
const PW_RENDERFULLCONTENT: u32 = 2;

pub fn handle(hwnd: HWND) -> u64 {
    hwnd.0 as usize as u64
}

pub fn hwnd(value: u64) -> HWND {
    HWND(value as usize as *mut _)
}

pub fn rect_of(h: HWND) -> Rect {
    let mut r = RECT::default();
    unsafe {
        let _ = GetWindowRect(h, &mut r);
    }
    [r.left, r.top, r.right, r.bottom].map(unwrap_coordinate)
}

/// Screen rectangle of the client area: the graphics view of SOLIDWORKS is a client area.
pub fn client_on_screen(h: HWND) -> Rect {
    let mut r = RECT::default();
    let mut origin = POINT::default();
    unsafe {
        let _ = GetClientRect(h, &mut r);
        let _ = ClientToScreen(h, &mut origin);
    }
    let (x, y) = (unwrap_coordinate(origin.x), unwrap_coordinate(origin.y));
    [x, y, x + r.right, y + r.bottom]
}

pub fn class_of(h: HWND) -> String {
    let mut buffer = [0u16; 128];
    let n = unsafe { GetClassNameW(h, &mut buffer) }.max(0) as usize;
    String::from_utf16_lossy(&buffer[..n])
}

pub fn text_of(h: HWND) -> String {
    let mut buffer = [0u16; 260];
    let mut copied = 0usize;
    let ok = unsafe {
        SendMessageTimeoutW(
            h,
            WM_GETTEXT,
            WPARAM(buffer.len()),
            LPARAM(buffer.as_mut_ptr() as isize),
            SMTO_ABORTIFHUNG | SMTO_BLOCK,
            300,
            Some(&mut copied),
        )
    };
    if ok.0 == 0 {
        return String::new();
    }
    let n = copied.min(buffer.len());
    String::from_utf16_lossy(&buffer[..n]).trim().to_string()
}

fn send(h: HWND, message: u32) -> usize {
    let mut out = 0usize;
    unsafe {
        let _ = SendMessageTimeoutW(h, message, WPARAM(0), LPARAM(0), SMTO_ABORTIFHUNG | SMTO_BLOCK, 300, Some(&mut out));
    }
    out
}

pub fn pid_of(h: HWND) -> u32 {
    let mut pid = 0u32;
    unsafe { GetWindowThreadProcessId(h, Some(&mut pid)) };
    pid
}

unsafe extern "system" fn collect(h: HWND, data: LPARAM) -> BOOL {
    let list = &mut *(data.0 as *mut Vec<HWND>);
    list.push(h);
    BOOL(1)
}

pub fn top_levels(pid: u32) -> Vec<HWND> {
    let mut all: Vec<HWND> = Vec::new();
    unsafe {
        let _ = EnumWindows(Some(collect), LPARAM(&mut all as *mut _ as isize));
    }
    all.into_iter().filter(|&h| pid_of(h) == pid).collect()
}

pub fn descendants(h: HWND) -> Vec<HWND> {
    let mut all: Vec<HWND> = Vec::new();
    unsafe {
        let _ = EnumChildWindows(Some(h), Some(collect), LPARAM(&mut all as *mut _ as isize));
    }
    all
}

/// Every visible window of the process, top levels and children.
pub fn visible(pid: u32) -> BTreeSet<u64> {
    let mut out = BTreeSet::new();
    for top in top_levels(pid) {
        if unsafe { IsWindowVisible(top) }.as_bool() {
            out.insert(handle(top));
            for child in descendants(top) {
                if unsafe { IsWindowVisible(child) }.as_bool() {
                    out.insert(handle(child));
                }
            }
        }
    }
    out
}

pub fn alive(h: u64) -> bool {
    unsafe { IsWindow(Some(hwnd(h))).as_bool() && IsWindowVisible(hwnd(h)).as_bool() }
}

pub fn root(h: u64) -> u64 {
    handle(unsafe { GetAncestor(hwnd(h), GA_ROOT) })
}

fn parent(h: u64) -> u64 {
    unsafe { GetParent(hwnd(h)) }.map(handle).unwrap_or(0)
}

/// Group new windows by what macOS shows as one window: a new top level, or the new part of an
/// existing one (a PropertyManager page inside the main frame).
pub fn new_groups(before: &BTreeSet<u64>, after: &BTreeSet<u64>) -> Vec<(u64, Vec<u64>)> {
    let fresh: BTreeSet<u64> = after.difference(before).copied().collect();
    let mut groups: Vec<(u64, Vec<u64>)> = Vec::new();
    for &h in &fresh {
        let top = root(h);
        // A tooltip comes and goes by itself: it is not what the command opened. SOLIDWORKS has a
        // balloon of its own that nothing closes either (it ended a careful run, 24.12).
        if ["tooltips_class32", "swBalloonTip"].contains(&class_of(hwnd(top)).as_str()) {
            continue;
        }
        // Only the highest new window of each branch starts a group.
        let mut p = parent(h);
        let mut nested = false;
        while p != 0 && p != top {
            if fresh.contains(&p) {
                nested = true;
                break;
            }
            p = parent(p);
        }
        if nested || (h != top && fresh.contains(&top)) {
            continue;
        }
        match groups.iter_mut().find(|(t, _)| *t == top) {
            Some((_, list)) => list.push(h),
            None => groups.push((top, vec![h])),
        }
    }
    groups
}

/// Only drawing surfaces of SOLIDWORKS (split graphics views), no dialog and no controls: a new
/// layout of the document that stays, not a page left open.
pub fn only_canvas(h: u64) -> bool {
    let canvas = |h: HWND| class_of(h).starts_with("Afx:");
    canvas(hwnd(h)) && descendants(hwnd(h)).into_iter().all(canvas)
}

/// What the main window shows around the document: every visible child of the frame with some
/// area, by class and place (handles may change when a toolbar is rebuilt), and the menu size.
pub fn frame_parts(frame: u64) -> (BTreeSet<String>, i32) {
    let mut parts = BTreeSet::new();
    for child in descendants(hwnd(frame)) {
        if !unsafe { IsWindowVisible(child) }.as_bool() {
            continue;
        }
        let r = rect_of(child);
        if (r[2] - r[0]) * (r[3] - r[1]) >= 400 {
            parts.insert(format!("{} {:?}", class_of(child), r));
        }
    }
    let menu = unsafe { GetMenu(hwnd(frame)) };
    let items = if menu.is_invalid() { 0 } else { unsafe { GetMenuItemCount(Some(menu)) } };
    (parts, items)
}

/// What disappeared between two frame_parts snapshots.
pub fn lost_parts(before: &(BTreeSet<String>, i32), after: &(BTreeSet<String>, i32)) -> Vec<String> {
    let mut out: Vec<String> = before.0.difference(&after.0).cloned().collect();
    if after.1 < before.1 {
        out.push(format!("menu: {} → {}", before.1, after.1));
    }
    out
}

/// Count pixels that differ clearly from the most common colour of a BGRA buffer.
pub fn ink(pixels: &[u8]) -> u32 {
    let mut counts = std::collections::HashMap::new();
    for p in pixels.chunks_exact(4) {
        *counts.entry([p[0] >> 3, p[1] >> 3, p[2] >> 3]).or_insert(0u32) += 1;
    }
    let Some((ground, _)) = counts.into_iter().max_by_key(|(_, n)| *n) else { return 0 };
    let ground = [ground[0] << 3 | 4, ground[1] << 3 | 4, ground[2] << 3 | 4];
    pixels
        .chunks_exact(4)
        .filter(|p| (0..3).map(|c| p[c].abs_diff(ground[c])).max().unwrap() > 48)
        .count() as u32
}

/// What Wine paints for a window, through PrintWindow into a private bitmap.
/// The window as it draws itself (PrintWindow with PW_RENDERFULLCONTENT): only this window,
/// never the screen. RGB rows, top to bottom.
pub fn print_window_rgb(h: HWND) -> Option<(u32, u32, Vec<u8>)> {
    let rect = rect_of(h);
    let (w, hgt) = (rect[2] - rect[0], rect[3] - rect[1]);
    if w <= 0 || hgt <= 0 || w > 8192 || hgt > 8192 {
        return None;
    }
    unsafe {
        let screen = GetDC(None);
        let memory = CreateCompatibleDC(Some(screen));
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -hgt,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = std::ptr::null_mut();
        let result = match CreateDIBSection(Some(memory), &info, DIB_RGB_COLORS, &mut bits, None, 0) {
            Ok(bitmap) => {
                let old = SelectObject(memory, HGDIOBJ(bitmap.0));
                std::ptr::write_bytes(bits as *mut u8, 0xff, (w * hgt * 4) as usize);
                let printed = PrintWindow(h, memory, PRINT_WINDOW_FLAGS(PW_RENDERFULLCONTENT)).as_bool();
                let rgb = printed.then(|| {
                    let bgra = std::slice::from_raw_parts(bits as *const u8, (w * hgt * 4) as usize);
                    bgra.chunks_exact(4).flat_map(|p| [p[2], p[1], p[0]]).collect::<Vec<u8>>()
                });
                SelectObject(memory, old);
                let _ = DeleteObject(HGDIOBJ(bitmap.0));
                rgb.map(|v| (w as u32, hgt as u32, v))
            }
            Err(_) => None,
        };
        let _ = DeleteDC(memory);
        ReleaseDC(None, screen);
        result
    }
}

pub fn painted_ink(h: HWND, rect: Rect) -> Option<u32> {
    let (w, hgt) = (rect[2] - rect[0], rect[3] - rect[1]);
    if w <= 0 || hgt <= 0 || w > 8192 || hgt > 8192 {
        return None;
    }
    unsafe {
        let screen = GetDC(None);
        let memory = CreateCompatibleDC(Some(screen));
        let info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -hgt,
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bits = std::ptr::null_mut();
        let result = match CreateDIBSection(Some(memory), &info, DIB_RGB_COLORS, &mut bits, None, 0) {
            Ok(bitmap) => {
                let old = SelectObject(memory, HGDIOBJ(bitmap.0));
                // Fill with a colour no control uses, so "painted nothing" stays one colour.
                std::ptr::write_bytes(bits as *mut u8, 0x5a, (w * hgt * 4) as usize);
                let printed = PrintWindow(h, memory, PRINT_WINDOW_FLAGS(PW_RENDERFULLCONTENT)).as_bool();
                let count = printed.then(|| ink(std::slice::from_raw_parts(bits as *const u8, (w * hgt * 4) as usize)));
                SelectObject(memory, old);
                let _ = DeleteObject(HGDIOBJ(bitmap.0));
                count
            }
            Err(_) => None,
        };
        let _ = DeleteDC(memory);
        ReleaseDC(None, screen);
        result
    }
}

/// Controls whose job is to show text or items.
fn content(h: HWND, class: &str, text: &str) -> bool {
    let style = unsafe { GetWindowLongW(h, GWL_STYLE) } as u32;
    match class.to_ascii_lowercase().as_str() {
        // SS_ICON, SS_BITMAP, SS_ENHMETAFILE, SS_ETCHED* show no text.
        "static" => !text.is_empty() && !matches!(style & 0x1f, 0x03 | 0x0e | 0x0f | 0x10 | 0x11 | 0x12),
        "button" | "edit" | "syslink" | "richedit20w" | "richedit50w" | "msctls_statusbar32" => !text.is_empty(),
        "syslistview32" => send(h, LVM_GETITEMCOUNT) > 0,
        "systreeview32" => send(h, TVM_GETCOUNT) > 0,
        "toolbarwindow32" => send(h, TB_BUTTONCOUNT) > 0,
        "combobox" => !text.is_empty() || send(h, CB_GETCOUNT) > 0,
        "listbox" => send(h, LB_GETCOUNT) > 0,
        _ => false,
    }
}

fn overlaps(a: Rect, b: Rect) -> bool {
    a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]
}

/// The visible standard tab controls under these roots: (control, tabs, selected).
pub fn tab_controls(roots: &[u64]) -> Vec<(u64, usize, usize)> {
    const TCM_GETITEMCOUNT: u32 = 0x1304;
    const TCM_GETCURSEL: u32 = 0x130B;
    let mut out: Vec<(u64, usize, usize)> = Vec::new();
    for &r in roots {
        let mut list = vec![hwnd(r)];
        list.extend(descendants(hwnd(r)));
        for h in list {
            if class_of(h).eq_ignore_ascii_case("SysTabControl32") && unsafe { IsWindowVisible(h) }.as_bool() {
                let count = send(h, TCM_GETITEMCOUNT);
                let selected = send(h, TCM_GETCURSEL);
                if (2..=40).contains(&count) && selected < count && !out.iter().any(|(t, ..)| *t == handle(h)) {
                    out.push((handle(h), count, selected));
                }
            }
        }
    }
    out
}

fn tree_message(control: u64, message: u32, code: usize, item: isize) -> isize {
    let mut out = 0usize;
    unsafe {
        let _ = SendMessageTimeoutW(hwnd(control), message, WPARAM(code), LPARAM(item), SMTO_ABORTIFHUNG, 3000, Some(&mut out));
    }
    out as isize
}

/// The page lists of a dialog (the tree at the left of Options): each visible tree with its
/// selected item and all the others, top to bottom. Item handles are plain values that hold
/// in this process too. A tree without a selection is a list of data, not of pages.
pub fn page_trees(top: u64) -> Vec<(u64, isize, Vec<isize>)> {
    const TVM_GETNEXTITEM: u32 = 0x110A;
    const NEXT: usize = 1;
    const CHILD: usize = 4;
    const CARET: usize = 9;
    fn walk(control: u64, mut item: isize, depth: u32, out: &mut Vec<isize>) {
        while item != 0 && out.len() < 80 {
            out.push(item);
            if depth > 0 {
                walk(control, tree_message(control, TVM_GETNEXTITEM, CHILD, item), depth - 1, out);
            }
            item = tree_message(control, TVM_GETNEXTITEM, NEXT, item);
        }
    }
    let mut out = Vec::new();
    for h in descendants(hwnd(top)) {
        if class_of(h).eq_ignore_ascii_case("SysTreeView32") && unsafe { IsWindowVisible(h) }.as_bool() {
            let control = handle(h);
            let selected = tree_message(control, TVM_GETNEXTITEM, CARET, 0);
            let mut items = Vec::new();
            walk(control, tree_message(control, TVM_GETNEXTITEM, 0, 0), 3, &mut items);
            items.retain(|i| *i != selected);
            if selected != 0 && !items.is_empty() {
                out.push((control, selected, items));
            }
        }
    }
    out
}

/// Select an item of a tree, as a click on it does.
/// What a window shows beside the tree `control`: its visible controls and their places, no texts.
/// A list of data (the materials) leaves this alone; a tree of pages (Options) changes it.
pub fn page_layout(top: u64, control: u64) -> Vec<(u64, Rect)> {
    descendants(hwnd(top))
        .into_iter()
        .filter(|h| handle(*h) != control && unsafe { IsWindowVisible(*h) }.as_bool())
        .map(|h| (handle(h), rect_of(h)))
        .collect()
}

pub fn select_page(control: u64, item: isize) {
    tree_message(control, 0x110B, 9, item);
}

/// An empty message into the queue of the window's thread: it wakes a thread that waits.
pub fn nudge(h: u64) {
    unsafe {
        let _ = PostMessageW(Some(hwnd(h)), WM_NULL, WPARAM(0), LPARAM(0));
    }
}

/// Turn to a tab the way the keyboard does, so the dialog hears of it (TCM_SETCURFOCUS).
pub fn select_tab(control: u64, index: usize) {
    const TCM_SETCURFOCUS: u32 = 0x1330;
    let mut out = 0usize;
    unsafe {
        let _ = SendMessageTimeoutW(hwnd(control), TCM_SETCURFOCUS, WPARAM(index), LPARAM(0), SMTO_ABORTIFHUNG, 3000, Some(&mut out));
    }
}

/// Describe one group: the window (or new subtree) and the controls inside it.
/// The text as a control shows it: "&&" is "&", a single "&" marks the access key.
pub fn shown_text(text: &str) -> String {
    let mut out = String::new();
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '&' {
            if chars.peek() == Some(&'&') {
                out.push('&');
                chars.next();
            }
        } else {
            out.push(c);
        }
    }
    out
}

/// Width and height of the text in the control's own font (the message font when the control's
/// font cannot be selected from this process), in pixels.
pub fn text_extent(h: HWND, text: &str) -> Option<[i32; 2]> {
    let shown = shown_text(text);
    let line = shown.lines().next().unwrap_or("").trim_end();
    if line.trim().is_empty() || shown.contains('\n') || shown.contains('\t') {
        return None;
    }
    let wide: Vec<u16> = line.encode_utf16().collect();
    unsafe {
        let dc = GetDC(Some(h));
        if dc.is_invalid() {
            return None;
        }
        let mut font = 0usize;
        let _ = SendMessageTimeoutW(h, WM_GETFONT, WPARAM(0), LPARAM(0), SMTO_ABORTIFHUNG | SMTO_BLOCK, 300, Some(&mut font));
        let mut created = None;
        let mut old = if font != 0 { SelectObject(dc, HGDIOBJ(font as *mut _)) } else { HGDIOBJ::default() };
        if old.is_invalid() {
            let mut metrics = NONCLIENTMETRICSW { cbSize: std::mem::size_of::<NONCLIENTMETRICSW>() as u32, ..Default::default() };
            if SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, metrics.cbSize, Some(&mut metrics as *mut _ as *mut _), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0)).is_ok() {
                let made = CreateFontIndirectW(&metrics.lfMessageFont);
                old = SelectObject(dc, HGDIOBJ(made.0));
                created = Some(made);
            }
        }
        let mut size = SIZE::default();
        let ok = GetTextExtentPoint32W(dc, &wide, &mut size).as_bool();
        if !old.is_invalid() {
            SelectObject(dc, old);
        }
        if let Some(made) = created {
            let _ = DeleteObject(HGDIOBJ(made.0));
        }
        ReleaseDC(Some(h), dc);
        ok.then_some([size.cx, size.cy])
    }
}

/// How far a control reaches past the client area of its parent, in pixels.
fn outside_parent(h: HWND, rect: Rect) -> i32 {
    let Ok(parent) = (unsafe { GetParent(h) }) else { return 0 };
    if parent.is_invalid() {
        return 0;
    }
    let p = client_on_screen(parent);
    if p[2] <= p[0] || p[3] <= p[1] {
        return 0;
    }
    [p[0] - rect[0], rect[2] - p[2], p[1] - rect[1], rect[3] - p[3]].into_iter().max().unwrap_or(0).max(0)
}

/// `h` and its parents up to the top level, `h` first.
fn chain(h: u64) -> Vec<u64> {
    let mut out = vec![h];
    let mut up = parent(h);
    while up != 0 && !out.contains(&up) && out.len() < 64 {
        out.push(up);
        up = parent(up);
    }
    out
}

/// The children of `p` in z-order, topmost first.
fn children_in_z_order(p: u64) -> Vec<u64> {
    let mut out = Vec::new();
    let mut next = unsafe { GetWindow(hwnd(p), GW_CHILD) }.ok();
    while let Some(h) = next {
        if out.len() >= 4096 || out.contains(&handle(h)) {
            break;
        }
        out.push(handle(h));
        next = unsafe { GetWindow(h, GW_HWNDNEXT) }.ok();
    }
    out
}

/// Rectangles of the visible windows of `top` that are neither the view, nor inside it, nor hold
/// it, and lie above it in z-order. A window behind the view is meant to be hidden by it.
pub fn panels_beside(top: u64, view: u64) -> Vec<Rect> {
    let mut family = BTreeSet::from([view]);
    family.extend(descendants(hwnd(view)).into_iter().map(handle));
    let mut up = parent(view);
    while up != 0 && family.insert(up) {
        up = parent(up);
    }
    let view_chain = chain(view);
    descendants(hwnd(top))
        .into_iter()
        .filter(|h| !family.contains(&handle(*h)) && unsafe { IsWindowVisible(*h) }.as_bool())
        .filter(|h| sweep_core::protocol::on_top(&view_chain, &chain(handle(*h)), &children_in_z_order))
        .map(rect_of)
        .collect()
}

pub fn describe(top: u64, roots: &[u64], view: Option<Rect>) -> WindowRecord {
    let frame = rect_of(hwnd(top));
    let is_new_top = roots == [top];
    let main = roots[0];
    let mut controls = Vec::new();
    let mut seen = BTreeSet::new();
    for &r in roots {
        let mut list = vec![hwnd(r)];
        list.extend(descendants(hwnd(r)));
        for h in list {
            if controls.len() >= MAX_CONTROLS || !seen.insert(handle(h)) || !unsafe { IsWindowVisible(h) }.as_bool() {
                continue;
            }
            let rect = rect_of(h);
            if !overlaps(rect, frame) && (rect[2] > rect[0] && rect[3] > rect[1]) {
                continue; // Scrolled out of the window: nothing to see.
            }
            let class = class_of(h);
            let text = text_of(h);
            let has_content = handle(h) != top && content(h, &class, &text);
            let guest_ink = if has_content { painted_ink(h, rect) } else { None };
            let style = unsafe { GetWindowLongW(h, GWL_STYLE) } as u32;
            let ctrl_id = unsafe { GetDlgCtrlID(h) };
            let text_size = if (class.eq_ignore_ascii_case("button") || class.eq_ignore_ascii_case("static")) && handle(h) != top { text_extent(h, &text) } else { None };
            let parent = unsafe { GetParent(h) }.map(handle).unwrap_or(0);
            let outside = if handle(h) != top { outside_parent(h, rect) } else { 0 };
            controls.push(ControlRecord { hwnd: handle(h), class, text, rect, has_content, guest_ink, style, ctrl_id, text_size, parent, outside });
        }
    }
    let guest_ink = if is_new_top { painted_ink(hwnd(top), frame) } else { None };
    let style = unsafe { GetWindowLongW(hwnd(main), GWL_STYLE) } as u32;
    let ex_style = unsafe { GetWindowLongW(hwnd(top), GWL_EXSTYLE) } as u32;
    let layered_attributes = (ex_style & 0x0008_0000 != 0).then(|| {
        let (mut key, mut alpha, mut flags) = (Default::default(), 0u8, LAYERED_WINDOW_ATTRIBUTES_FLAGS(0));
        unsafe { GetLayeredWindowAttributes(hwnd(top), Some(&mut key), Some(&mut alpha), Some(&mut flags)) }.is_ok()
    });
    let over_view = view.is_some_and(|v| is_new_top && overlaps(frame, v));
    WindowRecord {
        hwnd: main,
        class: class_of(hwnd(main)),
        title: text_of(hwnd(top)),
        frame,
        rect: rect_of(hwnd(main)),
        top_level: is_new_top,
        capture: None,
        guest_ink,
        style,
        ex_style,
        layered_attributes,
        over_view,
        controls,
    }
}

/// Press Escape where SOLIDWORKS has the keyboard focus (its GUI thread's focus window), or on
/// the frame: a PropertyManager page cancels on Escape, not on WM_CLOSE.
pub fn escape_at_focus(frame: u64) {
    let thread = unsafe { GetWindowThreadProcessId(hwnd(frame), None) };
    let mut info = GUITHREADINFO { cbSize: std::mem::size_of::<GUITHREADINFO>() as u32, ..Default::default() };
    let target = if unsafe { GetGUIThreadInfo(thread, &mut info) }.is_ok() && !info.hwndFocus.is_invalid() {
        handle(info.hwndFocus)
    } else {
        frame
    };
    dismiss(target, 2);
    if target != frame {
        dismiss(frame, 2);
    }
}

/// Ask a window to go away the way a person would: Cancel, then Close, then Escape.
/// A command that does not return although no new window is visible is usually inside a modal
/// loop of the main thread: a menu being tracked, a mouse capture, a dialog that is not visible
/// (yet). Cancel what the thread reports and say what it was.
pub fn cancel_modal(frame: u64) -> String {
    let thread = unsafe { GetWindowThreadProcessId(hwnd(frame), None) };
    let mut info = GUITHREADINFO { cbSize: std::mem::size_of::<GUITHREADINFO>() as u32, ..Default::default() };
    if unsafe { GetGUIThreadInfo(thread, &mut info) }.is_err() {
        escape_at_focus(frame);
        return "состояние потока окна неизвестно".into();
    }
    let mut seen = Vec::new();
    let flags = info.flags.0;
    if flags & (GUI_INMENUMODE.0 | GUI_POPUPMENUMODE.0) != 0 {
        seen.push("открыто меню".to_string());
        let owner = if info.hwndMenuOwner.is_invalid() { hwnd(frame) } else { info.hwndMenuOwner };
        unsafe {
            let _ = PostMessageW(Some(owner), WM_CANCELMODE, WPARAM(0), LPARAM(0));
        }
        dismiss(handle(owner), 2);
    }
    if flags & GUI_INMOVESIZE.0 != 0 {
        seen.push("окно в режиме перемещения".into());
    }
    if !info.hwndCapture.is_invalid() {
        seen.push(format!("мышь захвачена окном {}", class_of(info.hwndCapture)));
        unsafe {
            let _ = PostMessageW(Some(info.hwndCapture), WM_CANCELMODE, WPARAM(0), LPARAM(0));
        }
    }
    if !info.hwndActive.is_invalid() && handle(info.hwndActive) != frame {
        let active = handle(info.hwndActive);
        let shown = unsafe { IsWindowVisible(info.hwndActive) }.as_bool();
        seen.push(format!("активно {}окно {} «{}»", if shown { "" } else { "невидимое " }, class_of(info.hwndActive), text_of(info.hwndActive)));
        dismiss(active, 0);
        dismiss(active, 2);
    }
    escape_at_focus(frame);
    if seen.is_empty() { "модального окна не видно".into() } else { seen.join("; ") }
}

pub fn dismiss(h: u64, step: u32) {
    let w = Some(hwnd(h));
    // IDCANCEL only for dialogs: another control may take command 2 for something of its own.
    if step == 0 && class_of(hwnd(h)) != "#32770" {
        return;
    }
    unsafe {
        let _ = match step {
            0 => PostMessageW(w, WM_COMMAND, WPARAM(2), LPARAM(0)), // IDCANCEL
            1 => PostMessageW(w, WM_CLOSE, WPARAM(0), LPARAM(0)),
            _ => PostMessageW(w, WM_KEYDOWN, WPARAM(VK_ESCAPE.0 as usize), LPARAM(1))
                .and_then(|_| PostMessageW(w, WM_KEYUP, WPARAM(VK_ESCAPE.0 as usize), LPARAM(0xC000_0001u32 as isize))),
        };
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn ink_counts_only_clear_differences() {
        let mut buffer = vec![200u8; 4 * 100];
        assert_eq!(super::ink(&buffer), 0);
        for p in buffer.chunks_exact_mut(4).take(10) {
            p[0] = 0;
            p[1] = 0;
            p[2] = 0;
        }
        assert_eq!(super::ink(&buffer), 10);
    }
}
