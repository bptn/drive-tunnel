"""Semantic theme registry and 24-bit truecolor terminal rendering for Drive Tunnel.

Hex literals and ANSI color codes live only in this module. Screens ask
current_theme() for semantic ThemeTokens and never emit 16-color ANSI codes.
"""

from __future__ import annotations

import functools
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class ThemeTokens:
    id: str
    name: str
    mode: str  # "dark" | "light"
    pack: str  # "core" | "collector"
    bg: str
    surface: str
    surfaceHover: str
    chipBg: str
    border: str
    hairline: str
    textPrimary: str
    textSecondary: str
    textMuted: str
    primary: str
    primaryBg: str
    personal: str
    personalBg: str
    ai: str
    aiBg: str
    verified: str
    attention: str
    attentionBg: str
    error: str
    track: str
    gradientStops: Tuple[str, str, str]
    accentLine: Tuple[str, str, str]
    bgStops: Tuple[str, str, str]
    chromeStops: Tuple[str, str]
    rowHoverStops: Tuple[str, str]
    glowColor: Optional[str]
    neonOutline: bool


def _core(
    *,
    id: str,
    name: str,
    mode: str,
    bg: str,
    surface: str,
    surfaceHover: str,
    chipBg: str,
    border: str,
    hairline: str,
    textPrimary: str,
    textSecondary: str,
    textMuted: str,
    primary: str,
    primaryBg: str,
    personal: str,
    personalBg: str,
    ai: str,
    aiBg: str,
    verified: str,
    attention: str,
    attentionBg: str,
    error: str,
    track: str,
    gradientStops: Tuple[str, str, str],
    neonOutline: bool,
) -> ThemeTokens:
    return ThemeTokens(
        id=id,
        name=name,
        mode=mode,
        pack="core",
        bg=bg,
        surface=surface,
        surfaceHover=surfaceHover,
        chipBg=chipBg,
        border=border,
        hairline=hairline,
        textPrimary=textPrimary,
        textSecondary=textSecondary,
        textMuted=textMuted,
        primary=primary,
        primaryBg=primaryBg,
        personal=personal,
        personalBg=personalBg,
        ai=ai,
        aiBg=aiBg,
        verified=verified,
        attention=attention,
        attentionBg=attentionBg,
        error=error,
        track=track,
        gradientStops=gradientStops,
        accentLine=gradientStops,
        bgStops=(bg, bg, bg),
        chromeStops=(surface, surface),
        rowHoverStops=(surfaceHover, surfaceHover),
        glowColor=None,
        neonOutline=neonOutline,
    )


def _collector(
    *,
    id: str,
    name: str,
    mode: str,
    bg: str,
    bgStops: Tuple[str, str, str],
    surface: str,
    chromeStops: Tuple[str, str],
    surfaceHover: str,
    chipBg: str,
    border: str,
    accentLine: Tuple[str, str, str],
    textPrimary: str,
    textSecondary: str,
    textMuted: str,
    primary: str,
    primaryBg: str,
    personal: str,
    personalBg: str,
    ai: str,
    aiBg: str,
    verified: str,
    attention: str,
    attentionBg: str,
    error: str,
    track: str,
    gradientStops: Tuple[str, str, str],
    rowHoverStops: Tuple[str, str],
    glowColor: str,
) -> ThemeTokens:
    # glowColor is for a window with real transparency. A terminal leaves it out.
    return ThemeTokens(
        id=id,
        name=name,
        mode=mode,
        pack="collector",
        bg=bg,
        surface=surface,
        surfaceHover=surfaceHover,
        chipBg=chipBg,
        border=border,
        hairline=border,
        textPrimary=textPrimary,
        textSecondary=textSecondary,
        textMuted=textMuted,
        primary=primary,
        primaryBg=primaryBg,
        personal=personal,
        personalBg=personalBg,
        ai=ai,
        aiBg=aiBg,
        verified=verified,
        attention=attention,
        attentionBg=attentionBg,
        error=error,
        track=track,
        gradientStops=gradientStops,
        accentLine=accentLine,
        bgStops=bgStops,
        chromeStops=chromeStops,
        rowHoverStops=rowHoverStops,
        glowColor=glowColor,
        neonOutline=True,
    )


