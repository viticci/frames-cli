import Darwin
import Foundation
import Testing
@testable import FramesHostCore

/// A private temporary folder, removed when the test ends.
private final class Scratch {
    let url: URL

    init() throws {
        url = FileManager.default.temporaryDirectory
            .appendingPathComponent("frames-host-tests-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
    }

    deinit { try? FileManager.default.removeItem(at: url) }

    func job(_ id: String = "job_0123456789abcdef", jobJSON: Data? = Data("{}".utf8)) throws -> URL {
        let folder = url.appendingPathComponent(id, isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        if let jobJSON { try jobJSON.write(to: folder.appendingPathComponent("job.json")) }
        return folder
    }
}

private func failure(_ body: () throws -> Void) -> HostError? {
    do {
        try body()
        return nil
    } catch {
        return error as? HostError
    }
}

@Suite struct FrameCodec {
    @Test func roundTripsThroughASocket() throws {
        var fds: [Int32] = [0, 0]
        #expect(socketpair(AF_UNIX, SOCK_STREAM, 0, &fds) == 0)
        defer { close(fds[0]); close(fds[1]) }
        let sent: [String: Any] = ["protocol": 1, "op": "start", "jobId": "café-ünïcode_0123"]
        try HostFrame.write(fds[0], sent)
        let received = try HostFrame.read(fds[1])
        #expect(received["op"] as? String == "start")
        #expect(received["jobId"] as? String == "café-ünïcode_0123")
        #expect(received["protocol"] as? Int == 1)
    }

    @Test func headerIsBigEndianLength() throws {
        let frame = try HostFrame.encode(["ok": true])
        let body = frame.dropFirst(4)
        #expect(try HostFrame.bodyLength(header: frame.prefix(4)) == body.count)
        #expect(frame[0] == 0 && frame[1] == 0 && frame[2] == 0 && Int(frame[3]) == body.count)
    }

    @Test func enforcesTheOneMebibyteLimit() throws {
        func header(_ length: Int) -> Data {
            Data([UInt8(length >> 24 & 0xff), UInt8(length >> 16 & 0xff), UInt8(length >> 8 & 0xff), UInt8(length & 0xff)])
        }
        #expect(try HostFrame.bodyLength(header: header(1 << 20)) == 1 << 20)
        #expect(throws: HostFrame.Failure.tooLarge) { try HostFrame.bodyLength(header: header((1 << 20) + 1)) }
        #expect(throws: HostFrame.Failure.empty) { try HostFrame.bodyLength(header: header(0)) }
    }

    @Test func rejectsNonObjectBodies() {
        #expect(throws: HostFrame.Failure.notAnObject) { try HostFrame.decodeBody(Data("[1,2]".utf8)) }
        #expect(throws: HostFrame.Failure.notAnObject) { try HostFrame.decodeBody(Data("not json".utf8)) }
    }
}

@Suite struct JobValidation {
    @Test(arguments: [
        ("abcdefghijklmnop", true),
        ("A1_-A1_-A1_-A1_-", true),
        (String(repeating: "a", count: 64), true),
        ("abcdefghijklmno", false),
        (String(repeating: "a", count: 65), false),
        ("../../etc/passwd0", false),
        ("abcdefghijklmnop/", false),
        ("abcdefghijklmnöp", false),
    ])
    func jobIDPattern(id: String, valid: Bool) {
        #expect(JobFolder.isValidID(id) == valid)
    }

    @Test func acceptsAWellFormedJob() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        #expect(try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) == folder)
    }

    @Test func rejectsABadID() throws {
        let scratch = try Scratch()
        #expect(failure { _ = try JobFolder.validate(id: "short", jobsRoot: scratch.url) }?.code == "invalid_request")
    }

    @Test func rejectsAMissingFolder() throws {
        let scratch = try Scratch()
        #expect(failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }?.code == "invalid_job")
    }

    @Test func rejectsASymlinkedFolder() throws {
        let scratch = try Scratch()
        let real = try scratch.job("real_0123456789abcdef")
        let link = scratch.url.appendingPathComponent("link_0123456789abcdef")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: real)
        let error = failure { _ = try JobFolder.validate(id: "link_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.code == "invalid_job")
        #expect(error?.message.contains("not a plain folder") == true)
    }

    @Test func rejectsAMissingJobFile() throws {
        let scratch = try Scratch()
        _ = try scratch.job(jobJSON: nil)
        let error = failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.message.contains("no job.json") == true)
    }

    @Test func rejectsASymlinkedJobFile() throws {
        let scratch = try Scratch()
        let folder = try scratch.job(jobJSON: nil)
        let target = scratch.url.appendingPathComponent("elsewhere.json")
        try Data("{}".utf8).write(to: target)
        try FileManager.default.createSymbolicLink(at: folder.appendingPathComponent("job.json"), withDestinationURL: target)
        let error = failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.message.contains("not a regular file") == true)
    }

