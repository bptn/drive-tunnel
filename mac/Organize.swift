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
            GeometryReader { geo in
                HStack(spacing: 0) {
                    sidebar
                        .frame(width: 210)
                    Hairline(vertical: true)
                    DropArea(hint: "Drop a folder to open it here", receive: engine.receive) {
                        VStack(spacing: 0) {
                            if engine.trail.isEmpty { start } else { list }
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                    }
                    if geo.size.width >= 1100, !engine.trail.isEmpty {
                        Hairline(vertical: true)
                        inspector
                            .frame(width: 250)
                    }
                }
            }
        }
    }

    private var shown: [FileRow] {
        engine.rows.filter { engine.filter.isEmpty || $0.name.localizedCaseInsensitiveContains(engine.filter) }
    }

    // MARK: - Flush Left Sidebar (210 pt wide)

    private var sidebar: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 2) {
                    places("DISKS", engine.disks.filter(\.disk), "externaldrive", "personal")
                    places("THIS MAC", engine.disks.filter { !$0.disk }, "folder", "primary")
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 12)
            }
            Spacer(minLength: 0)
            Hairline()
            Button { engine.chooseFolder() } label: {
                HStack(spacing: 8) {
                    Image(systemName: "folder.badge.plus")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(theme.color("textSecondary"))
                        .frame(width: 18)
                    Text("Choose a folder\u{2026}")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(theme.color("textSecondary"))
                    Spacer()
                    Text("\u{2318}O")
                        .font(.system(size: 11, weight: .medium, design: .monospaced))
                        .foregroundStyle(theme.color("textSecondary"))
                }
                .padding(.horizontal, 16)
                .frame(height: 45)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
        .frame(maxHeight: .infinity)
        .background(theme.sidebarFill)
    }

    @ViewBuilder
    private func places(_ title: String, _ places: [FileRow], _ picture: String, _ role: String) -> some View {
        if title == "DISKS" || !places.isEmpty {
            SectionTitle(title)
                .padding(.leading, 8)
                .padding(.top, title == "DISKS" ? 2 : 14)
                .padding(.bottom, 6)
        }
        if places.isEmpty, title == "DISKS" {
            Text("Plug in a disk to see it here.")
                .font(.system(size: 12))
                .foregroundStyle(theme.color("textSecondary"))
                .padding(.horizontal, 8)
                .padding(.bottom, 4)
        }
        ForEach(places) { place in
            let open = { engine.openFolder([place.path]) }
            Row(
                selected: engine.trail.first == place.path,
                height: 30,
                horizontalPadding: 10,
                spacing: 8,
                solidBarRole: place.disk ? "personal" : nil,
                pick: open,
                open: {}
            ) {
                Image(systemName: picture)
                    .font(.system(size: 13.5, weight: .medium))
                    .foregroundStyle(theme.color(role))
                    .frame(width: 18)
                Text(place.name)
                    .font(.system(size: 13, weight: engine.trail.first == place.path ? .semibold : .medium))
                    .foregroundStyle(theme.color("textPrimary"))
                    .lineLimit(1)
            }
        }
    }

    // MARK: - Start State (fills workspace with useful choices)

    private var start: some View {
        VStack(alignment: .leading, spacing: 18) {
            VStack(alignment: .leading, spacing: 6) {
                Text("Which folder do you want to sort?")
                    .font(.system(size: 20, weight: .bold))
                    .foregroundStyle(theme.color("textPrimary"))
                Text("Open a disk or folder on the left, pick one below, or drag a folder into this window. Nothing moves until you say yes.")
                    .font(.system(size: 13))
                    .foregroundStyle(theme.color("textSecondary"))
            }

            if !engine.disks.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    ListHeader()
                    VStack(spacing: 1) {
                        ForEach(engine.disks) { place in
                            Row(selected: false, pick: { engine.openFolder([place.path]) }, open: { engine.openFolder([place.path]) }) {
                                Image(systemName: place.disk ? "externaldrive" : "folder")
                                    .font(.system(size: 14, weight: .medium))
                                    .foregroundStyle(theme.color(place.disk ? "personal" : "primary"))
                                    .frame(width: 20)
                                Text(place.name)
                                    .font(.system(size: 13, weight: .medium))
                                    .foregroundStyle(theme.color("textPrimary"))
                                    .lineLimit(1)
                                Spacer()
                                Badge(text: place.disk ? "Disk" : "This Mac", role: place.disk ? "personal" : "primary")
                            }
                        }
                    }
                    .padding(.vertical, 6)
                }
            }

            Spacer()

            HStack(spacing: 10) {
                Button { engine.chooseFolder() } label: {
                    Label("Choose a folder\u{2026}", systemImage: "folder.badge.plus")
                }
                .buttonStyle(MainButton())
                Text("Drag a naming rules file here anytime to customize.")
                    .font(.system(size: 12))
                    .foregroundStyle(theme.color("textSecondary"))
            }
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    // MARK: - Main Workspace List

    private var list: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                IconButton(name: "Back", symbol: "chevron.left") {
                    engine.openFolder(Array(engine.trail.dropLast()))
                }
                .keyboardShortcut("[", modifiers: .command)
                Crumbs(parts: engine.trail.map { ($0 as NSString).lastPathComponent }) {
                    engine.openFolder(Array(engine.trail.prefix($0 + 1)))
                }
                Spacer()
                Filter(text: $engine.filter)
            }
            .padding(.horizontal, 16)
            .frame(height: 52)

            ListHeader()

            if !engine.result.isEmpty { ResultCard() }

            if !engine.rowsError.isEmpty {
                Empty(symbol: "lock", title: engine.rowsError)
            } else if engine.rows.isEmpty {
                if engine.loadingRows {
                    ProgressView().controlSize(.small).frame(maxHeight: .infinity)
                } else {
                    Empty(symbol: "folder", title: "This folder is empty.")
                }
            } else if shown.isEmpty {
                Empty(symbol: "magnifyingglass", title: "No matches")
            } else {
                ScrollView {
                    LazyVStack(spacing: 1) {
                        ForEach(shown) { row in
                            let isSelected = engine.picked == row.path
                            Row(
                                selected: isSelected,
                                height: 34,
                                horizontalPadding: 12,
                                spacing: 10,
                                pick: { engine.picked = row.path },
                                open: { if row.folder { engine.openFolder(engine.trail + [row.path]) } }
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
                                if engine.canPutBack.contains(row.path) {
                                    Badge(text: "Sorted", role: "ai")
                                }
                                Spacer(minLength: 12)
                                Text(row.size)
                                    .font(.system(size: 12, weight: .regular, design: .monospaced))
                                    .foregroundStyle(theme.color("textSecondary"))
                                    .fixedSize()
                            }
                        }
                    }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 6)
                }
                .contentShape(Rectangle())
                .onTapGesture { engine.picked = nil }
            }
        }
    }

    // MARK: - Flush Right Inspector (250 pt wide, collapses below 1100 pt)

    private var inspector: some View {
        let target = engine.target
        let currentPath = target?.path ?? engine.trail.last ?? ""
        let name = target?.name ?? (engine.trail.last.map { ($0 as NSString).lastPathComponent } ?? "")
        let isSorted = !currentPath.isEmpty && engine.canPutBack.contains(currentPath)
        let isFolder = target?.folder ?? true
        let whole = target == nil && engine.trail.count == 1 && engine.disks.contains { $0.path == engine.trail[0] }
        let crumbPath = engine.trail.map { ($0 as NSString).lastPathComponent }.joined(separator: " \u{203A} ")
        let displayPath = target != nil ? "\(crumbPath) \u{203A} \(name)" : crumbPath

        return VStack(alignment: .leading, spacing: 18) {
            SectionTitle(isFolder ? "SELECTED FOLDER" : "SELECTED FILE")

            HStack(spacing: 10) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8)
                        .fill(Color(token: theme.primaryBg))
                        .frame(width: 34, height: 34)
                    Image(systemName: isFolder ? "folder" : symbol(for: name, folder: false))
                        .font(.system(size: 15, weight: .medium))
                        .foregroundStyle(theme.color("primary"))
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(name)
                        .font(.system(size: 14.5, weight: .bold))
                        .foregroundStyle(theme.color("textPrimary"))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text(displayPath)
                        .font(.system(size: 11.5))
                        .foregroundStyle(theme.color("textSecondary"))
                        .lineLimit(1)
                        .truncationMode(.head)
                }
            }

            VStack(spacing: 8) {
                if let size = target?.size, !size.isEmpty {
                    inspectorRow("Size", size, "textPrimary")
                }
                inspectorRow("Kind", target == nil ? "Open folder" : (isFolder ? "Folder" : "File"), "textPrimary")
                inspectorRow("Sorted", isSorted ? "Yes \u{00B7} can be put back" : "Not yet", isSorted ? "ai" : "textSecondary")
            }

            Hairline()

            VStack(alignment: .leading, spacing: 6) {
                SectionTitle("WHAT YOU CAN DO")
                    .padding(.bottom, 4)

                inspectorAction("Sort with Drive Tunnel AI", "sparkles", "S", role: "ai", disabled: !isFolder || !engine.busy.text.isEmpty) {
                    engine.act("sort")
                }
                inspectorAction("Upload to Google Drive", "arrow.up", "U", disabled: currentPath.isEmpty || !engine.busy.text.isEmpty) {
                    if !currentPath.isEmpty { engine.send(currentPath) }
                }
                if !whole {
                    inspectorAction("Compress \u{00B7} byte-checked", "doc.zipper", "C", disabled: !engine.busy.text.isEmpty) {
                        engine.act("compress")
                    }
                }
                inspectorAction("Put back last sort", "arrow.uturn.backward", "\u{2318}Z", disabled: !isSorted || !engine.busy.text.isEmpty) {
                    engine.act("put_back")
                }
                inspectorAction("Show in Finder", "macwindow", "O", disabled: currentPath.isEmpty) {
                    if !currentPath.isEmpty {
                        NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: currentPath)])
                    }
                }
            }

            Text("Nothing moves until you say yes.")
                .font(.system(size: 11.5))
                .foregroundStyle(theme.color("textSecondary"))

            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 18)
        .frame(maxHeight: .infinity, alignment: .topLeading)
        .background(theme.sidebarFill)
    }

    private func inspectorRow(_ key: String, _ value: String, _ valueRole: String) -> some View {
        HStack {
            Text(key)
                .font(.system(size: 12))
                .foregroundStyle(theme.color("textSecondary"))
            Spacer(minLength: 8)
            Text(value)
                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                .foregroundStyle(theme.color(valueRole))
                .lineLimit(1)
        }
    }

    private func inspectorAction(
        _ title: String,
        _ symbol: String,
        _ key: String,
        role: String = "primary",
        disabled: Bool = false,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: symbol)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(theme.color(disabled ? "textSecondary" : role))
                    .frame(width: 16)
                Text(title)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(theme.color(disabled ? "textSecondary" : "textPrimary"))
                    .lineLimit(1)
                    .minimumScaleFactor(0.9)
                Spacer(minLength: 6)
                KeyCap(key: key, height: 19)
            }
            .frame(height: 28)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.5 : 1)
    }
}