CORE_THEMES = {
    "midnight": _core(
        id="midnight",
        name="Midnight",
        mode="dark",
        bg="#0D1017",
        surface="#151A25",
        surfaceHover="#1D2536",
        chipBg="#242D40",
        border="#2B3548",
        hairline="#232C3D",
        textPrimary="#EEF2F7",
        textSecondary="#94A0B8",
        textMuted="#5E6B82",
        primary="#5B9CF6",
        primaryBg="#1B293F",
        personal="#2DD4BF",
        personalBg="#122F32",
        ai="#A78BFA",
        aiBg="#292640",
        verified="#34D399",
        attention="#FBBF24",
        attentionBg="#2C2719",
        error="#F87171",
        track="#1F2738",
        gradientStops=("#5B9CF6", "#38BDF8", "#2DD4BF"),
        neonOutline=False,
    ),
    "daylight": _core(
        id="daylight",
        name="Daylight",
        mode="light",
        bg="#FFFFFF",
        surface="#F8F9FA",
        surfaceHover="#EBF2FF",
        chipBg="#FFFFFF",
        border="#D1D5DB",
        hairline="#E5E7EB",
        textPrimary="#111827",
        textSecondary="#4B5563",
        textMuted="#6B7280",
        primary="#1D4ED8",
        primaryBg="#DBEAFE",
        personal="#0F766E",
        personalBg="#CCFBF1",
        ai="#6D28D9",
        aiBg="#EDE9FE",
        verified="#047857",
        attention="#B45309",
        attentionBg="#FEF3C7",
        error="#B91C1C",
        track="#E5E7EB",
        gradientStops=("#1D4ED8", "#0284C7", "#0D9488"),
        neonOutline=False,
    ),
    "cyber-dark": _core(
        id="cyber-dark",
        name="Cyberpunk Dark",
        mode="dark",
        bg="#070814",
        surface="#0E1128",
        surfaceHover="#161B40",
        chipBg="#131738",
        border="#2E2563",
        hairline="#05404C",
        textPrimary="#F0F6FF",
        textSecondary="#A2AADF",
        textMuted="#656CA6",
        primary="#00F0FF",
        primaryBg="#062835",
        personal="#FF2A85",
        personalBg="#340E28",
        ai="#D946EF",
        aiBg="#2D133B",
        verified="#00FF9D",
        attention="#FFE600",
        attentionBg="#272511",
        error="#FF3366",
        track="#1A1F48",
        gradientStops=("#00F0FF", "#D946EF", "#FF2A85"),
        neonOutline=True,
    ),
    "cyber-light": _core(
        id="cyber-light",
        name="Cyberpunk Light",
        mode="light",
        bg="#F6F8FF",
        surface="#EFF3FE",
        surfaceHover="#DCF6FF",
        chipBg="#FFFFFF",
        border="#B9C5EB",
        hairline="#B1DBEB",
        textPrimary="#0C1029",
        textSecondary="#454E7A",
        textMuted="#7680AE",
        primary="#008CB3",
        primaryBg="#D8F7FF",
        personal="#D6006B",
        personalBg="#FFE0EF",
        ai="#931EE0",
        aiBg="#F3E3FF",
        verified="#008F5B",
        attention="#B56A00",
        attentionBg="#FFF3C4",
        error="#D61549",
        track="#DCE3F8",
        gradientStops=("#00A6D6", "#9D24EC", "#E60073"),
        neonOutline=True,
    ),
}

