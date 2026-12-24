// Starts desktop.py with the Python inside the app, and passes on what it says.
// Every rule about files lives there. This file only keeps what is on screen.

import AppKit
import SwiftUI

// MARK: - What the engine says

struct PickerRow: Codable, Identifiable, Hashable { let id, name, about: String }

struct Place: Codable, Hashable { let id, name: String }

struct UploadItem: Codable, Identifiable, Hashable {
    let id, name, size, status, color, detail, computer, to: String
    let share: Double?
    let ask, folder: Bool
}

struct AppState: Codable {
    var step = "loading"
    var offline = "", account = ""
    var uploads: [UploadItem] = []
    var summary = ""
    var used = 0.0, limit = 750.0
    var holding = "", trouble = ""
    var destination: [Place] = []
    var theme = "auto"
    var sharing = false
    var update = ""
    var sealed = false
}

struct FileRow: Codable, Identifiable, Hashable {
    let name, path: String
    let folder, disk: Bool
    var size: String
    var id: String { path }
}

struct DriveRow: Codable, Identifiable, Hashable {
    let id, name, size: String
    let folder, mine: Bool
}

struct UploadAsk: Codable, Hashable { let name, about: String; let folder: Bool }
struct Choice: Codable, Hashable, Identifiable { let id, label: String; let danger: Bool }

struct Question: Codable, Identifiable, Hashable {
    let id: Int
    let kind, title, to, warning: String
    let lines, list: [String]
    let items: [UploadAsk]
    let choices: [Choice]
    let danger: Bool
}

struct Preview: Codable, Hashable {
    let id: Int
    let name, path, cost: String
    let moves, done, files: Int
    let before, after, notes: [String]
    let edits, shortcuts: Bool
}

struct PlanRow: Codable, Hashable { let kind, old, new: String; let spelling: [String] }
struct Plan: Codable, Hashable {
    let id: Int
    let name, title: String
    let ready, zips: Int
    let rows: [PlanRow]
}

struct Busy: Equatable { var text = "", detail = ""; var share: Double?; var canStop = false, signIn = false }
struct Note: Equatable { let id = UUID(); let text, color: String }

private struct Hello: Codable { let version, contact: String; let themes: [Theme]; let picker: [PickerRow] }
private struct Said<T: Codable>: Codable { let state: T?; let question: Question? }
private struct Listing<Row: Codable>: Codable { let id: String; let rows: [Row]; let error: String }
private struct Organized: Codable { let trail: [String]; let preview: Preview?; let plan: Plan?; let result: [String] }

enum Tab: String, CaseIterable { case organize, drive, uploads }

// MARK: - The model

@MainActor
final class Engine: ObservableObject {
    @Published var state = AppState()
    @Published var themes: [String: Theme] = [:]
    @Published var picker: [PickerRow] = []
    @Published var trying: String?  // the theme under the pointer in the picker
    @Published var macIsDark = Engine.darkNow()
    @Published var tab: Tab = .organize
    @Published var question: Question?
    @Published var busy = Busy()
    @Published var note: Note?
    @Published var fatal = ""
    @Published var version = ""
    @Published var contact = ""

    // UI chrome state (Theme Switcher sheet & Command Bar)
    /// Collector skins feature flag (enabled so all 16 skins appear in the Theme Switcher).
    static let collectorThemesEnabled = true
    @Published var showThemes = false
    @Published var showCommands = false
    @Published var themeBeforePreview: String?
    @Published var pickedUpload: String?
    @Published var drivePicked: String?
    @Published var driveNaming = false
    @Published var driveFilter = ""
    @Published var focusFilterTick = 0

    /// The path eligible for Put back (highlighted row or open folder), if any.
    var putBackPath: String? {
        guard let path = target?.path ?? trail.last, canPutBack.contains(path) else { return nil }
        return path
    }

    // ORGANIZE
    @Published var disks: [FileRow] = []
    @Published var trail: [String] = []
    @Published var rows: [FileRow] = []
    @Published var rowsError = ""
    @Published var loadingRows = false
    @Published var canPutBack: Set<String> = []
    @Published var picked: String?
    @Published var filter = "" { didSet { if let row = target, !filter.isEmpty, !row.name.localizedCaseInsensitiveContains(filter) { picked = nil } } }
    @Published var preview: Preview?
    @Published var plan: Plan?
    @Published var result: [String] = []

