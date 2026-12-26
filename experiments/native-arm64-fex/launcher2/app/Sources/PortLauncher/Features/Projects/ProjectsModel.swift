import AppKit
import Observation
import PortKit
import UniformTypeIdentifiers

/// Projects: the list, the open one with its files and versions, and everything the user does with them.
/// The core does the work off the main thread; this keeps what the views show.
@MainActor
@Observable
final class ProjectsModel {
    /// What the left column of the Files page shows.
    enum Section: String { case recent, projects }
    enum Tab { case files, history }
    enum Filter { case all, mine, releases }
    enum Sort { case modified, name }

    @ObservationIgnored weak var model: AppModel?

    var section: Section {
        didSet { UserDefaults.standard.set(section.rawValue, forKey: Self.sectionKey) }
    }
    private(set) var list: [Project] = []
    private(set) var loaded = false
    /// By project id; filled in the background.
    private(set) var statuses: [String: ProjectStatus] = [:]
    private(set) var historySizes: [String: UInt64] = [:]
    /// The newest comment of each project.
    private(set) var latest: [String: ProjectVersion] = [:]
    var query = ""
    var onlyChanged = false
    var sort: Sort = .modified
    var selectionID: String?

    /// The open project.
    private(set) var openID: String?
    var tab: Tab = .files
    var filter: Filter = .all
    private(set) var versions: [ProjectVersion] = []
    var fileID: String?
    /// nil: "Now".
    var versionID: String?
    /// Groups of automatic versions that are unfolded, by the first version in them.
    var unfolded: Set<String> = []
    var comment = ""
    /// Files of the versions the user looked at, by version id.
    private(set) var versionFiles: [String: [ProjectFile]] = [:]
    /// Versions that changed the selected file.
    private(set) var fileVersions: [ProjectVersion] = []
    /// Unpacked documents of old versions, by "version|path".
    private(set) var unpacked: [String: RecentEntry] = [:]
    /// What is being done, for the button that started it.
    private(set) var working: Work?

    enum Work: Equatable { case saving, restoring, exporting, creating }

    /// Example data for pictures of the screens: nothing is asked of the core.
    @ObservationIgnored private var isExample = false
    @ObservationIgnored private var refreshing = false
    @ObservationIgnored private var refreshAgain = false
    private static let sectionKey = "files.section"

    init() {
        section = UserDefaults.standard.string(forKey: Self.sectionKey).flatMap(Section.init) ?? .recent
    }

    private var author: String { NSFullUserName() }

    /// Runs a method of the core off the main thread.
    private func core<T: Sendable>(_ work: @escaping @Sendable () throws -> T) async throws -> T {
        try await Task.detached(priority: .userInitiated) { try work() }.value
    }

    // MARK: List

    var visible: [Project] {
        let words = FilesModel.normalize(query).split(whereSeparator: \.isWhitespace).map(String.init)
        let found = list.filter { p in
            if onlyChanged && (statuses[p.id]?.changed ?? 0) == 0 { return false }
            let line = FilesModel.normalize("\(p.name) \(p.path)")
            return words.allSatisfy { line.contains($0) }
        }
        return found.sorted {
            sort == .name ? $0.name.localizedStandardCompare($1.name) == .orderedAscending : lastChange($0) > lastChange($1)
        }
    }

    /// The newest change of a file, or the newest version when the folder is away.
    func lastChange(_ project: Project) -> Double {
        let files = statuses[project.id]?.files.compactMap(\.modified).max()
        return files ?? project.lastVersion ?? 0
    }

    var selection: Project? {
        let v = visible
        return v.first { $0.id == selectionID } ?? v.first
    }

    var current: Project? { openID.flatMap { id in list.first { $0.id == id } } }
    var status: ProjectStatus? { openID.flatMap { statuses[$0] } }

    func move(by step: Int) {
        let v = visible
        guard !v.isEmpty else { return }
        let index = v.firstIndex { $0.id == selection?.id } ?? 0
        selectionID = v[min(max(index + step, 0), v.count - 1)].id
    }

