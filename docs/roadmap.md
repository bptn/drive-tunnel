# History and roadmap

## Where it started

The first version was a single Python script, drafted with Grok and committed without a code review. It could sign in, pick a shared-drive folder with the keyboard, and upload a file (`put`) or a folder (`sync`) in 32 MB chunks.

## What changed after that

Speed:

- Each file is streamed in one request, resumed if it drops, instead of a new connection every 32 MB.
- The MD5 is computed during the upload, so the disk is read once.
- A folder uploads four files at a time, with one listing per Drive folder instead of one query per file.

Fixes:

- A folder with no subfolders could not be selected.
- Arrow keys could register as Escape.
- Empty files never finished.
- A partial reply with no `Range` header skipped data.
- Folder listings stopped silently at 1,000 entries.
- Rate limits and several kinds of dropped connection were not retried.

Ease of use:

- A full-screen view: browse with the arrow keys, press `U`, drag a file or folder in, press `Y`.
- The current location stays visible in the folder picker.
- **Drive Tunnel.command** opens the view with a double-click on a Mac.
- Version 3.0.0 is a Mac app with its own window (`mac/`), on top of the same Python code. The Terminal version stays.
- Version 2.3.0 makes the keys at the bottom clickable and lists plugged-in disks first on ORGANIZE.
- Version 2.2.0 renders full-screen themes with semantic 24-bit truecolor tokens (`themes.py`), live macOS Auto appearance switching, and a 3-stop gradient upload progress bar. Click **[Theme]** or use `/themes` to choose one.

## How it can be used by the rest of the organization

One Google Cloud project serves everyone. Nobody else creates a project or enables an API.

1. The project owner gives the user the Desktop client JSON through a private channel, such as a password manager. Never commit it here.
2. The user [installs the app](install.md), drags that file into the window, and signs in with their own work account.
3. Their token stays on their computer. They can reach only what their account can already reach, and uploads count against their own 750 GB a day.

The consent screen is Internal, so accounts outside the organization cannot sign in. A Workspace administrator can also block the app, so confirm it is allowed before rolling it out. The project should belong to the organization, not depend on one person's account.

## Planned

Navigation stays simple and keyboard-first, and will be refined with use. The upload queue is built. Zip is built too. Delete-after-yes is not.

### Easier first run

Built. The Mac installer brings its own Python, and the first start asks for the connection file. Not built: signing with an Apple Developer account, which would remove the macOS warning.

### Upload queue

Built. Items upload one at a time, the queue is saved, and it holds before 750 GB in 24 hours. Drive does not report that figure, so it counts only uploads made by this tool, on all the account's computers.

### Prepare a folder before upload

1. **Reorganize.** Started in `organize.py`. It shows the planned renames from a local word list, changes nothing until approved, leaves a hidden shortcut under the old name, and can undo. It does not guess a city, stage, or contractor that is not already written on the folder. Zip and delete are still not part of this step.
2. **Compress** (built, `compress.py`) the approved folder to a zip. Video barely shrinks, so storing without compression is likely the right default. The zip needs free space on the source drive.
3. **Compare** (built, part of compress) every file inside the zip, byte for byte, with the original.
4. **Upload** the zip and check its MD5 against Drive.
5. **Offer to remove the original** to free space: `y/N`, default No, only after steps 3 and 4 pass. Deletion cannot be undone.

Open questions:

- What are the reorganizing rules? Examples of a folder before and after are needed.
- Should every folder be zipped? A single zip uploads as one stream, while separate files upload several at once.
- Should the zip be kept on the source drive after upload?

### Engineering

- Automated tests for folder upload, resume and the full-screen view. The built-in `selftest` covers only single-file streaming.

## What "tunnel" means

The connection to Google is HTTPS. It is not a VPN and adds no encryption of its own beyond that.
