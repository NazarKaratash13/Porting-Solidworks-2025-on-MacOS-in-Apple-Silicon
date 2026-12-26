import AppKit
import Observation
import PortKit
import SwiftUI
import UniformTypeIdentifiers

/// The state of the launcher and the actions on it. Feature models (files, launches, updates) hang off it;
/// views get it from the environment. Everything here runs on the main actor; slow work goes to the core
/// on background tasks.
@MainActor
@Observable
final class AppModel {
    let env: AppEnvironment
    let engine: any PortEngine
    /// Present in preview builds: the developer menu switches its scenario.
    let simulated: SimulatedEngine?
    let t: Localizer
    let thumbnails = ThumbnailStore()
    #if PORT_BACKEND
    let documents = DocumentStore()
    #endif
    let files: FilesModel
    let launches: LaunchController
    let updates: UpdateController
    let recovery = RecoveryController()
    let incidents = IncidentController()
    let installer = InstallerModel()
    let mover = MoveController()
    let projects = ProjectsModel()

    var products: [Product] = []
    var settings: PortSettings
    var programList = ProgramList()
    var page: Page = .files
    var modal: Modal?
    var largePreview = false
    var versionMenuOpen = false
    /// A short message at the bottom of the window ("Copied", "Not available in the preview").
    var notice: String?
    /// Sizes of port folders, computed in the background.
    var folderSizes: [String: UInt64] = [:]
    var installerKit: URL?
    var installerTrial = false
    /// Counts requests to open the installer; the window's content starts afresh with each (AppModel.openInstaller).
    var installerRun = 0
    var installerProduct = "solidworks"
    /// The program whose settings the Settings page shows (nil: the default of the focused product).
    var settingsProgramID: String?
    /// Preview builds: shows the first-run state of the Files page without hiding real data.
    var demoFirstRun = false
    var isReady = false

    @ObservationIgnored private var noticeTask: Task<Void, Never>?

    init(env: AppEnvironment) {
        self.env = env
        try? CoreAPI.configure(env.roots)
        let settings = (try? CoreAPI.loadSettings()) ?? Self.emptySettings
        self.settings = settings
        t = Localizer(choice: settings.launcher.language)
        if env.isPreview || env.arguments.contains("--simulate") {
            let sim = SimulatedEngine()
            simulated = sim
            engine = sim
        } else {
            simulated = nil
            #if PORT_BACKEND
            engine = NativeEngine()
            #else
            if let app = env.legacyApp {
                engine = LegacyAppEngine(app: app)
            } else {
                engine = SimulatedEngine()
            }
            #endif
        }
        files = FilesModel()
        launches = LaunchController()
        updates = UpdateController()
        page = Page(rawValue: settings.launcher.page) ?? .files
        files.restore(view: settings.launcher.fileView, sort: settings.launcher.fileSort)
        launches.model = self
        updates.model = self
        incidents.model = self
        installer.model = self
        recovery.model = self
        mover.model = self
        projects.model = self
    }