    /// Reads the list and then, one after another, the state of every folder.
    func reload() async {
        guard !isExample else { return }
        if refreshing { refreshAgain = true; return }
        refreshing = true
        defer { refreshing = false }
        repeat {
            refreshAgain = false
            guard let fresh = try? await core({ try CoreAPI.projects() }) else { loaded = true; return }
            list = fresh
            loaded = true
            if let openID, !fresh.contains(where: { $0.id == openID }) { close() }
            // The open project first: the user is looking at it.
            for p in fresh.filter({ $0.id == openID }) + fresh.filter({ $0.id != openID }) {
                await refreshStatus(p)
                let id = p.id
                if let size = try? await core({ try CoreAPI.historySize(id) }) { historySizes[id] = size }
                if p.id != openID, let newest = try? await core({ try CoreAPI.versions(id) }) {
                    latest[id] = newest.first { !$0.isPlainAuto }
                }
            }
        } while refreshAgain
    }

    private func refreshStatus(_ project: Project) async {
        guard !isExample else { return }
        let id = project.id
        guard project.available else { statuses[id] = nil; return }
        if let fresh = try? await core({ try CoreAPI.projectStatus(id) }), statuses[id] != fresh { statuses[id] = fresh }
    }

    // MARK: The open project

    func open(_ project: Project, tab: Tab = .files, file: String? = nil) {
        selectionID = project.id
        guard project.available else { return }
        openID = project.id
        self.tab = tab
        fileID = file
        versionID = nil
        versions = isExample ? versions : []
        versionFiles = [:]
        unpacked = [:]
        unfolded = []
        comment = ""
        section = .projects
        model?.go(.files)
        Task { await refreshOpen() }
    }

    func close() {
        openID = nil
        versions = []
        versionFiles = [:]
        unpacked = [:]
        fileVersions = []
    }

    /// Reads the open project again: after an action, and when the launcher comes to the front.
    func refreshOpen() async {
        guard let project = current, !isExample else { return }
        let id = project.id
        await refreshStatus(project)
        do {
            let fresh = try await core { try CoreAPI.versions(id) }
            guard openID == id else { return }
            versions = fresh
            latest[id] = fresh.first { !$0.isPlainAuto }
        } catch { report(error) }
    }

    /// The files in the order of the page: the main document, what changed, the rest.
    var files: [ProjectFile] {
        guard let status else { return [] }
        func rank(_ f: ProjectFile) -> Int { f.path == status.main ? 0 : (f.state != .same ? 1 : 2) }
        return status.files.filter { $0.kind != nil }.sorted {
            (rank($0), $0.path.lowercased()) < (rank($1), $1.path.lowercased())
        }
    }

    /// Files of other programs: versions keep them, the page only counts them.
    var otherFiles: [ProjectFile] { status?.files.filter { $0.kind == nil } ?? [] }

    var selectedFile: ProjectFile? { files.first { $0.path == fileID } ?? files.first }

    var selectedVersion: ProjectVersion? { versions.first { $0.id == versionID } }

    /// The newest version with a number.
    var newestNumber: Int? { versions.first { $0.number != nil }?.number }

    func moveFile(by step: Int) {
        let v = files
        guard !v.isEmpty else { return }
        let index = v.firstIndex { $0.id == selectedFile?.id } ?? 0
        fileID = v[min(max(index + step, 0), v.count - 1)].id
    }

    /// The document as the previews take it.
    func entry(_ file: ProjectFile, in project: Project) -> RecentEntry {
        Self.entry(path: project.path + "/" + file.path, file: file, exists: file.state != .deleted, revision: "\(file.size)-\(file.modified ?? 0)")
    }

    private static func entry(path: String, file: ProjectFile, exists: Bool, revision: String) -> RecentEntry {
        RecentEntry(path: path, name: file.name, ext: file.ext.lowercased(), product: "solidworks", kind: file.kind ?? "part",
                    parent: (path as NSString).deletingLastPathComponent, opened: file.modified ?? 0, exists: exists,
                    size: file.size, modified: file.modified, revision: revision)
    }

