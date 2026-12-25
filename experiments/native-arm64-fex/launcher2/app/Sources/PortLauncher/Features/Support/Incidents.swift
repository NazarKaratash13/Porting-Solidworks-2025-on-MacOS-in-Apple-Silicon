import AppKit
import Observation
import PortKit
import SwiftUI

/// What went wrong in SOLIDWORKS sessions (the engine writes it down) and sending it to the port's developer.
/// The setting "reports" decides: ask about each failure, always send, or never. Nothing is sent before the user
/// chose, a picture only when they took one, and a build without an address (`reportDSN`) sends nothing.
@MainActor
@Observable
final class IncidentController {
    weak var model: AppModel?
    @ObservationIgnored private var checking = false

    static var names: [String] { [NSFullUserName(), NSUserName(), Host.current().localizedName ?? ""] }

    /// After a session and at start: sends or asks about what is new.
    func check() {
        guard let model, model.env.reportDSN != nil, !checking else { return }
        let mode = model.settings.launcher.reports ?? "ask"
        guard mode != "never" else { return }
        checking = true
        Task {
            defer { checking = false }
            let new = await Task.detached(priority: .utility) { CoreAPI.incidents() }.value.filter { $0.state == "new" }
            if mode == "always" {
                var sent = Set<String>()
                for incident in new.prefix(5) {
                    // One report of a defect is enough for a version of the port.
                    if incident.known || !sent.insert(incident.title).inserted {
                        CoreAPI.markIncident(incident.id, "dismissed")
                    } else if await !send(incident, comment: "", picture: nil, quiet: true) {
                        break
                    }
                }
            } else if let incident = new.first(where: { ["crash", "hang", "exit"].contains($0.kind) && !$0.known }), model.modal == nil {
                // A display defect the watch noticed, or a helper program, is no reason to interrupt the user.
                model.modal = .incident(incident)
            }
        }
    }

    func dismiss(_ incident: Incident) { CoreAPI.markIncident(incident.id, "dismissed") }

    /// True once the server has taken the report. An incident that could not be sent stays new.
    func send(_ incident: Incident?, comment: String, picture: URL?, quiet: Bool = false) async -> Bool {
        guard let model, let dsn = model.env.reportDSN else { return false }
        let names = Self.names, language = model.t.language, version = model.env.appVersion, id = incident?.id
        do {
            let report = try await Task.detached(priority: .userInitiated) {
                try CoreAPI.report(incident: id, comment: comment, picture: picture, names: names, language: language,
                                   version: version, dsn: dsn)
            }.value
            let body = URL(fileURLWithPath: report.body)
            defer { try? FileManager.default.removeItem(at: body) }
            guard let url = URL(string: report.url) else { throw URLError(.badURL) }
            var request = URLRequest(url: url, timeoutInterval: 60)
            request.httpMethod = "POST"
            request.setValue("application/x-sentry-envelope", forHTTPHeaderField: "Content-Type")
            request.setValue(report.auth, forHTTPHeaderField: "X-Sentry-Auth")
            let (_, response) = try await URLSession.shared.upload(for: request, fromFile: body)
            guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
            if let id { CoreAPI.markIncident(id, "sent") }
            if !quiet { model.show(notice: model.t("incident.sent")) }
            return true
        } catch {
            if !quiet { model.show(notice: model.t("incident.failed")) }
            return false
        }
    }
}

/// "Send a report about the failure?": everything it holds can be read here first.
struct IncidentDialog: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    let incident: Incident
    @State private var comment = ""
    @State private var picture: URL?
    @State private var always = false
    @State private var sending = false
    @State private var preview = ""

    var body: some View {
        Dialog(title: t("incident.title"), subtitle: t("incident.subtitle"), width: 600) {
            VStack(alignment: .leading, spacing: Space.m) {
                Text(incident.title).font(Typography.mono).foregroundStyle(Palette.ink)
                    .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                TextField(t("incident.comment"), text: $comment, axis: .vertical)
                    .textFieldStyle(.plain).font(Typography.body).lineLimit(2...4).padding(Space.s)
                    .background(Palette.field, in: RoundedRectangle(cornerRadius: Radius.m))
                PictureField(picture: $picture)
                Text(t("report.preview")).font(Typography.caption).foregroundStyle(Palette.sub)
                // A text view: the report can have thousands of lines.
                TextEditor(text: .constant(preview))
                    .font(.system(size: 11, design: .monospaced)).scrollContentBackground(.hidden).padding(Space.s)
                    .frame(height: 150)
                    .background(Palette.panel, in: RoundedRectangle(cornerRadius: Radius.s))
                Label(t("report.privacy"), systemImage: "lock").font(Typography.small).foregroundStyle(Palette.sub)
                Toggle(t("incident.always"), isOn: $always).toggleStyle(.checkbox).font(Typography.label)
            }
        } footer: {
            Button(t("incident.dismiss")) {
                model.incidents.dismiss(incident)
                model.modal = nil
            }
            .buttonStyle(.secondary)
            Button(t("incident.send")) { send() }.buttonStyle(.primary).disabled(sending)
        }
        .task {
            let id = incident.id, names = IncidentController.names
            preview = await Task.detached { CoreAPI.previewIncident(id, names: names) }.value
        }
    }

    private func send() {
        sending = true
        if always { model.update(["launcher": ["reports": "always"]]) }
        Task {
            if await model.incidents.send(incident, comment: comment, picture: picture) { model.modal = nil }
            sending = false
        }
    }
}

/// A picture of one window, which the user picks and sees before it goes with a report.
struct PictureField: View {
    @Environment(AppModel.self) private var model
    @Environment(Localizer.self) private var t
    @Binding var picture: URL?
    @State private var picking = false

    var body: some View {
        #if PORT_BACKEND
        HStack(spacing: Space.m) {
            if let picture, let image = NSImage(contentsOf: picture) {
                Image(nsImage: image).resizable().scaledToFit().frame(maxWidth: 160, maxHeight: 90)
                Button(t("incident.picture_remove")) { self.picture = nil }.buttonStyle(.port(.secondary, .small))
            } else {
                Button(t("incident.picture")) { take() }.buttonStyle(.port(.secondary, .small)).disabled(picking)
            }
            Text(t("incident.picture_note")).font(Typography.small).foregroundStyle(Palette.sub)
                .fixedSize(horizontal: false, vertical: true)
        }
        #endif
    }

    #if PORT_BACKEND
    private func take() {
        guard let engine = model.engine as? NativeEngine else { return }
        picking = true
        Task {
            defer { picking = false }
            do {
                guard let png = try await engine.backend.pictureOfWindow() else { return }
                let file = FileManager.default.temporaryDirectory.appendingPathComponent("port-picture-\(UUID().uuidString).png")
                try png.write(to: file)
                picture = file
            } catch {
                model.show(notice: t("error.generic"))
            }
            NSApp.activate()
        }
    }
    #endif
}
