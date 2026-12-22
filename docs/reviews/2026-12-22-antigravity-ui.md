# Review of organizer tab

Reviewed by Antigravity (Gemini) on 2026-12-22.
Branch: `organizer` at `633b2c6`.
Code under review: `fb2ce55` and `633b2c6`.
Not a product change. Findings only.

## Follow-up

Issues 1–3 were fixed after this review. `rawfootage` stays on the folder after a rename. `q` quits from Organize, and Esc clears a half-received drop. A bad rules file or an unreadable folder shows a message. Suggestions 4–6 are still open.

## Summary

`python3 -m unittest tests.test_organize tests.test_rules` passes (57 tests). Earlier blockers 1–7 from `docs/reviews/2026-12-22-antigravity.md` are fixed in `fb2ce55`: `hide()` now uses `os.lchflags` so renamed folders stay visible in Finder, `apply_plan` records each rename immediately and cleans up on rollback, duplicate sibling rename targets and case-only renames are skipped, directory symlinks are ignored and an existing undo file blocks a second apply, `CARD_NAME` no longer matches 4-digit years, mixed-media subfolders keep the parent untyped, and `.zip.partial` files are no longer deleted. Issue 8 is only partially fixed: multi-event/multi-city detection and filtering `KIND_LABELS` out of `components` work, but `RawFootage` is still unrecognized by `kind_word`, causing a regression on every `..._RawFootage` folder. In the new Organize tab (`633b2c6`), the rules file stays out of git (`APP_DIR / "organize_rules.json"` mode `0600` and `.gitignore`), no user files or folders are deleted, both Rename and Undo wait for an explicit `y` or click on Yes (defaulting to No), and uploads stay closed when there is no Google sign-in. Three bugs block merging: `RawFootage` folders are immediately proposed for stripping after rename, `q` and partial `"piece"` drops break on the Organize tab, and malformed rules JSON or unreadable subfolders raise uncaught exceptions.

## Issues

### Issue 1 -- Severity: bug
- File: organize.py:24
- Description: Leftover gap from Issue 8 in `docs/reviews/2026-12-22-antigravity.md`: `fb2ce55` filtered `KIND_LABELS = {"RawFootage", "Edited"}` out of `components` (`organize.py:167`), but `RAW_WORDS` (`("rushes", "footage", "original", "raw")`) still does not include `"rawfootage"`. Because `kind_word` (`organize.py:122-130`) uses alphanumeric word boundaries, neither `"raw"` nor `"footage"` matches `"RawFootage"`. As a result, after `apply_plan` renames `Northstar 2024 Baycity footage` to `Northstar_2024_Baycity_Video_RawFootage`, the next `build_plan` proposes renaming it again to `Northstar_2024_Baycity_Video` (stripping `_RawFootage`). In the Organize tab, `organize_apply` calls `self.use_disk(self.disk, keep_note=True)` (`drive_tunnel.py:2516`) right after renaming, so the screen immediately shows the just-renamed folder as still needing a rename and keeps **Rename these folders** clickable.
- Suggestion: Add `"rawfootage"` to `RAW_WORDS` in `organize.py:24`. Add tests asserting that `build_plan` after `apply_plan` marks `Northstar_2024_Baycity_Video_RawFootage` as `"keep"` (0 renames ready) and that `browser.plan` in `test_clicking_a_drive_plans_and_rename_is_a_click` has no remaining renames after clicking Rename.
- Status: open

### Issue 2 -- Severity: bug
- File: drive_tunnel.py:2844
- Description: Two input bugs affect the Organize tab. First, the quit check `value == "q" and not self.typed and (self.ready or not self.search)` (`drive_tunnel.py:2844`) does not check `self.organizing`: if a user typed a search filter on the Folders tab and then clicked **ORGANIZE**, pressing `q` is silently ignored and cannot quit the window. Second, when a drag-and-drop arrives as a non-bracketed `"piece"` that does not yet resolve to an existing path, `organize_receive` (`drive_tunnel.py:2470`) appends it to `self.typed`, but `draw_organize` never displays `self.typed`, `ESC`/`LEFT` (`drive_tunnel.py:2858-2860`) never clears `self.typed`, `q` stops quitting (`not self.typed` is `False`), and every later `"piece"` drop is concatenated onto the stuck buffer.
- Suggestion: Include `self.organizing` in the quit condition (or clear `self.search` when switching tabs), clear `self.typed = ""` on `ESC`/`LEFT` in the Organize handler, and either display/handle `self.typed` on Organize the same way as on Queue or reset it on failed non-matching input.
- Status: open

