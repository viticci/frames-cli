import Darwin
import Foundation
import FramesHostCore
import os

/// Starts, watches, and cancels framing jobs. Each job is one runner
/// process in its own process group, started by this process so macOS
/// attributes its file access to Frames Capability Host.
final class JobManager: @unchecked Sendable {
    private struct Running {
        let pid: pid_t
        let folder: URL
        var cancelRequested = false
    }

    private let engine: Engine
    private let paths: SupportPaths
    private let version: String
    private let lock = NSLock()
    private var jobs: [String: Running] = [:]
    private let log = Logger(subsystem: FramesHost.bundleIdentifier, category: "jobs")

    init(engine: Engine, paths: SupportPaths, version: String) {
        self.engine = engine
        self.paths = paths
        self.version = version
    }

    var runningIDs: [String] {
        lock.lock()
        defer { lock.unlock() }
        return jobs.keys.sorted()
    }

    func start(id: String) throws -> pid_t {
        let folder = try JobFolder.validate(id: id, jobsRoot: paths.jobsRoot)
        if let missing = engine.missingPiece {
            throw HostError.engineMissing("The Frames engine is missing \(missing). Reinstall Frames Capability Host.")
        }
        if StatusStore.isTerminal(StatusStore.read(jobDir: folder)) {
            throw HostError.invalidJob("Job \(id) has already finished.")
        }
        lock.lock()
        defer { lock.unlock() }
        if jobs[id] != nil {
            throw HostError.invalidJob("Job \(id) is already running.")
        }
        guard jobs.count < FramesHost.maxRunningJobs else { throw HostError.busy }
        let pid = try spawn(folder: folder)
        jobs[id] = Running(pid: pid, folder: folder)
        log.info("started job \(id, privacy: .public) as pid \(pid)")
        let thread = Thread { [weak self] in self?.reap(id: id, pid: pid) }
        thread.name = "reap \(id)"
        thread.start()
        return pid
    }

    /// Stops a running job and marks it cancelled. An existing job that is
    /// not running is still marked cancelled unless it already finished.
    func cancel(id: String) throws -> Bool {
        guard JobFolder.isValidID(id) else {
            throw HostError.invalidRequest("jobId must be 16 to 64 letters, digits, dashes, or underscores.")
        }
        lock.lock()
        let job = jobs[id]
        if job != nil { jobs[id]?.cancelRequested = true }
        lock.unlock()

        let folder = JobFolder.existing(id: id, jobsRoot: paths.jobsRoot)
        if let job {
            kill(-job.pid, SIGTERM)
            DispatchQueue.global().asyncAfter(deadline: .now() + 5) { [weak self] in
                guard let self else { return }
                self.lock.lock()
                let stillRunning = self.jobs[id]?.pid == job.pid
                self.lock.unlock()
                if stillRunning { kill(-job.pid, SIGKILL) }
            }
        } else if let folder, let pid = Housekeeping.runnerPID(in: folder),
                  Housekeeping.processRuns(pid, executable: engine.python.path) {
            // A runner that outlived a host crash: not ours to reap, still ours to stop.
            // The runner leads its own process group, so this stops its ffmpeg too.
            kill(-pid, SIGTERM)
            DispatchQueue.global().asyncAfter(deadline: .now() + 5) {
                if Housekeeping.processRuns(pid, executable: self.engine.python.path) { kill(-pid, SIGKILL) }
            }
        }
        if let folder {
            _ = try? StatusStore.finish(jobDir: folder, status: "cancelled", message: "Cancelled.")
        }
        return job != nil
    }

    /// Kills every job when the host itself is told to quit, so no runner
    /// outlives the host with a status nobody will finish.
    func stopAll() {
        lock.lock()
        let running = jobs
        lock.unlock()
        for (_, job) in running {
            kill(-job.pid, SIGKILL)
            let message = "Frames Capability Host quit before the job finished."
            _ = try? StatusStore.finish(
                jobDir: job.folder, status: "failed", message: message,
                error: (StatusStore.runnerStoppedCode, message)
            )
        }
    }

    // MARK: - Child processes

