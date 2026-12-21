import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The applications the launcher starts. Each has its own colour, pages and launch button.
enum Product: String, CaseIterable, Identifiable {
    case solidworks, ansys

    var id: String { rawValue }
    var name: String { self == .solidworks ? "SOLIDWORKS" : "ANSYS" }
    var symbol: String { self == .solidworks ? "cube.fill" : "waveform.path" }
    var pages: [Page] { self == .solidworks ? [.recent, .tables, .programs, .settings] : [.ansys, .settings] }
    var tint: Color { self == .solidworks ? coral : amber }
    /// Text and symbols drawn on the tint: white on red, black on amber.
    var onTint: Color { self == .solidworks ? .white : .black }
    var gradient: LinearGradient {
        self == .solidworks
            ? LinearGradient(colors: [Color(red: 0.90, green: 0.17, blue: 0.22), accentDeep], startPoint: .topLeading, endPoint: .bottomTrailing)
            : LinearGradient(colors: [Color(red: 1.0, green: 0.80, blue: 0.32), Color(red: 0.95, green: 0.60, blue: 0.10)],
                             startPoint: .topLeading, endPoint: .bottomTrailing)
    }
}

/// Two segments at the top of the sidebar. A dot marks an application that is running.
struct ProductSwitcher: View {
    @Binding var product: Product
    let label: String
    let hint: String
    var running: Set<Product> = []
    @Namespace private var pill

    var body: some View {
        HStack(spacing: 3) {
            ForEach(Product.allCases) { item in
                let selected = item == product
                Button { product = item } label: {
                    HStack(spacing: 6) {
                        Image(systemName: item.symbol)
                            .font(.system(size: 11, weight: .bold))
                            .foregroundStyle(selected ? item.onTint : item.tint)
                        Text(verbatim: item.name)
                            .font(.system(size: 11.5, weight: .semibold))
                            .lineLimit(1).minimumScaleFactor(0.8)
                        if running.contains(item) {
                            Circle().fill(selected ? item.onTint.opacity(0.75) : .green).frame(width: 5, height: 5)
                        }
                    }
                    .foregroundStyle(selected ? item.onTint : Color(white: 0.74))
                    .frame(maxWidth: .infinity)
                    .frame(height: 28)
                    .background {
                        if selected {
                            RoundedRectangle(cornerRadius: 8, style: .continuous)
                                .fill(item.gradient)
                                .shadow(color: item.tint.opacity(0.35), radius: 5, y: 2)
                                .matchedGeometryEffect(id: "selection", in: pill)
                        }
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(SurfaceButton())
                // ⌃⇥ goes to the other application.
                .keyboardShortcut(selected ? nil : KeyboardShortcut(.tab, modifiers: .control))
                .accessibilityLabel(item.name)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
        .padding(3)
        .background(.black.opacity(0.24), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous).strokeBorder(.white.opacity(0.08)))
        .help(hint)
        .accessibilityElement(children: .contain)
        .accessibilityLabel(label)
    }
}

/// The ANSYS tile used where SOLIDWORKS shows the app icon. Not the vendor's logo.
struct AnsysMark: View {
    var size: CGFloat = 40

    var body: some View {
        Image(systemName: "waveform.path")
            .font(.system(size: size * 0.48, weight: .bold))
            .foregroundStyle(.black.opacity(0.82))
            .frame(width: size, height: size)
            .background(Product.ansys.gradient, in: RoundedRectangle(cornerRadius: size * 0.24, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: size * 0.24, style: .continuous).strokeBorder(.white.opacity(0.25)))
            .accessibilityHidden(true)
    }
}

/// The ANSYS Student workspace: media, installation and Workbench in three steps.
/// It drives `AnsysManager` exactly as the Programs card did before.
struct AnsysWorkspace: View {
    @ObservedObject var engine: Engine
    @ObservedObject var manager: AnsysManager
    @ObservedObject var programs: ProgramManager

    private var updating: Bool { engine.installingUpdate || programs.work != nil }
    private var disabled: Bool { manager.busy || updating }

    /// 1 media, 2 install, 3 launch.
    private var stage: Int { manager.installed ? 3 : manager.archive != nil ? 2 : 1 }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                hero
                languagePicker
                activity
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .top, spacing: 12) { steps }
                    VStack(alignment: .leading, spacing: 10) { steps }
                }
                if let available = manager.inventory?.available, let required = manager.inventory?.required {
                    space(available: available, required: required)
                }
                if manager.canProbe && !manager.canInstall { wizardCheck }
                footer
            }
            .frame(maxWidth: 860, alignment: .leading)
            .padding(.bottom, 20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .scrollIndicators(.never)
    }

