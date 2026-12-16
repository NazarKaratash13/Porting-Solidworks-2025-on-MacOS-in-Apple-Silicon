import SwiftUI

/// The documents opened lately: the chosen one in 3D, the others below it.
struct RecentView: View {
    @ObservedObject var engine: Engine
    let choose: () -> Void
    @State private var selection: String?

    private var selected: RecentFile? { engine.recents.first { $0.id == selection } ?? engine.recents.first }

    var body: some View {
        if let file = selected {
            VStack(spacing: 12) {
                DocumentView(engine: engine, file: file)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(.white.opacity(0.12)))
                details(file)
                strip
            }
        } else {
            empty
        }
    }

    private func details(_ file: RecentFile) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(file.url.lastPathComponent).font(.system(size: 15, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                Text(place(file)).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
            }
            .help(file.url.path)
            Spacer(minLength: 12)
            Button(action: choose) { Label(engine.t(.openFile), systemImage: "folder") }
            Button { NSWorkspace.shared.activateFileViewerSelecting([file.url]) } label: { Image(systemName: "magnifyingglass") }
                .help(engine.t(.showInFinder)).accessibilityLabel(engine.t(.showInFinder))
            Button { engine.open([file.url]) } label: {
                Label(engine.t(.openInSolidworks), systemImage: "arrow.up.forward.app").lineLimit(1)
            }
            .buttonStyle(.borderedProminent).tint(accent)
        }
        .controlSize(.large)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func place(_ file: RecentFile) -> String {
        let folder = (file.url.deletingLastPathComponent().path as NSString).abbreviatingWithTildeInPath
        return file.date == .distantPast ? folder
            : file.date.formatted(.relative(presentation: .named).locale(Locale(identifier: engine.language.rawValue))) + " · " + folder
    }

    private var strip: some View {
        ScrollViewReader { reader in
            ScrollView(.horizontal, showsIndicators: false) {
                LazyHStack(spacing: 10) {
                    ForEach(engine.recents) { file in card(file).id(file.id) }
                }
                .padding(.vertical, 3).padding(.horizontal, 2)
            }
            .frame(height: 116)
            .onMoveCommand { direction in
                guard let current = engine.recents.firstIndex(where: { $0.id == selected?.id }) else { return }
                let next = current + (direction == .right ? 1 : direction == .left ? -1 : 0)
                guard engine.recents.indices.contains(next) else { return }
                selection = engine.recents[next].id
                withAnimation { reader.scrollTo(engine.recents[next].id) }
            }
            .focusable().focusEffectDisabled()
        }
    }

    private func card(_ file: RecentFile) -> some View {
        let chosen = file.id == selected?.id
        return VStack(spacing: 4) {
            DocumentThumbnail(file: file)
                .frame(width: 132, height: 84)
                .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous)
                    .strokeBorder(chosen ? accent : .white.opacity(0.12), lineWidth: chosen ? 2.5 : 1))
            Text(file.name).font(.system(size: 11, weight: chosen ? .semibold : .regular)).lineLimit(1).truncationMode(.middle)
                .foregroundStyle(chosen ? .primary : .secondary).frame(width: 128)
        }
        .contentShape(Rectangle())
        .help(file.url.path)
        .onTapGesture(count: 2) { engine.open([file.url]) }
        .simultaneousGesture(TapGesture().onEnded { selection = file.id })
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
        .accessibilityAction { selection = file.id }
    }

    private var empty: some View {
        VStack(spacing: 13) {
            Image(systemName: "cube.transparent")
                .font(.system(size: 32, weight: .light))
                .foregroundStyle(Color(red: 1, green: 0.53, blue: 0.57))
                .frame(width: 72, height: 72)
                .background(accent.opacity(0.13), in: RoundedRectangle(cornerRadius: 19))
                .overlay(RoundedRectangle(cornerRadius: 19).strokeBorder(accent.opacity(0.3)))
                .accessibilityHidden(true)
            Text(engine.t(.recentEmpty)).font(.system(size: 20, weight: .semibold))
            Text(engine.t(.recentEmptyNote)).font(.system(size: 12)).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Button(action: choose) { Label(engine.t(.openFile), systemImage: "folder") }
                .controlSize(.large).padding(.top, 4)
        }
        .padding(30)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.white.opacity(0.035), in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.white.opacity(0.09)))
    }
}
