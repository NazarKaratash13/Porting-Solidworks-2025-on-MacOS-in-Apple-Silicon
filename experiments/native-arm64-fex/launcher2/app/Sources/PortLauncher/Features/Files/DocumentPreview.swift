import PortKit
import SwiftUI
#if PORT_BACKEND
import SceneKit
import SWQuickLook
#endif

/// The selected document: a model that turns with the mouse, or its picture. The picture also stands in
/// while the model is read, and stays for documents without a stored mesh.
struct DocumentPreview: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry
    let size: ThumbnailStore.Size

    var body: some View {
        #if PORT_BACKEND
        let loaded = model.models.model(for: entry)
        ZStack {
            if let loaded {
                ModelCanvas(loaded: loaded, language: t.language)
                    .accessibilityLabel(entry.name)
            } else {
                picture
                    .overlay(alignment: .bottomTrailing) {
                        if model.models.isLoading(entry) { ProgressView().controlSize(.small).padding(Space.s) }
                    }
            }
        }
        .task(id: "\(ModelStore.key(entry))|\(model.models.generation)") { await model.models.load(entry) }
        #else
        picture
        #endif
    }

    /// Double-click enlarges a picture; a model takes the double-click itself, to show all of it again.
    private var picture: some View {
        Thumbnail(entry: entry, size: size)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .contentShape(Rectangle())
            .onTapGesture(count: 2) { if entry.exists && size != .full { model.largePreview = true } }
    }
}

#if PORT_BACKEND
/// The 3D view of the Quick Look preview: drag to turn, scroll or pinch to zoom, double-click to fit.
private struct ModelCanvas: NSViewRepresentable {
    let loaded: LoadedModel
    let language: String

    func makeNSView(context: Context) -> SWModelView { SWModelView(frame: .zero) }

    func updateNSView(_ view: SWModelView, context: Context) {
        if view.model !== loaded.model { view.show(loaded.model, scene: loaded.scene) }
        if view.languages != [language] { view.languages = [language] }
    }

    static func dismantleNSView(_ view: SWModelView, coordinator: ()) { view.model = nil }
}
#endif