COLLECTOR_THEMES = {
    "mecha-dark": _collector(
        rowHoverStops=("rgba(37, 99, 235, 0.24)", "rgba(239, 35, 60, 0.10)"),
        glowColor="rgba(37, 99, 235, 0.22)",
        id="mecha-dark",
        name="Mecha Wing Dark",
        mode="dark",
        bg="#0E1626",
        bgStops=("#0A0F18", "#0E1626", "#14101B"),
        surface="#182235",
        chromeStops=("#182235", "#111827"),
        surfaceHover="#142855",
        chipBg="#1B263B",
        border="#324463",
        accentLine=("#2563EB", "#94A3B8", "#EF233C"),
        textPrimary="#F1F5F9",
        textSecondary="#9FB0C9",
        textMuted="#647691",
        primary="#3B82F6",
        primaryBg="#16294B",
        personal="#EF233C",
        personalBg="#37182A",
        ai="#F5C451",
        aiBg="#33322D",
        verified="#10F29A",
        attention="#F5C451",
        attentionBg="#2E2E2C",
        error="#FF3B5C",
        track="#1D283D",
        gradientStops=("#2563EB", "#CBD5E1", "#EF233C"),
    ),
    "mecha-light": _collector(
        rowHoverStops=("rgba(37, 99, 235, 0.12)", "rgba(220, 38, 38, 0.06)"),
        glowColor="rgba(37, 99, 235, 0.10)",
        id="mecha-light",
        name="Mecha Wing Light",
        mode="light",
        bg="#EEF2F9",
        bgStops=("#F6F8FC", "#EEF2F9", "#FAF5F7"),
        surface="#EDF2FA",
        chromeStops=("#EDF2FA", "#E4EBF5"),
        surfaceHover="#D6E1F7",
        chipBg="#FFFFFF",
        border="#C3D0E5",
        accentLine=("#1D4ED8", "#64748B", "#DC2626"),
        textPrimary="#0F172A",
        textSecondary="#3E4E66",
        textMuted="#64748B",
        primary="#1D4ED8",
        primaryBg="#D9E2F6",
        personal="#DC2626",
        personalBg="#ECDEE4",
        ai="#B45309",
        aiBg="#E8E2E1",
        verified="#059669",
        attention="#B45309",
        attentionBg="#EFE8DC",
        error="#DC2626",
        track="#D8E1EE",
        gradientStops=("#1D4ED8", "#64748B", "#DC2626"),
    ),
    "pharaoh-dark": _collector(
        rowHoverStops=("rgba(147, 51, 234, 0.28)", "rgba(245, 196, 67, 0.12)"),
        glowColor="rgba(168, 85, 247, 0.26)",
        id="pharaoh-dark",
        name="Arcane Pharaoh Dark",
        mode="dark",
        bg="#140A29",
        bgStops=("#080512", "#140A29", "#0D071A"),
        surface="#1B0F35",
        chromeStops=("#1B0F35", "#120A24"),
        surfaceHover="#38155F",
        chipBg="#211240",
        border="#4B2B85",
        accentLine=("#7C3AED", "#E8459B", "#F5C443"),
        textPrimary="#F7F3FF",
        textSecondary="#BAA8DC",
        textMuted="#7C67A8",
        primary="#C084FC",
        primaryBg="#33204F",
        personal="#F5C443",
        personalBg="#3D2B2E",
        ai="#F43F8E",
        aiBg="#41153D",
        verified="#38E8FF",
        attention="#F5C443",
        attentionBg="#34242D",
        error="#FF477E",
        track="#251447",
        gradientStops=("#7C3AED", "#EC4899", "#F5C443"),
    ),
    "pharaoh-light": _collector(
        rowHoverStops=("rgba(124, 58, 237, 0.12)", "rgba(217, 119, 6, 0.07)"),
        glowColor="rgba(124, 58, 237, 0.10)",
        id="pharaoh-light",
        name="Arcane Pharaoh Light",
        mode="light",
        bg="#F3EDFF",
        bgStops=("#FAF8FF", "#F3EDFF", "#FFFBF2"),
        surface="#F1EAFF",
        chromeStops=("#F1EAFF", "#EAE1FC"),
        surfaceHover="#E5D8FD",
        chipBg="#FFFFFF",
        border="#CFC0EC",
        accentLine=("#6D28D9", "#DB2777", "#D97706"),
        textPrimary="#1B1033",
        textSecondary="#503E75",
        textMuted="#7C6BA1",
        primary="#6D28D9",
        primaryBg="#E6D9FB",
        personal="#B45309",
        personalBg="#EDDEE6",
        ai="#BE185D",
        aiBg="#EED8EF",
        verified="#0284C7",
        attention="#B45309",
        attentionBg="#F0DFE1",
        error="#BE123C",
        track="#DFD4F5",
        gradientStops=("#6D28D9", "#DB2777", "#D97706"),
    ),
    "jade-dark": _collector(
        rowHoverStops=("rgba(16, 185, 129, 0.25)", "rgba(250, 204, 21, 0.12)"),
        glowColor="rgba(16, 185, 129, 0.24)",
        id="jade-dark",
        name="Eternal Jade Dark",
        mode="dark",
        bg="#081C14",
        bgStops=("#050E0B", "#081C14", "#0C140B"),
        surface="#0D241A",
        chromeStops=("#0D241A", "#091811"),
        surfaceHover="#0A432F",
        chipBg="#112D20",
        border="#1F573D",
        accentLine=("#059669", "#34D399", "#FACC15"),
        textPrimary="#ECFDF5",
        textSecondary="#95C9B2",
        textMuted="#558772",
        primary="#34D399",
        primaryBg="#103D2C",
        personal="#FACC15",
        personalBg="#343C14",
        ai="#6EE7B7",
        aiBg="#183C2E",
        verified="#22C55E",
        attention="#FBBF24",
        attentionBg="#2A3316",
        error="#FF4D4D",
        track="#123324",
        gradientStops=("#059669", "#34D399", "#FACC15"),
    ),
    "jade-light": _collector(
        rowHoverStops=("rgba(5, 150, 105, 0.12)", "rgba(217, 119, 6, 0.07)"),
        glowColor="rgba(5, 150, 105, 0.10)",
        id="jade-light",
        name="Eternal Jade Light",
        mode="light",
        bg="#E9F8F0",
        bgStops=("#F4FCF8", "#E9F8F0", "#FDFAF0"),
        surface="#E7F6EE",
        chromeStops=("#E7F6EE", "#DCF0E5"),
        surfaceHover="#CEECE0",
        chipBg="#FFFFFF",
        border="#B2D9C4",
        accentLine=("#047857", "#10B981", "#D97706"),
        textPrimary="#0A2419",
        textSecondary="#2F5E49",
        textMuted="#5C8773",
        primary="#047857",
        primaryBg="#D2EBE1",
        personal="#B45309",
        personalBg="#E4E8D9",
        ai="#0F766E",
        aiBg="#D3EBE3",
        verified="#15803D",
        attention="#B45309",
        attentionBg="#E7E9D4",
        error="#DC2626",
        track="#CBE8D8",
        gradientStops=("#047857", "#10B981", "#D97706"),
    ),
    "solar-dark": _collector(
        rowHoverStops=("rgba(255, 107, 0, 0.26)", "rgba(255, 224, 71, 0.12)"),
        glowColor="rgba(255, 107, 0, 0.24)",
        id="solar-dark",
        name="Solar Gi Dark",
        mode="dark",
        bg="#121629",
        bgStops=("#090D18", "#121629", "#1A1210"),
        surface="#182038",
        chromeStops=("#182038", "#121728"),
        surfaceHover="#502C1E",
        chipBg="#1D2642",
        border="#364673",
        accentLine=("#FF6B00", "#FFE047", "#38E8FF"),
        textPrimary="#FFF9F0",
        textSecondary="#B0BDD9",
        textMuted="#6C7C9E",
        primary="#FF7A1A",
        primaryBg="#412A26",
        personal="#38E8FF",
        personalBg="#18384B",
        ai="#FFE047",
        aiBg="#3D3A2E",
        verified="#34D399",
        attention="#FFE047",
        attentionBg="#33322D",
        error="#FF4242",
        track="#222B47",
        gradientStops=("#FF5500", "#FF9E00", "#FFE047"),
    ),
    "solar-light": _collector(
        rowHoverStops=("rgba(234, 88, 12, 0.12)", "rgba(2, 132, 199, 0.06)"),
        glowColor="rgba(234, 88, 12, 0.10)",
        id="solar-light",
        name="Solar Gi Light",
        mode="light",
        bg="#FFF5EA",
        bgStops=("#FFFBF6", "#FFF5EA", "#F2F8FE"),
        surface="#FDF0E2",
        chromeStops=("#FDF0E2", "#F5E7D9"),
        surfaceHover="#FCE2CF",
        chipBg="#FFFFFF",
        border="#E5CBB0",
        accentLine=("#EA580C", "#D97706", "#0284C7"),
        textPrimary="#1E1610",
        textSecondary="#5A4738",
        textMuted="#8A7463",
        primary="#EA580C",
        primaryBg="#FDE5D4",
        personal="#0284C7",
        personalBg="#E6EAE7",
        ai="#B45309",
        aiBg="#F8E5D4",
        verified="#059669",
        attention="#B45309",
        attentionBg="#FAE6CF",
        error="#DC2626",
        track="#ECD9C5",
        gradientStops=("#EA580C", "#F59E0B", "#0284C7"),
    ),
    "pearl-dark": _collector(
        rowHoverStops=("rgba(168, 85, 247, 0.26)", "rgba(241, 239, 250, 0.10)"),
        glowColor="rgba(192, 132, 252, 0.22)",
        id="pearl-dark",
        name="Imperial Pearl Dark",
        mode="dark",
        bg="#171126",
        bgStops=("#0C0914", "#171126", "#130D1E"),
        surface="#211936",
        chromeStops=("#211936", "#161024"),
        surfaceHover="#3D235C",
        chipBg="#271E3E",
        border="#4E3C7A",
        accentLine=("#F1EFFA", "#A855F7", "#F43F8E"),
        textPrimary="#F8F7FC",
        textSecondary="#C5BBE0",
        textMuted="#8478A8",
        primary="#C084FC",
        primaryBg="#35264D",
        personal="#F1EFFA",
        personalBg="#363044",
        ai="#F43F8E",
        aiBg="#3F1939",
        verified="#34D399",
        attention="#FBBF24",
        attentionBg="#372926",
        error="#FF3366",
        track="#2A2044",
        gradientStops=("#E9D5FF", "#A855F7", "#F43F8E"),
    ),
    "pearl-light": _collector(
        rowHoverStops=("rgba(126, 34, 206, 0.11)", "rgba(219, 39, 119, 0.06)"),
        glowColor="rgba(147, 51, 234, 0.10)",
        id="pearl-light",
        name="Imperial Pearl Light",
        mode="light",
        bg="#F3EFFB",
        bgStops=("#FCFBFF", "#F3EFFB", "#FCF4FA"),
        surface="#F4EFFC",
        chromeStops=("#F4EFFC", "#EBE4F7"),
        surfaceHover="#E6D8F6",
        chipBg="#FFFFFF",
        border="#D4C7EB",
        accentLine=("#6B7280", "#7E22CE", "#DB2777"),
        textPrimary="#181226",
        textSecondary="#52466B",
        textMuted="#80739C",
        primary="#7E22CE",
        primaryBg="#E7DBF7",
        personal="#4B5563",
        personalBg="#E2E0EC",
        ai="#DB2777",
        aiBg="#F1DBEE",
        verified="#059669",
        attention="#B45309",
        attentionBg="#F0E1DE",
        error="#E11D48",
        track="#E2D8F2",
        gradientStops=("#94A3B8", "#7E22CE", "#DB2777"),
    ),
    "chaos-dark": _collector(
        rowHoverStops=("rgba(255, 79, 163, 0.28)", "rgba(250, 204, 21, 0.12)"),
        glowColor="rgba(255, 79, 163, 0.26)",
        id="chaos-dark",
        name="Chaos Pink Dark",
        mode="dark",
        bg="#1F0B1B",
        bgStops=("#120710", "#1F0B1B", "#140919"),
        surface="#291024",
        chromeStops=("#291024", "#1A0A17"),
        surfaceHover="#5E1E41",
        chipBg="#33142D",
        border="#6E285E",
        accentLine=("#FF4FA3", "#FF85C8", "#FACC15"),
        textPrimary="#FFF2F9",
        textSecondary="#DFACC9",
        textMuted="#9C6484",
        primary="#FF5CAD",
        primaryBg="#4C1B38",
        personal="#FACC15",
        personalBg="#462E1A",
        ai="#38BDF8",
        aiBg="#242B43",
        verified="#34D399",
        attention="#FACC15",
        attentionBg="#3E261A",
        error="#FF2E54",
        track="#381632",
        gradientStops=("#FF2E93", "#FF7AC3", "#FACC15"),
    ),
    "chaos-light": _collector(
        rowHoverStops=("rgba(219, 39, 119, 0.12)", "rgba(217, 119, 6, 0.06)"),
        glowColor="rgba(219, 39, 119, 0.10)",
        id="chaos-light",
        name="Chaos Pink Light",
        mode="light",
        bg="#FCEEF6",
        bgStops=("#FFF7FB", "#FCEEF6", "#FFFBF0"),
        surface="#FCEAF4",
        chromeStops=("#FCEAF4", "#F5DFEC"),
        surfaceHover="#F8D6E7",
        chipBg="#FFFFFF",
        border="#E8C1D8",
        accentLine=("#DB2777", "#F472B6", "#D97706"),
        textPrimary="#240E1B",
        textSecondary="#6B3D58",
        textMuted="#9C6A87",
        primary="#DB2777",
        primaryBg="#F9DAE9",
        personal="#B45309",
        personalBg="#F5DFDE",
        ai="#0284C7",
        aiBg="#E3E3F1",
        verified="#059669",
        attention="#B45309",
        attentionBg="#F8E0D9",
        error="#E11D48",
        track="#F0D2E3",
        gradientStops=("#DB2777", "#F472B6", "#D97706"),
    ),
}

