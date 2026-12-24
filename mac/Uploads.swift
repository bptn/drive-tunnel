import SwiftUI

struct UploadsView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var picked: String?

    private var place: [Place] { engine.state.destination }
    private var mine: [UploadItem] { engine.state.uploads.filter(\.computer.isEmpty) }

    var body: some View {
        DropArea(hint: place.isEmpty ? "Choose an upload folder first" : "Drop to upload to \(place.last!.name)",
                 receive: { engine.upload($0.filter(\.isFileURL).map(\.path), to: place) }) {
            VStack(spacing: 14) {
                addFiles
                VStack(spacing: 0) {
                    bar
                    Divider().overlay(Color(token: theme.hairline))
                    if engine.state.uploads.isEmpty {
                        Empty(symbol: "tray.and.arrow.up", title: "No uploads yet", about: "You'll confirm before anything uploads.")
                    } else {
                        ScrollView {
                            LazyVStack(spacing: 4) { ForEach(engine.state.uploads) { UploadRow(item: $0, selected: picked == $0.id, pick: { picked = $0 }) } }.padding(8)
                        }
                    }
                    foot
                }.frame(maxHeight: .infinity).card()
            }
        }
    }

    private var addFiles: some View {
        HStack(spacing: 14) {
            Image(systemName: "arrow.up.to.line").font(.system(size: 22, weight: .semibold)).foregroundStyle(theme.accent)
            VStack(alignment: .leading, spacing: 3) {
                Text("Drag files or folders here").font(.system(size: 15, weight: .bold)).foregroundStyle(theme.color("textPrimary"))
                HStack(spacing: 5) {
                    Text("They go to").foregroundStyle(theme.color("textSecondary"))
                    Text(place.map(\.name).joined(separator: " / ")).fontWeight(.semibold)
                        .foregroundStyle(theme.color(place.first?.id == "root" ? "personal" : "primary")).lineLimit(1).truncationMode(.head)
                }.font(.system(size: 12))
            }
            Spacer()
            Button("Change folder") { engine.openDrive(place); engine.tab = .drive }.buttonStyle(QuietButton())
            Button("Choose files\u{2026}") { engine.chooseFiles(to: place) }.buttonStyle(MainButton()).disabled(!engine.busy.text.isEmpty)
        }
        .padding(.horizontal, 20).frame(height: 78)
        .background(Color(token: theme.surface).opacity(0.6), in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(theme.accent.opacity(0.75), style: StrokeStyle(lineWidth: 1.5, dash: [7, 5])))
    }

    private var bar: some View {
        HStack(spacing: 8) {
            Text(engine.state.uploads.isEmpty ? "Uploads" : engine.state.summary).font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary"))
            Spacer()
            if mine.contains(where: { ["waiting", "uploading"].contains($0.status) }) {
                Button { engine.say("pause_all") } label: { Label("Pause all", systemImage: "pause.fill") }
            }
            if mine.contains(where: { $0.status == "paused" }) {
                Button { engine.say("resume_all") } label: { Label("Resume all", systemImage: "play.fill") }
            }
            if engine.state.uploads.contains(where: { $0.status == "done" }) {
                Button("Clear finished") { engine.say("clear_done") }.help("Your files are never deleted.")
            }
        }
        .buttonStyle(QuietButton(small: true)).padding(.horizontal, 16).frame(height: 46)
    }

    private var foot: some View {
        VStack(alignment: .leading, spacing: 8) {
            Divider().overlay(Color(token: theme.hairline))
            VStack(alignment: .leading, spacing: 7) {
                ForEach([engine.state.holding, engine.state.trouble].filter { !$0.isEmpty }, id: \.self) {
                    Text($0).font(.system(size: 12)).foregroundStyle(theme.color("attention"))
                }
                HStack(spacing: 12) {
                    let half = engine.state.used > engine.state.limit / 2
                    Text("Today: \(engine.state.used, specifier: "%.0f") of \(engine.state.limit, specifier: "%.0f") GB")
                        .font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color(half ? "attention" : "textMuted")).fixedSize()
                    ProgressLine(share: engine.state.used / max(1, engine.state.limit), height: 4)
                }
            }.padding(.horizontal, 16).padding(.bottom, 12)
        }
    }
}

struct UploadRow: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @State private var over = false
    let item: UploadItem
    let selected: Bool
    let pick: (String) -> Void

    private var mine: Bool { item.computer.isEmpty }
    private var picture: String {
        if item.ask { return "exclamationmark.circle.fill" }
        switch item.status {
        case "uploading": return "arrow.up.circle.fill"
        case "done": return "checkmark.circle.fill"
        case "failed": return "xmark.circle.fill"
        case "paused": return "pause.circle.fill"
        default: return "clock"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 12) {
                Image(systemName: picture).font(.system(size: 18)).foregroundStyle(theme.color(item.color)).frame(width: 22)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 7) {
                        Text(item.name).font(.system(size: 13, weight: .semibold)).foregroundStyle(theme.color("textPrimary")).lineLimit(1).truncationMode(.middle)
                        Text(item.size).font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color("textMuted")).fixedSize()
                    }
                    Text(about).font(.system(size: 12).monospacedDigit()).foregroundStyle(theme.color(item.color))
                        .lineLimit(item.ask || item.status == "failed" ? 4 : 1).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
                Spacer(minLength: 10)
                if mine { controls }
            }
            if let share = item.share { ProgressLine(share: share).padding(.leading, 34) }
        }
        .padding(.horizontal, 14).padding(.vertical, 11)
        .background(Color(token: item.ask ? theme.attentionBg : theme.surfaceHover).opacity(item.ask ? 1 : selected ? 1 : over ? 0.6 : 0), in: RoundedRectangle(cornerRadius: 10))
        .contentShape(Rectangle()).onHover { over = $0 }.onTapGesture { pick(item.id) }
        .contextMenu {
            if mine {
                Button("Move up") { engine.say("move", ["id": item.id, "by": -1]) }
                Button("Move down") { engine.say("move", ["id": item.id, "by": 1]) }
                if item.status == "failed" { Button("Copy error") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(item.detail, forType: .string) } }
                Divider()
                Button("Remove from list") { engine.say("remove", ["id": item.id]) }
            }
        }
    }

    private var about: String {
        let state = ["uploading": "Starting", "waiting": "Waiting", "paused": "Paused", "done": "Done", "failed": "Failed"][item.status] ?? item.status
        let detail = item.detail.isEmpty ? state : item.status == "uploading" || item.ask ? item.detail : "\(state): \(item.detail)"
        return mine ? detail : "\(detail) on \(item.computer)"
    }

    @ViewBuilder private var controls: some View {
        if item.ask {
            Button("Choose\u{2026}") { engine.say("fix", ["id": item.id]) }.buttonStyle(QuietButton(small: true))
        } else if item.status == "failed" {
            Button { engine.say("fix", ["id": item.id]) } label: { Label("Retry", systemImage: "arrow.clockwise") }.buttonStyle(QuietButton(small: true))
        } else if ["waiting", "uploading", "paused"].contains(item.status) {
            IconButton(name: item.status == "paused" ? "Resume" : "Pause", symbol: item.status == "paused" ? "play.fill" : "pause.fill") { engine.say("toggle", ["id": item.id]) }
        }
        IconButton(name: "Remove from list. Your file is not deleted.", symbol: "xmark") { engine.say("remove", ["id": item.id]) }
    }
}
