import AppKit
import UniformTypeIdentifiers
import os

@MainActor
private final class FeatureRow: NSObject {
    let node: TreeNode
    let depth: Int
    let children: [FeatureRow]
    init(_ node: TreeNode, depth: Int) {
        self.node = node
        self.depth = depth
        children = node.children.map { FeatureRow($0, depth: depth + 1) }
    }
}

@MainActor
final class Workbench: NSWindowController, NSOutlineViewDataSource, NSOutlineViewDelegate, NSMenuItemValidation {
    private let config: ProbeConfig
    private let outline = NSOutlineView()
    private let progress = NSProgressIndicator()
    private let status = NSTextField(labelWithString: "Connecting to SOLIDWORKS…")
    private let fileName = NSTextField(labelWithString: "")
    private let volume = NSTextField(labelWithString: "")
    private let depth = NSTextField()
    private let openButton = NSButton(title: "Open…", target: nil, action: nil)
    private let rebuild = NSButton(title: "Rebuild", target: nil, action: nil)
    private let save = NSButton(title: "Change Depth and Save Copy…", target: nil, action: nil)
    private let signpost = OSSignposter(subsystem: "local.swv3.native", category: "Workbench")
    private var transport: ProbeStream?
    private var tree: ModelTree?
    private var rows: [FeatureRow] = []
    private var model: ProbeReply?
    private var originalCommandActive = false
    private var applyingSelection = false
    private var userOperation = false
    private var modelRequestPending = false
    private var dirty = 0
    private var lastSequence = 0
    private var documentGeneration = 0
    private var connected = false

    init(config: ProbeConfig) {
        self.config = config
        let size = NSSize(width: 920, height: 610)
        let window = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                              styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        super.init(window: window)
        window.title = "SOLIDWORKS 2025 V3"
        window.contentView = makeContent(size)
        window.contentMinSize = NSSize(width: 690, height: 470)
        window.setContentSize(size)
        window.center()
        updateActions()
        connect()
    }

    required init?(coder: NSCoder) { fatalError("Storyboard initialization is unsupported") }

    // Native window/panel layout adapted from the archived AppKit workbench.
    private func makeContent(_ size: NSSize) -> NSView {
        let root = NSView(frame: NSRect(origin: .zero, size: size))
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.documentView = outline
        let column = NSTableColumn(identifier: NSUserInterfaceItemIdentifier("feature"))
        column.title = "FeatureManager"
        outline.addTableColumn(column)
        outline.outlineTableColumn = column
        outline.dataSource = self
        outline.delegate = self
        outline.rowSizeStyle = .medium
        let sidebar = NSVisualEffectView()
        sidebar.material = .sidebar
        sidebar.blendingMode = .withinWindow
        scroll.translatesAutoresizingMaskIntoConstraints = false
        sidebar.addSubview(scroll)
        NSLayoutConstraint.activate([
            scroll.leadingAnchor.constraint(equalTo: sidebar.leadingAnchor, constant: 9),
            scroll.trailingAnchor.constraint(equalTo: sidebar.trailingAnchor, constant: -8),
            scroll.topAnchor.constraint(equalTo: sidebar.topAnchor, constant: 6),
            scroll.bottomAnchor.constraint(equalTo: sidebar.bottomAnchor, constant: -6),
            sidebar.widthAnchor.constraint(equalToConstant: 285)
        ])

        openButton.target = self
        openButton.action = #selector(openFile(_:))
        rebuild.target = self
        rebuild.action = #selector(rebuildPart(_:))
        save.target = self
        save.action = #selector(changeDepth(_:))
        depth.alignment = .right
        depth.setAccessibilityLabel("Extrusion depth in millimeters")
        depth.widthAnchor.constraint(equalToConstant: 96).isActive = true
        let field = NSStackView(views: [NSTextField(labelWithString: "Extrusion depth"), depth, NSTextField(labelWithString: "mm")])
        field.spacing = 7
        let actions = NSStackView(views: [openButton, rebuild])
        actions.spacing = 8
        fileName.font = .systemFont(ofSize: 24, weight: .semibold)
        fileName.lineBreakMode = .byTruncatingMiddle
        let detail = NSStackView(views: [actions, fileName, volume, field, save,
            NSTextField(wrappingLabelWithString: "Compatibility Fallback · The original viewport is in the SOLIDWORKS window.")])
        detail.orientation = .vertical
        detail.alignment = .leading
        detail.spacing = 15
        detail.edgeInsets = NSEdgeInsets(top: 23, left: 25, bottom: 15, right: 25)
        let body = NSStackView(views: [sidebar, detail])
        body.orientation = .horizontal
        body.alignment = .top
        body.spacing = 0
        sidebar.heightAnchor.constraint(equalTo: body.heightAnchor).isActive = true

        progress.style = .spinning
        progress.controlSize = .small
        progress.isDisplayedWhenStopped = false
        status.lineBreakMode = .byTruncatingTail
        status.font = .systemFont(ofSize: 11)
        let footer = NSStackView(views: [progress, status])
        footer.edgeInsets = NSEdgeInsets(top: 0, left: 12, bottom: 0, right: 12)
        footer.alignment = .centerY
        let divider = NSBox()
        divider.boxType = .separator
        for view in [body, footer, divider] {
            view.translatesAutoresizingMaskIntoConstraints = false
            root.addSubview(view)
            view.leadingAnchor.constraint(equalTo: root.leadingAnchor).isActive = true
            view.trailingAnchor.constraint(equalTo: root.trailingAnchor).isActive = true
        }
        NSLayoutConstraint.activate([
            body.topAnchor.constraint(equalTo: root.topAnchor),
            body.bottomAnchor.constraint(equalTo: divider.topAnchor),
            divider.bottomAnchor.constraint(equalTo: footer.topAnchor),
            divider.heightAnchor.constraint(equalToConstant: 1),
            footer.bottomAnchor.constraint(equalTo: root.bottomAnchor),
            footer.heightAnchor.constraint(equalToConstant: 31),
        ])
        return root
    }