    private func reap(id: String, pid: pid_t) {
        var status: Int32 = 0
        while waitpid(pid, &status, 0) < 0 {
            guard errno == EINTR else { break }
        }
        // Anything the runner left behind in its group (an ffmpeg it did
        // not wait for) goes with it. The group id stays reserved while any
        // member lives, so this cannot reach an unrelated process.
        kill(-pid, SIGKILL)
        let signal = status & 0x7f
        let exitCode = signal == 0 ? (status >> 8) & 0xff : 128 + signal

        lock.lock()
        let job = jobs[id]
        lock.unlock()
        if let job {
            if job.cancelRequested {
                _ = try? StatusStore.finish(jobDir: job.folder, status: "cancelled", message: "Cancelled.")
            } else {
                _ = try? StatusStore.markRunnerStopped(jobDir: job.folder, exitCode: exitCode)
            }
        }
        lock.lock()
        jobs[id] = nil
        lock.unlock()
        log.info("job \(id, privacy: .public) exited with \(exitCode)")
    }

    /// `python -I -B runner.py <jobDir>` in its own process group, in the
    /// job folder, with a fixed environment and only stdin, stdout, and
    /// stderr open. Deliberately no responsibility disclaim: the child must
    /// answer to this app for privacy checks.
    private func spawn(folder: URL) throws -> pid_t {
        var attributes: posix_spawnattr_t?
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        let flags = POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK | POSIX_SPAWN_CLOEXEC_DEFAULT
        posix_spawnattr_setflags(&attributes, Int16(flags))
        posix_spawnattr_setpgroup(&attributes, 0)
        // The host ignores SIGPIPE and SIGTERM; the runner and ffmpeg must not.
        var defaults: sigset_t = 0
        for signal in [SIGPIPE, SIGTERM, SIGINT, SIGHUP, SIGCHLD] {
            defaults |= sigset_t(1) << sigset_t(signal - 1)
        }
        posix_spawnattr_setsigdefault(&attributes, &defaults)
        var mask: sigset_t = 0
        posix_spawnattr_setsigmask(&attributes, &mask)

        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        let log = folder.appendingPathComponent("runner.log").path
        posix_spawn_file_actions_addopen(&actions, 0, "/dev/null", O_RDONLY, 0)
        posix_spawn_file_actions_addopen(&actions, 1, log, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW, 0o600)
        posix_spawn_file_actions_adddup2(&actions, 1, 2)
        posix_spawn_file_actions_addchdir_np(&actions, folder.path)

        let arguments = [engine.python.path, "-I", "-B", engine.runner.path, folder.path]
        let environment = runnerEnvironment().map { "\($0.key)=\($0.value)" }.sorted()
        var pid: pid_t = 0
        let result = withCStrings(arguments) { argv in
            withCStrings(environment) { envp in
                posix_spawn(&pid, engine.python.path, &actions, &attributes, argv, envp)
            }
        }
        guard result == 0 else {
            throw HostError.spawnFailed("Could not start the Frames job runner: \(String(cString: strerror(result))).")
        }
        return pid
    }

    private func runnerEnvironment() -> [String: String] {
        let inherited = ProcessInfo.processInfo.environment
        let home = SupportPaths.home.path
        let user = NSUserName()
        var environment = [
            "HOME": home,
            "USER": user,
            "LOGNAME": user,
            "TMPDIR": inherited["TMPDIR"] ?? NSTemporaryDirectory(),
            "LANG": "en_US.UTF-8",
            "PATH": Engine.runnerPath,
            "FRAMES_ENGINE": engine.frames.path,
            "FRAMES_HOST_VERSION": version,
            "PYTHONDONTWRITEBYTECODE": "1",
        ]
        if paths.overridden {
            environment["FRAMES_SUPPORT_DIR"] = paths.root.path
        }
        return environment
    }
}

/// Calls `body` with a NULL-terminated C array of `strings`.
private func withCStrings<T>(_ strings: [String], _ body: ([UnsafeMutablePointer<CChar>?]) -> T) -> T {
    var pointers: [UnsafeMutablePointer<CChar>?] = strings.map { strdup($0) }
    pointers.append(nil)
    defer { pointers.forEach { free($0) } }
    return body(pointers)
}
