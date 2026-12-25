//! Which commands the walk may run. Kept apart from the Windows code so it is tested on any OS.

/// Name parts of commands the walk never runs: they quit, save, print, delete, open files or the
/// web, change add-ins or licences, run macros, or flip a setting that would outlive the night.
pub const DENY: &[&str] = &[
    "exit", "close", "save", "quit", "print", "delete", "pack", "send", "mail", "publish", "upload", "web", "help",
    "tutorial", "url", "http", "browser", "forum", "customer", "support", "feedback", "licens", "activat", "update",
    "download", "macro", "addin", "add_in", "toggle", "open", "import", "export", "browse", "recent", "new",
    // Open the macOS file panel, which the walk cannot see or close (SOLIDWORKS hung on exit, 22.12).
    "insertcomponent", "insert_component", "insertpart", "insert_part",
    "restart", "reset", "revert", "reload", "login", "logout", "signin", "sign_in", "3dexperience", "cloud", "share",
    "collab", "record", "run", "schedul", "pdm", "vault", "checkin", "checkout", "workgroup", "rx", "edrawings",
    "launch", "partner", "store", "market", "3dcontent", "rename", "replace", "purge", "uninstall", "install",
    // Show or hide parts of the main window; the choice is saved and outlives the run.
    "toolbar", "commandmanager", "cmdmgr", "taskpane", "statusbar", "fullscreen", "menu", "customiz", "workspace",
    "tabs", "ribbon", "layout", "dock", "flyout",
    // Need a drawing, or text being edited: in a part they wait for input that never comes
    // (Underline and CropView hung SOLIDWORKS on 19.12). There is no drawing context yet.
    "underline", "italic", "bold", "strikeout", "superscript", "subscript", "font", "cropview", "brokenview",
    "detailview", "sectionview", "auxiliaryview", "projectedview", "alternateposition", "balloon", "revisiontable",
    "holetable", "weldtable", "drawingview", "titleblock", "title_block", "drawsheet",
];

/// More names left out by the careful mode, on an installation the user works in: program settings
/// and their libraries, licence and subscription, and commands that make documents of their own.
pub const CAREFUL_DENY: &[&str] = &[
    "option", "setting", "units", "keyboard", "shortcut", "instant", "snap", "autorelation", "toolbox", "library", "spell",
    "template", "default", "language", "performance", "benchmark", "subscri", "serial", "transfer", "register", "make",
    // A design table opens Excel, where the user may have their own workbook.
    "designtable", "design_table", "excel",
    // Edit_Familytable: in an unsaved part the launcher's table service then keeps SOLIDWORKS from
    // closing (25.12, fixed in PR 43, not yet in a released build).
    "familytable",
];

/// Whole names (after swCommands_) of toolbars and CommandManager tabs. They are not commands:
/// run as one, they show or hide a toolbar or hold a flyout open, and on 19.12–20.12 ten of them in
/// a row (Features … Surfaces) did not return and cost a restart each. Matched exactly, not as parts.
pub const TOOLBAR_NAMES: &[&str] = &[
    "standard", "standardviews", "view", "features", "sketch", "sketching", "referencegeometry", "surfaces", "sheetmetal",
    "molds", "moldtools", "weldments", "curves", "tools", "selectionfilter", "selectionfilters", "simulation",
    "solidworksoffice", "solidworksaddins", "addins", "annotation", "annotations", "assembly", "drawing", "drawings",
    "dimensions", "dimensionsrelations", "dimensionrelations", "dimxpert", "blocks", "layouttools", "lineformat",
    "quicksnaps", "splinetools", "table", "tables", "align", "fastening", "fasteningfeatures", "explodesketch",
    "2dto3d", "screencapture", "rendertools", "layer", "layers", "mbd", "mbddimensions", "directediting", "format",
    "formatting", "headsupview", "photoview360", "sustainability", "evaluate", "markup", "mates", "structuresystem",
];

pub fn toolbar(name: &str) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    TOOLBAR_NAMES.contains(&short.as_str())
}

/// Name parts of commands that work on sketch entities. Outside an open sketch SOLIDWORKS can wait
/// for a selection that never comes (MirrorEntities hung the whole program on 19.12), so they run
/// only in the "sketch" context.
pub const SKETCH_ONLY: &[&str] = &[
    "entities", "sketch", "trim", "extend", "spline", "centerline", "construction", "relation", "constrain",
    "scanequal", "spaceevenly", "sk_", "skt",
];

