import PortKit
import SwiftUI

/// Recent documents on the left, the selected one on the right (or the first-run state).
struct FilesPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        Group {
            if model.projects.section == .projects && !model.demoFirstRun {
                ProjectsPage()
            } else if model.demoFirstRun || (model.files.loaded && model.files.entries.isEmpty) {
                FirstRunState()
            } else {
                HStack(spacing: 0) {
                    FileBrowser()
                        .frame(width: Metrics.fileColumn)
                    Hairline(vertical: true)
                    Group {
                        if let entry = model.files.selection {
                            Inspector(entry: entry)
                        } else if model.files.loaded {
                            NoResults()
                        } else {
                            Color.clear
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Palette.panel)
                }
            }
        }
        .onKeyPress(.space) {
            guard model.projects.section == .recent, model.files.selection?.exists == true, model.modal == nil else { return .ignored }
            model.largePreview.toggle()
            return .handled
        }
    }
}

/// No recent documents yet: drop or choose one, or install a program.
struct FirstRunState: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        EmptyState(picture: {
            ZStack {
                Circle().fill(Palette.field).frame(width: 132, height: 132)
                ProductGlyph(product: model.focusProduct, size: 64)
            }
        }, title: t("files.first.title"), message: t("files.first.message")) {
            Button { model.chooseFile() } label: { IconLabel(title: t("files.choose"), systemImage: "folder") }
                .buttonStyle(.primary)
            Button(t("projects.title")) { model.projects.section = .projects }.buttonStyle(.secondary)
            if model.programList.programs.isEmpty || model.demoFirstRun {
                Button(t("files.first.install", ["product": model.focusProduct?.name ?? "SOLIDWORKS"])) { model.openInstaller() }
                    .buttonStyle(.secondary)
            }
            if model.demoFirstRun {
                Button(t("dev.close_example")) { model.demoFirstRun = false }.buttonStyle(.plainText)
            }
        }
    }
}

/// A search or filter with no matches.
struct NoResults: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        EmptyState(picture: {
            Image(systemName: "magnifyingglass").font(.system(size: 40, weight: .regular)).foregroundStyle(Palette.sub)
        }, title: t("files.none.title"), message: t("files.none.message")) {
            Button(t("files.none.reset")) { model.files.clearSearch() }.buttonStyle(.secondary)
        }
    }
}
