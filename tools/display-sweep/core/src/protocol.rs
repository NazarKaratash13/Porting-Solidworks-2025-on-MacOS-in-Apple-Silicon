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
        /// Of the planned commands, how many an earlier part of the run already did (skipped now).
        #[serde(default)]
        done_before: usize,
    },
    /// Keep the window on screen until the host answers.
    Capture { seq: u32, hwnd: u64, rect: Rect, title: String },
    Command(CommandRecord),
    View(ViewRecord),
    /// Something the guest itself saw: a hang, a crash, a setting that changed, a setup error.
    Problem { kind: String, severity: String, subject: String, detail: String },
    Done { ran: usize, skipped: usize, opened_ui: usize, unavailable: usize, seconds: f64 },
    /// The guest is about to run this command: if SOLIDWORKS dies or hangs before the matching
    /// `Command`, the host knows which command it was.
    Begin { context: String, name: String, id: i32 },
    /// Written by the host: SOLIDWORKS was restarted after a crash or a hang, and the walk goes on
    /// after `command`.
    Restart { number: u32, reason: String, command: String },
    /// Every 10 s while the guest waits for SOLIDWORKS to start or settle.
    Alive { starting: bool },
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
    /// Selections tried before the command when it opened nothing without one ("face", "edge",
    /// "feature", "plane"); the last one is what the record shows.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tried: Vec<String>,
    /// A window that came after the command had already returned: how many milliseconds later.
    /// The host learns from these how long to wait for such windows (older runs have none).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub late_ms: Option<u32>,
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
    /// Width and height of its text in its font (GetTextExtentPoint32), one line, "&" removed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text_size: Option<[i32; 2]>,
    /// The parent window, to tell siblings apart.
    #[serde(default)]
    pub parent: u64,
    /// Pixels the control reaches past its parent's client area.
    #[serde(default)]
    pub outside: i32,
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
    /// Pixels of the reference per unit of `view` (2 on Retina); 0 in runs recorded before it.
    #[serde(default)]
    pub scale: u32,
    /// Panels lying over the view (FeatureManager, PropertyManager): not compared.
    #[serde(default)]
    pub covered: Vec<Rect>,
    /// `covered` holds only windows above the view in z-order. False in runs recorded before the
    /// guest checked it: there a window behind the view (meant to be hidden) may be among them.
    #[serde(default)]
    pub covered_on_top: bool,
}

/// The parts of the view that other windows cover. A window over half the view or more is what
/// holds the view (or lies behind it), not a panel on top.
pub fn covering(view: Rect, others: &[Rect]) -> Vec<Rect> {
    let area = |r: Rect| i64::from((r[2] - r[0]).max(0)) * i64::from((r[3] - r[1]).max(0));
    let mut out: Vec<Rect> = others
        .iter()
        .map(|o| [o[0].max(view[0]), o[1].max(view[1]), o[2].min(view[2]), o[3].min(view[3])])
        .filter(|c| area(*c) > 0 && area(*c) * 2 < area(view))
        .collect();
    out.sort();
    out.dedup();
    out
}

/// Whether the window `panel` lies on top of the window `view` in the window tree. Each chain runs
/// from the window itself up to the top level (`[self, parent, grandparent, …]`); `children(p)`
/// gives the children of `p` in Win32 z-order, topmost first (GetWindow GW_CHILD, GW_HWNDNEXT).
/// The two windows are compared through their ancestors that are siblings under the nearest common
/// parent. A window behind the view is meant to be hidden by it: it is no panel over the view.
/// When the order cannot be told (no common parent, a window missing from the list), it is not
/// counted as on top.
pub fn on_top(view_chain: &[u64], panel_chain: &[u64], children: &dyn Fn(u64) -> Vec<u64>) -> bool {
    let Some((pi, common)) = panel_chain.iter().enumerate().skip(1).find(|(_, a)| view_chain.contains(a)) else {
        return false;
    };
    let vi = view_chain.iter().position(|a| a == common).unwrap_or(0);
    if vi == 0 {
        return false; // the view holds the panel: it is part of the view
    }
    let (p, v) = (panel_chain[pi - 1], view_chain[vi - 1]);
    let order = children(*common);
    match (order.iter().position(|c| *c == p), order.iter().position(|c| *c == v)) {
        (Some(a), Some(b)) => a < b,
        _ => false,
    }
}

