// Buttons, rows, key chips, badges and the other pieces every screen uses.
// All fills follow the flat semantic token rules from LAYOUT_AND_SKIN_SPEC.md.

import AppKit
import SwiftUI

/// Solid primary action button (never a gradient). Height 28 pt (26 pt compact), radius 6 pt.
struct MainButton: ButtonStyle {
    @Environment(\.theme) private var theme
    @Environment(\.isEnabled) private var enabled
    @State private var over = false
    var danger = false
    var small = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: small ? 12 : 12.5, weight: .semibold))
            .foregroundStyle(danger ? theme.onError : theme.onPrimary)
            .padding(.horizontal, small ? 10 : 13)
            .frame(height: small ? 26 : 28)
            .background(danger ? theme.color("error") : theme.color("primary"), in: RoundedRectangle(cornerRadius: 6))
            .brightness(configuration.isPressed ? -0.07 : (over && enabled ? 0.04 : 0))
            .opacity(enabled ? 1 : 0.4)
            .contentShape(RoundedRectangle(cornerRadius: 6))
            .onHover { over = $0 }
    }
}

/// Quiet secondary button (flat chipBg fill + 1 px border). Height 28 pt (26 pt compact), radius 6 pt.
struct QuietButton: ButtonStyle {
    @Environment(\.theme) private var theme
    @Environment(\.isEnabled) private var enabled
    @State private var over = false
    var small = false
    var tinted = false

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: small ? 12 : 12.5, weight: .semibold))
            .foregroundStyle(tinted ? theme.color("primary") : theme.color("textPrimary"))
            .padding(.horizontal, small ? 10 : 13)
            .frame(height: small ? 26 : 28)
            .background(
                tinted ? Color(token: theme.primaryBg) : Color(token: over && enabled ? theme.surfaceHover : theme.chipBg),
                in: RoundedRectangle(cornerRadius: 6)
            )
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(tinted ? theme.color("primary").opacity(0.6) : Color(token: theme.border), lineWidth: 1))
            .brightness(configuration.isPressed ? -0.05 : 0)
            .opacity(enabled ? 1 : 0.4)
            .contentShape(RoundedRectangle(cornerRadius: 6))
            .onHover { over = $0 }
    }
}

/// A compact button with only an outline icon.
struct IconButton: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let name, symbol: String
    var color = "textSecondary"
    var size = 26.0
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.color(over ? "textPrimary" : color))
                .frame(width: size, height: size)
                .background(over ? Color(token: theme.chipBg) : .clear, in: RoundedRectangle(cornerRadius: 5))
                .contentShape(RoundedRectangle(cornerRadius: 5))
        }
        .buttonStyle(.plain)
        .onHover { over = $0 }
        .help(name)
        .accessibilityLabel(name)
    }
}

/// CLI key chip used in the pinned bottom bar and the Organize inspector.
struct KeyCap: View {
    @Environment(\.theme) private var theme
    let key: String
    var accent = false
    var height = 21.0

    var body: some View {
        Text(key)
            .font(.system(size: 11, weight: .semibold, design: .monospaced))
            .foregroundStyle(accent ? theme.accentChipKey : theme.color("textPrimary"))
            .padding(.horizontal, 6)
            .frame(minWidth: height, minHeight: height, maxHeight: height)
            .background(accent ? Color(token: theme.primaryBg) : Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 4))
            .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(accent ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
            .fixedSize()
    }
}

/// Clickable key chip + mono label pair for the pinned bottom bar.
/// When `action` is nil, renders as a non-interactive hint chip (never fires an action on click).
struct BottomKey: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let key, label: String
    var accent = false
    var action: (() -> Void)? = nil

    var body: some View {
        let content = HStack(spacing: 7) {
            KeyCap(key: key, accent: accent)
            Text(label)
                .font(.system(size: 11.5, weight: .medium, design: .monospaced))
                .foregroundStyle(theme.color(action != nil && over ? "textPrimary" : "textSecondary"))
                .fixedSize()
        }
        .contentShape(Rectangle())

        if let action {
            Button(action: action) { content }
                .buttonStyle(.plain)
                .onHover { over = $0 }
        } else {
            content
        }
    }
}

