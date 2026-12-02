import Foundation
import FramesHostCore

/// Background host startup. Lives outside main.swift so its closures are
/// not inferred to belong to the main actor: the sweeper runs on a
/// background queue, and a main-actor closure there traps.
enum HostLauncher {
    /// What keeps the host serving. The app delegate holds it for the life
    /// of the process.
    struct Running {
        let host: Host
        let server: SocketServer
        let termination: DispatchSourceSignal
        let sweeper: DispatchSourceTimer
    }

    /// Prepares the support folders, opens the socket, and starts the
    /// background work. Returns nil on a startup failure, after saying why.
    static func start(socketOverride: String?) -> Running? {
        let paths = SupportPaths()
        let host: Host
        let server: SocketServer
        do {
            try SupportPaths.ensurePrivateDirectory(paths.root)
            try SupportPaths.ensurePrivateDirectory(paths.hostDirectory)
            try SupportPaths.ensurePrivateDirectory(paths.jobsRoot)
            host = Host(paths: paths)
            server = SocketServer(path: socketOverride.map { URL(fileURLWithPath: $0) } ?? paths.socket) { request in
                host.handle(request)
            }
            try server.start()
        } catch {
            let message = (error as? HostError)?.message ?? "\(error)"
            FileHandle.standardError.write(Data("Error: \(message)\n".utf8))
            return nil
        }

        // launchd stops the host with SIGTERM. Take running jobs down with it
        // so none is left "working" with nobody to finish it.
        signal(SIGTERM, SIG_IGN)
        let termination = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
        termination.setEventHandler {
            host.jobs.stopAll()
            server.stop()
            exit(0)
        }
        termination.resume()

        // Jobs a restart left `working` with no runner: end them once, at launch.
        Housekeeping.recover(jobsRoot: paths.jobsRoot, running: Set(host.jobs.runningIDs),
                             pythonPath: host.engine.python.path)

        // Old job folders: once at launch, then every hour.
        let sweeper = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
        sweeper.schedule(deadline: .now(), repeating: .seconds(3600))
        sweeper.setEventHandler {
            Housekeeping.sweep(jobsRoot: paths.jobsRoot, running: Set(host.jobs.runningIDs))
        }
        sweeper.resume()

        return Running(host: host, server: server, termination: termination, sweeper: sweeper)
    }
}
