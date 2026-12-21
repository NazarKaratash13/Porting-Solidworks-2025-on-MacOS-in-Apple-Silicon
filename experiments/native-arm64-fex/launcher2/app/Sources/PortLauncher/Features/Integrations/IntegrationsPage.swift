import AppKit
import PortKit
import SwiftUI

/// Connections between the Windows program and the Mac: Excel design tables, printing, Mac apps.
/// Which integrations a product has comes from the catalog (`integrations`); each one is a section here.
struct IntegrationsPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        let product = model.focusProduct
        let ids = product?.integrations ?? []
        PageScaffold(title: t("page.integrations"), subtitle: t("integrations.subtitle")) {
            VStack(alignment: .leading, spacing: 0) {
                if ids.isEmpty {
                    Hairline()
                    Text(t("integrations.none", ["product": product?.name ?? ""]))
                        .font(Typography.body).foregroundStyle(Palette.sub)
                        .frame(maxWidth: .infinity, minHeight: 120)
                }
                if ids.contains("excel") { ExcelSection() }
                if ids.contains("pdf_print") || ids.contains("mac_apps") {
                    SectionHeader(title: t("integrations.mac")).padding(.top, Space.xl)
                    Hairline()
                    if ids.contains("pdf_print") { toggle("pdf_print", "enabled", title: t("integrations.pdf_print"), detail: t("integrations.pdf_print.detail")) }
                    if ids.contains("mac_apps") { toggle("mac_apps", "enabled", title: t("integrations.mac_apps"), detail: t("integrations.mac_apps.detail")) }
                }
            }
        }
    }

    private func toggle(_ id: String, _ option: String, title: String, detail: String) -> some View {
        SettingsRow(title: title, detail: detail) {
            Toggle("", isOn: Binding(
                get: { model.settings.integration(id, option, default: true) },
                set: { model.update(["integrations": [id: [option: $0]]]) }
            ))
            .toggleStyle(PortSwitchStyle())
            .labelsHidden()
        }
    }
}

/// Microsoft Excel and SOLIDWORKS design tables (0.7.x "Excel" page).
struct ExcelSection: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var linked: [LinkedTable] = []

    static let excelBundleID = "com.microsoft.Excel"

    var body: some View {
        let installed = SystemServices.isInstalled(bundleID: Self.excelBundleID)
        VStack(alignment: .leading, spacing: 0) {
            Hairline()
            HStack(spacing: Space.l) {
                Image(systemName: "tablecells").font(.system(size: 20)).foregroundStyle(Palette.success).frame(width: 36)
                VStack(alignment: .leading, spacing: 4) {
                    Text("Microsoft Excel").font(Typography.rowTitle).foregroundStyle(Palette.ink)
                    Text(t("integrations.excel.detail", ["product": model.focusProduct?.name ?? ""]))
                        .font(Typography.caption).foregroundStyle(Palette.sub)
                }
                Spacer()
                if installed {
                    StatusLabel(text: t("integrations.connected"), tone: .success)
                } else {
                    StatusLabel(text: t("integrations.excel.missing"), tone: .neutral)
                    Button(t("integrations.excel.get")) {
                        NSWorkspace.shared.open(URL(string: "macappstore://apps.apple.com/app/id462058435")!)
                    }
                    .buttonStyle(.port(.secondary, .small))
                }
            }
            .frame(minHeight: Metrics.listRowHeight)
            Hairline()
            option("open_tables", t("integrations.excel.open_tables"))
            option("update_workbook", t("integrations.excel.update_workbook"))

            SectionHeader(title: t("integrations.linked")).padding(.top, Space.xl)
            if linked.isEmpty {
                Text(t("integrations.linked.empty")).font(Typography.body).foregroundStyle(Palette.sub)
                    .padding(.vertical, Space.l)
            } else {
                ForEach(linked) { item in
                    LinkedRow(item: item)
                    Hairline()
                }
            }
        }
        .disabled(!installed)
        .task(id: model.files.entries.count) { linked = await LinkedTable.find(in: model.files.entries) }
    }

    private func option(_ key: String, _ title: String) -> some View {
        SettingsRow(title: title) {
            Toggle("", isOn: Binding(
                get: { model.settings.integration("excel", key, default: key == "open_tables") },
                set: { model.update(["integrations": ["excel": [key: $0]]]) }
            ))
            .toggleStyle(PortSwitchStyle())
            .labelsHidden()
        }
    }
}

/// A model with an Excel workbook of the same name next to it (how SOLIDWORKS saves linked design tables).
struct LinkedTable: Identifiable, Sendable {
    let model: RecentEntry
    let workbook: URL
    var id: String { model.path }

    static func find(in entries: [RecentEntry]) async -> [LinkedTable] {
        await Task.detached(priority: .utility) {
            let fm = FileManager.default
            return entries.filter { $0.exists && $0.kind != "drawing" }.compactMap { entry in
                for ext in ["xlsx", "xls", "xlsm"] {
                    let url = URL(fileURLWithPath: entry.parent).appendingPathComponent(entry.name + "." + ext)
                    if fm.fileExists(atPath: url.path) { return LinkedTable(model: entry, workbook: url) }
                }
                return nil
            }
        }.value
    }
}

struct LinkedRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let item: LinkedTable

    var body: some View {
        HStack(spacing: Space.l) {
            Thumbnail(entry: item.model, size: .row).frame(width: 64, height: 48)
            VStack(alignment: .leading, spacing: 4) {
                Text(item.model.name).font(Typography.rowTitle).foregroundStyle(Palette.ink)
                Text(item.workbook.lastPathComponent).font(Typography.caption).foregroundStyle(Palette.sub)
            }
            Spacer()
            Button { NSWorkspace.shared.open(item.workbook) } label: { IconLabel(title: t("integrations.open_table"), systemImage: "tablecells") }
                .buttonStyle(.port(.secondary, .small))
            Button {
                model.files.select(item.model.path)
                model.go(.files)
                model.openSelected()
            } label: { IconLabel(title: t("integrations.open_model"), systemImage: "cube") }
                .buttonStyle(.port(.secondary, .small))
        }
        .frame(minHeight: Metrics.listRowHeight)
    }
}
