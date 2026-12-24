# Install Drive Tunnel on a Mac

For Macs with an Apple chip (M1 or newer) on macOS 13 or later. Nothing else needs to be installed.

You need two files:

- the installer, `Drive-Tunnel-<version>.pkg`
- this computer's unlock code, from the person who manages Drive Tunnel. An installer without codes needs the connection file instead, usually named `client_secret_....json`

## Install

1. Double-click the installer. macOS blocks it the first time, because it is not signed with an Apple Developer account. Click **Done**.
2. Open System Settings, Privacy & Security, scroll down and click **Open Anyway**.
3. Follow the installer. It asks for the Mac's administrator password.
4. Drive Tunnel opens by itself after a first install. If it doesn't, open it from Applications.
5. Follow the three steps: enter your unlock code (or add the connection file), sign in with your own work account, and choose your upload folder. If you quit partway, it carries on at the same step next time.
6. Delete the installer, and the connection file if you used one.

If macOS asks whether Drive Tunnel can use files on a removable volume, or in your Desktop, Documents or Downloads folder, click **Allow**. It needs this to list and upload what is there. macOS can ask again after an update.

## Open it from Terminal

Type `drive-tunnel` in any Terminal window. That is the keyboard version, with the same sign-in, uploads list and rules as the window. Only one of the two can be open at a time. In the window, the Drive Tunnel menu also has **Open the Terminal Version**. `drive-tunnel --help` lists the commands for people who like to type, and `drive-tunnel selftest` checks that it works without signing in.

If something on the Mac already used that name, the installer leaves it alone, and you open Drive Tunnel from Applications.

## Update

When a newer version is out, the top of the window says so. Quit Drive Tunnel, download the new installer and run it. If Drive Tunnel is still open, the installer asks you to quit it and never closes it for you. After an update, open it from Applications. Your sign-in, settings and uploads list are kept.

Click the palette beside your email (**[Theme]** in the Terminal version) to change the colors. Choose Auto to match macOS. Your choice stays saved on this Mac when you change accounts.

## Remove

Click your email at the top of the window (or type `/account` in the Terminal version) and sign out. Then drag Drive Tunnel from Applications to the Trash. To remove the Terminal command too, run this. It removes the command only if it is Drive Tunnel's own:

```
[ "$(readlink /usr/local/bin/drive-tunnel)" = "/Applications/Drive Tunnel.app/Contents/Resources/drive-tunnel" ] && sudo rm /usr/local/bin/drive-tunnel
```

## For the person who manages the Macs

- Send the connection file privately, such as through a password manager. Do not put it on the shared drive, in chat, or in this repository.
- Each person signs in with their own account. Do not copy the `drive-tunnel` settings folder from one Mac to another: it contains a sign-in.
- Google allows 750 GB a day for each account. Macs signed in to the same account that say yes to it share one uploads list and one count. The count is an estimate: another Mac's uploads appear a minute or two later, and what it still has to send is not included. Near the limit, upload from one Mac at a time. If Google stops an upload, it waits and can continue the next day.

### Make the installer

On a Mac with an Apple chip and Apple's command line tools, which include Swift:

1. To name the person to ask for help, put their name and email in `installer/contact.txt`, on one line. Git ignores that file. The installer is then named `-private`, because anyone who has it can read those details: share it privately. Without the file, people are told to ask "the person who manages Drive Tunnel".
2. Set `VERSION` in `drive_tunnel.py`. It must be higher than the last release.
3. Run `installer/build.sh`. It downloads Python, checks it against a fixed checksum, and tests the app before packaging it.
4. Install the result on a Mac and open it once.
5. Publish it as a GitHub release tagged `v<version>`, with the `.pkg` attached. Releases are public, so use one built without `installer/contact.txt`, never a `-private` one. Installed copies then show that it is out.

## Unlock codes

One Mac is the master: the one that already has the Google connection and the Ergo key. Its private installer carries both, locked. Each computer opens them with its own code, so nobody handles the connection file or the key.

1. Once, on the master: `python3 installer/master.py codes`. It makes `Documents/Drive Tunnel Codes.txt` with 10 codes and a line to write down which computer got each one. It never shows them, and it never replaces a list that is there.
2. `installer/build.sh --sealed` makes the `-private` installer. Share it privately, and never attach it to a release.
3. Give each computer one code. A Mac that was already set up can type `drive-tunnel unlock` instead of starting over.

**To change the connection or the Ergo key**, change it on the master, raise the version, and build with `--sealed` again. Macs that were unlocked with a code pick up the new ones when they install it, with nothing to type. An older installer never brings old ones back. Give people the new `-private` installer yourself: the one on GitHub has no keys in it, and their Drive Tunnel tells them to ask you. If the Google connection is a different one, and not just a new secret, people sign in again.

**To stop a code**, take its line out of the list, replace the Ergo key (and the connection's secret, if needed), and build again. The old key must be turned off at Amazon: a computer that was unlocked keeps what it has, and an old installer still opens with an old code.

Codes work without the internet, so Drive Tunnel cannot see if one is used on two computers. Writing down who has which one is what keeps track.
