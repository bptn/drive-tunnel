# Review of organizer

Reviewed by Antigravity (Gemini) on 2026-12-22.
Branch: `organizer` at `e841e70`.
Code under review: `d868a6c` and `e841e70`.
Not a product change. Findings only.

## Follow-up

Issues 1–8 were fixed after this review. The "other files" count no longer includes MOV, MXF, and MP4. A note file is deleted on undo only when that folder is actually restored. Suggestions 10 and 11 are otherwise still open.

## Summary

`python3 -m unittest tests.test_organize -v` passes (9 tests). No private names, client JSON, or tokens appear anywhere in `d868a6c` or `e841e70`. `plan` does not rename or delete user folders or footage (it writes only `.drive-tunnel-organize-plan.json`), and both `apply` and `undo` wait for `y` (defaulting to No and refusing non-TTY input without `--yes`). However, several serious bugs block merging: on macOS `hide()` follows symlinks and hides every renamed folder in Finder (leaving it hidden even after `undo`), `apply_plan` rollback misses an in-progress rename and leaves stale undo files, sibling target collisions and case-only renames are unhandled, `walk_dirs` treats old-name symlinks as real folders on subsequent runs, `CARD_NAME` silently skips year-named folders like `2024`, mixed-media detection can mislabel a top-level folder, `.zip.partial` deletion is undocumented and irreversible before the media-count check, and `boundary_find` silently picks one event or drops components on multi-match names.

## Issues

### Issue 1 -- Severity: bug
- File: organize.py:330
- Description: `hide(path)` uses `os.chflags(path, os.stat(path, follow_symlinks=False).st_flags | flag)` on macOS. Unlike `os.lchflags`, `os.chflags` follows symlinks, so `hide(shortcut)` at line 362 sets `UF_HIDDEN` on `target` (the newly renamed folder) instead of on `shortcut` (the old-name symlink), and clobbers `target`'s existing flags with the symlink's flags. In Finder, every renamed folder disappears while the old-name symlink remains visible. Because `undo_actions` never clears `UF_HIDDEN`, the user's original folder stays hidden in Finder even after `undo`.
- Suggestion: Use `os.lchflags(path, os.stat(path, follow_symlinks=False).st_flags | flag)` (or `os.chflags(path, ..., follow_symlinks=False)`). Add a macOS test asserting `UF_HIDDEN` is set on `shortcut` and not set on `new_folder`.
- Status: open

### Issue 2 -- Severity: bug
- File: organize.py:359
- Description: Inside `apply_plan`, `source.rename(target)` (line 359), `os.symlink` (line 361), and `readme.write_text` (line 367) all run before `done.append(...)` (line 368). If `os.symlink` fails (for example on an exFAT drive or a case-only collision) or `readme.write_text` fails, the current rename and shortcut are not in `done`, so `except Exception:` (line 390) never rolls them back. If a child folder was already renamed in an earlier iteration and recorded under the parent's old path, a failed `os.symlink` on the parent leaves `root / old_parent` missing so `undo_actions` silently fails to restore the child as well. In addition, neither the media-count rollback (lines 384-388) nor `except Exception:` (lines 390-392) removes the `.drive-tunnel-organize-undo.json` written at line 376, and `except Exception:` does not remove `root_readme` if it was already written.
- Suggestion: Append the rename entry to `done` immediately after `source.rename(target)` (and update its `"readme"` field once written) so every partial step is rolled back on error. In both rollback paths, unlink `root_readme` if created and remove `root / UNDO_NAME` once rollback completes.
- Status: open

### Issue 3 -- Severity: bug
- File: organize.py:347
- Description: Neither `build_plan` nor `apply_plan`'s pre-check (lines 347-352) checks for two sibling folders resolving to the same `new_name` (for example two unnamed video subfolders under the same event both becoming `Northstar_2024_Video`, or `Music` and `Sound Effects` both becoming `Shared_Audio_Music`). Pre-check passes, the first rename runs, and the second fails mid-apply with `OSError` (or could replace an empty target directory on POSIX). Similarly, on case-insensitive macOS filesystems (APFS/exFAT), a case-only rename such as `northstar_2024_baycity` -> `Northstar_2024_Baycity` fails `(source.parent / item["new_name"]).exists()` at line 351, and `os.symlink(new_name, old_name)` could not coexist with `target` under the same case-folded name.
- Suggestion: Detect sibling target collisions (case-insensitively) in `build_plan` and mark colliding rows `needs-decision`. In `apply_plan`'s pre-check, reject duplicate targets in the same parent and reject or explicitly handle case-only renames on case-insensitive volumes.
- Status: open

