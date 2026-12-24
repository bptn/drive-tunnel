// Buttons, rows, cards and the other pieces every screen uses.

import AppKit
import SwiftUI

struct MainButton: ButtonStyle {
    @Environment(\.theme) private var theme
    @Environment(\.isEnabled) private var enabled
    @State private var over = false
    var danger = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(theme.onAccent)
            .padding(.horizontal, 16).frame(height: 32)
            .background(danger ? AnyShapeStyle(theme.color("error")) : AnyShapeStyle(theme.progress), in: RoundedRectangle(cornerRadius: 9))
            .shadow(color: (danger ? theme.color("error") : theme.color("primary")).opacity(over && enabled ? 0.45 : theme.neonOutline ? 0.3 : 0), radius: 10)
            .brightness(configuration.isPressed ? -0.08 : 0)
            .opacity(enabled ? 1 : 0.35)
            .contentShape(Rectangle())
            .onHover { over = $0 }
            .animation(.easeOut(duration: 0.15), value: over)
    }
}

struct QuietButton: ButtonStyle {
    @Environment(\.theme) private var theme
    @Environment(\.isEnabled) private var enabled
    @State private var over = false
    var small = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: small ? 12 : 13, weight: .medium))
            .foregroundStyle(theme.color("textPrimary"))
            .padding(.horizontal, small ? 10 : 14).frame(height: small ? 26 : 32)
            .background(Color(token: over && enabled ? theme.surfaceHover : theme.chipBg), in: RoundedRectangle(cornerRadius: small ? 7 : 9))
            .overlay(RoundedRectangle(cornerRadius: small ? 7 : 9).strokeBorder(Color(token: theme.border)))
            .brightness(configuration.isPressed ? -0.05 : 0)
            .opacity(enabled ? 1 : 0.4)
            .contentShape(Rectangle())
            .onHover { over = $0 }
    }
}

/// A round button with only a picture. Its name is for the pointer and VoiceOver.
struct IconButton: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let name, symbol: String
    var color = "textSecondary"
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 12, weight: .semibold))
                .foregroundStyle(theme.color(over ? "textPrimary" : color))
                .frame(width: 28, height: 28)
                .background(over ? Color(token: theme.chipBg) : .clear, in: Circle())
                .contentShape(Circle())
        }
        .buttonStyle(.plain).onHover { over = $0 }.help(name).accessibilityLabel(name)
    }
}

struct Card: ViewModifier {
    @Environment(\.theme) private var theme
    var radius = 14.0

    func body(content: Content) -> some View {
        content
            .background(Color(token: theme.surface).opacity(0.82), in: RoundedRectangle(cornerRadius: radius))
            .overlay(RoundedRectangle(cornerRadius: radius).strokeBorder(Color(token: theme.border)))
    }
}

extension View { func card(radius: Double = 14) -> some View { modifier(Card(radius: radius)) } }

/// One row of a list. One click highlights, a double click opens.
struct Row<Content: View>: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let selected: Bool
    let pick: () -> Void
    var open: () -> Void = {}
    @ViewBuilder let content: Content

    var body: some View {
        HStack(spacing: 12) { content }
            .padding(.horizontal, 14).frame(maxWidth: .infinity, minHeight: 38, alignment: .leading)
            .background {
                if selected {
                    RoundedRectangle(cornerRadius: 9).fill(Color(token: theme.surfaceHover))
                    RoundedRectangle(cornerRadius: 9).fill(theme.rowHover)
                } else if over {
                    RoundedRectangle(cornerRadius: 9).fill(Color(token: theme.surfaceHover).opacity(0.55))
                }
            }
            .overlay(alignment: .leading) {
                if selected {
                    Capsule().fill(theme.accent).frame(width: 3, height: 20)
                        .shadow(color: theme.color("primary").opacity(theme.neonOutline ? 0.9 : 0), radius: 6)
                }
            }
            .contentShape(Rectangle())
            .onHover { over = $0 }
            .gesture(TapGesture(count: 2).onEnded(open))
            .simultaneousGesture(TapGesture().onEnded(pick))
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
            .accessibilityAction(.default, pick)
            .accessibilityAction(named: "Open", open)
    }
}

struct SectionTitle: View {
    @Environment(\.theme) private var theme
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.system(size: 11, weight: .bold)).tracking(1.1).foregroundStyle(theme.color("textMuted"))
    }
}

struct Badge: View {
    @Environment(\.theme) private var theme
    let text, role: String
    var body: some View {
        Text(text).font(.system(size: 11, weight: .semibold)).foregroundStyle(theme.color(role))
            .padding(.horizontal, 8).padding(.vertical, 3)
            .background(Color(token: role == "personal" ? theme.personalBg : role == "ai" ? theme.aiBg : theme.primaryBg), in: Capsule())
    }
}

