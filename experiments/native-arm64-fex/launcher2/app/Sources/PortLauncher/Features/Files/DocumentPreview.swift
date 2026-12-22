import PortKit
import SwiftUI
#if PORT_BACKEND
import PDFKit
import SceneKit
import SWQuickLook
#endif

/// The selected document: a model that turns with the mouse, the sheets of a drawing, or its
/// picture. The picture also stands in while the document is read, and stays when it stores nothing to draw.
struct DocumentPreview: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let entry: RecentEntry
    let size: ThumbnailStore.Size

    var body: some View {
        #if PORT_BACKEND
        Group {
            switch model.documents.document(for: entry) {
            case .model(let mesh, let scene):
                ModelCanvas(model: mesh, scene: scene, language: t.language).accessibilityLabel(entry.name)
            case .drawing(let sheets, let incomplete):
                DrawingCanvas(sheets: sheets, incomplete: incomplete, language: t.language).accessibilityLabel(entry.name)
            case nil:
                picture.overlay(alignment: .bottomTrailing) {
                    if model.documents.isLoading(entry) { ProgressView().controlSize(.small).padding(Space.s) }
                }
            }
        }
        .task(id: "\(DocumentStore.key(entry))|\(model.documents.generation)") {
            let fonts = model.program(for: entry)?.prefix.map { URL(fileURLWithPath: $0).appendingPathComponent("drive_c/windows/Fonts") }
            await model.documents.load(entry, fonts: fonts)
        }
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
    let model: SWStoredModel
    let scene: SCNScene
    let language: String

    func makeNSView(context: Context) -> SWModelView { SWModelView(frame: .zero) }

    func updateNSView(_ view: SWModelView, context: Context) {
        if view.model !== model { view.show(model, scene: scene) }
        if view.languages != [language] { view.languages = [language] }
    }

    static func dismantleNSView(_ view: SWModelView, coordinator: ()) { view.model = nil }
}

/// The sheets of a drawing: lines and text stay sharp at every zoom.
private struct DrawingCanvas: NSViewRepresentable {
    let sheets: PDFDocument
    let incomplete: Bool
    let language: String

    func makeNSView(context: Context) -> SWDrawingView { SWDrawingView(frame: .zero) }

    func updateNSView(_ view: SWDrawingView, context: Context) {
        if view.document !== sheets { view.document = sheets }
        view.incomplete = incomplete
        if view.languages != [language] { view.languages = [language] }
    }

    static func dismantleNSView(_ view: SWDrawingView, coordinator: ()) { view.document = nil }
}
#endif
