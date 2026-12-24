# Notes for agents working on Drive Tunnel

Read this, then [README.md](README.md), [docs/roadmap.md](docs/roadmap.md) and [docs/security.md](docs/security.md).

## The team

The user owns the product and makes the calls. Grok drafted the first version. Claude Code reworked it for speed and ease of use. Codex reviews. Leave the next agent a clear trail: what you changed, what you tested, and what you did not.

## State on 2026-12-22

- `main` has the full-screen view, the upload queue and account switching, reviewed by Codex (notes in `docs/reviews/`).
- Branch from `main`.
- Name suggestions: follow [docs/ai-organizer-plan.md](docs/ai-organizer-plan.md). The first version is plain code, no AI. `evidence.py` works out what a folder holds, and `suggestions()` gives each folder its name with and without that. Nothing in the app calls it yet, and it renames nothing. Work goes into the `ai-organizer` branch, and the final test folders stay off this repo.
- The folder organizer is the **ORGANIZE** tab in the full-screen view, and `organize.py` ([docs/organize.md](docs/organize.md)). It renames folders only after a yes. It moves only two things, both undoable: shared logos, music and sound effects into `Shared_MultiEvent_PromotionalAssets`, and disk speed tests into `_NotEventMedia`. Other loose files stay where they are, and it never deletes. `compress.py` makes one stored zip beside each event folder, or beside the folder or file highlighted with `C`, and compares it byte for byte before giving it its name. The word lists stay in the user's own rules file. Do not commit that file or quote its names. Delete-after-yes is still not built.

- On 2026-12-23 the owner changed the direction: the organizer should use common sense on any folder, with event footage as one part of it. `tidy.py` makes the preview (Python first, then Amazon Ergo 1.0 for what is left) and `arrange.py` moves files and puts them back. `A` on the ORGANIZE tab runs both ([docs/organize.md](docs/organize.md)). Test it with made-up names only. Every file `arrange.py` touches must be the one that was previewed, nothing may be replaced, and the way back is saved before the first move. `TEST_DISKS=1` also runs its tests on made-up ExFAT, APFS and Mac OS Extended disks, with an eject before putting back ([docs/drives.md](docs/drives.md)). `tidy.finish` sends names only with `send=True`, which is the person's yes. Ergo picks the groups; `name_events` then builds every folder name inside an event as `Event_Year_City_ContentType_Component`. The owner wants that structure kept. Folders that are there are renamed instead of emptied into new ones: `arrange.rename_originals` puts those renames first in the list of moves, and `tidy.new_name` names the chosen folder itself. In a record, `from` is a path once the renames before it are done, and `at` is where it was on the disk. Do not add more word lists to `evidence.py`; the app does not use it.

## Rules

- This repository is public. No company names, emails, drive or folder names, or file names from real uploads.
- Never commit client JSON or tokens. Coding and `selftest` need no sign-in. Do not ask the user to sign in on a personal computer.
- Python standard library only.
- Keep it simple for a non-developer: few keys, plain words, a `Y` before anything is sent.
- Never delete a user's files or Drive files without an explicit yes, defaulting to No.
- Every Google URL goes through `google_url()`.

## How the code works

The upload code and the Terminal view are in `drive_tunnel.py`.

- The Mac app is SwiftUI in `mac/`, and holds no rules of its own. It starts `desktop.py` with the bundled Python and they talk in JSON lines, one message a line. `Desktop` is a `Browser` without a screen: it runs the same code and turns each screen into a message. Every question has a number, only the answer with that number counts, and a closed window or a lost connection means No. In the window Yes takes a click or Command-Y, never a bare letter, because a question can appear while someone types in a field. So a rule about files or accounts goes in the Python, never in Swift, and is tested in `tests/test_desktop.py`.
- `tests/test_app.py` compiles the app and runs it against the pretend Drive in `tests/fake_drive.py`. `-D SNAPSHOT` builds `mac/Pictures.swift`, which draws the app to picture files without recording the screen. The real app never contains it. Colors reach Swift from `themes.py`: no hex values in `mac/`.

