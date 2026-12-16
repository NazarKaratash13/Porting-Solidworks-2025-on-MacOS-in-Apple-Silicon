import SwiftUI
import UniformTypeIdentifiers

/// The manager: installed versions, the files of the port, and the beta of other versions.
struct ProgramsView: View {
    @ObservedObject var engine: Engine
    @ObservedObject var manager: ProgramManager
    @ObservedObject var ansys: AnsysManager
    let ansysRequest: Int
    @State private var installing: InstallSheet.Version?
    @State private var pending: Move?

    static let downloads = URL(string: "https://www.solidworks.com/support/downloads")!

    /// Folders to move and where to, shown to the user before anything happens.
    private struct Move: Identifiable {
        let items: [(path: String, name: String)]
        let folder: URL
        var id: String { items.map(\.path).joined() + folder.path }
    }

    private var locked: Bool { manager.work != nil || ansys.busy || engine.isBusy || engine.installingUpdate }

    var body: some View {
        ScrollViewReader { reader in
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    if let work = manager.work { progress(work) }
                    Card(title: engine.t(.installed), symbol: "shippingbox") {
                        ForEach(manager.programs) { program in
                            if program != manager.programs.first { Divider().opacity(0.4) }
                            row(program)
                        }
                        Button(engine.t(.addInstalled)) { addInstalled() }.disabled(locked)
                    }
                    if let program = manager.activeProgram, !manager.missing.contains(program.prefix) {
                        Card(title: "Toolbox", symbol: "wrench.adjustable") { toolbox(program) }
                    }
                    Card(title: engine.t(.otherVersions), symbol: "square.stack.3d.up", badge: engine.t(.beta)) {
                        Text(engine.t(.otherVersionsNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 8)], spacing: 8) {
                            ForEach(ProgramConfig.years.reversed(), id: \.self, content: tile)
                        }
                    }
                    AnsysCard(manager: ansys, language: engine.language, updating: engine.installingUpdate || manager.work != nil)
                        .id("ansys")
                    Card(title: engine.t(.otherFiles), symbol: "externaldrive") {
                        if let runtime = manager.runtime {
                            files(engine.t(.wineRuntime), "gearshape.2", runtime, name: (runtime as NSString).lastPathComponent)
                        }
                        if let workspace = manager.workspace {
                            Divider().opacity(0.4)
                            files(engine.t(.workspace), "folder", workspace, name: (workspace as NSString).lastPathComponent)
                        }
                        Divider().opacity(0.4)
                        HStack(spacing: 12) {
                            Text(engine.t(.moveAllNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 8)
                            Button(engine.t(.moveAll)) { choose(everything()) }.disabled(locked || manager.programs.isEmpty)
                        }
                    }
                }
                .padding(.bottom, 20)
            }
            .scrollIndicators(.never)
            .onChange(of: ansysRequest) { reader.scrollTo("ansys", anchor: .top) }
        }
        .onAppear { manager.refresh(sizes: true, reuseSizes: true) }
        .task { await manager.scan() }
        .sheet(item: $installing) { InstallSheet(engine: engine, manager: manager, version: $0) }
        .confirmationDialog(engine.t(.moveQuestion), isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } }),
                            presenting: pending) { move in
            Button(plain(engine.t(.move))) { start(move) }
            Button(engine.t(.cancel), role: .cancel) {}
        } message: { move in
            Text(move.items.map { short($0.path) }.joined(separator: "\n") + "\n→ " + short(move.folder.path) + "\n\n" + engine.t(.moveNote))
        }
    }

    // MARK: Installed versions

    private func row(_ program: InstalledProgram) -> some View {
        HStack(spacing: 12) {
            YearBadge(year: program.year, highlighted: program.id == manager.active)
            VStack(alignment: .leading, spacing: 2) {
                Text(program.name + (servicePack(program).map { " " + $0 } ?? "")).font(.system(size: 14, weight: .semibold))
                place(program.prefix)
            }
            Spacer(minLength: 8)
            if program.id == manager.active {
                Label(engine.t(.inUse), systemImage: "checkmark.circle.fill").font(.system(size: 12, weight: .medium)).foregroundStyle(.green)
            } else {
                Button(engine.t(.use)) { manager.use(program) }.disabled(locked || manager.missing.contains(program.prefix))
            }
            Menu {
                Button(engine.t(.showInFinder)) { NSWorkspace.shared.activateFileViewerSelecting([program.folder]) }
                Button(engine.t(.move)) { choose([(program.prefix, program.name)]) }.disabled(locked)
                if program.id != InstalledProgram.main {
                    Divider()
                    Button(engine.t(.removeFromList)) { manager.remove(program) }.disabled(locked)
                }
            } label: { Image(systemName: "ellipsis.circle").imageScale(.large) }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                .accessibilityLabel(program.name)
        }
    }

    /// Version 33.5 is SOLIDWORKS 2025 SP5.
    private func servicePack(_ program: InstalledProgram) -> String? {
        program.version.flatMap { $0.split(separator: ".").dropFirst().first }.map { "SP\($0)" }
    }

    /// The title of a button without the dots that announce a window.
    private func plain(_ title: String) -> String { title.trimmingCharacters(in: CharacterSet(charactersIn: " ….")) }

    private func short(_ path: String) -> String { (path as NSString).abbreviatingWithTildeInPath }

    @ViewBuilder private func place(_ path: String) -> some View {
        if manager.missing.contains(path) {
            Text(engine.t(.filesMissing)).font(.system(size: 11)).foregroundStyle(.orange)
        } else {
            Text([manager.sizes[path].map { ByteCountFormatter.string(fromByteCount: $0, countStyle: .file) }, short(path)]
                .compactMap { $0 }.joined(separator: " · "))
                .font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle).help(path)
        }
    }

    private func addInstalled() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.showsHiddenFiles = true
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        Task { await manager.add(prefix: folder) }
    }

    // MARK: Toolbox

    private func toolbox(_ program: InstalledProgram) -> some View {
        let ready = manager.toolbox[program.executable.path]
        return HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(engine.t(.toolboxNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                if ready == false {
                    Text(engine.t(.toolboxEmpty) + " " + program.name).font(.system(size: 12)).foregroundStyle(.orange)
                }
            }
            .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            if ready == true {
                Label(engine.t(.toolboxReady), systemImage: "checkmark.circle.fill")
                    .font(.system(size: 12, weight: .medium)).foregroundStyle(.green).fixedSize()
            } else {
                Button(engine.t(.toolboxAdd)) { addToolbox(program) }.disabled(locked || ready == nil).fixedSize()
            }
        }
    }

    private func addToolbox(_ program: InstalledProgram) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.message = engine.t(.toolboxChoose)
        guard panel.runModal() == .OK, let kit = panel.url else { return }
        Task { await manager.addToolbox(kit, to: program) }
    }

    // MARK: Other versions

    private func tile(_ year: Int) -> some View {
        Button { installing = .init(year: year) } label: {
            HStack(spacing: 9) {
                YearBadge(year: year, highlighted: false)
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: "SOLIDWORKS").font(.system(size: 11, weight: .semibold))
                    Text(engine.t(year == ProgramConfig.tested ? .testedNote : .untestedNote))
                        .font(.system(size: 10)).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
            }
            .padding(7)
            .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(.white.opacity(0.06)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(Text(verbatim: "SOLIDWORKS \(year)"))
    }

    // MARK: Files of the port

    private func files(_ title: String, _ symbol: String, _ path: String, name: String) -> some View {
        HStack(spacing: 12) {
            Image(systemName: symbol).font(.system(size: 17)).frame(width: 34).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 13, weight: .medium))
                place(path)
            }
            Spacer(minLength: 8)
            Button(engine.t(.move)) { choose([(path, name)]) }.disabled(locked || manager.missing.contains(path))
            Button { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) } label: { Image(systemName: "magnifyingglass") }
                .help(engine.t(.showInFinder)).accessibilityLabel(engine.t(.showInFinder))
        }
    }

    private func everything() -> [(String, String)] {
        var names: Set<String> = [], items: [(String, String)] = [], known: Set<String> = []
        for program in manager.programs where !manager.missing.contains(program.prefix) && known.insert(program.prefix).inserted {
            var name = program.name, number = 2
            while !names.insert(name).inserted { name = "\(program.name) (\(number))"; number += 1 }
            items.append((program.prefix, name))
        }
        if let runtime = manager.runtime, !manager.missing.contains(runtime) {
            items.append((runtime, (runtime as NSString).lastPathComponent))
        }
        return items
    }

    private func choose(_ items: [(path: String, name: String)]) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = plain(engine.t(.choose))
        guard panel.runModal() == .OK, let folder = panel.url else { return }
        pending = Move(items: items, folder: folder)
    }

    private func start(_ move: Move) {
        Task {
            for item in move.items {
                await manager.move(item.path, to: move.folder, name: item.name)
                // A problem with one folder stops the rest; what has moved works from its new place.
                if engine.alert != nil { break }
            }
        }
    }

    // MARK: Progress

    private func progress(_ work: ProgramManager.Work) -> some View {
        let text: String, detail: String, fraction: Double?
        switch work {
        case .installing(let year, let stage):
            text = engine.t(["components": .stageComponents, "copy": .stageComponents, "installer": .stageInstaller, "webView": .stageWebView][stage] ?? PanelKey.stagePrefix)
            detail = "SOLIDWORKS \(year)"
            fraction = nil
        case .moving(let path, let stage, let part):
            text = engine.t(["verify": .stageVerify, "clean": .stageClean][stage] ?? PanelKey.stageCopy)
            detail = short(path)
            fraction = part
        case .toolbox(let name, let stage, let part):
            text = engine.t(stage == "toolbox" ? .stageToolbox : .stagePrefix)
            detail = name
            fraction = part
        }
        return HStack(spacing: 14) {
            VStack(alignment: .leading, spacing: 6) {
                Text(text).font(.system(size: 13, weight: .semibold))
                if let fraction { ProgressView(value: fraction) } else { ProgressView().progressViewStyle(.linear) }
                Text(detail).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Button(engine.t(.cancel)) { manager.cancel() }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(accent.opacity(0.16)))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(accent.opacity(0.4)))
    }
}