    static var emptySettings: PortSettings {
        // The core gives defaults even without a file; this is only for a core that failed to start.
        try! JSONDecoder().decode(PortSettings.self, from: Data(#"{"launcher":{"language":"auto","appearance":"auto","check_updates":true,"channel":"stable","finder_integration":true,"reports":"ask","feeds":[],"page":"files","focus_product":"solidworks","file_view":"list","file_sort":"modified"},"programs":{},"default_programs":{},"integrations":{}}"#.utf8))
    }

    // MARK: Start

    @ObservationIgnored private var bootstrapStarted = false
    @ObservationIgnored private var finderInbox = FinderOpenInbox()

    func bootstrap() async {
        guard !bootstrapStarted else { return }
        bootstrapStarted = true
        products = (try? CoreAPI.catalog().products) ?? []
        applyAppearance()
        await migrateIfNeeded()
        reloadPrograms()
        #if PORT_BACKEND
        if let native = engine as? NativeEngine {
            native.backend.setLanguage(t.language)
            await native.backend.restore()
            reloadPrograms()  // an interrupted move may have been finished
        }
        #endif
        // Before a document can start SOLIDWORKS: its start may delete the files a crash left behind.
        await recovery.start()
        // An Apple event can precede the first SwiftUI task. Do not interpret it before we know
        // the catalog/default program and have restored any live supervisor. The potentially
        // expensive registry/recent-file scan is *not* on the critical path to dispatch.
        for batch in finderInbox.becomeReady() { dispatchOpen(batch) }
        isReady = true
        await mover.refresh()
        await reloadRecents()
        updates.start()
        await projects.reload()
        projects.startAutosaving()
        incidents.check()
        if env.arguments.contains("--launch"), let program = defaultProgram(of: "solidworks") {
            launchWithoutFile(program)
        }
    }

    /// First start after 0.7.x: import its settings once and say what came over.
    private func migrateIfNeeded() async {
        guard settings.launcher.migratedFrom == nil else { return }
        let defaults = SystemServices.legacyDefaults()
        guard env.legacyFolder != nil || !defaults.isEmpty else {
            update(["launcher": ["migrated_from": "none"]])
            return
        }
        let legacyVersion = env.legacyApp.flatMap { Bundle(url: $0)?.infoDictionary?["CFBundleShortVersionString"] as? String } ?? "0.7"
        guard let plan = try? CoreAPI.applyMigration(defaults: defaults, from: legacyVersion) else { return }
        settings = plan.settings
        t.set(settings.launcher.language)
        page = Page(rawValue: settings.launcher.page) ?? .files
        if plan.found && env.snapshotFolder == nil { modal = .welcome(plan) }
    }

    func reloadPrograms() {
        if let list = try? CoreAPI.programs() { programList = list }
    }

    @ObservationIgnored private var recentScanRunning = false
    @ObservationIgnored private var recentScanDirty = false

    func reloadRecents() async {
        // Scans can overlap across awaits when Finder sends several Apple events. Collapse them
        // to one in flight + a fresh snapshot; never replace the view with an older result.
        if recentScanRunning { recentScanDirty = true; return }
        recentScanRunning = true
        defer { recentScanRunning = false }
        repeat {
            recentScanDirty = false
            let entries = await Task.detached(priority: .userInitiated) { (try? CoreAPI.recents()) ?? [] }.value
            if !recentScanDirty { files.set(entries) }
        } while recentScanDirty
    }

    // MARK: PortSettings

    /// Saves a change (JSON merge patch) through the core and keeps the result.
    func update(_ patch: [String: Any]) {
        do {
            settings = try CoreAPI.updateSettings(patch)
            #if PORT_BACKEND
            if patch["integrations"] != nil, let native = engine as? NativeEngine {
                native.backend.setExcel(
                    openTables: settings.integration("excel", "open_tables", default: true),
                    updateWorkbook: settings.integration("excel", "update_workbook", default: true)
                )
            }
            #endif
        } catch {
            show(notice: t.error(error))
        }
    }

    func setLanguage(_ choice: String) {
        update(["launcher": ["language": choice]])
        t.set(choice)
        #if PORT_BACKEND
        (engine as? NativeEngine)?.backend.setLanguage(t.language)
        #endif
        // The system menus (Edit, Window…) follow AppleLanguages at the next start.
        if choice == "auto" {
            UserDefaults.standard.removeObject(forKey: "AppleLanguages")
        } else {
            UserDefaults.standard.set([choice], forKey: "AppleLanguages")
        }
    }

    func setAppearance(_ value: String) {
        update(["launcher": ["appearance": value]])
        applyAppearance()
    }

    /// The sun/moon button: switches to the opposite of what is on screen.
    func toggleAppearance() {
        let dark = NSApp.effectiveAppearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        setAppearance(dark ? "light" : "dark")
    }

    func applyAppearance() {
        switch settings.launcher.appearance {
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        default: NSApp.appearance = nil
        }
    }

    func go(_ page: Page, program: Program) {
        settingsProgramID = program.id
        go(page)
    }

    func go(_ page: Page) {
        largePreview = false
        versionMenuOpen = false
        self.page = page
        if Page.tabs.contains(page) || page == .settings {
            update(["launcher": ["page": page.rawValue]])
        }
    }

    // MARK: Products and programs

    func product(_ id: String) -> Product? { products.first { $0.id == id } }

    var focusProduct: Product? {
        product(settings.launcher.focusProduct) ?? products.first
    }

    func programs(of product: String) -> [Program] {
        programList.programs.filter { $0.product == product }
    }

    func defaultProgram(of product: String) -> Program? {
        let list = programs(of: product)
        return list.first { $0.isDefault } ?? list.first
    }

    func setDefault(_ program: Program) {
        update(["default_programs": [program.product: program.id]])
        reloadPrograms()
    }

    /// "SOLIDWORKS 2025 SP5"
    func title(of program: Program) -> String {
        if program.isCustom { return program.name ?? program.id }
        return "\(product(program.product)?.name ?? program.product) \(program.versionLabel)"
    }

    /// The program that opens a document: the default of its product.
    func program(for entry: RecentEntry) -> Program? { defaultProgram(of: entry.product) }

    func settingValues(of program: Program) -> [String: JSONValue] {
        var values: [String: JSONValue] = [:]
        for spec in product(program.product)?.settings ?? [] {
            values[spec.id] = settings.programs[program.id]?[spec.id] ?? spec.default
        }
        return values
    }

    func setSetting(_ program: Program, _ key: String, _ value: JSONValue) {
        update(["programs": [program.id: [key: value.any]]])
    }

    // MARK: Documents

    func chooseFile() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        let types = products.flatMap { $0.documents.map(\.ext) }.compactMap { UTType(filenameExtension: $0) }
        if !types.isEmpty { panel.allowedContentTypes = types }
        panel.message = t("files.choose_message")
        panel.prompt = t("action.open")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        open(urls: [url])
    }

    /// Documents from the open panel, Finder or a drop: launch them, remember them.
    func open(urls: [URL]) {
        guard let batch = finderInbox.receive(urls) else { return }
        dispatchOpen(batch)
    }

    private func dispatchOpen(_ urls: [URL]) {
        let plan = FinderOpenPlan(urls, product: { ext in
            products.first { $0.kind(ofExtension: ext) != nil }?.id
        })
        if plan.documents.isEmpty {
            if let kit = plan.kit { openInstaller(kit: kit) }
            else if !urls.isEmpty { show(notice: t("files.no_program")) }
            return
        }

        // Finder and a filtered/paginated recent-files view are independent. In particular
        // files.selection falls back to the first visible row if its id is not visible.
        largePreview = false
        for doc in plan.documents {
            guard let program = defaultProgram(of: doc.product) else {
                show(notice: t("files.no_program"))
                continue
            }
            FinderTrace.dispatch()
            launches.start(program: program, document: doc.url)
        }
        let paths = plan.documents.map { $0.url.path }
        CoreAPI.recordRecent(paths)
        files.select(plan.documents[0].url.path)
        if isReady { Task { await reloadRecents() } } // startup already has a refresh pending
    }

    func openSelected(with program: Program? = nil) {
        guard let entry = files.selection else { return }
        guard entry.exists else { return }
        guard let program = program ?? self.program(for: entry) else {
            show(notice: t("files.no_program"))
            return
        }
        versionMenuOpen = false
        CoreAPI.recordRecent([entry.path])
        launches.start(program: program, document: entry.url)
    }

    /// "Other program…": choose a Windows program (.exe) and run it in the Wine environment of the default
    /// SOLIDWORKS with the generic profile. It stays in the list of programs.
    func launchOtherProgram() {
        let host = defaultProgram(of: "solidworks")?.prefix
            ?? programList.programs.first(where: { $0.product == "solidworks" && $0.prefix != nil })?.prefix
        guard let prefix = host else {
            show(notice: t("launch.other.need_prefix"))
            return
        }
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [UTType(filenameExtension: "exe")].compactMap { $0 }
        panel.directoryURL = URL(fileURLWithPath: prefix).appendingPathComponent("drive_c")
        panel.message = t("launch.other.choose")
        panel.prompt = t("action.launch")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            let program = try CoreAPI.addCustomProgram(name: "", executable: url.path, prefix: prefix)
            reloadPrograms()
            launchWithoutFile(program)
        } catch {
            show(notice: t.error(error))
        }
    }

