import AppKit
import SwiftUI

struct MainView: View {
    @EnvironmentObject private var engine: Engine
    @State private var keyMonitor: Any?

    var body: some View {
        let theme = engine.theme
        let overlayOpen = engine.question != nil || !engine.fatal.isEmpty || engine.showThemes || engine.showCommands

        ZStack {
            theme.background

            VStack(spacing: 0) {
                VStack(spacing: 0) {
                    header
                    if !engine.busy.text.isEmpty {
                        ActivityBanner(busy: engine.busy)
                    }
                    Group {
                        if engine.tab == .organize {
                            OrganizeView()
                        } else if !engine.signedIn {
                            SetupView()
                        } else if engine.tab == .drive || engine.state.step == "folder" {
                            DriveView()
                        } else {
                            UploadsView()
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .disabled(overlayOpen)

                bottomBar
                    .disabled(engine.question != nil || !engine.fatal.isEmpty || engine.showCommands)
            }
            .ignoresSafeArea(.container, edges: .top)

            // Right-aligned toast sits above the pinned 42 pt bottom bar (never covers the counter).
            if let note = engine.note {
                VStack {
                    Spacer()
                    HStack {
                        Spacer()
                        NoteView(note: note)
                    }
                    .padding(.trailing, 16)
                    .padding(.bottom, 52)
                }
                .animation(.spring(duration: 0.25), value: engine.note)
            }

            if engine.showCommands {
                CommandBar()
            }

            if engine.showThemes {
                ThemeSheet()
            }

            if let question = engine.question {
                QuestionView(question: question).id(question.id)
            }

            if !engine.fatal.isEmpty {
                FatalView(text: engine.fatal)
            }
        }
        // Zone 1: 1 pt accentLine gradient stroke around the window with 12 pt radius.
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .strokeBorder(theme.accent, lineWidth: 1)
                .allowsHitTesting(false)
        )
        .ignoresSafeArea(.container, edges: .top)
        .environment(\.theme, theme)
        .tint(theme.color("primary"))
        .preferredColorScheme(theme.dark ? .dark : .light)
        .frame(minWidth: 980, minHeight: 600)
        .animation(.easeInOut(duration: 0.2), value: theme.id)
        .onAppear { installKeyShortcuts() }
        .onDisappear {
            if let keyMonitor {
                NSEvent.removeMonitor(keyMonitor)
                self.keyMonitor = nil
            }
        }
    }

    // MARK: - Top Toolbar (46 pt tall, flat chromeFill)

    private var header: some View {
        let theme = engine.theme
        return VStack(spacing: 0) {
            // Zone 1: 1.5 pt horizontal accentLine energy hairline along top edge.
            theme.accent.frame(height: 1.5)

            HStack(spacing: 0) {
                // Leave clean breathing room next to the macOS traffic lights.
                Color.clear.frame(width: 80, height: 1)

                Spacer(minLength: 12)

                // Three navigation tabs — centered when room allows, never overlaps right cluster at 980 pt.
                HStack(spacing: 6) {
                    tab(.organize, "Local Drive", "1")
                    tab(.drive, "Google Drive", "2")
                    tab(.uploads, uploadsTabLabel, "3")
                }

                Spacer(minLength: 12)

                // Right cluster laid out toward right edge (W - 18).
                HStack(spacing: 0) {
                    if !engine.state.update.isEmpty {
                        IconButton(
                            name: "Version \(engine.state.update) is out",
                            symbol: "arrow.down.circle",
                            color: "attention",
                            size: 24,
                            action: engine.showUpdate
                        )
                        .padding(.trailing, 8)
                    }

                    // Compact search + ⌘K pill.
                    commandPill
                        .padding(.trailing, 8)

                    // Labelled Theme pill.
                    themePill
                        .padding(.trailing, 16)

                    // Account email (mono 11.5 pt textSecondary).
                    if engine.signedIn {
                        account
                    }
                }
                .padding(.trailing, 18)
            }
            .frame(height: 43.5)

            Hairline()
        }
        .frame(height: 46)
        .background(theme.chromeFill)
    }

    private var uploadsTabLabel: String {
        let active = engine.state.uploads.filter { ["uploading", "waiting"].contains($0.status) || $0.ask }.count
        return active > 0 ? "Uploads (\(active))" : "Uploads"
    }

    private func tab(_ which: Tab, _ label: String, _ key: KeyEquivalent) -> some View {
        let theme = engine.theme
        let active = engine.tab == which
        return Button { engine.tab = which } label: {
            Text(label)
                .font(.system(size: 12, weight: active ? .semibold : .medium))
                .foregroundStyle(active ? theme.activeTabLabel : theme.color("textSecondary"))
                .padding(.horizontal, 12)
                .frame(height: 25)
                .background(active ? Color(token: theme.primaryBg) : .clear, in: RoundedRectangle(cornerRadius: 5))
                .overlay {
                    if active {
                        RoundedRectangle(cornerRadius: 5)
                            .strokeBorder(theme.color("primary"), lineWidth: 1)
                    }
                }
                .fixedSize()
                .contentShape(RoundedRectangle(cornerRadius: 5))
        }
        .buttonStyle(.plain)
        .keyboardShortcut(key, modifiers: .command)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private var commandPill: some View {
        let theme = engine.theme
        return Button {
            engine.showThemes = false
            engine.showCommands.toggle()
        } label: {
            HStack(spacing: 5) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11, weight: .medium))
                Text("/")
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
            }
            .foregroundStyle(theme.color("textSecondary"))
            .padding(.horizontal, 8)
            .frame(height: 24)
            .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 5))
            .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(engine.showCommands ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
            .fixedSize()
        }
        .buttonStyle(.plain)
        .help("Search & commands (/)")
    }

    private var themePill: some View {
        let theme = engine.theme
        return Button {
            if engine.showThemes {
                engine.closeThemeSwitcher(apply: false)
            } else {
                engine.openThemeSwitcher()
            }
        } label: {
            Text("Theme")
                .font(.system(size: 11.5, weight: .semibold))
                .foregroundStyle(engine.showThemes ? theme.activeTabLabel : theme.color("textPrimary"))
                .padding(.horizontal, 10)
                .frame(height: 24)
                .background(engine.showThemes ? Color(token: theme.primaryBg) : Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 5))
                .overlay(RoundedRectangle(cornerRadius: 5).strokeBorder(engine.showThemes ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
                .fixedSize()
        }
        .buttonStyle(.plain)
        .help("Choose a theme (/themes)")
    }

    private var account: some View {
        Menu {
            Button("Switch Google account\u{2026}") { engine.say("account", ["choice": "switch"]) }
            Button(engine.state.sharing ? "One list on all your Macs: On" : "One list on all your Macs: Off") { engine.say("account", ["choice": "share"]) }
            Button("Enter or change unlock code\u{2026}") { engine.say("account", ["choice": "code"]) }
            Divider()
            Button("Sign out\u{2026}") { engine.say("account", ["choice": "out"]) }
        } label: {
            Text(engine.shortAccount)
                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                .foregroundStyle(engine.theme.color("textSecondary"))
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .help(engine.state.account)
    }

    // MARK: - Pinned Bottom Bar (42 pt tall, single row, flat chromeFill)

    private var bottomBar: some View {
        let theme = engine.theme
        return VStack(spacing: 0) {
            // Zone 1: 1 pt horizontal accentLine hairline along top of bottom bar.
            theme.accent.frame(height: 1)

            HStack(spacing: 0) {
                HStack(spacing: 16) {
                    bottomKeys
                }
                Spacer(minLength: 16)
                bottomStatus
                Color(token: theme.border)
                    .frame(width: 1, height: 18)
                    .padding(.horizontal, 10)
                DTLogoMark(height: 18)
            }
            .padding(.horizontal, 16)
            .frame(height: 41)
        }
        .frame(height: 42)
        .background(theme.chromeFill)
    }

    @ViewBuilder
    private var bottomKeys: some View {
        if engine.showThemes {
            BottomKey(key: "\u{2191}\u{2193}", label: "Preview")
            BottomKey(key: "Enter", label: "Apply", accent: true) { engine.closeThemeSwitcher(apply: true) }
            BottomKey(key: "Esc", label: "Restore") { engine.closeThemeSwitcher(apply: false) }
            BottomKey(key: "/", label: "Search & commands") { engine.closeThemeSwitcher(apply: false); engine.showCommands = true }
        } else if engine.tab == .organize, let preview = engine.preview, preview.done == 0, preview.moves > 0 {
            // Only the confirm band's YesNo (with its 0.5 s delay) may accept a preview.
            BottomKey(key: "Enter", label: "Yes", accent: true)
            BottomKey(key: "N", label: "No") { engine.closePreview() }
            BottomKey(key: "Esc", label: "Back") { engine.closePreview() }
        } else if engine.tab == .organize, let plan = engine.plan, plan.ready > 0 {
            BottomKey(key: "Enter", label: "Yes", accent: true)
            BottomKey(key: "N", label: "No") { engine.closePreview() }
            BottomKey(key: "Esc", label: "Back") { engine.closePreview() }
        } else if engine.tab == .organize {
            BottomKey(key: "S", label: "Sort", accent: true) {
                if engine.target?.folder != false, engine.busy.text.isEmpty, !engine.trail.isEmpty {
                    engine.act("sort")
                }
            }
            BottomKey(key: "U", label: "Upload") {
                if let path = engine.target?.path ?? engine.trail.last, engine.busy.text.isEmpty {
                    engine.send(path)
                }
            }
            BottomKey(key: "C", label: "Compress") {
                if engine.busy.text.isEmpty, !engine.trail.isEmpty {
                    engine.act("compress")
                }
            }
            if engine.putBackPath != nil {
                BottomKey(key: "Z", label: "Put back") {
                    if engine.busy.text.isEmpty { engine.act("put_back") }
                }
            }
            BottomKey(key: "O", label: "Finder") {
                if let path = engine.picked ?? engine.trail.last {
                    NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                }
            }
            BottomKey(key: "/", label: "Search & commands") { engine.showCommands = true }
        } else if engine.tab == .drive {
            BottomKey(key: "Enter", label: "Open", accent: true) {
                if let id = engine.drivePicked, let row = engine.driveRows.first(where: { $0.id == id && $0.folder }) {
                    engine.openDrive(engine.stack + [Place(id: row.id, name: row.name)])
                }
            }
            BottomKey(key: "U", label: "Upload here") {
                if let path = engine.sending { engine.upload([path], to: engine.stack) }
                else if !engine.stack.isEmpty { engine.chooseFiles(to: engine.stack) }
            }
            BottomKey(key: "N", label: "New folder") {
                if !engine.stack.isEmpty { engine.driveNaming = true }
            }
            BottomKey(key: "F", label: "Find") {
                engine.focusFilterTick += 1
            }
            BottomKey(key: "/", label: "Search & commands") { engine.showCommands = true }
        } else {
            let selected = engine.state.uploads.first { $0.id == engine.pickedUpload }
            BottomKey(key: "Space", label: selected?.status == "paused" ? "Resume" : "Pause") {
                if let item = selected, item.computer.isEmpty, ["uploading", "waiting", "paused"].contains(item.status) {
                    engine.say("toggle", ["id": item.id])
                }
            }
            BottomKey(key: "Enter", label: "Fix / retry", accent: true) {
                if let item = selected, item.computer.isEmpty, item.ask || item.status == "failed" {
                    engine.say("fix", ["id": item.id])
                }
            }
            BottomKey(key: "O", label: "Add files") { engine.chooseFiles(to: engine.state.destination) }
            BottomKey(key: "X", label: "Remove") {
                if let item = selected, item.computer.isEmpty { engine.say("remove", ["id": item.id]) }
            }
            BottomKey(key: "/", label: "Search & commands") { engine.showCommands = true }
        }
    }

    @ViewBuilder
    private var bottomStatus: some View {
        let theme = engine.theme
        if !engine.busy.text.isEmpty {
            HStack(spacing: 10) {
                if let share = engine.busy.share {
                    ProgressLine(share: share, height: 6).frame(width: 140)
                } else {
                    ProgressView().controlSize(.mini)
                }
                Text(engine.busy.detail.isEmpty ? engine.busy.text : "\(engine.busy.text) \u{00B7} \(engine.busy.detail)")
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
                    .lineLimit(1)
                    .truncationMode(.tail)
                if engine.busy.signIn {
                    Button("Open browser") { engine.say("browser") }.buttonStyle(QuietButton(small: true))
                }
                if engine.busy.canStop {
                    Button(engine.busy.signIn ? "Cancel" : "Stop") { engine.say("stop") }.buttonStyle(QuietButton(small: true))
                }
            }
        } else if engine.tab == .organize, let preview = engine.preview {
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(theme.color("ai"))
                Text("Drive Tunnel AI")
                    .font(.system(size: 11.5, weight: .semibold, design: .monospaced))
                    .foregroundStyle(theme.color("ai"))
                Text("\(preview.files) files \u{00B7} \(preview.cost)")
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
            }
            .fixedSize()
        } else if engine.tab == .uploads {
            HStack(spacing: 12) {
                let half = engine.state.used > engine.state.limit / 2
                ProgressLine(share: engine.state.used / max(1, engine.state.limit), height: 6).frame(width: 120)
                Text(String(format: "Today: %.0f / %.0f GB", engine.state.used, engine.state.limit))
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color(half ? "attention" : "textSecondary"))
            }
            .fixedSize()
        } else if let live = engine.state.uploads.first(where: { $0.status == "uploading" }) {
            let total = engine.state.uploads.filter { ["uploading", "waiting"].contains($0.status) }.count
            let pct = live.share.map { "\(Int($0 * 100))%" } ?? ""
            let detailHasPct = !pct.isEmpty && live.detail.contains(pct)
            let pctPart = (pct.isEmpty || detailHasPct) ? "" : " \u{00B7} \(pct)"
            HStack(spacing: 12) {
                ProgressLine(share: live.share ?? 0, height: 6).frame(width: 140)
                Text("Uploading 1 of \(max(1, total))\(pctPart)\(live.detail.isEmpty ? "" : " \u{00B7} \(live.detail)")")
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        } else if engine.signedIn {
            HStack(spacing: 12) {
                ProgressLine(share: engine.state.used / max(1, engine.state.limit), height: 6).frame(width: 120)
                Text(String(format: "Today: %.0f / %.0f GB", engine.state.used, engine.state.limit))
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
            }
            .fixedSize()
        }
    }

    private func installKeyShortcuts() {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            // Never intercept repeats, modifiers (including Shift), modal panels, questions, or text fields.
            guard !event.isARepeat,
                  event.modifierFlags.intersection([.command, .control, .option, .shift]).isEmpty,
                  NSApp.modalWindow == nil,
                  !(NSApp.keyWindow is NSPanel),
                  engine.question == nil, engine.fatal.isEmpty, !engine.showThemes, !engine.showCommands,
                  !(NSApp.keyWindow?.firstResponder is NSTextView),
                  !(NSApp.keyWindow?.firstResponder is NSTextField)
            else { return event }

            let key = event.charactersIgnoringModifiers?.lowercased() ?? ""
            let isEnter = event.keyCode == 36 || event.keyCode == 76
            let isLeft = event.keyCode == 123
            let isRight = event.keyCode == 124
            let isDown = event.keyCode == 125
            let isUp = event.keyCode == 126

            // "/" opens Search & Commands on every list tab (never over an AI preview or rename plan).
            if key == "/" {
                if engine.tab == .organize, (engine.preview != nil || engine.plan != nil) {
                    return event
                }
                engine.showCommands = true
                return nil
            }

            // Bare 1/2/3 switch tabs quickly.
            if key == "1" { engine.tab = .organize; return nil }
            if key == "2" { engine.tab = .drive; return nil }
            if key == "3" { engine.tab = .uploads; return nil }

            // Tab-specific bare-key shortcuts (never Y/N — questions only take click or Command-Y).
            switch engine.tab {
            case .organize:
                guard engine.preview == nil, engine.plan == nil else { return event }
                if isUp || isDown {
                    let source = engine.trail.isEmpty
                        ? engine.disks
                        : engine.rows.filter { engine.filter.isEmpty || $0.name.localizedCaseInsensitiveContains(engine.filter) }
                    guard !source.isEmpty else { return nil }
                    let idx = source.firstIndex { $0.path == engine.picked }
                    let next = idx.map { ($0 + (isDown ? 1 : -1) + source.count) % source.count } ?? (isDown ? 0 : source.count - 1)
                    engine.picked = source[next].path
                    return nil
                }
                if isLeft, !engine.trail.isEmpty, engine.busy.text.isEmpty {
                    engine.openFolder(Array(engine.trail.dropLast()))
                    return nil
                }
                if isRight || isEnter {
                    guard engine.busy.text.isEmpty else { return nil }
                    if engine.trail.isEmpty {
                        if let place = engine.disks.first(where: { $0.path == engine.picked }) ?? engine.disks.first {
                            engine.openFolder([place.path])
                            return nil
                        }
                    } else if let target = engine.target, target.folder {
                        engine.openFolder(engine.trail + [target.path])
                        return nil
                    }
                }
                switch key {
                case "s":
                    if engine.target?.folder != false, engine.busy.text.isEmpty, !engine.trail.isEmpty {
                        engine.act("sort")
                        return nil
                    }
                case "u":
                    if let path = engine.target?.path ?? engine.trail.last, engine.busy.text.isEmpty {
                        engine.send(path)
                        return nil
                    }
                case "c":
                    if engine.busy.text.isEmpty, !engine.trail.isEmpty {
                        engine.act("compress")
                        return nil
                    }
                case "o":
                    if let path = engine.picked ?? engine.trail.last {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                        return nil
                    }
                case "z":
                    if engine.putBackPath != nil, engine.busy.text.isEmpty {
                        engine.act("put_back")
                        return nil
                    }
                case "f":
                    if !engine.trail.isEmpty {
                        engine.focusFilterTick += 1
                        return nil
                    }
                default:
                    break
                }
            case .drive:
                guard engine.signedIn, !engine.driveNaming else { return event }
                let visibleDriveRows = engine.driveRows.filter {
                    engine.driveFilter.isEmpty || $0.name.localizedCaseInsensitiveContains(engine.driveFilter)
                }
                if isUp || isDown {
                    let source = engine.stack.isEmpty ? engine.drives : visibleDriveRows
                    guard !source.isEmpty else { return nil }
                    let idx = source.firstIndex { $0.id == engine.drivePicked }
                    let next = idx.map { ($0 + (isDown ? 1 : -1) + source.count) % source.count } ?? (isDown ? 0 : source.count - 1)
                    engine.drivePicked = source[next].id
                    return nil
                }
                if isLeft, !engine.stack.isEmpty, engine.busy.text.isEmpty {
                    engine.openDrive(Array(engine.stack.dropLast()))
                    return nil
                }
                if key == "u" {
                    if let path = engine.sending {
                        engine.upload([path], to: engine.stack)
                        return nil
                    } else if !engine.stack.isEmpty {
                        engine.chooseFiles(to: engine.stack)
                        return nil
                    }
                } else if key == "n", !engine.stack.isEmpty {
                    engine.driveNaming = true
                    return nil
                } else if key == "f", !engine.stack.isEmpty {
                    engine.focusFilterTick += 1
                    return nil
                } else if isRight || isEnter {
                    guard engine.busy.text.isEmpty else { return nil }
                    if engine.stack.isEmpty,
                       let drive = engine.drives.first(where: { $0.id == engine.drivePicked }) ?? engine.drives.first {
                        engine.openDrive([Place(id: drive.id, name: drive.name)])
                        return nil
                    } else if let id = engine.drivePicked,
                              let row = visibleDriveRows.first(where: { $0.id == id && $0.folder }) {
                        engine.openDrive(engine.stack + [Place(id: row.id, name: row.name)])
                        return nil
                    }
                }
            case .uploads:
                guard engine.signedIn else { return event }
                if isUp || isDown {
                    let source = engine.state.uploads
                    guard !source.isEmpty else { return nil }
                    let idx = source.firstIndex { $0.id == engine.pickedUpload }
                    let next = idx.map { ($0 + (isDown ? 1 : -1) + source.count) % source.count } ?? (isDown ? 0 : source.count - 1)
                    engine.pickedUpload = source[next].id
                    return nil
                }
                let selected = engine.state.uploads.first { $0.id == engine.pickedUpload }
                if event.keyCode == 49, let item = selected, item.computer.isEmpty,
                   ["uploading", "waiting", "paused"].contains(item.status) {
                    engine.say("toggle", ["id": item.id])
                    return nil
                } else if key == "o" {
                    engine.chooseFiles(to: engine.state.destination)
                    return nil
                } else if key == "x", let item = selected, item.computer.isEmpty {
                    engine.say("remove", ["id": item.id])
                    return nil
                } else if isEnter, let item = selected, item.computer.isEmpty,
                          item.ask || item.status == "failed" {
                    engine.say("fix", ["id": item.id])
                    return nil
                }
            }
            return event
        }
    }
}