struct YearBadge: View {
    let year: Int
    let highlighted: Bool

    var body: some View {
        Text(verbatim: String(year))
            .font(.system(size: 11, weight: .bold, design: .rounded)).foregroundStyle(.white)
            .frame(width: 38, height: 30)
            .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(
                highlighted ? LinearGradient(colors: [accent, accentDeep], startPoint: .top, endPoint: .bottom)
                    : LinearGradient(colors: [Color(white: 0.36), Color(white: 0.24)], startPoint: .top, endPoint: .bottom)))
    }
}

/// Guides clean installs and attaches complete media to a new Windows environment.
struct InstallSheet: View {
    struct Version: Identifiable { let year: Int; var id: Int { year } }

    @ObservedObject var engine: Engine
    @ObservedObject var manager: ProgramManager
    let version: Version
    var chooseExisting: (() -> Void)? = nil
    var didStart: () -> Void = {}
    @Environment(\.dismiss) private var dismiss
    @State private var installer: URL?
    @State private var folder: URL?
    @State private var selectedRuntime: URL?
    @State private var servicePack: String?
    @State private var validationError: String?
    @State private var runtimeError: String?
    @State private var hasPython = false
    @State private var inspecting = false
    @State private var runtimeTask: Task<Void, Never>?

    private var target: URL { folder ?? engine.support.appendingPathComponent("Programs", isDirectory: true) }
    private var runtime: URL? { selectedRuntime }
    private var ready: Bool {
        installer != nil && runtime != nil && hasPython && !inspecting && runtimeTask == nil
            && manager.work == nil && !engine.isBusy && !engine.installingUpdate && !engine.ansys.busy
    }

