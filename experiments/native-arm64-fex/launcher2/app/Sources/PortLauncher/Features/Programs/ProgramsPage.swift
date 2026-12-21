import PortKit
import SwiftUI

/// Installed programs of every product, with their launch state, and the products the port can install.
struct ProgramsPage: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        PageScaffold(title: t("page.programs"), subtitle: t("programs.subtitle")) {
            Button { model.openInstaller() } label: { IconLabel(title: t("programs.install"), systemImage: "plus") }
                .buttonStyle(.primary)
                .disabled(!model.engine.capabilities.installs && !model.env.isPreview)
            #if PORT_BACKEND
            if model.engine is NativeEngine {
                Button(t("installer.trial")) { model.openInstaller(trial: true) }
                    .buttonStyle(.port(.secondary, .regular))
            }
            #endif
        } content: {
            VStack(spacing: 0) {
                Hairline()
                ForEach(model.programList.programs) { program in
                    ProgramRow(program: program)
                    Hairline()
                }
                // SOLIDWORKS can be installed again, as another version or another copy, however many are here.
                ForEach(model.products.filter { $0.profile == "solidworks" && model.programs(of: $0.id).isEmpty == false }) { product in
                    AddVersionRow(product: product)
                    Hairline()
                }
                ForEach(model.programList.available, id: \.self) { item in
                    AvailableRow(item: item)
                    Hairline()
                }
                if model.programList.programs.isEmpty && model.programList.available.isEmpty {
                    Text(t("programs.none")).font(Typography.body).foregroundStyle(Palette.sub)
                        .frame(maxWidth: .infinity, minHeight: 120)
                    Hairline()
                }
            }
            footer.padding(.top, Space.xl)
        }
    }

    private var footer: some View {
        HStack(spacing: Space.m) {
            Button { model.go(.shortcuts) } label: { IconLabel(title: t("programs.help"), systemImage: "questionmark.circle") }
                .buttonStyle(.port(.plain, .small))
            Spacer()
            Text(t("app.launcher_version", ["version": model.env.appVersion])).font(Typography.caption).foregroundStyle(Palette.sub)
            UpdateButton()
        }
    }
}

/// "Check for updates" or, when one is waiting, "Update available".
struct UpdateButton: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    /// Small and with a short label, for settings rows.
    var compact = false

    var body: some View {
        switch model.updates.state {
        case .available(let release), .ready(let release):
            Button(t("update.available_short")) { model.modal = .update(release) }
                .buttonStyle(.port(.secondary, compact ? .small : .regular))
        case .checking:
            HStack(spacing: Space.s) { Spinner(size: 14); Text(t("update.checking")) }
                .font(Typography.caption).foregroundStyle(Palette.sub).frame(height: Metrics.controlHeight)
        default:
            Button(compact ? t("update.check_short") : t("menu.check_updates")) { Task { await model.updates.check(manual: true) } }
                .buttonStyle(.port(.secondary, compact ? .small : .regular))
        }
    }
}