/// Without a document only commands of the program itself make sense: options, libraries,
/// search. Everything else waits for a document or a selection (12 such hangs on 19.12).
pub const NONE_ONLY: &[&str] = &["option", "toolbox", "library", "search", "units", "spell", "keyboard", "shortcut", "appearance", "scene"];

/// Whether a command belongs in this context.
pub fn fits(name: &str, context: &str) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    if context == "none" {
        return NONE_ONLY.iter().any(|p| short.contains(p)) && !SKETCH_ONLY.iter().any(|p| short.contains(p));
    }
    context == "sketch" || !SKETCH_ONLY.iter().any(|p| short.contains(p))
}

/// Tools that wait for clicks in the graphics area: cancelled at once, given a few seconds,
/// never retried with selections (SmartFasteners and HorizontalDimension hung on 19.12).
pub const INTERACTIVE: &[&str] = &[
    "dimension", "dimen", "smartfastener", "measure", "line", "arc", "circle", "rectangle", "polygon", "slot",
    "ellipse", "parabola", "point", "spline", "fillet_sketch", "sketchfillet", "ordinate", "chain", "note", "balloon",
];

pub fn interactive(name: &str) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    INTERACTIVE.iter().any(|p| short.contains(p))
}

/// The two selections most likely to make this command open its window.
pub fn selections(name: &str) -> [&'static str; 2] {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    if ["fillet", "chamfer", "edge", "round"].iter().any(|p| short.contains(p)) {
        ["edge", "face"]
    } else if ["plane", "axis", "sketch", "mirror", "pattern"].iter().any(|p| short.contains(p)) {
        ["plane", "feature"]
    } else if ["feature", "suppress", "rollback", "edit", "properties", "appearance", "color"].iter().any(|p| short.contains(p)) {
        ["feature", "face"]
    } else {
        ["face", "edge"]
    }
}

/// Forbidden by name (the list above or --deny), whatever --only says; --allow lifts it.
pub fn forbidden(name: &str, options: &Options) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    if left_to_the_user(&short, options) {
        return true;
    }
    if options.allow.iter().any(|a| a.eq_ignore_ascii_case(name) || a.eq_ignore_ascii_case(&short)) {
        return false;
    }
    toolbar(name) || DENY.iter().any(|d| short.contains(d)) || options.deny.iter().any(|d| short.contains(&d.to_ascii_lowercase()))
}

/// The careful mode's own list, which nothing lifts.
fn left_to_the_user(short: &str, options: &Options) -> bool {
    options.careful && CAREFUL_DENY.iter().any(|d| short.contains(d))
}

pub struct Options {
    /// On an installation the user works in: CAREFUL_DENY, stop at the first hang or stuck
    /// dialog, and wait while a document that is not the walk's own is open.
    pub careful: bool,
    pub contexts: Vec<String>,
    pub limit: usize,
    pub only: Vec<String>,
    pub deny: Vec<String>,
    pub allow: Vec<String>,
    pub plan: bool,
    pub out_dir: String,
    pub views: bool,
    pub tlb: Option<String>,
    pub host: bool,
    /// Work in the document that is already open instead of a scratch part (for test benches
    /// that open their own copy). Nothing is saved, but commands change that document in memory.
    pub use_open_document: bool,
    /// (context, command) pairs an earlier part of the same run already did: skipped.
    pub skip: std::collections::BTreeSet<(String, String)>,
    /// Seconds to wait for SOLIDWORKS to register in COM (after the host restarted it).
    pub wait_com: u64,
    /// Capture and view numbers continue from here, so pictures of a continued run do not clash.
    pub seq_start: u32,
    /// Seconds a command may take before it counts as not returning (after its windows closed).
    pub command_seconds: u64,
    /// Reference mode on a Windows computer: the folder that gets events, window pictures and the zip.
    pub reference: Option<String>,
    /// In the part context, retry a command that opened nothing with a face, an edge, the
    /// extrusion or a plane selected.
    pub select: bool,
    /// Order of the walk from earlier runs ("context<TAB>command<TAB>rank", lower first): commands
    /// that opened windows before go first, quiet ones and known hangs last. Unlisted: rank 2.
    pub order: std::collections::BTreeMap<(String, String), u8>,
    /// How long to keep looking for a window after a command has already returned (ms). The host
    /// passes what earlier runs measured; a window that comes later still is caught and the wait grows.
    pub late_ms: u64,
    /// The tester: provoke every window a command opens and record what does not come back.
    pub stress: bool,
    /// Look behind every tab of the windows a command opens.
    pub deep: bool,
}

