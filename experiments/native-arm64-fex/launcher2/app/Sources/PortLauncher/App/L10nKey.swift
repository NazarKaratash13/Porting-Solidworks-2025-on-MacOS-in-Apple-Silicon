/// Marks a localization key that is passed around as data (rows of a table, buttons built in a loop), so
/// `port-cli l10n-check` finds it like a `t("…")` call. Returns the key unchanged.
@inline(__always) func L(_ key: String) -> String { key }