/// One installed program: glyph, name, edition, launch state and what to do with it.
struct ProgramRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let program: Program
    @State private var hovering = false

    var body: some View {
        let product = model.product(program.product)
        HStack(spacing: Space.l) {
            ProgramGlyph(program: program, size: 30).frame(width: 36)
            VStack(alignment: .leading, spacing: 4) {
                Text(program.isCustom ? (program.name ?? program.id) : "\(product?.name ?? program.product) \(String(program.year))")
                    .font(Typography.rowTitle).foregroundStyle(Palette.ink)
                Text(subtitle).font(Typography.caption).foregroundStyle(Palette.sub)
            }
            .frame(minWidth: 220, alignment: .leading)
            Spacer(minLength: Space.l)
            status.frame(width: 190, alignment: .leading)
            Spacer(minLength: Space.s)
            if program.status != "missing", !(product?.settings.isEmpty ?? true) {
                Button { model.go(.settings, program: program) } label: { IconLabel(title: t("programs.configure"), systemImage: "gearshape", spacing: 6) }
                    .buttonStyle(.port(.plain, .small))
                    .opacity(hovering || program.isDefault ? 1 : 0.001)
            }
            if product?.documents.isEmpty ?? true {
                // Programs without documents of their own (ANSYS Student, Windows programs) are just started.
                Button(t("action.launch")) { model.launchWithoutFile(program) }
                    .buttonStyle(.port(.secondary, .small))
                    .disabled(program.status == "missing")
            } else {
                Button(t("programs.to_documents")) {
                    model.update(["launcher": ["focus_product": program.product]])
                    model.go(.files)
                }
                .buttonStyle(.port(.secondary, .small))
            }
        }
        .frame(minHeight: Metrics.listRowHeight)
        .contentShape(Rectangle())
        .onHover { hovering = $0 }
        .contextMenu {
            if !program.isDefault && !program.isCustom {
                Button(t("programs.make_default")) { model.setDefault(program) }
            }
            Button(t("action.launch_without_file")) { model.launchWithoutFile(program) }
            if let prefix = program.prefix {
                Button(t("programs.reveal_prefix")) { SystemServices.reveal([prefix]) }
            }
            Divider()
            if program.isCustom {
                Button(t("programs.remove_custom")) { model.removeCustom(program) }
            } else {
                Button(t("support.activity")) { model.modal = .activity(product: program.product) }
            }
        }
    }

    private var subtitle: String {
        var parts: [String] = []
        if program.isCustom { parts.append(t("programs.custom_caption")) }
        if !program.edition.isEmpty { parts.append(program.edition) }
        if program.isDefault { parts.append(t("programs.default")) }
        if let product = model.product(program.product), product.beta { parts.append(t("programs.beta")) }
        return parts.joined(separator: " · ")
    }

    @ViewBuilder private var status: some View {
        switch program.status {
        case "verified": StatusLabel(text: t("program.status.verified"), tone: .success)
        case "missing": StatusLabel(text: t("program.status.missing"), tone: .warning)
        case "failed": StatusLabel(text: t("program.status.failed"), tone: .warning)
        default: StatusLabel(text: t("program.status.never_launched"), tone: .neutral)
        }
    }
}

/// A product the port supports that is not installed.
struct AvailableRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let item: AvailableProduct

    var body: some View {
        let product = model.product(item.product)
        HStack(spacing: Space.l) {
            ProductGlyph(product: product, size: 30).frame(width: 36)
            VStack(alignment: .leading, spacing: 4) {
                Text(product?.name ?? item.product).font(Typography.rowTitle).foregroundStyle(Palette.ink)
                Text(item.beta ? "\(String(item.year)) · \(t("programs.beta"))" : String(item.year))
                    .font(Typography.caption).foregroundStyle(Palette.sub)
            }
            .frame(minWidth: 220, alignment: .leading)
            Spacer(minLength: Space.l)
            StatusLabel(text: t("program.status.not_installed"), tone: .neutral).frame(width: 190, alignment: .leading)
            Spacer(minLength: Space.s)
            HStack(spacing: Space.s) {
                if item.beta {
                    Button(t("programs.about_beta")) { model.modal = .betaInfo(product: item.product) }
                        .buttonStyle(.port(.plain, .small))
                }
                Button(t("programs.install")) { model.openInstaller(product: item.product) }
                    .buttonStyle(.port(.secondary, .small))
                    .disabled(!model.engine.capabilities.installs && !model.env.isPreview)
            }
        }
        .frame(minHeight: Metrics.listRowHeight)
    }
}

/// "Install another version of SOLIDWORKS…": one more installation next to the ones that are here.
struct AddVersionRow: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let product: Product

    var body: some View {
        HStack(spacing: Space.l) {
            Image(systemName: "plus.circle").font(.system(size: 20, weight: .light)).foregroundStyle(Palette.sub).frame(width: 36)
            Text(t("programs.add_version", ["product": product.name])).font(Typography.rowTitle).foregroundStyle(Palette.ink)
            Spacer()
            Button(t("programs.install")) { model.openInstaller(product: product.id) }
                .buttonStyle(.port(.secondary, .small))
                .disabled(!model.engine.capabilities.installs && !model.env.isPreview)
        }
        .frame(minHeight: Metrics.listRowHeight)
    }
}