pub fn parse_line(line: &str) -> Option<Event> {
    serde_json::from_str(line.trim()).ok()
}

/// What a run folder already holds, for continuing it after a crash, a hang or an interruption.
#[derive(Debug, Default, PartialEq)]
pub struct Progress {
    /// (context, command name) of every command with a recorded result.
    pub done: std::collections::BTreeSet<(String, String)>,
    /// A command that began and has no result: SOLIDWORKS died or hung on it.
    pub in_flight: Option<(String, String, i32)>,
    /// The highest capture or view number used so far.
    pub last_seq: u32,
    pub views: bool,
    pub restarts: u32,
    /// The last guest run reached its end (`Done`) without a crash, hang or stuck dialog.
    pub finished: bool,
    /// The last guest run saw a crash, a hang or a stuck dialog.
    pub fatal: bool,
    /// Crashes and hangs per context ("none", "part", "sketch").
    pub fatal_by_context: std::collections::BTreeMap<String, u32>,
    /// The walk was told to stop: its plan is not done, whatever it says at the end.
    pub stopped: bool,
}

impl Progress {
    /// Contexts with repeated crashes or hangs (for the report; the walk itself never leaves a
    /// context out on its own: a hang only costs the command that hung).
    pub fn troubled(&self) -> Vec<String> {
        self.fatal_by_context.iter().filter(|(c, n)| **n >= if c.as_str() == "none" { 2 } else { 3 }).map(|(c, _)| c.clone()).collect()
    }
}

/// Problem kinds after which the guest stops and SOLIDWORKS is restarted.
pub const FATAL: &[&str] = &["CRASH", "COMMAND_HUNG", "DIALOG_STUCK", "GUEST_STALLED", "GUEST_FAILED"];

pub fn progress<'a>(events: impl IntoIterator<Item = &'a Event>) -> Progress {
    let mut p = Progress::default();
    for event in events {
        match event {
            Event::Hello { .. } => {
                p.finished = false;
                p.fatal = false;
                p.stopped = false;
            }
            Event::Begin { context, name, id } => p.in_flight = Some((context.clone(), name.clone(), *id)),
            Event::Command(c) => {
                if c.context != "plan" && c.context != "inspect" {
                    p.done.insert((c.context.clone(), c.name.clone()));
                }
                if p.in_flight.as_ref().is_some_and(|(x, n, _)| *x == c.context && *n == c.name) {
                    p.in_flight = None;
                }
                for w in &c.windows {
                    p.last_seq = p.last_seq.max(w.capture.unwrap_or(0));
                }
            }
            Event::Capture { seq, .. } => p.last_seq = p.last_seq.max(*seq),
            Event::View(v) => {
                p.views = true;
                p.last_seq = p.last_seq.max(v.seq);
            }
            Event::Problem { kind, subject, .. } if FATAL.contains(&kind.as_str()) => {
                p.fatal = true;
                if let Some((context, _)) = subject.split_once(" / ") {
                    *p.fatal_by_context.entry(context.to_string()).or_default() += 1;
                }
            }
            Event::Problem { kind, .. } if kind == "STOPPED" => p.stopped = true,
            Event::Problem { .. } | Event::Alive { .. } => {}
            Event::Done { .. } => p.finished = !p.fatal && !p.stopped,
            Event::Restart { number, .. } => {
                p.restarts = p.restarts.max(*number);
                p.finished = false;
                p.in_flight = None;
            }
        }
    }
    p
}

pub fn ack(seq: u32, ok: bool) -> String {
    format!("ack {seq} {}\n", if ok { "ok" } else { "fail" })
}

