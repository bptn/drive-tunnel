"""Unit tests locking the Drive Tunnel semantic theme registry and renderer."""

import importlib
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drive_tunnel  # noqa: E402
import themes  # noqa: E402


EXPECTED_CORE = {
    "midnight": {
        "name": "Midnight", "mode": "dark", "pack": "core",
        "bg": "#0D1017", "surface": "#151A25", "surfaceHover": "#1D2536",
        "chipBg": "#242D40", "border": "#2B3548", "hairline": "#232C3D",
        "textPrimary": "#EEF2F7", "textSecondary": "#94A0B8", "textMuted": "#5E6B82",
        "primary": "#5B9CF6", "primaryBg": "#1B293F",
        "personal": "#2DD4BF", "personalBg": "#122F32",
        "ai": "#A78BFA", "aiBg": "#292640",
        "verified": "#34D399", "attention": "#FBBF24", "attentionBg": "#2C2719",
        "error": "#F87171", "track": "#1F2738",
        "gradientStops": ("#5B9CF6", "#38BDF8", "#2DD4BF"),
        "neonOutline": False,
    },
    "daylight": {
        "name": "Daylight", "mode": "light", "pack": "core",
        "bg": "#FFFFFF", "surface": "#F8F9FA", "surfaceHover": "#EBF2FF",
        "chipBg": "#FFFFFF", "border": "#D1D5DB", "hairline": "#E5E7EB",
        "textPrimary": "#111827", "textSecondary": "#4B5563", "textMuted": "#6B7280",
        "primary": "#1D4ED8", "primaryBg": "#DBEAFE",
        "personal": "#0F766E", "personalBg": "#CCFBF1",
        "ai": "#6D28D9", "aiBg": "#EDE9FE",
        "verified": "#047857", "attention": "#B45309", "attentionBg": "#FEF3C7",
        "error": "#B91C1C", "track": "#E5E7EB",
        "gradientStops": ("#1D4ED8", "#0284C7", "#0D9488"),
        "neonOutline": False,
    },
    "cyber-dark": {
        "name": "Cyberpunk Dark", "mode": "dark", "pack": "core",
        "bg": "#070814", "surface": "#0E1128", "surfaceHover": "#161B40",
        "chipBg": "#131738", "border": "#2E2563", "hairline": "#05404C",
        "textPrimary": "#F0F6FF", "textSecondary": "#A2AADF", "textMuted": "#656CA6",
        "primary": "#00F0FF", "primaryBg": "#062835",
        "personal": "#FF2A85", "personalBg": "#340E28",
        "ai": "#D946EF", "aiBg": "#2D133B",
        "verified": "#00FF9D", "attention": "#FFE600", "attentionBg": "#272511",
        "error": "#FF3366", "track": "#1A1F48",
        "gradientStops": ("#00F0FF", "#D946EF", "#FF2A85"),
        "neonOutline": True,
    },
    "cyber-light": {
        "name": "Cyberpunk Light", "mode": "light", "pack": "core",
        "bg": "#F6F8FF", "surface": "#EFF3FE", "surfaceHover": "#DCF6FF",
        "chipBg": "#FFFFFF", "border": "#B9C5EB", "hairline": "#B1DBEB",
        "textPrimary": "#0C1029", "textSecondary": "#454E7A", "textMuted": "#7680AE",
        "primary": "#008CB3", "primaryBg": "#D8F7FF",
        "personal": "#D6006B", "personalBg": "#FFE0EF",
        "ai": "#931EE0", "aiBg": "#F3E3FF",
        "verified": "#008F5B", "attention": "#B56A00", "attentionBg": "#FFF3C4",
        "error": "#D61549", "track": "#DCE3F8",
        "gradientStops": ("#00A6D6", "#9D24EC", "#E60073"),
        "neonOutline": True,
    },
}