    private func connect() {
        transport = ProbeStream(config, event: { [weak self] event in
            Task { @MainActor in self?.receive(event) }
        }, failure: { [weak self] error in
            Task { @MainActor in
                self?.connected = false
                self?.show(error.message)
                self?.updateActions()
            }
        })
        transport?.start()
    }

    func disconnect() { transport?.stop() }

    private func receive(_ event: ProbeEvent) {
        if event.kind == "ready" {
            connected = true
            updateActions()
            dirty |= 1
        } else if event.kind == "invalidate", let sequence = event.sequence, sequence > lastSequence {
            if sequence != lastSequence + 1 { dirty |= 1 }
            lastSequence = sequence
            let mask = event.mask ?? 1
            if mask & 1 != 0 { documentGeneration += 1 }
            dirty |= mask
        }
        refreshIfNeeded()
    }

    private func refreshIfNeeded() {
        guard connected, !userOperation, !modelRequestPending, dirty != 0 else { return }
        let flags = dirty
        let generation = documentGeneration
        dirty = 0
        modelRequestPending = true
        let request: [String]
        if flags & 9 != 0 { request = ["snapshot", "D1@Boss-Extrude1"] }
        else if flags & 4 != 0 {
            request = ["selection-state"]
            dirty |= flags & 2
        } else { request = ["command-state"] }
        send(request) { [weak self] result in
            guard let self else { return }
            modelRequestPending = false
            if generation != documentGeneration { refreshIfNeeded(); return }
            switch result {
            case .success(let reply):
                switch request[0] {
                case "snapshot": apply(reply)
                case "selection-state":
                    if model?.path == reply.path { applySelection(reply.selection) }
                default: originalCommandActive = reply.running_command?.ui_active ?? true
                }
                updateActions()
            case .failure(let error):
                if request[0] == "snapshot" {
                    clearModel()
                    dirty |= 2
                    updateActions()
                }
                show(error.message)
            }
            refreshIfNeeded()
        }
    }

    private func apply(_ reply: ProbeReply) {
        let interval = signpost.beginInterval("Apply cached model")
        defer { signpost.endInterval("Apply cached model", interval) }
        let firstSnapshot = model == nil
        let changedDocument = model?.path != reply.path
        model = reply
        fileName.stringValue = reply.title ?? "SOLIDWORKS document"
        originalCommandActive = reply.running_command?.ui_active ?? true
        if let measured = reply.geometry {
            volume.stringValue = "Volume  " + (measured.volume_m3 * 1e9).formatted(.number.precision(.fractionLength(2))) + " mm³"
        } else { volume.stringValue = "" }
        if let metres = reply.verified_dimension?.metres {
            depth.stringValue = (metres * 1000).formatted(.number.grouping(.never).precision(.fractionLength(0...6)))
        } else { depth.stringValue = "" }
        if changedDocument || tree != reply.feature_tree {
            tree = reply.feature_tree
            rows = tree?.nodes.map { FeatureRow($0, depth: 0) } ?? []
            applyingSelection = true
            outline.reloadData()
            for row in rows { outline.expandItem(row) }
            applyingSelection = false
        }
        applySelection(reply.selection)
        if firstSnapshot { show("SOLIDWORKS document connected.") }
    }

    private func clearModel() {
        model = nil
        tree = nil
        rows = []
        applyingSelection = true
        outline.reloadData()
        applyingSelection = false
        fileName.stringValue = ""
        volume.stringValue = ""
        depth.stringValue = ""
    }

    private func applySelection(_ selection: OriginalSelection?) {
        let selected = selection?.items.compactMap(\.name).first
        applyingSelection = true
        defer { applyingSelection = false }
        let index = (0..<outline.numberOfRows).first { index in
            (outline.item(atRow: index) as? FeatureRow).map { $0.depth == 1 && $0.node.text == selected } ?? false
        }
        if let index {
            outline.selectRowIndexes(IndexSet(integer: index), byExtendingSelection: false)
        } else { outline.deselectAll(nil) }
    }