/// Undo a Wine DPI-mapping artefact in a screen coordinate. For a process that is not DPI aware on a
/// Retina Mac, a slightly negative physical coordinate comes back as (2^32 + 96 * p) / dpi: the
/// graphics view at x = -1 was reported as 22369620 (22.12, DPI 192), so no view could be found on
/// the screen picture. Real coordinates are never near these values; anything else is unchanged.
pub fn unwrap_coordinate(v: i32) -> i32 {
    for dpi in [96i64, 120, 144, 168, 192, 240, 288] {
        let wrap = ((1i64 << 32) + dpi / 2) / dpi;
        if (i64::from(v) - wrap).abs() <= 65_536 {
            return (i64::from(v) - wrap) as i32;
        }
    }
    v
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_windows_above_the_view_count_as_panels_over_it() {
        // Frame 1 holds an MDI client 2 (holding the view 3) and the panes 4 and 5; 4 is above the
        // client in z-order, 5 below it. Pane 4 holds a tree 6.
        let children = |p: u64| -> Vec<u64> {
            match p {
                1 => vec![4, 2, 5],
                2 => vec![3],
                _ => vec![],
            }
        };
        let view = [3, 2, 1];
        assert!(on_top(&view, &[4, 1], &children));
        assert!(on_top(&view, &[6, 4, 1], &children));
        assert!(!on_top(&view, &[5, 1], &children));
        // A child of the view, a window of another frame, a window missing from the list: no.
        assert!(!on_top(&view, &[7, 3, 2, 1], &children));
        assert!(!on_top(&view, &[8, 9], &children));
        assert!(!on_top(&view, &[10, 1], &children));
    }

    #[test]
    fn a_wrapped_negative_coordinate_is_restored() {
        // The view of the run of 22.12: left 22369620, right 22371249, true position -1..1628.
        assert_eq!(unwrap_coordinate(22_369_620), -1);
        assert_eq!(unwrap_coordinate(22_369_620) + 1629, 1628);
        assert_eq!(unwrap_coordinate(29_826_161), -1);
        for v in [-32_000, -1, 0, 39, 1800, 10_000] {
            assert_eq!(unwrap_coordinate(v), v);
        }
    }

    #[test]
    fn panels_over_the_view_are_found_and_its_containers_are_not() {
        // The view and the windows of the Mac run of 22.12: the tree panel lies over its left edge.
        let view = [-1, 144, 1628, 1088];
        let found = covering(view, &[[0, 212, 178, 1085], [0, 39, 1800, 1120], [1700, 0, 1800, 100]]);
        assert_eq!(found, [[0, 212, 178, 1085]]);
    }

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

    fn command(context: &str, name: &str, status: &str) -> Event {
        Event::Command(CommandRecord { context: context.into(), name: name.into(), id: 1, status: status.into(), seconds: 0.0, windows: vec![], stuck: false, lost: vec![], tried: vec![], late_ms: None })
    }

    #[test]
    fn progress_tells_what_is_done_and_what_was_running() {
        let begin = |n: &str| Event::Begin { context: "part".into(), name: n.into(), id: 7 };
        let hello = Event::Hello { version: "1".into(), pid: 1, revision: String::new(), executable: String::new(), commands_total: 3, planned: 3, allowed: 3, done_before: 0 };
        let events = vec![
            hello.clone(),
            Event::Capture { seq: 4, hwnd: 1, rect: [0, 0, 1, 1], title: String::new() },
            begin("A"),
            command("part", "A", "OPENED_UI"),
            begin("B"),
        ];
        let p = progress(&events);
        assert_eq!(p.in_flight, Some(("part".into(), "B".into(), 7)));
        assert!(p.done.contains(&("part".into(), "A".into())) && p.done.len() == 1);
        assert_eq!(p.last_seq, 4);
        assert!(!p.finished);
        // The guest saw the crash itself, then ended its run.
        let mut more = events.clone();
        more.extend([
            command("part", "B", "LOST"),
            Event::Problem { kind: "CRASH".into(), severity: "critical".into(), subject: String::new(), detail: String::new() },
            Event::Done { ran: 2, skipped: 0, opened_ui: 1, unavailable: 0, seconds: 1.0 },
        ]);
        let p = progress(&more);
        assert!(p.in_flight.is_none() && p.done.len() == 2);
        assert!(p.fatal && !p.finished);
        assert!(p.troubled().is_empty());
        let hang = |n: &str| Event::Problem { kind: "COMMAND_HUNG".into(), severity: "high".into(), subject: format!("none / {n}"), detail: String::new() };
        assert_eq!(progress(&[hang("ScanEqual"), hang("Italic")]).troubled(), vec!["none".to_string()]);
        more.push(Event::Restart { number: 1, reason: "CRASH".into(), command: "part / B".into() });
        more.push(hello);
        let p = progress(&more);
        assert_eq!(p.restarts, 1);
        assert!(!p.finished);
    }
}
