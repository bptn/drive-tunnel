# Set up Drive Tunnel on the work computer

Do this signed in as the work Google account that can open the marketing shared drive. Do not create the Cloud project in a personal Gmail account. A personal project can be blocked by the company, and it is the wrong place for a key that can write company files.

The Drive API on the Standard tier does not add a Cloud bill. You do not need to attach a billing account or turn on the Scaled tier. The limits that still apply are the shared drive's storage and Google's 750 GB upload cap per user per 24 hours, across My Drive and every shared drive.

This is for the person who sets up Google once, or who runs the code from git. Everyone else uses the [installer](install.md).

## 1. Clone the project

Why: the work computer should run this copy, not a zip of unknown origin.

```bash
git clone https://github.com/bptn/drive-tunnel.git
cd drive-tunnel
python3 drive_tunnel.py selftest
```

`selftest ok` means the uploader can stream bytes and the safety checks load. It does not contact Google.

## 2. Create a Cloud project

Why: Google only issues a sign-in client inside a Cloud project. The project is the app's identity. It is not where the videos are stored.

1. Open [Google Cloud Console](https://console.cloud.google.com/) in a browser where you are the work account.
2. Create a project named `drive-tunnel`.
3. Leave billing off.

## 3. Turn on the Drive API

Why: the sign-in client cannot upload until this API is enabled. Enabling it is free.

1. APIs & Services, Library.
2. Search for Google Drive API.
3. Enable it.
4. Do not enable the Drive MCP server, and do not switch the project to the Scaled tier. This tool uses the normal Drive REST API. The Standard tier does not charge.

## 4. Set the consent screen to Internal

Why: Internal means only people in your company can grant this app access. An External app would need Google's public review because the Drive scope is restricted, and it would be the wrong audience for an internal uploader.

1. APIs & Services, OAuth consent screen.
2. User type: Internal.
3. App name: Drive Tunnel.
4. Use your work email as the support email.
5. Save.

If Internal is not offered, the account is not a Workspace account. Stop and use the Workspace account that owns the shared drive.

## 5. Create a Desktop sign-in client

Why: a Desktop client is what a local program uses. A Web client is for a public website and expects a hosted redirect URL. The tool catches the sign-in reply on `127.0.0.1`, which is the Desktop pattern.

1. APIs & Services, Credentials, Create credentials, OAuth client ID.
2. Application type: Desktop app.
3. Name: Drive Tunnel.
4. Download the JSON. It is named like `client_secret_....json`.
5. Keep that file out of git, out of Slack, and off the shared drive. It identifies the app. It is not the key to the files, but it does not belong in a repo.

## 6. Sign in once

Why: the browser step is you, on the work account, granting this program access. The tool then stores a refresh token on this computer only. Later uploads do not open the browser.

```bash
python3 drive_tunnel.py auth --client ~/Downloads/client_secret_XXXX.json
python3 drive_tunnel.py whoami
```

Later, to change account, click your email at the top of the window or type `/account`, or run `auth` without `--client`.

Use **[Theme]** beside the email, or `/themes` on any tab, to change the full-screen theme on this Mac.

`whoami` must print the work account. If it prints a personal Gmail address, run `logout` and sign in again with the work account.

Use an account whose only Drive job is this shared drive, if you have one. The token can do what that user can do in Drive. A dedicated uploader account limits the damage if the computer is lost.

## 7. Choose the folder

Why: uploads go only to the folder you mark. There is no default of "somewhere in Drive." Changing the target later is the same command.

```bash
python3 drive_tunnel.py dest
```

- Up and down move the highlight.
- Enter opens the highlighted folder.
- Escape goes back. At the drive list, Escape quits without changing the saved folder.
- In this `dest` picker, type to filter the folders on screen; Backspace edits. In the full-screen view, press `/` first, and Esc leaves the search.
- `U` saves the folder you are currently inside and opens the screen where you drag a file or folder in. Press `Y` to upload it.

After this first time, `python3 drive_tunnel.py` opens the same view. The commands in the next step do the same job by hand.

```bash
python3 drive_tunnel.py dest show
```

That prints the saved drive and folder. Run `dest` again when marketing wants a different event folder.

## 8. Upload

Why: `put` is one zip or one export. `sync` is a folder tree, including new subfolders. Both read the path you give. If that path is an external SSD, the SSD has to stay plugged in.

```bash
caffeinate -dims python3 drive_tunnel.py put "/Volumes/SSD/event.zip"
```

On Linux, drop `caffeinate` and turn off sleep. On Windows, run this from WSL and turn off sleep.

The tool prints the file and the upload folder, then waits for `Y`. Read that line. A wrong folder is the mistake that matters.

```bash
python3 drive_tunnel.py sync "/Volumes/SSD/Event_Folder" --yes
```

`sync` uploads four files at once. Use `--jobs 8` for many small files on a fast line, or `--jobs 1` to go one at a time.

`--yes` is for when you have already checked `dest show`. A rerun reads each file already on Drive, skips it if the contents match, and continues a partial file.

Leave the computer awake and the drive plugged in. When it says the copy matches your original, the copy in Drive is the same bytes as the file on the SSD.

## 9. When an upload stops

Run the same command again. Google keeps the part it has already accepted for about a week, and the tool stores the session on this computer. You do not drag the file a second time.

If the message says the account hit 750 GB, stop until the next day. That cap belongs to the signed-in user, not to the shared drive. Another person has their own 750 GB.

## 10. Sign out

Why: this deletes the token and the unfinished-upload sessions from the computer, and asks Google to revoke the token.

```bash
python3 drive_tunnel.py logout
```

Also remove the app at [Google Account permissions](https://myaccount.google.com/permissions) if you want the cut to happen on Google's side even when this computer is already wiped.