struct ResultCard: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            let good = engine.result[0].hasPrefix("Done")
            Image(systemName: good ? "checkmark.circle" : "exclamationmark.circle")
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(theme.color(good ? "verified" : "attention"))
            VStack(alignment: .leading, spacing: 3) {
                Text(engine.result[0])
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(theme.color("textPrimary"))
                ForEach(Array(engine.result.dropFirst().prefix(6).enumerated()), id: \.offset) { _, line in
                    Text(line)
                        .font(.system(size: 12))
                        .foregroundStyle(theme.color("textSecondary"))
                }
                if engine.result.count > 7 {
                    Text("and \(engine.result.count - 7) more")
                        .font(.system(size: 12))
                        .foregroundStyle(theme.color("textSecondary"))
                }
            }
            Spacer()
            IconButton(name: "Close", symbol: "xmark", size: 22) { engine.result = [] }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .background(Color(token: theme.chipBg))
        .overlay(alignment: .bottom) { Hairline() }
    }
}

// MARK: - AI Sort Preview (one linked NOW -> AFTER table)

struct PreviewView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let preview: Preview

    private struct DiffRow: Identifiable {
        let id: Int
        let now: String
        let after: String
        let kind: String // "Moved", "Renamed", "Unchanged"
    }

    private var diffRows: [DiffRow] {
        let count = max(preview.before.count, preview.after.count)
        return (0..<count).map { i in
            let b = i < preview.before.count ? preview.before[i].trimmingCharacters(in: .whitespaces) : ""
            let a = i < preview.after.count ? preview.after[i].trimmingCharacters(in: .whitespaces) : ""
            let kind: String
            if b.isEmpty && !a.isEmpty { kind = "Moved" }
            else if a.isEmpty || b == a { kind = "Unchanged" }
            else if b.hasSuffix("/") && a.hasSuffix("/") { kind = "Renamed" }
            else { kind = "Moved" }
            return DiffRow(id: i, now: b.isEmpty ? "\u{2014}" : b, after: a.isEmpty ? "\u{2014}" : a, kind: kind)
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            // Header row
            HStack(spacing: 10) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.closePreview() }
                Badge(text: "Drive Tunnel AI", role: "ai")
                Text(
                    preview.done > 0 ? "\(preview.name) is sorted"
                    : preview.moves > 0 ? "A clearer layout for \(preview.name)"
                    : "\(preview.name) is fine as it is"
                )
                .font(.system(size: 16, weight: .bold))
                .foregroundStyle(theme.color("textPrimary"))
                .lineLimit(1)
                Spacer(minLength: 16)
                Text(preview.done > 0 ? "\(preview.done) items moved" : "\(preview.files) files \u{00B7} \(preview.cost)")
                    .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
                    .fixedSize()
            }
            .padding(.horizontal, 18)
            .frame(height: 50)

            Hairline()

            // Linked column header
            GeometryReader { geo in
                let afterX = geo.size.width * 0.47
                HStack(spacing: 0) {
                    SectionTitle(preview.done > 0 ? "BEFORE" : "NOW")
                        .frame(width: afterX - 24, alignment: .leading)
                    SectionTitle("AFTER")
                        .foregroundStyle(theme.color("ai"))
                    Spacer()
                    SectionTitle("CHANGE")
                }
                .padding(.horizontal, 24)
                .frame(height: 28)
            }
            .frame(height: 28)

            Hairline()

            // Single linked hairline table
            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(diffRows) { row in
                        GeometryReader { geo in
                            let role = row.kind == "Renamed" ? "ai" : row.kind == "Unchanged" ? "attention" : "primary"
                            let leftWidth = max(120, geo.size.width * 0.47 - 70)
                            HStack(spacing: 0) {
                                HStack(spacing: 8) {
                                    Image(systemName: row.kind == "Unchanged" ? "lock" : (row.now.hasSuffix("/") ? "folder" : "doc"))
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(theme.color(row.kind == "Unchanged" ? "attention" : "textSecondary"))
                                        .frame(width: 16)
                                    Text(row.now)
                                        .font(.system(size: 12.5, weight: .medium, design: .monospaced))
                                        .foregroundStyle(theme.color("textPrimary"))
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                }
                                .frame(width: leftWidth, alignment: .leading)

                                Image(systemName: "arrow.right")
                                    .font(.system(size: 11, weight: .medium))
                                    .foregroundStyle(theme.color(row.kind == "Unchanged" ? "textSecondary" : "ai"))
                                    .frame(width: 46)

                                HStack(spacing: 8) {
                                    Image(systemName: row.kind == "Unchanged" ? "lock" : (row.after.hasSuffix("/") ? "folder" : "doc"))
                                        .font(.system(size: 13, weight: .medium))
                                        .foregroundStyle(theme.color(row.kind == "Unchanged" ? "attention" : "ai"))
                                        .frame(width: 16)
                                    Text(row.after)
                                        .font(.system(size: 12.5, weight: .semibold, design: .monospaced))
                                        .foregroundStyle(theme.color(row.kind == "Unchanged" ? "textSecondary" : "textPrimary"))
                                        .lineLimit(1)
                                        .truncationMode(.middle)
                                }

                                Spacer(minLength: 12)

                                Badge(text: row.kind, role: role)
                            }
                            .padding(.horizontal, 24)
                            .frame(height: 40)
                        }
                        .frame(height: 40)
                        Hairline()
                    }
                }
            }

            if !preview.notes.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    Text(preview.notes.joined(separator: "  \u{00B7}  "))
                        .font(.system(size: 11.5))
                        .foregroundStyle(theme.color("textSecondary"))
                        .padding(.horizontal, 24)
                        .padding(.vertical, 9)
                }
                .background(Color(token: theme.surface).opacity(0.45))
                Hairline()
            }

            // Flush 66 pt confirm band
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 3) {
                    if preview.done > 0 {
                        Label("Done. You can put everything back.", systemImage: "checkmark.circle")
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(theme.color("verified"))
                    } else if preview.moves > 0 {
                        if preview.edits {
                            Text("There are edit projects here. If footage they use moves, they may ask you to find it again.")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(theme.color("attention"))
                        } else if preview.shortcuts {
                            Text("Old folder links will keep working.")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(theme.color("verified"))
                        }
                        Text("Nothing has moved yet. Sort it this way? \(preview.moves) item\(preview.moves == 1 ? "" : "s") will move. You can put them back.")
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.color("textPrimary"))
                    }
                }
                Spacer(minLength: 12)
                if preview.done > 0 || preview.moves == 0 {
                    if preview.done > 0 {
                        Button { engine.say("put_back", ["path": preview.path, "trail": engine.trail]) } label: {
                            Label("Put back", systemImage: "arrow.uturn.backward")
                        }
                        .buttonStyle(QuietButton())
                    }
                    Button {
                        let path = preview.path
                        engine.closePreview()
                        engine.send(path)
                    } label: {
                        Label("Upload", systemImage: "arrow.up")
                    }
                    .buttonStyle(MainButton())
                } else {
                    YesNo(yes: { engine.say("accept", ["id": preview.id]) }, no: engine.closePreview, id: preview.id)
                }
            }
            .disabled(!engine.busy.text.isEmpty)
            .padding(.horizontal, 24)
            .frame(height: 66)
            .background(theme.bandFill)
        }
    }
}

