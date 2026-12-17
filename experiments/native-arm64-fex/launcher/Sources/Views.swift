import AppKit
import SwiftUI

let accent = Color(red: 0.79, green: 0.16, blue: 0.23)
let accentDeep = Color(red: 0.69, green: 0.055, blue: 0.16)
let coral = Color(red: 1.0, green: 0.39, blue: 0.42)
let amber = Color(red: 1.0, green: 0.74, blue: 0.22)

/// Subtle pointer feedback without animation or a timer when the window is idle.
struct SurfaceButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        Feedback(label: configuration.label, pressed: configuration.isPressed)
    }

    private struct Feedback: View {
        let label: ButtonStyleConfiguration.Label
        let pressed: Bool
        @State private var hovering = false
        @Environment(\.isEnabled) private var enabled

        var body: some View {
            label
                .background(.white.opacity(hovering && enabled ? 0.065 : 0), in: RoundedRectangle(cornerRadius: 9))
                .opacity(!enabled ? 0.48 : pressed ? 0.7 : 1)
                .onHover { hovering = $0 }
        }
    }
}

struct Tag: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold, design: .rounded))
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(Capsule().fill(.white.opacity(0.09)))
            .overlay(Capsule().strokeBorder(.white.opacity(0.12)))
    }
}

/// The system sidebar material, so the sidebar matches native macOS apps.
struct SidebarMaterial: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = .sidebar
        view.blendingMode = .behindWindow
        return view
    }
    func updateNSView(_ view: NSVisualEffectView, context: Context) {}
}

struct Card<Content: View>: View {
    let title: String
    let symbol: String
    var badge: String?
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Image(systemName: symbol)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(coral)
                    .frame(width: 28, height: 28)
                    .background(accent.opacity(0.18), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                    .accessibilityHidden(true)
                Text(title).font(.system(size: 14, weight: .semibold))
                    .accessibilityAddTraits(.isHeader)
                if let badge { Tag(badge) }
            }
            content
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.white.opacity(0.047)))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.09)))
    }
}

enum Page: String, CaseIterable {
    case recent, tables, programs, settings, ansys
    var symbol: String {
        switch self {
        case .recent: "clock.arrow.circlepath"; case .tables: "tablecells"; case .programs: "square.grid.2x2"
        case .settings: "gearshape"; case .ansys: "waveform.path"
        }
    }
}

struct LauncherView: View {
    static let size = NSSize(width: 1080, height: 690), smallest = NSSize(width: 940, height: 600)

    @ObservedObject var engine: Engine
    @ObservedObject var ansys: AnsysManager
    let openDocument: () -> Void
    @AppStorage("product") private var product = Product.solidworks
    @AppStorage("page") private var page = Page.recent
    @AppStorage("ansysPage") private var ansysPage = Page.ansys
    @State private var recent = RecentSelection()
    @State private var showSetup = false
    @State private var showActivity = false
    @State private var showReport = false
    @State private var confirmGoBack = false
    @State private var dropping = false
    @StateObject private var updates = LauncherUpdates()

    /// The page on screen: each application remembers its own.
    private var current: Page {
        let stored = product == .solidworks ? page : ansysPage
        return product.pages.contains(stored) ? stored : product.pages[0]
    }

    private func select(_ target: Page) {
        if product == .solidworks { page = target } else { ansysPage = target }
    }

    /// Applications with a session, marked in the switcher.
    private var running: Set<Product> {
        var set = Set<Product>()
        if engine.isBusy { set.insert(.solidworks) }
        if ansys.operation == .run { set.insert(.ansys) }
        return set
    }

    private func switchTo(_ target: Product) {
        guard target != product else { return }
        withAnimation(.snappy(duration: 0.24)) { product = target }
    }

