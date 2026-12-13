import SwiftUI

/// An available update with its notes, or what the update just installed did.
struct UpdateView: View {
    @ObservedObject var engine: Engine
    @ObservedObject var updates: LauncherUpdates
    let sheet: UpdateSheet
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .top, spacing: 14) {
                Image(nsImage: NSApp.applicationIconImage)
                    .resizable()
                    .frame(width: 56, height: 56)
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.title3.bold())
                    Text(subtitle).font(.callout).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if let notes, !notes.isEmpty {
                ScrollView {
                    Text(notes)
                        .font(.system(size: 13))
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                }
                .frame(minHeight: 80, maxHeight: 240)
                .background(RoundedRectangle(cornerRadius: 8).fill(.white.opacity(0.06)))
            }
            if case .offer = sheet {
                Label(engine.t(.updateKeeps), systemImage: "lock.shield")
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            buttons
        }
        .padding(22)
        .frame(width: 520)
        .preferredColorScheme(.dark)
    }

    private var title: String {
        switch sheet {
        case .offer(let release): String(format: engine.t(.updateAvailable), release.version)
        case .installed(let record): String(format: engine.t(.updatedTitle), record.to)
        }
    }

    private var subtitle: String {
        switch sheet {
        case .offer: String(format: engine.t(.updateYours), Engine.version)
        case .installed(let record): String(format: engine.t(.updatedNote), record.from)
        }
    }

    private var notes: String? {
        let language = engine.language.rawValue
        switch sheet {
        case .offer(let release): return release.notes(language)
        case .installed(let record):
            return record.notes[language] ?? record.notes[String(language.prefix { $0 != "-" })] ?? record.notes["en"]
        }
    }

    @ViewBuilder private var buttons: some View {
        HStack {
            switch sheet {
            case .offer(let release):
                Button(engine.t(.updateSkip)) {
                    updates.skip()
                    dismiss()
                }
                if let page = release.page {
                    Button(engine.t(.releaseNotes)) { NSWorkspace.shared.open(page) }
                }
                Spacer()
                Button(engine.t(.updateLater)) { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button(engine.t(.updateRestart)) {
                    dismiss()
                    Task { await updates.install(engine: engine) }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(engine.installingUpdate)
            case .installed:
                Spacer()
                Button(engine.t(.ok)) { dismiss() }.keyboardShortcut(.defaultAction)
            }
        }
    }
}
