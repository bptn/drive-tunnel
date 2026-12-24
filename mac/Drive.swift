import SwiftUI

struct DriveView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var picked: String?
    @State private var naming = false
    @State private var newName = ""
    @State private var filter = ""

    private var shown: [DriveRow] { engine.driveRows.filter { filter.isEmpty || $0.name.localizedCaseInsensitiveContains(filter) } }
    private var choosing: Bool { engine.state.step == "folder" && engine.sending == nil }

    var body: some View {
        VStack(spacing: 14) {
            if let path = engine.sending {
                banner("Where should \((path as NSString).lastPathComponent) go?", engine.stack.isEmpty ? "Open a drive or folder." : "Uploading into: \(engine.stack.map(\.name).joined(separator: " / "))") {
                    Button("Cancel") { engine.sending = nil; engine.tab = .organize }.buttonStyle(QuietButton()).keyboardShortcut(.cancelAction)
                    Button { engine.upload([path], to: engine.stack) } label: { Label("Upload here", systemImage: "arrow.up") }
                        .buttonStyle(MainButton()).disabled(engine.stack.isEmpty)
                }
            } else if choosing {
                banner("Step 3 of 3: Choose your upload folder", "Where in Google Drive should your files go? You can change this any time.") {
                    Button("Use this folder") { engine.say("use_folder", ["stack": engine.placeInDrive(engine.stack)]) }
                        .buttonStyle(MainButton()).disabled(engine.stack.isEmpty)
                }
            }
            HStack(spacing: 16) {
                sidebar.frame(width: 216)
                DropArea(hint: engine.stack.isEmpty ? "Open a drive first" : "Drop to upload to \(engine.stack.last!.name)",
                         receive: { engine.upload($0.filter(\.isFileURL).map(\.path), to: engine.stack) }) {
                    VStack(spacing: 0) {
                        if engine.stack.isEmpty {
                            Empty(symbol: "externaldrive.connected.to.line.below", title: "Open a drive", about: "Team projects usually belong in a Shared drive.")
                        } else { list }
                    }.frame(maxWidth: .infinity, maxHeight: .infinity).card()
                }
            }
        }
        .onChange(of: engine.stack) { _ in picked = nil; naming = false; filter = "" }
    }

    private func banner(_ title: String, _ about: String, @ViewBuilder _ buttons: () -> some View) -> some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 15, weight: .bold)).foregroundStyle(theme.color("textPrimary"))
                Text(about).font(.system(size: 12)).foregroundStyle(theme.color("textSecondary"))
            }.lineLimit(1)
            Spacer()
            buttons()
        }
        .padding(.horizontal, 18).padding(.vertical, 13)
        .background(Color(token: theme.primaryBg), in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(theme.accent, lineWidth: 1))
        .disabled(!engine.busy.text.isEmpty)
    }

    private var sidebar: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 4) {
                let mine = engine.drives.filter(\.mine), shared = engine.drives.filter { !$0.mine }
                if !engine.drivesError.isEmpty {
                    Text(engine.drivesError).font(.system(size: 12)).foregroundStyle(theme.color("attention")).fixedSize(horizontal: false, vertical: true)
                    Button("Try again") { engine.listDrives() }.buttonStyle(QuietButton(small: true))
                } else if engine.drives.isEmpty { ProgressView().controlSize(.small).frame(maxWidth: .infinity).padding(20) }
                if !mine.isEmpty { SectionTitle("PERSONAL").padding(.leading, 6).padding(.vertical, 4) }
                ForEach(mine) { drive($0, "person.crop.circle.fill", "personal") }
                if !shared.isEmpty { SectionTitle("SHARED DRIVES").padding(.leading, 6).padding(.top, 14).padding(.bottom, 4) }
                ForEach(shared) { drive($0, "person.2.fill", "primary") }
            }.padding(12)
        }
        .frame(maxHeight: .infinity).card()
    }

    private func drive(_ row: DriveRow, _ picture: String, _ role: String) -> some View {
        Row(selected: engine.stack.first?.id == row.id, pick: { engine.openDrive([Place(id: row.id, name: row.name)]) }) {
            Image(systemName: picture).foregroundStyle(theme.color(role)).frame(width: 18)
            Text(row.name).font(.system(size: 13, weight: .medium)).foregroundStyle(theme.color("textPrimary")).lineLimit(1)
        }
    }

    private var list: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.openDrive(Array(engine.stack.dropLast())) }
                Crumbs(parts: engine.stack.map(\.name)) { engine.openDrive(Array(engine.stack.prefix($0 + 1))) }
                Spacer()
                Filter(text: $filter)
                IconButton(name: "Look again", symbol: "arrow.clockwise") { engine.openDrive(engine.stack); engine.listDrives() }
                Button { newName = ""; naming = true } label: { Label("New folder", systemImage: "folder.badge.plus") }.buttonStyle(QuietButton(small: true))
            }
            .padding(.horizontal, 12).frame(height: 50)
            Divider().overlay(Color(token: theme.hairline))
            if naming {
                HStack(spacing: 10) {
                    Image(systemName: "folder.fill").foregroundStyle(theme.color("primary"))
                    TextField("Folder name", text: $newName).textFieldStyle(.plain).font(.system(size: 13)).foregroundStyle(theme.color("textPrimary")).onSubmit(create)
                    Button("Cancel") { naming = false }.buttonStyle(QuietButton(small: true)).keyboardShortcut(.cancelAction)
                    Button("Create\u{2026}", action: create).buttonStyle(QuietButton(small: true)).disabled(newName.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                .padding(.horizontal, 22).frame(height: 44).background(Color(token: theme.chipBg))
            }
            if !engine.driveError.isEmpty {
                Empty(symbol: "wifi.exclamationmark", title: engine.driveError)
            } else if engine.driveRows.isEmpty {
                if engine.loadingDrive { ProgressView().controlSize(.small).frame(maxHeight: .infinity) }
                else { Empty(symbol: "tray", title: "This folder is empty.", about: "Drag files in to upload them here.") }
            } else if shown.isEmpty {
                Empty(symbol: "magnifyingglass", title: "No matches")
            } else {
                ScrollView {
                    LazyVStack(spacing: 2) {
                        ForEach(shown) { row in
                            Row(selected: picked == row.id, pick: { picked = row.id },
                                open: { if row.folder { engine.openDrive(engine.stack + [Place(id: row.id, name: row.name)]) } }) {
                                Image(systemName: symbol(for: row.name, folder: row.folder))
                                    .foregroundStyle(theme.color(row.folder ? "primary" : "textMuted")).frame(width: 20)
                                Text(row.name).font(.system(size: 13, weight: row.folder ? .medium : .regular))
                                    .foregroundStyle(theme.color(row.folder ? "textPrimary" : "textSecondary")).lineLimit(1).truncationMode(.middle)
                                Spacer(minLength: 12)
                                Text(row.size).font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color("textMuted"))
                            }
                        }
                    }.padding(8)
                }
            }
            if engine.sending == nil, !choosing {
                Divider().overlay(Color(token: theme.hairline))
                HStack(spacing: 10) {
                    Text("Drag files in to upload them to \u{201C}\(engine.stack.last?.name ?? "")\u{201D}.")
                        .font(.system(size: 12)).foregroundStyle(theme.color("textSecondary")).lineLimit(1)
                    Spacer()
                    Button { engine.chooseFiles(to: engine.stack) } label: { Label("Choose files\u{2026}", systemImage: "arrow.up") }.buttonStyle(MainButton())
                }
                .padding(.horizontal, 16).frame(height: 58).disabled(!engine.busy.text.isEmpty)
            }
        }
    }

    private func create() {
        let name = newName.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty else { return }
        naming = false
        engine.say("new_folder", ["stack": engine.placeInDrive(engine.stack), "name": name])
    }
}

