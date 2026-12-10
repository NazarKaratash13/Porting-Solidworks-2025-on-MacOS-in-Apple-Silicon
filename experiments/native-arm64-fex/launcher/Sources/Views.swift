import AppKit
import SwiftUI

private let accent = Color(red: 0.86, green: 0.11, blue: 0.16)
private let accentDeep = Color(red: 0.55, green: 0.04, blue: 0.10)

struct LauncherView: View {
    @ObservedObject var engine: Engine
    @State private var showSetup = false
    @State private var showActivity = false
    @State private var confirmUpdate = false
    @State private var confirmReport = false
    @StateObject private var updates = LauncherUpdates()


    var body: some View {
        HStack(spacing: 0) {
            hero
                .frame(width: 340)
            settings
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(width: 860, height: 540)
        .background(background)
        .preferredColorScheme(.dark)
        .environment(\.locale, Locale(identifier: engine.language.rawValue))
        .sheet(isPresented: $showSetup) { SetupView(engine: engine, isPresented: $showSetup) }
        .sheet(isPresented: $showActivity) { ActivityView(engine: engine) }
        .onAppear { if engine.state == .setup { showSetup = true } }
        .task { await updates.schedule(engine: engine) }
        .confirmationDialog(engine.t(.reportIssue), isPresented: $confirmReport) {
            Button(engine.t(.openGitHub)) {
                let report = LauncherReport.issue(version: Engine.version,
                                                  os: ProcessInfo.processInfo.operatingSystemVersion,
                                                  exitStatus: engine.lastExitStatus)
                NSWorkspace.shared.open(report)
            }
            Button(engine.t(.cancel), role: .cancel) {}
        } message: { Text(engine.t(.reportNote)) }
        .confirmationDialog(engine.t(.installUpdate), isPresented: $confirmUpdate) {
            Button(engine.t(.installUpdate)) { Task { await updates.install(engine: engine) } }
            Button(engine.t(.cancel), role: .cancel) {}
        } message: {
            Text("v\(Engine.version) → v\(updates.release?.version ?? "")\n" + engine.t(.installNote))
        }
        .alert(engine.alert == nil ? engine.t(.checkUpdates) : engine.t(.errorTitle),
               isPresented: Binding(get: { engine.alert != nil || engine.notice != nil },
                                    set: { if !$0 { engine.alert = nil; engine.notice = nil } })) {
            Button(engine.t(.ok)) { engine.alert = nil; engine.notice = nil }
        } message: { Text(engine.alert ?? engine.notice ?? "") }
    }

    private var background: some View {
        ZStack {
            LinearGradient(colors: [Color(white: 0.07), Color(white: 0.11)], startPoint: .top, endPoint: .bottom)
            RadialGradient(colors: [accent.opacity(0.45), .clear], center: .init(x: 0.08, y: 0.0),
                           startRadius: 10, endRadius: 520)
            RadialGradient(colors: [Color(red: 0.2, green: 0.35, blue: 0.9).opacity(0.18), .clear],
                           center: .init(x: 0.95, y: 1.0), startRadius: 10, endRadius: 480)
        }
        .ignoresSafeArea()
    }

    // MARK: Hero

    private var hero: some View {
        VStack(alignment: .leading, spacing: 0) {
            Spacer().frame(height: 46)
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 112, height: 112)
                .shadow(color: accent.opacity(0.55), radius: 26, y: 8)
            Text("SOLIDWORKS 2025")
                .font(.system(size: 30, weight: .bold, design: .rounded))
                .padding(.top, 18)
            Text(engine.t(.subtitle))
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(.secondary)
            HStack(spacing: 6) {
                chip("v\(Engine.version)")
                chip("Metal")
                chip("ARM64 · FEX")
            }
            .padding(.top, 12)
            Spacer()
            status
                .padding(.bottom, 14)
            launchButton
            // Long translations fall back to icons with tooltips instead of wrapping.
            ViewThatFits(in: .horizontal) {
                footer(labels: true)
                footer(labels: false)
            }
            .padding(.top, 12)
            Text(engine.t(.keepLauncher))
                .font(.system(size: 10))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 7)
                .padding(.bottom, 15)
        }
        .padding(.horizontal, 32)
    }

    private func chip(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold, design: .rounded))
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(Capsule().fill(.white.opacity(0.09)))
            .overlay(Capsule().strokeBorder(.white.opacity(0.12)))
    }

    private func footer(labels: Bool) -> some View {
        HStack(spacing: labels ? 14 : 18) {
            footerButton(engine.t(.openLogs), symbol: "doc.text.magnifyingglass", label: labels) {
                try? FileManager.default.createDirectory(at: engine.logs, withIntermediateDirectories: true)
                NSWorkspace.shared.open(engine.logs)
            }
            Menu {
                if let release = updates.release {
                    Button(engine.t(.installUpdate) + " · v" + release.version) { confirmUpdate = true }
                        .disabled(engine.installingUpdate)
                }
                Button(engine.t(.checkUpdates)) { Task { await updates.check(engine: engine, interactive: true) } }
                    .disabled(updates.checking)
                Button(engine.t(.releaseNotes)) { NSWorkspace.shared.open(Engine.releaseURL) }
                Divider()
                Button(engine.t(.activity)) { showActivity = true }
                Button(engine.t(.reportIssue)) { confirmReport = true }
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
            .help(engine.t(.launcherTools))
            if engine.state != .setup && !engine.isBusy {
                footerButton(engine.t(.settings), symbol: "folder.badge.gearshape", label: labels) { showSetup = true }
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
        .help(title)
    }

    @ViewBuilder private var status: some View {
        if engine.installingUpdate {
            HStack(spacing: 10) {
                ProgressView().controlSize(.small)
                Text(engine.t(.preparingUpdate)).font(.system(size: 13, weight: .medium))
            }
        } else {
            sessionStatus
        }
    }

    @ViewBuilder private var sessionStatus: some View {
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
            statusLine(color: .red, text: engine.t(.errorTitle), detail: message)
        }
    }

    private func statusLine(color: Color, text: String, detail: String?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Circle().fill(color).frame(width: 8, height: 8).shadow(color: color, radius: 4)
                Text(text).font(.system(size: 13, weight: .semibold))
            }
            if let detail {
                Text(detail).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(5)
                    .textSelection(.enabled)
            }
        }
    }

    private var launchButton: some View {
        Button {
            switch engine.state {
            case .running: engine.showSolidworks()
            case .setup: showSetup = true
            default: engine.launch()
            }
        } label: {
            HStack(spacing: 10) {
                Image(systemName: engine.state == .running ? "macwindow" : "play.fill")
                Text(engine.state == .running ? engine.t(.bringToFront) : engine.t(.launch))
            }
            .font(.system(size: 16, weight: .semibold))
            .frame(maxWidth: .infinity)
            .frame(height: 48)
            .background(
                RoundedRectangle(cornerRadius: 14, style: .continuous)
                    .fill(LinearGradient(colors: [accent, accentDeep], startPoint: .top, endPoint: .bottom))
            )
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.18)))
            .shadow(color: accent.opacity(0.45), radius: 16, y: 6)
            .foregroundStyle(.white)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(engine.installingUpdate || { if case .starting = engine.state { return true } else { return false } }())
        .opacity({ if case .starting = engine.state { return 0.55 } else { return 1 } }())
        .keyboardShortcut(.defaultAction)
    }

    // MARK: Settings

    private var settings: some View {
        VStack(alignment: .leading, spacing: 14) {
            Spacer().frame(height: 34)
            card(title: engine.t(.graphics), symbol: "cube.transparent") {
                Picker("", selection: $engine.graphics) {
                    ForEach(GraphicsPreset.allCases) { Text(engine.t($0.title)).tag($0) }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                Text(engine.t(engine.graphics.note))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            card(title: engine.t(.swLanguage), symbol: "character.bubble") {
                Picker("", selection: $engine.swLanguage) {
                    Text(engine.t(.swLanguageAutomatic)).tag("auto")
                    ForEach(engine.swLanguageOptions, id: \.self) { Text(swLanguageNames[$0] ?? $0).tag($0) }
                }
                .labelsHidden()
                .frame(maxWidth: 260, alignment: .leading)
                Text(engine.t(.languageUsage)).font(.system(size: 12)).foregroundStyle(.secondary)
            }
            card(title: engine.t(.interfaceLanguage), symbol: "globe") {
                Picker("", selection: $engine.languageChoice) {
                    Text(engine.t(.systemLanguage) + " · " + UILanguage.system.nativeName).tag("system")
                    ForEach(UILanguage.allCases) { Text($0.nativeName).tag($0.rawValue) }
                }
                .labelsHidden()
                .frame(maxWidth: 260, alignment: .leading)
            }
            card(title: engine.t(.finder), symbol: "folder") {
                HStack(spacing: 8) {
                    Image(systemName: engine.finderReady ? "checkmark.seal.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(engine.finderReady ? .green : .orange)
                    Text(engine.finderReady ? engine.t(.finderReady) : engine.t(.finderMissing))
                        .font(.system(size: 13, weight: .medium))
                    Spacer()
                    Button(engine.t(.finderRepair)) { Task { await engine.repairFinder() } }
                        .controlSize(.small)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Label(engine.t(.finderPreviews), systemImage: "eye").font(.system(size: 11))
                    Label(engine.t(.finderDefault), systemImage: "arrow.up.forward.app").font(.system(size: 11))
                }
                .foregroundStyle(.secondary)
            }
            Spacer()
        }
        .padding(.trailing, 28)
        .padding(.leading, 6)
    }

    private func card<Content: View>(title: String, symbol: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(title, systemImage: symbol)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(.secondary)
                .textCase(.uppercase)
            content()
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 14, style: .continuous).fill(.white.opacity(0.06)))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.09)))
    }
}

struct SetupView: View {
    @ObservedObject var engine: Engine
    @Binding var isPresented: Bool
    @State private var runtime: URL?
    @State private var prefix: URL?
    @State private var error: String?

    var body: some View {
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
            if let config = engine.loadConfig() {
                runtime = URL(fileURLWithPath: config["runtime_app"] as! String)
                prefix = URL(fileURLWithPath: config["prefix"] as! String)
            }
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