    @objc func openFile(_ sender: Any?) {
        guard let window, connected, !userOperation else { return }
        let panel = NSOpenPanel()
        panel.directoryURL = config.root
        panel.allowsMultipleSelection = false
        panel.allowedContentTypes = ["sldprt", "sldasm", "slddrw"].compactMap { UTType(filenameExtension: $0) }
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self, response == .OK, let url = panel.url else { return }
            do { operation(["open", try config.workspacePath(url, existing: true)]) }
            catch { show(error.localizedDescription) }
        }
    }

    @objc func rebuildPart(_ sender: Any?) {
        if let path = model?.path, canEdit { operation(["rebuild", path]) }
    }

    @objc func changeDepth(_ sender: Any?) {
        guard let window, let path = model?.path, canChangeDepth else { return }
        let raw = depth.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: ",", with: ".")
        guard let mm = Double(raw), mm.isFinite, mm > 0, mm <= 10000 else {
            show("Enter an extrusion depth from 0 to 10,000 mm, excluding zero.")
            return
        }
        let panel = NSSavePanel()
        panel.directoryURL = URL(fileURLWithPath: String(path.dropFirst(2)).replacingOccurrences(of: "\\", with: "/")).deletingLastPathComponent()
        panel.allowedContentTypes = [UTType(filenameExtension: "sldprt") ?? .data]
        panel.nameFieldStringValue = "IPC-Native-Result.sldprt"
        panel.beginSheetModal(for: window) { [weak self] response in
            guard let self, response == .OK, let url = panel.url else { return }
            do {
                let output = try config.workspacePath(url, existing: false)
                operation(["edit-fixture", path, output, "D1@Boss-Extrude1", String(mm / 1000)])
            } catch { show(error.localizedDescription) }
        }
    }

    private func operation(_ fields: [String]) {
        guard !userOperation else { return }
        userOperation = true
        progress.startAnimation(nil)
        updateActions()
        show("Waiting for original SOLIDWORKS…")
        send(fields) { [weak self] result in
            guard let self else { return }
            userOperation = false
            progress.stopAnimation(nil)
            switch result {
            case .success(let reply):
                if fields[0] == "select-feature" { applySelection(reply.selection) }
                else { dirty |= 1 }
                show(reply.saved == nil ? "SOLIDWORKS confirmed the operation." : "SOLIDWORKS saved the new SLDPRT.")
            case .failure(let error): show(error.message)
            }
            updateActions()
            refreshIfNeeded()
        }
    }

    private var canEdit: Bool { connected && !userOperation && !originalCommandActive && model?.path != nil }
    private var canChangeDepth: Bool {
        canEdit && (model?.path?.lowercased().hasSuffix("\\ipc-control.sldprt") ?? false)
            && model?.verified_dimension?.metres != nil
    }

    private func send(_ request: [String], completion: @MainActor @escaping (Result<ProbeReply, ProbeError>) -> Void) {
        transport?.request(request) { result in
            Task { @MainActor in completion(result) }
        }
    }

    private func show(_ message: String) { status.stringValue = message }

    private func updateActions() {
        openButton.isEnabled = connected && !userOperation && !originalCommandActive
        rebuild.isEnabled = canEdit
        save.isEnabled = canChangeDepth
        depth.isEnabled = canChangeDepth
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        if item.action == #selector(openFile(_:)) { return connected && !userOperation && !originalCommandActive }
        if item.action == #selector(rebuildPart(_:)) { return canEdit }
        if item.action == #selector(changeDepth(_:)) { return canChangeDepth }
        return true
    }

    func outlineView(_ outlineView: NSOutlineView, numberOfChildrenOfItem item: Any?) -> Int {
        (item as? FeatureRow)?.children.count ?? rows.count
    }
    func outlineView(_ outlineView: NSOutlineView, child index: Int, ofItem item: Any?) -> Any {
        (item as? FeatureRow)?.children[index] ?? rows[index]
    }
    func outlineView(_ outlineView: NSOutlineView, isItemExpandable item: Any) -> Bool {
        (item as? FeatureRow).map { !$0.children.isEmpty } ?? false
    }
    func outlineView(_ outlineView: NSOutlineView, viewFor tableColumn: NSTableColumn?, item: Any) -> NSView? {
        guard let row = item as? FeatureRow else { return nil }
        let label = NSTextField(labelWithString: row.node.text ?? "")
        label.lineBreakMode = .byTruncatingTail
        return label
    }
    func outlineViewSelectionDidChange(_ notification: Notification) {
        let interval = signpost.beginInterval("Local selection input")
        defer { signpost.endInterval("Local selection input", interval) }
        guard !applyingSelection, canEdit, let path = model?.path,
              let row = outline.item(atRow: outline.selectedRow) as? FeatureRow,
              row.depth == 1, row.node.object_type == 1, let name = row.node.text else { return }
        operation(["select-feature", path, name])
    }
}
