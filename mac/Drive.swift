import SwiftUI

struct DriveView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var newName = ""
    @FocusState private var namingFocused: Bool

    private var shown: [DriveRow] {
        engine.driveRows.filter { engine.driveFilter.isEmpty || $0.name.localizedCaseInsensitiveContains(engine.driveFilter) }
    }

    private var choosing: Bool {
        engine.state.step == "folder" && engine.sending == nil
    }

    var body: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: 210)
            Hairline(vertical: true)

            VStack(spacing: 0) {
                if let path = engine.sending {
                    band(
                        "Where should \((path as NSString).lastPathComponent) go?",
                        engine.stack.isEmpty ? "Open a drive or folder." : "Uploading into: \(engine.stack.map(\.name).joined(separator: " \u{203A} "))  \u{00B7}  Team projects usually belong in a Shared drive."
                    ) {
                        Button("Cancel") { engine.sending = nil; engine.tab = .organize }
                            .buttonStyle(QuietButton())
                            .keyboardShortcut(.cancelAction)
                        Button { engine.upload([path], to: engine.stack) } label: {
                            Label("Upload here", systemImage: "arrow.up")
                        }
                        .buttonStyle(MainButton())
                        .disabled(engine.stack.isEmpty)
                    }
                    Hairline()
                } else if choosing {
                    band(
                        "Step 3 of 3: Choose your upload folder",
                        "Where in Google Drive should your files go? You can change this any time."
                    ) {
                        Button("Use this folder") {
                            engine.say("use_folder", ["stack": engine.placeInDrive(engine.stack)])
                        }
                        .buttonStyle(MainButton())
                        .disabled(engine.stack.isEmpty)
                    }
                    Hairline()
                }

                DropArea(
                    hint: engine.stack.isEmpty ? "Open a drive first" : "Drop to upload to \(engine.stack.last!.name)",
                    receive: { engine.upload($0.filter(\.isFileURL).map(\.path), to: engine.stack) }
                ) {
                    VStack(spacing: 0) {
                        if engine.stack.isEmpty {
                            Empty(
                                symbol: "externaldrive.connected.to.line.below",
                                title: "Open a drive",
                                about: "Team projects usually belong in a Shared drive."
                            )
                        } else {
                            list
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
        }
        .onChange(of: engine.stack) { _ in engine.drivePicked = nil; engine.driveNaming = false; engine.driveFilter = "" }
    }

    // MARK: - Flat Tinted Handoff Band (54 pt, no gradient outline)

    private func band(_ title: String, _ about: String, @ViewBuilder _ buttons: () -> some View) -> some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 14.5, weight: .bold))
                    .foregroundStyle(theme.color("textPrimary"))
                Text(about)
                    .font(.system(size: 12))
                    .foregroundStyle(theme.color("textSecondary"))
            }
            .lineLimit(1)
            Spacer(minLength: 12)
            buttons()
        }
        .padding(.horizontal, 20)
        .frame(height: 54)
        .background(theme.bandFill)
        .disabled(!engine.busy.text.isEmpty)
    }

    // MARK: - Flush Left Sidebar (210 pt)

    private var sidebar: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 2) {
                let mine = engine.drives.filter(\.mine)
                let shared = engine.drives.filter { !$0.mine }

                if !engine.drivesError.isEmpty {
                    Text(engine.drivesError)
                        .font(.system(size: 12))
                        .foregroundStyle(theme.color("attention"))
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(8)
                    Button("Try again") { engine.listDrives() }
                        .buttonStyle(QuietButton(small: true))
                        .padding(.horizontal, 8)
                } else if engine.drives.isEmpty {
                    ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(20)
                }

                if !mine.isEmpty {
                    SectionTitle("PERSONAL")
                        .padding(.leading, 8)
                        .padding(.top, 2)
                        .padding(.bottom, 6)
                    ForEach(mine) { row in
                        drive(row, "externaldrive", "personal", isPersonal: true)
                    }
                    Hairline().padding(.vertical, 10)
                }

                if !shared.isEmpty {
                    SectionTitle("SHARED DRIVES")
                        .padding(.leading, 8)
                        .padding(.bottom, 6)
                    ForEach(shared) { row in
                        drive(row, "person.2", "primary", isPersonal: false)
                    }
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 12)
        }
        .frame(maxHeight: .infinity)
        .background(theme.sidebarFill)
    }

    private func drive(_ row: DriveRow, _ picture: String, _ role: String, isPersonal: Bool) -> some View {
        let selected = engine.stack.first?.id == row.id
        return Row(
            selected: selected,
            height: 30,
            horizontalPadding: 10,
            spacing: 8,
            // Exception in spec: My Drive keeps a solid personal left bar.
            solidBarRole: isPersonal ? "personal" : nil,
            pick: { engine.openDrive([Place(id: row.id, name: row.name)]) }
        ) {
            Image(systemName: picture)
                .font(.system(size: 13.5, weight: .medium))
                .foregroundStyle(theme.color(role))
                .frame(width: 18)
            Text(row.name)
                .font(.system(size: 13, weight: selected ? .semibold : .medium))
                .foregroundStyle(theme.color(isPersonal && selected ? "personal" : "textPrimary"))
                .lineLimit(1)
            if isPersonal {
                Spacer(minLength: 4)
                Badge(text: "Personal", role: "personal")
            }
        }
    }

    // MARK: - Main Drive Workspace

    private var list: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") {
                    engine.openDrive(Array(engine.stack.dropLast()))
                }
                Crumbs(parts: engine.stack.map(\.name)) {
                    engine.openDrive(Array(engine.stack.prefix($0 + 1)))
                }
                Spacer()
                Filter(text: $engine.driveFilter)
                IconButton(name: "Look again", symbol: "arrow.clockwise") {
                    engine.openDrive(engine.stack)
                    engine.listDrives()
                }
                Button { newName = ""; engine.driveNaming = true } label: {
                    Label("New folder", systemImage: "plus")
                }
                .buttonStyle(QuietButton(small: true))
            }
            .padding(.horizontal, 16)
            .frame(height: 52)

            ListHeader()

            if engine.driveNaming {
                HStack(spacing: 10) {
                    Image(systemName: "folder")
                        .foregroundStyle(theme.color("primary"))
                    TextField("Folder name", text: $newName)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13))
                        .foregroundStyle(theme.color("textPrimary"))
                        .focused($namingFocused)
                        .onAppear { namingFocused = true }
                        .onSubmit(create)
                    Button("Cancel") { engine.driveNaming = false }
                        .buttonStyle(QuietButton(small: true))
                        .keyboardShortcut(.cancelAction)
                    Button("Create\u{2026}", action: create)
                        .buttonStyle(MainButton(small: true))
                        .disabled(newName.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                .padding(.horizontal, 20)
                .frame(height: 44)
                .background(Color(token: theme.chipBg))
                Hairline()
            }

            if !engine.driveError.isEmpty {
                Empty(symbol: "wifi.exclamationmark", title: engine.driveError)
            } else if engine.driveRows.isEmpty {
                if engine.loadingDrive {
                    ProgressView().controlSize(.small).frame(maxHeight: .infinity)
                } else {
                    Empty(symbol: "tray", title: "This folder is empty.", about: "Drag files in to upload them here.")
                }
            } else if shown.isEmpty {
                Empty(symbol: "magnifyingglass", title: "No matches")
            } else {
                ScrollView {
                    LazyVStack(spacing: 1) {
                        ForEach(shown) { row in
                            let isSelected = engine.drivePicked == row.id
                            Row(
                                selected: isSelected,
                                height: 34,
                                horizontalPadding: 12,
                                spacing: 10,
                                pick: { engine.drivePicked = row.id },
                                open: { if row.folder { engine.openDrive(engine.stack + [Place(id: row.id, name: row.name)]) } }
                            ) {
                                Image(systemName: symbol(for: row.name, folder: row.folder))
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(theme.color(row.folder ? "primary" : "textSecondary"))
                                    .frame(width: 20)
                                Text(row.name)
                                    .font(.system(size: 13, weight: isSelected ? .semibold : .medium))
                                    .foregroundStyle(theme.color("textPrimary"))
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Spacer(minLength: 12)
                                Text(row.size.isEmpty ? "\u{2014}" : row.size)
                                    .font(.system(size: 12, design: .monospaced))
                                    .foregroundStyle(theme.color("textSecondary"))
                                    .fixedSize()
                            }
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                }
            }

            if !choosing {
                HStack(spacing: 10) {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(theme.color("primary"))
                    Text("Drag files in to upload them to \u{201C}\(engine.stack.last?.name ?? "")\u{201D}.")
                        .font(.system(size: 12))
                        .foregroundStyle(theme.color("textSecondary"))
                        .lineLimit(1)
                    Spacer()
                    Button("Choose files\u{2026}") { engine.chooseFiles(to: engine.stack) }
                        .buttonStyle(QuietButton(small: true))
                }
                .padding(.horizontal, 16)
                .frame(height: 44)
                .background(Color(token: theme.surface).opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
                .overlay(
                    RoundedRectangle(cornerRadius: 8)
                        .strokeBorder(theme.color("primary").opacity(0.55), style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
                )
                .padding(.horizontal, 20)
                .padding(.bottom, 16)
                .disabled(!engine.busy.text.isEmpty)
            }
        }
    }

    private func create() {
        let name = newName.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty else { return }
        engine.driveNaming = false
        newName = ""
        engine.say("new_folder", ["stack": engine.placeInDrive(engine.stack), "name": name])
    }
}

/// Steps 1 and 2, where Google Drive or the uploads would be.
struct SetupView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var code = ""

    var body: some View {
        DropArea(
            hint: "Drop your connection file",
            receive: { if let file = $0.first(where: \.isFileURL) { engine.say("connection", ["path": file.path]) } }
        ) {
            VStack(spacing: 16) {
                if !offline {
                    HStack(spacing: 8) {
                        stepDot(1, active: connecting)
                        stepDot(2, active: !connecting)
                        stepDot(3, active: false)
                    }
                    .padding(.bottom, 4)
                }

                Image(systemName: picture)
                    .font(.system(size: 36, weight: .light))
                    .foregroundStyle(theme.color("primary"))
                Text(title)
                    .font(.system(size: 22, weight: .bold))
                    .foregroundStyle(theme.color("textPrimary"))
                Text(about)
                    .font(.system(size: 13))
                    .foregroundStyle(theme.color("textSecondary"))
                    .multilineTextAlignment(.center)
                    .lineSpacing(3)
                controls
                Text("Only organizing folders today? You can do that without signing in.")
                    .font(.system(size: 12))
                    .foregroundStyle(theme.color("textSecondary"))
                    .padding(.top, 8)
            }
            .frame(maxWidth: 460)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(24)
        }
        .disabled(!engine.busy.text.isEmpty && !engine.busy.signIn)
    }

    private func stepDot(_ step: Int, active: Bool) -> some View {
        Text("\(step)")
            .font(.system(size: 10.5, weight: .bold, design: .monospaced))
            .foregroundStyle(active ? theme.onPrimary : theme.color("textSecondary"))
            .frame(width: 22, height: 22)
            .background(active ? theme.color("primary") : Color(token: theme.chipBg), in: Circle())
            .overlay(Circle().strokeBorder(active ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
    }

    private var offline: Bool { !engine.state.offline.isEmpty }
    private var connecting: Bool { engine.state.step == "connect" }
    private var picture: String { offline ? "wifi.exclamationmark" : connecting ? (engine.state.sealed ? "key" : "link") : "person.crop.circle.badge.checkmark" }
    private var title: String {
        offline ? "Can't connect" : connecting ? (engine.state.sealed ? "Step 1 of 3: Enter your unlock code" : "Step 1 of 3: Add your connection file") : "Step 2 of 3: Sign in to Google Drive"
    }
    private var about: String {
        if offline { return engine.state.offline }
        if !connecting { return "Your browser opens. Choose your work account, then come back here." }
        return engine.state.sealed
            ? "It links this Mac to your company's Google Drive and turns on the AI key. Each computer has its own code. If you don't have one, ask \(engine.contact)."
            : "This file links Drive Tunnel to your company's Google Drive. It's probably in your Downloads folder, and its name usually starts with \u{201C}client_secret\u{201D}. Keep it private. If you don't have it, ask \(engine.contact)."
    }

    @ViewBuilder private var controls: some View {
        if offline {
            Button("Try again") { engine.say("connect") }.buttonStyle(MainButton())
        } else if engine.state.step == "loading" {
            ProgressView().controlSize(.small)
        } else if connecting, engine.state.sealed {
            SecretField(text: $code, hint: "Unlock code") { engine.say("code", ["code": code]); code = "" }
        } else if connecting {
            Button("Choose the file\u{2026}") { engine.chooseConnection() }.buttonStyle(MainButton())
        } else {
            Button { engine.say("sign_in") } label: {
                Label("Sign in with Google", systemImage: "arrow.up.forward.app")
            }
            .buttonStyle(MainButton())
        }
    }
}

struct SecretField: View {
    @Environment(\.theme) private var theme
    @FocusState private var typing: Bool
    @Binding var text: String
    let hint: String
    let done: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            SecureField(hint, text: $text)
                .textFieldStyle(.plain)
                .font(.system(size: 13.5))
                .foregroundStyle(theme.color("textPrimary"))
                .focused($typing)
                .onSubmit { if !text.isEmpty { done() } }
                .padding(.horizontal, 12)
                .frame(height: 32)
                .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 6))
                .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(typing ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
            Button("Continue", action: done)
                .buttonStyle(MainButton())
                .disabled(text.isEmpty)
        }
        .frame(maxWidth: 380)
        .onAppear { typing = true }
    }
}
