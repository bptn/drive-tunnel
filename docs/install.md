# Install Drive Tunnel on a Mac

For Macs with an Apple chip (M1 or newer) on macOS 13 or later. Nothing else needs to be installed.

You need two files:

- the installer, `Drive-Tunnel-<version>.pkg`
- the connection file, usually named `client_secret_....json`, from the person who set up Drive Tunnel

## Install

1. Double-click the installer. macOS blocks it the first time, because it is not signed with an Apple Developer account. Click **Done**.
2. Open System Settings, Privacy & Security, scroll down and click **Open Anyway**.
3. Follow the installer. It asks for the Mac's administrator password.
4. Drive Tunnel opens by itself after a first install. If it doesn't, open it from Applications.
5. Follow the three steps: add the connection file, sign in with your own work account, and choose your upload folder. If you quit partway, it carries on at the same step next time.
6. Delete the connection file and the installer.

If macOS asks whether Terminal can use files on a removable volume, click **Allow**. Drive Tunnel runs in a Terminal window and needs this to read external drives.

## Open it from Terminal

Type `drive-tunnel` in any Terminal window. It is the same app, with the same sign-in and uploads list. `drive-tunnel --help` lists the commands for people who like to type, and `drive-tunnel selftest` checks that it works without signing in.

If something on the Mac already used that name, the installer leaves it alone, and you open Drive Tunnel from Applications.

## Update

When a newer version is out, the top of the window says so. Quit Drive Tunnel, download the new installer and run it. If Drive Tunnel is still open, the installer asks you to quit it and never closes it for you. After an update, open it from Applications. Your sign-in, settings and uploads list are kept.

## Remove

Press `S` on the UPLOADS tab and sign out. Then drag Drive Tunnel from Applications to the Trash. To remove the Terminal command too, run this. It removes the command only if it is Drive Tunnel's own:

```
[ "$(readlink /usr/local/bin/drive-tunnel)" = "/Applications/Drive Tunnel.app/Contents/Resources/drive-tunnel" ] && sudo rm /usr/local/bin/drive-tunnel
```

## For the person who manages the Macs

- Send the connection file privately, such as through a password manager. Do not put it on the shared drive, in chat, or in this repository.
- Each person signs in with their own account. Do not copy the `drive-tunnel` settings folder from one Mac to another: it contains a sign-in.
- Google allows 750 GB a day for each account. Macs signed in to the same account that say yes to it share one uploads list and one count. The count is an estimate: another Mac's uploads appear a minute or two later, and what it still has to send is not included. Near the limit, upload from one Mac at a time. If Google stops an upload, it waits and can continue the next day.

### Make the installer

On a Mac with an Apple chip and Apple's command line tools:

1. To name the person to ask for help, put their name and email in `installer/contact.txt`, on one line. Git ignores that file. The installer is then named `-private`, because anyone who has it can read those details: share it privately. Without the file, people are told to ask "the person who manages Drive Tunnel".
2. Set `VERSION` in `drive_tunnel.py`. It must be higher than the last release.
3. Run `installer/build.sh`. It downloads Python, checks it against a fixed checksum, and tests the app before packaging it.
4. Install the result on a Mac and open it once.
5. Publish it as a GitHub release tagged `v<version>`, with the `.pkg` attached. Releases are public, so use one built without `installer/contact.txt`, never a `-private` one. Installed copies then show that it is out.
