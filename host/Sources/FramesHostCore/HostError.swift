import Foundation

/// A failure the host reports to the client as
/// `{"ok": false, "code": …, "message": …}`. Codes are listed in PROTOCOL.md.
public struct HostError: Error, Equatable, Sendable {
    public let code: String
    public let message: String

    public init(_ code: String, _ message: String) {
        self.code = code
        self.message = message
    }

    public static func invalidRequest(_ message: String) -> HostError { HostError("invalid_request", message) }
    public static func invalidJob(_ message: String) -> HostError { HostError("invalid_job", message) }
    public static let protocolMismatch = HostError(
        "protocol_mismatch", "This Frames Capability Host speaks protocol \(FramesHost.protocolVersion)."
    )
    public static let requestTooLarge = HostError("request_too_large", "The request is larger than 1 MiB.")
    public static func unknownOp(_ op: String) -> HostError { HostError("unknown_op", "Unknown operation \"\(op)\".") }
    public static let busy = HostError(
        "busy", "Frames is already running \(FramesHost.maxRunningJobs) jobs. Try again when one finishes."
    )
    public static func spawnFailed(_ message: String) -> HostError { HostError("spawn_failed", message) }
    public static func engineMissing(_ message: String) -> HostError { HostError("engine_missing", message) }

    /// The JSON object sent back for this error.
    public var response: [String: Any] {
        var object: [String: Any] = ["ok": false, "code": code, "message": message]
        if code == "protocol_mismatch" {
            object["protocol"] = FramesHost.protocolVersion
        }
        return object
    }
}

/// Fixed facts about the host shared by both targets.
public enum FramesHost {
    public static let protocolVersion = 1
    public static let bundleIdentifier = "net.macstories.frames.capability-host"
    /// Used when the binary runs outside its bundle (tests, `swift run`).
    public static let fallbackVersion = "2.0.0"
    public static let maxRunningJobs = 4
}