// MARK: - Theme Switcher Sheet (command-palette style)

struct ThemeSheet: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var arrowMonitor: Any?

    private var coreRows: [PickerRow] {
        engine.visiblePickerRows.dropFirst().filter { engine.themes[$0.id]?.pack == "core" }
    }

    private var collectorRows: [PickerRow] {
        guard Engine.collectorThemesEnabled else { return [] }
        return engine.visiblePickerRows.dropFirst().filter { engine.themes[$0.id]?.pack == "collector" }
    }

    private var orderedIds: [String] {
        let auto = engine.visiblePickerRows.first(where: { $0.id == "auto" }).map { [$0.id] } ?? []
        return auto + coreRows.map(\.id) + collectorRows.map(\.id)
    }

    private var selectedId: String { engine.trying ?? engine.state.theme }

    private func moveSelection(by delta: Int) {
        let ids = orderedIds
        guard !ids.isEmpty else { return }
        let currentIndex = ids.firstIndex(of: selectedId) ?? 0
        let next = (currentIndex + delta + ids.count) % ids.count
        engine.trying = ids[next]
    }

    var body: some View {
        let sheetHeight: Double = collectorRows.isEmpty ? 280 : 520
        ZStack {
            theme.modalDim
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture { engine.closeThemeSwitcher(apply: false) }

            VStack(spacing: 0) {
                // Zone 1: 1.5 pt accentLine hairline across the top edge of the sheet.
                theme.accent.frame(height: 1.5)

                VStack(alignment: .leading, spacing: 14) {
                    // Header
                    HStack(alignment: .top) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text("Choose a theme")
                                .font(.system(size: 17, weight: .bold))
                                .foregroundStyle(theme.color("textPrimary"))
                            Text("Opened from Theme or /themes \u{00B7} \u{2191}\u{2193} previews live \u{00B7} Esc restores")
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(theme.color("textSecondary"))
                        }
                        Spacer()
                        IconButton(name: "Close", symbol: "xmark") { engine.closeThemeSwitcher(apply: false) }
                    }

                    // Auto (Match macOS) row
                    if let autoRow = engine.visiblePickerRows.first(where: { $0.id == "auto" }) {
                        let isAuto = selectedId == "auto"
                        Button { engine.closeThemeSwitcher(apply: true, choice: "auto") } label: {
                            HStack(spacing: 10) {
                                Image(systemName: "circle.lefthalf.filled")
                                    .font(.system(size: 14))
                                    .foregroundStyle(theme.color("textPrimary"))
                                Text(autoRow.name)
                                    .font(.system(size: 13.5, weight: .semibold))
                                    .foregroundStyle(theme.color("textPrimary"))
                                Spacer()
                                Text("Follows your Mac\u{2019}s Dark or Light mode")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(theme.color("textSecondary"))
                                if isAuto {
                                    Image(systemName: "checkmark.circle.fill")
                                        .font(.system(size: 14))
                                        .foregroundStyle(theme.color("verified"))
                                }
                            }
                            .padding(.horizontal, 14)
                            .frame(height: 42)
                            .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 8))
                            .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(isAuto ? theme.color("primary") : Color(token: theme.border), lineWidth: isAuto ? 1.5 : 1))
                        }
                        .buttonStyle(.plain)
                        .onHover { if $0 { engine.trying = "auto" } }
                    }

                    // CORE section (4 columns, cards 62 pt tall, gap 12)
                    VStack(alignment: .leading, spacing: 8) {
                        SectionTitle("CORE")
                        LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
                            ForEach(coreRows) { row in
                                if let look = engine.themes[row.id] { swatch(row, look) }
                            }
                        }
                    }

                    // COLLECTOR section (gated behind collectorThemesEnabled, off by default)
                    if !collectorRows.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            SectionTitle("COLLECTOR")
                            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 4), spacing: 12) {
                                ForEach(collectorRows) { row in
                                    if let look = engine.themes[row.id] { swatch(row, look) }
                                }
                            }
                        }
                    }

                    Spacer(minLength: 0)

                    Text("Changes apply immediately and stay saved on this Mac.")
                        .font(.system(size: 11.5))
                        .foregroundStyle(theme.color("textSecondary"))
                }
                .padding(20)
            }
            .frame(maxWidth: 880)
            .frame(height: sheetHeight)
            .background(theme.background)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color(token: theme.border), lineWidth: 1))
            .padding(.horizontal, 40)
            .padding(.top, 10)
            .background {
                Button("") { engine.closeThemeSwitcher(apply: false) }.keyboardShortcut(.cancelAction).opacity(0)
                Button("") { engine.closeThemeSwitcher(apply: true) }.keyboardShortcut(.defaultAction).opacity(0)
            }
            .onAppear {
                if let arrowMonitor { NSEvent.removeMonitor(arrowMonitor) }
                arrowMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
                    switch event.keyCode {
                    case 123: moveSelection(by: -1); return nil // left
                    case 124: moveSelection(by: 1); return nil  // right
                    case 125: moveSelection(by: 1); return nil  // down
                    case 126: moveSelection(by: -1); return nil // up
                    default: return event
                    }
                }
            }
            .onDisappear {
                if let arrowMonitor { NSEvent.removeMonitor(arrowMonitor); self.arrowMonitor = nil }
            }
        }
        .accessibilityAddTraits(.isModal)
    }

    private func swatch(_ row: PickerRow, _ look: Theme) -> some View {
        let isCurrent = selectedId == row.id
        return Button { engine.closeThemeSwitcher(apply: true, choice: row.id) } label: {
            VStack(spacing: 0) {
                // Allowed preview hairline: 2 pt accentLine along top of each swatch card.
                look.accent.frame(height: 2)
                VStack(alignment: .leading, spacing: 7) {
                    Text(row.name)
                        .font(.system(size: 12.5, weight: .bold))
                        .foregroundStyle(look.color("textPrimary"))
                        .lineLimit(1)
                        .minimumScaleFactor(0.85)
                    HStack(spacing: 5) {
                        ForEach(["primary", "personal", "ai", "verified"], id: \.self) { role in
                            Circle().fill(look.color(role)).frame(width: 8, height: 8)
                        }
                        Spacer()
                        if isCurrent {
                            Image(systemName: "checkmark.circle.fill")
                                .font(.system(size: 13))
                                .foregroundStyle(look.color("verified"))
                        }
                    }
                }
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .frame(maxHeight: .infinity, alignment: .center)
            }
            .frame(height: 62)
            .background(look.swatchBackground)
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .overlay(
                RoundedRectangle(cornerRadius: 8)
                    .strokeBorder(isCurrent ? look.color("primary") : Color(token: look.border), lineWidth: isCurrent ? 1.5 : 1)
            )
            .contentShape(RoundedRectangle(cornerRadius: 8))
        }
        .buttonStyle(.plain)
        .onHover { if $0 { engine.trying = row.id } }
        .accessibilityAddTraits(isCurrent ? .isSelected : [])
    }
}

