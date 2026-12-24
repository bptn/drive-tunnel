import AppKit
import SwiftUI

struct OrganizeView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme

    var body: some View {
        if let preview = engine.preview {
            PreviewView(preview: preview)
        } else if let plan = engine.plan {
            PlanView(plan: plan)
        } else {
            HStack(spacing: 16) {
                sidebar.frame(width: 216)
                DropArea(hint: "Drop a folder to open it here", receive: engine.receive) {
                    VStack(spacing: 0) {
                        if engine.trail.isEmpty { start } else { list }
                    }.frame(maxWidth: .infinity, maxHeight: .infinity).card()
                }
            }
        }
    }

    private var shown: [FileRow] { engine.rows.filter { engine.filter.isEmpty || $0.name.localizedCaseInsensitiveContains(engine.filter) } }

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 4) {
            places("DISKS", engine.disks.filter(\.disk), "externaldrive.fill", "personal")
            places("THIS MAC", engine.disks.filter { !$0.disk }, "folder.fill", "primary")
            Spacer()
            Button { engine.chooseFolder() } label: { Label("Choose a folder\u{2026}", systemImage: "folder.badge.plus").frame(maxWidth: .infinity) }
                .buttonStyle(QuietButton())
        }
        .padding(12).frame(maxHeight: .infinity).card()
    }

    @ViewBuilder private func places(_ title: String, _ places: [FileRow], _ picture: String, _ role: String) -> some View {
        if title == "DISKS" || !places.isEmpty {
            SectionTitle(title).padding(.leading, 6).padding(.top, title == "DISKS" ? 4 : 14).padding(.bottom, 4)
        }
        if places.isEmpty, title == "DISKS" {
            Text("Plug in a disk and it shows up here.").font(.system(size: 12)).foregroundStyle(theme.color("textMuted")).padding(.horizontal, 6)
        }
        ForEach(places) { place in
            let open = { engine.openFolder([place.path]) }
            Row(selected: engine.trail.first == place.path, pick: open, open: {}) {
                Image(systemName: picture).foregroundStyle(theme.color(role)).frame(width: 18)
                Text(place.name).font(.system(size: 13, weight: .medium)).foregroundStyle(theme.color("textPrimary")).lineLimit(1)
            }
        }
    }

    private var start: some View {
        VStack(spacing: 14) {
            Spacer()
            Image(systemName: "sparkles").font(.system(size: 40, weight: .light)).foregroundStyle(theme.accent)
                .shadow(color: theme.color("primary").opacity(theme.glowColor != nil || theme.neonOutline ? 0.6 : 0), radius: 16)
            Text("Which folder do you want to sort?").font(.system(size: 22, weight: .bold)).foregroundStyle(theme.color("textPrimary"))
            Text("Open a disk or folder on the left, or drag one in.\nYou see the new layout first, and nothing moves until you say yes.")
                .font(.system(size: 13)).foregroundStyle(theme.color("textSecondary")).multilineTextAlignment(.center).lineSpacing(3)
            Spacer()
            Text("Using Drive Tunnel AI. Drag a naming rules file here anytime to customize.")
                .font(.system(size: 12)).foregroundStyle(theme.color("textMuted")).padding(.bottom, 18)
        }
    }

    private var list: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.openFolder(Array(engine.trail.dropLast())) }
                    .keyboardShortcut("[", modifiers: .command)
                Crumbs(parts: engine.trail.map { ($0 as NSString).lastPathComponent }) { engine.openFolder(Array(engine.trail.prefix($0 + 1))) }
                Spacer()
                Filter(text: $engine.filter)
                IconButton(name: "Show in Finder", symbol: "arrow.up.forward.square") {
                    if let path = engine.picked ?? engine.trail.last { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
                }
            }
            .padding(.horizontal, 12).frame(height: 50)
            Divider().overlay(Color(token: theme.hairline))
            if !engine.result.isEmpty { ResultCard() }
            if !engine.rowsError.isEmpty {
                Empty(symbol: "lock", title: engine.rowsError)
            } else if engine.rows.isEmpty {
                if engine.loadingRows { ProgressView().controlSize(.small).frame(maxHeight: .infinity) } else { Empty(symbol: "folder", title: "This folder is empty.") }
            } else if shown.isEmpty {
                Empty(symbol: "magnifyingglass", title: "No matches")
            } else {
                ScrollView {
                    LazyVStack(spacing: 2) {
                        ForEach(shown) { row in
                            Row(selected: engine.picked == row.path, pick: { engine.picked = row.path },
                                open: { if row.folder { engine.openFolder(engine.trail + [row.path]) } }) {
                                Image(systemName: symbol(for: row.name, folder: row.folder))
                                    .foregroundStyle(theme.color(row.folder ? "primary" : "textMuted")).frame(width: 20)
                                Text(row.name).font(.system(size: 13, weight: row.folder ? .medium : .regular))
                                    .foregroundStyle(theme.color(row.folder ? "textPrimary" : "textSecondary")).lineLimit(1).truncationMode(.middle)
                                Spacer(minLength: 12)
                                if engine.canPutBack.contains(row.path) { Badge(text: "Sorted", role: "ai") }
                                Text(row.size).font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color("textMuted"))
                            }
                        }
                    }.padding(8)
                }
                .contentShape(Rectangle()).onTapGesture { engine.picked = nil }
            }
            actions
        }
    }

    private var actions: some View {
        let target = engine.target
        let name = target?.name ?? (engine.trail.last.map { ($0 as NSString).lastPathComponent } ?? "")
        let whole = target == nil && engine.trail.count == 1 && engine.disks.contains { $0.path == engine.trail[0] }
        return VStack(spacing: 0) {
            Divider().overlay(Color(token: theme.hairline))
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(name).font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary")).lineLimit(1).truncationMode(.middle)
                    Text(target == nil ? "Everything inside it" : target!.folder ? "This folder" : "This file")
                        .font(.system(size: 11)).foregroundStyle(theme.color("textMuted"))
                }
                Spacer(minLength: 12)
                if let path = target?.path ?? engine.trail.last, engine.canPutBack.contains(path) {
                    Button { engine.act("put_back") } label: { Label("Put back", systemImage: "arrow.uturn.backward") }.buttonStyle(QuietButton())
                }
                if !whole {
                    Button { engine.act("compress") } label: { Label("Compress", systemImage: "doc.zipper") }.buttonStyle(QuietButton())
                }
                Button { if let path = target?.path ?? engine.trail.last { engine.send(path) } } label: { Label("Upload", systemImage: "arrow.up") }
                    .buttonStyle(QuietButton())
                Button { engine.act("sort") } label: { Label("Sort", systemImage: "sparkles") }
                    .buttonStyle(MainButton()).disabled(target?.folder == false)
            }
            .padding(.horizontal, 16).frame(height: 58)
        }
        .background(theme.chrome.opacity(0.7)).clipShape(RoundedRectangle(cornerRadius: 13))
        .disabled(!engine.busy.text.isEmpty)
    }
}

