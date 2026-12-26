import PortKit
import SwiftUI

/// The bar of the prototype: traffic lights, product mark (a product switcher once several are installed),
/// page tabs in the middle, the page's action, theme and settings on the right.
struct TopBar: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    var body: some View {
        ZStack {
            WindowDragArea()
            HStack(spacing: 0) {
                Color.clear.frame(width: Metrics.trafficLightsInset)
                Hairline(vertical: true).frame(height: 22).padding(.trailing, Space.l)
                brand
                Spacer(minLength: Space.l)
                trailing
            }
            .padding(.trailing, Space.l)
            tabs
        }
        .frame(height: Metrics.topBarHeight)
        .background(Palette.paper)
    }

    private var installedProducts: [Product] {
        model.products.filter { p in model.programList.programs.contains { $0.product == p.id } }
    }

    @ViewBuilder private var brand: some View {
        let product = model.focusProduct
        let label = HStack(spacing: Space.s + 2) {
            ProductGlyph(product: product, size: 24)
            Text(product?.name ?? "Port").font(.system(size: 15, weight: .bold)).foregroundStyle(Palette.ink)
            Image(systemName: "chevron.down").font(.system(size: 9, weight: .bold)).foregroundStyle(Palette.sub)
            if model.env.isPreview {
                Chip(text: t("app.preview")).help(t("app.preview_help"))
            }
        }
        // The program menu: switch programs, open the install wizard, or manage installations
        // (the Programs page, which also holds the trial installation).
        Menu {
            if installedProducts.count > 1 {
                ForEach(installedProducts) { p in
                    Button(p.name) { model.update(["launcher": ["focus_product": p.id]]) }
                }
                Divider()
            }
            Button(t("programs.menu.install")) { model.openInstaller() }
                .disabled(!model.engine.capabilities.installs && !model.env.isPreview)
            Button(t("programs.menu.install_ansys")) { model.openInstaller(product: "ansys-student") }
                .disabled(!model.engine.capabilities.installs && !model.env.isPreview)
            Button(t("programs.menu.manage")) { model.go(.programs) }
        } label: { label }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
    }

    private var tabs: some View {
        HStack(spacing: Space.xs) {
            ForEach(Page.tabs, id: \.self) { page in
                TabButton(title: t(page.titleKey), systemImage: page.systemImage, selected: model.page == page) {
                    model.go(page)
                }
            }
        }
    }

    @ViewBuilder private var trailing: some View {
        HStack(spacing: Space.s) {
            if model.page == .files || model.page == .programs {
                LaunchSplitButton()
            } else {
                Button { model.go(.log) } label: {
                    IconLabel(title: t("page.log"), systemImage: "doc.text")
                        .font(.system(size: 13.5, weight: .medium))
                }
                .buttonStyle(.port(.plain, .small))
            }
            Hairline(vertical: true).frame(height: 20).padding(.horizontal, Space.xs)
            IconButton(systemImage: isDark ? "sun.max" : "moon", help: t(isDark ? "theme.switch_to_light" : "theme.switch_to_dark") + " · " + Shortcut.theme.display) {
                model.toggleAppearance()
            }
            IconButton(systemImage: "gearshape", help: t("page.settings") + " · ⌘,",
                       tint: model.page == .settings ? Palette.active : Palette.ink) { model.go(.settings) }
        }
    }

    @Environment(\.colorScheme) private var colorScheme
    private var isDark: Bool { colorScheme == .dark }
}

struct TabButton: View {
    let title: String
    let systemImage: String
    let selected: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: Space.s) {
                Image(systemName: systemImage).font(.system(size: 13))
                Text(title).font(selected ? .system(size: 14, weight: .semibold) : Typography.tab)
            }
            .foregroundStyle(selected ? Palette.ink : Palette.sub)
            .padding(.horizontal, Space.l)
            .frame(height: 34)
            .background(selected ? Palette.field : (hovering ? Palette.hover : .clear), in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}

/// "Launch without a file": the button starts the default program of the product in front, and the arrow
/// beside it lists every program (SOLIDWORKS versions, ANSYS Student, Windows programs the user added) and
/// "Other program…", which adds one more.
struct LaunchSplitButton: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t

    private var loading: Bool { model.launches.isLoading }

    private var target: Program? {
        model.focusProduct.flatMap { model.defaultProgram(of: $0.id) } ?? model.programList.programs.first
    }

    var body: some View {
        HStack(spacing: 0) {
            Button {
                if let target { model.launchWithoutFile(target) } else { model.modal = .launchWithoutFile }
            } label: {
                IconLabel(title: t(loading ? "launch.busy" : "action.launch_without_file"), systemImage: "play.fill")
                    .font(.system(size: 13.5, weight: .semibold))
                    .padding(.leading, Space.m + 2)
                    .padding(.trailing, Space.m)
                    .frame(height: 32)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(t("launch.split_help") + " · " + Shortcut.launchWithoutFile.display)
            Rectangle().fill(.white.opacity(0.35)).frame(width: 1, height: 18)
            Menu {
                ForEach(model.programList.programs) { program in
                    Button {
                        model.launchWithoutFile(program)
                    } label: {
                        if program.isDefault {
                            Label(model.title(of: program), systemImage: "checkmark")
                        } else {
                            Text(model.title(of: program))
                        }
                    }
                    .disabled(program.status == "missing")
                }
                if !model.programList.programs.isEmpty { Divider() }
                Button(t("launch.other")) { model.launchOtherProgram() }
            } label: {
                Image(systemName: "chevron.down")
                    .font(.system(size: 10, weight: .bold))
                    .frame(width: 28, height: 32)
                    .contentShape(Rectangle())
            }
            .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
            .help(t("launch.split_help"))
        }
        .foregroundStyle(loading ? Palette.sub : .white)
        .background(loading ? Palette.field : Palette.accent, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
        .disabled(loading)
    }
}
