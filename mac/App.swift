import AppKit
import SwiftUI

@MainActor let engine = Engine()

#if !SNAPSHOT
@main
struct DriveTunnelApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) private var delegate

    var body: some Scene {
        Window("Drive Tunnel", id: "main") {
            MainView().environmentObject(engine)
        }
        .windowStyle(.hiddenTitleBar)
        .defaultSize(width: 1120, height: 720)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Choose a Folder to Organize\u{2026}") { engine.tab = .organize; engine.chooseFolder() }.keyboardShortcut("o")
                Button("Choose Files to Upload\u{2026}") { engine.tab = .uploads; engine.chooseFiles(to: engine.state.destination) }
                    .keyboardShortcut("u").disabled(engine.state.destination.isEmpty)
            }
            CommandGroup(replacing: .help) {
                Button("Open the Terminal Version\u{2026}") { Delegate.openTerminal() }
            }
        }
    }
}
#endif

@MainActor
final class Delegate: NSObject, NSApplicationDelegate {
    private static var thenTerminal = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)  // the engine may close first
        NSWindow.allowsAutomaticWindowTabbing = false
        engine.start()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if engine.uploading {
            let alert = NSAlert()
            alert.messageText = "Still uploading. Quit?"
            alert.informativeText = "It stops safely, and you can finish next time."
            alert.addButton(withTitle: "Keep Uploading")
            alert.addButton(withTitle: "Quit")
            if alert.runModal() == .alertFirstButtonReturn { Delegate.thenTerminal = false; return .terminateCancel }
        }
        engine.quit {
            if Delegate.thenTerminal, let inside = Bundle.main.resourceURL {
                let open = Process()
                open.executableURL = URL(fileURLWithPath: "/usr/bin/open")
                open.arguments = ["-a", "Terminal", inside.appendingPathComponent("Drive Tunnel.command").path]
                try? open.run()
            }
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    /// Only one of them can be open, so this one closes first.
    static func openTerminal() {
        thenTerminal = true
        NSApp.terminate(nil)
    }
}