### Issue 4 -- Severity: bug
- File: organize.py:156
- Description: `walk_dirs` does not skip directory symlinks (`os.walk` includes them in `dirnames`), and `apply_plan` only checks `source.is_dir()` (line 349), which is `True` for a symlink to a directory. Because `apply` leaves hidden non-dot symlinks at every old folder name, running `plan` again on an organized disk treats every old-name shortcut as a folder to rename, causing `apply` to fail with `already exists`. If the disk has a pre-existing directory symlink (or rules change to a new name), `apply_plan` renames the symlink itself, chains another symlink to it, and writes `*_README.txt` through the symlink—potentially outside `root`. Also, `save_undo` (line 413) overwrites any existing `.drive-tunnel-organize-undo.json`, losing undo history if a second `apply` succeeds.
- Suggestion: Skip `path.is_symlink()` in `walk_dirs`, `subtree_contents`, and `content_from_files`, and reject `source.is_symlink()` in `apply_plan`. Refuse to overwrite an existing `UNDO_NAME` (or record multiple runs) so an earlier `apply` cannot lose its undo record.
- Status: open

### Issue 5 -- Severity: bug
- File: organize.py:21
- Description: `CARD_NAME = re.compile(r"^\d{3}[_A-Z0-9]+$")` matches any 4-digit year, 8-digit date, or uppercase year-prefixed folder name (`2024`, `2025`, `20240512`, `2024_NORTHSTAR`, `2024_DAY1`) because `\d{3}` consumes the first three digits and `[_A-Z0-9]+` consumes the fourth digit and remainder. `protected()` returns `True` for these folders, so `walk_dirs` silently skips them and their entire subtrees (without even listing them as `skip`), and `content_from_files`/`subtree_contents` ignore all media inside them.
- Suggestion: Require the character after the 3-digit prefix not to be a digit (for example `re.compile(r"^\d{3}[_A-Z][_A-Z0-9]*$")`), or scope `CARD_NAME` to camera card subtrees, and add tests for year-prefixed folders like `2024` and `2024_NORTHSTAR`.
- Status: open

### Issue 6 -- Severity: bug
- File: organize.py:171
- Description: `content_from_files` (lines 123-137) returns `None` whenever a directory contains more than one media kind, and `subtree_contents` (lines 171-184) ignores `None`. If a top-level event folder contains one subfolder with mixed media (e.g. `Day1` with both `.MOV` and `.JPG`) and another subfolder with only video (`Day2` with `.mp4`), `subtree_contents` returns `{"Video"}` and `own_files` returns `None`, so `propose` (lines 206-214) labels the mixed-media top-level folder `_Video` instead of stopping at `Event_Year_Location`. Likewise, if a top-level folder named `Northstar 2024 Baycity Video` directly contains both `.MOV` and `.JPG` with no subfolders, `below` is empty and `Video` is not cleared.
- Suggestion: Replace or back `content_from_files` with a helper returning the full set of media kinds found in a subtree, and union folder-name content tags with all file kinds in `propose` before checking `len(below) > 1`.
- Status: open

### Issue 7 -- Severity: bug
- File: organize.py:377
- Description: `apply_plan` permanently deletes `*.zip.partial` files found by `build_plan` (lines 270-273). This contradicts `organize.py:501` (`"Deletes nothing."`), `AGENTS.md:13` (`"it does not zip or delete"`), and `docs/organize.md` (which never mentions removing `.zip.partial` files). In addition, `build_plan` walks `.Trashes` and protected folders when finding partials, `command_apply` (line 480) only prompts `Rename N folders? [y/N]` without mentioning file deletions (even prompting `Rename 0 folders?` when only partials exist), and deletion runs before `after = count_media(root)` (line 383), so a media-count rollback cannot restore deleted partials.
- Suggestion: Remove `.zip.partial` deletion from the organizer until the zip feature is built, or else document it in `docs/organize.md` and `build_parser`, skip `.Trashes`/protected dirs and symlinks, state the deletion count in the confirmation prompt, and delete partials only after the post-rename media-count check passes.
- Status: open