    /// The document that stands for a project in the list.
    func mainEntry(of project: Project) -> RecentEntry? {
        guard let status = statuses[project.id], let main = status.main,
              let file = status.files.first(where: { $0.path == main }) else { return nil }
        return entry(file, in: project)
    }

    func loadFileVersions() async {
        guard let id = openID, let path = selectedFile?.path, !isExample else { return }
        let found = (try? await core { try CoreAPI.versions(id, path: path) }) ?? []
        if selectedFile?.path == path { fileVersions = found.filter { $0.number != nil } }
    }

    // MARK: Versions

    func loadFiles(of version: ProjectVersion) async {
        guard let id = openID, versionFiles[version.id] == nil, !isExample else { return }
        do {
            let files = try await core { try CoreAPI.versionFiles(id, version: version.id) }
            if openID == id { versionFiles[version.id] = files }
        } catch { report(error) }
    }

    /// The document that stands for a version: the project's, when that version had it, else its largest assembly
    /// or part.
    func mainFile(of version: ProjectVersion) -> ProjectFile? {
        let files = versionFiles[version.id]?.filter { $0.state != .deleted } ?? []
        if let main = status?.main, let file = files.first(where: { $0.path == main }) { return file }
        return ["assembly", "part", "drawing"].lazy.compactMap { kind in
            files.filter { $0.kind == kind }.max { $0.size < $1.size }
        }.first
    }

    /// Unpacks one document of an old version for the preview.
    func unpack(_ file: ProjectFile, of version: ProjectVersion) async {
        let key = version.id + "|" + file.path
        guard let id = openID, unpacked[key] == nil, !isExample else { return }
        // Going through the list with the arrow keys must not unpack every version on the way.
        try? await Task.sleep(for: .milliseconds(200))
        guard !Task.isCancelled else { return }
        let path = file.path
        guard let copy = try? await core({ try CoreAPI.versionFile(path, version: version.id, of: id) }), openID == id else { return }
        // The core keeps the ten newest copies only.
        if unpacked.count >= 8 { unpacked = [:] }
        unpacked[key] = Self.entry(path: copy, file: file, exists: true, revision: "version")
    }

    func change(_ change: VersionChange, of version: ProjectVersion) {
        guard let id = openID, !isExample else { return }
        let author = author
        Task {
            do {
                let fresh = try await core { try CoreAPI.change(change, of: version.id, in: id, author: author) }
                if let i = versions.firstIndex(where: { $0.id == fresh.id }) { versions[i] = fresh }
            } catch { report(error) }
        }
    }

    // MARK: Saving

    var canSave: Bool { openID != nil && working == nil && (status?.changed ?? 0) > 0 }

    func save() {
        guard let project = current, canSave, !isExample else { return }
        let (id, text, author) = (project.id, comment, author)
        working = .saving
        Task {
            defer { working = nil }
            do {
                let version = try await core { try CoreAPI.saveVersion(id, comment: text, author: author) }
                if comment == text { comment = "" }
                if let number = version.number { notice("projects.saved", ["number": number]) }
                await refreshOpen()
                pack(id)
            } catch { report(error) }
        }
    }

    /// Packs the history in the background when enough has gathered.
    private func pack(_ id: String) {
        Task.detached(priority: .background) { try? CoreAPI.compactHistory(id) }
    }

    // MARK: Going back

    /// Opens the restore dialog, or says which files have to be closed first.
    func askRestore(_ version: ProjectVersion, paths: [String]? = nil) {
        guard let project = current else { return }
        let request = RestoreRequest(project: project, version: version, paths: paths)
        Task {
            await refreshStatus(project)
            model?.modal = (status?.open.isEmpty ?? true) ? .restoreVersion(request) : .closeFiles(request)
        }
    }

