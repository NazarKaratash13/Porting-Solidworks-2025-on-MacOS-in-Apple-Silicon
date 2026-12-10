import Foundation

enum LauncherReport {
    static func issue(version: String, os: OperatingSystemVersion, exitStatus: Int32?) -> URL {
        var url = URLComponents(string: "https://github.com/\(UpdateRelease.repository)/issues/new")!
        var body = """
        ### Steps to reproduce

        1.

        ### Expected and actual behavior


        ### Environment

        - Launcher: \(version)
        - macOS: \(os.majorVersion).\(os.minorVersion).\(os.patchVersion)
        - Architecture: arm64
        """
        if let exitStatus { body += "\n- Last SOLIDWORKS exit status: \(exitStatus)" }
        url.queryItems = [.init(name: "title", value: "SOLIDWORKS launcher issue"),
                          .init(name: "body", value: body)]
        return url.url!
    }
}
