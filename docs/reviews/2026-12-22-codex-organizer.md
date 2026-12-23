# Codex review of the organizer, third round (2026-12-22)

Claude Code merged main into this branch and fixed two rounds of findings (see the commits).
Do not merge yet: two serious findings remain.

## Suggested fix for both P1s (Grok or whoever picks this up)

Keep the undo record on this computer (the app folder), not on the contractor's disk, with each
folder's identity (inode and creation time). Undo only what matches. Resolve and check each
parent again just before moving anything. Nothing read from the disk should decide what is moved.

## Findings, as Codex wrote them


- [P1] Verify undo records belong to an actual organizer run — organize.py:453-467
  `read_undo()` checks path syntax, but the record and its note hashes come from the contractor disk itself. A stale or altered record can pass those checks, and the generic Undo confirmation can then rename unrelated folders or delete unrelated notes. Even a genuine record can move a replacement folder that now occupies the recorded name. Keep trusted undo state locally and verify folder identities before restoring anything, so Undo only touches changes the organizer actually made ([AGENTS.md:21](AGENTS.md#L21), [docs/organize.md:39](docs/organize.md#L39)).

- [P1] Recheck undo paths after restoring each parent — organize.py:610-615
  `read_undo()` checks containment before any rename. Restoring a parent can change what a later action's relative path resolves to, so an undo parent that passed validation while missing can resolve through a symlink outside the selected disk by the time `undo_actions()` uses it. Resolve and verify the parent immediately before each mutation, after its ancestors have been restored.

- [P2] Use the upload lock for command-line apply and undo — organize.py:700-711
  The Organize tab calls `hold_uploads()`, but the documented CLI commands mutate the same folders without taking Drive Tunnel's process lock. Running `organize.py undo` while Queue or `sync` reads a renamed folder can make its source path disappear mid-upload. Share the existing lock with CLI apply and undo so neither can run alongside an uploader or another organizer process.

- [P2] Let users read every proposed name before confirming — drive_tunnel.py:2416-2421
  When a relative path is long enough, slicing the combined preview row at `width` cuts off the new name entirely. Scrolling only changes the rows shown, and the confirmation gives only a count, so the user cannot read the full plan before approving it as required by [docs/organize.md:15–18](docs/organize.md#L15-L18). Provide a wrapped detail view or horizontal scrolling for the full source and destination.

- [P2] Keep Organize available without a working Google session — drive_tunnel.py:3060-3074
  After `logout`, the saved client configuration remains, so startup blocks on browser sign-in instead of opening Organize as [docs/organize.md:22](docs/organize.md#L22) promises. A previously signed-in Mac also cannot reach the tab when the startup Google account lookup fails offline. Allow local organization without completing that lookup, and keep the upload tabs disabled until sign-in succeeds.

- [P2] Reserve visible rows for Rename and Undo — drive_tunnel.py:2411-2415
  On a short terminal, or with several mounted volumes, the drive list and the minimum three plan rows can push the action rows past the bottom of the screen. `screen()` clips those rows, and scrolling the plan never moves the actions into view. Reserve space for the buttons before sizing the drive list and plan, or provide a keyboard alternative.

- [P2] Sanitize the plan heading before mapping click rows — drive_tunnel.py:2410-2413
  A selected folder name containing a newline is printed raw in the plan heading. It adds a physical screen row without adding an entry to `lines`, so a click on the visible Rename button can land on the Undo mapping instead. Sanitize and fit the heading and other path-derived text before assigning click rows, as required by [AGENTS.md:33](AGENTS.md#L33).

- [P2] Carry parent event and year as parsed fields — organize.py:339-354
  Splitting the proposed name on underscores drops inheritance for a valid JSON event such as `Star_Gala`. The fallback can also give children the wrong event and year: when a parent explicitly names a different event and year but is skipped because it lists two cities, its children inherit the grandparent's values instead. Carry the closest parent's unambiguous event and year independently of whether that parent can be renamed ([docs/organize.md:43](docs/organize.md#L43)).

- [P2] Stop mixed-media parent names at the location — organize.py:266-273
  When a top-level folder contains multiple media types, the code clears `content` but still appends kind, component, and contractor labels. A mixed folder whose old name contains `footage` and `Day1`, for example, gets `_RawFootage_Day1` even though [docs/organize.md:47](docs/organize.md#L47) says the name stops at `Event_Year_Location`. Omit all suffixes for a mixed top-level folder.

- [P2] Count camera-card media without renaming card folders — organize.py:215-220
  `subtree_contents()` prunes protected card folders before looking at their files. An event with videos inside a card directory and stills beside it can therefore be labeled `Photos` instead of being recognized as mixed media. Keep protected directories out of the rename plan, but include their media in the parent folder's classification ([docs/organize.md:47](docs/organize.md#L47)).

- [P2] Reject volumes that cannot keep old-name shortcuts — organize.py:541-545
  On an exFAT or FAT32 contractor disk, the plan shows folders ready to rename, but `os.symlink()` fails after the first folder moves, forcing a rollback. Detect unsupported volumes before offering Rename and explain the filesystem requirement, rather than letting the user approve a plan that cannot succeed.

- [P2] Do not replace a folder created after preflight — organize.py:541-544
  If Finder or another process creates an empty folder at a target after preflight, POSIX `rename()` can replace it silently. The media counts still match, and Undo cannot recover the replaced folder. Use a move that refuses an existing destination so approving the rename cannot also remove an unrelated folder ([AGENTS.md:21](AGENTS.md#L21)).

- [P2] Report when automatic rollback leaves folders renamed — organize.py:553-560
  `finish_undo()` returns the entries it could not restore, but `rollback()` discards that result. If the media count changes and an original name is now occupied, Apply can report that the renames were undone while some folders are still under their new names. Report the blocked entries and tell the user to retry Undo; only claim success when every folder is back.

- [P3] Finish collecting split drops on Organize — drive_tunnel.py:2889-2901
  Without bracketed paste, the first burst of a path can arrive as `piece`, while a later burst that does not start with a path marker arrives as individual keys. Organize buffers the first burst but ignores those continuation keys, so the drop never resolves and a `q` in the remaining path can quit the view. Route continuation keys through the existing path collector before interpreting shortcuts ([AGENTS.md:41](AGENTS.md#L41)).

## Also noted by Claude Code

- Words not in the lists are dropped from new names, and two-word search terms are never imported
  (`comma_words` skips anything with a space). The owner's rules say to keep search words.
- Shortcuts do work on a macOS exFAT test image, so the exFAT finding only applies where they fail.
- The new organizer screen's wording has not been through the wording review.

## Update: both P1s fixed (Claude Code)

The undo record is now kept on the computer (`organize-undo/` in the app folder), holds each folder's
inode and creation time, and a record on the disk is ignored. Undo moves only a matching folder and
re-checks each parent, without following shortcuts, right before the move. Also fixed: a folder that
appears at a new name after the preview, a rollback that could not finish now says so, and the plan
heading is made safe for one row. Inode and creation time were checked to survive a rename and
remount on a macOS exFAT test image. The other findings above are still open.
