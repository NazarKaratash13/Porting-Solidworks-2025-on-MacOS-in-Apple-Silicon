import Foundation
import Observation
import PortKit

/// Recent documents with search, type filter, sort and selection. The selection survives filtering, so
/// clearing a search returns to the same document.
@MainActor
@Observable
final class FilesModel {
    enum Sort: String { case modified, name }
    enum ViewMode: String { case list, grid }

    private(set) var entries: [RecentEntry] = []
    var query = "" { didSet { if query != oldValue { keepSelectionVisible() } } }
    /// A document kind ("part"…) or nil for all.
    var filter: String? { didSet { keepSelectionVisible() } }
    var sort: Sort = .modified
    var viewMode: ViewMode = .list
    var selectionID: String?
    private(set) var loaded = false

    func restore(view: String, sort: String) {
        viewMode = ViewMode(rawValue: view) ?? .list
        self.sort = Sort(rawValue: sort) ?? .modified
    }

    func set(_ entries: [RecentEntry]) {
        self.entries = entries
        loaded = true
        if selectionID == nil || !entries.contains(where: { $0.id == selectionID }) {
            selectionID = entries.first?.id
        }
    }

    /// Search ignores case, accents and ё/е, and matches name, extension and folder.
    static func normalize(_ s: String) -> String {
        s.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
            .replacingOccurrences(of: "ё", with: "е")
    }

    var visible: [RecentEntry] {
        let words = Self.normalize(query).split(whereSeparator: \.isWhitespace).map(String.init)
        var list = entries.filter { e in
            if let filter, e.kind != filter { return false }
            if words.isEmpty { return true }
            let line = Self.normalize("\(e.name).\(e.ext) \(e.folderName) \(e.parent)")
            return words.allSatisfy { line.contains($0) }
        }
        if sort == .name {
            list.sort { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }
        return list
    }

    var selection: RecentEntry? {
        let v = visible
        return v.first { $0.id == selectionID } ?? v.first
    }

    func select(_ id: String) { selectionID = id }

    /// Arrow keys: by one in the list, by a row (`columns`) in the gallery.
    func move(by step: Int) {
        let v = visible
        guard !v.isEmpty else { return }
        let index = v.firstIndex { $0.id == selection?.id } ?? 0
        selectionID = v[min(max(index + step, 0), v.count - 1)].id
    }

    func clearSearch() {
        query = ""
        filter = nil
    }

    private func keepSelectionVisible() {
        if let s = selection { selectionID = s.id }
    }

    /// The kinds the filter tabs offer: those of the products, in catalog order.
    func kinds(products: [Product]) -> [String] {
        var out: [String] = []
        for p in products where entries.contains(where: { $0.product == p.id }) || p.id == "solidworks" {
            for f in p.filters where !out.contains(f) { out.append(f) }
        }
        return out
    }
}
