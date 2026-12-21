import SwiftUI

/// The switch of the design (36 × 20).
struct PortSwitchStyle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button {
            withAnimation(Motion.quick) { configuration.isOn.toggle() }
        } label: {
            HStack(spacing: Space.m) {
                configuration.label
                Capsule()
                    .fill(configuration.isOn ? Palette.toggleOn : Palette.toggleOff)
                    .frame(width: 36, height: 20)
                    .overlay(alignment: configuration.isOn ? .trailing : .leading) {
                        Circle().fill(configuration.isOn ? Palette.paper : .white).frame(width: 16, height: 16).padding(2)
                            .shadow(color: .black.opacity(0.15), radius: 1, y: 0.5)
                    }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityValue(configuration.isOn ? Text("1") : Text("0"))
        .accessibilityAddTraits(.isToggle)
    }
}

/// A pop-up field (the design's `select`): current value and chevrons, a native menu on click.
struct PortPicker<Value: Hashable>: View {
    let options: [Value]
    @Binding var selection: Value
    let title: (Value) -> String
    var width: CGFloat = 176
    var help: String = ""

    var body: some View {
        Menu {
            ForEach(options, id: \.self) { option in
                Button {
                    selection = option
                } label: {
                    if option == selection {
                        Label(title(option), systemImage: "checkmark")
                    } else {
                        Text(title(option))
                    }
                }
            }
        } label: {
            HStack {
                Text(title(selection)).lineLimit(1)
                Spacer(minLength: Space.xs)
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 10, weight: .semibold)).foregroundStyle(Palette.sub)
            }
            .font(.system(size: 13))
            .foregroundStyle(Palette.ink)
            .padding(.horizontal, Space.s + 2)
            .frame(width: width, height: Metrics.smallControlHeight)
            .background(Palette.face, in: RoundedRectangle(cornerRadius: Radius.s, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Radius.s, style: .continuous).strokeBorder(Palette.line.opacity(0.8)))
            .contentShape(Rectangle())
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .help(help)
    }
}

/// Segments in a field (Appearance: Auto / Light / Dark).
struct PortSegmented<Value: Hashable>: View {
    let options: [Value]
    @Binding var selection: Value
    let title: (Value) -> String
    var width: CGFloat = 190

    var body: some View {
        HStack(spacing: 0) {
            ForEach(options, id: \.self) { option in
                let on = option == selection
                Button { withAnimation(Motion.quick) { selection = option } } label: {
                    Text(title(option))
                        .font(.system(size: 12.5, weight: on ? .semibold : .regular))
                        .foregroundStyle(on ? Palette.ink : Palette.sub)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(on ? Palette.face : .clear, in: RoundedRectangle(cornerRadius: Radius.s - 1, style: .continuous))
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(on ? .isSelected : [])
            }
        }
        .padding(2)
        .frame(width: width, height: Metrics.smallControlHeight + 2)
        .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.s + 1, style: .continuous))
    }
}

/// A one-point line in the palette's line color.
struct Hairline: View {
    var vertical = false
    var body: some View {
        Rectangle().fill(Palette.line).frame(width: vertical ? 1 : nil, height: vertical ? nil : 1)
    }
}

/// A small activity indicator that respects "Reduce motion".
struct Spinner: View {
    var size: CGFloat = 16
    var body: some View {
        ProgressView().progressViewStyle(.circular).controlSize(.small).frame(width: size, height: size)
    }
}

/// Keyboard keys ("⌘ O").
struct KeyCaps: View {
    let keys: String
    var body: some View {
        Text(keys).font(.system(size: 12.5, weight: .medium, design: .rounded)).foregroundStyle(Palette.sub)
    }
}

/// A status with an icon ("✓ Launch verified").
struct StatusLabel: View {
    enum Tone { case success, neutral, warning, progress }
    let text: String
    let tone: Tone

    var body: some View {
        HStack(spacing: Space.s) {
            switch tone {
            case .success: Image(systemName: "checkmark.circle")
            case .neutral: Image(systemName: "minus.circle")
            case .warning: Image(systemName: "exclamationmark.triangle")
            case .progress: Spinner(size: 14)
            }
            Text(text)
        }
        .font(.system(size: 13.5, weight: .medium))
        .foregroundStyle(color)
    }

    var color: Color {
        switch tone {
        case .success: Palette.success
        case .neutral, .progress: Palette.sub
        case .warning: Palette.warning
        }
    }
}

/// A small rounded tag (versions, "Beta", "Preview").
struct Chip: View {
    let text: String
    var tint: Color = Palette.sub
    var body: some View {
        Text(text)
            .font(.system(size: 11.5, weight: .semibold))
            .foregroundStyle(tint)
            .padding(.horizontal, Space.s)
            .padding(.vertical, 3)
            .background(Palette.field, in: Capsule())
    }
}