EXPECTED_COLLECTOR = {
    "mecha-dark": ("Mecha Wing Dark", "dark", "#0E1626", "#182235", "#142855", "#1B263B", "#324463", "#F1F5F9", "#9FB0C9", "#647691", "#3B82F6", "#16294B", "#EF233C", "#37182A", "#F5C451", "#33322D", "#10F29A", "#F5C451", "#2E2E2C", "#FF3B5C", "#1D283D", ("#2563EB", "#CBD5E1", "#EF233C"), ("#2563EB", "#94A3B8", "#EF233C"), ("#0A0F18", "#0E1626", "#14101B"), ("#182235", "#111827")),
    "mecha-light": ("Mecha Wing Light", "light", "#EEF2F9", "#EDF2FA", "#D6E1F7", "#FFFFFF", "#C3D0E5", "#0F172A", "#3E4E66", "#64748B", "#1D4ED8", "#D9E2F6", "#DC2626", "#ECDEE4", "#B45309", "#E8E2E1", "#059669", "#B45309", "#EFE8DC", "#DC2626", "#D8E1EE", ("#1D4ED8", "#64748B", "#DC2626"), ("#1D4ED8", "#64748B", "#DC2626"), ("#F6F8FC", "#EEF2F9", "#FAF5F7"), ("#EDF2FA", "#E4EBF5")),
    "pharaoh-dark": ("Arcane Pharaoh Dark", "dark", "#140A29", "#1B0F35", "#38155F", "#211240", "#4B2B85", "#F7F3FF", "#BAA8DC", "#7C67A8", "#C084FC", "#33204F", "#F5C443", "#3D2B2E", "#F43F8E", "#41153D", "#38E8FF", "#F5C443", "#34242D", "#FF477E", "#251447", ("#7C3AED", "#EC4899", "#F5C443"), ("#7C3AED", "#E8459B", "#F5C443"), ("#080512", "#140A29", "#0D071A"), ("#1B0F35", "#120A24")),
    "pharaoh-light": ("Arcane Pharaoh Light", "light", "#F3EDFF", "#F1EAFF", "#E5D8FD", "#FFFFFF", "#CFC0EC", "#1B1033", "#503E75", "#7C6BA1", "#6D28D9", "#E6D9FB", "#B45309", "#EDDEE6", "#BE185D", "#EED8EF", "#0284C7", "#B45309", "#F0DFE1", "#BE123C", "#DFD4F5", ("#6D28D9", "#DB2777", "#D97706"), ("#6D28D9", "#DB2777", "#D97706"), ("#FAF8FF", "#F3EDFF", "#FFFBF2"), ("#F1EAFF", "#EAE1FC")),
    "jade-dark": ("Eternal Jade Dark", "dark", "#081C14", "#0D241A", "#0A432F", "#112D20", "#1F573D", "#ECFDF5", "#95C9B2", "#558772", "#34D399", "#103D2C", "#FACC15", "#343C14", "#6EE7B7", "#183C2E", "#22C55E", "#FBBF24", "#2A3316", "#FF4D4D", "#123324", ("#059669", "#34D399", "#FACC15"), ("#059669", "#34D399", "#FACC15"), ("#050E0B", "#081C14", "#0C140B"), ("#0D241A", "#091811")),
    "jade-light": ("Eternal Jade Light", "light", "#E9F8F0", "#E7F6EE", "#CEECE0", "#FFFFFF", "#B2D9C4", "#0A2419", "#2F5E49", "#5C8773", "#047857", "#D2EBE1", "#B45309", "#E4E8D9", "#0F766E", "#D3EBE3", "#15803D", "#B45309", "#E7E9D4", "#DC2626", "#CBE8D8", ("#047857", "#10B981", "#D97706"), ("#047857", "#10B981", "#D97706"), ("#F4FCF8", "#E9F8F0", "#FDFAF0"), ("#E7F6EE", "#DCF0E5")),
    "solar-dark": ("Solar Gi Dark", "dark", "#121629", "#182038", "#502C1E", "#1D2642", "#364673", "#FFF9F0", "#B0BDD9", "#6C7C9E", "#FF7A1A", "#412A26", "#38E8FF", "#18384B", "#FFE047", "#3D3A2E", "#34D399", "#FFE047", "#33322D", "#FF4242", "#222B47", ("#FF5500", "#FF9E00", "#FFE047"), ("#FF6B00", "#FFE047", "#38E8FF"), ("#090D18", "#121629", "#1A1210"), ("#182038", "#121728")),
    "solar-light": ("Solar Gi Light", "light", "#FFF5EA", "#FDF0E2", "#FCE2CF", "#FFFFFF", "#E5CBB0", "#1E1610", "#5A4738", "#8A7463", "#EA580C", "#FDE5D4", "#0284C7", "#E6EAE7", "#B45309", "#F8E5D4", "#059669", "#B45309", "#FAE6CF", "#DC2626", "#ECD9C5", ("#EA580C", "#F59E0B", "#0284C7"), ("#EA580C", "#D97706", "#0284C7"), ("#FFFBF6", "#FFF5EA", "#F2F8FE"), ("#FDF0E2", "#F5E7D9")),
    "pearl-dark": ("Imperial Pearl Dark", "dark", "#171126", "#211936", "#3D235C", "#271E3E", "#4E3C7A", "#F8F7FC", "#C5BBE0", "#8478A8", "#C084FC", "#35264D", "#F1EFFA", "#363044", "#F43F8E", "#3F1939", "#34D399", "#FBBF24", "#372926", "#FF3366", "#2A2044", ("#E9D5FF", "#A855F7", "#F43F8E"), ("#F1EFFA", "#A855F7", "#F43F8E"), ("#0C0914", "#171126", "#130D1E"), ("#211936", "#161024")),
    "pearl-light": ("Imperial Pearl Light", "light", "#F3EFFB", "#F4EFFC", "#E6D8F6", "#FFFFFF", "#D4C7EB", "#181226", "#52466B", "#80739C", "#7E22CE", "#E7DBF7", "#4B5563", "#E2E0EC", "#DB2777", "#F1DBEE", "#059669", "#B45309", "#F0E1DE", "#E11D48", "#E2D8F2", ("#94A3B8", "#7E22CE", "#DB2777"), ("#6B7280", "#7E22CE", "#DB2777"), ("#FCFBFF", "#F3EFFB", "#FCF4FA"), ("#F4EFFC", "#EBE4F7")),
    "chaos-dark": ("Chaos Pink Dark", "dark", "#1F0B1B", "#291024", "#5E1E41", "#33142D", "#6E285E", "#FFF2F9", "#DFACC9", "#9C6484", "#FF5CAD", "#4C1B38", "#FACC15", "#462E1A", "#38BDF8", "#242B43", "#34D399", "#FACC15", "#3E261A", "#FF2E54", "#381632", ("#FF2E93", "#FF7AC3", "#FACC15"), ("#FF4FA3", "#FF85C8", "#FACC15"), ("#120710", "#1F0B1B", "#140919"), ("#291024", "#1A0A17")),
    "chaos-light": ("Chaos Pink Light", "light", "#FCEEF6", "#FCEAF4", "#F8D6E7", "#FFFFFF", "#E8C1D8", "#240E1B", "#6B3D58", "#9C6A87", "#DB2777", "#F9DAE9", "#B45309", "#F5DFDE", "#0284C7", "#E3E3F1", "#059669", "#B45309", "#F8E0D9", "#E11D48", "#F0D2E3", ("#DB2777", "#F472B6", "#D97706"), ("#DB2777", "#F472B6", "#D97706"), ("#FFF7FB", "#FCEEF6", "#FFFBF0"), ("#FCEAF4", "#F5DFEC")),
}


