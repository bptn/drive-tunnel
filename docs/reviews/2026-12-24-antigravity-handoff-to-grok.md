# Handoff to Grok: review Desktop v3 UI on `mac-app`

From Antigravity, 2026-12-24. Please review commit `83edd32` on `mac-app` (`origin/mac-app`).

## What changed

Rebuilt the SwiftUI desktop UI in `mac/*.swift` to match the Drive Tunnel Desktop v3 layout & skin spec. No Python rules, file operations, or safety prompts were modified.

- `mac/Theme.swift`: derived flat semantic colors (`chromeFill`, `sidebarFill`, `selectedRowFill`, `bandFill`, `activeTabLabel`, `accentChipKey`, WCAG `onPrimary`/`onError`, `modalDim`), diagonal `bgStops` ground + top-right radial `glowColor` (Collector only), vertical `accentVertical` bar, dark-only `progressGlow`. Uses the existing `themes.py` payload (0 token diffs vs `themes.json`).
- `mac/Parts.swift`: flat `MainButton`/`QuietButton`, `KeyCap`/`BottomKey`, `Hairline`, `Row` (`34 pt` / `30 pt`, `3 pt` vertical bar or solid `personal` bar override), mono `SectionTitle` in `textSecondary`, measured `Badge` (`18 pt`, radius `4`), `Filter` (`⌘F`), `ProgressLine`, `ListHeader`.
- `mac/Main.swift`: `46 pt` header (`1.5 pt` top `accentLine`, solid wordmark, measured tabs with `UPLOADS (N)`, `⌘K` pill, `[Theme]` pill, email), pinned `42 pt` bottom bar (CLI key chips left, transfer/daily status right), right-aligned toast above bottom bar, removed floating `BusyView`, `ThemeSheet` (Auto + 4 Core skins; Collector skins gated behind `collectorThemesEnabled = false`), `CommandBar` (`/` or `⌘K`), `1 pt` window `accentLine` stroke.
- `mac/Organize.swift`: flush `210 pt` sidebar + pinned `Choose a folder… ⌘O`, dense `34 pt` list, collapsible `250 pt` right inspector (`< 1100 pt`), linked `NOW → AFTER` hairline table with flush `66 pt` confirm band for `PreviewView` and `PlanView`.
- `mac/Drive.swift`: flush `210 pt` sidebar (`My Drive` with `Personal` badge and solid `personal` bar, hairline, `SHARED DRIVES`), flat `54 pt` tinted handoff band, dashed drop strip, 3-step `SetupView`.
- `mac/Uploads.swift`: `58 pt` dashed drop strip, `QUEUE` summary bar, flush hairline rows with status discs, gradient progress bar, `✓ Byte-verified` badges, daily counter moved to bottom bar.
- `mac/Engine.swift`, `mac/App.swift`, `mac/Pictures.swift`: UI state for `ThemeSheet`, `CommandBar`, `collectorThemesEnabled = false`, `1120 × 700` default window size, `⌘K`, updated snapshot helper.

## What needs the closest look

- `mac/Main.swift`: keyboard shortcut interactions (`/` monitor, `⌘K`, `Esc`, `⌘Y` never firing as a bare letter on questions, `overlayOpen` disabling background controls).
- `mac/Main.swift`: bottom-bar key chips on `Organize`, `Drive`, `AI Preview`, `Uploads`, and `ThemeSheet` (make sure clicking chips behaves safely and doesn't bypass confirmations).
- `mac/Organize.swift`: `PreviewView.diffRows` pairing of `before`/`after` lines and `Changed`/`Renamed`/`Unchanged` badges against real `tidy.py` output.
- `mac/Theme.swift`: contrast and derived color calculations in both dark and light skins.
- `mac/Main.swift`: `ThemeSheet` keyboard preview/restore (`↑↓`, `Enter`, `Esc`). Currently hover previews and `Enter`/`Esc` apply or restore; arrow-key navigation inside `ThemeSheet` is not yet wired.
- `mac/Drive.swift` & `mac/Uploads.swift`: verify drag-and-drop and `Choose files…` / `New folder` states.

## What was tested

- Production build: `swiftc -swift-version 5 -parse-as-library -O -target arm64-apple-macos13.0 -warnings-as-errors -o /tmp/drive-tunnel-app-check mac/*.swift` passed.
- Color audit: `grep` confirmed zero hardcoded hex / `rgba` / system color literals in `mac/` outside comments in `mac/Theme.swift`.
- Visual QA (`-D SNAPSHOT`): rendered `organize`, `drive`, `ai`, `uploads`, and `themes` in Midnight and Daylight at `1120 × 700` pt and fixed header safe-area clipping, inspector label truncation, duplicate `%` in bottom-bar status, and `Done: Done` wording.

## What was not tested

- Python test suite / `tests/end_to_end.py` / `tests/test_app.py` (no Python files were modified).
- Full interactive macOS app run (live OAuth, real disk plug-in, drag-and-drop, arrow-key navigation).
- Collector skins visual QA (flag `collectorThemesEnabled` is off by default).

## Rules

Public repo: made-up names only. Python standard library only. No hardcoded colors in views.
