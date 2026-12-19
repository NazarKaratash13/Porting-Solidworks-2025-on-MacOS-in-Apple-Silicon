//! Messages from sw-sweep.exe (inside Wine) to display-sweep (on macOS), one JSON object per line.
//!
//! When the guest needs a picture of the screen it sends `Capture` and waits for one line
//! `ack <seq> ok|fail` on its standard input, so the dialog stays open while macOS takes it.

use serde::{Deserialize, Serialize};

pub type Rect = [i32; 4];

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "t", rename_all = "snake_case")]
pub enum Event {
    Hello {
        version: String,
        /// Windows process id of SLDWORKS.exe.
        pid: u32,
        revision: String,
        /// Windows path of SLDWORKS.exe.
        executable: String,
        commands_total: usize,
        /// Commands this run will try: allowed ones, cut by --limit, in each context.
        planned: usize,
        /// Commands the policy allows in one context, before --limit.
        #[serde(default)]
        allowed: usize,
    },
    /// Keep the window on screen until the host answers.
    Capture { seq: u32, hwnd: u64, rect: Rect, title: String },
    Command(CommandRecord),
    View(ViewRecord),
    /// Something the guest itself saw: a hang, a crash, a setting that changed, a setup error.
    Problem { kind: String, severity: String, subject: String, detail: String },
    Done { ran: usize, skipped: usize, opened_ui: usize, unavailable: usize, seconds: f64 },
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommandRecord {
    pub context: String,
    pub name: String,
    pub id: i32,
    /// OPENED_UI, NO_UI, UNAVAILABLE, TIMEOUT, SKIPPED, LOST (SOLIDWORKS went away).
    pub status: String,
    pub seconds: f64,
    #[serde(default)]
    pub windows: Vec<WindowRecord>,
    /// The new windows could not be closed by Cancel, Close or Escape.
    #[serde(default)]
    pub stuck: bool,
    /// Parts of the main window that were visible before the command and are gone after it was
    /// closed (toolbars, CommandManager, panels, the menu), as "class [l,t,r,b]" or "menu: N → M".
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub lost: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WindowRecord {
    pub hwnd: u64,
    pub class: String,
    pub title: String,
    /// Screen rectangle of the top-level window that holds this one (what macOS captures).
    pub frame: Rect,
    pub rect: Rect,
    pub top_level: bool,
    /// Sequence number of the capture taken while it was open, if any.
    #[serde(default)]
    pub capture: Option<u32>,
    /// Ink pixels Wine itself painted for the whole window (PrintWindow), if it could tell.
    /// PrintWindow in Wine is WM_PRINT only: it never holds the OpenGL model area (risk W18).
    #[serde(default)]
    pub guest_ink: Option<u32>,
    /// GWL_STYLE and GWL_EXSTYLE, to tell popups and layered windows apart (risk W12).
    #[serde(default)]
    pub style: u32,
    #[serde(default)]
    pub ex_style: u32,
    /// For WS_EX_LAYERED: whether GetLayeredWindowAttributes answers (false means the window was
    /// never given its attributes, which WineMac does not show).
    #[serde(default)]
    pub layered_attributes: Option<bool>,
    /// The window overlaps the OpenGL graphics view, where the Metal layer can cover it.
    #[serde(default)]
    pub over_view: bool,
    pub controls: Vec<ControlRecord>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ControlRecord {
    pub hwnd: u64,
    pub class: String,
    pub text: String,
    pub rect: Rect,
    /// The control should show something: text, list items, toolbar buttons.
    pub has_content: bool,
    /// Ink pixels in the control's own PrintWindow image; None when PrintWindow failed.
    #[serde(default)]
    pub guest_ink: Option<u32>,
    /// GWL_STYLE: for a Button its low bits say push, check box, radio or owner-drawn.
    #[serde(default)]
    pub style: u32,
    /// GetDlgCtrlID: the same in every interface language, unlike the text.
    #[serde(default)]
    pub ctrl_id: i32,
}

/// The kind of a Win32 button from its style, as the Windows headers name it.
pub fn button_kind(style: u32) -> &'static str {
    match style & 0x0f {
        0x0 => "BS_PUSHBUTTON",
        0x1 => "BS_DEFPUSHBUTTON",
        0x2 => "BS_CHECKBOX",
        0x3 => "BS_AUTOCHECKBOX",
        0x4 => "BS_RADIOBUTTON",
        0x5 => "BS_3STATE",
        0x6 => "BS_AUTO3STATE",
        0x7 => "BS_GROUPBOX",
        0x9 => "BS_AUTORADIOBUTTON",
        0xb => "BS_OWNERDRAW",
        _ => "BS_OTHER",
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ViewRecord {
    pub seq: u32,
    pub scenario: String,
    /// Windows path of the BMP SOLIDWORKS saved.
    pub bmp: String,
    /// Screen rectangle of the graphics view and of its top-level frame.
    pub view: Rect,
    pub frame: Rect,
    pub saved: bool,
    #[serde(default)]
    pub note: String,
}

pub fn parse_line(line: &str) -> Option<Event> {
    serde_json::from_str(line.trim()).ok()
}

pub fn ack(seq: u32, ok: bool) -> String {
    format!("ack {seq} {}\n", if ok { "ok" } else { "fail" })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn events_round_trip_as_tagged_json_lines() {
        let event = Event::Capture { seq: 3, hwnd: 0x1234, rect: [1, 2, 300, 400], title: "Options".into() };
        let line = serde_json::to_string(&event).unwrap();
        assert!(line.starts_with("{\"t\":\"capture\""));
        match parse_line(&line) {
            Some(Event::Capture { seq: 3, hwnd: 0x1234, .. }) => {}
            other => panic!("{other:?}"),
        }
        assert!(parse_line("garbage").is_none());
        assert_eq!(ack(3, true), "ack 3 ok\n");
    }
}
