import AppKit
import Foundation
import Observation
import PortKit

/// Checks the signed feed at start and every six hours (when allowed), downloads and verifies an update.
///
/// Swapping the app bundle itself is `UpdateInstaller`'s job; in preview builds it is simulated, in production
/// it is the 0.7.x procedure (backups, signature check, keep the replaced version for "Go back"), see
/// docs/UPDATES.md.
@MainActor
@Observable
final class UpdateController {
    enum State: Equatable {
        case idle
        case checking
        case upToDate(Date)
        case available(Release)
        case downloading(Double)
        case ready(Release)
        case failed(String)
        case disabled
    }

    weak var model: AppModel?
    private(set) var state: State = .idle
    private(set) var lastCheck: Date?
    @ObservationIgnored private var timer: Task<Void, Never>?

    var available: Release? {
        switch state {
        case .available(let r), .ready(let r): r
        default: nil
        }
    }

    func start() {
        guard let model else { return }
        if model.env.updateKeys.isEmpty && !model.env.isPreview { state = .disabled }
        timer?.cancel()
        timer = Task { [weak self] in
            try? await Task.sleep(for: .seconds(4))
            while !Task.isCancelled {
                if let self, self.model?.settings.launcher.checkUpdates == true { await self.check(manual: false) }
                try? await Task.sleep(for: .seconds(6 * 3600))
            }
        }
    }

    func check(manual: Bool) async {
        guard let model else { return }
        let env = model.env
        // GitHub's releases/latest never points at a prerelease, so the beta channel reads the fixed "beta"
        // release first and falls back to the stable feeds (docs/UPDATES.md).
        let beta = model.settings.launcher.channel == "beta"
            ? env.repository.map { ["https://github.com/\($0)/releases/download/beta/update.json"] } ?? []
            : []
        let feeds = beta + model.settings.launcher.feeds + env.updateFeeds
        guard !feeds.isEmpty, !env.updateKeys.isEmpty else {
            // A preview build has no release key: there is nothing it could trust.
            state = manual ? .upToDate(.now) : state
            lastCheck = .now
            return
        }
        state = .checking
        var lastError = "feed_unreachable"
        for feed in feeds {
            guard let url = URL(string: feed) else { continue }
            do {
                var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
                request.setValue("PortLauncher/\(env.appVersion)", forHTTPHeaderField: "User-Agent")
                let (data, response) = try await URLSession.shared.data(for: request)
                guard (response as? HTTPURLResponse)?.statusCode == 200, data.count < 1 << 20 else { continue }
                let os = ProcessInfo.processInfo.operatingSystemVersion
                let release = try CoreAPI.checkUpdate(UpdateCheck(
                    feed: String(decoding: data, as: UTF8.self), keys: env.updateKeys, product: env.updateProduct,
                    currentVersion: env.appVersion, systemVersion: "\(os.majorVersion).\(os.minorVersion).\(os.patchVersion)",
                    language: model.t.language, acceptPrerelease: model.settings.launcher.channel == "beta"))
                lastCheck = .now
                // Nothing new on the beta feed: the stable feeds may still have a newer release.
                if beta.contains(feed) && !release.newer { continue }
                if !release.feeds.isEmpty { model.update(["launcher": ["feeds": release.feeds]]) }
                let skipped = !manual && model.settings.launcher.skippedVersion == release.version
                if release.newer && !skipped {
                    state = .available(release)
                    if !manual && model.modal == nil { model.modal = .update(release) }
                } else {
                    state = .upToDate(.now)
                }
                if manual, release.newer { model.modal = .update(release) }
                return
            } catch {
                lastError = (error as? CoreFailure)?.code ?? "feed_unreachable"
            }
        }
        state = .failed(lastError)
        lastCheck = .now
    }

    func skip(_ release: Release) {
        model?.update(["launcher": ["skipped_version": release.version]])
        model?.modal = nil
        state = .upToDate(.now)
    }

    /// Downloads, verifies and installs. In preview builds every step is simulated.
    func install(_ release: Release) {
        guard let model else { return }
        state = .downloading(0)
        Task {
            if !model.env.canSelfUpdate {
                for step in 1...20 {
                    try? await Task.sleep(for: .milliseconds(90))
                    state = .downloading(Double(step) / 20)
                }
                state = .ready(release)
                return
            }
            #if PORT_BACKEND
            if let native = model.engine as? NativeEngine, let url = URL(string: release.archive.url) {
                if let error = await native.backend.installUpdate(
                    url: url, version: release.version, size: release.archive.size, digest: release.archive.sha256,
                    notes: release.notes, language: model.t.language, page: release.page.flatMap(URL.init(string:))
                ) {
                    state = .failed("download_failed")
                    model.show(notice: error)
                }
                return
            }
            #endif
            state = .failed("download_failed")
        }
    }

    func rollback() async {
        guard let model else { return }
        #if PORT_BACKEND
        if let native = model.engine as? NativeEngine {
            model.modal = nil
            if let error = await native.backend.rollbackUpdate() { model.show(notice: error) }
            return
        }
        #endif
        model.unavailable("rollback")
    }

    /// For the developer menu: show the update dialog with a sample release.
    func simulateAvailable() {
        guard let model else { return }
        let release = Release(version: "0.8.1", newer: true,
                              archive: UpdateArchive(url: "https://example.invalid/update.zip", size: 188_743_680, sha256: String(repeating: "0", count: 64)),
                              notes: model.t("whatsnew.sample_notes"))
        state = .available(release)
        model.modal = .update(release)
    }
}
