import Foundation

/// How far a start of SOLIDWORKS has come, from what the engine has recorded.
public enum StartProgress {
    /// Whether SOLIDWORKS can be worked with. The engine says so itself; when it cannot tell (the bridge ended,
    /// or a session of an older launcher), the window counts.
    public static func isReady(_ steps: [LaunchStep], hasWindow: Bool) -> Bool {
        let told = steps.first { $0.step == "ready" }?.state
        return told == "ok" || (hasWindow && (steps.isEmpty || told != nil))
    }

    /// How many recent starts the usual time is taken from.
    public static let remembered = 5

    /// The middle one of the recent starts, in seconds: one slow start after a reboot does not move it.
    public static func usual(_ seconds: [Double]) -> Double? {
        seconds.isEmpty ? nil : seconds.sorted()[seconds.count / 2]
    }

    /// Longer than usual: SOLIDWORKS may be waiting for an answer in a window of its own.
    public static func isSlow(_ elapsed: Double, usual: Double?) -> Bool {
        elapsed >= (usual.map { $0 * 2 } ?? 70)
    }
}
