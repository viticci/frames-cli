import CoreFoundation
import Foundation
import FramesHostCore
import os

/// Answers protocol requests. See host/PROTOCOL.md for every operation.
final class Host: @unchecked Sendable {
    let paths: SupportPaths
    let engine: Engine
    let version: String
    let jobs: JobManager
    private let state: HostStateStore
    /// One permission request at a time, so prompts never stack.
    private let accessLock = NSLock()
    private let log = Logger(subsystem: FramesHost.bundleIdentifier, category: "host")

    init(paths: SupportPaths, bundle: Bundle = .main) {
        self.paths = paths
        version = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? FramesHost.fallbackVersion
        engine = Engine(resources: bundle.resourceURL ?? bundle.bundleURL)
        jobs = JobManager(engine: engine, paths: paths, version: version)
        state = HostStateStore(url: paths.stateFile)
    }

    func handle(_ request: [String: Any]) -> [String: Any] {
        do {
            guard let number = request["protocol"] as? NSNumber,
                  CFGetTypeID(number) != CFBooleanGetTypeID(),
                  number.intValue == FramesHost.protocolVersion, number.doubleValue == Double(number.intValue) else {
                throw HostError.protocolMismatch
            }
            guard let op = request["op"] as? String else {
                throw HostError.invalidRequest("The request has no \"op\".")
            }
            var reply: [String: Any]
            switch op {
            case "ping":
                reply = ["version": version, "protocol": FramesHost.protocolVersion, "pid": Int(getpid())]
            case "status":
                reply = status()
            case "requestAccess":
                reply = ["folders": try requestAccess(request["folders"])]
            case "start":
                let id = try jobID(request)
                reply = ["jobId": id, "pid": Int(try jobs.start(id: id))]
            case "cancel":
                reply = ["wasRunning": try jobs.cancel(id: try jobID(request))]
            default:
                throw HostError.unknownOp(op)
            }
            reply["ok"] = true
            return reply
        } catch let error as HostError {
            return error.response
        } catch {
            log.error("unexpected failure: \(error.localizedDescription, privacy: .public)")
            return HostError.invalidRequest(error.localizedDescription).response
        }
    }

    private func jobID(_ request: [String: Any]) throws -> String {
        guard let id = request["jobId"] as? String else {
            throw HostError.invalidRequest("The request has no \"jobId\".")
        }
        return id
    }

    // MARK: - status

    private func status() -> [String: Any] {
        [
            "version": version,
            "protocol": FramesHost.protocolVersion,
            "pid": Int(getpid()),
            "bundlePath": Bundle.main.bundlePath,
            "engine": engine.statusPayload(),
            "ffmpeg": Engine.findTool("ffmpeg") ?? NSNull(),
            "ffprobe": Engine.findTool("ffprobe") ?? NSNull(),
            "folders": folders(probing: []),
            "jobsRoot": paths.jobsRoot.path,
            "runningJobs": jobs.runningIDs,
        ]
    }

    // MARK: - Folder access

    private func requestAccess(_ value: Any?) throws -> [String: Any] {
        guard let names = value as? [String], !names.isEmpty else {
            throw HostError.invalidRequest("\"folders\" must list one or more of desktop, documents, downloads, icloud.")
        }
        var kinds: [FolderKind] = []
        for name in names {
            guard let kind = FolderKind(rawValue: name) else {
                throw HostError.invalidRequest("Unknown folder \"\(name)\". Use desktop, documents, downloads, or icloud.")
            }
            if !kinds.contains(kind) { kinds.append(kind) }
        }
        accessLock.lock()
        defer { accessLock.unlock() }
        return folders(probing: kinds)
    }

    /// The `folders` object. Folders in `asking` are probed even if macOS
    /// never asked about them (that shows the prompt); otherwise only
    /// folders recorded in state.json are probed, which never prompts.
    private func folders(probing asking: [FolderKind]) -> [String: Any] {
        let recorded = state.recorded()
        var updates: [FolderKind: FolderState] = [:]
        var payload: [String: Any] = [:]
        for kind in FolderKind.allCases {
            let url = kind.path()
            var entry: [String: Any] = ["path": url.path]
            var current = recorded[kind] ?? .notRequested
            if asking.contains(kind) || recorded[kind] != nil {
                switch ProbeResult.probe(url) {
                case .granted: current = .granted
                case .denied: current = .denied
                case .missing: entry["exists"] = false
                }
                if current != .notRequested, current != recorded[kind] { updates[kind] = current }
            }
            entry["state"] = current.rawValue
            payload[kind.rawValue] = entry
        }
        if !updates.isEmpty { state.record(updates) }
        return payload
    }
}
