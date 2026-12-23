# Install Drive Tunnel on a Mac

For Macs with an Apple chip (M1 or newer) on macOS 13 or later. Nothing else needs to be installed.

You need two files:

- the installer, `Drive-Tunnel-<version>.pkg`
- the connection file, usually named `client_secret_....json`, from the person who set up Drive Tunnel

## Install

1. Double-click the installer. macOS blocks it the first time, because it is not signed with an Apple Developer account. Click **Done**.
2. Open System Settings, Privacy & Security, scroll down and click **Open Anyway**.
3. Follow the installer. It asks for the Mac's administrator password.
4. Open **Drive Tunnel** from Applications.
5. Drag the connection file into the window and press Enter. Press Enter again, and sign in with your own work account in the browser.
6. Delete the connection file and the installer.

If macOS asks whether Terminal can use files on a removable volume, click **Allow**. Drive Tunnel runs in a Terminal window and needs this to read external drives.

## Update

When a newer version is out, the top of the window says so. Quit Drive Tunnel, download the new installer and run it. Your sign-in, settings and uploads list are kept.

## Remove

Press `S` on the UPLOADS tab and sign out. Then drag Drive Tunnel from Applications to the Trash.

## For the person who manages the Macs

- Send the connection file privately, such as through a password manager. Do not put it on the shared drive, in chat, or in this repository.
- Each person signs in with their own account. Do not copy the `drive-tunnel` settings folder from one Mac to another: it contains a sign-in.
- Google allows 750 GB a day for each account. Macs signed in to the same account that say yes to it share one uploads list and one count. The count is an estimate: another Mac's uploads appear a minute or two later, and what it still has to send is not included. Near the limit, upload from one Mac at a time. If Google stops an upload, it waits and can continue the next day.

### Make the installer

On a Mac with an Apple chip and Apple's command line tools:

1. Set `VERSION` in `drive_tunnel.py`. It must be higher than the last release.
2. Run `installer/build.sh`. It downloads Python, checks it against a fixed checksum, and tests the app before packaging it.
3. Install the result on a Mac and open it once.
4. Publish it as a GitHub release tagged `v<version>`, with the `.pkg` attached. Installed copies then show that it is out.
