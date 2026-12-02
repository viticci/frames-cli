import Darwin
import Foundation

/// Removes job folders nobody needs anymore: older than 48 hours by their
/// `status.json` (or the folder itself when the client never wrote one),
/// and not running.
public enum Housekeeping {
    public static let maxAge: TimeInterval = 48 * 60 * 60
    /// A job a client created but never started is abandoned after this long.
    public static let unstartedAge: TimeInterval = 10 * 60

    /// At launch, ends every job left `working` with no runner alive: the Mac
    /// restarted, or the host and its runner both died. Without this a polled
    /// task would read `working` until the folder is swept away.
    ///
    /// A job whose `runner.pid` names a live process running `python` is left
    /// alone: a runner orphaned by a host crash keeps going and finishes it.
    @discardableResult
    public static func recover(jobsRoot: URL, running: Set<String>, pythonPath: String,
                               now: Date = Date()) -> [String] {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: jobsRoot.path) else { return [] }
        var ended: [String] = []
        for name in names where !running.contains(name) && JobFolder.isValidID(name) {
            let folder = jobsRoot.appendingPathComponent(name, isDirectory: true)
            var info = stat()
            guard lstat(folder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR, info.st_uid == getuid() else {
                continue
            }
            guard let status = StatusStore.read(jobDir: folder), !StatusStore.isTerminal(status) else { continue }
            let message: String
            if let pid = runnerPID(in: folder) {
                if processRuns(pid, executable: pythonPath) { continue }
                message = "Frames Capability Host restarted while this job was running, so it did not finish."
            } else {
                var statusInfo = stat()
                let modified = lstat(folder.appendingPathComponent("status.json").path, &statusInfo) == 0
                    ? Double(statusInfo.st_mtimespec.tv_sec) : Double(info.st_mtimespec.tv_sec)
                guard now.timeIntervalSince1970 - modified > unstartedAge else { continue }
                message = "This job was never started."
            }
            if (try? StatusStore.finish(jobDir: folder, status: "failed", message: message,
                                        error: (StatusStore.runnerStoppedCode, message), now: now)) == true {
                ended.append(name)
            }
        }
        return ended
    }

    public static func runnerPID(in folder: URL) -> pid_t? {
        guard let data = try? StatusStore.readRegularFile(folder.appendingPathComponent("runner.pid")),
              let text = String(data: data, encoding: .utf8),
              let value = Int32(text.trimmingCharacters(in: .whitespacesAndNewlines)), value > 0 else {
            return nil
        }
        return value
    }

    /// Whether `pid` is alive and runs `executable` (so a reused pid does not count).
    public static func processRuns(_ pid: pid_t, executable: String) -> Bool {
        var buffer = [CChar](repeating: 0, count: Int(4 * MAXPATHLEN))
        guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return false }
        let path = String(cString: buffer)
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
            == URL(fileURLWithPath: executable).resolvingSymlinksInPath().path
    }

    @discardableResult
    public static func sweep(jobsRoot: URL, running: Set<String>, now: Date = Date()) -> [String] {
        guard let names = try? FileManager.default.contentsOfDirectory(atPath: jobsRoot.path) else { return [] }
        var removed: [String] = []
        for name in names where !running.contains(name) && JobFolder.isValidID(name) {
            let folder = jobsRoot.appendingPathComponent(name, isDirectory: true)
            var info = stat()
            guard lstat(folder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR, info.st_uid == getuid() else {
                continue
            }
            var modified = Double(info.st_mtimespec.tv_sec)
            var status = stat()
            if lstat(folder.appendingPathComponent("status.json").path, &status) == 0 {
                modified = Double(status.st_mtimespec.tv_sec)
            }
            guard now.timeIntervalSince1970 - modified > maxAge else { continue }
            if (try? FileManager.default.removeItem(at: folder)) != nil {
                removed.append(name)
            }
        }
        return removed
    }
}
