import AppKit
import SwiftUI

struct MainView: View {
    @EnvironmentObject private var engine: Engine
    @State private var showThemes = false

    var body: some View {
        let theme = engine.theme
        ZStack {
            theme.background
            VStack(spacing: 0) {
                header
                Group {
                    if engine.tab == .organize { OrganizeView() }
                    else if !engine.signedIn { SetupView() }
                    else if engine.tab == .drive || engine.state.step == "folder" { DriveView() }
                    else { UploadsView() }
                }
                .padding(18).frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .ignoresSafeArea(.container, edges: .top)  // the header is the title bar
            .disabled(engine.question != nil || !engine.fatal.isEmpty)  // Y, N and Esc belong to what is on top
            VStack(spacing: 10) {
                Spacer()
                if let note = engine.note { NoteView(note: note) }
                if !engine.busy.text.isEmpty { BusyView(busy: engine.busy) }
            }.padding(.bottom, 26).animation(.spring(duration: 0.3), value: engine.note)
            if let question = engine.question { QuestionView(question: question).id(question.id) }
            if !engine.fatal.isEmpty { FatalView(text: engine.fatal) }
        }
        .environment(\.theme, theme)
        .tint(theme.color("primary"))
        .preferredColorScheme(theme.dark ? .dark : .light)
        .frame(minWidth: 980, minHeight: 600)
        .animation(.easeInOut(duration: 0.25), value: theme.id)
    }

    private var header: some View {
        let theme = engine.theme
        return VStack(spacing: 0) {
            ZStack {
                HStack(spacing: 10) {
                    Text("DRIVE TUNNEL").font(.system(size: 15, weight: .heavy)).tracking(2.2).foregroundStyle(theme.accent).fixedSize()
                        .shadow(color: theme.color("primary").opacity(theme.neonOutline || theme.glowColor != nil ? 0.55 : 0), radius: 9)
                    Spacer()
                    if !engine.state.update.isEmpty {
                        IconButton(name: "Version \(engine.state.update) is out", symbol: "arrow.down.circle.fill", color: "attention", action: engine.showUpdate)
                    }
                    Button { showThemes.toggle() } label: { Image(systemName: "paintpalette.fill") }
                        .buttonStyle(QuietButton(small: true)).help("Theme").accessibilityLabel("Theme")
                        .popover(isPresented: $showThemes, arrowEdge: .bottom) { ThemePicker().environmentObject(engine).environment(\.theme, engine.theme) }
                    if engine.signedIn { account }
                }
                .padding(.leading, 86).padding(.trailing, 18)
                tabs
            }
            .frame(height: 58)
            theme.accent.frame(height: 2).shadow(color: theme.color("primary").opacity(theme.neonOutline || theme.glowColor != nil ? 0.8 : 0.25), radius: 5, y: 1)
        }
        .background(theme.chrome.ignoresSafeArea())
    }

    private var tabs: some View {
        HStack(spacing: 4) {
            tab(.organize, "ORGANIZE", "sparkles", "1")
            tab(.drive, "GOOGLE DRIVE", "externaldrive.fill.badge.icloud", "2")
            tab(.uploads, "UPLOADS", "arrow.up.circle.fill", "3")
        }
        .padding(4).background(Color(token: engine.theme.bg).opacity(0.55), in: Capsule(style: .circular))
        .overlay(Capsule(style: .circular).inset(by: 0.5).stroke(Color(token: engine.theme.border)))
    }

    private func tab(_ which: Tab, _ name: String, _ picture: String, _ key: KeyEquivalent) -> some View {
        let theme = engine.theme, here = engine.tab == which
        let asking = engine.state.uploads.filter { $0.ask || ($0.status == "failed" && $0.computer.isEmpty) }.count
        let going = engine.state.uploads.filter { ["uploading", "waiting"].contains($0.status) }.count
        return Button { engine.tab = which } label: {
            HStack(spacing: 6) {
                Image(systemName: picture).font(.system(size: 11, weight: .semibold))
                Text(name).font(.system(size: 12, weight: .bold)).tracking(0.5).fixedSize()
                if which == .uploads, asking + going > 0 {
                    Text("\(asking > 0 ? asking : going)").font(.system(size: 10, weight: .bold).monospacedDigit()).foregroundStyle(Color(token: theme.bg))
                        .padding(.horizontal, 6).padding(.vertical, 1).background(theme.color(asking > 0 ? "attention" : "primary"), in: Capsule())
                }
            }
            .foregroundStyle(theme.color(here ? "primary" : "textSecondary"))
            .padding(.horizontal, 14).frame(height: 28)
            .background { if here { Capsule().fill(Color(token: theme.primaryBg)).shadow(color: theme.color("primary").opacity(theme.neonOutline ? 0.5 : 0), radius: 7) } }
            .contentShape(Capsule())
        }
        .buttonStyle(.plain).keyboardShortcut(key, modifiers: .command).accessibilityAddTraits(here ? .isSelected : [])
    }

    private var account: some View {
        Menu {
            Button("Switch Google account\u{2026}") { engine.say("account", ["choice": "switch"]) }
            Button(engine.state.sharing ? "One list on all your Macs: On" : "One list on all your Macs: Off") { engine.say("account", ["choice": "share"]) }
            Button("Enter or change unlock code\u{2026}") { engine.say("account", ["choice": "code"]) }
            Divider()
            Button("Sign out\u{2026}") { engine.say("account", ["choice": "out"]) }
        } label: {
            Text(engine.shortAccount).font(.system(size: 12, weight: .medium))
        }
        .menuStyle(.borderlessButton).fixedSize().help(engine.state.account).foregroundStyle(engine.theme.color("textSecondary"))
    }
}

struct ThemePicker: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(Array(engine.picker.prefix(1))) { row in
                    Button { engine.say("theme", ["theme": row.id]) } label: {
                        HStack {
                            Image(systemName: "circle.lefthalf.filled")
                            Text(row.name).font(.system(size: 13, weight: .semibold))
                            Spacer()
                            if engine.state.theme == row.id { Image(systemName: "checkmark").foregroundStyle(theme.color("verified")) }
                        }.foregroundStyle(theme.color("textPrimary")).padding(12).contentShape(Rectangle()).card(radius: 10)
                    }.buttonStyle(.plain)
                }
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible())], spacing: 10) {
                    ForEach(engine.picker.dropFirst()) { row in if let look = engine.themes[row.id] { swatch(row, look) } }
                }
                Text("Changes apply right away and stay on this Mac.").font(.system(size: 11)).foregroundStyle(theme.color("textMuted"))
            }.padding(14)
        }
        .frame(width: 380, height: 470).background(Color(token: theme.surface))
    }

    private func swatch(_ row: PickerRow, _ look: Theme) -> some View {
        let here = engine.state.theme == row.id
        return Button { engine.say("theme", ["theme": row.id]) } label: {
            VStack(alignment: .leading, spacing: 7) {
                Capsule().fill(look.accent).frame(height: 4)
                Text(row.name).font(.system(size: 12, weight: .bold)).foregroundStyle(look.color("textPrimary")).lineLimit(1).minimumScaleFactor(0.8)
                HStack(spacing: 5) {
                    ForEach(["primary", "personal", "ai", "verified"], id: \.self) { Circle().fill(look.color($0)).frame(width: 9, height: 9) }
                    Spacer()
                    if here { Image(systemName: "checkmark.circle.fill").foregroundStyle(look.color("verified")) }
                }.frame(height: 14)
            }
            .padding(11).background(look.background.clipShape(RoundedRectangle(cornerRadius: 10)))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(here ? AnyShapeStyle(look.accent) : AnyShapeStyle(Color(token: look.border)), lineWidth: here ? 2 : 1))
            .contentShape(Rectangle())
        }.buttonStyle(.plain).accessibilityAddTraits(here ? .isSelected : [])
    }
}

