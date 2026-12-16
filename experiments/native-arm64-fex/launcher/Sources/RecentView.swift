import SwiftUI

struct RecentView: View {
    @ObservedObject var engine: Engine
    let choose: () -> Void
    @Binding var selection: RecentSelection
    @FocusState private var searching: Bool
    @FocusState private var browsing: Bool
    @State private var expanded = false
    private let frame = RoundedRectangle(cornerRadius: 16, style: .continuous)

    var body: some View {
        let files = selection.matches(engine.recents)
        VStack(spacing: 16) {
            header(files)
            if let file = selection.current(in: files) {
                VStack(spacing: 0) {
                    DocumentView(engine: engine, file: file)
                        .overlay(alignment: .topTrailing) { expandButton }
                    details(file)
                }
                .background(.white.opacity(0.06))
                .clipShape(frame)
                .overlay(frame.strokeBorder(.white.opacity(0.10)).allowsHitTesting(false))
                if !expanded { strip(files, current: file) }
            } else {
                empty
            }
        }
        .onExitCommand {
            if expanded { expanded = false }
            else { selection.query = ""; searching = false }
        }
    }

    private func header(_ files: [RecentFile]) -> some View {
        let count = files.count
        return HStack(spacing: 12) {
            Text(engine.t(.tabRecent))
                .font(.system(size: 25, weight: .semibold))
                .accessibilityAddTraits(.isHeader)
            if count > 0 {
                Text(String(count))
                    .font(.system(size: 12, weight: .semibold).monospacedDigit())
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(.white.opacity(0.08), in: Capsule())
            }
            if count > 1, let file = selection.current(in: files),
               let index = files.firstIndex(where: { $0.id == file.id }) {
                HStack(spacing: 0) {
                    step(files, to: index - 1, forward: false)
                    step(files, to: index + 1, forward: true)
                }
                .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 9))
            }
            Spacer(minLength: 4)
            if !engine.recents.isEmpty || !selection.query.isEmpty { search }
            Button(action: choose) {
                Label(engine.t(.openFile), systemImage: "folder")
                    .font(.system(size: 13, weight: .medium))
                    .padding(.horizontal, 14)
                    .frame(height: 32)
                    .background(.white.opacity(0.09), in: RoundedRectangle(cornerRadius: 9))
                    .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(.white.opacity(0.1)))
                    .contentShape(Rectangle())
            }
            .buttonStyle(SurfaceButton())
            .help(engine.t(.openFile) + "  ⌘O")
        }
        .frame(height: 34)
    }

    private func step(_ files: [RecentFile], to index: Int, forward: Bool) -> some View {
        let destination = files.indices.contains(index) ? files[index] : nil
        let label = engine.t(forward ? .nextFile : .previousFile)
        return Button {
            if let destination {
                selection.id = destination.id
                searching = false
            }
        } label: {
            Image(systemName: forward ? "chevron.right" : "chevron.left")
                .font(.system(size: 12, weight: .semibold))
                .frame(width: 30, height: 30).contentShape(Rectangle())
        }
        .buttonStyle(SurfaceButton())
        .disabled(destination == nil)
        .accessibilityLabel(label)
        .help(destination?.url.lastPathComponent ?? label)
        // Keep plain arrow keys available to the text editor while searching.
        .keyboardShortcut(searching ? nil : KeyboardShortcut(forward ? .rightArrow : .leftArrow, modifiers: []))
    }

    private var search: some View {
        HStack(spacing: 8) {
            Button { searching = true } label: { Image(systemName: "magnifyingglass") }
                .keyboardShortcut("f", modifiers: .command)
                .accessibilityLabel(engine.t(.searchRecent))
            TextField(engine.t(.searchRecent), text: $selection.query)
                .textFieldStyle(.plain)
                .focused($searching)
                .onSubmit { searching = false; browsing = true }
            if !selection.query.isEmpty {
                Button { selection.query = "" } label: { Image(systemName: "xmark.circle.fill") }
                    .accessibilityLabel(engine.t(.cancel))
            } else if !searching {
                Text(verbatim: "⌘F").font(.system(size: 11)).foregroundStyle(.secondary)
                    .accessibilityHidden(true)
            }
        }
        .buttonStyle(.plain)
        .font(.system(size: 13))
        .padding(.horizontal, 10)
        .frame(minWidth: 140, maxWidth: 214, minHeight: 32)
        .background(.white.opacity(0.055), in: RoundedRectangle(cornerRadius: 9))
        .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(searching ? coral : .white.opacity(0.10)))
    }

    private var expandButton: some View {
        Button { expanded.toggle() } label: {
            Image(systemName: expanded ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(.black.opacity(0.70))
                .frame(width: 32, height: 32)
                .background(.white.opacity(0.68), in: Circle())
                .overlay(Circle().strokeBorder(.black.opacity(0.10)))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(engine.t(expanded ? .shrinkPreview : .expandPreview))
        .help(engine.t(expanded ? .shrinkPreview : .expandPreview))
        .padding(14)
    }

    private func details(_ file: RecentFile) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                Text(file.url.lastPathComponent).font(.system(size: 15, weight: .semibold))
                    .lineLimit(1).truncationMode(.middle)
                Text(place(file)).font(.system(size: 12)).foregroundStyle(.secondary)
                    .lineLimit(1).truncationMode(.middle)
            }
            .help(file.url.path)
            Spacer(minLength: 4)
            Button { NSWorkspace.shared.activateFileViewerSelecting([file.url]) } label: {
                Image(systemName: "magnifyingglass").font(.system(size: 15))
                    .frame(width: 34, height: 34)
                    .background(.white.opacity(0.07), in: RoundedRectangle(cornerRadius: 9))
                    .contentShape(Rectangle())
            }
            .buttonStyle(SurfaceButton())
            .help(engine.t(.showInFinder)).accessibilityLabel(engine.t(.showInFinder))
            Button { engine.open([file.url]) } label: {
                HStack(spacing: 9) {
                    Text(engine.t(.openInSolidworks))
                    Image(systemName: "arrow.up.right").font(.system(size: 12, weight: .semibold))
                }
                .font(.system(size: 13, weight: .semibold))
                .lineLimit(1).minimumScaleFactor(0.85)
                .padding(.horizontal, 15).frame(height: 34)
                .foregroundStyle(.black.opacity(0.86))
                .background(.white.opacity(0.94), in: RoundedRectangle(cornerRadius: 9))
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .layoutPriority(1)
            .disabled(engine.blocked)
        }
        .padding(.horizontal, 16)
        .frame(height: 68)
    }

    private func place(_ file: RecentFile) -> String {
        var parts = [file.url.deletingLastPathComponent().lastPathComponent]
        if let size = file.revision?.size {
            parts.append(Int64(size).formatted(.byteCount(style: .file).locale(Locale(identifier: engine.language.rawValue))))
        }
        if file.date != .distantPast {
            parts.append(file.date.formatted(.relative(presentation: .named).locale(Locale(identifier: engine.language.rawValue))))
        }
        return parts.joined(separator: "  ·  ")
    }

    private func strip(_ files: [RecentFile], current: RecentFile) -> some View {
        ScrollViewReader { reader in
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 10) {
                    ForEach(files) { file in card(file, chosen: file.id == current.id).id(file.id) }
                }
            }
            .frame(height: 74)
            .focusable().focused($browsing).focusEffectDisabled()
            .onKeyPress(keys: [.leftArrow, .rightArrow]) { key in
                guard !searching, key.modifiers.intersection([.command, .option, .control, .shift]).isEmpty,
                      let index = files.firstIndex(where: { $0.id == current.id }) else { return .ignored }
                let next = index + (key.key == .rightArrow ? 1 : -1)
                if files.indices.contains(next) { selection.id = files[next].id }
                return .handled
            }
            .onChange(of: current.id, initial: true) { reader.scrollTo(current.id) }
        }
    }

    private func card(_ file: RecentFile, chosen: Bool) -> some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        return HStack(spacing: 11) {
            DocumentThumbnail(file: file)
                .frame(width: 56, height: 56)
                .clipShape(RoundedRectangle(cornerRadius: 7))
            VStack(alignment: .leading, spacing: 5) {
                Text(file.name).font(.system(size: 13, weight: .medium)).lineLimit(1).truncationMode(.middle)
                Text(file.kind.uppercased())
                    .font(.system(size: 10, weight: .medium, design: .monospaced)).tracking(0.5)
                    .foregroundStyle(chosen ? coral : .secondary)
            }
            Spacer(minLength: 0)
        }
        .padding(9)
        .frame(width: 212, height: 74)
        .background(chosen ? accent.opacity(0.14) : .white.opacity(0.045), in: shape)
        .overlay(shape.strokeBorder(chosen ? coral.opacity(0.9) : .white.opacity(0.09), lineWidth: chosen ? 1.5 : 1))
        .contentShape(Rectangle())
        .help(file.url.path)
        .onTapGesture(count: 2) { engine.open([file.url]) }
        .simultaneousGesture(TapGesture().onEnded { selection.id = file.id; browsing = true })
        .contextMenu {
            Button(engine.t(.openInSolidworks)) { engine.open([file.url]) }
            Button(engine.t(.showInFinder)) { NSWorkspace.shared.activateFileViewerSelecting([file.url]) }
            Divider()
            Button(engine.t(.removeFromList)) { engine.hideRecent(file) }
        }
        .onDrag { NSItemProvider(contentsOf: file.url) ?? NSItemProvider() }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(file.url.lastPathComponent)
        .accessibilityAddTraits(chosen ? [.isButton, .isSelected] : .isButton)
        .accessibilityAction { selection.id = file.id; browsing = true }
    }

    private var empty: some View {
        let filtered = !selection.query.isEmpty
        return VStack(spacing: 13) {
            Image(systemName: filtered ? "magnifyingglass" : "cube.transparent")
                .font(.system(size: 36, weight: .light))
                .foregroundStyle(coral)
                .accessibilityHidden(true)
            Text(engine.t(filtered ? .noMatches : .recentEmpty)).font(.system(size: 19, weight: .semibold))
            if filtered {
                Button(engine.t(.cancel)) { selection.query = "" }
            } else {
                Text(engine.t(.recentEmptyNote)).font(.system(size: 13)).foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(30)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.white.opacity(0.035), in: frame)
        .overlay(frame.strokeBorder(.white.opacity(0.09)))
    }
}
