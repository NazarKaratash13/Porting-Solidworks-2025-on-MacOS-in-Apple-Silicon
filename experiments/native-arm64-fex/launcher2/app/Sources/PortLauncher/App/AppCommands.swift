import PortKit
import SwiftUI

/// The menu bar. Shortcuts are defined once in `Shortcut` and shown on the Shortcuts page too.
struct AppCommands: Commands {
    let model: AppModel

    var body: some Commands {
        let t = model.t
        CommandGroup(replacing: .appInfo) {
            Button(t("menu.about")) { NSApp.orderFrontStandardAboutPanel(nil) }
            Button(t("menu.check_updates")) { Task { await model.updates.check(manual: true) } }
            Button(t("menu.whats_new")) { model.modal = .whatsNew }
        }
        CommandGroup(replacing: .appSettings) {
            Button(t("page.settings")) { model.go(.settings) }.shortcut(.settings)
        }
        CommandGroup(replacing: .newItem) {
            Button(t("files.choose")) { model.chooseFile() }.shortcut(.chooseFile)
            Button(t("action.launch_without_file")) { model.modal = .launchWithoutFile }.shortcut(.launchWithoutFile)
            Button(t("projects.new")) { model.projects.section = .projects; model.go(.files); model.modal = .newProject(nil) }.shortcut(.newProject)
            Button(t("projects.save")) { model.projects.save() }.shortcut(.saveVersion)
                .disabled(!model.projects.canSave || model.page != .files || model.projects.section != .projects || model.modal != nil)
            let drawing = model.files.selection.flatMap { $0.kind == "drawing" && $0.exists ? $0 : nil }
            Button(t("drawing.save_pdf")) { if let drawing { model.savePDF(of: drawing) } }.disabled(drawing == nil)
            Button(t("menu.recover")) { model.recovery.showAll() }
            Divider()
            Button(t("programs.menu.install")) { model.openInstaller() }
            Button(t("programs.menu.install_ansys")) { model.openInstaller(product: "ansys-student") }
            Button(t("programs.menu.manage")) { model.go(.programs) }
        }
        #if PORT_BACKEND
        CommandGroup(replacing: .printItem) {
            if let native = model.engine as? NativeEngine,
               model.settings.integration("pdf_print", "enabled", default: true) {
                Button(t("drawing.print")) {
                    Task {
                        if let error = await native.backend.printDrawing(savePDF: false) { model.show(notice: error) }
                    }
                }
                .keyboardShortcut("p")
                Button(t("drawing.export_pdf")) {
                    Task {
                        if let error = await native.backend.printDrawing(savePDF: true) { model.show(notice: error) }
                    }
                }
            }
        }
        #endif
        CommandMenu(t("menu.view")) {
            ForEach(Page.tabs, id: \.self) { page in
                Button(t(page.titleKey)) { model.go(page) }.shortcut(Shortcut.tab(page))
            }
            Button(t("projects.title")) { model.projects.section = .projects; model.go(.files) }.shortcut(.projects)
            Button(t("page.log")) { model.go(.log) }.shortcut(.log)
            Divider()
            Button(t("files.find")) { model.projects.section = .recent; model.go(.files); NotificationCenter.default.post(name: .focusSearch, object: nil) }.shortcut(.find)
            Button(t("action.toggle_theme")) { model.toggleAppearance() }.shortcut(.theme)
        }
        CommandGroup(replacing: .help) {
            Button(t("page.shortcuts")) { model.go(.shortcuts) }
            Button(t("support.activity")) { model.modal = .activity(product: model.focusProduct?.id ?? "solidworks") }
            Button(t("support.logs")) { NSWorkspace.shared.open(model.env.logsFolder) }
            Button(t("support.report")) { model.modal = .report }
            if model.env.isPreview, let sim = model.simulated {
                Divider()
                Menu(t("dev.menu")) {
                    Button(t("dev.scenario_success")) { sim.scenario = .success }
                    Button(t("dev.scenario_timeout")) { sim.scenario = .timeout }
                    Button(t("dev.scenario_crash")) { sim.scenario = .crash }
                    Divider()
                    Button(t("dev.simulate_update")) { model.updates.simulateAvailable() }
                    Button(t("dev.show_welcome")) {
                        if let plan = try? CoreAPI.migrationPlan(defaults: SystemServices.legacyDefaults()) { model.modal = .welcome(plan) }
                    }
                }
            }
        }
    }
}

/// Every keyboard shortcut of the launcher, in one place.
enum Shortcut: CaseIterable {
    case chooseFile, find, launchWithoutFile, settings, log, theme, files, programs, integrations, projects, newProject, saveVersion

    static func tab(_ page: Page) -> Shortcut {
        switch page {
        case .programs: .programs
        case .integrations: .integrations
        default: .files
        }
    }

    var key: KeyEquivalent {
        switch self {
        case .chooseFile: "o"
        case .find: "f"
        case .launchWithoutFile: "n"
        case .settings: ","
        case .log: "l"
        case .theme: "t"
        case .files: "1"
        case .programs: "2"
        case .integrations: "3"
        case .projects: "4"
        case .newProject: "n"
        case .saveVersion: "s"
        }
    }

    var modifiers: EventModifiers {
        switch self {
        case .launchWithoutFile, .theme: [.command, .shift]
        case .newProject: [.command, .option]
        default: .command
        }
    }

    /// "⌘O", "⇧⌘N".
    var display: String {
        (modifiers.contains(.option) ? "⌥" : "") + (modifiers.contains(.shift) ? "⇧" : "") + "⌘" + String(key.character).uppercased()
    }
}

extension View {
    func shortcut(_ s: Shortcut) -> some View { keyboardShortcut(s.key, modifiers: s.modifiers) }
}

extension Notification.Name {
    static let focusSearch = Notification.Name("PortLauncher.focusSearch")
}