THEMES = {**CORE_THEMES, **COLLECTOR_THEMES}

CORE_PICKER = (
    ("auto", "Auto (Match macOS)", "Follows your Mac's Dark or Light mode"),
    ("midnight", "Midnight", "Studio dark mode"),
    ("daylight", "Daylight", "Crisp light mode"),
    ("cyber-dark", "Cyberpunk Dark", "Dark neon HUD"),
    ("cyber-light", "Cyberpunk Light", "Ice-white neon HUD"),
)

COLLECTOR_PICKER = tuple(
    (key, tokens.name, "")  # the name already says Dark or Light
    for key, tokens in COLLECTOR_THEMES.items()
)

PICKER = CORE_PICKER + COLLECTOR_PICKER
PICKER_IDS = tuple(key for key, _name, _desc in PICKER)

SGR = re.compile(r"\033\[([0-9;]*)m")

_XTERM_LEVELS = (0, 95, 135, 175, 215, 255)
XTERM_256 = (
    tuple((r, g, b) for r in _XTERM_LEVELS for g in _XTERM_LEVELS for b in _XTERM_LEVELS)
    + tuple((gray, gray, gray) for gray in range(8, 239, 10))
)

# Maps semantic badge roles to (foreground token, background token).
BADGE_ROLES = {
    "primary": ("primary", "primaryBg"),
    "personal": ("personal", "personalBg"),
    "ai": ("ai", "aiBg"),
    "verified": ("verified", "bg"),
    "attention": ("attention", "attentionBg"),
    "error": ("error", "chipBg"),
}


