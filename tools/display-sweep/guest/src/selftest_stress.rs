//! Does the tester catch bugs? A window of our own with three planted ones, and the same window
//! without them. Needs no SOLIDWORKS: `sw-sweep.exe --selftest-stress`.

use std::collections::BTreeSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::Duration;

use windows::core::{w, PCWSTR};
use windows::Win32::Foundation::{HWND, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, GetDlgItem, GetMessageW, PostMessageW, PostQuitMessage, RegisterClassW,
    SetWindowPos, SetWindowTextW, ShowWindow, TranslateMessage, HMENU, MSG, SIZE_MINIMIZED, SIZE_RESTORED, SWP_NOACTIVATE, SWP_NOZORDER,
    SW_HIDE, WINDOW_EX_STYLE, WINDOW_STYLE, WM_CLOSE, WM_DESTROY, WM_MOVE, WM_SIZE, WNDCLASSW, WS_CHILD, WS_OVERLAPPEDWINDOW, WS_VISIBLE,
};

use crate::{stress, win};

static BUGGY: AtomicBool = AtomicBool::new(false);
static WAS_MINIMIZED: AtomicBool = AtomicBool::new(false);
static SEEN_SMALL: AtomicBool = AtomicBool::new(false);

const HIDDEN_AFTER_RESTORE: i32 = 101;
const STAYS_MOVED: i32 = 102;
const LOSES_TEXT: i32 = 103;

unsafe extern "system" fn proc(h: HWND, message: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let buggy = BUGGY.load(Ordering::SeqCst);
    let child = |id: i32| unsafe { GetDlgItem(Some(h), id) }.ok();
    match message {
        WM_SIZE if buggy && wp.0 as u32 == SIZE_MINIMIZED => WAS_MINIMIZED.store(true, Ordering::SeqCst),
        WM_SIZE if buggy && wp.0 as u32 == SIZE_RESTORED => {
            let width = (lp.0 & 0xffff) as i32;
            if width > 0 && width < 320 {
                // Bug 1: a layout for the small size that is never taken back.
                SEEN_SMALL.store(true, Ordering::SeqCst);
                if let Some(c) = child(STAYS_MOVED) {
                    let _ = unsafe { SetWindowPos(c, None, 90, 90, 80, 24, SWP_NOZORDER | SWP_NOACTIVATE) };
                }
            }
            if WAS_MINIMIZED.swap(false, Ordering::SeqCst) {
                // Bug 2: a control that does not come back after restore.
                if let Some(c) = child(HIDDEN_AFTER_RESTORE) {
                    let _ = unsafe { ShowWindow(c, SW_HIDE) };
                }
            }
        }
        // Bug 3: the text goes when the window is moved far away.
        WM_MOVE if buggy && (lp.0 & 0xffff) as i16 > 600 => {
            if let Some(c) = child(LOSES_TEXT) {
                let _ = unsafe { SetWindowTextW(c, w!("")) };
            }
        }
        WM_CLOSE => {
            let _ = unsafe { DestroyWindow(h) };
            return LRESULT(0);
        }
        WM_DESTROY => unsafe { PostQuitMessage(0) },
        _ => {}
    }
    unsafe { DefWindowProcW(h, message, wp, lp) }
}

/// The window lives on a thread of its own, like a program being tested.
fn open(tx: mpsc::Sender<u64>) {
    unsafe {
        let instance = GetModuleHandleW(None).unwrap_or_default();
        let class = WNDCLASSW { lpfnWndProc: Some(proc), hInstance: instance.into(), lpszClassName: w!("SweepStressSelftest"), ..Default::default() };
        RegisterClassW(&class);
        let Ok(top) = CreateWindowExW(WINDOW_EX_STYLE(0), w!("SweepStressSelftest"), w!("selftest"), WS_OVERLAPPEDWINDOW | WS_VISIBLE, 40, 40, 420, 320, None, None, Some(instance.into()), None) else {
            let _ = tx.send(0);
            return;
        };
        let add = |class: PCWSTR, text: PCWSTR, id: i32, y: i32| {
            let _ = CreateWindowExW(WINDOW_EX_STYLE(0), class, text, WINDOW_STYLE((WS_CHILD | WS_VISIBLE).0), 20, y, 160, 24, Some(top), Some(HMENU(id as usize as *mut _)), Some(instance.into()), None);
        };
        add(w!("BUTTON"), w!("Hidden after restore"), HIDDEN_AFTER_RESTORE, 20);
        add(w!("BUTTON"), w!("Stays moved"), STAYS_MOVED, 60);
        add(w!("STATIC"), w!("Loses its text"), LOSES_TEXT, 100);
        let _ = tx.send(win::handle(top));
        let mut message = MSG::default();
        while GetMessageW(&mut message, None, 0, 0).as_bool() {
            let _ = TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
}

fn round(buggy: bool) -> Option<BTreeSet<(&'static str, &'static str, i32)>> {
    BUGGY.store(buggy, Ordering::SeqCst);
    WAS_MINIMIZED.store(false, Ordering::SeqCst);
    SEEN_SMALL.store(false, Ordering::SeqCst);
    let (tx, rx) = mpsc::channel();
    let thread = std::thread::spawn(move || open(tx));
    let top = rx.recv_timeout(Duration::from_secs(20)).ok().filter(|h| *h != 0)?;
    std::thread::sleep(Duration::from_millis(1500));
    let baseline = win::describe(top, &[top], None);
    eprintln!("selftest: {} elements, provoking (bugs {})", baseline.controls.len(), if buggy { "planted" } else { "off" });
    let outcome = stress::torture(&baseline, top, &[top], None, None, |_| {});
    let found = outcome
        .defects
        .iter()
        .map(|(what, d)| {
            eprintln!("  {what}: {} {} — {}", d.kind, d.control, d.detail);
            let id = [HIDDEN_AFTER_RESTORE, STAYS_MOVED, LOSES_TEXT].into_iter().find(|id| d.control.contains(&format!("#{id}"))).unwrap_or(0);
            (*what, d.kind, id)
        })
        .collect();
    let _ = unsafe { PostMessageW(Some(win::hwnd(top)), WM_CLOSE, WPARAM(0), LPARAM(0)) };
    let _ = thread.join();
    Some(found)
}

/// 0 when every planted bug is caught and the sound window is clean.
pub fn run() -> i32 {
    let (Some(sound), Some(buggy)) = (round(false), round(true)) else {
        println!("selftest-stress: не удалось создать окно");
        return 3;
    };
    let wanted = BTreeSet::from([
        ("resize", "STRESS_LAYOUT_SHIFTED", STAYS_MOVED),
        ("offscreen", "STRESS_TEXT_LOST", LOSES_TEXT),
        ("minimize", "STRESS_CONTROL_VANISHED", HIDDEN_AFTER_RESTORE),
    ]);
    let missed: Vec<_> = wanted.difference(&buggy).collect();
    let extra: Vec<_> = buggy.difference(&wanted).collect();
    println!("selftest-stress: на исправном окне найдено {}, из 3 заложенных багов поймано {}, лишних {}", sound.len(), wanted.len() - missed.len(), extra.len());
    if !missed.is_empty() {
        println!("  не пойманы: {missed:?}");
    }
    if !extra.is_empty() {
        println!("  лишние: {extra:?}");
    }
    i32::from(!(sound.is_empty() && missed.is_empty() && extra.is_empty()))
}