struct NoteView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let note: Note

    var body: some View {
        HStack(spacing: 10) {
            Circle().fill(theme.color(note.color)).frame(width: 8, height: 8)
            Text(note.text).font(.system(size: 13, weight: .medium)).foregroundStyle(theme.color("textPrimary")).fixedSize(horizontal: false, vertical: true)
            IconButton(name: "Close", symbol: "xmark") { engine.note = nil }
        }
        .padding(.leading, 16).padding(.trailing, 6).padding(.vertical, 5)
        .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(theme.color(note.color).opacity(0.6)))
        .compositingGroup().shadow(color: .black.opacity(0.25), radius: 14, y: 5).frame(maxWidth: 620)
        .task(id: note.id) {
            try? await Task.sleep(for: .seconds(["error", "attention"].contains(note.color) ? 12 : 6))
            if !Task.isCancelled, engine.note?.id == note.id { engine.note = nil }
        }
        .transition(.move(edge: .bottom).combined(with: .opacity))
    }
}

struct BusyView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let busy: Busy

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 12) {
                if busy.share == nil { ProgressView().controlSize(.small) }
                VStack(alignment: .leading, spacing: 2) {
                    Text(busy.text).font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary")).lineLimit(2)
                    if !busy.detail.isEmpty { Text(busy.detail).font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color("textSecondary")) }
                }
                Spacer(minLength: 20)
                if busy.signIn { Button("Open browser again") { engine.say("browser") }.buttonStyle(QuietButton(small: true)) }
                if busy.canStop { Button(busy.signIn ? "Cancel" : "Stop") { engine.say("stop") }.buttonStyle(QuietButton(small: true)) }
            }
            if let share = busy.share { ProgressLine(share: share) }
        }
        .padding(15).frame(width: 520)
        .background(Color(token: theme.surface), in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(theme.accent, lineWidth: 1))
        .compositingGroup().shadow(color: .black.opacity(0.3), radius: 18, y: 6)
    }
}

/// No, then Yes. Yes waits a moment, so a click meant for what was here before never lands on it.
/// It is a click or Command-Y, never a bare letter: someone may be typing a name when the question appears.
struct YesNo: View {
    @State private var ready = false
    var danger = false
    let yes, no: () -> Void
    let id: Int

