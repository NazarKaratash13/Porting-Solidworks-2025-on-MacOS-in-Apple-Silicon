import PortKit
import SwiftUI

/// Every keyboard shortcut (from `Shortcut` plus the keys of the file list), and in preview builds the
/// state examples of the prototype.
struct ShortcutsPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    private var rows: [(String, String)] {
        [
            (L("shortcut.choose_file"), Shortcut.chooseFile.display),
            (L("shortcut.find"), Shortcut.find.display),
            (L("shortcut.neighbour"), "↑ ↓"),
            (L("shortcut.preview"), t("key.space")),
            (L("shortcut.open"), "Return"),
            (L("shortcut.close"), "Esc"),
            (L("shortcut.launch_without_file"), Shortcut.launchWithoutFile.display),
            (L("shortcut.sections"), "⌘1 – ⌘4"),
            (L("projects.new"), Shortcut.newProject.display),
            (L("projects.save"), Shortcut.saveVersion.display),
            (L("shortcut.log"), Shortcut.log.display),
            (L("shortcut.theme"), Shortcut.theme.display),
            (L("shortcut.settings"), Shortcut.settings.display),
        ]
    }

    var body: some View {
        PageScaffold(title: t("page.shortcuts"), subtitle: t("shortcuts.subtitle")) {
            VStack(alignment: .leading, spacing: 0) {
                Hairline()
                ForEach(rows, id: \.0) { key, keys in
                    HStack {
                        Text(t(key)).font(Typography.label).foregroundStyle(Palette.ink)
                        Spacer()
                        KeyCaps(keys: keys)
                    }
                    .frame(minHeight: 44)
                    Hairline()
                }
                if model.env.isPreview { examples.padding(.top, Space.xl) }
            }
        }
    }

    /// Preview builds: jump to the states that are hard to reach with real data.
    private var examples: some View {
        VStack(alignment: .leading, spacing: Space.m) {
            Text(t("shortcuts.examples")).font(Typography.sectionTitle).foregroundStyle(Palette.ink)
            Text(t("shortcuts.examples.detail")).font(Typography.caption).foregroundStyle(Palette.sub)
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: Space.m), count: 4), spacing: Space.m) {
                example(L("example.first_run")) { model.demoFirstRun = true; model.go(.files) }
                example(L("example.empty_search")) { model.go(.files); model.files.query = "zzzz" }
                example(L("example.launch_error")) {
                    model.simulated?.scenario = .timeout
                    model.go(.files)
                    model.openSelected()
                    Task { try? await Task.sleep(for: .seconds(6)); model.simulated?.scenario = .success }
                }
                example(L("example.crash")) {
                    model.simulated?.scenario = .crash
                    model.go(.files)
                    model.openSelected()
                    Task { try? await Task.sleep(for: .seconds(6)); model.simulated?.scenario = .success }
                }
                example(L("example.update")) { model.updates.simulateAvailable() }
                example(L("example.welcome")) {
                    if let plan = try? CoreAPI.migrationPlan(defaults: SystemServices.legacyDefaults()) { model.modal = .welcome(plan) }
                }
                example(L("example.installer")) { model.openInstaller() }
                example(L("example.unavailable")) { model.unavailable("move_files") }
            }
        }
    }

    private func example(_ key: String, _ action: @escaping () -> Void) -> some View {
        Button(t(key), action: action).buttonStyle(.port(.secondary, .regular, fullWidth: true))
    }
}