// MARK: - Search & Commands Palette (/ or ⌘K)

struct CommandBar: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var query = ""
    @FocusState private var typing: Bool

    private struct Action: Identifiable {
        let id, label, hint, symbol: String
        let run: () -> Void
    }

    private var actions: [Action] {
        var all: [Action] = [
            Action(id: "themes", label: "/themes \u{2014} Choose a theme", hint: "Appearance", symbol: "paintpalette") {
                engine.openThemeSwitcher()
            },
            Action(id: "organize", label: "Go to Local Drive", hint: "1", symbol: "folder") {
                engine.tab = .organize; engine.showCommands = false
            },
            Action(id: "drive", label: "Go to Google Drive", hint: "2", symbol: "externaldrive") {
                engine.tab = .drive; engine.showCommands = false
            },
            Action(id: "uploads", label: "Go to Uploads", hint: "3", symbol: "arrow.up.circle") {
                engine.tab = .uploads; engine.showCommands = false
            },
            Action(id: "choose-folder", label: "Choose a folder to organize\u{2026}", hint: "O", symbol: "folder.badge.plus") {
                engine.showCommands = false; engine.tab = .organize; engine.chooseFolder()
            },
        ]
        if engine.putBackPath != nil {
            all.append(Action(id: "undo", label: "/undo \u{2014} Put back last sort", hint: "Z", symbol: "arrow.uturn.backward") {
                engine.showCommands = false; engine.tab = .organize; engine.act("put_back")
            })
        }
        if engine.signedIn {
            all.append(Action(id: "choose-files", label: "Choose files to upload\u{2026}", hint: "U", symbol: "arrow.up") {
                engine.showCommands = false; engine.chooseFiles(to: engine.state.destination)
            })
            all.append(Action(id: "pause-all", label: "/pause-all \u{2014} Pause all uploads", hint: "Queue", symbol: "pause") {
                engine.showCommands = false; engine.say("pause_all")
            })
            all.append(Action(id: "resume-all", label: "/resume-all \u{2014} Resume all uploads", hint: "Queue", symbol: "play") {
                engine.showCommands = false; engine.say("resume_all")
            })
            all.append(Action(id: "clear", label: "/clear \u{2014} Clear finished uploads", hint: "Queue", symbol: "checkmark.circle") {
                engine.showCommands = false; engine.say("clear_done")
            })
            all.append(Action(id: "account-switch", label: "/account \u{2014} Switch Google account\u{2026}", hint: "Account", symbol: "person.2") {
                engine.showCommands = false; engine.say("account", ["choice": "switch"])
            })
            all.append(Action(id: "account-share", label: engine.state.sharing ? "One list on all your Macs: On" : "One list on all your Macs: Off", hint: "Account", symbol: "laptopcomputer.and.iphone") {
                engine.showCommands = false; engine.say("account", ["choice": "share"])
            })
            all.append(Action(id: "account-code", label: "Enter or change unlock code\u{2026}", hint: "Account", symbol: "key") {
                engine.showCommands = false; engine.say("account", ["choice": "code"])
            })
            all.append(Action(id: "account-out", label: "Sign out\u{2026}", hint: "Account", symbol: "rectangle.portrait.and.arrow.right") {
                engine.showCommands = false; engine.say("account", ["choice": "out"])
            })
        }
        return all.filter { query.isEmpty || $0.label.localizedCaseInsensitiveContains(query) || $0.hint.localizedCaseInsensitiveContains(query) }
    }

    var body: some View {
        ZStack {
            theme.modalDim
                .ignoresSafeArea()
                .contentShape(Rectangle())
                .onTapGesture { engine.showCommands = false }

            VStack(spacing: 0) {
                theme.accent.frame(height: 1.5)
                HStack(spacing: 10) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(theme.color("textSecondary"))
                    TextField("Search & commands (try /themes)", text: $query)
                        .textFieldStyle(.plain)
                        .font(.system(size: 14))
                        .foregroundStyle(theme.color("textPrimary"))
                        .focused($typing)
                        .onSubmit { if let first = actions.first { first.run() } }
                        .onExitCommand { engine.showCommands = false }
                    KeyCap(key: "Esc", height: 20)
                }
                .padding(.horizontal, 16)
                .frame(height: 46)

                Hairline()

                ScrollView {
                    LazyVStack(spacing: 2) {
                        ForEach(actions) { action in
                            Button(action: action.run) {
                                HStack(spacing: 10) {
                                    Image(systemName: action.symbol)
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(theme.color("primary"))
                                        .frame(width: 20)
                                    Text(action.label)
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(theme.color("textPrimary"))
                                    Spacer()
                                    Text(action.hint)
                                        .font(.system(size: 11, design: .monospaced))
                                        .foregroundStyle(theme.color("textSecondary"))
                                }
                                .padding(.horizontal, 14)
                                .frame(height: 36)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(8)
                }
                .frame(maxHeight: 300)
            }
            .frame(width: 560)
            .background(theme.background)
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color(token: theme.border), lineWidth: 1))
            .onAppear { typing = true }
            .padding(.bottom, 120)
        }
        .accessibilityAddTraits(.isModal)
    }
}

