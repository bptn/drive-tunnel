# Drive Tunnel

A command-line tool that signs in to Google Drive once, then streams files from any disk straight into one chosen shared-drive folder.

Large uploads never get copied onto the computer's internal drive first. A half-finished upload can be continued by running the same command again. The destination folder is chosen with the keyboard and saved until you change it.

This is the tool for a repeated job: a contractor drive comes back, the files are named and checked, and the copies that marketing needs have to land in a specific Google Drive shared-drive folder without a browser tab dying at hour three.

## What it does

- Signs in with OAuth 2.0 and keeps that sign-in on the computer.
- Opens a keyboard browser for the shared drive: up and down to move, Enter to open, Escape to go back, type to search, `u` to use the folder you are in.
- Remembers that folder. Changing it is the same command again.
- Uploads one file, or a whole folder tree, by reading the source disk and sending chunks to Google.
- Skips a file that is already on Drive at the same size.
- Continues a file if the network drops.
- Checks the size and MD5 after a file finishes.
- Does not delete anything on Drive.

## What it does not do

It is not a VPN, and it does not mount Drive as a disk. "Tunnel" here means the bytes go from the source file to Google without a second full copy on the internal disk. The sign-in persists. The files stay on the external drive until you unplug it.

The Google Drive website and the Drive desktop app are a poor fit for this job. The website throws away a failed multi-hour upload. The desktop app copies the file onto the internal disk first, which fails when that disk is too small.

## Documentation

- [Setup on the work computer](docs/setup.md) is the step-by-step, with why each step exists.
- [Security](docs/security.md) is what the tool protects and what it cannot.
- [Resume notes](docs/resume.md) is a project blurb and bullets with no employer material in them.

## Use

```bash
python3 drive_tunnel.py auth --client ~/Downloads/client_secret.json
python3 drive_tunnel.py dest
python3 drive_tunnel.py put "/Volumes/SSD/event.zip"
python3 drive_tunnel.py sync "/Volumes/SSD/Event_Folder"
python3 drive_tunnel.py logout
```

`put` and `sync` print the destination and ask before sending. Add `--yes` only when you have already read that line. Add `--no-verify` to skip the MD5 pass on a file you are in a hurry to finish. Leave the check on when the file is the only copy.

Run the same `put` or `sync` command again after a failure. Do not start a second upload by hand.

## Requirements

Python 3.9 or newer. No third-party packages. macOS or Linux for the arrow-key browser. On Windows, use WSL, or the numbered prompts the tool falls back to when there is no terminal arrow support.

## License

MIT. See [LICENSE](LICENSE).
