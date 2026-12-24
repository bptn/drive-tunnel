import SwiftUI

struct UploadsView: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme

    private var place: [Place] { engine.state.destination }
    private var mine: [UploadItem] { engine.state.uploads.filter(\.computer.isEmpty) }

    var body: some View {
        DropArea(
            hint: place.isEmpty ? "Choose an upload folder first" : "Drop to upload to \(place.last!.name)",
            receive: { engine.upload($0.filter(\.isFileURL).map(\.path), to: place) }
        ) {
            VStack(spacing: 0) {
                // Slim dashed drop strip (58 pt tall, 8 pt radius, 1 px dashed primary @ 55%, dash 5/4).
                addFiles
                    .padding(.horizontal, 20)
                    .padding(.top, 14)
                    .padding(.bottom, 12)

                // Queue summary header
                bar
                    .padding(.horizontal, 20)
                    .frame(height: 40)

                Hairline()

                if !engine.state.holding.isEmpty || !engine.state.trouble.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach([engine.state.holding, engine.state.trouble].filter { !$0.isEmpty }, id: \.self) { line in
                            Text(line)
                                .font(.system(size: 12))
                                .foregroundStyle(theme.color("attention"))
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 8)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color(token: theme.attentionBg))
                    Hairline()
                }

                if engine.state.uploads.isEmpty {
                    Empty(symbol: "tray.and.arrow.up", title: "No uploads yet", about: "You'll confirm before anything uploads.")
                } else {
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(engine.state.uploads) { item in
                                UploadRow(item: item, selected: engine.pickedUpload == item.id) {
                                    engine.pickedUpload = $0
                                }
                                Hairline()
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private var addFiles: some View {
        HStack(spacing: 14) {
            ZStack {
                RoundedRectangle(cornerRadius: 7)
                    .fill(Color(token: theme.primaryBg))
                    .frame(width: 32, height: 32)
                Image(systemName: "arrow.up")
                    .font(.system(size: 14, weight: .semibold))
                    .foregroundStyle(theme.color("primary"))
            }

            VStack(alignment: .leading, spacing: 2) {
                Text("Drag files or folders here")
                    .font(.system(size: 13.5, weight: .bold))
                    .foregroundStyle(theme.color("textPrimary"))
                HStack(spacing: 5) {
                    Text("They go to")
                        .foregroundStyle(theme.color("textSecondary"))
                    Text(place.map(\.name).joined(separator: " / "))
                        .fontWeight(.semibold)
                        .foregroundStyle(theme.color(place.first?.id == "root" ? "personal" : "primary"))
                        .lineLimit(1)
                        .truncationMode(.head)
                }
                .font(.system(size: 12))
            }

            Spacer()

            Button("Change folder") { engine.openDrive(place); engine.tab = .drive }
                .buttonStyle(QuietButton())
            Button("Choose files\u{2026}") { engine.chooseFiles(to: place) }
                .buttonStyle(MainButton())
                .disabled(!engine.busy.text.isEmpty)
        }
        .padding(.horizontal, 16)
        .frame(height: 58)
        .background(Color(token: theme.surface).opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
        .overlay(
            RoundedRectangle(cornerRadius: 8)
                .strokeBorder(theme.color("primary").opacity(0.55), style: StrokeStyle(lineWidth: 1, dash: [5, 4]))
        )
    }

    private var bar: some View {
        HStack(spacing: 8) {
            SectionTitle("QUEUE")
            if !engine.state.uploads.isEmpty {
                Text(engine.state.summary)
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(theme.color("textPrimary"))
                    .padding(.leading, 4)
            }
            Spacer()
            if mine.contains(where: { ["waiting", "uploading"].contains($0.status) }) {
                Button { engine.say("pause_all") } label: { Label("Pause all", systemImage: "pause") }
            }
            if mine.contains(where: { $0.status == "paused" }) {
                Button { engine.say("resume_all") } label: { Label("Resume all", systemImage: "play") }
            }
            if engine.state.uploads.contains(where: { $0.status == "done" }) {
                Button("Clear finished") { engine.say("clear_done") }
                    .help("Your files are never deleted.")
            }
        }
        .buttonStyle(QuietButton(small: true))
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

    private var statusDisc: some View {
        ZStack {
            if item.ask {
                Circle().fill(theme.color("attention")).frame(width: 18, height: 18)
                Image(systemName: "exclamationmark").font(.system(size: 10, weight: .bold)).foregroundStyle(Color(token: theme.bg))
            } else if item.status == "uploading" {
                Circle().fill(theme.color("primary")).frame(width: 18, height: 18)
                Image(systemName: "arrow.up").font(.system(size: 9.5, weight: .bold)).foregroundStyle(theme.onPrimary)
            } else if item.status == "done" {
                Circle().fill(theme.color("verified")).frame(width: 18, height: 18)
                Image(systemName: "checkmark").font(.system(size: 9.5, weight: .bold)).foregroundStyle(Color(token: theme.bg))
            } else if item.status == "failed" {
                Circle().fill(theme.color("error")).frame(width: 18, height: 18)
                Image(systemName: "xmark").font(.system(size: 9.5, weight: .bold)).foregroundStyle(theme.onError)
            } else if item.status == "paused" {
                Circle().strokeBorder(theme.color("attention"), lineWidth: 1.5).frame(width: 18, height: 18)
                Image(systemName: "pause").font(.system(size: 8.5, weight: .bold)).foregroundStyle(theme.color("attention"))
            } else {
                Circle().strokeBorder(theme.color("textSecondary"), lineWidth: 1.5).frame(width: 18, height: 18)
            }
        }
        .frame(width: 22)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 12) {
                statusDisc

                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Text(item.name)
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(theme.color("textPrimary"))
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Text(item.size)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(theme.color("textSecondary"))
                            .fixedSize()
                    }
                    Text(about)
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundStyle(theme.color(item.ask ? "attention" : item.status == "uploading" ? "primary" : item.status == "failed" ? "error" : item.status == "done" ? "verified" : "textSecondary"))
                        .lineLimit(item.ask || item.status == "failed" ? 3 : 1)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                }

                Spacer(minLength: 10)

                if item.status == "done" {
                    let verified = item.detail.localizedCaseInsensitiveContains("matches") || item.detail.localizedCaseInsensitiveContains("verified")
                    Badge(text: verified ? "\u{2713} Byte-verified" : "Done", role: "verified")
                }

                if mine {
                    controls
                }
            }

            if let share = item.share {
                ProgressLine(share: share, height: 6)
                    .padding(.leading, 34)
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 12)
        .background(
            item.ask ? Color(token: theme.attentionBg)
            : selected ? theme.selectedRowFill
            : over ? Color(token: theme.surfaceHover).opacity(0.45)
            : .clear
        )
        .contentShape(Rectangle())
        .onHover { over = $0 }
        .onTapGesture { pick(item.id) }
        .contextMenu {
            if mine {
                Button("Move up") { engine.say("move", ["id": item.id, "by": -1]) }
                Button("Move down") { engine.say("move", ["id": item.id, "by": 1]) }
                if item.status == "failed" {
                    Button("Copy error") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(item.detail, forType: .string)
                    }
                }
                Divider()
                Button("Remove from list") { engine.say("remove", ["id": item.id]) }
            }
        }
    }

    private var about: String {
        let state = ["uploading": "Starting", "waiting": "Waiting", "paused": "Paused", "done": "Done", "failed": "Failed"][item.status] ?? item.status
        let detail: String
        if item.detail.isEmpty {
            detail = state
        } else if item.status == "uploading" || item.ask || item.detail == state {
            detail = item.detail
        } else {
            let clean = item.detail.prefix(1).uppercased() + item.detail.dropFirst()
            detail = "\(state): \(clean)"
        }
        return mine ? detail : "\(detail) on \(item.computer)"
    }

    @ViewBuilder private var controls: some View {
        HStack(spacing: 8) {
            if item.ask {
                Button("Choose\u{2026}") { engine.say("fix", ["id": item.id]) }
                    .buttonStyle(QuietButton(small: true, tinted: true))
            } else if item.status == "failed" {
                Button { engine.say("fix", ["id": item.id]) } label: {
                    Label("Retry", systemImage: "arrow.clockwise")
                }
                .buttonStyle(QuietButton(small: true))
            } else if ["waiting", "uploading", "paused"].contains(item.status) {
                IconButton(
                    name: item.status == "paused" ? "Resume" : "Pause",
                    symbol: item.status == "paused" ? "play" : "pause",
                    size: 24
                ) { engine.say("toggle", ["id": item.id]) }
            }
            IconButton(name: "Remove from list. Your file is not deleted.", symbol: "xmark", size: 24) {
                engine.say("remove", ["id": item.id])
            }
        }
    }
}
