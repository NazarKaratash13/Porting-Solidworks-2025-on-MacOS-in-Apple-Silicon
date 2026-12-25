import AppKit
import Observation
import PortKit

/// Recovery after a crash. While SOLIDWORKS runs, its auto-recover files are copied to the launcher's own folder
/// every minute; once it has gone, the launcher offers the documents it left unsaved. The core (autorecover.rs)
/// finds, copies and restores the files; nothing here changes a file of SOLIDWORKS.
@MainActor
@Observable
final class RecoveryController {
    /// A copy the user chose to restore.
    struct Item: Sendable {
        let document: RecoveryDocument
        let copy: RecoveryCopy
    }

    private static let interval: Duration = .seconds(60)
    /// Longer than the core waits for a file to be complete (SETTLE_SECONDS).
    private static let settle: Duration = .seconds(6)
    /// How often the core looks at every SOLIDWORKS program: the engine reports only the selected one.
    private static let poll: Duration = .seconds(10)

    weak var model: AppModel?
    private(set) var documents: [RecoveryDocument] = []
    /// Restored files by document id, for the open dialog.
    private(set) var restored: [String: URL] = [:]
    private(set) var loading = false
    private(set) var working = false
    /// An offer that waits until another dialog closes.
    @ObservationIgnored private var waiting = false
    @ObservationIgnored private var watcher: Task<Void, Never>?
    @ObservationIgnored private var rounds: Task<Void, Never>?
    @ObservationIgnored private var poller: Task<Void, Never>?
    /// Changes are applied one at a time, in order.
    @ObservationIgnored private var changes: Task<Void, Never>?
    /// The selected program runs (engine), any SOLIDWORKS runs (core), and what was last acted on.
    @ObservationIgnored private var engineRunning = false
    @ObservationIgnored private var coreRunning = false
    @ObservationIgnored private var running: Bool?
    /// "Could not copy" is said once per session of SOLIDWORKS, not every minute.
    @ObservationIgnored private var toldFailure = false

    /// Returns once the files a crash left are safe in the launcher's folder; the offer comes later.
    func start() async {
        guard watcher == nil, let model, !model.env.isPreview else { return }
        coreRunning = await Self.anyRunning()
        if !coreRunning, let result = await copyFiles(), result.busy > 0 {
            try? await Task.sleep(for: Self.settle)
            _ = await copyFiles()
        }
        let engine = model.engine
        watcher = Task { [weak self] in
            for await value in await engine.solidworksActivity() {
                guard let self else { return }
                self.engineRunning = value
                self.changed()
            }
        }
        poller = Task { [weak self] in
            while !Task.isCancelled {
                let value = await Self.anyRunning()
                guard let self else { return }
                self.coreRunning = value
                self.changed()
                do { try await Task.sleep(for: Self.poll) } catch { return }
            }
        }
    }

    /// Queues one look at the state; never two at once, so two rounds of copying cannot overlap.
    private func changed() {
        let previous = changes
        changes = Task { [weak self] in
            await previous?.value
            await self?.apply()
        }
    }

    private func apply() async {
        let now = engineRunning || coreRunning
        guard now != running else { return }
        running = now
        if now {
            // An offer held back behind another dialog could name a document that is open again.
            waiting = false
            keepCopying()
        } else {
            await finish()
        }
    }