    var body: some View {
        HStack(spacing: 0) {
            sidebar
                .frame(width: 238)
            Rectangle().fill(.white.opacity(0.08)).frame(width: 1)
            VStack(alignment: .leading, spacing: 16) {
                if current != .recent && current != .ansys {
                    Text(title(current))
                        .font(.system(size: 25, weight: .semibold))
                        .frame(height: 34)
                        .accessibilityAddTraits(.isHeader)
                }
                switch current {
                case .recent: RecentView(engine: engine, choose: openDocument, selection: $recent)
                case .tables: TablesView(engine: engine)
                case .programs: ProgramsView(engine: engine, manager: engine.manager, ansys: ansys)
                case .ansys: AnsysWorkspace(engine: engine, manager: ansys, programs: engine.manager)
                case .settings: ScrollView {
                    settings.frame(maxWidth: 720).padding(.bottom, 20)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.scrollIndicators(.never)
                }
            }
            .id(current)
            .transition(.opacity)
            .padding(.top, 32)
            .padding(.bottom, current == .recent ? 20 : 0)
            .padding(.horizontal, 22)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
            .background(alignment: .topTrailing) {
                // A soft wash of the application's colour, static so an idle window costs nothing.
                RadialGradient(colors: [product.tint.opacity(0.13), .clear], center: .topTrailing, startRadius: 0, endRadius: 520)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
        }
        .frame(minWidth: Self.smallest.width, maxWidth: .infinity, minHeight: Self.smallest.height, maxHeight: .infinity)
        .background(Color(red: 0.062, green: 0.068, blue: 0.085))
        .onChange(of: engine.state) { _, state in
            // SOLIDWORKS starting from Finder or ⌘O brings its own workspace forward.
            if case .starting = state { switchTo(.solidworks) }
        }
        .overlay {
            if dropping {
                RoundedRectangle(cornerRadius: 12).strokeBorder(accent, lineWidth: 3).padding(4).allowsHitTesting(false)
            }
        }
        .onDrop(of: [.fileURL], isTargeted: $dropping, perform: drop)
        .preferredColorScheme(.dark)
        .environment(\.locale, Locale(identifier: engine.language.rawValue))
        .sheet(isPresented: $showSetup) { SetupView(engine: engine, isPresented: $showSetup) { product = .solidworks; page = .programs } }
        .sheet(isPresented: $showActivity) { ActivityView(engine: engine) }
        .sheet(isPresented: $showReport) { ReportView(engine: engine) }
        .onAppear { if engine.state == .setup { showSetup = true } }
        .task { await updates.schedule(engine: engine) }
        .sheet(item: $updates.sheet) { UpdateView(engine: engine, updates: updates, sheet: $0) }
        .confirmationDialog(String(format: engine.t(.updateBackConfirm), updates.previous?.version ?? ""),
                            isPresented: $confirmGoBack) {
            Button(String(format: engine.t(.updateBack), updates.previous?.version ?? "").replacingOccurrences(of: "…", with: "")
                    .trimmingCharacters(in: .whitespaces)) {
                Task { await updates.goBack(engine: engine) }
            }
            Button(engine.t(.cancel), role: .cancel) {}
        } message: {
            Text(engine.t(.updateBackNote))
        }
        .alert(engine.alert == nil ? engine.t(.checkUpdates) : engine.t(.errorTitle),
               isPresented: Binding(get: { engine.alert != nil || engine.notice != nil },
                                    set: { if !$0 { engine.alert = nil; engine.notice = nil } })) {
            Button(engine.t(.ok)) { engine.alert = nil; engine.notice = nil }
        } message: { Text(engine.alert ?? engine.notice ?? "") }
    }

    private var navigation: some View {
        VStack(spacing: 5) {
            ForEach(Array(product.pages.enumerated()), id: \.element) { index, item in
                let selected = current == item
                Button { select(item) } label: {
                    HStack(spacing: 10) {
                        Image(systemName: item.symbol)
                            .font(.system(size: 14, weight: .medium))
                            .foregroundStyle(selected ? product.tint : Color(white: 0.70))
                            .frame(width: 19)
                        Text(title(item)).lineLimit(1).minimumScaleFactor(0.82)
                        Spacer(minLength: 0)
                    }
                    .font(.system(size: 13, weight: selected ? .semibold : .medium))
                    .foregroundStyle(selected ? .white : Color(white: 0.77))
                    .padding(.horizontal, 11)
                    .frame(height: 38)
                    .background(selected ? product.tint.opacity(0.2) : .clear, in: RoundedRectangle(cornerRadius: 9))
                    .contentShape(RoundedRectangle(cornerRadius: 9))
                }
                .buttonStyle(SurfaceButton())
                .keyboardShortcut(KeyEquivalent(Character(String(index + 1))), modifiers: .command)
                .help(title(item) + "  ⌘" + String(index + 1))
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .accessibilityElement(children: .contain)
    }

    private func title(_ page: Page) -> String {
        switch page {
        case .recent: engine.t(.tabRecent)
        case .tables: engine.t(.tabTables)
        case .programs: engine.t(.tabPrograms)
        case .settings: engine.t(.settings)
        case .ansys: engine.t(.ansysTab)
        }
    }

    private func drop(_ items: [NSItemProvider]) -> Bool {
        let items = items.filter { $0.canLoadObject(ofClass: URL.self) }
        guard !items.isEmpty else { return false }
        Task { @MainActor in
            var urls: [URL] = []
            for item in items {
                let url = await withCheckedContinuation { result in
                    _ = item.loadObject(ofClass: URL.self) { url, _ in result.resume(returning: url) }
                }
                if let url, documentExtensions.contains(url.pathExtension.lowercased()) { urls.append(url) }
            }
            if !urls.isEmpty { engine.open(urls) }
        }
        return true
    }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            ProductSwitcher(product: Binding(get: { product }, set: { switchTo($0) }),
                            label: engine.t(.application), hint: engine.t(.switchHint), running: running)
            HStack(spacing: 10) {
                if product == .solidworks {
                    Image(nsImage: NSApp.applicationIconImage)
                        .resizable().frame(width: 42, height: 42)
                        .accessibilityHidden(true)
                } else {
                    AnsysMark(size: 38).padding(2)
                }
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Text(verbatim: product == .solidworks ? engine.productName : "ANSYS Student")
                            .font(.system(size: 16, weight: .bold)).lineLimit(1).minimumScaleFactor(0.80)
                        if product == .ansys { Tag("Beta").foregroundStyle(amber) }
                    }
                    Text(product == .solidworks ? engine.t(.subtitle) : engine.t(.ansysSubtitle)).foregroundStyle(.secondary)
                        .font(.system(size: 11)).lineLimit(1).minimumScaleFactor(0.80)
                }
            }
            .padding(.top, 16)
            .id(product)
            .transition(.opacity)
            launchButton.padding(.top, 17)
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    status.padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(.white.opacity(0.05), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                        .padding(.top, 10)
                    Divider().padding(.vertical, 19)
                    navigation
                    if let release = updates.release, !updates.skipped, updates.phase == .idle {
                        Button { updates.sheet = .offer(release) } label: {
                            Label(String(format: engine.t(.updateAvailable), release.version), systemImage: "arrow.down.circle.fill")
                                .font(.system(size: 12, weight: .semibold))
                                .lineLimit(1).minimumScaleFactor(0.82)
                                .padding(.horizontal, 9).frame(height: 30)
                                .background(accent.opacity(0.23), in: RoundedRectangle(cornerRadius: 8))
                        }
                        .buttonStyle(.plain)
                        .padding(.top, 16)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.bottom, 14)
            }
            .scrollBounceBehavior(.basedOnSize)
            Divider()
            ViewThatFits(in: .horizontal) {
                footer(labels: true)
                footer(labels: false)
            }
            .padding(.top, 15)
            Text(verbatim: "v\(Engine.version)  ·  ARM64 / FEX")
                .font(.system(size: 10, weight: .medium, design: .monospaced))
                .foregroundStyle(.secondary)
                .padding(.top, 14)
        }
        .padding(.horizontal, 16)
        .padding(.top, 38)
        .padding(.bottom, 20)
        .frame(maxHeight: .infinity, alignment: .topLeading)
        .background {
            ZStack {
                SidebarMaterial()
                // The selected application's colour at the top, under the switcher.
                LinearGradient(colors: [product.tint.opacity(0.10), .clear], startPoint: .top, endPoint: .center)
                    .accessibilityHidden(true)
            }
            .ignoresSafeArea()
        }
        .task(id: product) { if product == .ansys { await ansys.refresh() } }
    }

