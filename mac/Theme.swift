// The themes come from themes.py (exact match with themes.json). No hardcoded color literals in views.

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

    /// A color by the semantic role name used across Python and Swift.
    func color(_ role: String) -> Color {
        let all = [
            "primary": primary, "personal": personal, "ai": ai, "verified": verified,
            "attention": attention, "error": error, "textPrimary": textPrimary,
            "textSecondary": textSecondary, "textMuted": textMuted,
            "bg": bg, "surface": surface, "chipBg": chipBg, "border": border,
            "hairline": hairline, "track": track,
        ]
        return Color(token: all[role] ?? textSecondary)
    }

    func badgeBg(_ role: String) -> Color {
        switch role {
        case "personal": return Color(token: personalBg)
        case "ai": return Color(token: aiBg)
        case "attention": return Color(token: attentionBg)
        case "verified": return color("verified").opacity(dark ? 0.14 : 0.10)
        case "error": return color("error").opacity(dark ? 0.14 : 0.10)
        default: return Color(token: primaryBg)
        }
    }

    // MARK: - Derived flat colors (computed from tokens, never hardcoded in views)

    /// Flat chrome fill for header and bottom bar:
    /// dark = mix(bg, surface, 0.85); light = mix(surface, #FFFFFF, 0.25).
    var chromeFill: Color {
        let a = RGB.parse(dark ? bg : surface)
        let b = dark ? RGB.parse(surface) : RGB(r: 1, g: 1, b: 1)
        return RGB.mix(a, b, dark ? 0.85 : 0.25).color
    }

    /// Sidebar and inspector fill: surface at 50% (dark) or 62% (light) over the ground.
    var sidebarFill: Color {
        Color(token: surface).opacity(dark ? 0.50 : 0.62)
    }

    /// Selected row fill: flat primary tint (14% dark, 10% light).
    var selectedRowFill: Color {
        Color(token: primary).opacity(dark ? 0.14 : 0.10)
    }

    /// Flat tinted handoff band fill (primary at 8% dark, 6% light).
    var bandFill: Color {
        Color(token: primary).opacity(dark ? 0.08 : 0.06)
    }

    /// Active tab label: dark mixes primary 12% toward white; light uses primary.
    var activeTabLabel: Color {
        if !dark { return Color(token: primary) }
        return RGB.mix(RGB.parse(primary), RGB(r: 1, g: 1, b: 1), 0.12).color
    }

    /// Main-action key chip label: dark mixes primary 10% toward white; light uses primary.
    var accentChipKey: Color {
        if !dark { return Color(token: primary) }
        return RGB.mix(RGB.parse(primary), RGB(r: 1, g: 1, b: 1), 0.10).color
    }

    /// Text on a solid primary button: #FFFFFF or #0B0D12, whichever has higher WCAG contrast.
    var onPrimary: Color {
        let p = RGB.parse(primary)
        let white = RGB(r: 1, g: 1, b: 1)
        let nearBlack = RGB(r: 11.0 / 255.0, g: 13.0 / 255.0, b: 18.0 / 255.0)
        return RGB.contrast(p, white) >= RGB.contrast(p, nearBlack) ? white.color : nearBlack.color
    }

    /// Text on a solid error/danger button.
    var onError: Color {
        let e = RGB.parse(error)
        let white = RGB(r: 1, g: 1, b: 1)
        let nearBlack = RGB(r: 11.0 / 255.0, g: 13.0 / 255.0, b: 18.0 / 255.0)
        return RGB.contrast(e, white) >= RGB.contrast(e, nearBlack) ? white.color : nearBlack.color
    }

    /// Backdrop dim behind modal sheets.
    var modalDim: Color {
        dark ? Color(.sRGB, red: 0, green: 0, blue: 0, opacity: 0.50)
             : Color(.sRGB, red: 17.0 / 255.0, green: 24.0 / 255.0, blue: 39.0 / 255.0, opacity: 0.24)
    }

    // MARK: - Allowed surgical gradients (Zones 1-4 only)

    func line(_ stops: [String]) -> LinearGradient {
        LinearGradient(colors: stops.map(Color.init(token:)), startPoint: .leading, endPoint: .trailing)
    }

    /// Zone 1: horizontal energy hairlines (header top, bottom bar top, window stroke, sheet/swatch top).
    var accent: LinearGradient { line(accentLine) }

    /// Zone 2: vertical 3 pt selected-row bar.
    var accentVertical: LinearGradient {
        LinearGradient(colors: accentLine.map(Color.init(token:)), startPoint: .top, endPoint: .bottom)
    }

    /// Zone 3: progress bar fill.
    var progress: LinearGradient { line(gradientStops) }

    /// Soft glow under progress bars (dark skins only: gradientStops[1] at 45%, blur 7).
    var progressGlow: Color {
        guard dark, gradientStops.count >= 2 else { return .clear }
        return Color(token: gradientStops[1]).opacity(0.45)
    }

    /// Zone 4: soft diagonal ground gradient + optional top-right radial glow (Collector skins only).
    var background: some View {
        GeometryReader { geo in
            ZStack {
                Color(token: bg)
                if bgStops.count == 3 {
                    LinearGradient(
                        stops: [
                            .init(color: Color(token: bgStops[0]), location: 0),
                            .init(color: Color(token: bgStops[1]), location: 0.55),
                            .init(color: Color(token: bgStops[2]), location: 1),
                        ],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                }
                if let glowColor {
                    let w = max(1, geo.size.width)
                    let h = max(1, geo.size.height)
                    RadialGradient(
                        colors: [Color(token: glowColor), .clear],
                        center: UnitPoint(x: max(0, (w - 140) / w), y: min(1, 60 / h)),
                        startRadius: 0,
                        endRadius: 420
                    )
                }
            }
        }
        .ignoresSafeArea()
    }

    /// Compact swatch ground for theme cards (same diagonal gradient + subtle top-right glow).
    var swatchBackground: some View {
        ZStack {
            Color(token: bg)
            if bgStops.count == 3 {
                LinearGradient(
                    stops: [
                        .init(color: Color(token: bgStops[0]), location: 0),
                        .init(color: Color(token: bgStops[1]), location: 0.55),
                        .init(color: Color(token: bgStops[2]), location: 1),
                    ],
                    startPoint: .topLeading,
                    endPoint: .bottomTrailing
                )
            }
            if let glowColor {
                RadialGradient(
                    colors: [Color(token: glowColor), .clear],
                    center: UnitPoint(x: 0.85, y: 0.15),
                    startRadius: 0,
                    endRadius: 120
                )
            }
        }
    }
}