    private func keepCopying() {
        guard rounds == nil else { return }
        toldFailure = false
        rounds = Task { [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: Self.interval) } catch { return }
                guard let self else { return }
                _ = await self.copyFiles()
            }
        }
    }

    /// SOLIDWORKS is not running: takes the last files, before its next start can delete them, and offers them.
    private func finish() async {
        // One round at a time: wait for the one under way.
        rounds?.cancel()
        await rounds?.value
        rounds = nil
        if let result = await copyFiles(), result.busy > 0 {
            try? await Task.sleep(for: Self.settle)
            _ = await copyFiles()
        }
        let found = await Self.find()
        guard found.contains(where: \.leftOpen) else { return }
        waiting = true
        presentWaiting(found)
    }

    private func copyFiles() async -> AutorecoverSnapshot? {
        let result = await Task.detached(priority: .utility) { try? CoreAPI.snapshotAutorecover() }.value
        if result?.failed.isEmpty != true, !toldFailure, let model {
            toldFailure = true
            model.show(notice: model.t("recovery.copy_failed"))
        }
        return result
    }

    private nonisolated static func anyRunning() async -> Bool {
        await Task.detached(priority: .userInitiated) { (try? CoreAPI.solidworksRunning()) ?? false }.value
    }

    private nonisolated static func find() async -> [RecoveryDocument] {
        await Task.detached(priority: .userInitiated) { (try? CoreAPI.recoveryDocuments()) ?? [] }.value
    }

    // MARK: Dialog

    /// Shows the offer unless another dialog is open; the main window calls again when that one closes.
    func dialogClosed() {
        guard waiting else { return }
        Task { presentWaiting(await Self.find()) }
    }

    private func presentWaiting(_ found: [RecoveryDocument]) {
        guard waiting, running == false, let model, model.modal == nil else { return }
        waiting = false
        let left = found.filter(\.leftOpen)
        guard !left.isEmpty else { return }
        documents = left
        restored = [:]
        model.modal = .recovery(offer: true)
        if !NSApp.isActive { NSApp.requestUserAttention(.informationalRequest) }
    }

    /// "Recover documents…" in the menu: every copy there is.
    func showAll() {
        guard let model else { return }
        documents = []
        restored = [:]
        loading = true
        model.modal = .recovery(offer: false)
        Task {
            documents = await Self.find()
            loading = false
        }
    }

    /// Stops offering these documents. Their copies stay in the menu's list.
    func dismiss() {
        let ids = documents.flatMap(\.offerIDs)
        model?.modal = nil
        Task.detached { CoreAPI.dismissRecovery(ids) }
    }

    // MARK: Restoring

    /// Saves each copy as a new document beside its original, or in a folder the user chooses when there is none.
    func restore(_ items: [Item]) async {
        guard let model, !working else { return }
        working = true
        defer { working = false }
        var chosen: URL?
        var asked = false
        var last: URL?
        for item in items {
            var folder = Self.originalFolder(item.document)
            if folder == nil {
                if !asked {
                    asked = true
                    chosen = chooseFolder()
                }
                folder = chosen
            }
            guard let folder else { continue }
            let name = fileName(item)
            let ids = item.document.offerIDs
            do {
                let path = try await Task.detached(priority: .userInitiated) {
                    let path = try CoreAPI.restoreCopy(item.copy.path, document: item.document.document,
                                                       to: folder.path, name: name)
                    CoreAPI.dismissRecovery(ids)
                    return path
                }.value
                let url = URL(fileURLWithPath: path)
                restored[item.document.id] = url
                last = url
            } catch {
                model.show(notice: model.t.error(error))
            }
        }
        if let last {
            await model.reloadRecents()
            model.files.select(last.path)
        }
    }

    func open(_ url: URL) {
        model?.modal = nil
        model?.open(urls: [url])
    }

    /// The folder of the original while it exists and can be written.
    private static func originalFolder(_ document: RecoveryDocument) -> URL? {
        guard let original = document.original else { return nil }
        let folder = URL(fileURLWithPath: original).deletingLastPathComponent()
        var isFolder: ObjCBool = false
        let fm = FileManager.default
        guard fm.fileExists(atPath: folder.path, isDirectory: &isFolder), isFolder.boolValue,
              fm.isWritableFile(atPath: folder.path) else { return nil }
        return folder
    }

    private func chooseFolder() -> URL? {
        guard let model else { return nil }
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.allowsMultipleSelection = false
        panel.directoryURL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first
        panel.message = model.t("recovery.choose_folder")
        panel.prompt = model.t("action.choose")
        return panel.runModal() == .OK ? panel.url : nil
    }

    /// "Propeller (recovered 2026-12-24 18-04)", in local time and without characters Windows forbids.
    private func fileName(_ item: Item) -> String? {
        guard let model else { return nil }
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd HH-mm"
        let name = (item.document.document as NSString).deletingPathExtension
        return model.t("recovery.file_name", ["name": name, "date": f.string(from: item.copy.date)])
    }

    // MARK: Example

    /// Documents for `--snapshot`, so the dialog can be looked at without a crash.
    func showExample() {
        func copy(_ id: String, _ minutes: Double) -> RecoveryCopy {
            RecoveryCopy(id: id, path: "/tmp/\(id).swar", source: "vault", size: 1_482_000,
                         modified: Date().timeIntervalSince1970 - minutes * 60, newerThanOriginal: true)
        }
        documents = [
            RecoveryDocument(document: "Propeller.SLDPRT", kind: "part", program: "solidworks.main",
                             original: "/Users/me/Documents/Drone/Propeller.SLDPRT", leftOpen: true, offerIDs: [],
                             copies: [copy("a", 4), copy("b", 14)]),
            RecoveryDocument(document: "Frame.SLDASM", kind: "assembly", program: "solidworks.main",
                             original: nil, leftOpen: true, offerIDs: [], copies: [copy("c", 9)]),
        ]
        restored = [:]
        model?.modal = .recovery(offer: true)
    }
}