    private func footer(labels: Bool) -> some View {
        HStack(spacing: labels ? 9 : 18) {
            footerButton(engine.t(.openLogs), symbol: "doc.text.magnifyingglass", label: labels) {
                try? FileManager.default.createDirectory(at: engine.logs, withIntermediateDirectories: true)
                NSWorkspace.shared.open(engine.logs)
            }
            Menu {
                if let release = updates.release {
                    Button(engine.t(.installUpdate) + " · v" + release.version) { updates.sheet = .offer(release) }
                        .disabled(engine.installingUpdate)
                }
                Button(engine.t(.checkUpdates)) { Task { await updates.check(engine: engine, interactive: true) } }
                    .disabled(updates.checking || engine.installingUpdate)
                if let previous = updates.previous {
                    Button(String(format: engine.t(.updateBack), previous.version)) { confirmGoBack = true }
                        .disabled(engine.installingUpdate)
                }
                if let page = updates.release?.page ?? Engine.releaseURL {
                    Button(engine.t(.releaseNotes)) { NSWorkspace.shared.open(page) }
                }
                Divider()
                Button(engine.t(.activity)) { showActivity = true }
                Button(engine.t(.reportIssue)) { showReport = true }
            } label: {
                if labels {
                    Label(engine.t(.launcherTools), systemImage: updates.release == nil ? "sparkles" : "arrow.down.circle.fill")
                } else {
                    Image(systemName: updates.release == nil ? "sparkles" : "arrow.down.circle.fill").imageScale(.large)
                }
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(.secondary)
            .accessibilityLabel(engine.t(.launcherTools))
            .help(engine.t(.launcherTools))
            if engine.state != .setup && !engine.isBusy {
                footerButton(engine.t(.prefix), symbol: "folder.badge.gearshape", label: false) { showSetup = true }
            }
        }
        .fixedSize()
    }

    private func footerButton(_ title: String, symbol: String, label: Bool,
                              action: @escaping () -> Void) -> some View {
        Button(action: action) {
            if label {
                Label(title, systemImage: symbol).lineLimit(1)
            } else {
                Image(systemName: symbol).imageScale(.large)
            }
        }
        .font(.system(size: 12, weight: .medium))
        .buttonStyle(.plain)
        .foregroundStyle(.secondary)
        .accessibilityLabel(title)
        .help(title)
    }

    @ViewBuilder private var status: some View {
        if case .downloading(let fraction) = updates.phase {
            VStack(alignment: .leading, spacing: 6) {
                Text(String(format: engine.t(.updateDownloading), Int(fraction * 100)))
                    .font(.system(size: 13, weight: .medium).monospacedDigit())
                ProgressView(value: fraction).frame(maxWidth: 240)
            }
        } else if engine.installingUpdate {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(engine.t(.updateInstalling)).font(.system(size: 13, weight: .medium))
            }
        } else {
            sessionStatus
        }
    }

