# Security

Drive Tunnel is a local program with a long-lived key to one Google account's Drive. The design keeps that key small, local, and easy to destroy. It does not make a lost laptop harmless. Disk encryption and a dedicated upload account do that.

## What the tool does

- OAuth 2.0 authorization-code flow with PKCE (S256) and a random `state` value. PKCE binds the browser reply to this process, so a stolen authorization code is not enough to mint a token.
- The refresh token, the client secret, and unfinished upload sessions are stored in the user application-support directory, mode `0700` for the directory and `0600` for the files. On macOS that is `~/Library/Application Support/drive-tunnel/`. On Linux, `~/.config/drive-tunnel/`.
- If those files are readable by anyone else, the tool tightens the mode before it talks to Google. If the directory is still loose, it stops.
- Every Google URL has to be `https` and a `googleapis.com` or `accounts.google.com` host. An upload session URL from Google is checked the same way before any bytes are sent.
- The installed app asks GitHub for the latest version number each time it opens. It sends nothing about you or your files, and it never downloads or installs anything by itself. A copy run from git does not ask.
- If you say yes, one uploads list shows on all your computers. Each one then writes a small file to the top of your own My Drive: the names, sizes, folders and results on its list, and how much it sent in the last 24 hours. It holds no file contents, sign-in, or paths on your disk, except where an error message names one. It is not shared with anyone. What other computers wrote is only displayed and counted: it can never start, change or remove an upload that has not finished. If you share the file with someone, Drive Tunnel stops writing to it and starts a private one. Deleting the files is safe.
- A private installer can carry the company's Google connection and Ergo key, encrypted. A code of 100 random bits opens them. Anyone with both that installer and a code can get at the connection and the key, so share the two separately. The connection alone opens no one's Drive: each person still signs in with their own Google account. The key can be used to run Ergo on the company's Amazon bill. The unlocked key and the code are kept in the Mac's keychain. The encryption is built from HMAC-SHA256, because Python has no AES of its own (`sealed.py`).
- Sorting with AI is off until someone turns it on for that Mac. Then, after a yes each time, file and folder names go to Amazon Ergo 1.0 on Amazon Bedrock, in the United States. File contents never go. Names that look private are held back by a word list, which can miss some. Amazon says it does not keep the names, read them or train on them. The key is kept in the Mac's keychain and is sent only to Amazon. Answers are kept in `ergo-answers.json` in the same directory as the sign-in. They hold folder names, and can be deleted.
- Tokens, authorization codes, and upload session URLs are not printed. Error text has `upload_id` redacted.
- An upload refuses to start until an upload folder has been saved with `dest`. The path is printed before the send.
- `sync` and `put` never delete Drive files. A file of the same name and size is skipped only if its MD5 matches Drive's. If it cannot be compared, it is skipped and reported as not checked. If the name is taken by a different file, nothing there is changed until you choose: upload a numbered copy, replace it, or leave it (`--different` on the command line).
- While a file uploads, the tool computes the MD5 of the bytes it sends, and afterwards compares it to the checksum Google stored. A mismatch is a failed upload. The local file is never deleted by this tool. Retrying a failed item in the full-screen view compares both size and MD5 with what is in Drive, and never replaces after a failed check; it offers a numbered copy instead. `put` and `sync` do not remember an earlier failed check.
- `.DS_Store`, AppleDouble `._` files, and unfinished `.zip.partial` files are not uploaded.

## My Drive

You can upload to your own My Drive as well as to shared drives. Files there belong to your account: you can share them with anyone your organization allows, and they usually go when the account is removed. Keep team material in a shared drive.

## Sharing a computer

Use a separate login for each person. The top right of the screen shows who is signed in, and a click on it, or `/account`, switches account or signs out. `logout`, or signing in as a different account, removes the uploads list, the saved folder and half-finished uploads, so the next account does not see or resume them. The daily byte count is kept separately for each account. The list of finished uploads stays in that account's own My Drive and returns when it signs in again.

**[Theme]** next to the email saves a local display preference. It stays on this computer across sign-outs and account changes.

## What you have to do

- Sign in with a work account that can write to the marketing shared drive and as little else as possible. The scope is `https://www.googleapis.com/auth/drive` because the folders already exist and were created by other people. The narrower `drive.file` scope cannot see those folders, so it cannot do this job. The wide scope is the dangerous part. The dedicated account is how you contain it.
- Keep the OAuth consent screen Internal.
- Do not commit `client_secret.json`, and do not put the Application Support directory in a sync folder or a dotfiles repo.
- Turn on full-disk encryption before the first sign-in. The token is a password for Drive until you revoke it.
- Lock the computer while an upload is running. The upload is authorized for as long as the token file is present.
- Run `logout` on a machine you are giving away, and remove the app from the Google account's security page.
- Do not run this on a shared login.

## What it will not protect against

- Malware running as you can read the token file and use it.
- A Destination you confirm by mistake. The prompt shows the folder. It cannot know which event you meant.
- Google's 750 GB daily cap, a full shared drive, or an administrator who disables third-party Drive access.
- Someone with the external SSD. This tool does not encrypt the contractor files. They are already on that disk.

## Scope choice

| Scope | Can upload into an existing marketing folder? | Blast radius |
| --- | --- | --- |
| `drive.file` | No. It only sees files this app created. | Smaller, and the wrong tool for this job. |
| `drive` | Yes. | Every Drive file that user can open. |

That is why the setup guide asks for a dedicated uploader account and an Internal consent screen, not a narrower scope that cannot reach the folder.