- `stream_file` sends one resumable request per file and asks Google how far it got after a failure.
- `Hasher` computes the MD5 from the bytes being sent. On resume it re-reads the part already sent.
- `sync_tree` creates folders first (`make_folders`, several at once, a level at a time so none is made twice), then uploads files in parallel. `STOP` ends the workers.
- `Uploads` is the queue: one worker thread, saved to `queue.json`. While it runs, `SINK` sends messages and progress to the screen instead of printing.
- `SharedList` keeps the list and the daily count the same on an account's computers. Each writes only its own file in My Drive, found by `appProperties`. `Uploads.items` is this computer's queue; `Uploads.listed()` adds the others for the screen, and nothing from them may enter `items`. It does nothing before the person says yes (`sharing()`), and it is an estimate: two computers can still start uploads at the same moment. `SharedList.busy` is held while the account changes, so one account's list is never written to another.
- `sign_in`, `keep_sign_in` and `sign_out` handle accounts, from the command line and from Account in the view (`/account`, or a click on the email). The choices are `1` switch, `2` sign out, `3` one list on every Mac, `4` unlock code. `Uploads.frozen` holds the queue while the account changes.
- The view reports mouse clicks. `Browser.clicks` maps screen rows to actions, so lines must not wrap.
- `Browser` is the full-screen view. `run_picker` is the older `dest` picker, which leads into it.
- `screen` applies the full-screen palette, through `themed_row`: it fills every row to the edge with real spaces and draws `Keys`, `ANSWERS` and the open tab as buttons, without moving what a click counts. `PALETTES` holds the color roles, and `Browser` previews choices before saving `theme` in the local config. Auto checks the macOS appearance once at startup and falls back to Midnight.
- A folder dropped into the view arrives as a folder. `sync` uploads only its contents.

- `sealed.py` locks the Google connection and the Ergo key into a private installer, and an unlock code opens them (`unlock`, `enter_code`). `installer/master.py` makes the codes and the locked file on the owner's Mac, and `build.sh --sealed` puts it in. `renew` runs at every start and opens a newer locked file with the code in the keychain. Never print a code or a key, and never commit `sealed.json` or the codes list.
- `filetypes.py` is the one list of video, photo, sound and helper file types. `organize.py` and `evidence.py` both use it.
- The first start has three steps: `first_time` (connection file), `sign_in_step`, then `Browser.setup` (upload folder). Each is skipped once its result is saved, so quitting partway continues at the same step. Enter alone never skips the first one.
- Someone who skips a step can finish it by opening GOOGLE DRIVE or UPLOADS: `Browser.finish_setup` leaves the view, runs `set_up`, and comes back.
- `Latest` keeps only the newest message on screen during steps 1 and 2.
- `Browser.ask_to_share` runs after the first upload finishes, never during setup.
- `installer/build.sh` makes the Mac installer ([docs/install.md](docs/install.md)). It compiles `mac/` as the app and brings its own Python. `Drive Tunnel.command` opens the Terminal version from the app's menu. `DRIVE_TUNNEL_APP` marks that copy, and only that copy looks for a newer release (`newer_version`). A new `.py` file must be added to the `cp` line there. `installer/drive-tunnel` starts it from Terminal, through a link in `/usr/local/bin`. `installer/scripts` opens the app after a first install only, and refuses to replace a running copy. The help contact comes from `installer/contact.txt`, which git ignores. Never commit it, and never attach a `-private` installer to a release.

## Behavior to know about