### Issue 3 -- Severity: bug
- File: drive_tunnel.py:2375
- Description: Uncaught exceptions in the Organize flow crash Drive Tunnel or trap the screen. `draw_organize` (`drive_tunnel.py:2375`) and `use_disk` (`drive_tunnel.py:2426`) call `load_organize_rules()` catching only `SystemExit`, and `organize.load_rules` (`organize.py:34-37`) does not check `isinstance(raw, dict)` or catch `json.JSONDecodeError`/`OSError`. A malformed `organize_rules.json` (or dropping a non-object `.json` file such as `[]` into `import_rules_file` at `drive_tunnel.py:2447`) raises `json.JSONDecodeError` or `AttributeError`, neither of which is caught by `Browser.run()`, crashing the program. Separately, `organize.file_kinds` (`organize.py:149`) calls `os.listdir(directory)` without catching `OSError`, and `use_disk` (`drive_tunnel.py:2435`) catches only `SystemExit`; any unreadable subfolder on an external drive raises `PermissionError` out of `use_disk` into `Browser.run()`'s error trap.
- Suggestion: In `organize.load_rules`, catch `(OSError, json.JSONDecodeError)` and verify `isinstance(raw, dict)`, raising `SystemExit` with a plain message. In `organize.file_kinds`, catch `OSError` around `os.listdir` and return `kinds` (matching `os.walk`). In `use_disk`, catch `(SystemExit, OSError)` and show the error in `self.note`.
- Status: open

### Issue 4 -- Severity: suggestion
- File: drive_tunnel.py:2380
- Description: Several lines in `draw_organize` that sit above or below clickable rows are not bounded to terminal `width`: line 2380 (`"Drop your naming-steps text file here once. It stays on this computer."`, 70 chars), line 2392 (`"  No external drive is plugged in. You can still drop a folder."`, 63 chars), and line 2417 (73 chars). While `command_start` sends `\033[?7l` to disable auto-wrap, terminals that ignore `\033[?7l` will wrap lines 2380 and 2392 on widths under 70 columns and shift every `self.clicks` row below them; wide Unicode characters or a newline in a disk/folder name can also shift rows despite `[:width]`. In addition, when terminal height is short or many volumes are mounted, `window = max(3, height - len(lines) - 8)` (`drive_tunnel.py:2398`) can push **Rename these folders** (`drive_tunnel.py:2410`) and **Put the old names back** (`drive_tunnel.py:2413`) past `height`, where `screen()` clips them off-screen with no keyboard alternative.
- Suggestion: Truncate or `wrap()` the static prompt lines (before recording `self.clicks`), strip/replace newlines and clip by `columns()` for disk and plan rows, and reduce `window` (down to `1` if needed) so the Rename and Undo action rows stay within `height`.
- Status: open

### Issue 5 -- Severity: suggestion
- File: drive_tunnel.py:2277
- Description: Three small signed-out and keyboard rough edges on the Organize tab. First, when `self.account` is `"not signed in"`, the header (`drive_tunnel.py:2277`) prints `Signed in as not signed in`. Second, `command_start` (`drive_tunnel.py:3011-3016`) only opens Organize without sign-in when `"client_id"` is absent from `config.json`; a computer that previously signed in and then ran `logout` still has `client_id` saved, so opening Drive Tunnel blocks on the browser sign-in prompt instead of opening Organize as `docs/organize.md` states. Third, when signed in, `Tab` toggles only between Folders and Queue (`drive_tunnel.py:2862`), leaving no keyboard path to reach Organize (and no `uploads.frozen = True` defense-in-depth when `auth is None` at `drive_tunnel.py:3046`).
- Suggestion: Render `"Not signed in"` in the header when `not self.uploads_open`, allow opening Organize without signing in when logged out with a saved `client_id`, cycle or add a key to reach Organize when signed in, and avoid starting `uploads.thread` (or set `uploads.frozen = True`) when `auth is None`.
- Status: open

### Issue 6 -- Severity: suggestion
- File: organize.py:279
- Description: `settle_targets` (`organize.py:279-301`) only checks `action == "rename"` rows against each other, not against sibling `keep` folders or other entries already on disk. If a drive has both `Northstar_2024_Baycity` (`keep`) and `Northstar 2024 Baycity` (`rename -> Northstar_2024_Baycity`), `build_plan` still marks the second folder ready to rename, and `preflight` (`organize.py:398-399`) then aborts the entire drive at apply time—blocking unrelated valid renames. Similarly, `preflight` checks `target.exists()` without `target.is_symlink()`, so a dangling symlink at `target` is only caught during rename and rollback.
- Suggestion: In `settle_targets` (passing `root`), mark any `rename` whose target name already exists case-insensitively in `source.parent` (including `keep` folders, files, or symlinks) as `needs-decision`, and check `target.exists() or target.is_symlink()` in `preflight`.
- Status: open
