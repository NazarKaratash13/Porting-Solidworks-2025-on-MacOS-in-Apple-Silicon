import Foundation
import Observation
import SwiftUI

/// The launcher's strings in the chosen language, switchable while running.
///
/// Views read it from the environment and call it like a function:
///
///     @Environment(Localizer.self) private var t
///     Text(t("files.title"))
///     Text(t("files.count", ["count": files.count]))
///
/// Messages come from `locales/<language>.json` through the core (fallbacks and plural rules there).
/// Messages without arguments are cached once per language; the others are formatted on demand and memoized.
@MainActor
@Observable
public final class Localizer {
    /// "auto" or a language id.
    public private(set) var choice: String
    /// The language in use ("ru", "zh-Hans").
    public private(set) var language: String
    public private(set) var languages: [LanguageInfo] = []

    @ObservationIgnored private var table: [String: String] = [:]
    @ObservationIgnored private var memo: [String: String] = [:]

    public init(choice: String = "auto") {
        self.choice = choice
        self.language = "en"
        languages = (try? CoreAPI.languages()) ?? []
        apply(choice)
    }

    public func set(_ choice: String) {
        guard choice != self.choice || table.isEmpty else { return }
        apply(choice)
    }

    private func apply(_ choice: String) {
        self.choice = choice
        let resolved = choice == "auto" ? CoreAPI.matchLanguage(Locale.preferredLanguages) : choice
        table = (try? CoreAPI.table(resolved)) ?? [:]
        memo = [:]
        language = resolved
    }

    public var locale: Locale { Locale(identifier: language) }

    public var layoutDirection: LayoutDirection {
        languages.first { $0.id == language }?.dir == "rtl" ? .rightToLeft : .leftToRight
    }

    public func callAsFunction(_ key: String) -> String {
        _ = language  // observed: views re-render when the language changes
        if let s = table[key] { return s }
        return CoreAPI.format(language, key, [:])
    }

    public func callAsFunction(_ key: String, _ args: [String: Any]) -> String {
        _ = language
        let signature = key + "|" + args.keys.sorted().map { "\($0)=\(args[$0]!)" }.joined(separator: "|")
        if let s = memo[signature] { return s }
        let s = CoreAPI.format(language, key, args)
        if memo.count > 2000 { memo.removeAll() }
        memo[signature] = s
        return s
    }

    /// The message, or nil when no catalog has the key (optional details, per-product overrides).
    public func optional(_ key: String, _ args: [String: Any] = [:]) -> String? {
        let s = args.isEmpty ? self(key) : self(key, args)
        return s == key ? nil : s
    }

    /// The first key of `keys` that exists ("setting.solidworks.units" before "setting.units").
    public func first(_ keys: [String], _ args: [String: Any] = [:]) -> String {
        for key in keys.dropLast() { if let s = optional(key, args) { return s } }
        return args.isEmpty ? self(keys.last ?? "") : self(keys.last ?? "", args)
    }

    /// The localized message of a core error.
    public func error(_ failure: Error) -> String {
        if let f = failure as? CoreFailure {
            let key = "error." + f.code
            let text = self(key)
            return text == key ? self("error.generic") : text
        }
        return self("error.generic")
    }
}