- A file already on Drive is skipped only after its MD5 matches. If it cannot be compared (no checksum, or `--no-verify`), a same-size file is skipped and the screen says it was not checked. Different contents are a `Clash`, even at the same size.
- Replacing from the view takes `Enter` on the queue row, `2` on the choice screen, then `Y` on a second screen. No other key confirms. Keys are shown as capitals and work in either case. The answers have a row of their own, so a file name can never move what a click confirms.
- A same-named file with different contents is never touched without asking (`Clash`): copy, replace or leave. After a failed check, replace is not offered.
- `/` opens the bar on every tab. Plain text filters the list. Commands include `/account`, `/clear`, `/pause-all`, `/resume-all`, `/rules`, `/themes`, `/undo` and `/help`. A `/` followed at once by more text is still a dropped path. `Q` quits, except while that bar is open.
- Every yes/no question goes through `question()` and keeps the title bar: what is going on first, then the question, then `Y  Yes       N  No` on the last row, on screen at any window height. Do not put answers at the top or give them other words.
- The tabs are ORGANIZE, GOOGLE DRIVE and UPLOADS. `S` sorts: naming rules when that file has renames, otherwise Drive Tunnel AI. `A` goes straight to the AI preview. The rename plan asks at the bottom like the AI preview, and a `Y` counts only after the plan was on screen (`plan_shown`). Opening a folder or another tab ends a filter (`close_bar`). On ORGANIZE, `U` uploads and `Z` puts back. `Browser.sending` holds the file or folder while the person picks a place on GOOGLE DRIVE. Nothing is queued, and the upload folder is not saved, before the `Y`. Esc cancels that picker. Sizes are base 1000. Version in `drive_tunnel.py` is 3.0.0. Delete-after-upload is still not built.
- `themes.py` holds the semantic `ThemeTokens` registry (4 core themes and 12 collector themes, all in the picker: keys 1 to 5 choose Auto and the core four, arrows or a click reach the rest), 24-bit truecolor rendering with 256-color fallback (never 16-color ANSI), and the 3-stop upload progress bar gradient. Hex literals live only in `themes.py`. The owner's spec sets every value and its soft text colors are on purpose: never adjust them for contrast. `accent_rule()` blends the accent colors along the lines under the header and over the keys. `with_gradient()` blends the canvas, header, footer and highlighted row of the collector themes, in truecolor only. Auto resolves live to `midnight` in macOS Dark Mode and `daylight` in Light Mode.
- In a window of 80 by 26 or more, `margins()` keeps two columns and a row free around every screen, and the keys go to the bottom. Screens measure with `view_size()`, and `Keyboard` takes the margins off a click, so screens count rows and columns from inside them. A click on a frame drawn for another window size arrives as the key `RESIZED`, which answers nothing and draws again. The title, tabs, `[Theme]` and email share row 1 when they fit, with a line on row 2. Otherwise the tabs are on row 2 (`tabs_row`). Clicking `[Theme]` during a question opens the picker and returns to the question. The theme stays on the computer when the account changes or signs out.
- The keys at the bottom can be clicked. `legend` notes where each one is, `screen` keeps that in `LOCAL.keycaps`, and `Keyboard.next` turns the click into the key, so no screen handles it itself. A click on a key does nothing for `TAP_WAIT` after the keys change, and no click counts for `TAP_WAIT` after a clicked key, so a double click cannot answer the question it opened, a letter does nothing while something is being typed, and `Y` in a key list is never clickable: only the answer row says yes.
- ORGANIZE lists plugged-in disks first. A disk that comes or goes does not move the highlight.
- `choose` takes a yes only when the whole question is on screen. A new Google Drive folder is created only after a yes. `/undo` does what `Z` does: it puts back the last thing done to the highlighted folder, AI sorting or new names.
- `U`, `Q`, `Tab`, search and drag-and-drop share one keyboard handler, so test them together.

## Testing

Run all three before asking for a review. None needs a Google account.

- `python3 drive_tunnel.py selftest`: streaming one file, including a dropped connection.
- `python3 -m unittest discover tests`: the rules that protect files and accounts. Seconds.
- `no_proxy='*' python3 tests/end_to_end.py`: the whole program against a fake Drive, driven through a terminal. A few minutes. `no_proxy` avoids a macOS crash in forked processes.
- Add a test with every behavior change.
- Tested on macOS with Python 3.9 and 3.14. Run both before merging. Linux and Windows are untested.

## Working together

- One branch per feature, small pull requests.
- Nothing is merged without a code review of the latest commit. Commits pushed after a review need review too.
- One model writes, a different one reviews. Post the findings on the pull request.
- Fix serious findings and have them reviewed again. Note minor ones for later.
- Tell the user before running an outside review tool from the terminal.
- Nearly all code is in one file, so pull before you start and avoid two agents editing it at once.
- Update this file and the docs when behavior changes.

## Handing off between agents

Pass work through this repository, not through copy and paste.

- Write review findings or questions in `docs/reviews/YYYY-MM-DD-agent-name.md`.
- For each finding, give the file and line, what goes wrong, and a suggested fix.
- Commit on your own branch, such as `review/grok`, push it, and tell the user the branch name.
- The repository is public. The user's naming rules contain private names: do not commit them or quote them.
