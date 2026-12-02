import Darwin
import Foundation

/// Checks a `start` request's job before anything runs (PROTOCOL.md, `start`
/// steps 1–3). The job folder is written by the client, so the host trusts
/// nothing about it until these pass.
public enum JobFolder {
    public static let maxJobFileBytes: Int64 = 1 << 20

    /// `^[A-Za-z0-9_-]{16,64}$`
    public static func isValidID(_ id: String) -> Bool {
        let bytes = Array(id.utf8)
        guard (16...64).contains(bytes.count) else { return false }
        return bytes.allSatisfy { byte in
            switch byte {
            case UInt8(ascii: "A")...UInt8(ascii: "Z"), UInt8(ascii: "a")...UInt8(ascii: "z"),
                 UInt8(ascii: "0")...UInt8(ascii: "9"), UInt8(ascii: "_"), UInt8(ascii: "-"):
                return true
            default:
                return false
            }
        }
    }

    /// Returns the job folder for `id` when it is safe to run, or throws
    /// `invalid_request` (bad id) or `invalid_job` (bad folder).
    public static func validate(id: String, jobsRoot: URL, owner: uid_t = getuid()) throws -> URL {
        guard isValidID(id) else {
            throw HostError.invalidRequest("jobId must be 16 to 64 letters, digits, dashes, or underscores.")
        }
        let folder = jobsRoot.appendingPathComponent(id, isDirectory: true)
        var info = stat()
        guard lstat(folder.path, &info) == 0 else {
            throw HostError.invalidJob("There is no job folder for \(id).")
        }
        guard (info.st_mode & S_IFMT) == S_IFDIR else {
            throw HostError.invalidJob("The job folder for \(id) is not a plain folder.")
        }
        guard info.st_uid == owner else {
            throw HostError.invalidJob("The job folder for \(id) belongs to another user.")
        }
        let jobFile = folder.appendingPathComponent("job.json")
        guard lstat(jobFile.path, &info) == 0 else {
            throw HostError.invalidJob("The job folder for \(id) has no job.json.")
        }
        guard (info.st_mode & S_IFMT) == S_IFREG else {
            throw HostError.invalidJob("job.json for \(id) is not a regular file.")
        }
        guard Int64(info.st_size) <= maxJobFileBytes else {
            throw HostError.invalidJob("job.json for \(id) is larger than 1 MiB.")
        }
        // The status files must be plain files, or no writer could ever move
        // the job to a terminal status.
        for name in ["status.json", "status.json.lock"] {
            if lstat(folder.appendingPathComponent(name).path, &info) == 0, (info.st_mode & S_IFMT) != S_IFREG {
                throw HostError.invalidJob("\(name) for \(id) is not a regular file.")
            }
        }
        // Everything the runner writes must not exist yet. A planted entry,
        // such as `out` as a symlink to someone's folder, would turn a write
        // into a replacement of a file Frames promises never to replace.
        for name in runnerOutputs where lstat(folder.appendingPathComponent(name).path, &info) == 0 {
            throw HostError.invalidJob("The job folder for \(id) already has \(name); a job runs once, in a fresh folder.")
        }
        return folder
    }

    /// What `runner.py` (and the host, for its log) creates in a job folder.
    /// None may exist before `start`.
    public static let runnerOutputs = ["out", "previews", "result.json", "progress.jsonl", "runner.pid", "runner.log"]

    /// The folder of a job that exists, started or not, for `cancel`: a
    /// valid id naming a plain folder this user owns. Start's other checks
    /// do not apply, since a started job's folder has its outputs.
    public static func existing(id: String, jobsRoot: URL, owner: uid_t = getuid()) -> URL? {
        guard isValidID(id) else { return nil }
        let folder = jobsRoot.appendingPathComponent(id, isDirectory: true)
        var info = stat()
        guard lstat(folder.path, &info) == 0, (info.st_mode & S_IFMT) == S_IFDIR, info.st_uid == owner else {
            return nil
        }
        return folder
    }
}