    private func tr(_ russian: String, _ english: String) -> String {
        engine.language == .russian ? russian : english
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 10) {
                Image(systemName: "arrow.down.to.line.compact").font(.title2).foregroundStyle(coral)
                    .accessibilityHidden(true)
                Text(tr("Установка SOLIDWORKS", "Install SOLIDWORKS")).font(.title2.bold())
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Tag(verbatimVersion)
            }
            VStack(alignment: .leading, spacing: 10) {
                Label(tr("Комплект SOLIDWORKS", "SOLIDWORKS installation media"), systemImage: "externaldrive")
                    .font(.headline)
                Text(tr("Получите полный комплект у SOLIDWORKS. В Windows выберите «Download and share all files». Здесь выберите полученную папку или верхний setup.exe. Подойдёт папка подключённого ISO.",
                        "Get the full kit from SOLIDWORKS. In Windows, select “Download and share all files”. Then select the resulting folder or its top-level setup.exe here. A mounted ISO also works."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 12) {
                    Link(tr("Загрузки SOLIDWORKS", "SOLIDWORKS downloads"), destination: ProgramsView.downloads)
                    Link(tr("Руководство", "Download guide"),
                         destination: URL(string: "https://help.solidworks.com/2025/english/SolidWorks/install_guide/t_download_software_.htm?id=36.0.0.2")!)
                    Spacer()
                    Button(tr("Выбрать комплект…", "Choose media…"), action: chooseMedia)
                        .disabled(!hasPython || inspecting)
                }
                if inspecting {
                    ProgressView(tr("Проверяю комплект", "Checking media")).controlSize(.small)
                }
                if let installer, let servicePack {
                    Label("SOLIDWORKS \(String(version.year)) SP\(servicePack) · \(installer.deletingLastPathComponent().lastPathComponent)",
                          systemImage: "checkmark.circle.fill").font(.callout).foregroundStyle(.green).lineLimit(1)
                        .help(installer.path)
                }
                if let validationError { Text(validationError).font(.callout).foregroundStyle(.orange).textSelection(.enabled) }
            }
            .padding(14).frame(maxWidth: .infinity, alignment: .leading)
            .background(.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))

