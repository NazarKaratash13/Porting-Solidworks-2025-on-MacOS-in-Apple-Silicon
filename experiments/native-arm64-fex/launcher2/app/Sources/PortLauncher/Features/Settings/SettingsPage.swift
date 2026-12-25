import AppKit
import PortKit
import SwiftUI

/// Settings: the launcher on the left, the chosen program on the right (built from the catalog's setting specs),
/// then quick launch, updates, Finder, the port's files and support.
struct SettingsPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    private let gutter: CGFloat = Space.xxl + Space.s

    var body: some View {
        PageScaffold(title: t("page.settings")) {
            Button { model.go(.shortcuts) } label: { IconLabel(title: t("page.shortcuts"), systemImage: "keyboard") }
                .buttonStyle(.port(.secondary, .small))
        } content: {
            VStack(alignment: .leading, spacing: Space.xxl) {
                HStack(alignment: .top, spacing: gutter) {
                    LauncherColumn().frame(maxWidth: .infinity)
                    ProgramColumn().frame(maxWidth: .infinity)
                }
                QuickLaunchRow()
                HStack(alignment: .top, spacing: gutter) {
                    UpdatesColumn().frame(maxWidth: .infinity)
                    VStack(spacing: Space.xxl) {
                        FinderColumn()
                        SupportColumn()
                    }
                    .frame(maxWidth: .infinity)
                }
                PortFilesSection()
                SettingsFooter()
            }
        }
    }
}

/// A titled group of settings rows.
struct SettingsGroup<Content: View>: View {
    let title: String
    var trailing: AnyView?
    @ViewBuilder var content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                SectionHeader(title: title)
                if let trailing { trailing }
            }
            Hairline()
            content()
        }
    }
}

// MARK: Launcher

struct LauncherColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let launcher = model.settings.launcher
        SettingsGroup(title: t("settings.launcher")) {
            if let product = model.focusProduct, !model.programs(of: product.id).isEmpty {
                SettingsRow(title: t("settings.default_version")) {
                    PortPicker(options: model.programs(of: product.id).map(\.id),
                               selection: Binding(get: { model.defaultProgram(of: product.id)?.id ?? "" },
                                                  set: { id in model.programs(of: product.id).first { $0.id == id }.map(model.setDefault) }),
                               title: { id in model.programs(of: product.id).first { $0.id == id }?.versionLabel ?? id })
                }
            }
            SettingsRow(title: t("settings.language")) {
                PortPicker(options: ["auto"] + t.languages.map(\.id),
                           selection: Binding(get: { launcher.language }, set: { model.setLanguage($0) }),
                           title: languageTitle)
            }
            SettingsRow(title: t("settings.appearance")) {
                PortSegmented(options: ["auto", "light", "dark"],
                              selection: Binding(get: { launcher.appearance }, set: { model.setAppearance($0) }),
                              title: { t("theme.\($0)") }, width: 214)
            }
            SettingsRow(title: t("settings.check_updates"), detail: t("settings.check_updates.detail")) {
                Toggle("", isOn: Binding(get: { launcher.checkUpdates },
                                         set: { model.update(["launcher": ["check_updates": $0]]) }))
                    .toggleStyle(PortSwitchStyle()).labelsHidden()
            }
            if model.env.reportDSN != nil {
                SettingsRow(title: t("settings.reports"), detail: t("settings.reports.detail")) {
                    PortSegmented(options: ["ask", "always", "never"],
                                  selection: Binding(get: { launcher.reports ?? "ask" },
                                                     set: { model.update(["launcher": ["reports": $0]]) }),
                                  title: { t("settings.reports.\($0)") }, width: 260)
                }
            }
            SettingsRow(title: t("settings.finder_thumbnails"), showsDivider: true) {
                Toggle("", isOn: Binding(get: { launcher.finderIntegration },
                                         set: { model.update(["launcher": ["finder_integration": $0]]) }))
                    .toggleStyle(PortSwitchStyle()).labelsHidden()
            }
        }
    }

    private func languageTitle(_ id: String) -> String {
        if id == "auto" { return t("settings.language.auto") }
        return t.languages.first { $0.id == id }?.name ?? id
    }
}

// MARK: Program

