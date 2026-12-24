// Draws the app's own window into a picture, from made-up messages. For checking the look; it is not in the app.
//   swiftc -D SNAPSHOT ... ; pictures messages.jsonl out.png [width height]

#if SNAPSHOT
import AppKit
import SwiftUI

@main
struct Pictures {
    @MainActor static func main() {
        let given = CommandLine.arguments
        if given.contains("live") { return Live.run(folder: given[2], picture: given[3]) }
        let size = NSSize(width: given.count > 3 ? Double(given[3])! : 1120, height: given.count > 4 ? Double(given[4])! : 720)
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        for line in (try? String(contentsOfFile: given[1], encoding: .utf8))?.split(separator: "\n") ?? [] {
            let data = Data(line.utf8)
            if let set = try? JSONSerialization.jsonObject(with: data) as? [String: Any], set["type"] as? String == "set" {
                engine.trail = set["trail"] as? [String] ?? engine.trail
                engine.stack = (set["stack"] as? [String])?.map { Place(id: $0, name: $0) } ?? engine.stack
                engine.picked = set["picked"] as? String ?? engine.picked
                engine.sending = set["sending"] as? String ?? engine.sending
                if let name = set["tab"] as? String { engine.tab = Tab(rawValue: name)! }
                if set["showThemes"] as? Bool == true { engine.openThemeSwitcher() }
                if set["showCommands"] as? Bool == true { engine.showCommands = true }
            } else {
                engine.take(data)
            }
        }
        draw(nil, size, to: given[2])
    }

    @MainActor static func draw(_ other: AnyView?, _ size: NSSize, to file: String) {
        let view = NSHostingView(rootView: other ?? AnyView(MainView().environmentObject(engine)))
        view.frame = NSRect(origin: .zero, size: size)
        let window = NSWindow(contentRect: view.frame, styleMask: [.titled, .fullSizeContentView], backing: .buffered, defer: false)
        (window.titlebarAppearsTransparent, window.titleVisibility, window.contentView) = (true, .hidden, view)
        window.appearance = NSAppearance(named: engine.theme.dark ? .darkAqua : .aqua)
        RunLoop.main.run(until: Date().addingTimeInterval(1.2))
        view.layoutSubtreeIfNeeded()
        guard let picture = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { exit(1) }
        view.cacheDisplay(in: view.bounds, to: picture)
        try? picture.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: file))
    }
}

/// The app's own code with desktop.py behind it, the way tests/test_app.py starts it: open a folder, upload a file, close.
enum Live {
    @MainActor static func until(_ what: String, _ good: () -> Bool) {
        let end = Date().addingTimeInterval(20)
        while !good() {
            RunLoop.main.run(until: Date().addingTimeInterval(0.05))
            if Date() > end {
                print("STUCK: \(what). \(engine.fatal) \(engine.note?.text ?? "") \(engine.state)")
                exit(1)
            }
        }
        print("ok: \(what)")
    }

    @MainActor static func run(folder: String, picture: String) {
        signal(SIGPIPE, SIG_IGN)
        engine.start()
        until("signed in, with the themes") { engine.signedIn && engine.themes.count == 16 }
        until("drives listed") { engine.drives.count == 2 }
        engine.openFolder([folder])
        until("folder opened") { engine.rows.map(\.name).contains("film.mov") }
        engine.openDrive([Place(id: "root", name: "My Drive")])
        engine.upload([folder + "/film.mov"], to: engine.stack)
        until("asked before uploading") { engine.question?.kind == "upload" && engine.question?.items.first?.name == "film.mov" }
        engine.answer("y")
        until("uploaded") { engine.state.uploads.first?.status == "done" }
        until("shown on UPLOADS") { engine.tab == .uploads }
        engine.say("theme", ["theme": "cyber-dark"])
        until("theme changed") { engine.theme.id == "cyber-dark" }
        Pictures.draw(nil, NSSize(width: 1120, height: 720), to: picture)
        var closed = false
        engine.quit { closed = true }
        until("closed safely") { closed }
    }
}
#endif