/// Registry values under HKCU\Software\SolidWorks: (subkey, name) to (type, bytes).
pub type Settings = std::collections::BTreeMap<(String, String), (u32, Vec<u8>)>;

/// What SOLIDWORKS writes down about its own sessions. Not settings: put back, "SW Event Log"
/// would tell the next start that the last one did not finish (seen on the Mac on 23.12).
fn session_record(path: &str) -> bool {
    let path = path.to_ascii_lowercase();
    path.contains("sw event log") || path.contains("addin performance")
}

/// The values that differ between two snapshots, session records left out.
pub fn changed(before: &Settings, after: &Settings) -> Vec<(String, String)> {
    let keys: std::collections::BTreeSet<&(String, String)> = before.keys().chain(after.keys()).collect();
    keys.into_iter().filter(|k| !session_record(&k.0) && before.get(*k) != after.get(*k)).cloned().collect()
}

/// Of the values the walk changed and put back, those that SOLIDWORKS wrote again on its way out.
/// Everything else it writes while quitting is its own and stays.
pub fn rewritten(walk: &[(String, String)], before: &Settings, now: &Settings) -> Vec<(String, String)> {
    walk.iter().filter(|k| before.get(*k) != now.get(*k)).cloned().collect()
}

/// The order file: "context<TAB>command<TAB>rank" per line.
pub fn parse_order(text: &str) -> std::collections::BTreeMap<(String, String), u8> {
    text.lines()
        .filter_map(|l| {
            let mut parts = l.trim_end_matches('\r').split('\t');
            let (c, n, r) = (parts.next()?, parts.next()?, parts.next()?.parse().ok()?);
            Some(((c.to_string(), n.to_string()), r))
        })
        .collect()
}

/// Rank of a command not in the order file: unknown, between known window openers (0, 1) and
/// quiet commands (3) or known hangs (4).
pub const UNKNOWN_RANK: u8 = 2;

/// The skip file: one "context<TAB>command" per line.
pub fn parse_skip(text: &str) -> std::collections::BTreeSet<(String, String)> {
    text.lines().filter_map(|l| l.trim_end_matches('\r').split_once('\t')).map(|(c, n)| (c.to_string(), n.to_string())).collect()
}

