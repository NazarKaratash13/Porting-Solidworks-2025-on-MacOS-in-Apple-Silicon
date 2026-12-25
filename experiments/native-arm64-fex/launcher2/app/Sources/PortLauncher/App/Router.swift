import PortKit

/// The pages of the main window (top bar tabs + gear + log).
enum Page: String, CaseIterable, Sendable {
    case files, programs, integrations, settings, log, shortcuts

    /// The tabs in the middle of the top bar.
    static let tabs: [Page] = [.files, .programs, .integrations]

    var titleKey: String { "page.\(rawValue)" }

    var systemImage: String {
        switch self {
        case .files: "folder"
        case .programs: "square.stack.3d.up"
        case .integrations: "puzzlepiece.extension"
        case .settings: "gearshape"
        case .log: "doc.text"
        case .shortcuts: "keyboard"
        }
    }
}

/// Dialogs over the main window. One at a time; Escape closes.
enum Modal: Identifiable, Sendable {
    case update(Release)
    case whatsNew
    case rollback(String)
    case activity(product: String)
    case report
    case prepare(Program)
    case launchWithoutFile
    case betaInfo(product: String)
    case welcome(MigrationPlan)
    case unavailable(feature: String)
    case removeRecent(RecentEntry)
    /// `offer`: the documents SOLIDWORKS left unsaved; else every copy.
    case recovery(offer: Bool)
    case moveFiles
    case restoreFolder(KeptFolder)
    case discardFolder(KeptFolder)

    var id: String {
        switch self {
        case .update(let r): "update-\(r.version)"
        case .whatsNew: "whats-new"
        case .rollback(let v): "rollback-\(v)"
        case .activity(let p): "activity-\(p)"
        case .report: "report"
        case .prepare(let p): "prepare-\(p.id)"
        case .launchWithoutFile: "launch-without-file"
        case .betaInfo(let p): "beta-\(p)"
        case .welcome: "welcome"
        case .unavailable(let f): "unavailable-\(f)"
        case .removeRecent(let e): "remove-\(e.path)"
        case .recovery: "recovery"
        case .moveFiles: "move-files"
        case .restoreFolder(let k): "restore-\(k.old)"
        case .discardFolder(let k): "discard-\(k.old)"
        }
    }
}
