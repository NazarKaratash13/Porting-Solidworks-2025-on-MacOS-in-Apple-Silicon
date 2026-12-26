import AppKit
import PortKit
import SwiftUI

/// "Report a problem": a description, what to attach, and a preview of exactly what leaves the Mac.
/// Paths, document names, the user's name, serial numbers and addresses are hidden by the core (redact.rs).
struct ReportDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @State private var text = ""
    @State private var includeLaunch = true
    @State private var includeLogs = true
    @State private var includeSystem = true
    @State private var saving = false
    @State private var picture: URL?

    var body: some View {
        Dialog(title: t("report.title"), subtitle: t("report.subtitle"), width: 600) {
            VStack(alignment: .leading, spacing: Space.m) {
                ZStack(alignment: .topLeading) {
                    TextEditor(text: $text)
                        .font(Typography.body)
                        .scrollContentBackground(.hidden)
                        .scrollIndicators(.never)
                        .padding(Space.s)
                    if text.isEmpty {
                        Text(t("report.placeholder")).font(Typography.body).foregroundStyle(Palette.sub)
                            .padding(.horizontal, Space.s + 5).padding(.vertical, Space.s).allowsHitTesting(false)
                    }
                }
                .frame(height: 96)
                .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m))

                VStack(alignment: .leading, spacing: Space.s) {
                    check($includeLaunch, t("report.include_launch"))
                    check($includeLogs, t("report.include_logs"))
                    check($includeSystem, t("report.include_system"))
                }

                if model.env.reportDSN != nil { PictureField(picture: $picture) }

                Text(t("report.preview")).font(Typography.caption).foregroundStyle(Palette.sub)
                ScrollView {
                    Text(report).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(Palette.ink)
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled).padding(Space.s)
                }
                .frame(height: 150)
                .background(Palette.panel, in: RoundedRectangle(cornerRadius: Radius.s))
                .overlay(RoundedRectangle(cornerRadius: Radius.s).strokeBorder(Palette.line.opacity(0.7)))
                Label(t("report.privacy"), systemImage: "lock").font(Typography.small).foregroundStyle(Palette.sub)
            }
        } footer: {
            Button(t("action.copy")) { copy() }.buttonStyle(.plainText)
            Button(t("report.save")) { save() }.buttonStyle(.secondary).disabled(saving)
            if model.env.repository != nil {
                Button(t("report.github")) { openGitHub() }.buttonStyle(model.env.reportDSN == nil ? .primary : .secondary)
            }
            if model.env.reportDSN != nil {
                Button(t("incident.send")) { send() }.buttonStyle(.primary)
                    .disabled(saving || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    private func check(_ value: Binding<Bool>, _ title: String) -> some View {
        Toggle(title, isOn: value).toggleStyle(.checkbox).font(Typography.label)
    }

    /// The text that is copied, saved and sent: always redacted.
    private var report: String {
        var lines: [String] = []
        let env = model.env
        lines.append("Port Launcher \(env.appVersion) (\(env.build)) · core \(env.coreVersion) · engine \(model.engine.kind)")
        if includeSystem {
            let os = ProcessInfo.processInfo.operatingSystemVersion
            lines.append("macOS \(os.majorVersion).\(os.minorVersion).\(os.patchVersion) · \(Self.machine()) · \(ProcessInfo.processInfo.physicalMemory >> 30) GB · \(t.language)")
            for p in model.programList.programs {
                lines.append("program: \(model.title(of: p)) · \(p.status)")
            }
        }
        if includeLaunch, let s = model.launches.last {
            lines.append("")
            lines.append("launch: \(model.title(of: s.program)) · \(s.document == nil ? "no document" : "document ." + (s.document?.pathExtension ?? ""))")
            for step in s.steps {
                lines.append("  \(Formats(t: t).time(step.ts))  \(step.step)  \(step.state)\(step.code.map { "  " + $0 } ?? "")\(step.detail.map { "  " + $0 } ?? "")")
            }
        }
        if !text.isEmpty {
            lines.append("")
            lines.append(text)
        }
        return CoreAPI.redact(lines.joined(separator: "\n"), names: [NSFullUserName(), NSUserName()])
    }

    static func machine() -> String {
        var size = 0
        sysctlbyname("hw.model", nil, &size, nil, 0)
        var buffer = [CChar](repeating: 0, count: max(size, 1))
        sysctlbyname("hw.model", &buffer, &size, nil, 0)
        return String(cString: buffer)
    }

    private func copy() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(report, forType: .string)
        model.show(notice: t("notice.copied"))
    }

    /// The report and (redacted) recent logs, zipped where the user chooses.
    private func save() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "port-report-\(ActivityDialog.isoDay(.now)).zip"
        panel.allowedContentTypes = [.zip]
        guard panel.runModal() == .OK, let destination = panel.url else { return }
        saving = true
        let text = report
        let logs = includeLogs ? [model.env.logsFolder, model.env.home.appendingPathComponent("Library/Logs/SOLIDWORKS-ARM64")] : []
        let names = [NSFullUserName(), NSUserName()]
        Task {
            let ok = await Task.detached(priority: .userInitiated) {
                ReportArchive.write(report: text, logFolders: logs, names: names, to: destination)
            }.value
            saving = false
            if ok {
                SystemServices.reveal([destination.path])
                model.show(notice: t("report.saved"))
            } else {
                model.show(notice: t("error.generic"))
            }
        }
    }

    /// What the user wrote comes first: its first line is the title of the report.
    private func send() {
        saving = true
        let words = CoreAPI.redact(text, names: [NSFullUserName(), NSUserName()])
        Task {
            if await model.incidents.send(nil, comment: words + "\n\n" + report, picture: picture) { model.modal = nil }
            saving = false
        }
    }

    private func openGitHub() {
        copy()
        guard let repo = model.env.repository, let url = URL(string: "https://github.com/\(repo)/issues/new") else { return }
        NSWorkspace.shared.open(url)
        model.show(notice: t("report.github_pasted"))
    }
}