pub fn allowed(name: &str, options: &Options) -> bool {
    let short = name.trim_start_matches("swCommands_").to_ascii_lowercase();
    if left_to_the_user(&short, options) {
        return false;
    }
    if options.allow.iter().any(|a| a.eq_ignore_ascii_case(name) || a.eq_ignore_ascii_case(&short)) {
        return true;
    }
    // --only: a part of the name, or "=Name" for that name exactly.
    let wanted = |o: &String| match o.strip_prefix('=') {
        Some(exact) => short == exact.trim_start_matches("swCommands_").to_ascii_lowercase(),
        None => short.contains(&o.to_ascii_lowercase()),
    };
    if !options.only.is_empty() && !options.only.iter().any(wanted) {
        return false;
    }
    !toolbar(name) && !DENY.iter().any(|d| short.contains(d)) && !options.deny.iter().any(|d| short.contains(&d.to_ascii_lowercase()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn options() -> Options {
        Options { careful: false, contexts: vec![], limit: 0, only: vec![], deny: vec![], allow: vec![], plan: false, out_dir: String::new(), views: false, tlb: None, host: false, use_open_document: false, skip: Default::default(), wait_com: 0, seq_start: 0, command_seconds: 45, reference: None, select: true, order: Default::default(), late_ms: 1500, stress: false, deep: false }
    }

    #[test]
    fn the_policy_keeps_dangerous_commands_out() {
        let o = options();
        for name in ["swCommands_Underline", "swCommands_Italic", "swCommands_CropView", "swCommands_Exit", "swCommands_Save_As", "swCommands_Print", "swCommands_Toggle_Grid", "swCommands_Open", "swCommands_RunMacro", "swCommands_CommandManager", "swCommands_View_Toolbar_Standard", "swCommands_FullScreen"] {
            assert!(!allowed(name, &o), "{name}");
        }
        // Toolbars and CommandManager tabs (they hung one after another on 20.12), by whole name only.
        for name in ["swCommands_Features", "swCommands_SheetMetal", "swCommands_StandardViews", "swCommands_Surfaces", "swCommands_SolidworksOffice", "swCommands_Molds"] {
            assert!(!allowed(name, &o) && forbidden(name, &o), "{name}");
        }
        for name in ["swCommands_Options", "swCommands_Mass_Properties", "swCommands_Measure", "swCommands_Fillet", "swCommands_InsertSurfaceFillet", "swCommands_FeatureStatistics"] {
            assert!(allowed(name, &o), "{name}");
        }
        let mut o = options();
        o.only = vec!["mass".into()];
        assert!(allowed("swCommands_Mass_Properties", &o) && !allowed("swCommands_Measure", &o));
        o.only = vec!["=Fillet".into()];
        assert!(allowed("swCommands_Fillet", &o) && !allowed("swCommands_InsertSurfaceFillet", &o));
        o.allow = vec!["swCommands_Print".into()];
        assert!(allowed("swCommands_Print", &o));
    }

    #[test]
    fn the_careful_mode_leaves_settings_and_new_documents_alone() {
        let mut o = options();
        o.careful = true;
        o.allow = vec!["swCommands_Options".into()];
        for name in ["swCommands_Options", "swCommands_Instant3D", "swCommands_Units", "swCommands_MakeDrawingFromPart", "swCommands_QuickSnaps", "swCommands_ToolboxSettings", "swCommands_Print", "swCommands_Insert_Design_Table", "swCommands_EditDesignTable"] {
            assert!(!allowed(name, &o) && forbidden(name, &o), "{name}");
        }
        for name in ["swCommands_Fillet", "swCommands_Mass_Properties", "swCommands_Measure", "swCommands_InsertSurfaceFillet"] {
            assert!(allowed(name, &o), "{name}");
        }
    }

    #[test]
    fn what_solidworks_writes_on_exit_stays_and_what_the_walk_changed_goes_back() {
        let values = |list: &[(&str, &str, u8)]| -> Settings { list.iter().map(|(p, n, v)| ((p.to_string(), n.to_string()), (4, vec![*v]))).collect() };
        // Snapshots: while running before the walk, after the walk, after SOLIDWORKS quit.
        let before = values(&[("2025\\View", "Grid", 0), ("2025\\SW Event Log", "Finished Last Time", 0), ("2025\\General", "Sessions", 7)]);
        let after = values(&[("2025\\View", "Grid", 1), ("2025\\SW Event Log", "Finished Last Time", 0), ("2025\\General", "Sessions", 7)]);
        let walk = changed(&before, &after);
        assert_eq!(walk, [("2025\\View".to_string(), "Grid".to_string())]);
        let quit = values(&[("2025\\View", "Grid", 1), ("2025\\SW Event Log", "Finished Last Time", 1), ("2025\\General", "Sessions", 8)]);
        // Only the walk's own change is put back again; the exit's 0 → 1 and the counter stay.
        assert_eq!(rewritten(&walk, &before, &quit), walk);
        assert!(rewritten(&walk, &before, &before).is_empty());
        assert!(!changed(&before, &quit).iter().any(|k| k.0.ends_with("SW Event Log")));
    }

    #[test]
    fn sketch_tools_run_only_in_a_sketch() {
        for name in ["swCommands_MirrorEntities", "swCommands_Offset_Entities", "swCommands_ScanEqual", "swCommands_SpaceEvenlyDown", "swCommands_Trim"] {
            assert!(fits(name, "sketch") && !fits(name, "part") && !fits(name, "none"), "{name}");
        }
        assert!(fits("swCommands_Fillet", "part") && fits("swCommands_Options", "none"));
        for name in ["swCommands_Italic", "swCommands_Asm_Lin_Feat_Pattern", "swCommands_Dve_Uptosurface", "swCommands_Drw_Rebuild_All", "swCommands_Gusset"] {
            assert!(!fits(name, "none"), "{name}");
        }
        assert!(forbidden("swCommands_Save_As", &options()) && !forbidden("swCommands_Fillet", &options()));
        assert!(interactive("swCommands_HorizontalDimension") && interactive("swCommands_SmartFasteners") && !interactive("swCommands_Shell"));
        assert_eq!(selections("swCommands_Fillet"), ["edge", "face"]);
    }

    #[test]
    fn the_skip_file_reads_tabbed_lines() {
        let skip = parse_skip("part\tswCommands_Fillet\r\nnone\tswCommands_Options\nbroken line\n");
        assert_eq!(skip.len(), 2);
        assert!(skip.contains(&("part".to_string(), "swCommands_Fillet".to_string())));
        let order = parse_order("part\tswCommands_Fillet\t0\r\nnone\tswCommands_Options\t4\nbad\tline\n");
        assert_eq!(order.get(&("part".to_string(), "swCommands_Fillet".to_string())), Some(&0));
        assert_eq!(order.len(), 2);
    }
}
