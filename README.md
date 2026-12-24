# Drive Tunnel

A Mac app and command-line tool that signs in to Google Drive once, then streams files from any disk straight into one chosen folder in My Drive or a shared drive.

Large uploads never get copied onto the computer's internal drive first. A half-finished upload can be continued by running the same command again. The upload folder is chosen with the keyboard and saved until you change it.

This is the tool for a repeated job: a contractor drive comes back, the files are named and checked, and the copies that marketing needs have to land in a specific Google Drive shared-drive folder without a browser tab dying at hour three.

## What it does

- Signs in with OAuth 2.0 and keeps that sign-in on the computer.
- Opens a keyboard browser for My Drive and your shared drives: up and down to move, Enter to open, Escape to go back, `/` to search, `U` to upload to the folder you are in.
- Remembers that folder. Changing it is the same command again.
- Uploads one file, or a whole folder tree, by reading the source disk and streaming it to Google. A folder upload sends four files at once.
- Skips a file that is already on Drive with the same contents.
- Continues a file if the network drops.
- Checks that the copy in Drive matches your original after a file finishes.
- Does not delete anything on Drive.

## What it does not do

It is not a VPN, and it does not mount Drive as a disk. "Tunnel" here means the bytes go from the source file to Google without a second full copy on the internal disk. The sign-in persists. The files stay on the external drive until you unplug it.

The Google Drive website and the Drive desktop app are a poor fit for this job. The website throws away a failed multi-hour upload. The desktop app copies the file onto the internal disk first, which fails when that disk is too small.

## How sign-in works

OAuth 2.0 for desktop apps, with PKCE. `auth` takes the Desktop client JSON from the organization's Google Cloud project and opens the browser. Google sends the reply to a temporary address on this computer. The client details and a refresh token are saved in a folder only your user can read, so later runs do not ask again. Each person signs in as themselves and gets only their own Drive access.

## Documentation

- [History and roadmap](docs/roadmap.md): what changed, team use, and what is planned.
- [Install on a Mac](docs/install.md) is for everyone who uses it: a normal installer, no commands.
- [Setup on the work computer](docs/setup.md) is the step-by-step, with why each step exists.
- [Security](docs/security.md) is what the tool protects and what it cannot.
- [Resume notes](docs/resume.md) is a project blurb and bullets with no employer material in them.

## The Mac app

[Install it](docs/install.md) and open Drive Tunnel from Applications. It has three tabs:

- **ORGANIZE**: open a disk or folder and click **Sort**. You see the new layout beside the old one, and nothing moves before you click **Yes**. **Put back** undoes it, **Compress** makes a checked zip, and **Upload** sends it.
- **GOOGLE DRIVE**: open the folder you want and drag files in.
- **UPLOADS**: progress, pause, retry, and anything that needs an answer.

The palette beside your email changes the theme. Everything it does follows the same rules as the Terminal version below, and the two share one sign-in and one uploads list.

## Use the Terminal version

On a Mac that is already signed in ([setup](docs/setup.md), once), double-click **Drive Tunnel.command**, or run `python3 drive_tunnel.py`. It opens a full-screen view:

1. Move with the arrow keys. Right or Enter opens a folder, Left or Esc goes back, `/` searches.
2. Press `U` in the folder you want, then drag a file or folder from Finder into the window.
3. Check the list and the upload folder, then press `Y`.

The window opens on **ORGANIZE**, or on **UPLOADS** if something there is paused or needs you. Highlight a folder and press `S` to sort it. You see the new layout first, and nothing moves before you answer `Y`. Your own naming rules file is optional: drag it in once. `Z` puts everything back, `C` makes a checked zip, and `U` uploads: open the Google Drive folder you want, press `U` again, then `Y`. If this Mac is not signed in, uploads stay closed. Details are in [docs/organize.md](docs/organize.md).

Type `/` on any tab to search the list or pick a command. The commands are `/account`, `/clear`, `/pause-all`, `/resume-all`, `/rules`, `/themes`, `/undo` and `/help`. `Esc` shows the whole list again. One click highlights, a double click opens.

The keys at the bottom of the window can also be clicked.

Click **[Theme]** next to your account email or use `/themes` to choose Auto, Midnight, Daylight, Cyberpunk Dark, Cyberpunk Light or one of 12 collector themes: Mecha Wing, Arcane Pharaoh, Eternal Jade, Solar Gi, Imperial Pearl and Chaos Pink, each in Dark and Light. Auto uses Midnight in macOS Dark mode and Daylight in Light mode, and follows a change while Drive Tunnel is open. Use the arrow keys to preview, Enter to save, and Esc to cancel. A click or 1–5 also saves. You can also type a command such as `/themes cyber-dark`. `/help` lists every name. The setting stays on this computer across sign-ins.

To select several at once, press `O` on the upload screen and pick them in the Finder window.

Items join your uploads list and upload one at a time while you keep adding more. On the UPLOADS tab, `Space` pauses or resumes the selected item, `Enter` fixes or retries it, `X` removes it from the list, `O` adds files, and `Shift`+arrows or `[` `]` change the order. Failed items show in red, ones that need you in yellow and finished ones in green. If a name is taken in Google Drive, it asks first: press `1`, `2` or `3` to choose, and replacing needs a `Y` after that. While one item is paused, the next one uploads. To select text with the mouse, hold `Option` or `Shift` (depends on the terminal).

- Your uploads list and the 24-hour count can be the same on every computer where you sign in with the same account. It asks once; say yes on each computer, or change it later with `/account`. An upload started on another computer shows its name, and can only be paused or removed there. `/clear` clears finished uploads everywhere. The list is kept in small files in your My Drive, one per computer, named "Drive Tunnel uploads".
- Your uploads list is saved. After closing the window, open it again, press `Space` (one item) or type `/resume-all` to carry on.
- It counts what it sent in the last 24 hours and holds the next item before 750 GB. It cannot see uploads made any other way.
- Only one window can be open at a time.

A dragged folder arrives in Drive as a folder of the same name. The view reopens in the last folder you uploaded to.

The commands below do the same jobs by hand. Unlike dragging, `sync` uploads what is inside a folder, not the folder itself.

```bash
python3 drive_tunnel.py auth --client ~/Downloads/client_secret.json
python3 drive_tunnel.py dest
python3 drive_tunnel.py put "/Volumes/SSD/event.zip"
python3 drive_tunnel.py sync "/Volumes/SSD/Event_Folder"
python3 drive_tunnel.py auth      # switch account (the client file is only needed the first time)
python3 drive_tunnel.py logout
```

`put` and `sync` print the upload folder and ask before sending. They do not run while the full-screen view is open. A same-name file with the same contents is skipped. A same-name file with different contents is never replaced without asking; with `--yes`, add `--different copy` or `--different replace`. Add `--yes` only when you have already read that line. The MD5 is computed while the file uploads, so the check does not read the disk a second time (a resumed file re-reads only the part already sent). `--no-verify` turns it off.

## Speed

Your upload bandwidth and the source disk set the ceiling. One file travels over one connection, because Drive accepts a file's bytes only in order. A folder of many files goes faster with more at once: `sync` defaults to `--jobs 4`, up to 16. Google caps each user at 750 GB per 24 hours regardless of speed.

Run the same `put` or `sync` command again after a failure. Do not start a second upload by hand.

## Requirements

Python 3.9 or newer. No third-party packages. macOS or Linux for the arrow-key browser. On Windows, use WSL, or the numbered prompts the tool falls back to when there is no terminal arrow support.

## License

MIT. See [LICENSE](LICENSE).