    @ViewBuilder private var sessionStatus: some View {
        if product == .ansys { ansysStatus } else { solidworksStatus }
    }

    @ViewBuilder private var ansysStatus: some View {
        if let error = ansys.error {
            statusLine(color: .orange, text: engine.t(.errorTitle), detail: error)
        } else if let operation = ansys.operation {
            switch operation {
            case .run: statusLine(color: .green, text: engine.t(.ansysRunning), detail: nil)
            default:
                HStack(spacing: 10) {
                    ProgressView().controlSize(.small)
                    Text(operation == .status ? engine.t(.ansysChecking) : operation == .inspect ? engine.t(.inspecting) : engine.t(.preparing))
                        .font(.system(size: 12, weight: .medium)).lineLimit(2)
                }
            }
        } else if ansys.installed {
            statusLine(color: .green, text: engine.t(.ansysReady), detail: nil)
        } else {
            statusLine(color: .orange, text: engine.t(.ansysNotInstalled), detail: nil)
        }
    }

    @ViewBuilder private var solidworksStatus: some View {
        switch engine.state {
        case .starting(let since):
            TimelineView(.periodic(from: since, by: 1)) { context in
                let seconds = Int(context.date.timeIntervalSince(since))
                HStack(spacing: 10) {
                    ProgressView().controlSize(.small)
                    Text(engine.t(.starting)).font(.system(size: 13, weight: .medium))
                    Text(String(format: "%d:%02d", seconds / 60, seconds % 60))
                        .font(.system(size: 13, weight: .medium).monospacedDigit())
                        .foregroundStyle(.secondary)
                }
            }
        case .running:
            statusLine(color: .green, text: engine.t(.running), detail: engine.t(.quitHint))
        case .ready:
            statusLine(color: .green, text: engine.t(.ready), detail: nil)
        case .setup:
            statusLine(color: .orange, text: engine.t(.setupNeeded), detail: nil)
        case .failed(let message):
            VStack(alignment: .leading, spacing: 8) {
                statusLine(color: .red, text: engine.t(.errorTitle), detail: message)
                Button(engine.t(.reportIssue)) { showReport = true }.controlSize(.small)
            }
        }
    }