/// The settings of one program, from its product's specs in the catalog: a new setting is a catalog entry and
/// two strings, no Swift.
struct ProgramColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var languages: [String: [String]] = [:]

    private var program: Program? {
        if let id = model.settingsProgramID, let p = model.programList.programs.first(where: { $0.id == id }) { return p }
        return model.focusProduct.flatMap { model.defaultProgram(of: $0.id) } ?? model.programList.programs.first
    }

    var body: some View {
        if let program, let product = model.product(program.product) {
            let values = model.settingValues(of: program)
            SettingsGroup(title: model.title(of: program), trailing: switcher(current: program)) {
                ForEach(product.settings) { spec in
                    row(spec, program: program, product: product, values: values)
                }
            }
            .task(id: program.id) {
                if languages[program.id] == nil { languages[program.id] = CoreAPI.installedLanguages(program: program.id) }
            }
        } else {
            SettingsGroup(title: t("settings.program")) {
                Text(t("settings.no_program")).font(Typography.body).foregroundStyle(Palette.sub).padding(.vertical, Space.l)
            }
        }
    }

    private func switcher(current: Program) -> AnyView? {
        guard model.programList.programs.count > 1 else { return nil }
        return AnyView(
            Menu {
                ForEach(model.programList.programs) { p in
                    Button(model.title(of: p)) { model.settingsProgramID = p.id }
                }
            } label: {
                Text(t("settings.other_program")).font(Typography.caption)
            }
            .menuStyle(.button).buttonStyle(.plain).foregroundStyle(Palette.sub).fixedSize()
        )
    }

    @ViewBuilder
    private func row(_ spec: SettingSpec, program: Program, product: Product, values: [String: JSONValue]) -> some View {
        let args: [String: Any] = ["product": product.name]
        let title = t.first(["setting.\(product.id).\(spec.id)", "setting.\(spec.id)"], args)
        let detail = t.optional("setting.\(product.id).\(spec.id).detail", args) ?? t.optional("setting.\(spec.id).detail", args)
        let disabled = spec.isDisabled(by: values)
        SettingsRow(title: title, detail: disabled ? t.optional("setting.\(spec.id).disabled", args) ?? detail : detail) {
            switch spec.kind {
            case "toggle":
                Toggle("", isOn: Binding(get: { values[spec.id]?.bool ?? false },
                                         set: { model.setSetting(program, spec.id, .bool($0)) }))
                    .toggleStyle(PortSwitchStyle()).labelsHidden()
            default:
                let options = spec.source == "installed_languages"
                    ? ["auto"] + (languages[program.id] ?? [])
                    : spec.options
                PortPicker(options: options,
                           selection: Binding(get: { values[spec.id]?.string ?? spec.default.string ?? "" },
                                              set: { model.setSetting(program, spec.id, .string($0)) }),
                           title: { optionTitle(spec, $0, product: product) })
            }
        }
        .disabled(disabled)
        .opacity(disabled ? 0.55 : 1)
    }

    private func optionTitle(_ spec: SettingSpec, _ option: String, product: Product) -> String {
        if spec.source == "installed_languages" || spec.id == "language" {
            if option == "auto" { return t(spec.source == "installed_languages" ? "setting.language.auto" : "setting.language.system") }
            let id = Self.languageIDs[option] ?? option
            return t.locale.localizedString(forIdentifier: id)?.capitalized(with: t.locale) ?? option
        }
        return t.first(["setting.\(product.id).\(spec.id).\(option)", "setting.\(spec.id).\(option)"])
    }

    /// Folder names of SOLIDWORKS's `lang` folder → language ids (the names come from the system in the
    /// launcher's language, so no strings are needed).
    static let languageIDs: [String: String] = [
        "english": "en", "russian": "ru", "german": "de", "french": "fr", "italian": "it", "japanese": "ja",
        "korean": "ko", "polish": "pl", "portuguese-brazilian": "pt-BR", "spanish": "es", "turkish": "tr",
        "czech": "cs", "chinese-simplified": "zh-Hans", "chinese": "zh-Hant",
    ]
}

// MARK: Quick launch