struct ResultCard: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            let good = engine.result[0].hasPrefix("Done")
            Image(systemName: good ? "checkmark.circle.fill" : "exclamationmark.circle.fill").foregroundStyle(theme.color(good ? "verified" : "attention"))
            VStack(alignment: .leading, spacing: 3) {
                Text(engine.result[0]).font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary"))
                ForEach(Array(engine.result.dropFirst().prefix(6).enumerated()), id: \.offset) { _, line in
                    Text(line).font(.system(size: 12)).foregroundStyle(theme.color("textSecondary"))
                }
                if engine.result.count > 7 { Text("and \(engine.result.count - 7) more").font(.system(size: 12)).foregroundStyle(theme.color("textMuted")) }
            }
            Spacer()
            IconButton(name: "Close", symbol: "xmark") { engine.result = [] }
        }
        .padding(12).background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 10)).padding([.horizontal, .top], 10)
    }
}

/// A folder tree from indented lines, two spaces a level. A line that ends with "/" is a folder.
struct Tree: View {
    @Environment(\.theme) private var theme
    let title, role: String
    let lines: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack { Badge(text: title, role: role); Spacer() }.padding(12)
            Divider().overlay(Color(token: theme.hairline))
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 5) {
                    ForEach(Array(lines.enumerated()), id: \.offset) { _, line in
                        let text = line.trimmingCharacters(in: .whitespaces)
                        let folder = text.hasSuffix("/")
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            if folder {
                                Image(systemName: "folder.fill").font(.system(size: 11)).foregroundStyle(theme.color(role == "ai" ? "ai" : "textMuted"))
                            }
                            Text(folder ? String(text.dropLast()) : text)
                                .font(.system(size: folder ? 13 : 12, weight: folder ? .semibold : .regular))
                                .foregroundStyle(theme.color(folder ? "textPrimary" : "textSecondary")).textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(.leading, Double(line.prefix { $0 == " " }.count) * 8)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading).padding(14)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity).card()
    }
}

