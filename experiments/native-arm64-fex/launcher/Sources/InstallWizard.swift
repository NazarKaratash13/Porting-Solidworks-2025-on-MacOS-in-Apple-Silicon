import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// Install from zero in five steps (docs/agent-tasks/07-installer.md): the version, the user's own kit,
/// the place with Wine and free space, the vendor's Installation Manager, then Toolbox and Finder.
/// sw-setup (Rust) checks the kit and the space and keeps a journal, so the wizard opens where it stopped.
///
/// Trial mode rehearses every step that would change the Mac: a placeholder kit in a temporary folder,
/// sw-setup's rehearsed progress for Wine, the installation, Toolbox and Finder, and nothing installed,
/// downloaded or registered. It is for looking at the screens without a second SOLIDWORKS.
///
/// The layout here is plain on purpose: the launcher's design specification will restyle it.
struct InstallWizard: View {
    struct Version: Identifiable { let year: Int; var id: Int { year } }
    enum Step: String, CaseIterable { case version, media, place, install, finish, done }

    @ObservedObject var engine: Engine
    @ObservedObject var manager: ProgramManager
    let trial: Bool
    private let initialKit: URL?
    var chooseExisting: (() -> Void)?
    var didStart: () -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var tool = SetupTool()
    @State private var step: Step = .version
    @State private var year: Int
    @State private var kit: URL?
    @State private var media: SetupMessage?
    @State private var folder: URL?
    @State private var space: SetupMessage?
    @State private var runtime: URL?
    @State private var hasPython = true
    @State private var working: String?
    /// Language of the SOLIDWORKS installer (Installation Manager and its language packs): a Wine locale; "" is the system's.
    @AppStorage("SWInstallLocale") private var installLocale = ""
    @State private var fraction: Double?
    @State private var problem: String?
    @State private var attempt: String?
    @State private var newPrefix: String?
    @State private var job: Task<Void, Never>?
    @State private var trialFolder = FileManager.default.temporaryDirectory
        .appendingPathComponent("SOLIDWORKS install trial \(UUID().uuidString.prefix(8))", isDirectory: true)

    init(engine: Engine, manager: ProgramManager, year: Int = ProgramConfig.tested, trial: Bool = false,
         initialKit: URL? = nil, chooseExisting: (() -> Void)? = nil, didStart: @escaping () -> Void = {}) {
        self.engine = engine
        self.manager = manager
        self.trial = trial
        self.initialKit = initialKit
        self.chooseExisting = chooseExisting
        self.didStart = didStart
        _year = State(initialValue: year)
    }

    private func tr(_ russian: String, _ english: String) -> String {
        engine.language == .russian ? russian : english
    }

    private var journal: String {
        (trial ? trialFolder.appendingPathComponent("journal.json")
               : engine.support.appendingPathComponent("install-journal.json")).path
    }
    private var target: URL {
        folder ?? (trial ? trialFolder : engine.support.appendingPathComponent("Programs", isDirectory: true))
    }

