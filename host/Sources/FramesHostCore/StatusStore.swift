import Darwin
import Foundation

/// Reads and writes a job's `status.json` under the shared status lock.
///
/// Every writer (client, runner, host) follows the same rule: take an
/// exclusive `flock` on `status.json.lock`, read the current status, leave
/// it alone if it is already terminal, otherwise write the new value to a
/// temporary file and rename it over `status.json`. `createdAt` survives.
public enum StatusStore {
    public static let terminal: Set<String> = ["completed", "failed", "cancelled"]

    /// The `error.code` the host uses for a runner that stopped early.
    public static let runnerStoppedCode = -32603

    public static func timestamp(_ date: Date = Date()) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        formatter.timeZone = TimeZone(identifier: "UTC")
        return formatter.string(from: date)
    }

    /// The current status object, or nil when missing or unreadable.
    public static func read(jobDir: URL) -> [String: Any]? {
        guard let data = try? readRegularFile(jobDir.appendingPathComponent("status.json")),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return nil
        }
        return object
    }

    public static func isTerminal(_ status: [String: Any]?) -> Bool {
        guard let value = status?["status"] as? String else { return false }
        return terminal.contains(value)
    }

    /// Moves the job to a terminal `status` unless it already reached one.
    /// Returns true when it wrote.
    @discardableResult
    public static func finish(
        jobDir: URL,
        status: String,
        message: String,
        error: (code: Int, message: String)? = nil,
        now: Date = Date()
    ) throws -> Bool {
        try withLock(jobDir: jobDir) {
            let current = read(jobDir: jobDir)
            if isTerminal(current) { return false }
            var next = current ?? [:]
            let stamp = timestamp(now)
            if next["createdAt"] == nil { next["createdAt"] = stamp }
            next["status"] = status
            next["statusMessage"] = message
            next["lastUpdatedAt"] = stamp
            if let error {
                next["error"] = ["code": error.code, "message": error.message]
            }
            let data = try JSONSerialization.data(withJSONObject: next, options: [.sortedKeys])
            try writeAtomically(data, to: jobDir.appendingPathComponent("status.json"))
            return true
        }
    }

    /// Writes `failed` for a runner that exited without a terminal status.
    @discardableResult
    public static func markRunnerStopped(jobDir: URL, exitCode: Int32, now: Date = Date()) throws -> Bool {
        let message = "The Frames job runner stopped (exit code \(exitCode)) before it finished."
        return try finish(
            jobDir: jobDir, status: "failed", message: message,
            error: (runnerStoppedCode, message), now: now
        )
    }

    /// Runs `body` while holding an exclusive `flock` on `status.json.lock`.
    public static func withLock<T>(jobDir: URL, _ body: () throws -> T) throws -> T {
        let path = jobDir.appendingPathComponent("status.json.lock").path
        let fd = open(path, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        defer { close(fd) }
        while flock(fd, LOCK_EX) != 0 {
            guard errno == EINTR else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        }
        defer { flock(fd, LOCK_UN) }
        return try body()
    }

    /// Reads a file only if it is a regular file (never through a symlink).
    static func readRegularFile(_ url: URL) throws -> Data {
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var info = stat()
        guard fstat(fd, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else {
            throw POSIXError(.EINVAL)
        }
        return try handle.readToEnd() ?? Data()
    }
}
