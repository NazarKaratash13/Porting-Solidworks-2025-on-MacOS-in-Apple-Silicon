import SwiftUI

/// Buttons of the design: primary (red), strong (the main action where red is kept for starting SOLIDWORKS),
/// secondary (raised face), plain (text only).
struct PortButtonStyle: ButtonStyle {
    enum Kind { case primary, strong, secondary, plain, destructive }
    enum Size { case regular, small, large }

    var kind: Kind = .secondary
    var size: Size = .regular
    var fullWidth = false
    @Environment(\.isEnabled) private var isEnabled

    func makeBody(configuration: Configuration) -> some View {
        StyledButton(configuration: configuration, kind: kind, size: size, fullWidth: fullWidth, isEnabled: isEnabled)
    }

    private struct StyledButton: View {
        let configuration: Configuration
        let kind: Kind
        let size: Size
        let fullWidth: Bool
        let isEnabled: Bool
        @State private var hovering = false

        var body: some View {
            configuration.label
                .font(size == .small ? .system(size: 13, weight: .medium) : Typography.button)
                .lineLimit(1)
                .padding(.horizontal, size == .small ? Space.m : (kind == .plain ? Space.s : Space.l + 2))
                .frame(height: height)
                .frame(maxWidth: fullWidth ? .infinity : nil)
                .foregroundStyle(foreground)
                .background(background, in: RoundedRectangle(cornerRadius: Radius.m, style: .continuous))
                .overlay {
                    if kind == .secondary {
                        RoundedRectangle(cornerRadius: Radius.m, style: .continuous).strokeBorder(Palette.line.opacity(0.6))
                    }
                }
                .opacity(isEnabled ? 1 : 0.45)
                .contentShape(RoundedRectangle(cornerRadius: Radius.m))
                .onHover { hovering = $0 }
                .animation(Motion.quick, value: hovering)
        }

        var height: CGFloat {
            switch size {
            case .small: Metrics.smallControlHeight
            case .regular: Metrics.controlHeight
            case .large: 42
            }
        }

        var foreground: Color {
            switch kind {
            case .primary, .destructive: .white
            case .strong: Palette.paper
            case .secondary: Palette.ink
            case .plain: hovering ? Palette.ink : Palette.sub
            }
        }

        var background: Color {
            let pressed = configuration.isPressed
            switch kind {
            case .primary: return Palette.accent.opacity(pressed ? 0.8 : (hovering ? 0.92 : 1))
            case .strong: return Palette.toggleOn.opacity(pressed ? 0.8 : (hovering ? 0.92 : 1))
            case .destructive: return Palette.warning.opacity(pressed ? 0.8 : 1)
            case .secondary: return pressed ? Palette.field : (hovering ? Palette.field.opacity(0.9) : Palette.face)
            case .plain: return pressed ? Palette.pressed : (hovering ? Palette.hover : .clear)
            }
        }
    }
}

extension ButtonStyle where Self == PortButtonStyle {
    static var primary: PortButtonStyle { PortButtonStyle(kind: .primary) }
    static var secondary: PortButtonStyle { PortButtonStyle(kind: .secondary) }
    static var plainText: PortButtonStyle { PortButtonStyle(kind: .plain) }
    static func port(_ kind: PortButtonStyle.Kind, _ size: PortButtonStyle.Size = .regular, fullWidth: Bool = false) -> PortButtonStyle {
        PortButtonStyle(kind: kind, size: size, fullWidth: fullWidth)
    }
}

/// A square icon button with a hover background (top bar, inspector).
struct IconButton: View {
    let systemImage: String
    let help: String
    var size: CGFloat = 32
    var weight: Font.Weight = .regular
    var tint: Color = Palette.ink
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Image(systemName: systemImage)
                .font(.system(size: size * 0.5, weight: weight))
                .foregroundStyle(tint)
                .frame(width: size, height: size)
                .background(hovering ? Palette.hover : .clear, in: RoundedRectangle(cornerRadius: Radius.s + 1))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(help)
        .accessibilityLabel(help)
    }
}

/// Text with an SF Symbol in front, the label of most buttons.
struct IconLabel: View {
    let title: String
    let systemImage: String
    var spacing: CGFloat = Space.s

    var body: some View {
        HStack(spacing: spacing) {
            Image(systemName: systemImage).font(.system(size: 13, weight: .semibold))
            Text(title)
        }
    }
}