### Issue 8 -- Severity: bug
- File: organize.py:99
- Description: `boundary_find` picks the longest matching word and only returns `None` on an exact length tie. On a multi-event folder such as `"Northstar and Harbor 2024"`, `"Northstar"` (len 9) silently beats `"Harbor"` (len 6) instead of producing `needs-decision` (unlike multiple years at line 190). Separately, `organize_rules.example.json:5` includes `"RawFootage"` and `"Edited"` in `components`: for `"Northstar 2024 Baycity Edited Day1"`, `kind_word` returns `"Edited"` and `boundary_find` on `components` also picks `"Edited"` (len 6) over `"Day1"` (len 4), and line 226 skips `facts["component"]` because `"Edited"` is already in `parts`—silently dropping `"Day1"`. Similarly, `"RawFootage"` (len 10) in `components` drops `"Mainstage"` (len 9).
- Suggestion: Treat multiple non-substring matches in `events` (and `locations`) as `needs-decision`. Remove `"RawFootage"` and `"Edited"` from `components` in `organize_rules.example.json` (and filter kind words out of `components` in `propose`, recognizing `"RawFootage"` in `kind_word`).
- Status: open

### Issue 9 -- Severity: suggestion
- File: organize.py:280
- Description: `render()` prints `f"{plan['counts']['files']} other files."`, but `count_media` (line 85) increments `counts["files"]` for every file including `.mov`, `.mxf`, and `.mp4`. A drive with 1 MOV and no other files prints `Media before: 1 MOV, 0 MXF, 0 MP4, 1 other files.`
- Suggestion: Only increment `counts["files"]` when `ext not in MEDIA`, or change the label to `total files`.
- Status: open

### Issue 10 -- Severity: suggestion
- File: organize.py:231
- Description: `propose` sets `note = "Event and year come from the parent."` whenever `not facts["event"] or not facts["year"]`. For a top-level folder that has an event and city but no year (e.g. `"Northstar Baycity"`), `"LocationUnconfirmed"` is not in `parts`, so the note falsely says `"Event and year come from the parent."` even though there is no parent and `YearUnconfirmed` was used. Separately, `build_plan` (lines 261-269) extracts inherited `event` and `year` by splitting `new_name` on `"_"`, which breaks if an event name contains an underscore (and neither `load_rules` nor `apply_plan` rejects `/` or `..` in `new_name`). Also `docs/organize.md:25` says skipped folders are listed as `"needs a decision"`, whereas `render()` prints `skip`.
- Suggestion: Base the note on whether `event` or `year` actually came from `inherited` vs `YearUnconfirmed`/`LocationUnconfirmed`. Return the resolved `event` and `year` from `propose` instead of re-parsing `new_name.split("_")`, reject path separators in `new_name`, and align `docs/organize.md:25` with the `skip` output.
- Status: open

### Issue 11 -- Severity: suggestion
- File: organize.py:420
- Description: `undo_actions` deletes the folder's `*_README.txt` (line 432) even if `old_path` exists as a real folder/file (not a symlink) and the rename back at line 433 is skipped. `command_undo` (lines 492-497) then deletes `.drive-tunnel-organize-undo.json` and prints `"Folders restored."` even when folders were not restored. In addition, `tests/test_organize.py` calls `apply_plan` and `undo_actions` directly and does not cover `confirm()` (`y`/`N`/non-TTY), `command_undo` removing both README files, nested parent+child undo, or media-count mismatch rollback.
- Suggestion: Verify `new_path.is_dir()` and `not old_path.exists()` (after unlinking a symlink at `old_path`) before deleting `readme`, report any entry that could not be restored, and keep `UNDO_NAME` on disk if any action fails. Add tests for confirmation prompts, `command_undo`, nested rename+undo, and media-count rollback.
- Status: open