def no_color() -> bool:
    return bool(os.environ.get("NO_COLOR"))


def is_truecolor() -> bool:
    return os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")


def resolve_saved(value) -> str:
    return value if isinstance(value, str) and value in PICKER_IDS else "auto"


def auto_theme() -> str:
    if sys.platform != "darwin":
        return "midnight"
    try:
        style = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True,
            text=True,
            timeout=0.5,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "midnight"
    if style.returncode == 0 and style.stdout.strip() == "Light":
        return "daylight"
    if style.returncode == 1 and (
        not style.stderr.strip()
        or "does not exist" in style.stderr
        or "Could not find key" in style.stderr
    ):
        return "daylight"
    return "midnight"


@functools.lru_cache(maxsize=256)
def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    code = hex_color.lstrip("#")
    return (int(code[0:2], 16), int(code[2:4], 16), int(code[4:6], 16))


@functools.lru_cache(maxsize=512)
def rgb_to_xterm256(rgb: Tuple[int, int, int]) -> int:
    nearest = min(
        range(len(XTERM_256)),
        key=lambda n: sum((a - b) ** 2 for a, b in zip(rgb, XTERM_256[n])),
    )
    return nearest + 16


def color_code_rgb(rgb: Tuple[int, int, int], truecolor: bool) -> str:
    if truecolor:
        return f"2;{rgb[0]};{rgb[1]};{rgb[2]}"
    return f"5;{rgb_to_xterm256(rgb)}"


