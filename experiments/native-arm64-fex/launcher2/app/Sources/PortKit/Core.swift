import CPortCore
import Foundation

/// An error from the core. `code` is stable and has a translation `error.<code>`.
public struct CoreFailure: Error, Decodable, Sendable, Equatable, LocalizedError {
    public let code: String
    public let message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }

    public var errorDescription: String? { "\(code): \(message)" }
}

/// The bridge to the Rust core: one C call per method, JSON in and out (see core/port-core/src/api.rs).
/// Thread-safe; calls take microseconds except where `CoreAPI` says otherwise.
public enum Core {
    private struct Envelope<R: Decodable>: Decodable {
        let ok: R?
        let error: CoreFailure?
    }

    public struct NoArguments: Encodable, Sendable {
        public init() {}
    }

    static let encoder = JSONEncoder()
    static let decoder = JSONDecoder()

    public static func call<R: Decodable>(_ method: String, _ arguments: some Encodable = NoArguments(),
                                          as type: R.Type = R.self) throws -> R {
        let json: String
        if arguments is NoArguments {
            json = ""
        } else {
            let data = try encoder.encode(arguments)
            json = String(decoding: data, as: UTF8.self)
        }
        return try raw(method, json, as: type)
    }

    /// Arguments built from a dictionary (`JSONSerialization` types).
    public static func call<R: Decodable>(_ method: String, dictionary: [String: Any], as type: R.Type = R.self) throws -> R {
        let data = try JSONSerialization.data(withJSONObject: dictionary)
        return try raw(method, String(decoding: data, as: UTF8.self), as: type)
    }

    static func raw<R: Decodable>(_ method: String, _ json: String, as type: R.Type) throws -> R {
        guard let pointer = port_core_call(method, json) else {
            throw CoreFailure(code: "no_response", message: method)
        }
        defer { port_core_free(pointer) }
        let length = strlen(pointer)
        let data = Data(bytesNoCopy: UnsafeMutableRawPointer(pointer), count: length, deallocator: .none)
        let envelope = try decoder.decode(Envelope<R>.self, from: data)
        if let error = envelope.error { throw error }
        guard let value = envelope.ok else { throw CoreFailure(code: "empty_result", message: method) }
        return value
    }

    public static var version: String { String(cString: port_core_version()) }
}
