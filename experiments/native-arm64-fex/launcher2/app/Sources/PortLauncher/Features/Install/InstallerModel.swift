import Foundation
import Observation
import PortKit

/// The installation wizard: kit → disk → confirm → install → verify. Lives in `AppModel`, so closing the
/// window does not lose an installation in progress.
@MainActor
@Observable
final class InstallerModel {
    enum Step: Int, CaseIterable { case kit = 1, disk, confirm, install, verify }

    enum KitState: Equatable {
        case empty
        case inspecting
        case inspected(KitReport)
        case failed(String)
    }

    enum Progress: Equatable {
        case notStarted
        case waitingForWizard
        case installing(String)
        case verifying
        case finished(Program)
        case failed(String)
    }

    weak var model: AppModel?
    var step: Step = .kit
    private(set) var kitURL: URL?
    private(set) var kit: KitState = .empty
    private(set) var volumes: [Volume] = []
    var volumeID: URL?
    private(set) var progress: Progress = .notStarted
    private(set) var started: Date?
    var confirmingCancel = false
    var prepared = false
    /// The share compiled while a preparation runs.
    var preparing: Double?
    var prepareFailure: String?

    @ObservationIgnored private var mountPoint: URL?
    @ObservationIgnored private var task: Task<Void, Never>?

    var report: KitReport? { if case .inspected(let r) = kit { r } else { nil } }
    var product: Product? { model?.product(report?.product ?? model?.focusProduct?.id ?? "") ?? model?.focusProduct }
    var volume: Volume? { volumes.first { $0.id == volumeID } }
    var requiredBytes: Int64 { Int64(report?.requiredBytes ?? 27_000_000_000) }
    var isRunning: Bool {
        switch progress {
        case .waitingForWizard, .installing, .verifying: true
        default: false
        }
    }

    /// "SOLIDWORKS 2025"
    var folderName: String { "\(product?.name ?? "Program") \(report?.year.map(String.init) ?? "")".trimmingCharacters(in: .whitespaces) }

    /// "2025 SP5"
    var versionLabel: String? {
        guard let r = report, let year = r.year else { return nil }
        return [String(year), r.edition ?? ""].filter { !$0.isEmpty }.joined(separator: " ")
    }

    func hasSpace(_ v: Volume) -> Bool { v.available >= requiredBytes }

    // MARK: Kit

    func choose(_ url: URL) {
        guard !isRunning else { return }
        releaseMount()
        kitURL = url
        kit = .inspecting
        step = .kit
        progress = .notStarted
        task?.cancel()
        task = Task {
            do {
                var folder = url
                if ["iso", "dmg"].contains(url.pathExtension.lowercased()) {
                    folder = try await SystemServices.mount(image: url)
                    mountPoint = folder
                }
                let path = folder.path
                let report = try await Task.detached(priority: .userInitiated) { try CoreAPI.inspectKit(path: path) }.value
                // Inspection is quick; a short pause lets the user see what is being checked.
                try? await Task.sleep(for: .milliseconds(600))
                guard !Task.isCancelled else { return }
                kit = .inspected(report)
            } catch {
                kit = .failed((error as? CoreFailure)?.code ?? "kit_unreadable")
            }
        }
    }

    // MARK: Disks

    func loadVolumes() {
        volumes = SystemServices.volumes()
        if volumeID == nil || volume.map({ !hasSpace($0) }) == true {
            volumeID = (volumes.first(where: hasSpace) ?? volumes.first)?.id
        }
    }

    // MARK: Install

    func startInstall() {
        guard let model, let report, let volume else { return }
        step = .install
        progress = .waitingForWizard
        started = .now
        let plan = InstallPlan(product: report.product ?? model.focusProduct?.id ?? "solidworks", kit: report, volume: volume.url, folderName: folderName)
        task?.cancel()
        task = Task {
            for await event in model.engine.install(plan) {
                switch event {
                case .waitingForWizard: progress = .waitingForWizard
                case .installing(let stage):
                    if case .waitingForWizard = progress { started = .now }
                    progress = .installing(stage)
                case .verifying:
                    progress = .verifying
                    step = .verify
                case .finished(let program):
                    progress = .finished(program)
                    step = .verify
                    model.reloadPrograms()
                    if !model.programList.programs.contains(where: { $0.id == program.id }) {
                        model.programList.programs.append(program)
                    }
                case .failed(let code): progress = .failed(code)
                }
            }
            await unmount()
        }
    }

    func showWizard() {
        guard let model else { return }
        Task { await model.engine.showInstallerWizard() }
    }

    func cancel() {
        confirmingCancel = false
        if isRunning, let model { Task { await model.engine.cancelInstall() } }
        task?.cancel()
        reset()
    }

    func reset() {
        releaseMount()
        step = .kit
        kitURL = nil
        kit = .empty
        progress = .notStarted
        started = nil
        prepared = false
        preparing = nil
        prepareFailure = nil
    }

    /// Detaches the mounted image, taking it from `mountPoint` now so a new mount is never the one detached.
    private func releaseMount() {
        guard let point = mountPoint else { return }
        mountPoint = nil
        Task { await SystemServices.unmount(point) }
    }

    private func unmount() async {
        guard let point = mountPoint else { return }
        mountPoint = nil
        await SystemServices.unmount(point)
    }
}
