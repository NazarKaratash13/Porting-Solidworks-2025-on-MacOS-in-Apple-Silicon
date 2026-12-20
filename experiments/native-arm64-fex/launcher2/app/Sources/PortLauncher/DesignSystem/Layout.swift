import SwiftUI

/// A full page (Programs, Integrations, Settings, Log): title, subtitle, a trailing action and content on the
/// page grid (centered column, `Metrics.pageMaxWidth`, `Metrics.pagePadding`).
struct PageScaffold<Trailing: View, Content: View>: View {
    let title: String
    var subtitle: String?
    @ViewBuilder var trailing: () -> Trailing
    @ViewBuilder var content: () -> Content

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: Space.s) {
                        Text(title).font(Typography.pageTitle).foregroundStyle(Palette.ink)
                        if let subtitle {
                            Text(subtitle).font(Typography.body).foregroundStyle(Palette.sub)
                        }
                    }
                    Spacer(minLength: Space.l)
                    trailing()
                }
                .padding(.bottom, Space.xl)
                content()
            }
            .frame(maxWidth: Metrics.pageMaxWidth, alignment: .leading)
            .padding(.horizontal, Metrics.pagePadding)
            .padding(.top, Space.xxl + Space.xs)
            .padding(.bottom, Space.xxl)
            .frame(maxWidth: .infinity)
        }
        .scrollIndicators(.automatic)
    }
}

extension PageScaffold where Trailing == EmptyView {
    init(title: String, subtitle: String? = nil, @ViewBuilder content: @escaping () -> Content) {
        self.init(title: title, subtitle: subtitle, trailing: { EmptyView() }, content: content)
    }
}

/// A row of a settings list: label left, control right, hairline below.
struct SettingsRow<Control: View>: View {
    let title: String
    var detail: String?
    var showsDivider = true
    @ViewBuilder var control: () -> Control

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: Space.l) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).font(Typography.label).foregroundStyle(Palette.ink)
                    if let detail {
                        Text(detail).font(Typography.small).foregroundStyle(Palette.sub).fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: Space.s)
                control()
            }
            .frame(minHeight: Metrics.settingsRowHeight)
            .padding(.vertical, detail == nil ? 0 : Space.s)
            if showsDivider { Hairline() }
        }
    }
}

/// A group title inside a page ("Launcher", "Port files").
struct SectionHeader: View {
    let title: String
    var systemImage: String?
    var body: some View {
        HStack(spacing: Space.s) {
            if let systemImage { Image(systemName: systemImage).foregroundStyle(Palette.sub) }
            Text(title).font(Typography.sectionTitle).foregroundStyle(Palette.ink)
        }
        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
    }
}

/// A rounded panel for a group of rows.
struct Card<Content: View>: View {
    var padding: CGFloat = Space.l
    @ViewBuilder var content: () -> Content
    var body: some View {
        VStack(alignment: .leading, spacing: 0, content: content)
            .padding(padding)
            .background(Palette.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: Radius.l, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Radius.l, style: .continuous).strokeBorder(Palette.line.opacity(0.7)))
    }
}

/// An empty or error state: picture, title, explanation, actions.
struct EmptyState<Picture: View, Actions: View>: View {
    @ViewBuilder var picture: () -> Picture
    let title: String
    let message: String
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(spacing: Space.m) {
            picture()
            Text(title).font(.system(size: 22, weight: .semibold)).foregroundStyle(Palette.ink).padding(.top, Space.m)
            Text(message).font(.system(size: 14.5)).foregroundStyle(Palette.sub).multilineTextAlignment(.center)
                .lineSpacing(3).frame(maxWidth: 420)
            VStack(spacing: Space.m, content: actions).padding(.top, Space.l)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(Space.xxl)
    }
}

/// An in-window modal: centered card on a scrim (the design's dialogs). Escape and a click outside close it.
struct ModalCard<Content: View, Footer: View>: View {
    let title: String
    var subtitle: String?
    var width: CGFloat = 470
    /// The close button's accessibility label ("Close" in the launcher's language).
    var closeLabel: String = ""
    let onClose: () -> Void
    @ViewBuilder var content: () -> Content
    @ViewBuilder var footer: () -> Footer

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: Space.xs + 2) {
                    Text(title).font(.system(size: 20, weight: .semibold)).foregroundStyle(Palette.ink)
                    if let subtitle { Text(subtitle).font(Typography.body).foregroundStyle(Palette.sub) }
                }
                Spacer()
                IconButton(systemImage: "xmark", help: closeLabel, size: 26, weight: .semibold, tint: Palette.sub, action: onClose)
                    .keyboardShortcut(.cancelAction)
            }
            .padding(.bottom, Space.l)
            content()
            HStack(spacing: Space.m) {
                Spacer()
                footer()
            }
            .padding(.top, Space.xl)
        }
        .padding(.horizontal, Space.xl + 2)
        .padding(.vertical, Space.xl)
        .frame(width: width)
        .background(Palette.surface, in: RoundedRectangle(cornerRadius: Radius.xl, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: Radius.xl, style: .continuous).strokeBorder(Palette.line.opacity(0.8)))
        .shadow(color: .black.opacity(0.28), radius: 30, y: 12)
    }
}