def color_code(hex_color: str, truecolor: bool) -> str:
    return color_code_rgb(hex_to_rgb(hex_color), truecolor)


def sgr_rgb(
    fg: Tuple[int, int, int],
    bg: Tuple[int, int, int],
    truecolor: bool,
    *,
    bold: bool = False,
    underline: bool = False,
) -> str:
    parts = []
    if bold:
        parts.append("1")
    if underline:
        parts.append("4")
    parts.append(f"38;{color_code_rgb(fg, truecolor)}")
    parts.append(f"48;{color_code_rgb(bg, truecolor)}")
    return "\033[" + ";".join(parts) + "m"


def sgr(
    fg_hex: str,
    bg_hex: str,
    truecolor: bool,
    *,
    bold: bool = False,
    underline: bool = False,
) -> str:
    return sgr_rgb(
        hex_to_rgb(fg_hex),
        hex_to_rgb(bg_hex),
        truecolor,
        bold=bold,
        underline=underline,
    )


def token_hex(theme: ThemeTokens, role: str) -> str:
    return getattr(theme, role)


def style(
    text: str,
    fg_role: str,
    bg_role: str,
    theme: ThemeTokens,
    truecolor: bool,
    *,
    bold: bool = False,
    underline: bool = False,
) -> str:
    if not text or not fg_role or no_color():
        return text
    return f"{sgr(token_hex(theme, fg_role), token_hex(theme, bg_role), truecolor, bold=bold, underline=underline)}{text}\033[0m"