// MARK: - Inline Activity Banner (unmistakable progress for Sort / Compress / Put back / Sign in)

struct ActivityBanner: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let busy: Busy

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if busy.share == nil {
                    ProgressView()
                        .controlSize(.small)
                        .tint(theme.color("ai"))
                } else {
                    Image(systemName: "sparkles")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.color("ai"))
                }

                VStack(alignment: .leading, spacing: 1) {
                    Text(busy.text)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(theme.color("textPrimary"))
                        .lineLimit(1)
                    if !busy.detail.isEmpty {
                        Text(busy.detail)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(theme.color("textSecondary"))
                            .lineLimit(1)
                    }
                }

                Spacer(minLength: 12)

                if let share = busy.share {
                    ProgressLine(share: share, height: 6)
                        .frame(width: 180)
                }

                if busy.signIn {
                    Button("Open browser") { engine.say("browser") }
                        .buttonStyle(QuietButton(small: true))
                }
                if busy.canStop {
                    Button(busy.signIn ? "Cancel" : "Stop") { engine.say("stop") }
                        .buttonStyle(QuietButton(small: true))
                }
            }
            .padding(.horizontal, 18)
            .frame(height: 44)
            .background(Color(token: theme.aiBg))
            Hairline()
        }
        .transition(.move(edge: .top).combined(with: .opacity))
    }
}