/// Shown only with an engine that can prepare programs.
struct QuickLaunchRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        if model.engine.capabilities.prepares, let program = model.focusProduct.flatMap({ model.defaultProgram(of: $0.id) }),
           program.product == "solidworks" {
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: Space.xs + 2) {
                    Text(t("settings.quick_launch")).font(Typography.sectionTitle).foregroundStyle(Palette.ink)
                    Text(t("settings.quick_launch.detail", ["program": model.title(of: program)]))
                        .font(Typography.caption).foregroundStyle(Palette.sub)
                }
                Spacer()
                Button(t("settings.prepare")) {
                    model.modal = .prepare(program)
                }
                .buttonStyle(.secondary)
            }
        }
    }
}

// MARK: Updates

struct UpdatesColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var previous: [String] = []

    var body: some View {
        let f = Formats(t: t)
        SettingsGroup(title: t("settings.updates")) {
            SettingsRow(title: t("app.launcher_version", ["version": model.env.appVersion]), detail: statusLine(f)) {
                UpdateButton(compact: true)
            }
            SettingsRow(title: t("settings.channel"), detail: t("settings.channel.detail")) {
                PortPicker(options: ["stable", "beta"],
                           selection: Binding(get: { model.settings.launcher.channel },
                                              set: { model.update(["launcher": ["channel": $0]]) }),
                           title: { t("settings.channel.\($0)") }, width: 150)
            }
            SettingsRow(title: t("menu.whats_new")) {
                Button(t("action.show")) { model.modal = .whatsNew }.buttonStyle(.port(.secondary, .small))
            }
            if let version = previous.last {
                SettingsRow(title: t("settings.rollback", ["version": version]), detail: t("settings.rollback.detail")) {
                    Button(t("settings.rollback.action")) { model.modal = .rollback(version) }.buttonStyle(.port(.secondary, .small))
                }
            }
        }
        .task {
            #if PORT_BACKEND
            if let native = model.engine as? NativeEngine {
                previous = native.backend.previousVersion.map { [$0] } ?? []
                return
            }
            #endif
            previous = CoreAPI.previousVersions()
        }
    }

    private func statusLine(_ f: Formats) -> String {
        switch model.updates.state {
        case .available(let r), .ready(let r): return t("update.available", ["version": r.version])
        case .failed(let code): return t.optional("update.failed.\(code)") ?? t("update.failed")
        case .disabled: return t("update.disabled")
        case .downloading(let p): return t("update.downloading", ["percent": Int(p * 100)])
        default:
            if let last = model.updates.lastCheck {
                return Calendar.current.isDateInToday(last)
                    ? t("update.checked_today", ["time": last.formatted(.dateTime.hour().minute().locale(t.locale))])
                    : t("update.checked", ["date": f.listDate(last)])
            }
            return t("settings.check_updates.detail")
        }
    }
}

// MARK: Finder

struct FinderColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let status = model.finderStatus
        SettingsGroup(title: "Finder") {
            SettingsRow(title: status.ok ? t("finder.ok") : t("finder.other_app", ["app": status.handler ?? "—"]),
                        detail: status.ok ? t("finder.ok.detail") : t("finder.other_app.detail")) {
                Button(t("finder.repair")) { model.repairFinder() }.buttonStyle(.port(.secondary, .small))
            }
        }
    }
}

// MARK: Support

struct SupportColumn: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        SettingsGroup(title: t("settings.support")) {
            // In some languages the three do not fit in one row.
            ViewThatFits(in: .horizontal) {
                HStack(spacing: Space.s) { logs; activity; report }
                VStack(alignment: .leading, spacing: Space.s) {
                    HStack(spacing: Space.s) { logs; activity }
                    report
                }
            }
            .buttonStyle(.port(.secondary, .small))
            .padding(.vertical, Space.m)
        }
    }

    private var logs: some View {
        Button { model.openLogs() } label: { IconLabel(title: t("support.logs"), systemImage: "doc.text.magnifyingglass") }
    }

    private var activity: some View {
        Button { model.modal = .activity(product: model.focusProduct?.id ?? "solidworks") } label: {
            IconLabel(title: t("support.activity_short"), systemImage: "square.grid.3x3.fill")
        }
    }

    private var report: some View {
        Button { model.modal = .report } label: { IconLabel(title: t("support.report"), systemImage: "exclamationmark.bubble") }
    }
}

// MARK: Port files