def badge(
    text: str,
    role: str,
    theme: ThemeTokens,
    truecolor: bool,
    *,
    bold: bool = False,
    bg_role: Optional[str] = None,
) -> str:
    if no_color():
        return f" {text} "
    fg_role, default_bg = BADGE_ROLES[role]
    return style(f" {text} ", fg_role, bg_role or default_bg, theme, truecolor, bold=bold)


def key_chip(key: str, theme: ThemeTokens, truecolor: bool) -> str:
    if no_color():
        return f"\033[1m{key}\033[22m"
    return style(f" {key} ", "textPrimary", "chipBg", theme, truecolor, bold=True)


def theme_button(theme: ThemeTokens, truecolor: bool, *, active: bool = False) -> str:
    if no_color():
        return "[Theme]"
    if active:
        return style("[Theme]", "primary", "primaryBg", theme, truecolor, bold=True)
    return style("[Theme]", "textPrimary", "chipBg", theme, truecolor)


def answers_line(theme: ThemeTokens, truecolor: bool) -> str:
    yes = style("Y  Yes", "verified", "chipBg", theme, truecolor, bold=True)
    gap = style("       ", "textPrimary", "bg", theme, truecolor)
    no = style("N  No", "error", "chipBg", theme, truecolor, bold=True)
    return f"{yes}{gap}{no}"