// MARK: - Toasts, Questions, Fatal

struct NoteView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let note: Note

    var body: some View {
        HStack(spacing: 10) {
            Circle().fill(theme.color(note.color)).frame(width: 7, height: 7)
            Text(note.text)
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(theme.color("textPrimary"))
                .fixedSize(horizontal: false, vertical: true)
            IconButton(name: "Close", symbol: "xmark", size: 22) { engine.note = nil }
        }
        .padding(.leading, 14)
        .padding(.trailing, 6)
        .padding(.vertical, 6)
        .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(theme.color(note.color).opacity(0.6), lineWidth: 1))
        .frame(maxWidth: 540)
        .task(id: note.id) {
            try? await Task.sleep(for: .seconds(["error", "attention"].contains(note.color) ? 12 : 6))
            if !Task.isCancelled, engine.note?.id == note.id { engine.note = nil }
        }
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}

/// No, then Yes. Yes waits a moment, so a click meant for what was here before never lands on it.
/// It is a click or Command-Y, never a bare letter: someone may be typing a name when the question appears.
struct YesNo: View {
    @State private var ready = false
    var danger = false
    let yes, no: () -> Void
    let id: Int

    init(danger: Bool = false, yes: @escaping () -> Void, no: @escaping () -> Void, id: Int) {
        (self.danger, self.yes, self.no, self.id) = (danger, yes, no, id)
    }