    init(danger: Bool = false, yes: @escaping () -> Void, no: @escaping () -> Void, id: Int) { (self.danger, self.yes, self.no, self.id) = (danger, yes, no, id) }

    var body: some View {
        HStack(spacing: 10) {
            Button(action: no) { Text("No").frame(minWidth: 44) }.buttonStyle(QuietButton()).keyboardShortcut(.cancelAction).help("Esc")
            Button(action: yes) { Text("Yes").frame(minWidth: 44) }.buttonStyle(MainButton(danger: danger)).keyboardShortcut("y", modifiers: .command).help("\u{2318}Y").disabled(!ready)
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
            Color.black.opacity(0.45).ignoresSafeArea().contentShape(Rectangle()).onTapGesture {}
            VStack(alignment: .leading, spacing: 14) {
                if question.kind == "upload" {
                    HStack(spacing: 6) {
                        Text("To").foregroundStyle(theme.color("textMuted"))
                        Text(question.to).fontWeight(.semibold).foregroundStyle(theme.color("primary"))
                    }.font(.system(size: 13))
                    listed(question.items.count) {
                        ForEach(question.items, id: \.self) { item in
                            HStack(spacing: 9) {
                                Image(systemName: symbol(for: item.name, folder: item.folder)).foregroundStyle(theme.color("primary")).frame(width: 18)
                                Text(item.name).foregroundStyle(theme.color("textPrimary")).lineLimit(1).truncationMode(.middle)
                                Spacer(minLength: 10)
                                Text(item.about).foregroundStyle(theme.color("textMuted")).fixedSize()
                            }
                        }
                    }
                }
                if question.lines.reduce(0, { $0 + $1.count / 70 + 1 }) > 11 {
                    ScrollView { VStack(alignment: .leading, spacing: 8) { lines }.frame(maxWidth: .infinity, alignment: .leading) }.frame(height: 220)
                } else {
                    lines
                }
                if !question.warning.isEmpty { Text(question.warning).font(.system(size: 13)).foregroundStyle(theme.color("attention")) }
                if !question.list.isEmpty {
                    SectionTitle("EVERYTHING THAT WOULD BE SENT")
                    listed(question.list.count) {
                        ForEach(Array(question.list.enumerated()), id: \.offset) { _, line in
                            Text(line).foregroundStyle(theme.color("textSecondary")).textSelection(.enabled)
                        }
                    }
                }
                Text(question.title).font(.system(size: 18, weight: .bold)).foregroundStyle(theme.color("textPrimary")).fixedSize(horizontal: false, vertical: true)
                answers
            }
            .padding(24).frame(width: 520)
            .background(Color(token: theme.surface), in: RoundedRectangle(cornerRadius: 18))
            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(theme.neonOutline ? AnyShapeStyle(theme.accent) : AnyShapeStyle(Color(token: theme.border)), lineWidth: 1.5))
            .compositingGroup()
            .shadow(color: theme.neonOutline ? theme.color("primary").opacity(0.35) : .black.opacity(0.35), radius: 30, y: 8)
        }
        .task { try? await Task.sleep(for: .seconds(0.5)); ready = true }
        .accessibilityAddTraits(.isModal)
    }

    private var lines: some View {
        ForEach(Array(question.lines.filter { !$0.isEmpty }.enumerated()), id: \.offset) { _, line in
            Text(line).font(.system(size: 13)).foregroundStyle(theme.color("textSecondary")).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func listed(_ count: Int, @ViewBuilder _ rows: () -> some View) -> some View {
        ScrollView { LazyVStack(alignment: .leading, spacing: 7, content: rows).font(.system(size: 12.5)).frame(maxWidth: .infinity, alignment: .leading).padding(12) }
            .frame(height: min(210, Double(count) * 23 + 20))
            .background(Color(token: theme.bg).opacity(0.6), in: RoundedRectangle(cornerRadius: 10))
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
                        Text(choice.label).foregroundStyle(theme.color(choice.danger ? "error" : "textPrimary")).frame(maxWidth: .infinity)
                    }.disabled(!ready)
                }
                Button { engine.answer("") } label: { Text("Decide later").frame(maxWidth: .infinity) }.keyboardShortcut(.cancelAction)
            }.buttonStyle(QuietButton())
        default:
            HStack { Spacer(); YesNo(danger: question.danger, yes: { engine.answer("y") }, no: { engine.answer("n") }, id: question.id) }
        }
    }
}

struct FatalView: View {
    @Environment(\.theme) private var theme
    let text: String
    var body: some View {
        ZStack {
            Color.black.opacity(0.5).ignoresSafeArea()
            VStack(spacing: 16) {
                Text(text).font(.system(size: 14, weight: .medium)).multilineTextAlignment(.center)
                Button("Quit Drive Tunnel") { NSApp.terminate(nil) }.keyboardShortcut(.defaultAction)
            }.padding(28).frame(width: 420).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
        }
    }
}