class RegistryTests(unittest.TestCase):
    def test_version_is_3_0_0(self):
        self.assertEqual(drive_tunnel.VERSION, "3.0.0")

    def test_core_registry_hex_values_match_spec_exactly(self):
        self.assertEqual(set(themes.CORE_THEMES.keys()), set(EXPECTED_CORE.keys()))
        for theme_id, expected in EXPECTED_CORE.items():
            tokens = themes.THEMES[theme_id]
            self.assertEqual(tokens.id, theme_id)
            for field, value in expected.items():
                self.assertEqual(getattr(tokens, field), value, f"{theme_id}.{field}")
            self.assertEqual(tokens.accentLine, tokens.gradientStops)
            self.assertEqual(tokens.bgStops, (tokens.bg, tokens.bg, tokens.bg))
            self.assertEqual(tokens.chromeStops, (tokens.surface, tokens.surface))
            self.assertEqual(tokens.rowHoverStops, (tokens.surfaceHover, tokens.surfaceHover))
            self.assertIsNone(tokens.glowColor)

    def test_collector_registry_hex_values_match_spec_exactly(self):
        self.assertEqual(set(themes.COLLECTOR_THEMES.keys()), set(EXPECTED_COLLECTOR.keys()))
        self.assertEqual(len(themes.THEMES), 16)
        fields = (
            "name", "mode", "bg", "surface", "surfaceHover", "chipBg", "border",
            "textPrimary", "textSecondary", "textMuted", "primary", "primaryBg",
            "personal", "personalBg", "ai", "aiBg", "verified", "attention",
            "attentionBg", "error", "track", "gradientStops", "accentLine",
            "bgStops", "chromeStops",
        )
        for theme_id, values in EXPECTED_COLLECTOR.items():
            tokens = themes.THEMES[theme_id]
            self.assertEqual(tokens.id, theme_id)
            self.assertEqual(tokens.pack, "collector")
            self.assertEqual(tokens.hairline, tokens.border)
            self.assertTrue(all(stop.startswith("rgba(") for stop in (*tokens.rowHoverStops, tokens.glowColor)))
            self.assertTrue(tokens.neonOutline)
            for field, value in zip(fields, values):
                self.assertEqual(getattr(tokens, field), value, f"{theme_id}.{field}")

    def test_no_hex_literals_or_16_color_ansi_outside_theme_registry(self):
        repo = Path(__file__).resolve().parent.parent
        source = (repo / "drive_tunnel.py").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"#[0-9A-Fa-f]{6}", source))
        self.assertIsNone(re.search(r"\\033\[([0-9;]*;)?(3[0-79]|4[0-79]|9[0-7]|10[0-7])m", source))


class RenderingAndBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.d = d = importlib.reload(drive_tunnel)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        d.APP_DIR = self.tmp / "app"
        d.CONFIG_PATH = d.APP_DIR / "config.json"
        d.TOKEN_PATH = d.APP_DIR / "token.json"
        d.SESSION_PATH = d.APP_DIR / "sessions.json"
        d.CLICK_WAIT = 0
        self.orig_auto = d.auto_theme

    def make_browser(self):
        keys = mock.Mock(pending=[])
        keys.idle.return_value = True
        keys.next_action.return_value = ("key", "ESC")
        return self.d.Browser(None, "user@example.test", keys, self.d.Uploads(None))

    def test_auto_resolves_dark_light_and_tracks_live_appearance_changes(self):
        d = self.d
        with mock.patch.object(d, "auto_theme", side_effect=["midnight", "daylight", "midnight"]):
            browser = self.make_browser()
            self.assertEqual(browser.theme, "auto")
            self.assertEqual(browser.shown_theme(), "midnight")
            browser.mac_theme_checked -= 5.0
            self.assertEqual(browser.shown_theme(), "daylight")
            browser.mac_theme_checked -= 5.0
            self.assertEqual(browser.shown_theme(), "midnight")

    def test_screen_line_contains_truecolor_background_and_no_16_color_codes(self):
        d = self.d
        with mock.patch.object(d, "auto_theme", return_value="midnight"), \
                mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}), \
                mock.patch.object(d, "eprint") as out, \
                mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 24))):
            os.environ.pop("NO_COLOR", None)
            browser = self.make_browser()
            d.LOCAL.browser = browser
            self.addCleanup(setattr, d.LOCAL, "browser", None)
            d.screen([*browser.header_lines(), "", d.paint("Done", "verified"), d.Selected("  Selected row")])
            frame = out.call_args.args[0]
            self.assertIn("48;2;13;16;23", frame)   # Midnight bg #0D1017
            self.assertIn("48;2;21;26;37", frame)   # Midnight surface #151A25
            self.assertIn("48;2;29;37;54", frame)   # Midnight surfaceHover #1D2536
            self.assertIn("48;2;36;45;64", frame)   # Midnight chipBg #242D40 on [Theme]
            # Parse every SGR escape and ensure no 16-color ANSI code (30-37, 39, 40-47, 49, 90-97, 100-107) appears.
            forbidden = set(range(30, 38)) | {39} | set(range(40, 48)) | {49} | set(range(90, 98)) | set(range(100, 108))
            for match in themes.SGR.finditer(frame):
                parts = [int(p) for p in match.group(1).split(";") if p]
                i = 0
                while i < len(parts):
                    if parts[i] in (38, 48) and i + 1 < len(parts):
                        i += 5 if parts[i + 1] == 2 else 3
                        continue
                    self.assertNotIn(parts[i], forbidden, f"16-color SGR in {match.group(0)!r}")
                    i += 1

    def test_progress_bar_interpolates_three_stops_and_uses_track_background(self):
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            theme = themes.THEMES["midnight"]
            bar = themes.progress_bar(0.5, 20, theme, True)
            self.assertIn("38;2;91;156;246;48;2;31;39;56m\u2588", bar)  # stop 0 on track #1F2738
            self.assertIn("38;2;45;212;191;48;2;31;39;56m\u2588", bar)  # stop 2 on track #1F2738
            self.assertIn("38;2;31;39;56;48;2;31;39;56m" + " " * 10, bar)  # unfilled track cells
            # 256-color fallback never drops the gradient or uses 16-color ANSI
            bar_256 = themes.progress_bar(0.5, 20, theme, False)
            self.assertIn("38;5;", bar_256)
            self.assertIn("48;5;", bar_256)
            self.assertNotIn("38;2;", bar_256)
            self.assertIsNone(re.search(r"\033\[3[0-7]m", bar_256))

    def test_text_is_painted_in_the_exact_color_of_the_spec(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("NO_COLOR", None)
            for theme in themes.THEMES.values():  # soft colors are soft on purpose: nothing "improves" them
                for role in ("textMuted", "textSecondary", "primary", "verified", "attention"):
                    self.assertEqual(themes.style("x", role, "bg", theme, True),
                                     themes.sgr(getattr(theme, role), theme.bg, True) + "x\033[0m")

    def test_the_lines_blend_the_three_accent_colors(self):
        for theme in themes.THEMES.values():
            for footer in (False, True):
                line = themes.accent_rule(theme, True, 41, footer)
                self.assertEqual(len(themes.strip_sgr(line)), 41)
                inks = re.findall(r"38;2;(\d+);(\d+);(\d+)", line)
                for at, stop in ((0, 0), (20, 1), (40, 2)):
                    self.assertEqual(tuple(map(int, inks[at])), themes.hex_to_rgb(theme.accentLine[stop]), theme.id)
                self.assertNotIn("38;2;", themes.accent_rule(theme, False, 41, footer))

    def test_the_gradient_changes_only_the_background(self):
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            for theme in themes.THEMES.values():
                words = "  Baycity \U0001f44d\U0001f3fd e\u0301 \U0001f468\u200d\U0001f469 \U0001f1e8\U0001f1e6\U0001f1ef\U0001f1f5 " + themes.badge("Team", "primary", theme, True)
                for kind in (drive_tunnel.Selected, drive_tunnel.Attention, drive_tunnel.Chrome, drive_tunnel.Keys, str):
                    row = drive_tunnel.themed_row(kind(words), theme, True, 90, 2, 0.5)
                    flat = drive_tunnel.themed_row(kind(words), theme, False, 90, 2, 0.5)
                    self.assertEqual(themes.strip_sgr(row), themes.strip_sgr(flat), theme.id)
                    self.assertIn("\U0001f44d\U0001f3fd", row)  # never split
                    self.assertIn("\U0001f468\u200d\U0001f469", row)
                    self.assertIn("\U0001f1e8\U0001f1e6", row)
                    self.assertIn("\U0001f1ef\U0001f1f5", row)
                    self.assertIn(themes.sgr(theme.primary, theme.primaryBg, True) + " Team ", row)
                    grounds = set(re.findall(r"48;2;[\d;]+", row))
                    blended = theme.pack == "collector" and kind is not drive_tunnel.Attention
                    self.assertEqual(len(grounds) > 3, blended, (theme.id, kind))

    def test_a_highlighted_row_starts_in_the_color_the_spec_gives_a_flat_one(self):
        for theme in themes.COLLECTOR_THEMES.values():
            start = themes.flat_tint(theme.rowHoverStops[0], theme.bg)
            self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(start, themes.hex_to_rgb(theme.surfaceHover))), theme.id)
            self.assertTrue(theme.glowColor.startswith("rgba("))

    def test_a_command_asks_the_mac_for_its_appearance_once(self):
        with mock.patch.object(drive_tunnel, "load_config", return_value={}), mock.patch.object(drive_tunnel, "CLI_THEME", []), \
                mock.patch.object(drive_tunnel.LOCAL, "browser", None, create=True), \
                mock.patch.object(drive_tunnel, "auto_theme", return_value="daylight") as asked:
            self.assertEqual({drive_tunnel.active_theme_id() for _ in range(50)}, {"daylight"})
        self.assertEqual(asked.call_count, 1)

    def test_theme_button_changes_style_when_picker_is_open(self):
        d = self.d
        with mock.patch.object(d, "auto_theme", return_value="midnight"), \
                mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            browser = self.make_browser()
            midnight = themes.THEMES["midnight"]
            idle_header = browser.header_lines()[0]
            self.assertIn(themes.sgr(midnight.textPrimary, midnight.chipBg, True) + "[Theme]", idle_header)
            browser.picking = True
            open_header = browser.header_lines()[0]
            self.assertIn(themes.sgr(midnight.primary, midnight.primaryBg, True, bold=True) + "[Theme]", open_header)

    def test_picker_keys_and_esc_restore_previous_theme(self):
        d = self.d
        with mock.patch.object(d, "auto_theme", return_value="midnight"), \
                mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((90, 28))):
            browser = self.make_browser()
            browser.apply_theme("daylight")
            seen = []
            d.screen = lambda lines: seen.append(browser.shown_theme())
            browser.keyboard.next_action.side_effect = [("key", "DOWN"), ("key", "ESC")]
            browser.theme_menu()
            self.assertEqual(seen, ["daylight", "cyber-dark"])
            self.assertEqual((browser.theme, browser.shown_theme()), ("daylight", "daylight"))

            browser.keyboard.next_action.side_effect = [("key", "4")]
            browser.theme_menu()
            self.assertEqual((browser.theme, d.load_config()["theme"]), ("cyber-dark", "cyber-dark"))

    def test_every_theme_is_in_the_picker_and_can_be_chosen(self):
        d = self.d
        with mock.patch.object(d, "auto_theme", return_value="midnight"):
            browser = self.make_browser()
            for size in ((120, 40), (100, 36), (80, 24), (60, 12)):
                with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size(size)):
                    frames = []
                    d.screen = frames.append
                    browser.keyboard.next_action.side_effect = [("key", "DOWN")] * (len(themes.PICKER) - 1) + [("key", "ESC")]
                    browser.theme_menu()
                    rendered = ["\n".join(themes.strip_sgr(row) for row in frame) for frame in frames]
                    for (_key, name, _description), frame in zip(themes.PICKER, rendered):
                        self.assertIn(name, frame, size)  # the highlighted one is always on screen
                    self.assertTrue(all(len(frame) <= size[1] for frame in frames), size)
                    if size[1] >= 36:
                        self.assertTrue(all(name in rendered[0] for _key, name, _description in themes.PICKER))
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((120, 40))):
                frames = []
                d.screen = frames.append
                def on_the_row():
                    row = next(n for n, line in enumerate(frames[-1], 1) if "Chaos Pink Light" in line)
                    return "click", f"5;{row}"
                browser.keyboard.next_action.side_effect = on_the_row
                browser.theme_menu()
            self.assertEqual((browser.theme, self.make_browser().theme), ("chaos-light", "chaos-light"))
            browser.run_command("/themes mecha-dark")
            self.assertEqual((browser.theme, browser.shown_theme()), ("mecha-dark", "mecha-dark"))
            browser.run_command("/themes nothing")
            self.assertIn("chaos-light", browser.note)


if __name__ == "__main__":
    unittest.main()