    private func statusLine(color: Color, text: String, detail: String?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Circle().fill(color).frame(width: 7, height: 7)
                Text(text).font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
            }
            if let detail {
                Text(detail).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(5)
                    .textSelection(.enabled)
            }
        }
    }

    private var launchButton: some View {
        Group {
            if product == .ansys { ansysLaunchButton } else { solidworksLaunchButton }
        }
    }

    private func launchLabel(_ title: String, symbol: String, product: Product) -> some View {
        HStack(spacing: 10) {
            Image(systemName: symbol)
            Text(title)
        }
        .font(.system(size: 13, weight: .semibold))
        .lineLimit(1).minimumScaleFactor(0.77)
        .padding(.horizontal, 7)
        .frame(maxWidth: .infinity)
        .frame(height: 48)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(product.gradient))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous).strokeBorder(.white.opacity(0.18)))
        .shadow(color: product.tint.opacity(0.28), radius: 8, y: 3)
        .foregroundStyle(product.onTint)
        .contentShape(Rectangle())
    }

    private var solidworksLaunchButton: some View {
        let starting: Bool = { if case .starting = engine.state { return true } else { return false } }()
        let title = engine.state == .running ? engine.t(.bringToFront) : engine.t(.launch)
        return Button {
            switch engine.state {
            case .running: engine.showSolidworks()
            case .setup: showSetup = true
            default: engine.launch()
            }
        } label: {
            launchLabel(title, symbol: engine.state == .running ? "macwindow" : "play.fill", product: .solidworks)
        }
        .buttonStyle(.plain)
        .disabled(engine.blocked || starting)
        .opacity(starting ? 0.55 : 1)
        .keyboardShortcut(.return, modifiers: .command)
        .help(title + "  ⌘↩")
    }

    private var ansysLaunchButton: some View {
        let running = ansys.operation == .run
        let title = ansys.installed ? engine.t(.ansysLaunch) : engine.t(.ansysSetUp)
        return Button {
            if ansys.installed {
                Task { await ansys.perform(.run) }
            } else {
                select(.ansys)
            }
        } label: {
            launchLabel(title, symbol: ansys.installed ? "play.fill" : "arrow.down.circle", product: .ansys)
        }
        .buttonStyle(.plain)
        .disabled(ansys.installed && (ansys.busy || engine.blocked))
        .opacity(running ? 0.55 : 1)
        .keyboardShortcut(.return, modifiers: .command)
        .help(title + "  ⌘↩")
    }

    // MARK: Settings

    private func sectionTitle(_ text: String) -> some View {
        Text(text).font(.system(size: 17, weight: .semibold))
            .accessibilityAddTraits(.isHeader)
    }

    private var settings: some View {
        VStack(alignment: .leading, spacing: 14) {
            sectionTitle("SOLIDWORKS")
            Card(title: engine.t(.graphics), symbol: "cube.transparent") {
                Picker("", selection: $engine.graphics) {
                    ForEach(GraphicsPreset.allCases) { Text(engine.t($0.title)).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                Text(engine.t(engine.graphics.note))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
                Toggle(isOn: $engine.smoothView) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(engine.t(.smoothView)).font(.system(size: 13, weight: .medium))
                        Text(engine.t(.smoothViewNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .disabled(engine.graphics == .compatible)
            }
            Card(title: engine.t(.units), symbol: "ruler") {
                Picker("", selection: $engine.newUnits) {
                    ForEach(NewUnits.allCases) { Text(engine.t($0.title)).tag($0) }
                }
                .labelsHidden()
                .frame(maxWidth: 320, alignment: .leading)
                Text(engine.t(.unitsNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Card(title: engine.t(.swLanguage), symbol: "character.bubble") {
                Picker("", selection: $engine.swLanguage) {
                    Text(engine.t(.swLanguageAutomatic)).tag("auto")
                    ForEach(engine.swLanguageOptions, id: \.self) { Text(swLanguageNames[$0] ?? $0).tag($0) }
                }
                .labelsHidden()
                .frame(maxWidth: 260, alignment: .leading)
                Text(engine.t(.languageUsage)).font(.system(size: 12)).foregroundStyle(.secondary)
            }
            sectionTitle(engine.t(.launcherTools)).padding(.top, 12)
            Card(title: engine.t(.interfaceLanguage), symbol: "globe") {
                Picker("", selection: $engine.languageChoice) {
                    Text(engine.t(.systemLanguage) + " · " + UILanguage.system.nativeName).tag("system")
                    ForEach(UILanguage.allCases) { Text($0.nativeName).tag($0.rawValue) }
                }
                .labelsHidden()
                .frame(maxWidth: 260, alignment: .leading)
            }
            Card(title: engine.t(.updatesTitle), symbol: "arrow.triangle.2.circlepath") {
                Toggle(isOn: $updates.automatic) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(engine.t(.updateAuto)).font(.system(size: 13, weight: .medium))
                        Text(engine.t(.updateAutoNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                HStack(spacing: 8) {
                    Text(verbatim: "v\(Engine.version)").font(.system(size: 12, weight: .medium).monospacedDigit())
                        .foregroundStyle(.secondary)
                    Spacer()
                    if let previous = updates.previous {
                        Button(String(format: engine.t(.updateBack), previous.version)) { confirmGoBack = true }
                            .controlSize(.small)
                            .disabled(engine.installingUpdate)
                    }
                    Button(engine.t(.checkUpdates)) { Task { await updates.check(engine: engine, interactive: true) } }
                        .controlSize(.small)
                        .disabled(updates.checking || engine.installingUpdate)
                }
            }
            Card(title: engine.t(.finder), symbol: "folder") {
                HStack(spacing: 8) {
                    Image(systemName: engine.finderReady ? "checkmark.seal.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(engine.finderReady ? .green : .orange)
                    Text(engine.finderReady ? engine.t(.finderReady) : engine.t(.finderMissing))
                        .font(.system(size: 13, weight: .medium))
                    Spacer()
                    Button(engine.t(.finderRepair)) { Task { await engine.repairFinder() } }
                        .controlSize(.small)
                        .disabled(Engine.reviewBuild)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Label(engine.t(.finderPreviews), systemImage: "eye").font(.system(size: 11))
                    Label(engine.t(.finderDefault), systemImage: "arrow.up.forward.app").font(.system(size: 11))
                }
                .foregroundStyle(.secondary)
            }
        }
    }
}

struct SetupView: View {
    @ObservedObject var engine: Engine
    @Binding var isPresented: Bool
    var didStart: () -> Void = {}
    @State private var importing = false
    @State private var runtime: URL?
    @State private var prefix: URL?
    @State private var error: String?

    var body: some View {
        if engine.state == .setup && !importing {
            InstallSheet(engine: engine, manager: engine.manager, version: .init(year: ProgramConfig.tested),
                         chooseExisting: { importing = true }, didStart: didStart)
        } else {
            importView
        }
    }

    private var importView: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(engine.t(.setupTitle)).font(.title2.bold())
            Text(engine.t(.setupBody)).font(.callout).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            row(engine.t(.runtime), value: runtime) { runtime = choose(directory: false) ?? runtime }
            row(engine.t(.prefix), value: prefix) { prefix = choose(directory: true) ?? prefix }
            if let error { Text(error).foregroundStyle(.red).font(.caption) }
            HStack {
                Spacer()
                Button(engine.t(.cancel)) { isPresented = false }.keyboardShortcut(.cancelAction)
                Button(engine.t(.save)) {
                    guard let runtime, let prefix else { return }
                    do {
                        try engine.saveSetup(runtime: runtime, prefix: prefix)
                        isPresented = false
                    } catch { self.error = error.localizedDescription }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(runtime == nil || prefix == nil)
            }
        }
        .padding(24)
        .frame(width: 520)
        .onAppear {
            let config = engine.readConfig()
            runtime = SetupRuntime.locate(configured: config["runtime_app"] as? String, support: engine.support)
            if let path = config["prefix"] as? String { prefix = URL(fileURLWithPath: path) }
        }
    }

    private func row(_ title: String, value: URL?, action: @escaping () -> Void) -> some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.headline)
                Text(value?.path ?? "—").font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            Button(engine.t(.choose), action: action)
        }
    }

    private func choose(directory: Bool) -> URL? {
        let panel = NSOpenPanel()
        panel.canChooseFiles = !directory
        panel.canChooseDirectories = true
        panel.treatsFilePackagesAsDirectories = false
        if !directory { panel.allowedContentTypes = [.applicationBundle] }
        return panel.runModal() == .OK ? panel.url : nil
    }
}