/// Where the port keeps its parts and how big they are (0.7.x "Port files").
struct PortFilesSection: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    struct Item: Identifiable {
        let id: String
        let title: String
        let path: String
        /// The folder's name in a new place; nil for what config.json does not name (ANSYS Student).
        var name: String?
    }

    private var items: [Item] {
        var list: [Item] = []
        if let runtime = model.programList.runtimeApp { list.append(Item(id: "runtime", title: t("files.port.runtime"), path: runtime,
                                                                              name: (runtime as NSString).lastPathComponent)) }
        for program in model.programList.programs {
            if let prefix = program.prefix, !list.contains(where: { $0.path == prefix }) {
                list.append(Item(id: program.id, title: t("files.port.program", ["program": model.title(of: program)]), path: prefix,
                                 name: program.source == "legacy" ? model.title(of: program) : nil))
            }
        }
        if let workspace = model.programList.workspace {
            list.append(Item(id: "workspace", title: t("files.port.workspace", ["drive": "W:"]), path: workspace,
                             name: (workspace as NSString).lastPathComponent))
        }
        return list
    }

    var body: some View {
        let f = Formats(t: t)
        SettingsGroup(title: t("settings.port_files")) {
            ForEach(items) { item in
                HStack(spacing: Space.l) {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(item.title).font(Typography.label).foregroundStyle(Palette.ink)
                        Text(abbreviate(item.path)).font(Typography.small).foregroundStyle(Palette.sub)
                            .lineLimit(1).truncationMode(.middle).help(item.path)
                    }
                    Spacer()
                    sizeView(item.path, f)
                    if model.engine.capabilities.movesFiles, let name = item.name {
                        Button(t("action.move")) { model.mover.choose([MoveItem(path: item.path, name: name)]) }
                            .buttonStyle(.port(.secondary, .small)).disabled(model.mover.isMoving)
                    }
                    IconButton(systemImage: "magnifyingglass", help: t("action.reveal"), size: 28) { SystemServices.reveal([item.path]) }
                }
                .frame(minHeight: Metrics.settingsRowHeight + 8)
                .onAppear { model.measure(item.path) }
                Hairline()
            }
            ForEach(model.mover.kept) { kept in
                KeptFolderRow(kept: kept)
                Hairline()
            }
            HStack {
                Text(t("files.port.note")).font(Typography.small).foregroundStyle(Palette.sub)
                Spacer()
                if model.mover.isMoving {
                    Button(t("move.show")) { model.modal = .moveFiles }.buttonStyle(.port(.secondary, .small))
                } else if model.engine.capabilities.movesFiles, !everything.isEmpty {
                    Button(t("files.port.move_all")) { model.mover.choose(everything) }.buttonStyle(.port(.secondary, .small))
                }
            }
            .padding(.top, Space.m)
        }
    }

    /// The programs and the Wine runtime. The documents stay: they are the user's own folder.
    private var everything: [MoveItem] {
        var taken: Set<String> = []
        return items.filter { $0.id != "workspace" }.compactMap { item in
            guard let first = item.name else { return nil }
            var name = first, number = 2
            while !taken.insert(name).inserted {
                name = "\(first) (\(number))"
                number += 1
            }
            return MoveItem(path: item.path, name: name)
        }
    }

    @ViewBuilder private func sizeView(_ path: String, _ f: Formats) -> some View {
        if let size = model.folderSizes[path], size > 0 {
            Text(f.bytes(size)).font(.system(size: 13, weight: .medium).monospacedDigit()).foregroundStyle(Palette.ink)
        } else if model.folderSizes[path] == 0 {
            Spinner(size: 14)
        }
    }

    private func abbreviate(_ path: String) -> String {
        let home = model.env.home.path
        return path.hasPrefix(home) ? "~" + path.dropFirst(home.count) : path
    }
}

// MARK: Footer

struct SettingsFooter: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        VStack(alignment: .leading, spacing: Space.m) {
            Hairline()
            HStack(spacing: Space.s) {
                Chip(text: t("app.launcher_version", ["version": model.env.appVersion]))
                Chip(text: t("app.core_version", ["version": model.env.coreVersion]))
                Chip(text: "Metal")
                Chip(text: "ARM64 · FEX")
                Chip(text: t("engine.\(model.engine.kind)"))
                Spacer()
            }
            Text(t("settings.keep_launcher")).font(Typography.small).foregroundStyle(Palette.sub)
        }
    }
}
