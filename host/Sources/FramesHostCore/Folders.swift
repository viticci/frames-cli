import Darwin
import Foundation

/// The protected folders the host can hold access to.
public enum FolderKind: String, CaseIterable, Sendable {
    case desktop, documents, downloads, icloud

    public func path(home: URL = SupportPaths.home) -> URL {
        switch self {
        case .desktop: home.appendingPathComponent("Desktop", isDirectory: true)
        case .documents: home.appendingPathComponent("Documents", isDirectory: true)
        case .downloads: home.appendingPathComponent("Downloads", isDirectory: true)
        case .icloud: home.appendingPathComponent("Library/Mobile Documents/com~apple~CloudDocs", isDirectory: true)
        }
    }
}

public enum FolderState: String, Sendable {
    case granted, denied, notRequested
}

/// What one probe of a folder found. `missing` means the folder does not
/// exist (iCloud Drive turned off), which says nothing about permission.
public enum ProbeResult: Equatable, Sendable {
    case granted, denied, missing

    /// Lists `url` from this process. For a folder macOS has never asked
    /// about, this shows the permission prompt and waits for the answer.
    public static func probe(_ url: URL) -> ProbeResult {
        do {
            _ = try FileManager.default.contentsOfDirectory(atPath: url.path)
            return .granted
        } catch let error as NSError {
            if error.domain == NSCocoaErrorDomain,
               error.code == NSFileReadNoSuchFileError || error.code == NSFileNoSuchFileError {
                return .missing
            }
            if let underlying = error.userInfo[NSUnderlyingErrorKey] as? NSError,
               underlying.domain == NSPOSIXErrorDomain, underlying.code == Int(ENOENT) {
                return .missing
            }
            return .denied
        }
    }
}

/// `SUPPORT/host/state.json`: the last probe result per folder. Only a
/// folder listed here is probed by `status`, because probing a folder
/// macOS never asked about would show the prompt.
public final class HostStateStore: @unchecked Sendable {
    private let url: URL
    private let lock = NSLock()

    public init(url: URL) {
        self.url = url
    }

    /// Recorded states, keyed by folder.
    public func recorded() -> [FolderKind: FolderState] {
        lock.lock()
        defer { lock.unlock() }
        return load()
    }

    public func record(_ updates: [FolderKind: FolderState]) {
        lock.lock()
        defer { lock.unlock() }
        var states = load()
        for (kind, state) in updates { states[kind] = state }
        let stamp = StatusStore.timestamp()
        var folders: [String: Any] = [:]
        for (kind, state) in states {
            folders[kind.rawValue] = ["state": state.rawValue, "checkedAt": stamp]
        }
        if let data = try? JSONSerialization.data(withJSONObject: ["folders": folders], options: [.sortedKeys, .prettyPrinted]) {
            try? writeAtomically(data, to: url)
        }
    }

    private func load() -> [FolderKind: FolderState] {
        guard let data = try? StatusStore.readRegularFile(url),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let folders = object["folders"] as? [String: Any] else {
            return [:]
        }
        var states: [FolderKind: FolderState] = [:]
        for (name, value) in folders {
            guard let kind = FolderKind(rawValue: name),
                  let entry = value as? [String: Any],
                  let raw = entry["state"] as? String,
                  let state = FolderState(rawValue: raw), state != .notRequested else { continue }
            states[kind] = state
        }
        return states
    }
}