struct PreviewView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let preview: Preview

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.closePreview() }
                VStack(alignment: .leading, spacing: 2) {
                    Text(preview.done > 0 ? "\(preview.name) is sorted" : preview.moves > 0 ? "A clearer layout for \(preview.name)" : "\(preview.name) is fine as it is")
                        .font(.system(size: 18, weight: .bold)).foregroundStyle(theme.color("textPrimary")).lineLimit(1)
                    Text(preview.done > 0 ? "\(preview.done) items moved" : "\(preview.files) files \u{00B7} \(preview.cost)")
                        .font(.system(size: 12)).foregroundStyle(theme.color("textMuted"))
                }
                Spacer()
            }
            HStack(spacing: 14) {
                Tree(title: preview.done > 0 ? "BEFORE" : "NOW", role: "primary", lines: preview.before)
                Tree(title: "AFTER", role: "ai", lines: preview.after)
            }
            if !preview.notes.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(preview.notes, id: \.self) { Text($0).font(.system(size: 12)).foregroundStyle(theme.color("textSecondary")) }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(12)
                }.frame(maxHeight: min(110, Double(preview.notes.count) * 19 + 26)).card(radius: 10)
            }
            HStack(spacing: 10) {
                VStack(alignment: .leading, spacing: 3) {
                    if preview.done > 0 {
                        Label("Done. You can put everything back.", systemImage: "checkmark.circle.fill").foregroundStyle(theme.color("verified"))
                    } else if preview.moves > 0 {
                        if preview.edits {
                            Text("There are edit projects here. If footage they use moves, they may ask you to find it again.").foregroundStyle(theme.color("attention"))
                        } else if preview.shortcuts {
                            Text("Old folder links will keep working.").foregroundStyle(theme.color("verified"))
                        }
                        Text("Nothing has moved yet. Sort it this way? \(preview.moves) item\(preview.moves == 1 ? "" : "s") will move. You can put them back.")
                            .fontWeight(.semibold).foregroundStyle(theme.color("textPrimary"))
                    }
                }.font(.system(size: 13)).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 12)
                if preview.done > 0 || preview.moves == 0 {
                    if preview.done > 0 {
                        Button { engine.say("put_back", ["path": preview.path, "trail": engine.trail]) } label: { Label("Put back", systemImage: "arrow.uturn.backward") }
                            .buttonStyle(QuietButton())
                    }
                    Button { let path = preview.path; engine.closePreview(); engine.send(path) } label: { Label("Upload", systemImage: "arrow.up") }.buttonStyle(MainButton())
                } else {
                    YesNo(yes: { engine.say("accept", ["id": preview.id]) }, no: engine.closePreview, id: preview.id)
                }
            }
            .disabled(!engine.busy.text.isEmpty)
            .padding(.horizontal, 16).padding(.vertical, 12).card()
        }
    }
}

struct PlanView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let plan: Plan

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.closePreview() }
                Text("Names for \(plan.name)").font(.system(size: 18, weight: .bold)).foregroundStyle(theme.color("textPrimary"))
                Spacer()
            }
            VStack(spacing: 0) {
                if !engine.result.isEmpty { ResultCard() }
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(Array(plan.rows.enumerated()), id: \.offset) { _, row in
                            VStack(alignment: .leading, spacing: 3) {
                                Text(row.old).foregroundStyle(theme.color("textSecondary"))
                                if row.kind == "skip" {
                                    Text("Left as it is").foregroundStyle(theme.color("textMuted"))
                                } else {
                                    Label(row.new, systemImage: row.kind == "move" ? "arrow.turn.down.right" : "arrow.right").foregroundStyle(theme.color("textPrimary")).fontWeight(.semibold)
                                }
                                ForEach(row.spelling, id: \.self) { Text("Spelling: \($0)").foregroundStyle(theme.color("attention")) }
                            }.font(.system(size: 13)).textSelection(.enabled)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(16)
                }
            }.frame(maxHeight: .infinity).card()
            HStack(spacing: 10) {
                Text(plan.ready > 0 ? "Nothing has changed yet. \(plan.title) No files are deleted." : plan.title)
                    .font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary"))
                Spacer(minLength: 12)
                if plan.ready > 0 {
                    YesNo(yes: { engine.say("accept", ["id": plan.id]) }, no: engine.closePreview, id: plan.id)
                } else if plan.zips > 0 {
                    Button("Compress into zip files") { engine.say("zip_events", ["id": plan.id]) }.buttonStyle(MainButton())
                }
            }
            .disabled(!engine.busy.text.isEmpty)
            .padding(.horizontal, 16).padding(.vertical, 12).card()
        }
    }
}