/// The path at the top of a list. Every part of it can be clicked.
struct Crumbs: View {
    @Environment(\.theme) private var theme
    let parts: [String]
    let go: (Int) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(parts.enumerated()), id: \.offset) { at, name in
                    if at > 0 { Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).foregroundStyle(theme.color("textMuted")) }
                    Button { go(at) } label: {
                        Text(name).font(.system(size: 15, weight: at == parts.count - 1 ? .bold : .medium))
                            .foregroundStyle(theme.color(at == parts.count - 1 ? "textPrimary" : "textSecondary")).lineLimit(1)
                    }.buttonStyle(.plain)
                }
            }
        }
    }
}

/// Shows only the names with these letters.
struct Filter: View {
    @Environment(\.theme) private var theme
    @FocusState private var typing: Bool
    @Binding var text: String

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").font(.system(size: 11, weight: .semibold)).foregroundStyle(theme.color("textMuted"))
            TextField("Find a name", text: $text).textFieldStyle(.plain).font(.system(size: 12)).foregroundStyle(theme.color("textPrimary")).focused($typing)
                .onExitCommand { text = "" }
            if !text.isEmpty {
                Button { text = "" } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(theme.color("textMuted")) }
                    .buttonStyle(.plain).accessibilityLabel("Show all")
            }
        }
        .padding(.horizontal, 9).frame(width: 170, height: 26)
        .background(Color(token: theme.bg).opacity(0.5), in: RoundedRectangle(cornerRadius: 7))
        .overlay(RoundedRectangle(cornerRadius: 7).stroke(typing ? theme.color("primary") : Color(token: theme.border)))
        .background { Button("") { typing = true }.keyboardShortcut("f").opacity(0).accessibilityHidden(true) }
    }
}

struct ProgressLine: View {
    @Environment(\.theme) private var theme
    let share: Double
    var height = 6.0
    var body: some View {
        GeometryReader { space in
            ZStack(alignment: .leading) {
                Capsule().fill(Color(token: theme.track))
                Capsule().fill(theme.progress).frame(width: max(height, space.size.width * min(1, max(0, share))))
                    .shadow(color: theme.color("primary").opacity(theme.neonOutline || theme.glowColor != nil ? 0.7 : 0), radius: 6)
            }
        }
        .frame(height: height).animation(.easeOut(duration: 0.4), value: share)
        .accessibilityElement().accessibilityValue("\(Int(share * 100)) percent")
    }
}

/// Where files can be dropped. It lights up while something is over it.
struct DropArea<Content: View>: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let hint: String
    let receive: ([URL]) -> Void
    @ViewBuilder let content: Content

    var body: some View {
        content
            .overlay {
                if over {
                    ZStack {
                        RoundedRectangle(cornerRadius: 14).fill(Color(token: theme.bg).opacity(0.82))
                        RoundedRectangle(cornerRadius: 14).strokeBorder(theme.accent, style: StrokeStyle(lineWidth: 2, dash: [8, 6]))
                        VStack(spacing: 12) {
                            Image(systemName: "arrow.down.to.line.compact").font(.system(size: 34, weight: .semibold)).foregroundStyle(theme.accent)
                            Text(hint).font(.system(size: 16, weight: .semibold)).foregroundStyle(theme.color("textPrimary"))
                        }
                    }.allowsHitTesting(false)
                }
            }
            .dropDestination(for: URL.self) { urls, _ in receive(urls); return true } isTargeted: { over = $0 }
    }
}

struct Empty: View {
    @Environment(\.theme) private var theme
    let symbol, title: String
    var about = ""
    var body: some View {
        VStack(spacing: 10) {
            Image(systemName: symbol).font(.system(size: 34, weight: .light)).foregroundStyle(theme.accent)
            Text(title).font(.system(size: 15, weight: .semibold)).foregroundStyle(theme.color("textPrimary"))
            if !about.isEmpty { Text(about).font(.system(size: 13)).foregroundStyle(theme.color("textSecondary")).multilineTextAlignment(.center) }
        }
        .frame(maxWidth: 420).frame(maxWidth: .infinity, maxHeight: .infinity).padding(30)
    }
}

/// The picture for a file, by its name. Asking the disk for each one would be slow on a big folder.
func symbol(for name: String, folder: Bool) -> String {
    if folder { return "folder.fill" }
    switch (name as NSString).pathExtension.lowercased() {
    case "mov", "mp4", "mxf", "m4v", "avi", "braw", "r3d", "mts": return "film"
    case "jpg", "jpeg", "png", "heic", "tif", "tiff", "cr2", "cr3", "arw", "nef", "dng", "psd": return "photo"
    case "wav", "mp3", "aif", "aiff", "m4a", "flac": return "waveform"
    case "zip", "dmg", "pkg": return "doc.zipper"
    case "pdf", "doc", "docx", "txt", "md", "pages": return "doc.text"
    case "prproj", "drp", "aep", "fcpbundle": return "scissors"
    default: return "doc"
    }
}