    /// What undoing a restore goes back to: the version right before it.
    func beforeRestore(_ version: ProjectVersion) -> ProjectVersion? {
        guard version.kind == .restored, version.id == versions.first(where: { $0.number != nil })?.id,
              let i = versions.firstIndex(where: { $0.id == version.id }) else { return nil }
        return versions[(i + 1)...].first { $0.number != nil }
    }

    func restore(_ request: RestoreRequest, paths: [String]?) {
        guard working == nil, !isExample else { return }
        let (id, version, author) = (request.project.id, request.version.id, author)
        working = .restoring
        Task {
            defer { working = nil }
            do {
                let fresh = try await core { try CoreAPI.restoreVersion(version, of: id, paths: paths, author: author) }
                model?.modal = nil
                await refreshOpen()
                tab = .history
                versionID = fresh.id
                notice("projects.restored", [:])
                pack(id)
            } catch let failure as CoreFailure where failure.code == "files_open" {
                if let project = current { await refreshStatus(project) }
                model?.modal = .closeFiles(request)
            } catch {
                model?.modal = nil
                report(error)
                await refreshOpen()
            }
        }
    }

    /// Finishes or undoes a restore that a crash cut off.
    func settle(_ interrupted: InterruptedRestore, finish: Bool) {
        guard let project = current else { return }
        let id = finish ? interrupted.version : interrupted.before
        guard let version = versions.first(where: { $0.id == id }) else { return }
        restore(RestoreRequest(project: project, version: version, paths: nil), paths: finish ? interrupted.paths : nil)
    }

    /// Asks again which files are open; true when none is.
    func filesClosed(_ project: Project) async -> Bool {
        await refreshStatus(project)
        return statuses[project.id]?.open.isEmpty ?? true
    }

    // MARK: Copies

    /// Writes the version into a new folder in Documents and opens its main document.
    func openCopy(_ version: ProjectVersion) {
        guard let project = current, let t = model?.t, working == nil, !isExample else { return }
        let parent = URL.documentsDirectory.appendingPathComponent(t("projects.copies_folder"), isDirectory: true)
        let base = Self.fileName("\(project.name) — \(title(ofNumber: version))")
        let main = mainFile(of: version)?.path
        export(version, of: project) {
            try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
            var folder = parent.appendingPathComponent(base, isDirectory: true)
            var n = 2
            while FileManager.default.fileExists(atPath: folder.path) {
                folder = parent.appendingPathComponent("\(base) \(n)", isDirectory: true)
                n += 1
            }
            return folder
        } then: { folder in
            self.notice("projects.copy_opened", [:])
            if let main { self.model?.open(urls: [folder.appendingPathComponent(main)]) } else { NSWorkspace.shared.open(folder) }
        }
    }

    /// A project of its own that starts from this version.
    func newProject(from version: ProjectVersion) {
        guard let project = current, let t = model?.t, !isExample,
              let folder = askFolder(name: project.name + " 2", message: t("projects.from_version_message")) else { return }
        let author = author
        let comment = t("projects.from_version_comment", ["project": project.name, "version": title(ofNumber: version)])
        export(version, of: project) { folder } then: { folder in
            Task {
                do {
                    let name = folder.lastPathComponent
                    let new = try await self.core { try CoreAPI.createProject(path: folder.path, name: name, comment: comment, author: author) }
                    await self.reload()
                    self.open(new)
                } catch { self.report(error) }
            }
        }
    }

