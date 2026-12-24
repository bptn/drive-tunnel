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
        .defaultSize(width: 1120, height: 700)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Choose a Folder to Organize\u{2026}") { engine.tab = .organize; engine.chooseFolder() }.keyboardShortcut("o")
                Button("Choose Files to Upload\u{2026}") { engine.tab = .uploads; engine.chooseFiles(to: engine.state.destination) }
                    .keyboardShortcut("u").disabled(engine.state.destination.isEmpty)
                Divider()
                Button("Search & Commands\u{2026}") {
                    guard engine.question == nil, engine.fatal.isEmpty else { return }
                    if engine.showThemes { engine.closeThemeSwitcher(apply: false) }
                    engine.showCommands.toggle()
                }.keyboardShortcut("k")
            }
            CommandGroup(replacing: .saveItem) {
                Button("Close") { NSApp.keyWindow is NSPanel ? NSApp.keyWindow?.close() : NSApp.terminate(nil) }.keyboardShortcut("w")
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
        DispatchQueue.main.async { Delegate.closeMeansQuit() }
    }

    /// The red button asks the same as Quit, before the window goes.
    private static func closeMeansQuit() {
        guard let button = window?.standardWindowButton(.closeButton) else { return }
        (button.target, button.action) = (NSApp, #selector(NSApplication.terminate(_:)))
    }

    private static var window: NSWindow? { NSApp.windows.first { !($0 is NSPanel) && $0.standardWindowButton(.closeButton) != nil } }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let zipping = engine.busy.canStop && !engine.busy.signIn
        if engine.uploading || zipping {
            let alert = NSAlert()
            alert.messageText = engine.uploading ? "Still uploading. Quit?" : "Still working. Quit?"
            alert.informativeText = engine.uploading ? "It stops safely, and you can finish next time." : "It stops safely. Your files stay as they are."
            alert.addButton(withTitle: engine.uploading ? "Keep Uploading" : "Keep Working")
            alert.addButton(withTitle: "Quit")
            if alert.runModal() == .alertFirstButtonReturn {
                Delegate.thenTerminal = false
                Delegate.window?.makeKeyAndOrderFront(nil)
                return .terminateCancel
            }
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