    func removeCustom(_ program: Program) {
        try? CoreAPI.removeCustomProgram(program.id)
        reloadPrograms()
    }

    func launchWithoutFile(_ program: Program) {
        modal = nil
        launches.start(program: program, document: nil)
    }

    func forget(_ entry: RecentEntry) {
        CoreAPI.hideRecent(entry.path)
        modal = nil
        Task { await reloadRecents() }
    }

    func relocate(_ entry: RecentEntry) {
        let panel = NSOpenPanel()
        panel.directoryURL = URL(fileURLWithPath: entry.parent).deletingLastPathComponent()
        if let type = UTType(filenameExtension: entry.ext) { panel.allowedContentTypes = [type] }
        panel.message = t("files.locate_message", ["name": entry.name + "." + entry.ext.uppercased()])
        guard panel.runModal() == .OK, let url = panel.url else { return }
        CoreAPI.hideRecent(entry.path)
        open(urls: [url])
    }

    // MARK: Installer

    func openInstaller(kit: URL? = nil, trial: Bool = false, product: String = "solidworks") {
        installerKit = kit
        installerTrial = trial
        installerProduct = product
        // The window keeps its content when it is closed, so a screen left open (importing an existing
        // installation, a finished wizard) came back every time. A new request starts the content afresh,
        // except while something is being installed.
        #if PORT_BACKEND
        let installing = (engine as? NativeEngine)?.backend.isInstalling ?? false
        #else
        let installing = false
        #endif
        if !installing { installerRun += 1 }
        NotificationCenter.default.post(name: .openInstaller, object: nil)
    }