    // MARK: Layout

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            header
            Divider()
            Group {
                switch step {
                case .version: versionStep
                case .media: mediaStep
                case .place: placeStep
                case .install: installStep
                case .finish: finishStep
                case .done: doneStep
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            if let working { progress(working) }
            if let problem {
                Label(problem, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.orange)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
            Divider()
            footer
        }
        .padding(24)
        .frame(width: 640, height: 500)
        .task { await open() }
        .onDisappear { stop() }
        .interactiveDismissDisabled(working != nil)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(trial ? tr("Пробная установка", "Trial installation") : tr("Установка SOLIDWORKS", "Install SOLIDWORKS"))
                    .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Spacer()
                if trial {
                    Text(tr("Ничего не меняется", "Nothing is changed")).font(.caption).foregroundStyle(.secondary)
                }
            }
            HStack(spacing: 6) {
                ForEach(Array(Step.allCases.dropLast().enumerated()), id: \.offset) { index, item in
                    let reached = Step.allCases.firstIndex(of: step)! >= index
                    Text("\(index + 1). \(title(item))")
                        .font(.caption.weight(item == step ? .semibold : .regular))
                        .foregroundStyle(reached ? Color.primary : Color.secondary)
                    if index < 4 { Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.tertiary) }
                }
            }
            .accessibilityElement(children: .combine)
        }
    }

    private func title(_ step: Step) -> String {
        switch step {
        case .version: return tr("Версия", "Version")
        case .media: return tr("Комплект", "Media")
        case .place: return tr("Место", "Location")
        case .install: return tr("Установка", "Install")
        case .finish: return tr("Дополнения", "Extras")
        case .done: return tr("Готово", "Done")
        }
    }

    private var footer: some View {
        HStack {
            if step == .version, let chooseExisting, !trial {
                Button(tr("Подключить готовую установку…", "Use an existing installation…"), action: chooseExisting)
            }
            if [.media, .place].contains(step) {
                Button(tr("Назад", "Back")) { go(back: step == .media ? .version : .media) }.disabled(working != nil)
            }
            Spacer()
            if working != nil {
                Button(engine.t(.cancel)) { stop() }.keyboardShortcut(.cancelAction)
            } else if step == .done {
                Button(tr("Закрыть", "Close")) { finishAndClose() }.keyboardShortcut(.defaultAction)
            } else {
                Button(engine.t(.cancel)) { dismiss() }.keyboardShortcut(.cancelAction)
                primary
            }
        }
    }

    @ViewBuilder private var primary: some View {
        switch step {
        case .version:
            Button(tr("Далее", "Next")) { advance(.version, ["--year", String(year)]) }.keyboardShortcut(.defaultAction)
        case .media:
            Button(tr("Далее", "Next")) {
                advance(.media, ["--media", kit?.path ?? "", "--service-pack", media?.service_pack ?? ""])
            }
            .keyboardShortcut(.defaultAction).disabled(media?.finished != true || kit == nil)
        case .place:
            Button(tr("Далее", "Next")) { advance(.place, ["--folder", target.path]) }
                .keyboardShortcut(.defaultAction).disabled(space?.ok != true || !hasPython)
        case .install:
            Button(trial ? tr("Начать пробную установку", "Start the trial") : tr("Установить", "Install")) { install() }
                .keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent)
        case .finish:
            Button(tr("Завершить", "Finish")) { finish() }.keyboardShortcut(.defaultAction)
        case .done:
            EmptyView()
        }
    }

    private func progress(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(text).font(.callout)
            if let fraction { ProgressView(value: fraction) } else { ProgressView().progressViewStyle(.linear) }
        }
    }

    // MARK: Steps

    private var versionStep: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("Какую версию SOLIDWORKS установить?", "Which SOLIDWORKS version do you want to install?"))
                .font(.headline)
            Picker(tr("Версия", "Version"), selection: $year) {
                ForEach(ProgramConfig.years.reversed(), id: \.self) { year in
                    Text(year == ProgramConfig.tested ? "SOLIDWORKS \(String(year)) SP5" : "SOLIDWORKS \(String(year)) · Beta")
                        .tag(year)
                }
            }
            .pickerStyle(.radioGroup).labelsHidden()
            Text(tr("Проверена версия 2025 SP5. Остальные версии устанавливаются, но могут работать с ошибками.",
                    "2025 SP5 is the tested version. Other versions install, but may not work correctly."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var mediaStep: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("Выберите свой комплект SOLIDWORKS", "Choose your SOLIDWORKS media")).font(.headline)
            Text(tr("Нужен полный комплект от SOLIDWORKS: в Installation Manager под Windows выберите «Download and share all files». Подойдёт папка, её верхний setup.exe или подключённый ISO. Файлы комплекта здесь только проверяются, ничего не запускается.",
                    "Use the full kit from SOLIDWORKS: in Installation Manager on Windows, select “Download and share all files”. A folder, its top-level setup.exe or a mounted ISO works. The kit's files are only checked here, nothing is run."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                if trial {
                    Button(tr("Взять пример комплекта", "Use a sample kit")) { sampleKit() }
                } else {
                    Link(tr("Загрузки SOLIDWORKS", "SOLIDWORKS downloads"), destination: ProgramsView.downloads)
                }
                Spacer()
                Button(tr("Выбрать комплект…", "Choose media…")) { chooseMedia() }.disabled(working != nil)
            }
            if let media, media.finished == true, let path = media.path {
                Label("SOLIDWORKS \(String(year)) SP\(media.service_pack ?? "?") · \(URL(fileURLWithPath: path).deletingLastPathComponent().lastPathComponent)",
                      systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green).lineLimit(1).truncationMode(.middle).help(path)
                if let found = media.prerequisites, !found.isEmpty {
                    Text(tr("В комплекте есть: ", "The kit includes: ") + found.map(prerequisite).joined(separator: ", "))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
    }

    private func prerequisite(_ id: String) -> String {
        ["webview2": "WebView2", "vc": "Visual C++", "dotnet": ".NET", "msxml": "MSXML"][id] ?? id
    }

    private var placeStep: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("Куда установить", "Where to install")).font(.headline)
            HStack {
                VStack(alignment: .leading, spacing: 3) {
                    Text((target.path as NSString).abbreviatingWithTildeInPath).lineLimit(1).truncationMode(.middle)
                        .help(target.path)
                    if let space, let free = space.free, let need = space.total {
                        Text(tr("Свободно ", "Free ") + bytes(free) + tr(", нужно ", ", needed ") + bytes(need))
                            .font(.caption).foregroundStyle(space.ok == true ? Color.secondary : Color.orange)
                    }
                }
                Spacer()
                Button(engine.t(.choose)) { chooseFolder() }.disabled(trial)
            }
            Divider()
            HStack {
                Label(tr("Язык установщика", "Installer language"), systemImage: "globe")
                Spacer()
                Picker("", selection: $installLocale) {
                    Text(verbatim: "System · Система").tag("")
                    ForEach(AnsysManager.languages, id: \.locale) { Text(verbatim: $0.name).tag($0.locale) }
                }
                .labelsHidden().fixedSize().disabled(working != nil)
            }
            Text(tr("Так Installation Manager покажет языки программы: отметьте нужные в его окне, а выбрать, на каком запускать, можно потом в настройках.",
                    "This is the language Installation Manager opens in. Tick the program languages you want in its window; choose which one to start with later, in Settings."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            Divider()
            Label(runtime == nil
                  ? tr("Wine для Apple Silicon будет загружен при установке (около 1 ГБ, проверяется по SHA-256).",
                       "Wine for Apple Silicon will be downloaded during installation (about 1 GB, checked by SHA-256).")
                  : tr("Wine для Apple Silicon уже есть.", "Wine for Apple Silicon is already here."),
                  systemImage: runtime == nil ? "arrow.down.circle" : "checkmark.circle.fill")
                .font(.callout).foregroundStyle(runtime == nil ? Color.primary : Color.green)
            if !hasPython {
                Label(tr("Нужен Python 3.11+ для Apple Silicon.", "Apple Silicon Python 3.11+ is required."),
                      systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.orange)
                Link(tr("Скачать Python", "Download Python"), destination: SetupRuntime.pythonDownload)
            }
        }
        .task(id: target) { await checkPlace() }
    }

    private var installStep: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(tr("Всё готово к установке", "Ready to install")).font(.headline)
            Text(tr("Сейчас лаунчер подготовит Wine и WebView2 и откроет Installation Manager от SOLIDWORKS. В нём выберите продукты и введите свою лицензию: лаунчер её не касается.",
                    "The launcher now prepares Wine and WebView2 and opens the SOLIDWORKS Installation Manager. Choose your products there and enter your own licence: the launcher does not touch it."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if trial {
                Text(tr("В пробном режиме шаги только показываются: Wine не загружается, мастер не открывается.",
                        "In trial mode the steps are only shown: Wine is not downloaded and the installer does not open."))
                    .font(.callout).fixedSize(horizontal: false, vertical: true)
            }
            if let attempt, !trial, FileManager.default.fileExists(atPath: attempt) {
                HStack {
                    Text(tr("Прошлая попытка оставила папку ", "An earlier attempt left the folder ")
                         + URL(fileURLWithPath: attempt).lastPathComponent
                         + tr(". Её можно удалить в Finder.", ". You can remove it in Finder."))
                        .font(.caption).foregroundStyle(.secondary)
                    Button(tr("Показать", "Show")) {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: attempt)])
                    }
                }
            }
        }
    }

    private var finishStep: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(tr("SOLIDWORKS установлен", "SOLIDWORKS is installed")).font(.headline)
            Text(tr("Осталось добавить Toolbox из того же комплекта и подключить Finder: миниатюры, просмотр и открытие файлов SOLIDWORKS двойным щелчком.",
                    "Next, Toolbox is added from the same kit and Finder is set up: thumbnails, previews and opening SOLIDWORKS files with a double-click."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if Engine.testBuild && !trial {
                Text(tr("Это тестовая сборка: Finder остаётся за основным лаунчером.",
                        "This is a test build: Finder stays with the installed launcher."))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private var doneStep: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label(trial ? tr("Пробная установка пройдена", "Trial complete") : tr("Готово", "Done"),
                  systemImage: "checkmark.seal.fill").font(.headline).foregroundStyle(.green)
            Text(trial
                 ? tr("Все шаги показаны. На Mac ничего не установлено и не изменено.",
                      "Every step was shown. Nothing was installed or changed on this Mac.")
                 : tr("SOLIDWORKS можно запускать из лаунчера.", "You can start SOLIDWORKS from the launcher."))
                .font(.callout).foregroundStyle(.secondary)
        }
    }

    // MARK: Work

    private func bytes(_ count: Int64) -> String { ByteCountFormatter.string(fromByteCount: count, countStyle: .file) }

    private func stageText(_ stage: String?) -> String {
        switch stage {
        case "download": return tr("Загружаю Wine", "Downloading Wine")
        case "verify": return tr("Проверяю загрузку", "Verifying the download")
        case "unpack": return tr("Распаковываю Wine", "Unpacking Wine")
        case "components": return tr("Готовлю компоненты", "Preparing components")
        case "prefix": return tr("Готовлю папку Windows", "Preparing the Windows folder")
        case "webView": return tr("Ставлю WebView2", "Installing WebView2")
        case "installer": return tr("Работает Installation Manager", "Installation Manager is running")
        case "toolbox": return tr("Добавляю Toolbox", "Adding Toolbox")
        case "finder": return tr("Подключаю Finder", "Setting up Finder")
        case "scan": return tr("Проверяю установку", "Checking the installation")
        default: return tr("Подождите", "Please wait")
        }
    }

    private func show(_ answer: SetupMessage?) -> Bool {
        guard let answer else { return false }
        if answer.finished == true { problem = nil; return true }
        problem = answer.detail ?? answer.error
        return false
    }

    @MainActor private func open() async {
        runtime = SetupRuntime.locate(configured: manager.runtime, support: engine.support)
        hasPython = trial || Engine.python() != nil
        if trial {
            try? FileManager.default.createDirectory(at: trialFolder, withIntermediateDirectories: true)
            _ = await tool.run(["journal", "reset", journal])
            return
        }
        guard let state = await tool.run(["journal", "show", journal]), state.finished == true else {
            if let initialKit { check(initialKit) }
            return
        }
        // A finished journal is the last installation: a new one starts from the beginning.
        if state.step == "done" {
            _ = await tool.run(["journal", "reset", journal])
            if let initialKit { check(initialKit) }
            return
        }
        step = Step(rawValue: state.step ?? "") ?? .version
        if let y = state.year { year = y }
        if let path = state.media {
            kit = URL(fileURLWithPath: path)
            media = await tool.run(["media", path, "--year", String(year)])
        }
        if let path = state.folder { folder = URL(fileURLWithPath: path) }
        if kit == nil, let initialKit { check(initialKit) }
        newPrefix = state.prefix
        attempt = state.attempt
        if state.stale?.isEmpty == false {
            problem = tr("Выбранный ранее комплект или папка больше не найдены. Выберите их снова.",
                         "The media or folder chosen earlier is gone. Please choose it again.")
        }
    }

    private func advance(_ done: Step, _ arguments: [String]) {
        job = Task { @MainActor in
            let answer = await tool.run(["journal", "record", journal, done.rawValue] + arguments + (trial ? ["--dry-run"] : []))
            if show(answer), let next = Step(rawValue: answer?.step ?? "") { step = next }
        }
    }

    private func go(back to: Step) {
        job = Task { @MainActor in
            if show(await tool.run(["journal", "back", journal, to.rawValue])) { step = to }
        }
    }

    private func chooseMedia() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.allowedContentTypes = [UTType(filenameExtension: "exe")].compactMap { $0 }
        panel.directoryURL = trial ? trialFolder : FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        guard panel.runModal() == .OK, let url = panel.url else { return }
        check(url)
    }

    private func check(_ url: URL) {
        media = nil
        problem = nil
        working = tr("Проверяю комплект", "Checking the media")
        job = Task { @MainActor in
            defer { working = nil }
            let answer = await tool.run(["media", url.path, "--year", String(year)])
            if show(answer) {
                media = answer
                kit = url.hasDirectoryPath ? url : url.deletingLastPathComponent()
            }
        }
    }

    private func sampleKit() {
        job = Task { @MainActor in
            let answer = await tool.run(["sample-kit", trialFolder.path])
            if show(answer), let path = answer?.path { check(URL(fileURLWithPath: path).deletingLastPathComponent()) }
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

    @MainActor private func checkPlace() async {
        space = nil
        var arguments = ["space", target.path]
        if runtime != nil { arguments.append("--wine-present") }
        let answer = await tool.run(arguments)
        if show(answer) { space = answer }
    }

    private func install() {
        problem = nil
        job = Task { @MainActor in
            defer { working = nil; fraction = nil }
            if trial {
                for part in (runtime == nil ? ["wine"] : []) + ["install"] {
                    let answer = await tool.run(["rehearse", part, "--pace-ms", "900"]) { message in
                        working = stageText(message.stage)
                        fraction = message.fraction
                    }
                    guard show(answer) else { return }
                }
                newPrefix = trialFolder.appendingPathComponent("SOLIDWORKS \(year)").path
            } else {
                guard let installer = media?.path else { return }
                do {
                    if runtime == nil {
                        working = stageText("download")
                        runtime = try await SetupRuntime(engine: engine.engineDir).acquire(in: engine.support)
                    }
                    try engine.saveRuntime(runtime!)
                } catch is CancellationError {
                    return
                } catch {
                    problem = error.localizedDescription
                    return
                }
                let prefix = ProgramManager.place(for: year, in: target)
                guard show(await tool.run(["journal", "attempt", journal, prefix.path])) else { return }
                attempt = prefix.path
                working = stageText("components")
                let watch = Task { @MainActor in
                    while !Task.isCancelled {
                        if case .installing(_, let stage) = manager.work { working = stageText(stage) }
                        try? await Task.sleep(for: .milliseconds(300))
                    }
                }
                defer { watch.cancel() }
                guard let installed = await manager.installAndWait(year: year, installer: URL(fileURLWithPath: installer),
                                                                   prefix: prefix,
                                                                   locale: installLocale.isEmpty ? nil : installLocale) else { return }
                newPrefix = installed
            }
            advance(.install, ["--prefix", newPrefix ?? ""])
        }
    }

    private func finish() {
        problem = nil
        job = Task { @MainActor in
            defer { working = nil; fraction = nil }
            if trial {
                for part in ["toolbox", "finish"] {
                    let answer = await tool.run(["rehearse", part, "--pace-ms", "900"]) { message in
                        working = stageText(message.stage)
                        fraction = message.fraction
                    }
                    guard show(answer) else { return }
                }
            } else {
                manager.refresh()
                if let kit, let program = manager.programs.first(where: { $0.prefix == newPrefix }) {
                    working = stageText("toolbox")
                    await manager.addToolbox(kit, to: program)
                }
                working = stageText("finder")
                await engine.repairFinder()
                working = stageText("scan")
                await manager.scan()
            }
            advance(.finish, [])
        }
    }

    private func stop() {
        tool.cancel()
        if !trial && working != nil { manager.cancel() }
        job?.cancel()
        job = nil
        working = nil
        fraction = nil
    }

    private func finishAndClose() {
        if trial { try? FileManager.default.removeItem(at: trialFolder) }
        if !trial { didStart() }
        dismiss()
    }
}