    func saveZip(_ version: ProjectVersion) {
        guard let project = current, !isExample else { return }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.zip]
        panel.nameFieldStringValue = Self.fileName("\(project.name) — \(title(ofNumber: version))") + ".zip"
        guard panel.runModal() == .OK, let target = panel.url else { return }
        let scratch = FileManager.default.temporaryDirectory.appendingPathComponent("projects-\(UUID().uuidString)", isDirectory: true)
        let name = target.deletingPathExtension().lastPathComponent
        export(version, of: project) {
            try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
            return scratch.appendingPathComponent(name, isDirectory: true)
        } then: { folder in
            Task {
                defer { try? FileManager.default.removeItem(at: scratch) }
                do {
                    // Made beside its folder first: a failure must not cost the file the user chose to replace.
                    let archive = scratch.appendingPathComponent("version.zip")
                    _ = try await SystemServices.run("/usr/bin/ditto", ["-c", "-k", "--norsrc", "--keepParent", folder.path, archive.path])
                    if FileManager.default.fileExists(atPath: target.path) {
                        _ = try FileManager.default.replaceItemAt(target, withItemAt: archive)
                    } else {
                        try FileManager.default.moveItem(at: archive, to: target)
                    }
                    SystemServices.reveal([target.path])
                } catch { self.report(error) }
            }
        }
    }

    private func export(_ version: ProjectVersion, of project: Project, to folder: @escaping @Sendable () throws -> URL,
                        then done: @escaping @MainActor (URL) -> Void) {
        let (id, versionID) = (project.id, version.id)
        working = .exporting
        Task {
            defer { working = nil }
            do {
                let url = try await core {
                    let url = try folder()
                    try CoreAPI.exportVersion(versionID, of: id, to: url.path)
                    return url
                }
                done(url)
            } catch { report(error) }
        }
    }

    private static func fileName(_ text: String) -> String {
        text.replacingOccurrences(of: "/", with: "-").replacingOccurrences(of: ":", with: "-")
    }

    /// Asks for a place and a name of a new folder.
    private func askFolder(name: String, message: String) -> URL? {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = Self.fileName(name)
        panel.message = message
        panel.canCreateDirectories = true
        if let current { panel.directoryURL = current.url.deletingLastPathComponent() }
        guard panel.runModal() == .OK else { return nil }
        return panel.url
    }

    // MARK: Creating, settings

    /// Returns nil when the project is there, else the problem.
    func create(path: String, name: String) async -> String? {
        guard let t = model?.t, working == nil else { return nil }
        working = .creating
        defer { working = nil }
        let (author, comment) = (author, t("projects.first_comment"))
        do {
            let project = try await core { try CoreAPI.createProject(path: path, name: name, comment: comment, author: author) }
            await reload()
            model?.modal = nil
            open(project)
            pack(project.id)
            return nil
        } catch { return text(for: error) }
    }

    func inspect(_ path: String) async throws -> ProjectInspection { try await core { try CoreAPI.inspectProjectFolder(path) } }

    func partsOutside(_ path: String) async -> [String] { (try? await core { try CoreAPI.partsOutside(path) }) ?? [] }

    func update(_ project: Project, automatic: Bool? = nil, keepDays: Int? = nil, main: String? = nil, path: String? = nil) {
        guard !isExample else { return }
        let id = project.id
        Task {
            do {
                let fresh = try await core { try CoreAPI.updateProject(id, automatic: automatic, keepDays: keepDays, main: main, path: path) }
                if let i = list.firstIndex(where: { $0.id == id }) { list[i] = fresh }
                await refreshStatus(fresh)
            } catch { report(error) }
        }
    }

    /// The folder was moved: the user shows where it is now.
    func locate(_ project: Project) {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.message = model?.t("projects.locate_message", ["name": project.name]) ?? ""
        guard panel.runModal() == .OK, let url = panel.url else { return }
        update(project, path: url.path)
    }

    /// The folder is gone: writes the newest version into a new one.
    func recreate(_ project: Project) {
        guard let t = model?.t, !isExample,
              let folder = askFolder(name: (project.path as NSString).lastPathComponent, message: t("projects.recreate_message")) else { return }
        let id = project.id
        working = .exporting
        Task {
            defer { working = nil }
            do {
                let fresh = try await core {
                    guard let newest = try CoreAPI.versions(id).first else { throw CoreFailure(code: "version_missing", message: "") }
                    try CoreAPI.exportVersion(newest.id, of: id, to: folder.path)
                    return try CoreAPI.updateProject(id, path: folder.path)
                }
                await reload()
                open(fresh)
            } catch { report(error) }
        }
    }

    func remove(_ project: Project, forget: Bool) {
        guard !isExample else { return }
        let id = project.id
        Task {
            do {
                try await core { try CoreAPI.removeProject(id, forget: forget) }
                if openID == id { close() }
                model?.modal = nil
                await reload()
            } catch { report(error) }
        }
    }

    /// Returns the bytes it freed.
    func freeSpace(_ project: Project) async -> UInt64? {
        let id = project.id
        do {
            let result = try await core { try CoreAPI.freeHistorySpace(id) }
            historySizes[id] = try? await core { try CoreAPI.historySize(id) }
            if openID == id { await refreshOpen() }
            return result.before > result.after ? result.before - result.after : 0
        } catch {
            report(error)
            return nil
        }
    }

    // MARK: Automatic versions

    /// Saves versions by itself: when SOLIDWORKS quits, and every half hour while files change.
    func startAutosaving() {
        guard let model, !model.env.isPreview, model.env.snapshotFolder == nil else { return }
        Task { [weak self] in
            var wasRunning = false
            var last = Date.now
            var due = false
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(60))
                guard let self else { return }
                let projects = self.list.filter { $0.automatic && $0.available }
                if projects.isEmpty { continue }
                let running = (try? await self.core { CoreAPI.projectsSolidworksRunning() }) ?? false
                if (wasRunning && !running) || Date.now.timeIntervalSince(last) > 1800 { due = true }
                wasRunning = running
                guard due, self.working == nil else { continue }
                // A file that is still being written: all of them again in a minute.
                due = await self.autosave(projects)
                if !due { last = .now }
            }
        }
    }

    /// Returns whether some project has to be asked again.
    private func autosave(_ projects: [Project]) async -> Bool {
        var busy = false
        let author = author
        for p in projects {
            let id = p.id
            do {
                guard try await core({ try CoreAPI.autosaveProject(id, author: author) }) else { continue }
                if openID == id { await refreshOpen() }
                pack(id)
            } catch let failure as CoreFailure where failure.code == "file_busy" {
                busy = true
            } catch {}
        }
        return busy
    }

    // MARK: Texts

    private func notice(_ key: String, _ args: [String: Any]) {
        guard let model else { return }
        model.show(notice: args.isEmpty ? model.t(key) : model.t(key, args))
    }

    /// Core errors of projects may name a file or a project.
    func text(for error: Error) -> String {
        guard let t = model?.t else { return "" }
        guard let failure = error as? CoreFailure else { return t("error.generic") }
        return t.optional("error.\(failure.code)", ["name": (failure.message as NSString).lastPathComponent]) ?? t("error.generic")
    }

    private func report(_ error: Error) { model?.show(notice: text(for: error)) }

    /// "Version 9", "Auto, 14:30".
    func title(ofNumber version: ProjectVersion) -> String {
        guard let t = model?.t else { return "" }
        if let number = version.number { return t("projects.version", ["number": number]) }
        return t("projects.auto_at", ["time": version.date.formatted(.dateTime.hour().minute().locale(t.locale))])
    }

    /// The comment, or what the version changed.
    func title(of version: ProjectVersion) -> String {
        guard let t = model?.t else { return "" }
        if !version.comment.isEmpty { return version.comment }
        let from = version.fromNumber.map { t("projects.version", ["number": $0]) } ?? version.fromTime.map {
            t("projects.auto_at", ["time": Formats(t: t).longDate(Date(timeIntervalSince1970: $0))])
        }
        switch version.kind {
        case .restored: return t("projects.restored_to", ["version": from ?? ""])
        case .beforeRestore: return t("projects.before_restore", ["version": from ?? ""])
        case .auto: return title(ofNumber: version)
        case .saved: break
        }
        let names = version.names.prefix(2).map { (($0 as NSString).lastPathComponent as NSString).deletingPathExtension }
        let rest = version.changed - names.count
        if names.isEmpty { return title(ofNumber: version) }
        let shown = names.joined(separator: ", ")
        return rest > 0 ? t("projects.names_and_more", ["names": shown, "count": rest]) : shown
    }

    // MARK: Example

    /// Fills the screens for `--snapshot`: names and numbers are made up.
    func showExample() {
        guard let t = model?.t else { return }
        isExample = true
        loaded = true
        section = .projects
        let now = Date.now.timeIntervalSince1970
        let day = 86_400.0
        let assembly = "Actuator.SLDASM"
        list = [
            Project(id: "a", name: "Actuator", path: "/Users/me/Documents/Projects/Actuator", versions: 12, lastVersion: now - day),
            Project(id: "b", name: "Gearbox", path: "/Users/me/Documents/Projects/Gearbox", versions: 31, lastVersion: now - 2 * day),
            Project(id: "c", name: "Test bench", path: "/Volumes/Archive/Test bench", available: false, versions: 4, lastVersion: now - 20 * day),
        ]
        statuses["a"] = ProjectStatus(files: [
            ProjectFile(path: assembly, kind: "assembly", size: 21_300_000, modified: now - day),
            ProjectFile(path: "Body.SLDPRT", kind: "part", size: 6_100_000, modified: now - 600, state: .modified, open: true),
            ProjectFile(path: "Shaft.SLDPRT", kind: "part", size: 1_400_000, modified: now - 2400, state: .modified),
            ProjectFile(path: "Fasteners/Plug.SLDPRT", kind: "part", size: 320_000, modified: now - 3600, state: .added),
            ProjectFile(path: "Bracket.SLDDRW", kind: "drawing", size: 900_000, modified: now - 5 * day),
            ProjectFile(path: "Notes.txt", kind: nil, size: 900, modified: now - 5 * day),
        ], changed: 3, open: ["Body.SLDPRT"], nextNumber: 13, main: assembly)
        statuses["b"] = ProjectStatus(files: [ProjectFile(path: "Gearbox.SLDPRT", kind: "part", size: 1, modified: now - 2 * day)],
                                      changed: 0, nextNumber: 32, main: "Gearbox.SLDPRT")
        historySizes = ["a": 48_000_000, "b": 120_000_000]
        let note = VersionNote(id: "n", time: now - day, author: "", text: t("projects.note_placeholder"))
        versions = [
            ProjectVersion(id: "a1", number: nil, kind: .auto, time: now - 3000, comment: "", modified: 1),
            ProjectVersion(id: "v12", number: 12, time: now - day, comment: "M6 → M8", modified: 3),
            ProjectVersion(id: "a2", number: nil, kind: .auto, time: now - day - 9000, comment: "", modified: 1),
            ProjectVersion(id: "a3", number: nil, kind: .auto, time: now - day - 12000, comment: "", modified: 2),
            ProjectVersion(id: "v11", number: 11, kind: .restored, time: now - 3 * day, comment: "", notes: [note], fromNumber: 9, modified: 2),
            ProjectVersion(id: "v10", number: 10, time: now - 4 * day, comment: "10 mm", release: "", modified: 1),
            ProjectVersion(id: "v9", number: 9, time: now - 4 * day - 5000, comment: "", names: ["Body.SLDPRT", "Shaft.SLDPRT", "x"], modified: 3),
        ]
        latest = ["a": versions[1]]
        fileVersions = [versions[1], versions[4], versions[6]]
        for v in versions {
            versionFiles[v.id] = statuses["a"]!.files.prefix(4).enumerated().map { i, f in
                ProjectFile(path: f.path, kind: f.kind, size: f.size, modified: nil, state: i == 0 ? .same : .modified)
            }
        }
    }
}

/// What the restore dialogs are about.
struct RestoreRequest: Sendable, Hashable {
    let project: Project
    let version: ProjectVersion
    /// Files chosen before the dialog opened.
    let paths: [String]?
}