/// Builds the zip with `ditto` (keeps it a normal zip that GitHub accepts).
enum ReportArchive {
    static func write(report: String, logFolders: [URL], names: [String], to destination: URL) -> Bool {
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent("port-report-\(UUID().uuidString)", isDirectory: true)
        let root = folder.appendingPathComponent("port-report", isDirectory: true)
        defer { try? fm.removeItem(at: folder) }
        do {
            try fm.createDirectory(at: root, withIntermediateDirectories: true)
            try report.write(to: root.appendingPathComponent("report.txt"), atomically: true, encoding: .utf8)
            // The newest text logs, up to 12 files of at most 2 MB, redacted like the report.
            var files: [(URL, Date)] = []
            for logs in logFolders {
                guard let e = fm.enumerator(at: logs, includingPropertiesForKeys: [.contentModificationDateKey, .fileSizeKey]) else { continue }
                for case let url as URL in e where ["log", "txt", "jsonl", "json"].contains(url.pathExtension.lowercased()) {
                    let v = try? url.resourceValues(forKeys: [.contentModificationDateKey, .fileSizeKey])
                    if (v?.fileSize ?? 0) < 2 << 20 { files.append((url, v?.contentModificationDate ?? .distantPast)) }
                }
            }
            for (i, (url, _)) in files.sorted(by: { $0.1 > $1.1 }).prefix(12).enumerated() {
                guard let text = try? String(contentsOf: url, encoding: .utf8) else { continue }
                let clean = CoreAPI.redact(text, names: names)
                try clean.write(to: root.appendingPathComponent("log-\(i + 1).\(url.pathExtension)"), atomically: true, encoding: .utf8)
            }
            try? fm.removeItem(at: destination)
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/ditto")
            process.arguments = ["-c", "-k", "--keepParent", root.path, destination.path]
            try process.run()
            process.waitUntilExit()
            return process.terminationStatus == 0
        } catch {
            return false
        }
    }
}
