import SwiftUI
import UniformTypeIdentifiers

struct AnsysCard: View {
    @ObservedObject var manager: AnsysManager
    let language: UILanguage
    let updating: Bool

    private func text(_ russian: String, _ english: String) -> String {
        language == .russian || language == .ukrainian ? russian : english
    }

    var body: some View {
        Card(title: "ANSYS Student 2027 R1", symbol: "waveform.path", badge: "Beta") {
            if let archive = manager.archive {
                Text(archive.lastPathComponent).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle)
            } else {
                Text(text("Выберите ZIP с дистрибутивом ANSYS Student 2027 R1.",
                          "Choose the ANSYS Student 2027 R1 distribution ZIP."))
                    .font(.system(size: 12)).foregroundStyle(.secondary)
            }
            if let available = manager.inventory?.available, let required = manager.inventory?.required {
                let a = Self.size(available), r = Self.size(required)
                Label(manager.canInstall ? text("Доступно \(a) ГБ. Для установки нужно \(r) ГБ.", "\(a) GB available. Installation needs \(r) GB.")
                      : text("Не хватает места: доступно \(a) ГБ, нужно \(r) ГБ с распаковкой.", "Not enough space: \(a) GB available, \(r) GB needed including extraction."),
                      systemImage: manager.canInstall ? "externaldrive" : "exclamationmark.triangle")
                    .font(.system(size: 12)).foregroundStyle(manager.canInstall ? Color.secondary : Color.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let error = manager.error {
                Text(error).font(.system(size: 12)).foregroundStyle(.orange).textSelection(.enabled)
            } else if let operation = manager.operation, operation != .status {
                HStack(spacing: 7) {
                    ProgressView().controlSize(.small)
                    Text(operation == .inspect ? text("Проверяю архив и свободное место…", "Checking media and available space…")
                         : operation == .run ? text("Сеанс Workbench", "Workbench session")
                         : text("Подготовка и запуск установщика…", "Preparing and opening the installer…"))
                }.font(.system(size: 12))
            } else if manager.finished == .install {
                Text(text("Установщик завершён. Проверьте запуск Workbench.", "Installer closed. Check Workbench startup.")).font(.system(size: 12))
            }
            ViewThatFits(in: .horizontal) {
                HStack { actions }
                VStack(alignment: .leading) { actions }
            }
            .disabled(manager.busy || updating)
            if manager.canProbe && !manager.canInstall {
                Text(text("«Проверить мастер» открывает окно установщика без пакетов Workbench и зависимостей.",
                          "Check wizard opens the installer without Workbench or prerequisite packages."))
                    .font(.system(size: 11)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
        .task { await manager.refresh() }
    }

    @ViewBuilder private var actions: some View {
        Button(text("Выбрать ZIP…", "Choose ZIP…"), action: selectArchive)
        Button(text("Установить", "Install")) { Task { await manager.perform(.install) } }.disabled(!manager.canInstall)
        if manager.canProbe && !manager.canInstall {
            Button(text("Проверить мастер", "Check wizard")) { Task { await manager.perform(.probe) } }
        }
        Button(text("Запустить Workbench", "Launch Workbench")) { Task { await manager.perform(.run) } }
            .disabled(!manager.installed)
    }

    private func selectArchive() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.zip]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if let archive = manager.archive { panel.directoryURL = archive.deletingLastPathComponent() }
        panel.begin { response in
            guard response == .OK, let url = panel.url else { return }
            Task { await manager.choose(url) }
        }
    }

    private static func size(_ bytes: Int64) -> String {
        (Double(bytes) / 1_000_000_000).formatted(.number.precision(.fractionLength(1)))
    }
}
