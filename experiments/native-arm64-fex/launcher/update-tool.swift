// update-tool: the release side of the launcher's signed updates (Sources/Updates.swift reads them).
//
//   update-tool keygen KEY              a new Ed25519 key: the private half to KEY (0600), the public half printed
//   update-tool public KEY              prints the public half of KEY
//   update-tool sign KEY PAYLOAD OUT    signs the JSON object in PAYLOAD into the feed file OUT
//   update-tool verify FEED PUBLIC      checks FEED against a base64 public key and prints its payload
//
// A feed file is {"format": 1, "payload": base64 of the JSON bytes, "signature": base64 Ed25519 signature
// of those bytes}. The payload travels as signed bytes, so nothing depends on how JSON is formatted.
import CryptoKit
import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(1)
}

func privateKey(_ path: String) -> Curve25519.Signing.PrivateKey {
    guard let text = try? String(contentsOfFile: path, encoding: .utf8),
          let raw = Data(base64Encoded: text.trimmingCharacters(in: .whitespacesAndNewlines)),
          let key = try? Curve25519.Signing.PrivateKey(rawRepresentation: raw) else { fail("\(path) is not an update key") }
    return key
}

func write(_ object: [String: Any], to path: String) {
    guard let data = try? JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys]),
          (try? (data + Data("\n".utf8)).write(to: URL(fileURLWithPath: path), options: .atomic)) != nil
    else { fail("Cannot write \(path)") }
}

let arguments = Array(CommandLine.arguments.dropFirst())
switch (arguments.first, arguments.count) {
case ("keygen", 2):
    let path = arguments[1]
    // A launcher trusts only the keys it was built with: a replaced key would end every update.
    guard !FileManager.default.fileExists(atPath: path) else { fail("\(path) exists; a release key is never replaced") }
    let key = Curve25519.Signing.PrivateKey()
    guard FileManager.default.createFile(atPath: path, contents: Data((key.rawRepresentation.base64EncodedString() + "\n").utf8),
                                         attributes: [.posixPermissions: 0o600]) else { fail("Cannot write \(path)") }
    print(key.publicKey.rawRepresentation.base64EncodedString())
case ("public", 2):
    print(privateKey(arguments[1]).publicKey.rawRepresentation.base64EncodedString())
case ("sign", 4):
    let key = privateKey(arguments[1])
    guard let payload = FileManager.default.contents(atPath: arguments[2]),
          (try? JSONSerialization.jsonObject(with: payload)) is [String: Any] else { fail("\(arguments[2]) is not a JSON object") }
    guard let signature = try? key.signature(for: payload) else { fail("Signing failed") }
    write(["format": 1, "payload": payload.base64EncodedString(), "signature": signature.base64EncodedString()], to: arguments[3])
case ("verify", 3):
    guard let data = FileManager.default.contents(atPath: arguments[1]),
          let feed = try? JSONSerialization.jsonObject(with: data) as? [String: Any], feed["format"] as? Int == 1,
          let payload = (feed["payload"] as? String).flatMap({ Data(base64Encoded: $0) }),
          let signature = (feed["signature"] as? String).flatMap({ Data(base64Encoded: $0) }) else { fail("Not a feed file") }
    guard let raw = Data(base64Encoded: arguments[2]), let key = try? Curve25519.Signing.PublicKey(rawRepresentation: raw)
    else { fail("Not a public key") }
    guard key.isValidSignature(signature, for: payload) else { fail("The signature does not match") }
    print(String(decoding: payload, as: UTF8.self))
default:
    fail("usage: update-tool keygen KEY | public KEY | sign KEY PAYLOAD OUT | verify FEED PUBLIC")
}
