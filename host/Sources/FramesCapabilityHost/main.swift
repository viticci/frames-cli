import AppKit
import Foundation
import FramesHostCore

// Frames Capability Host. Launched by its LaunchAgent with
// `--run-capability-host [--socket PATH]`, it serves the socket described in
// host/PROTOCOL.md. Opened any other way (from Finder), it explains itself
// and quits.
//
// It runs a full AppKit event loop even though it has no window. macOS
// registers it as an app; one that never finishes launching cannot answer
// Finder, which then says it "is not open anymore" when someone opens it.

signal(SIGPIPE, SIG_IGN)

@MainActor
final class HostAppDelegate: NSObject, NSApplicationDelegate {
    private let serving: Bool
    private let socketOverride: String?
    private var running: HostLauncher.Running?
    private var explaining = false

    init(serving: Bool, socketOverride: String?) {
        self.serving = serving
        self.socketOverride = socketOverride
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard serving else {
            explain()
            exit(0)
        }
        guard let running = HostLauncher.start(socketOverride: socketOverride) else { exit(1) }
        self.running = running
    }

    /// Opening the app from Finder while the host runs reaches the running
    /// copy as a reopen. Explain instead of doing nothing.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        explain()
        return false
    }

    /// The one window this app ever shows. The socket server and jobs run off
    /// the main thread, so the modal alert never holds them up.
    private func explain() {
        guard !explaining else { return }
        explaining = true
        defer { explaining = false }
        NSApp.activate()
        let alert = NSAlert()
        alert.messageText = "Frames Capability Host"
        alert.informativeText = """
            This app lets Frames open the screenshots and recordings you ask it to frame, \
            and save the framed copies, on your Mac. It runs in the background and has no window.

            To check on it, run “frames host status” in Terminal.
            """
        alert.addButton(withTitle: "OK")
        alert.runModal()
    }
}

let arguments = CommandLine.arguments
var socketOverride: String?
if let index = arguments.firstIndex(of: "--socket"), index + 1 < arguments.count {
    socketOverride = arguments[index + 1]
}

let app = NSApplication.shared
// An accessory app has no Dock icon but can still show the macOS privacy
// prompts for the folders it reads.
app.setActivationPolicy(.accessory)
let delegate = HostAppDelegate(serving: arguments.contains("--run-capability-host"),
                               socketOverride: socketOverride)
app.delegate = delegate
withExtendedLifetime(delegate) {
    app.run()
}