    var body: some View {
        HStack(spacing: 10) {
            Button(action: no) {
                HStack(spacing: 6) {
                    Text("No")
                    Text("Esc").font(.system(size: 10.5, weight: .medium, design: .monospaced)).opacity(0.75)
                }
            }
            .buttonStyle(QuietButton())
            .keyboardShortcut(.cancelAction)

            Button(action: yes) {
                HStack(spacing: 6) {
                    Text("Yes")
                    Text("Enter").font(.system(size: 10.5, weight: .medium, design: .monospaced)).opacity(0.85)
                }
            }
            .buttonStyle(MainButton(danger: danger))
            .keyboardShortcut(.defaultAction)
            .disabled(!ready)
            .background {
                Button("", action: yes)
                    .keyboardShortcut("y", modifiers: .command)
                    .disabled(!ready)
                    .opacity(0)
                    .accessibilityHidden(true)
            }
        }
        .task(id: id) {
            ready = false
            try? await Task.sleep(for: .seconds(0.5))
            if !Task.isCancelled { ready = true }
        }
    }
}

struct QuestionView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var typed = ""
    @State private var ready = false
    let question: Question

    var body: some View {
        ZStack {
            theme.modalDim.ignoresSafeArea().contentShape(Rectangle()).onTapGesture {}
            VStack(spacing: 0) {
                theme.accent.frame(height: 1.5)
                VStack(alignment: .leading, spacing: 14) {
                    if question.kind == "upload" {
                        HStack(spacing: 6) {
                            Text("To").foregroundStyle(theme.color("textSecondary"))
                            Text(question.to).fontWeight(.semibold).foregroundStyle(theme.color("primary"))
                        }
                        .font(.system(size: 13))
                        listed(question.items.count) {
                            ForEach(question.items, id: \.self) { item in
                                HStack(spacing: 9) {
                                    Image(systemName: symbol(for: item.name, folder: item.folder))
                                        .font(.system(size: 13))
                                        .foregroundStyle(theme.color("primary"))
                                        .frame(width: 18)
                                    Text(item.name)
                                        .foregroundStyle(theme.color("textPrimary"))
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                    Spacer(minLength: 10)
                                    Text(item.about)
                                        .font(.system(size: 11.5, design: .monospaced))
                                        .foregroundStyle(theme.color("textSecondary"))
                                        .fixedSize()
                                }
                            }
                        }
                    }
                    if question.lines.reduce(0, { $0 + $1.count / 70 + 1 }) > 11 {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 8) { lines }
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .frame(height: 220)
                    } else {
                        lines
                    }
                    if !question.warning.isEmpty {
                        Text(question.warning)
                            .font(.system(size: 13))
                            .foregroundStyle(theme.color("attention"))
                    }
                    if !question.list.isEmpty {
                        SectionTitle("EVERYTHING THAT WOULD BE SENT")
                        listed(question.list.count) {
                            ForEach(Array(question.list.enumerated()), id: \.offset) { _, line in
                                Text(line)
                                    .foregroundStyle(theme.color("textSecondary"))
                                    .textSelection(.enabled)
                            }
                        }
                    }
                    Text(question.title)
                        .font(.system(size: 17, weight: .bold))
                        .foregroundStyle(theme.color("textPrimary"))
                        .fixedSize(horizontal: false, vertical: true)
                    answers
                }
                .padding(22)
            }
            .frame(width: 520)
            .background(Color(token: theme.surface))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color(token: theme.border), lineWidth: 1))
        }
        .task { try? await Task.sleep(for: .seconds(0.5)); ready = true }
        .accessibilityAddTraits(.isModal)
    }

    private var lines: some View {
        ForEach(Array(question.lines.filter { !$0.isEmpty }.enumerated()), id: \.offset) { _, line in
            Text(line)
                .font(.system(size: 13))
                .foregroundStyle(theme.color("textSecondary"))
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func listed(_ count: Int, @ViewBuilder _ rows: () -> some View) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 7, content: rows)
                .font(.system(size: 12.5))
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
        }
        .frame(height: min(210, Double(count) * 23 + 20))
        .background(Color(token: theme.bg).opacity(0.6), in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Color(token: theme.hairline), lineWidth: 1))
    }

    @ViewBuilder private var answers: some View {
        switch question.kind {
        case "secret":
            SecretField(text: $typed, hint: "Type or paste it here") { engine.answer(typed); typed = "" }
            Button("Cancel") { engine.answer("") }.buttonStyle(QuietButton()).keyboardShortcut(.cancelAction)
        case "choices":
            VStack(spacing: 8) {
                ForEach(question.choices) { choice in
                    Button { engine.answer(choice.id) } label: {
                        Text(choice.label)
                            .foregroundStyle(theme.color(choice.danger ? "error" : "textPrimary"))
                            .frame(maxWidth: .infinity)
                    }
                    .disabled(!ready)
                }
                Button { engine.answer("") } label: { Text("Decide later").frame(maxWidth: .infinity) }
                    .keyboardShortcut(.cancelAction)
            }
            .buttonStyle(QuietButton())
        default:
            HStack {
                Spacer()
                YesNo(danger: question.danger, yes: { engine.answer("y") }, no: { engine.answer("n") }, id: question.id)
            }
        }
    }
}

struct FatalView: View {
    @Environment(\.theme) private var theme
    let text: String
    var body: some View {
        ZStack {
            theme.modalDim.ignoresSafeArea()
            VStack(spacing: 16) {
                Text(text)
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(theme.color("textPrimary"))
                    .multilineTextAlignment(.center)
                Button("Quit Drive Tunnel") { NSApp.terminate(nil) }
                    .buttonStyle(MainButton())
                    .keyboardShortcut(.defaultAction)
            }
            .padding(26)
            .frame(width: 420)
            .background(Color(token: theme.surface), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color(token: theme.border), lineWidth: 1))
        }
    }
}