            prerequisites

            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(tr("Папка новой установки", "New installation location")).font(.callout.bold())
                    Text((target.path as NSString).abbreviatingWithTildeInPath)
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle).help(target.path)
                }
                Spacer()
                Button(engine.t(.choose), action: chooseFolder)
            }
            HStack(spacing: 10) {
                if let chooseExisting {
                    Button(tr("Подключить готовую установку…", "Use an existing installation…"), action: chooseExisting)
                        .disabled(runtimeTask != nil)
                }
                Spacer()
                Button(engine.t(.cancel)) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(tr("Открыть мастер установки", "Open Installation Manager"), action: begin)
                    .keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent).tint(accent).disabled(!ready)
            }
        }
        .padding(24)
        .frame(width: 650)
        .task {
            selectedRuntime = await Task.detached(priority: .utility) { [raw = manager.runtime, support = engine.support] in
                SetupRuntime.locate(configured: raw, support: support)
            }.value
            await checkPython()
        }
        .onDisappear { runtimeTask?.cancel() }
        .interactiveDismissDisabled(runtimeTask != nil)
    }

    private var verbatimVersion: String { version.year == 2025 ? "2025 SP5" : "\(version.year) · Beta" }

    private var prerequisites: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Label("MetalSharp Wine · ARM64", systemImage: runtime == nil ? "shippingbox" : "checkmark.circle.fill")
                    .font(.callout.weight(.medium)).foregroundStyle(runtime == nil ? Color.primary : .green)
                Spacer()
                if runtimeTask != nil {
                    ProgressView().controlSize(.small)
                    Button(engine.t(.cancel)) { runtimeTask?.cancel() }
                } else {
                    Button(tr("Выбрать Wine…", "Choose Wine…"), action: chooseRuntime)
                    if runtime == nil {
                        Button(tr("Скачать Wine", "Download Wine")) { acquireRuntime(nil) }
                    }
                }
            }
            if let runtime { Text(runtime.lastPathComponent).font(.caption).foregroundStyle(.secondary).help(runtime.path) }
            if runtimeTask != nil {
                Text(tr("Загружаю и проверяю MetalSharp Wine v11.0", "Downloading and verifying MetalSharp Wine v11.0"))
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let runtimeError { Text(runtimeError).font(.callout).foregroundStyle(.orange).textSelection(.enabled) }
            if !hasPython {
                Divider()
                HStack {
                    Label(tr("Нужен Python 3.11+ для Apple Silicon", "Apple Silicon Python 3.11+ is required"),
                          systemImage: "exclamationmark.triangle")
                        .font(.callout).foregroundStyle(.orange)
                    Spacer()
                    Link(tr("Скачать Python", "Download Python"), destination: SetupRuntime.pythonDownload)
                    Button(tr("Проверить снова", "Check again")) { Task { await checkPython() } }
                }
            }
        }
    }

    @MainActor private func checkPython() async {
        hasPython = await Task.detached(priority: .utility) { Engine.python() != nil }.value
    }

    private func chooseMedia() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowedContentTypes = [UTType(filenameExtension: "exe")].compactMap { $0 }
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        guard panel.runModal() == .OK, let url = panel.url else { return }
        installer = nil
        servicePack = nil
        validationError = nil
        inspecting = true
        Task { @MainActor in
            defer { inspecting = false }
            let answer = await manager.inspectMedia(url, year: version.year)
            if let path = answer?.path, let sp = answer?.service_pack {
                installer = URL(fileURLWithPath: path)
                servicePack = sp
            } else {
                let explanation = answer?.detail ?? ""
                validationError = tr("Проверьте, что выбран полный комплект SOLIDWORKS.", "Choose the complete SOLIDWORKS media folder.")
                if !explanation.isEmpty { validationError = (validationError ?? "") + " " + explanation }
            }
        }
    }

    private func chooseRuntime() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.applicationBundle, .zip]
        panel.treatsFilePackagesAsDirectories = false
        panel.directoryURL = FileManager.default.urls(for: .applicationDirectory, in: .localDomainMask).first
        guard panel.runModal() == .OK, let url = panel.url else { return }
        runtimeError = nil
        if url.pathExtension.lowercased() == "zip" {
            acquireRuntime(url)
        } else if SetupRuntime.usable(url) {
            selectedRuntime = url
        } else {
            runtimeError = tr("Выберите MetalSharp-Wine.app для Apple Silicon.", "Choose MetalSharp-Wine.app for Apple Silicon.")
        }
    }

    private func acquireRuntime(_ archive: URL?) {
        guard runtimeTask == nil else { return }
        runtimeError = nil
        runtimeTask = Task { @MainActor in
            defer { runtimeTask = nil }
            do {
                let source = try SetupRuntime(engine: engine.engineDir)
                selectedRuntime = try await source.acquire(in: engine.support, archive: archive)
            } catch is CancellationError {
                return
            } catch {
                if !Task.isCancelled { runtimeError = error.localizedDescription }
            }
        }
    }

    private func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        guard panel.runModal() == .OK else { return }
        folder = panel.url
    }

    private func begin() {
        guard ready, let installer, let runtime else { return }
        do {
            try engine.saveRuntime(runtime)
            guard manager.startInstall(year: version.year, installer: installer, folder: target) else {
                runtimeError = engine.t(.problemWorking)
                return
            }
            didStart()
            dismiss()
        } catch {
            runtimeError = error.localizedDescription
        }
    }
}