    @Test func rejectsAJobWhoseOutputFolderIsAlreadyThere() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        let victim = scratch.url.appendingPathComponent("someones-folder", isDirectory: true)
        try FileManager.default.createDirectory(at: victim, withIntermediateDirectories: true)
        try FileManager.default.createSymbolicLink(at: folder.appendingPathComponent("out"), withDestinationURL: victim)
        let error = failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.message.contains("already has out") == true)
    }

    @Test func rejectsAStatusLockThatIsNotAFile() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        try FileManager.default.createDirectory(at: folder.appendingPathComponent("status.json.lock"),
                                                withIntermediateDirectories: true)
        let error = failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.message.contains("status.json.lock") == true)
    }

    @Test func rejectsAnOversizedJobFile() throws {
        let scratch = try Scratch()
        _ = try scratch.job(jobJSON: Data(count: (1 << 20) + 1))
        let error = failure { _ = try JobFolder.validate(id: "job_0123456789abcdef", jobsRoot: scratch.url) }
        #expect(error?.message.contains("larger than 1 MiB") == true)
    }
}

@Suite struct StatusLock {
    private func status(_ folder: URL) -> [String: Any] {
        StatusStore.read(jobDir: folder) ?? [:]
    }

    private func seed(_ folder: URL, _ object: [String: Any]) throws {
        try JSONSerialization.data(withJSONObject: object).write(to: folder.appendingPathComponent("status.json"))
    }

    @Test func failsAWorkingJobAndKeepsCreatedAt() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        try seed(folder, ["status": "working", "createdAt": "2026-11-30T10:00:00Z", "statusMessage": "Rendering"])
        let now = Date(timeIntervalSince1970: 1_796_040_000)
        #expect(try StatusStore.markRunnerStopped(jobDir: folder, exitCode: 3, now: now))
        let written = status(folder)
        #expect(written["status"] as? String == "failed")
        #expect(written["createdAt"] as? String == "2026-11-30T10:00:00Z")
        #expect(written["lastUpdatedAt"] as? String == StatusStore.timestamp(now))
        let error = written["error"] as? [String: Any]
        #expect(error?["code"] as? Int == -32603)
        #expect(error?["message"] as? String == "The Frames job runner stopped (exit code 3) before it finished.")
    }

    @Test func launchEndsAJobWhoseRunnerIsGone() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        try seed(folder, ["status": "working", "createdAt": "2026-11-30T10:00:00Z", "statusMessage": "Framing: 27%"])
        // A pid no process has: the runner died with the host (a restart).
        try Data("999999".utf8).write(to: folder.appendingPathComponent("runner.pid"))
        let ended = Housekeeping.recover(jobsRoot: scratch.url, running: [], pythonPath: "/usr/bin/python3")
        #expect(ended == ["job_0123456789abcdef"])
        #expect(status(folder)["status"] as? String == "failed")
    }

    @Test func launchLeavesAJobWhoseRunnerStillRuns() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        try seed(folder, ["status": "working", "createdAt": "2026-11-30T10:00:00Z"])
        try Data("\(getpid())".utf8).write(to: folder.appendingPathComponent("runner.pid"))
        var path = [CChar](repeating: 0, count: Int(4 * MAXPATHLEN))
        _ = proc_pidpath(getpid(), &path, UInt32(path.count))
        let ended = Housekeeping.recover(jobsRoot: scratch.url, running: [], pythonPath: String(cString: path))
        #expect(ended.isEmpty)
        #expect(status(folder)["status"] as? String == "working")
    }

    @Test(arguments: ["completed", "failed", "cancelled"])
    func neverOverwritesATerminalStatus(terminal: String) throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        try seed(folder, ["status": terminal, "createdAt": "2026-11-30T10:00:00Z"])
        let before = try Data(contentsOf: folder.appendingPathComponent("status.json"))
        #expect(try StatusStore.finish(jobDir: folder, status: "cancelled", message: "Cancelled.") == false)
        #expect(try Data(contentsOf: folder.appendingPathComponent("status.json")) == before)
    }

    @Test func startsCreatedAtWhenThereWasNoStatus() throws {
        let scratch = try Scratch()
        let folder = try scratch.job()
        #expect(try StatusStore.finish(jobDir: folder, status: "cancelled", message: "Cancelled."))
        let written = status(folder)
        #expect(written["status"] as? String == "cancelled")
        #expect(written["createdAt"] as? String == written["lastUpdatedAt"] as? String)
    }

    @Test func timestampsAreUTCWithZ() {
        #expect(StatusStore.timestamp(Date(timeIntervalSince1970: 0)) == "1970-01-01T00:00:00Z")
    }
}

@Suite struct EngineVersion {
    @Test func readsTheVersionLine() {
        let source = """
            #!/usr/bin/env python3
            \"\"\"Frames.\"\"\"
            import sys
            VERSION_NOTE = "nope"
            VERSION = "2.0.0"
            OTHER = "3.0.0"
            """
        #expect(Engine.version(fromSource: source) == "2.0.0")
    }

    @Test func toleratesSpacingAndSingleQuotes() {
        #expect(Engine.version(fromSource: "VERSION='1.8.0'\n") == "1.8.0")
        #expect(Engine.version(fromSource: "VERSION  =  \"2.1.0b1\"  # comment\n") == "2.1.0b1")
    }

    @Test func returnsNilWithoutAVersion() {
        #expect(Engine.version(fromSource: "print('hi')\n") == nil)
        #expect(Engine.version(fromSource: "VERSION = \"\"\n") == nil)
        #expect(Engine.version(fromSource: "    VERSION = \"9\"\n") == nil)
    }

    @Test func readsTheRepositoryEngine() throws {
        let frames = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("frames")
        try #require(FileManager.default.fileExists(atPath: frames.path))
        let version = try #require(Engine.version(ofFramesScript: frames))
        #expect(version.split(separator: ".").count >= 2)
    }
}