    // MARK: Parts

    /// The language of the installer and of Workbench; "As the system" leaves it to macOS.
    private var languagePicker: some View {
        HStack(spacing: 8) {
            Image(systemName: "globe").foregroundStyle(.secondary).accessibilityHidden(true)
            Picker(selection: $manager.language) {
                Text(verbatim: "System · Система").tag("")
                ForEach(AnsysManager.languages, id: \.id) { Text(verbatim: $0.name).tag($0.id) }
            } label: { Text(verbatim: "Language · Язык") }
            .labelsHidden()
            .fixedSize()
            .disabled(disabled)
            .accessibilityLabel(Text(verbatim: "Language"))
        }
    }

    private var hero: some View {
        HStack(alignment: .center, spacing: 16) {
            AnsysMark(size: 64)
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 8) {
                    Text(verbatim: "ANSYS")
                        .font(.system(size: 25, weight: .semibold))
                        .lineLimit(1).minimumScaleFactor(0.75)
                        .accessibilityAddTraits(.isHeader)
                    Tag("Beta").foregroundStyle(amber)
                }
                Group {
                    if manager.operation == .run {
                        Label(engine.t(.workbenchSession), systemImage: "circle.fill").foregroundStyle(.green)
                    } else if manager.installed {
                        Label(engine.t(.ansysReady), systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                    } else if let archive = manager.archive {
                        Label(archive.lastPathComponent, systemImage: "doc.zipper").help(archive.path)
                    } else {
                        Text(engine.t(.stepMediaNote))
                    }
                }
                .font(.system(size: 13))
                .foregroundStyle(.secondary)
                .lineLimit(1).truncationMode(.middle)
                .labelStyle(.titleAndIcon)
            }
            Spacer(minLength: 12)
        }
        .padding(18)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LinearGradient(colors: [amber.opacity(0.14), .white.opacity(0.035)], startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 16, style: .continuous).strokeBorder(amber.opacity(0.22)))
    }

    @ViewBuilder private var activity: some View {
        if let error = manager.error {
            banner(error, symbol: "exclamationmark.triangle.fill", color: .orange, progress: false)
        } else if let operation = manager.operation, operation != .status, operation != .run {
            banner(operation == .inspect ? engine.t(.inspecting) : engine.t(.preparing), symbol: nil, color: amber, progress: true)
        } else if manager.finished == .install {
            banner(engine.t(.installerClosed), symbol: "checkmark.circle.fill", color: .green, progress: false)
        }
    }

    private func banner(_ text: String, symbol: String?, color: Color, progress: Bool) -> some View {
        HStack(spacing: 10) {
            if progress {
                ProgressView().controlSize(.small)
            } else if let symbol {
                Image(systemName: symbol).foregroundStyle(color)
            }
            Text(text).font(.system(size: 12.5, weight: .medium)).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14).padding(.vertical, 11)
        .background(color.opacity(0.10), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous).strokeBorder(color.opacity(0.22)))
    }

    @ViewBuilder private var steps: some View {
        step(1, engine.t(.stepMedia), note: engine.t(.stepMediaNote)) {
            action(engine.t(.chooseZip), icon: "folder", primary: stage == 1, perform: selectArchive)
                .disabled(disabled)
        }
        step(2, engine.t(.stepInstall), note: engine.t(.stepInstallNote)) {
            action(engine.t(.installAnsys), icon: "arrow.down.circle", primary: stage == 2 && manager.canInstall) {
                Task { await manager.perform(.install) }
            }
            .disabled(disabled || !manager.canInstall)
        }
        step(3, engine.t(.stepLaunch), note: engine.t(.stepLaunchNote)) {
            action(engine.t(.ansysLaunch), icon: "play.fill", primary: stage == 3) {
                Task { await manager.perform(.run) }
            }
            .disabled(disabled || !manager.installed)
        }
    }

    private func step<Action: View>(_ number: Int, _ title: String, note: String, @ViewBuilder action: () -> Action) -> some View {
        let done = number < stage, now = number == stage
        return VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                ZStack {
                    Circle().fill(now ? amber : done ? Color.green.opacity(0.22) : .white.opacity(0.08))
                    if done {
                        Image(systemName: "checkmark").font(.system(size: 11, weight: .bold)).foregroundStyle(.green)
                    } else {
                        Text(verbatim: "\(number)").font(.system(size: 12, weight: .bold, design: .rounded))
                            .foregroundStyle(now ? Color.black : Color.secondary)
                    }
                }
                .frame(width: 26, height: 26)
                .accessibilityHidden(true)
                Text(title).font(.system(size: 14, weight: .semibold)).lineLimit(1).minimumScaleFactor(0.85)
                Spacer(minLength: 0)
                if done {
                    Text(engine.t(.stepDone)).font(.system(size: 11, weight: .medium)).foregroundStyle(.green)
                }
            }
            Text(note).font(.system(size: 12)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .topLeading)
            Spacer(minLength: 0)
            action()
        }
        .padding(14)
        .frame(minWidth: 190, maxWidth: .infinity, minHeight: 150, alignment: .topLeading)
        .background(.white.opacity(now ? 0.06 : 0.035), in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(now ? amber.opacity(0.45) : .white.opacity(0.08)))
        .accessibilityElement(children: .contain)
        .accessibilityLabel("\(number). \(title)")
    }

    private func action(_ label: String, icon: String, primary: Bool, perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            Label(label, systemImage: icon)
                .font(.system(size: 12, weight: .semibold))
                .lineLimit(1).minimumScaleFactor(0.8)
                .foregroundStyle(primary ? Color.black : Color.white)
                .padding(.horizontal, 12).frame(height: 32)
                .frame(maxWidth: .infinity)
                .background(primary ? AnyShapeStyle(Product.ansys.gradient) : AnyShapeStyle(Color.white.opacity(0.09)),
                            in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                .contentShape(Rectangle())
        }
        .buttonStyle(SurfaceButton())
    }

    private func space(available: Int64, required: Int64) -> some View {
        let fits = available >= required
        let a = Self.gigabytes(available), r = Self.gigabytes(required)
        let fraction = Double(required) / Double(max(available, required, 1))
        return Card(title: engine.t(.diskSpace), symbol: "externaldrive") {
            GeometryReader { geometry in
                ZStack(alignment: .leading) {
                    Capsule().fill(.white.opacity(0.08))
                    Capsule().fill(fits ? AnyShapeStyle(Product.ansys.gradient) : AnyShapeStyle(Color.orange))
                        .frame(width: max(8, geometry.size.width * fraction))
                }
            }
            .frame(height: 8)
            .accessibilityHidden(true)
            Label(String(format: engine.t(fits ? WorkspaceKey.spaceEnough : WorkspaceKey.spaceShort), a, r),
                  systemImage: fits ? "checkmark.circle" : "exclamationmark.triangle")
                .font(.system(size: 12))
                .foregroundStyle(fits ? Color.secondary : Color.orange)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var wizardCheck: some View {
        HStack(spacing: 14) {
            Text(engine.t(.checkWizardNote)).font(.system(size: 12)).foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 8)
            Button(engine.t(.checkWizard)) { Task { await manager.perform(.probe) } }
                .disabled(disabled)
        }
        .padding(14)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 16) {
                Label(engine.t(.separatePrefix), systemImage: "shippingbox")
                Button {
                    try? FileManager.default.createDirectory(at: manager.root, withIntermediateDirectories: true)
                    NSWorkspace.shared.open(manager.root)
                } label: {
                    Label(engine.t(.ansysLogs), systemImage: "doc.text.magnifyingglass")
                }
                .buttonStyle(.plain)
                .help(engine.t(.ansysLogs))
            }
            .font(.system(size: 12, weight: .medium))
            .foregroundStyle(.secondary)
            Label(engine.t(.betaNote), systemImage: "exclamationmark.triangle")
                .font(.system(size: 11.5))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.top, 4)
    }

    private func selectArchive() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.zip]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if let archive = manager.archive { panel.directoryURL = archive.deletingLastPathComponent() }
        panel.begin { response in
            guard response == .OK, let url = panel.url else { return }
            Task { await manager.choose(url) }
        }
    }

    private static func gigabytes(_ bytes: Int64) -> String {
        (Double(bytes) / 1_000_000_000).formatted(.number.precision(.fractionLength(1)))
    }
}