/// Steps 1 and 2, where Google Drive or the uploads would be.
struct SetupView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var code = ""

    var body: some View {
        DropArea(hint: "Drop your connection file", receive: { if let file = $0.first(where: \.isFileURL) { engine.say("connection", ["path": file.path]) } }) {
            VStack(spacing: 16) {
                Image(systemName: picture).font(.system(size: 42, weight: .light)).foregroundStyle(theme.accent)
                Text(title).font(.system(size: 24, weight: .bold)).foregroundStyle(theme.color("textPrimary"))
                Text(about).font(.system(size: 13)).foregroundStyle(theme.color("textSecondary")).multilineTextAlignment(.center).lineSpacing(3)
                controls
                Text("Only organizing folders today? You can do that without signing in.").font(.system(size: 12)).foregroundStyle(theme.color("textMuted")).padding(.top, 10)
            }
            .frame(maxWidth: 460).frame(maxWidth: .infinity, maxHeight: .infinity).card()
        }
        .disabled(!engine.busy.text.isEmpty && !engine.busy.signIn)
    }

    private var offline: Bool { !engine.state.offline.isEmpty }
    private var connecting: Bool { engine.state.step == "connect" }
    private var picture: String { offline ? "wifi.exclamationmark" : connecting ? (engine.state.sealed ? "key" : "link") : "person.crop.circle.badge.checkmark" }
    private var title: String {
        offline ? "Can't connect" : connecting ? (engine.state.sealed ? "Step 1 of 3: Enter your unlock code" : "Step 1 of 3: Add your connection file") : "Sign in to Google Drive"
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
            Button { engine.say("sign_in") } label: { Label("Sign in with Google", systemImage: "arrow.up.forward.app") }.buttonStyle(MainButton())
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
            SecureField(hint, text: $text).textFieldStyle(.plain).font(.system(size: 14)).foregroundStyle(theme.color("textPrimary"))
                .focused($typing).onSubmit { if !text.isEmpty { done() } }
                .padding(.horizontal, 12).frame(height: 34)
                .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 9))
                .overlay(RoundedRectangle(cornerRadius: 9).strokeBorder(typing ? AnyShapeStyle(theme.accent) : AnyShapeStyle(Color(token: theme.border))))
            Button("Continue", action: done).buttonStyle(MainButton()).disabled(text.isEmpty)
        }
        .frame(maxWidth: 380).onAppear { typing = true }
    }
}
