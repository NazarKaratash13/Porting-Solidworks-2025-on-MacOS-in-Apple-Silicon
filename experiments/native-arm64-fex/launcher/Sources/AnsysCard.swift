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
        VStack(alignment: .leading, spacing: 13) {
            HStack(spacing: 12) {
                Image(systemName: "waveform.path")
                    .font(.system(size: 21, weight: .semibold)).foregroundStyle(amber)
                    .frame(width: 40, height: 40)
                    .background(amber.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 5) {
                    HStack(spacing: 8) {
                        Text(verbatim: "ANSYS Student 2027 R1").font(.system(size: 16, weight: .semibold)).foregroundStyle(Color.primary)
                        Tag("Beta").foregroundStyle(amber)
                    }
                    if let archive = manager.archive {
                        Text(archive.lastPathComponent).lineLimit(1).truncationMode(.middle).help(archive.path)
                    } else if manager.installed {
                        Text(text("Workbench установлен", "Workbench installed"))
                    } else {
                        Text(text("Выберите ZIP с дистрибутивом ANSYS Student.", "Choose the ANSYS Student distribution ZIP."))
                    }
                }
                .font(.system(size: 12)).foregroundStyle(.secondary)
                .frame(maxWidth: .infinity, alignment: .leading)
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
                HStack(spacing: 10) { actions }
                VStack(alignment: .leading, spacing: 8) { actions }
            }
            .disabled(manager.busy || updating)
            if manager.canProbe && !manager.canInstall {
                Divider()
                HStack(spacing: 14) {
                    Text(text("Проверка откроет только мастер установки. Пакеты Workbench и зависимости в неё не входят.",
                              "The wizard check opens setup only. It excludes Workbench and prerequisite packages."))
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 0)
                    Button(text("Проверить мастер", "Check wizard")) { Task { await manager.perform(.probe) } }
                        .disabled(manager.busy || updating)
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(LinearGradient(colors: [amber.opacity(0.08), .white.opacity(0.04)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing),
                    in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(amber.opacity(0.19)))
        .task { await manager.refresh() }
    }

    @ViewBuilder private var actions: some View {
        action(text("Выбрать ZIP…", "Choose ZIP…"), icon: "folder", highlight: !manager.canInstall && !manager.installed,
               perform: selectArchive)
        action(text("Установить", "Install"), icon: "arrow.down.circle", highlight: manager.canInstall && !manager.installed) {
            Task { await manager.perform(.install) }
        }.disabled(!manager.canInstall)
        action(text("Запустить Workbench", "Launch Workbench"), icon: "play.fill", highlight: manager.installed) {
            Task { await manager.perform(.run) }
        }.disabled(!manager.installed)
    }

    private func action(_ label: String, icon: String, highlight: Bool, perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            Label(label, systemImage: icon)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(highlight ? .black : .white)
                .padding(.horizontal, 12).frame(height: 32)
                .background(highlight ? amber : .white.opacity(0.09), in: RoundedRectangle(cornerRadius: 9))
                .contentShape(Rectangle())
        }
        .buttonStyle(SurfaceButton())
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