struct RGB {
    let r, g, b: Double
    var color: Color { Color(.sRGB, red: r, green: g, blue: b) }

    static func parse(_ token: String) -> RGB {
        guard token.hasPrefix("#"), token.count == 7, let v = Int(token.dropFirst(), radix: 16) else {
            return RGB(r: 0, g: 0, b: 0)
        }
        return RGB(r: Double((v >> 16) & 255) / 255.0, g: Double((v >> 8) & 255) / 255.0, b: Double(v & 255) / 255.0)
    }

    static func mix(_ a: RGB, _ b: RGB, _ t: Double) -> RGB {
        let k = min(1, max(0, t))
        return RGB(r: a.r + (b.r - a.r) * k, g: a.g + (b.g - a.g) * k, b: a.b + (b.b - a.b) * k)
    }

    private func channel(_ c: Double) -> Double {
        c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4)
    }

    var luminance: Double {
        0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)
    }

    static func contrast(_ a: RGB, _ b: RGB) -> Double {
        let l1 = a.luminance, l2 = b.luminance
        return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
    }
}

extension Color {
    /// "#rrggbb" or "rgba(r, g, b, a)", as in themes.py / themes.json.
    init(token: String) {
        if token.hasPrefix("rgba") {
            let parts = token.dropFirst(5).dropLast().split(separator: ",").compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
            guard parts.count == 4 else { self = .clear; return }
            self = Color(.sRGB, red: parts[0] / 255, green: parts[1] / 255, blue: parts[2] / 255, opacity: parts[3])
        } else if token.hasPrefix("#"), token.count == 7, let value = Int(token.dropFirst(), radix: 16) {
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