    // GOOGLE DRIVE
    @Published var drives: [DriveRow] = []
    @Published var stack: [Place] = []
    @Published var driveRows: [DriveRow] = []
    @Published var driveError = ""
    @Published var drivesError = ""  // the list at the side
    @Published var loadingDrive = false
    @Published var sending: String?  // chosen on ORGANIZE, waiting for its place

    private var process: Process?  // desktop.py
    private var input: FileHandle?
    private var rest = Data()
    private var placed = false
    private var whenClosed: (() -> Void)?

    static func darkNow() -> Bool { UserDefaults.standard.string(forKey: "AppleInterfaceStyle") == "Dark" }

    /// Picker rows visible in the Theme Switcher (Core only when collectorThemesEnabled is false).
    var visiblePickerRows: [PickerRow] {
        picker.filter { row in
            if row.id == "auto" { return true }
            guard let look = themes[row.id] else { return false }
            return Engine.collectorThemesEnabled || look.pack == "core"
        }
    }

    var theme: Theme {
        let wanted = trying ?? state.theme
        let resolvedId: String
        if wanted == "auto" {
            resolvedId = macIsDark ? "midnight" : "daylight"
        } else if let candidate = themes[wanted], candidate.pack == "collector", !Engine.collectorThemesEnabled {
            resolvedId = macIsDark ? "midnight" : "daylight"
        } else {
            resolvedId = wanted
        }
        return themes[resolvedId] ?? themes["midnight"] ?? .plain
    }

    func openThemeSwitcher() {
        showCommands = false
        themeBeforePreview = state.theme
        trying = nil
        showThemes = true
    }

    func closeThemeSwitcher(apply: Bool, choice: String? = nil) {
        if apply, let target = choice ?? trying ?? state.theme as String? {
            say("theme", ["theme": target])
        }
        trying = nil
        themeBeforePreview = nil
        showThemes = false
    }

    var signedIn: Bool { !state.account.isEmpty }
    var uploading: Bool { process != nil && state.uploads.contains { $0.status == "uploading" && $0.computer.isEmpty } }

    // MARK: starting and stopping

