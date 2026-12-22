# Notes for agents working on Drive Tunnel

Read this, then [README.md](README.md), [docs/roadmap.md](docs/roadmap.md) and [docs/security.md](docs/security.md).

## The team

The user owns the product and makes the calls. Grok drafted the first version. Claude Code reworked it for speed and ease of use. Codex reviews. Leave the next agent a clear trail: what you changed, what you tested, and what you did not.

## State on 2026-12-22

- Work is on `speed-and-full-screen-view`, not yet reviewed or merged. Branch from it until it is merged into `main`.
- Next: Codex review, fix the real findings, open the pull request.
- The roadmap features are not built. The reorganizing rules are still needed from the user; do not invent them.

## Rules

- This repository is public. No company names, emails, drive or folder names, or file names from real uploads.
- Never commit client JSON or tokens. Coding and `selftest` need no sign-in. Do not ask the user to sign in on a personal computer.
- Python standard library only.
- Keep it simple for a non-developer: few keys, plain words, a `y` before anything is sent.
- Never delete a user's files or Drive files without an explicit yes, defaulting to No.
- Every Google URL goes through `google_url()`.

## How the code works

Everything is in `drive_tunnel.py`.

- `stream_file` sends one resumable request per file and asks Google how far it got after a failure.
- `Hasher` computes the MD5 from the bytes being sent. On resume it re-reads the part already sent.
- `sync_tree` creates folders first, then uploads files in parallel. `STOP` ends the workers.
- `Uploads` is the queue: one worker thread, saved to `queue.json`. While it runs, `SINK` sends messages and progress to the screen instead of printing.
- `sign_in`, `keep_sign_in` and `sign_out` handle accounts, from the command line and from `s` in the view. `Uploads.frozen` holds the queue while the account changes.
- `Browser` is the full-screen view. `run_picker` is the older `dest` picker, which leads into it.
- A folder dropped into the view arrives as a folder. `sync` uploads only its contents.

## Behavior to know about

- A file with the same name and size on Drive is skipped without comparing contents.
- A same-named file with a different size is overwritten.
- `u`, `q`, `Tab`, search and drag-and-drop share one keyboard handler, so test them together.

## Testing

- `python3 drive_tunnel.py selftest` covers single-file streaming only, including one dropped connection.
- Folder upload, resume and the full-screen view were tested against a local fake Drive that is **not** in the repo. Adding such tests is a good first task.
- In such a test on macOS, a forked process crashed on the system proxy lookup. Setting `no_proxy='*'` avoided it.
- Tested on macOS with Python 3.14 only. Python 3.9, Linux and Windows are untested.

## Working together

- One branch per feature, small pull requests.
- Nothing is merged without a code review of the latest commit. Commits pushed after a review need review too.
- Nearly all code is in one file, so pull before you start and avoid two agents editing it at once.
- Update this file and the docs when behavior changes.

## Handing off between agents

Pass work through this repository, not through copy and paste.

- Write review findings or questions in `docs/reviews/YYYY-MM-DD-agent-name.md`.
- For each finding, give the file and line, what goes wrong, and a suggested fix.
- Commit on your own branch, such as `review/grok`, push it, and tell the user the branch name.
- The repository is public. The user's naming rules contain private names: do not commit them or quote them.
