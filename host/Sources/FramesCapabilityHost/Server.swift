import Darwin
import Foundation
import FramesHostCore

/// The Unix socket server. Each connection carries one request and one
/// response and is answered on its own queue item, so a `requestAccess`
/// waiting on a macOS prompt never holds up `status` or `start`.
final class SocketServer: @unchecked Sendable {
    typealias Handler = @Sendable ([String: Any]) -> [String: Any]

    /// Bound on reading a request and writing a reply, so a stuck client
    /// cannot hold a thread forever.
    static let clientTimeout: TimeInterval = 10

    private let path: URL
    private let handler: Handler
    private var listenFD: Int32 = -1
    private var identity: (dev_t, ino_t)?
    private let clients = DispatchQueue(
        label: "net.macstories.frames.capability-host.clients", qos: .userInitiated, attributes: .concurrent
    )

    init(path: URL, handler: @escaping Handler) {
        self.path = path
        self.handler = handler
    }

    /// Binds a private temporary name, starts listening, then renames it
    /// to `path`, so a client never finds a socket that is not listening.
    func start() throws {
        var address = try Self.address(path.path)
        try SupportPaths.ensurePrivateDirectory(path.deletingLastPathComponent())
        try removeStaleSocket(&address)

        let staging = path.deletingLastPathComponent().appendingPathComponent(".sock-\(getpid())").path
        unlink(staging)
        var stagingAddress = try Self.address(staging)
        listenFD = socket(AF_UNIX, SOCK_STREAM, 0)
        guard listenFD >= 0 else { throw HostError("socket_failed", "Could not create the socket.") }
        _ = fcntl(listenFD, F_SETFD, FD_CLOEXEC)
        let previousMask = umask(0o177)
        let bound = withUnsafePointer(to: &stagingAddress) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(listenFD, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        umask(previousMask)
        var info = stat()
        guard bound == 0, chmod(staging, 0o600) == 0, listen(listenFD, 64) == 0,
              rename(staging, path.path) == 0, lstat(path.path, &info) == 0 else {
            close(listenFD)
            if bound == 0 { unlink(staging) }
            throw HostError("socket_failed", "Could not listen on \(path.path).")
        }
        identity = (info.st_dev, info.st_ino)
        let thread = Thread { [weak self] in self?.acceptLoop() }
        thread.name = "accept"
        thread.qualityOfService = .userInitiated
        thread.start()
    }

    /// Removes our socket file, unless another host has replaced it since.
    func stop() {
        var info = stat()
        if let identity, lstat(path.path, &info) == 0, info.st_dev == identity.0, info.st_ino == identity.1 {
            unlink(path.path)
        }
    }

    private static func address(_ path: String) throws -> sockaddr_un {
        var address = sockaddr_un()
        address.sun_family = sa_family_t(AF_UNIX)
        guard path.utf8.count < MemoryLayout.size(ofValue: address.sun_path) else {
            throw HostError("socket_failed", "The socket path \(path) is too long.")
        }
        withUnsafeMutableBytes(of: &address.sun_path) { buffer in
            path.withCString { _ = strncpy(buffer.baseAddress!.assumingMemoryBound(to: CChar.self), $0, buffer.count) }
        }
        return address
    }

    /// A socket file left by a host that died is removed; one that still
    /// answers belongs to a running host, and this one must not start.
    private func removeStaleSocket(_ address: inout sockaddr_un) throws {
        var info = stat()
        guard lstat(path.path, &info) == 0 else { return }
        guard (info.st_mode & S_IFMT) == S_IFSOCK, info.st_uid == getuid() else {
            throw HostError("socket_failed", "Refusing to replace the file at \(path.path).")
        }
        let probe = socket(AF_UNIX, SOCK_STREAM, 0)
        defer { close(probe) }
        let connected = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(probe, $0, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard connected != 0, errno == ECONNREFUSED else {
            throw HostError("socket_failed", "Another Frames Capability Host is already running.")
        }
        unlink(path.path)
    }

    private func acceptLoop() {
        while true {
            let client = accept(listenFD, nil, nil)
            guard client >= 0 else { continue }
            _ = fcntl(client, F_SETFD, FD_CLOEXEC)
            clients.async { [self] in
                autoreleasepool { serve(client) }
            }
        }
    }

    private func serve(_ fd: Int32) {
        defer { close(fd) }
        var uid: uid_t = 0
        var gid: gid_t = 0
        guard getpeereid(fd, &uid, &gid) == 0, uid == getuid() else { return }
        var on: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, socklen_t(MemoryLayout<Int32>.size))
        var timeout = timeval(tv_sec: Int(Self.clientTimeout), tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))

        let response: [String: Any]
        do {
            let request = try HostFrame.read(fd)
            let activity = ProcessInfo.processInfo.beginActivity(
                options: .userInitiatedAllowingIdleSystemSleep, reason: "Answering a Frames request"
            )
            response = handler(request)
            ProcessInfo.processInfo.endActivity(activity)
        } catch HostFrame.Failure.tooLarge {
            response = HostError.requestTooLarge.response
        } catch HostFrame.Failure.truncated {
            return
        } catch {
            response = HostError.invalidRequest("The request must be one JSON object.").response
        }
        try? HostFrame.write(fd, response)
    }
}