    // MARK: Port files

    func measure(_ path: String?) {
        guard let path, folderSizes[path] == nil else { return }
        folderSizes[path] = 0
        Task {
            let size = await Task.detached(priority: .utility) { CoreAPI.diskUsage(path: path) }.value
            folderSizes[path] = size
        }
    }

    /// Reads the port's folders again after a move.
    func portFilesChanged() async {
        folderSizes = [:]
        reloadPrograms()
        await reloadRecents()
        for path in Set([programList.runtimeApp, programList.workspace].compactMap { $0 } + programList.programs.compactMap(\.prefix)) {
            measure(path)
        }
    }

    // MARK: Finder

    struct FinderStatus: Equatable {
        let ok: Bool
        /// The app Finder opens the product's documents with, when it is not the port.
        let handler: String?
    }

    /// Whether Finder opens the focused product's documents with the port (read-only check).
    var finderStatus: FinderStatus {
        guard let ext = focusProduct?.documents.first?.ext, let app = SystemServices.defaultApp(forExtension: ext) else {
            return FinderStatus(ok: false, handler: nil)
        }
        let id = Bundle(url: app)?.bundleIdentifier
        let ours = id == env.bundleID || id == AppEnvironment.legacyDefaultsDomain
        return FinderStatus(ok: ours, handler: ours ? nil : FileManager.default.displayName(atPath: app.path))
    }

    /// Registers the launcher with Launch Services again, makes it the opener of the products' documents and
    /// resets Quick Look. A preview build only reports what it would do.
    func repairFinder() {
        guard !env.isPreview else {
            show(notice: t(finderStatus.ok ? "finder.ok" : "notice.preview_only"))
            return
        }
        let types = products.flatMap(\.documents).map(\.ext)
        Task {
            await SystemServices.repairFinder(app: Bundle.main.bundleURL, extensions: types)
            thumbnails.invalidate()
            show(notice: t("finder.repaired"))
        }
    }

    // MARK: Logs

    /// The launcher's and engine's logs (the 0.7.x folder when this build has none yet).
    func openLogs() {
        let fm = FileManager.default
        let legacy = env.home.appendingPathComponent("Library/Logs/SOLIDWORKS-ARM64", isDirectory: true)
        if !fm.fileExists(atPath: env.logsFolder.path), fm.fileExists(atPath: legacy.path) {
            NSWorkspace.shared.open(legacy)
            return
        }
        try? fm.createDirectory(at: env.logsFolder, withIntermediateDirectories: true)
        NSWorkspace.shared.open(env.logsFolder)
    }

    // MARK: Notices

    func show(notice: String) {
        noticeTask?.cancel()
        withAnimation(Motion.standard) { self.notice = notice }
        noticeTask = Task {
            try? await Task.sleep(for: .seconds(max(3.2, Double(notice.count) / 12)))
            guard !Task.isCancelled else { return }
            withAnimation(Motion.standard) { self.notice = nil }
        }
    }

    /// For actions the connected engine cannot do yet.
    func unavailable(_ feature: String) {
        modal = .unavailable(feature: feature)
    }
}

extension Notification.Name {
    static let openInstaller = Notification.Name("PortLauncher.openInstaller")
}
