//! The tester: bother an open window the way a user does, undo it, and see what did not come back.
//! Nothing here presses a button: only the window's size, place and visibility are touched.

use std::collections::BTreeSet;
use std::time::Duration;

use sweep_core::protocol::{Rect, WindowRecord};
use sweep_core::stress::{compare, Defect};
use windows::Win32::Foundation::RECT;
use windows::Win32::Graphics::Gdi::{RedrawWindow, RDW_ALLCHILDREN, RDW_ERASE, RDW_FRAME, RDW_INVALIDATE};
use windows::Win32::UI::WindowsAndMessaging::{
    GetSystemMetrics, GetWindowLongW, GetWindowRect, IsHungAppWindow, IsIconic, IsZoomed, SetWindowPos, ShowWindowAsync, GWL_STYLE, SM_CXSCREEN, SM_CYSCREEN,
    SWP_ASYNCWINDOWPOS, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, SWP_NOZORDER, SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, WS_THICKFRAME,
};

use crate::win;

/// In this order: minimising comes last, as it is the most likely to leave a window broken.
pub const PROVOCATIONS: [&str; 4] = ["repaint", "resize", "offscreen", "minimize"];

fn pause(ms: u64) {
    std::thread::sleep(Duration::from_millis(ms));
}

/// Do one thing to the window and undo it. False when it does not apply to this window.
pub fn provoke(top: u64, frame: Option<u64>, what: &str) -> bool {
    let h = win::hwnd(top);
    let mut r = RECT::default();
    if unsafe { GetWindowRect(h, &mut r) }.is_err() {
        return false;
    }
    let flags = SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS;
    let (w, high) = (r.right - r.left, r.bottom - r.top);
    let zoomed = unsafe { IsZoomed(h) }.as_bool();
    match what {
        "repaint" => unsafe {
            let _ = RedrawWindow(Some(h), None, None, RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_ALLCHILDREN);
            pause(500);
        },
        "resize" => unsafe {
            // A user cannot resize a window with a fixed border, and such a dialog does not lay
            // itself out again: what breaks there would be our own doing.
            if Some(top) != frame && GetWindowLongW(h, GWL_STYLE) as u32 & WS_THICKFRAME.0 == 0 {
                return false;
            }
            // A maximised window is restored first, and goes back to its normal size before it is
            // maximised again, so that the size SOLIDWORKS remembers does not change.
            let (mut r, mut w, mut high) = (r, w, high);
            if zoomed {
                let _ = ShowWindowAsync(h, SW_RESTORE);
                pause(500);
                if GetWindowRect(h, &mut r).is_err() {
                    let _ = ShowWindowAsync(h, SW_MAXIMIZE);
                    return false;
                }
                (w, high) = (r.right - r.left, r.bottom - r.top);
            }
            let _ = SetWindowPos(h, None, 0, 0, (w * 2 / 3).max(200), (high * 2 / 3).max(150), flags | SWP_NOMOVE);
            pause(700);
            let _ = SetWindowPos(h, None, r.left, r.top, w, high, flags);
            if zoomed {
                let _ = ShowWindowAsync(h, SW_MAXIMIZE);
            }
            pause(900);
        },
        // Only a dialog: a maximised main window does not move.
        "offscreen" => unsafe {
            if Some(top) == frame || zoomed {
                return false;
            }
            let (sw, sh) = (GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN));
            let _ = SetWindowPos(h, None, sw - 40, sh - 40, 0, 0, flags | SWP_NOSIZE);
            pause(600);
            let _ = SetWindowPos(h, None, r.left, r.top, 0, 0, flags | SWP_NOSIZE);
            pause(700);
        },
        // The main window: its dialogs and panels are hidden with it and must all come back.
        "minimize" => unsafe {
            let owner = win::hwnd(frame.unwrap_or(top));
            let _ = ShowWindowAsync(owner, SW_MINIMIZE);
            pause(900);
            if IsIconic(owner).as_bool() {
                let _ = ShowWindowAsync(owner, SW_RESTORE);
            }
            pause(1200);
        },
        _ => return false,
    }
    true
}

pub struct Outcome {
    /// What broke, and after which provocation it was first seen.
    pub defects: Vec<(&'static str, Defect)>,
    /// The window as read after each provocation, for the picture checks on the macOS side.
    pub windows: Vec<WindowRecord>,
}

/// Every provocation on one window, each compared with `baseline`. A defect that stays is told
/// once, with the provocation that caused it.
pub fn torture(baseline: &WindowRecord, top: u64, roots: &[u64], frame: Option<u64>, view: Option<Rect>, mut picture: impl FnMut(&mut WindowRecord)) -> Outcome {
    let mut out = Outcome { defects: Vec::new(), windows: Vec::new() };
    let mut told: BTreeSet<(&'static str, String)> = BTreeSet::new();
    for what in PROVOCATIONS {
        if crate::control::cut() || !win::alive(top) || unsafe { IsHungAppWindow(win::hwnd(top)) }.as_bool() {
            break;
        }
        if !provoke(top, frame, what) {
            continue;
        }
        let mut now = win::describe(top, roots, view);
        for defect in compare(baseline, &now) {
            if told.insert((defect.kind, defect.control.clone())) {
                out.defects.push((what, defect));
            }
        }
        now.title = format!("{} [после: {what}]", now.title);
        picture(&mut now);
        out.windows.push(now);
    }
    out
}
