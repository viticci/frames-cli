import Foundation

/// The bundled Frames engine: Python, the `frames` script, and `runner.py`.
public struct Engine: Sendable {
    public let python: URL
    public let frames: URL
    public let runner: URL

    /// Paths inside an app bundle's `Contents/Resources`.
    public init(resources: URL) {
        python = resources.appendingPathComponent("Python/bin/python3")
        frames = resources.appendingPathComponent("Engine/frames")
        runner = resources.appendingPathComponent("Engine/runner.py")
    }

    /// The first missing piece, or nil when all three are present.
    public var missingPiece: String? {
        let manager = FileManager.default
        if !manager.isExecutableFile(atPath: python.path) { return python.path }
        if !manager.fileExists(atPath: frames.path) { return frames.path }
        if !manager.fileExists(atPath: runner.path) { return runner.path }
        return nil
    }

    /// `engine` in the `status` reply.
    public func statusPayload() -> [String: Any] {
        let version = Engine.version(ofFramesScript: frames)
        return [
            "python": python.path,
            "frames": frames.path,
            "runner": runner.path,
            "version": version ?? NSNull(),
            "ok": missingPiece == nil && version != nil,
        ]
    }

    /// The engine's version, from its `VERSION = "…"` line, without running it.
    public static func version(ofFramesScript url: URL) -> String? {
        guard let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
        return version(fromSource: text)
    }

    public static func version(fromSource text: String) -> String? {
        for line in text.split(separator: "\n", omittingEmptySubsequences: true) {
            guard line.hasPrefix("VERSION") else { continue }
            var rest = line.dropFirst("VERSION".count).drop { $0 == " " || $0 == "\t" }
            guard rest.first == "=" else { continue }
            rest = rest.dropFirst().drop { $0 == " " || $0 == "\t" }
            guard let quote = rest.first, quote == "\"" || quote == "'" else { continue }
            let body = rest.dropFirst()
            guard let end = body.firstIndex(of: quote) else { continue }
            let value = String(body[..<end])
            return value.isEmpty ? nil : value
        }
        return nil
    }

    /// Folders searched for ffmpeg and ffprobe, in order.
    public static let toolFolders = ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"]

    /// The fixed `PATH` every runner gets.
    public static let runnerPath = "/opt/homebrew/bin:/usr/local/bin:/opt/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

    public static func findTool(_ name: String) -> String? {
        toolFolders
            .map { "\($0)/\(name)" }
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }
}