// MARK: - Rename Plan (same linked NOW -> AFTER hairline table)

struct PlanView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    let plan: Plan

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                IconButton(name: "Back", symbol: "chevron.left") { engine.closePreview() }
                Text("Names for \(plan.name)")
                    .font(.system(size: 16, weight: .bold))
                    .foregroundStyle(theme.color("textPrimary"))
                Spacer()
            }
            .padding(.horizontal, 18)
            .frame(height: 50)

            Hairline()

            if !engine.result.isEmpty { ResultCard() }

            HStack {
                SectionTitle("NOW")
                Spacer()
                SectionTitle("AFTER")
                Spacer()
                SectionTitle("CHANGE")
            }
            .padding(.horizontal, 24)
            .frame(height: 28)

            Hairline()

            ScrollView {
                LazyVStack(spacing: 0) {
                    ForEach(Array(plan.rows.enumerated()), id: \.offset) { _, row in
                        let badgeText = row.kind == "skip" ? "Unchanged" : row.kind == "move" ? "Moved" : "Renamed"
                        let role = row.kind == "skip" ? "attention" : row.kind == "move" ? "primary" : "ai"
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 10) {
                                Text(row.old)
                                    .font(.system(size: 12.5, design: .monospaced))
                                    .foregroundStyle(theme.color("textSecondary"))
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Image(systemName: "arrow.right")
                                    .font(.system(size: 11))
                                    .foregroundStyle(theme.color(role))
                                Text(row.kind == "skip" ? "Left as it is" : row.new)
                                    .font(.system(size: 12.5, weight: .semibold, design: .monospaced))
                                    .foregroundStyle(theme.color(row.kind == "skip" ? "textSecondary" : "textPrimary"))
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                Spacer()
                                Badge(text: badgeText, role: role)
                            }
                            ForEach(row.spelling, id: \.self) { tip in
                                Text("Spelling: \(tip)")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(theme.color("attention"))
                            }
                        }
                        .padding(.horizontal, 24)
                        .padding(.vertical, 10)
                        .textSelection(.enabled)
                        Hairline()
                    }
                }
            }

            HStack(spacing: 14) {
                Text(plan.ready > 0 ? "Nothing has changed yet. \(plan.title) No files are deleted." : plan.title)
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(theme.color("textPrimary"))
                Spacer(minLength: 12)
                if plan.ready > 0 {
                    YesNo(yes: { engine.say("accept", ["id": plan.id]) }, no: engine.closePreview, id: plan.id)
                } else if plan.zips > 0 {
                    Button("Compress into zip files") { engine.say("zip_events", ["id": plan.id]) }
                        .buttonStyle(MainButton())
                }
            }
            .disabled(!engine.busy.text.isEmpty)
            .padding(.horizontal, 24)
            .frame(height: 66)
            .background(theme.bandFill)
        }
    }
}