def interpolate_stops(stops: Tuple[str, str, str], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    s0, s1, s2 = (hex_to_rgb(stop) for stop in stops)
    if t <= 0.5:
        a, b, u = s0, s1, t * 2.0
    else:
        a, b, u = s1, s2, (t - 0.5) * 2.0
    return (
        round(a[0] + (b[0] - a[0]) * u),
        round(a[1] + (b[1] - a[1]) * u),
        round(a[2] + (b[2] - a[2]) * u),
    )


def progress_bar(fraction: float, width: int, theme: ThemeTokens, truecolor: bool) -> str:
    width = max(1, width)
    fraction = max(0.0, min(1.0, fraction))
    filled = round(fraction * width)
    unfilled = width - filled
    if no_color():
        return "\u2588" * filled + "\u2591" * unfilled
    track_rgb = hex_to_rgb(theme.track)
    pieces = []
    denom = max(filled - 1, 1)
    for i in range(filled):
        fg_rgb = interpolate_stops(theme.gradientStops, i / denom)
        pieces.append(sgr_rgb(fg_rgb, track_rgb, truecolor) + "\u2588")
    if unfilled:
        pieces.append(sgr_rgb(track_rgb, track_rgb, truecolor) + (" " * unfilled))
    pieces.append("\033[0m")
    return "".join(pieces)


def accent_rule(theme: ThemeTokens, truecolor: bool, width: int, footer: bool = False) -> str:
    """The line under the header, or over the keys, in the theme's three accent colors."""
    mark, kind, flat = ("\u2594", "footer", hex_to_rgb(theme.surface)) if footer else ("\u2582", "chrome", hex_to_rgb(theme.surface))
    cells = []
    for at in range(width):
        across = at / max(width - 1, 1)
        ground = blended(theme, kind, across, 0.0) if truecolor else flat
        cells.append(sgr_rgb(interpolate_stops(theme.accentLine, across), ground, truecolor) + mark)
    return "\033[0m" + "".join(cells) + "\033[0m"


def row_ground(theme: ThemeTokens, kind: str) -> str:
    return {"selected": theme.surfaceHover, "attention": theme.attentionBg,
            "chrome": theme.surface, "footer": theme.surface}.get(kind, theme.bg)


def row_style(line: str, theme: ThemeTokens, truecolor: bool, kind: str = "canvas", side: int = 0) -> tuple:
    """(the row's own color, its left edge, the row with that color put back after every reset)."""
    ground = row_ground(theme, kind)
    base_sgr = sgr(theme.textPrimary, ground, truecolor)
    left_edge = " " * side
    if kind == "selected" and theme.neonOutline:
        bar_sgr = sgr(theme.primary if theme.pack == "core" else theme.accentLine[0], ground, truecolor)
        if side >= 1:
            left_edge = bar_sgr + "\u258c" + base_sgr + (" " * (side - 1))
        elif line.startswith(" "):
            line = bar_sgr + "\u258c" + base_sgr + line[1:]

    def rewrite(match: re.Match) -> str:
        params = match.group(1)
        return "\033[0m" + base_sgr if params in ("", "0") else "\033[" + params + "m"

    return base_sgr, left_edge, SGR.sub(rewrite, line)


@functools.lru_cache(maxsize=64)
def flat_tint(rgba: str, bg_hex: str) -> Tuple[int, int, int]:
    """A see-through color laid over the background, since a terminal cannot blend."""
    red, green, blue, share = (float(part) for part in re.findall(r"[0-9.]+", rgba))
    return tuple(round(under + (over - under) * share) for over, under in zip((red, green, blue), hex_to_rgb(bg_hex)))


def two_stops(first: Tuple[int, int, int], last: Tuple[int, int, int], share: float) -> Tuple[int, int, int]:
    return tuple(round(a + (b - a) * share) for a, b in zip(first, last))


def blended(theme: ThemeTokens, kind: str, across: float, down: float) -> Optional[Tuple[int, int, int]]:
    """The collector gradient behind one cell, from 0 to 1 across and down the window. None where the row is flat."""
    if kind == "canvas":
        at = (across + down) / 2  # corner to corner, with the middle color at 55%
        first, middle, last = (hex_to_rgb(stop) for stop in theme.bgStops)
        return two_stops(first, middle, at / 0.55) if at <= 0.55 else two_stops(middle, last, (at - 0.55) / 0.45)
    if kind in ("chrome", "footer"):
        first, last = (hex_to_rgb(stop) for stop in theme.chromeStops)
        return two_stops(first, last, across) if kind == "chrome" else two_stops(last, first, across)
    if kind == "selected":
        return two_stops(*(flat_tint(stop, theme.bg) for stop in theme.rowHoverStops), across)
    return None


def with_gradient(row: str, theme: ThemeTokens, truecolor: bool, width: int, kind: str, down: float, cell_width) -> str:
    """The painted row with its flat background turned into the theme's gradient. Badges and key caps keep their own."""
    if theme.pack != "collector" or not truecolor or kind == "attention":
        return row  # 256 colors would show it as stripes
    flat = "48;" + color_code(row_ground(theme, kind), True)
    out, column, on_ground, drawn, joined, half_flag = [], 0, False, None, False, False
    for part in re.split(r"(\033\[[0-9;]*[A-Za-z])", row):
        if part.startswith("\033["):
            out.append(part)
            if part.endswith("m"):
                codes = part[2:-1]
                if flat in codes:
                    on_ground, drawn = True, None
                elif "48;" in codes or codes in ("", "0"):
                    on_ground = False
            continue
        for char in part:
            wide = 1 if " " <= char <= "~" else cell_width(char)
            # Never inside a character that is made of several, such as a flag or an emoji with a skin tone.
            second = half_flag  # a flag is two letters
            half_flag = "\U0001f1e6" <= char <= "\U0001f1ff" and not second
            whole = wide and not joined and (" " <= char <= "~" or not (
                second and "\U0001f1e6" <= char <= "\U0001f1ff" or "\U0001f3fb" <= char <= "\U0001f3ff"
                or "\U000e0020" <= char <= "\U000e007f" or unicodedata.category(char)[0] == "M" or char == "\u200d"))
            if on_ground and whole:
                color = blended(theme, kind, min(1.0, column / max(width - 1, 1)), down)
                if color != drawn:
                    out.append("\033[48;" + color_code_rgb(color, True) + "m")
                    drawn = color
            joined = char == "\u200d"
            out.append(char)
            column += wide
    return "".join(out)


def strip_sgr(text: str) -> str:
    return SGR.sub("", text)


_ACTIVE_THEME_ID = None


def set_theme_resolver(resolver) -> None:
    global _ACTIVE_THEME_ID
    _ACTIVE_THEME_ID = resolver


def current_theme() -> ThemeTokens:
    theme_id = _ACTIVE_THEME_ID() if _ACTIVE_THEME_ID else auto_theme()
    return THEMES.get(theme_id, THEMES["midnight"])


currentTheme = current_theme
