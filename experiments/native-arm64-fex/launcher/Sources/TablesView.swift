import SwiftUI

/// Excel design tables: the two settings and the workbooks that drive models.
struct TablesView: View {
    @ObservedObject var engine: Engine
    private let excel = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.microsoft.Excel")

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Card(title: engine.t(.tabTables), symbol: "tablecells") {
                    option(.tablesOn, .tablesOnNote, $engine.tablesOn)
                    Divider().opacity(0.4)
                    option(.tablesUpdate, .tablesUpdateNote, $engine.tablesUpdate).disabled(!engine.tablesOn)
                    if excel == nil {
                        Label(engine.t(.tablesNoExcel), systemImage: "exclamationmark.triangle.fill")
                            .font(.system(size: 12)).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Card(title: engine.t(.tablesEdit), symbol: "tablecells.badge.ellipsis") {
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(engine.t(.tablesEditNote)).font(.system(size: 12))
                            Text(engine.t(.tablesHow)).font(.system(size: 12)).foregroundStyle(.secondary)
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 8)
                        Button(engine.t(.openWorkbook)) { engine.editDesignTable() }
                            .disabled(engine.state != .running || !engine.tablesOn)
                    }
                }
                Card(title: engine.t(.tablesList), symbol: "link") {
                    if engine.designTables.isEmpty {
                        Text(engine.t(.tablesNone)).font(.system(size: 12)).foregroundStyle(.secondary)
                    }
                    ForEach(engine.designTables) { table in
                        if table != engine.designTables.first { Divider().opacity(0.4) }
                        row(table)
                    }
                }
            }
            .padding(.bottom, 20)
        }
        .scrollIndicators(.never)
        .task {
            while !Task.isCancelled {
                engine.refreshLists()
                try? await Task.sleep(for: .seconds(3))
            }
        }
    }

    private func option(_ title: PanelKey, _ note: PanelKey, _ value: Binding<Bool>) -> some View {
        Toggle(isOn: value) {
            VStack(alignment: .leading, spacing: 3) {
                Text(engine.t(title)).font(.system(size: 13, weight: .medium))
                Text(engine.t(note)).font(.system(size: 12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .toggleStyle(.switch)
    }

    private func row(_ table: DesignTable) -> some View {
        HStack(spacing: 10) {
            Image(nsImage: NSWorkspace.shared.icon(forFile: table.workbook.path)).resizable().frame(width: 30, height: 30)
            VStack(alignment: .leading, spacing: 2) {
                Text(table.modelName).font(.system(size: 13, weight: .medium)).lineLimit(1).truncationMode(.middle)
                Text(table.message?.components(separatedBy: "\n").first ?? table.workbook.lastPathComponent)
                    .font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            .help(table.message ?? table.workbook.path)
            Spacer(minLength: 8)
            Button(engine.t(.openWorkbook)) { NSWorkspace.shared.open(table.workbook) }
            if let model = table.model { Button(engine.t(.openModel)) { engine.open([model]) } }
            Button { NSWorkspace.shared.activateFileViewerSelecting([table.workbook]) } label: { Image(systemName: "magnifyingglass") }
                .help(engine.t(.showInFinder)).accessibilityLabel(engine.t(.showInFinder))
        }
    }
}
