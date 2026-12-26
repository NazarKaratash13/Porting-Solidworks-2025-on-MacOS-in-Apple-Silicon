import PortKit
import SwiftUI

/// The documents SOLIDWORKS left unsaved (`offer`), or every copy the launcher has.
struct RecoveryDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let offer: Bool
    /// The copy chosen for a document; its newest one until the user picks another.
    @State private var chosen: [String: String] = [:]

    var body: some View {
        let recovery = model.recovery
        let left = recovery.documents.filter { $0.isNamed && recovery.restored[$0.id] == nil }
        Dialog(title: t("recovery.title"), subtitle: t(offer ? "recovery.offer" : "recovery.list"), width: 620) {
            if recovery.documents.isEmpty {
                HStack {
                    if recovery.loading { Spinner() } else {
                        Text(t("recovery.none")).font(Typography.body).foregroundStyle(Palette.sub)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .frame(maxWidth: .infinity, minHeight: 60, alignment: .leading)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(recovery.documents) { document in
                            row(document)
                            if document.id != recovery.documents.last?.id { Hairline() }
                        }
                    }
                }
                .frame(maxHeight: 320)
                .fixedSize(horizontal: false, vertical: true)
            }
        } footer: {
            if offer, !left.isEmpty {
                Button(t("recovery.dismiss")) { recovery.dismiss() }.buttonStyle(.plainText)
            }
            Button(t("action.close")) { model.modal = nil }.buttonStyle(.secondary)
            if offer, left.count > 1 {
                Button(t("recovery.restore_all")) { restore(left) }
                    .buttonStyle(.primary).disabled(recovery.working)
            }
        }
    }

    private func row(_ document: RecoveryDocument) -> some View {
        let f = Formats(t: t)
        let copy = selected(document)
        return HStack(spacing: Space.m) {
            VStack(alignment: .leading, spacing: 3) {
                Text(document.isNamed ? document.document : t("recovery.unnamed"))
                    .font(Typography.label).foregroundStyle(Palette.ink).lineLimit(1).truncationMode(.middle)
                Text(detail(document, copy)).font(Typography.small).foregroundStyle(Palette.sub)
                    .lineLimit(1).truncationMode(.middle)
            }
            .help(document.original ?? copy?.path ?? "")
            Spacer(minLength: Space.s)
            if let url = model.recovery.restored[document.id] {
                StatusLabel(text: t("recovery.restored"), tone: .success)
                Button(t("action.open")) { model.recovery.open(url) }.buttonStyle(.port(.secondary, .small))
            } else if let copy {
                if document.copies.count > 1 {
                    PortPicker(options: document.copies.map(\.id),
                               selection: Binding(get: { copy.id }, set: { chosen[document.id] = $0 }),
                               title: { id in document.copies.first { $0.id == id }.map { f.longDate($0.date) } ?? id })
                } else {
                    Text(f.longDate(copy.date)).font(Typography.small).foregroundStyle(Palette.sub)
                }
                if document.isNamed {
                    Button(t("recovery.restore")) { restore([document]) }
                        .buttonStyle(.port(.secondary, .small)).disabled(model.recovery.working)
                } else {
                    // Its name does not say what it is, so the launcher cannot give it the right extension.
                    Button(t("action.reveal")) { SystemServices.reveal([copy.path]) }.buttonStyle(.port(.secondary, .small))
                }
            }
        }
        .padding(.vertical, Space.s + 2)
    }

    private func selected(_ document: RecoveryDocument) -> RecoveryCopy? {
        document.copies.first { $0.id == chosen[document.id] } ?? document.copies.first
    }

    private func detail(_ document: RecoveryDocument, _ copy: RecoveryCopy?) -> String {
        guard document.isNamed else { return copy.map { ($0.path as NSString).lastPathComponent } ?? "" }
        guard let original = document.original else { return t("recovery.no_original") }
        if copy?.newerThanOriginal == false { return t("recovery.older") }
        let folder = (original as NSString).deletingLastPathComponent
        return (folder as NSString).abbreviatingWithTildeInPath
    }

    private func restore(_ documents: [RecoveryDocument]) {
        let items = documents.compactMap { d in selected(d).map { RecoveryController.Item(document: d, copy: $0) } }
        Task { await model.recovery.restore(items) }
    }
}