    func start() {
        DistributedNotificationCenter.default().addObserver(
            forName: Notification.Name("AppleInterfaceThemeChangedNotification"), object: nil, queue: .main
        ) { [weak self] _ in Task { @MainActor in self?.macIsDark = Engine.darkNow() } }
        for name in [NSWorkspace.didMountNotification, NSWorkspace.didUnmountNotification, NSWorkspace.didRenameVolumeNotification] {
            NSWorkspace.shared.notificationCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.disksChanged() }
            }
        }
        guard let inside = Bundle.main.resourceURL else { return }
        let child = Process(), toChild = Pipe(), fromChild = Pipe()
        child.executableURL = inside.appendingPathComponent("python/bin/python3.14")
        child.arguments = ["-I", "-B", inside.appendingPathComponent("desktop.py").path]
        child.currentDirectoryURL = inside
        child.environment = ProcessInfo.processInfo.environment.merging(["DRIVE_TUNNEL_APP": "1"]) { $1 }
        child.standardInput = toChild
        child.standardOutput = fromChild
        child.standardError = FileHandle.nullDevice
        fromChild.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil }
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.read(data) } }
        }
        child.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.ended() } }
        }
        do {
            try child.run()
            process = child
            input = toChild.fileHandleForWriting
        } catch {
            fatal = "Drive Tunnel couldn't start. Install it again."
        }
        say("folder", ["path": ""])
    }

    /// Close safely: an upload stops where it is and a move ends properly. `then` runs once that is done.
    func quit(then: @escaping () -> Void) {
        guard let process, process.isRunning else { return then() }
        whenClosed = then
        busy = Busy(text: "Finishing safely\u{2026}")
        say("quit")
        try? input?.close()
    }

    private func ended() {
        process = nil
        busy = Busy()
        if let whenClosed { whenClosed(); return }
        if fatal.isEmpty { fatal = "Drive Tunnel stopped. Your files are safe. Close this window and open it again." }
    }

    func say(_ what: String, _ more: [String: Any] = [:]) {
        guard let input, let line = try? JSONSerialization.data(withJSONObject: more.merging(["do": what]) { $1 }) else { return }
        try? input.write(contentsOf: line + Data([10]))
    }

    // MARK: reading

    private func read(_ data: Data) {
        rest.append(data)
        while let end = rest.firstIndex(of: 10) {
            let line = rest[rest.startIndex..<end]
            rest = Data(rest[rest.index(after: end)...])
            take(Data(line))
        }
    }

    func take(_ line: Data) {
        guard let raw = try? JSONSerialization.jsonObject(with: line) as? [String: Any], let type = raw["type"] as? String else { return }
        func made<T: Decodable>(_ kind: T.Type) -> T? { try? JSONDecoder().decode(kind, from: line) }
        func text(_ key: String) -> String { raw[key] as? String ?? "" }
        switch type {
        case "hello":
            guard let hello = made(Hello.self) else { return }
            (version, contact, picker) = (hello.version, hello.contact, hello.picker)
            themes = Dictionary(uniqueKeysWithValues: hello.themes.map { ($0.id, $0) })
        case "state":
            guard let now = made(Said<AppState>.self)?.state else { return }
            let before = state
            state = now
            if now.account != before.account { accountChanged() }
            if !placed, now.step != "signin" || now.offline.isEmpty == false || before.step != "loading" { firstTab() }
        case "question":
            question = made(Said<AppState>.self)?.question
        case "busy":
            busy = Busy(text: text("text"), detail: text("detail"), share: raw["share"] as? Double,
                        canStop: raw["canStop"] as? Bool ?? false, signIn: raw["signIn"] as? Bool ?? false)
        case "note":
            note = Note(text: text("text"), color: text("color"))
        case "folder":
            guard let listing = made(Listing<FileRow>.self) else { return }
            if listing.id.isEmpty { disks = listing.rows }
            guard listing.id == (trail.last ?? "") else { return }
            (rows, rowsError, loadingRows) = (listing.rows, listing.error, false)
            if let picked, !rows.contains(where: { $0.path == picked }) { self.picked = nil }
        case "back":
            if text("id") == trail.last { canPutBack = Set(raw["paths"] as? [String] ?? []) }
        case "sizes":
            guard text("id") == trail.last, let sizes = raw["sizes"] as? [String: String] else { return }
            rows = rows.map { row in
                var row = row
                row.size = sizes[row.path] ?? row.size
                return row
            }
        case "drive":
            guard let listing = made(Listing<DriveRow>.self) else { return }
            if listing.id.isEmpty {
                drivesError = listing.error
                if listing.error.isEmpty { drives = listing.rows }
            }
            guard listing.id == (stack.last?.id ?? "") else { return }
            (driveRows, driveError, loadingDrive) = (listing.rows, listing.error, false)
        case "organize":
            guard let now = made(Organized.self) else { return }
            (preview, plan, result) = (now.preview, now.plan, now.result)
            if now.trail != trail { (trail, rows, picked, filter, loadingRows) = (now.trail, [], nil, "", !now.trail.isEmpty) }
        case "refresh":
            lookAgain()
        case "show":
            if let next = Tab(rawValue: text("tab")) { tab = next; sending = nil }
        case "open":
            // Only Google's own sign-in page is ever opened.
            if let url = URL(string: text("url")), url.scheme == "https", url.host == "accounts.google.com" { NSWorkspace.shared.open(url) }
        case "fatal":
            fatal = text("text")
        default:
            break
        }
    }

    private func firstTab() {
        placed = true
        let asking = state.uploads.contains { $0.ask || ($0.status == "paused" && $0.computer.isEmpty) }
        tab = state.step == "ready" ? (asking ? .uploads : .organize) : state.offline.isEmpty ? .drive : .organize
    }

    private func accountChanged() {
        (stack, driveRows, drives, sending) = (state.destination, [], [], nil)
        guard signedIn else { return }
        say("drive", ["id": ""])
        if !stack.isEmpty { openDrive(stack) }
    }

    private func lookAgain() {
        if !trail.isEmpty { say("folder", ["path": trail.last!]) } else { say("folder", ["path": ""]) }
        guard signedIn else { return }
        if let here = stack.last { say("drive", ["id": here.id]) }
        if drives.isEmpty { listDrives() }
    }

    func listDrives() {
        if signedIn { say("drive", ["id": ""]) }
    }

    private func disksChanged() {
        say("folder", ["path": ""])
        if let here = trail.last, !FileManager.default.fileExists(atPath: here), preview == nil, plan == nil {
            (trail, rows, picked, filter, canPutBack) = ([], [], nil, "", [])
            say("folder", ["path": "", "leave": true])
        }
    }

    // MARK: what the person does

    func answer(_ text: String) {
        guard let question else { return }
        say("answer", ["id": question.id, "answer": text])
        self.question = nil
    }

    /// A preview can't be closed while it is being carried out, or while a question is open.
    private var held: Bool { question != nil || (preview != nil || plan != nil) && !busy.text.isEmpty }

    func openFolder(_ path: [String]) {
        guard !held else { return }
        (trail, picked, rows, rowsError, result, canPutBack) = (path, nil, [], "", [], [])
        loadingRows = !path.isEmpty
        filter = ""
        if preview != nil || plan != nil { (preview, plan) = (nil, nil); say("close_preview") }
        say("folder", ["path": path.last ?? "", "leave": path.isEmpty])
    }

    func closePreview() {
        guard !held else { return }
        (preview, plan, result) = (nil, nil, [])
        say("close_preview")
        say("folder", ["path": trail.last ?? ""])
    }

    /// The highlighted row, or the open folder itself.
    var target: FileRow? { rows.first { $0.path == picked } }

    func act(_ what: String) {
        guard let here = trail.last else { return }
        if let target {
            say(what, ["path": target.path, "trail": trail])
        } else if what == "sort" {
            say(what, ["path": here, "trail": trail, "inside": true])
        } else {
            say(what, ["path": here, "trail": trail])
        }
    }

    func receive(_ urls: [URL]) {
        let paths = urls.filter(\.isFileURL).map(\.path)
        guard let first = paths.first, question == nil else { return }
        var folder: ObjCBool = false
        FileManager.default.fileExists(atPath: first, isDirectory: &folder)
        if folder.boolValue {
            openFolder([first])
        } else if ["json", "txt"].contains((first as NSString).pathExtension.lowercased()) {
            say("rules", ["path": first])
        } else {
            note = Note(text: "Drag in a folder, or your naming rules file.", color: "attention")
        }
    }

    func openDrive(_ path: [Place]) {
        (stack, driveRows, driveError) = (path, [], "")
        loadingDrive = !path.isEmpty
        say("drive", ["id": path.last?.id ?? ""])
    }

    func placeInDrive(_ stack: [Place]) -> [[String: String]] { stack.map { ["id": $0.id, "name": $0.name] } }

    func upload(_ paths: [String], to stack: [Place]) {
        guard !paths.isEmpty, question == nil else { return }
        guard !stack.isEmpty else { note = Note(text: "Open a drive first, then drag it in again.", color: "attention"); return }
        say("upload", ["paths": paths, "stack": placeInDrive(stack)])
    }

    func send(_ path: String) {
        guard signedIn else { tab = .drive; note = Note(text: "Sign in to Google Drive first.", color: "attention"); return }
        (sending, tab) = (path, .drive)
        if stack.isEmpty, !state.destination.isEmpty { openDrive(state.destination) }
    }

    func chooseFiles(to stack: [Place]) {
        guard question == nil else { return }
        let panel = NSOpenPanel()
        (panel.canChooseFiles, panel.canChooseDirectories, panel.allowsMultipleSelection) = (true, true, true)
        panel.message = "Choose files or folders to upload."
        panel.prompt = "Choose"
        if panel.runModal() == .OK { upload(panel.urls.map(\.path), to: stack) }
    }

    func chooseFolder() {
        guard !held else { return }
        let panel = NSOpenPanel()
        (panel.canChooseFiles, panel.canChooseDirectories) = (false, true)
        panel.message = "Choose the folder to organize."
        panel.prompt = "Choose"
        if panel.runModal() == .OK { receive(panel.urls) }
    }

    func showUpdate() {
        if state.sealed {
            note = Note(text: "Version \(state.update) is out. Ask \(contact) for the new installer.", color: "attention")
        } else if let page = URL(string: "https://github.com/bptn/drive-tunnel/releases/latest") {
            NSWorkspace.shared.open(page)
        }
    }

    /// The email, short enough to leave room for the tabs.
    var shortAccount: String { state.account.count <= 26 ? state.account : state.account.prefix(25) + "\u{2026}" }

    func chooseConnection() {
        let panel = NSOpenPanel()
        panel.message = "Choose your connection file. Its name usually starts with \u{201C}client_secret\u{201D}."
        if panel.runModal() == .OK, let file = panel.url { say("connection", ["path": file.path]) }
    }
}