/// Flush 1 px hairline divider.
struct Hairline: View {
    @Environment(\.theme) private var theme
    var vertical = false

    var body: some View {
        Color(token: theme.hairline)
            .frame(width: vertical ? 1 : nil, height: vertical ? nil : 1)
    }
}

/// One row of a list or sidebar. One click highlights, a double click opens.
/// Flat selection tint + 3 pt vertical accent bar (solid personal bar option for My Drive).
struct Row<Content: View>: View {
    @Environment(\.theme) private var theme
    @State private var over = false
    let selected: Bool
    var height = 34.0
    var horizontalPadding = 12.0
    var spacing = 10.0
    var solidBarRole: String? = nil
    let pick: () -> Void
    var open: () -> Void = {}
    @ViewBuilder let content: Content

    var body: some View {
        HStack(spacing: spacing) { content }
            .padding(.horizontal, horizontalPadding)
            .frame(maxWidth: .infinity, minHeight: height, maxHeight: height, alignment: .leading)
            .background {
                if selected {
                    RoundedRectangle(cornerRadius: 6).fill(theme.selectedRowFill)
                } else if over {
                    RoundedRectangle(cornerRadius: 6).fill(Color(token: theme.surfaceHover).opacity(theme.dark ? 0.55 : 0.70))
                }
            }
            .overlay(alignment: .leading) {
                if selected {
                    if let role = solidBarRole {
                        RoundedRectangle(cornerRadius: 1.5)
                            .fill(theme.color(role))
                            .frame(width: 3, height: max(12, height - 10))
                    } else {
                        RoundedRectangle(cornerRadius: 1.5)
                            .fill(theme.accentVertical)
                            .frame(width: 3, height: max(12, height - 10))
                    }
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

/// Mono 10.5 pt uppercase section label in textSecondary (never textMuted).
struct SectionTitle: View {
    @Environment(\.theme) private var theme
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: .bold, design: .monospaced))
            .tracking(1.0)
            .foregroundStyle(theme.color("textSecondary"))
            .fixedSize()
    }
}

/// Measured status/category badge: height 18 pt, radius 4 pt, mono 10.5 pt weight 600, 1 px tone border.
struct Badge: View {
    @Environment(\.theme) private var theme
    let text, role: String
    var bordered = true
    var body: some View {
        Text(text)
            .font(.system(size: 10.5, weight: .semibold, design: .monospaced))
            .foregroundStyle(theme.color(role))
            .padding(.horizontal, 7)
            .frame(height: 18)
            .background(theme.badgeBg(role), in: RoundedRectangle(cornerRadius: 4))
            .overlay {
                if bordered {
                    RoundedRectangle(cornerRadius: 4)
                        .strokeBorder(theme.color(role).opacity(0.45), lineWidth: 1)
                }
            }
            .fixedSize()
    }
}

/// Clickable breadcrumbs. Parents 14.5/500 textSecondary; current 16/700 textPrimary.
struct Crumbs: View {
    @Environment(\.theme) private var theme
    let parts: [String]
    let go: (Int) -> Void

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(Array(parts.enumerated()), id: \.offset) { at, name in
                    let isLast = at == parts.count - 1
                    if at > 0 {
                        Image(systemName: "chevron.right")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(theme.color("textSecondary"))
                    }
                    Button { go(at) } label: {
                        Text(name)
                            .font(.system(size: isLast ? 16 : 14.5, weight: isLast ? .bold : .medium))
                            .foregroundStyle(theme.color(isLast ? "textPrimary" : "textSecondary"))
                            .lineLimit(1)
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }
}

/// "Find a name  ⌘F" field: 28 pt tall, radius 6 pt.
struct Filter: View {
    @EnvironmentObject private var engine: Engine
    @Environment(\.theme) private var theme
    @FocusState private var typing: Bool
    @Binding var text: String

