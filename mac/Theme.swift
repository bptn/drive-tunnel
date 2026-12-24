// The themes come from themes.py. No color is written here.

import SwiftUI

struct Theme: Codable, Equatable {
    let id, name, mode, pack: String
    let bg, surface, surfaceHover, chipBg, border, hairline: String
    let textPrimary, textSecondary, textMuted: String
    let primary, primaryBg, personal, personalBg, ai, aiBg: String
    let verified, attention, attentionBg, error, track: String
    let gradientStops, accentLine, bgStops, chromeStops, rowHoverStops: [String]
    let glowColor: String?
    let neonOutline: Bool

    var dark: Bool { mode == "dark" }

    /// Before the themes have arrived, for a moment.
    static let plain = Theme(
        id: "", name: "", mode: "dark", pack: "core", bg: "", surface: "", surfaceHover: "", chipBg: "", border: "", hairline: "",
        textPrimary: "", textSecondary: "", textMuted: "", primary: "", primaryBg: "", personal: "", personalBg: "", ai: "", aiBg: "",
        verified: "", attention: "", attentionBg: "", error: "", track: "", gradientStops: [], accentLine: [], bgStops: [],
        chromeStops: [], rowHoverStops: [], glowColor: nil, neonOutline: false)

    /// A color by the name Python uses for it.
    func color(_ role: String) -> Color {
        let all = ["primary": primary, "personal": personal, "ai": ai, "verified": verified, "attention": attention, "error": error,
                   "textPrimary": textPrimary, "textSecondary": textSecondary, "textMuted": textMuted]
        return Color(token: all[role] ?? textSecondary)
    }

    func line(_ stops: [String]) -> LinearGradient {
        LinearGradient(colors: stops.map(Color.init(token:)), startPoint: .leading, endPoint: .trailing)
    }

    var progress: LinearGradient { line(gradientStops) }
    var accent: LinearGradient { line(accentLine) }
    var chrome: LinearGradient { line(chromeStops) }
    var rowHover: LinearGradient { line(rowHoverStops) }
    /// Words on a filled button.
    var onAccent: Color { dark ? Color(token: bg) : .white }

    var background: some View {
        ZStack {
            Color(token: bg)
            if bgStops.count == 3 {
                LinearGradient(stops: [.init(color: Color(token: bgStops[0]), location: 0), .init(color: Color(token: bgStops[1]), location: 0.55),
                                       .init(color: Color(token: bgStops[2]), location: 1)], startPoint: .topLeading, endPoint: .bottomTrailing)
            }
            if let glowColor {
                RadialGradient(colors: [Color(token: glowColor), .clear], center: UnitPoint(x: 0.85, y: -0.05), startRadius: 0, endRadius: 620)
                RadialGradient(colors: [Color(token: glowColor).opacity(0.6), .clear], center: UnitPoint(x: 0.05, y: 1.1), startRadius: 0, endRadius: 520)
            }
        }
        .ignoresSafeArea()
    }
}

extension Color {
    /// "#rrggbb" or "rgba(r, g, b, a)", as in themes.py.
    init(token: String) {
        if token.hasPrefix("rgba") {
            let parts = token.dropFirst(5).dropLast().split(separator: ",").compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
            guard parts.count == 4 else { self = .clear; return }
            self = Color(.sRGB, red: parts[0] / 255, green: parts[1] / 255, blue: parts[2] / 255, opacity: parts[3])
        } else if token.count == 7, let value = Int(token.dropFirst(), radix: 16) {
            self = Color(.sRGB, red: Double(value >> 16) / 255, green: Double(value >> 8 & 255) / 255, blue: Double(value & 255) / 255)
        } else {
            self = .clear
        }
    }
}

private struct ThemeKey: EnvironmentKey { static let defaultValue = Theme.plain }
extension EnvironmentValues {
    var theme: Theme {
        get { self[ThemeKey.self] }
        set { self[ThemeKey.self] = newValue }
    }
}
