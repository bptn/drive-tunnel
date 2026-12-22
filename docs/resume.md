# Resume notes

This page is safe to paraphrase on a resume or in a portfolio. It does not name an employer, a client, or a campaign.

## One line

Built a Python CLI that streams multi-gigabyte files from external disks into a chosen Google Drive shared-drive folder, with a persistent OAuth sign-in, resumable uploads, and a keyboard-driven destination picker.

## Bullets

- Built an OAuth 2.0 desktop client with PKCE, locked-down local token storage, and host checks so a long-lived Drive credential never lands in logs or a second copy of the file.
- Streamed uploads as resumable streams directly from external SSD paths, several files at once, skipping same-size files and resuming after a dropped connection instead of staging a full copy on a nearly full internal disk.
- Added a keyboard destination browser (arrows, Enter, Escape, search) so each upload is pinned to an explicit shared-drive folder, then verified the finished object against Google's MD5.

## Short paragraph

Drive Tunnel is a small Python 3 tool for a repeated operations job: large deliverables have to reach one folder in a Google Drive shared drive, the internal disk is too small to stage them, and the browser uploader fails on multi-hour transfers. The program signs in once, stores the refresh token with user-only permissions, and sends file bytes from the source path to the Drive resumable-upload API. The operator picks the target folder in the terminal and can change it without editing a config by hand. Uploads resume, never delete remote files, and check size and MD5 before the run is called done. The Drive scope is intentionally wide because the destination folders already exist, so the threat model uses a dedicated upload account, an Internal OAuth app, disk encryption, and a local logout that revokes the token.

## Skills this demonstrates

Python, OAuth 2.0 and PKCE, Google Drive API, resumable uploads, CLI UX, threat modeling, operational tooling for a non-engineering team.
