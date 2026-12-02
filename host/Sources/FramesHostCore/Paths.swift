import Darwin
import Foundation

/// Where the host keeps its socket, state, and job folders.
public struct SupportPaths: Sendable {
    /// `~/Library/Application Support/frames`, or `$FRAMES_SUPPORT_DIR`.
    public let root: URL
    /// True when `$FRAMES_SUPPORT_DIR` chose the root. Job runners then
    /// receive the same variable.
    public let overridden: Bool

    public init(environment: [String: String] = ProcessInfo.processInfo.environment, home: URL = SupportPaths.home) {
        if let custom = environment["FRAMES_SUPPORT_DIR"], !custom.isEmpty {
            root = URL(fileURLWithPath: (custom as NSString).expandingTildeInPath, isDirectory: true)
            overridden = true
        } else {
            root = home.appendingPathComponent("Library/Application Support/frames", isDirectory: true)
            overridden = false
        }
    }

    public var hostDirectory: URL { root.appendingPathComponent("host", isDirectory: true) }
    public var socket: URL { hostDirectory.appendingPathComponent("capability-host.sock") }
    public var stateFile: URL { hostDirectory.appendingPathComponent("state.json") }
    public var jobsRoot: URL { root.appendingPathComponent("jobs", isDirectory: true) }

    /// The real home folder from the password database, so a changed
    /// `$HOME` cannot move the folders the host guards.
    public static var home: URL {
        if let entry = getpwuid(getuid()), let dir = entry.pointee.pw_dir {
            return URL(fileURLWithPath: String(cString: dir), isDirectory: true)
        }
        return FileManager.default.homeDirectoryForCurrentUser
    }

    /// Creates `path` (and parents) if needed, then insists it is a real
    /// directory owned by this user with mode 0700.
    public static func ensurePrivateDirectory(_ url: URL) throws {
        try FileManager.default.createDirectory(
            at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700]
        )
        var info = stat()
        guard lstat(url.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR, info.st_uid == getuid(),
              chmod(url.path, 0o700) == 0 else {
            throw HostError("unsafe_directory", "\(url.path) must be a folder you own, not a symlink.")
        }
    }
}

/// Atomically replaces `url` with `data`: a private temporary file in the
/// same folder, then `rename`.
public func writeAtomically(_ data: Data, to url: URL, mode: mode_t = 0o600) throws {
    let directory = url.deletingLastPathComponent()
    let temporary = directory.appendingPathComponent(".\(url.lastPathComponent).\(getpid()).\(UUID().uuidString).tmp")
    let fd = open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, mode)
    guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
    do {
        try HostFrame.writeAll(fd, data)
        close(fd)
    } catch {
        close(fd)
        unlink(temporary.path)
        throw error
    }
    guard rename(temporary.path, url.path) == 0 else {
        let code = errno
        unlink(temporary.path)
        throw POSIXError(POSIXErrorCode(rawValue: code) ?? .EIO)
    }
}