    var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(theme.color("textSecondary"))
            TextField("Find a name", text: $text)
                .textFieldStyle(.plain)
                .font(.system(size: 12.5))
                .foregroundStyle(theme.color("textPrimary"))
                .focused($typing)
                .onExitCommand { text = ""; typing = false }
            if !text.isEmpty {
                Button { text = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 12))
                        .foregroundStyle(theme.color("textSecondary"))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Show all")
            } else {
                Text("\u{2318}F")
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(theme.color("textSecondary"))
                    .fixedSize()
            }
        }
        .padding(.horizontal, 10)
        .frame(width: 190, height: 28)
        .background(Color(token: theme.chipBg), in: RoundedRectangle(cornerRadius: 6))
        .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(typing ? theme.color("primary") : Color(token: theme.border), lineWidth: 1))
        .background { Button("") { typing = true }.keyboardShortcut("f").opacity(0).accessibilityHidden(true) }
        .onChange(of: engine.focusFilterTick) { _ in typing = true }
    }
}

/// Zone 3 gradient progress bar with rounded caps and dark-only glow.
struct ProgressLine: View {
    @Environment(\.theme) private var theme
    let share: Double
    var height = 6.0

    var body: some View {
        GeometryReader { space in
            let clamped = min(1, max(0, share))
            ZStack(alignment: .leading) {
                Capsule().fill(Color(token: theme.track))
                if clamped > 0 {
                    Capsule()
                        .fill(theme.progress)
                        .frame(width: max(height, space.size.width * clamped))
                        .shadow(color: theme.progressGlow, radius: 7)
                }
            }
        }
        .frame(height: height)
        .animation(.easeOut(duration: 0.35), value: share)
        .accessibilityElement()
        .accessibilityValue("\(Int(share * 100)) percent")
    }
}

/// Where files can be dropped. Flat dashed border on drag-over (never gradient outline).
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
                        Color(token: theme.bg).opacity(0.84)
                        RoundedRectangle(cornerRadius: 8)
                            .strokeBorder(theme.color("primary"), style: StrokeStyle(lineWidth: 1.5, dash: [6, 5]))
                            .padding(10)
                        VStack(spacing: 10) {
                            Image(systemName: "arrow.down.to.line.compact")
                                .font(.system(size: 30, weight: .light))
                                .foregroundStyle(theme.color("primary"))
                            Text(hint)
                                .font(.system(size: 15, weight: .semibold))
                                .foregroundStyle(theme.color("textPrimary"))
                        }
                    }
                    .allowsHitTesting(false)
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
            Image(systemName: symbol)
                .font(.system(size: 30, weight: .light))
                .foregroundStyle(theme.color("primary"))
            Text(title)
                .font(.system(size: 14.5, weight: .semibold))
                .foregroundStyle(theme.color("textPrimary"))
            if !about.isEmpty {
                Text(about)
                    .font(.system(size: 12.5))
                    .foregroundStyle(theme.color("textSecondary"))
                    .multilineTextAlignment(.center)
            }
        }
        .frame(maxWidth: 420)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(30)
    }
}

/// Crisp outline icons (never filled blobs). Asking the disk for each file type would be slow on big folders.
func symbol(for name: String, folder: Bool) -> String {
    if folder { return "folder" }
    switch (name as NSString).pathExtension.lowercased() {
    case "mov", "mp4", "mxf", "m4v", "avi", "braw", "r3d", "mts": return "doc"
    case "jpg", "jpeg", "png", "heic", "tif", "tiff", "cr2", "cr3", "arw", "nef", "dng", "psd": return "doc"
    case "wav", "mp3", "aif", "aiff", "m4a", "flac": return "doc"
    case "zip", "dmg", "pkg": return "doc.zipper"
    case "pdf", "doc", "docx", "txt", "md", "pages": return "doc"
    case "prproj", "drp", "aep", "fcpbundle": return "scissors"
    default: return "doc"
    }
}

/// Unboxed DT monogram vector mark matching the Drive Tunnel app icon.
/// Theme-adaptive: tinted dynamically with the active skin's `primary` token (no hardcoded colors).
struct DTLogoMark: View {
    @Environment(\.theme) private var theme
    var height: CGFloat = 18

    var body: some View {
        let width = height * 1.62
        Canvas { context, size in
            let w = size.width
            let h = size.height
            let r = h * 0.08
            let stroke = h * 0.24

            // "D" glyph (solid primary)
            var d = Path()
            let dLeft = w * 0.02
            let dBar = w * 0.165
            let dCurveEnd = w * 0.56
            d.addRoundedRect(in: CGRect(x: dLeft, y: 0, width: dBar, height: h), cornerSize: CGSize(width: r, height: r))
            d.move(to: CGPoint(x: dLeft + r, y: 0))
            d.addLine(to: CGPoint(x: w * 0.28, y: 0))
            d.addCurve(
                to: CGPoint(x: dCurveEnd, y: h * 0.5),
                control1: CGPoint(x: w * 0.48, y: 0),
                control2: CGPoint(x: dCurveEnd, y: h * 0.22)
            )
            d.addCurve(
                to: CGPoint(x: w * 0.28, y: h),
                control1: CGPoint(x: dCurveEnd, y: h * 0.78),
                control2: CGPoint(x: w * 0.48, y: h)
            )
            d.addLine(to: CGPoint(x: dLeft + r, y: h))
            d.addLine(to: CGPoint(x: dLeft + r, y: h - stroke))
            d.addLine(to: CGPoint(x: w * 0.26, y: h - stroke))
            d.addCurve(
                to: CGPoint(x: dCurveEnd - stroke * 0.96, y: h * 0.5),
                control1: CGPoint(x: w * 0.365, y: h - stroke),
                control2: CGPoint(x: dCurveEnd - stroke * 0.96, y: h * 0.67)
            )
            d.addCurve(
                to: CGPoint(x: w * 0.26, y: stroke),
                control1: CGPoint(x: dCurveEnd - stroke * 0.96, y: h * 0.33),
                control2: CGPoint(x: w * 0.365, y: stroke)
            )
            d.addLine(to: CGPoint(x: dLeft + r, y: stroke))
            d.closeSubpath()

            // "T" glyph (subtle curved notch hugging the D, softer primary opacity)
            var t = Path()
            let tLeft = w * 0.525
            let tRight = w * 0.985
            let tTopH = stroke * 0.92
            let tStemW = w * 0.165
            let tStemX = w * 0.68
            t.move(to: CGPoint(x: tLeft, y: 0))
            t.addLine(to: CGPoint(x: tRight - r, y: 0))
            t.addQuadCurve(to: CGPoint(x: tRight, y: r), control: CGPoint(x: tRight, y: 0))
            t.addLine(to: CGPoint(x: tRight, y: tTopH - r))
            t.addQuadCurve(to: CGPoint(x: tRight - r, y: tTopH), control: CGPoint(x: tRight, y: tTopH))
            t.addLine(to: CGPoint(x: tStemX + tStemW, y: tTopH))
            t.addLine(to: CGPoint(x: tStemX + tStemW, y: h - r))
            t.addQuadCurve(to: CGPoint(x: tStemX + tStemW - r, y: h), control: CGPoint(x: tStemX + tStemW, y: h))
            t.addLine(to: CGPoint(x: tStemX + r, y: h))
            t.addQuadCurve(to: CGPoint(x: tStemX, y: h - r), control: CGPoint(x: tStemX, y: h))
            t.addLine(to: CGPoint(x: tStemX, y: tTopH + h * 0.02))
            t.addQuadCurve(to: CGPoint(x: tLeft, y: 0), control: CGPoint(x: w * 0.60, y: h * 0.12))
            t.closeSubpath()

            let primary = theme.color("primary")
            context.fill(d, with: .color(primary))
            context.fill(t, with: .color(primary.opacity(0.62)))
        }
        .frame(width: width, height: height)
        .accessibilityLabel("Drive Tunnel")
    }
}

/// Column header row (NAME / SIZE) used in Organize and Google Drive lists.
struct ListHeader: View {
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                SectionTitle("NAME").padding(.leading, 38)
                Spacer()
                SectionTitle("SIZE").padding(.trailing, 12)
            }
            .padding(.horizontal, 12)
            .frame(height: 28)
            Hairline()
        }
    }
}
