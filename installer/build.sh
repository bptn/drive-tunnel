#!/bin/bash
# Makes dist/Drive-Tunnel-<version>.pkg on a Mac with an Apple chip. See docs/install.md.
# With --sealed, the Google connection and the Ergo key on this Mac go inside, locked. An unlock code opens them.
set -euo pipefail
umask 022  # everyone on the Mac can open the app, whoever built it
cd "$(dirname "$0")/.."

PYTHON_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.14.11%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
PYTHON_SHA256="31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c"
VERSION=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' drive_tunnel.py)
[[ $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "VERSION in drive_tunnel.py must look like 1.2.3"; exit 1; }

# Who people should ask for help: installer/contact.txt, one line such as "Name, name@company.com".
# Anyone who has the installer can read it, so that copy is marked private: never put it on a public page.
CONTACT="" PRIVATE=""
[ ! -f installer/contact.txt ] || CONTACT=$(head -1 installer/contact.txt)
[ -z "$CONTACT" ] || PRIVATE="-private"
SEALED=""
case "${1:-}" in "") ;; --sealed) SEALED=1 PRIVATE="-private" ;; *) echo "The only choice is --sealed"; exit 1 ;; esac
[ -n "$CONTACT" ] || echo "NOTE: no installer/contact.txt, so it says \"the person who manages Drive Tunnel\"."

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
APP="$WORK/root/Drive Tunnel.app/Contents"
INSIDE="$APP/Resources"
mkdir -p "$APP/MacOS" "$INSIDE" dist

echo "Getting Python..."
curl -fsSL --proto '=https' -o "$WORK/python.tar.gz" "$PYTHON_URL"
echo "$PYTHON_SHA256  $WORK/python.tar.gz" | shasum -a 256 -c - >/dev/null
tar -xzf "$WORK/python.tar.gz" -C "$INSIDE"
(
    cd "$INSIDE/python"
    # Drive Tunnel uses the standard library only: no pip, no windows toolkit, no build files.
    rm -rf include share lib/pkgconfig lib/libpython* lib/libtcl* lib/tcl* lib/tk* lib/itcl* lib/thread*
    rm -rf lib/python3.14/{site-packages,ensurepip,idlelib,tkinter,turtledemo,pydoc_data,config-3.14-darwin}
    rm -f lib/python3.14/lib-dynload/_tkinter*
    find bin -mindepth 1 ! -name python3.14 -delete
    # Compiled now, because nothing can be written inside the installed app.
    ./bin/python3.14 -I -m compileall -q --invalidation-mode unchecked-hash lib/python3.14
)

echo "Building the app..."
cp desktop.py drive_tunnel.py themes.py compress.py organize.py filetypes.py tidy.py arrange.py sealed.py LICENSE installer/third-party-licenses.txt "installer/Drive Tunnel.command" installer/drive-tunnel "$INSIDE/"
chmod 755 "$INSIDE/Drive Tunnel.command" "$INSIDE/drive-tunnel"
[ -z "$CONTACT" ] || printf '%s\n' "$CONTACT" > "$INSIDE/contact.txt"
cp -R installer/pages installer/scripts "$WORK/"
if [ -n "$SEALED" ]; then
    python3 installer/master.py seal "$INSIDE/sealed.json"
    sed -i '' 's/connection file/unlock code/g' "$WORK/pages/welcome.txt"
fi
CONTACT="${CONTACT:-the person who manages Drive Tunnel}" "$INSIDE/python/bin/python3.14" -I -B -c '
import os, sys
page = open(sys.argv[1], encoding="utf-8").read()
open(sys.argv[1], "w", encoding="utf-8").write(page.replace("@CONTACT@", os.environ["CONTACT"]))' "$WORK/pages/welcome.txt"
swiftc -swift-version 5 -parse-as-library -O -target arm64-apple-macos13.0 -warnings-as-errors -o "$APP/MacOS/Drive Tunnel" mac/*.swift
strip -x "$APP/MacOS/Drive Tunnel"  # the paths of the Mac that built it are nobody's business
cp installer/app-icon.icns "$INSIDE/icon.icns"
cat > "$APP/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
    <key>CFBundleIdentifier</key><string>com.bptn.drive-tunnel</string>
    <key>CFBundleName</key><string>Drive Tunnel</string>
    <key>CFBundleExecutable</key><string>Drive Tunnel</string>
    <key>CFBundleIconFile</key><string>icon</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$VERSION</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
    <key>NSHighResolutionCapable</key><true/>
    <key>NSRemovableVolumesUsageDescription</key><string>Drive Tunnel lists, sorts and uploads the files on your disks.</string>
    <key>NSNetworkVolumesUsageDescription</key><string>Drive Tunnel lists, sorts and uploads the files on your disks.</string>
    <key>NSDesktopFolderUsageDescription</key><string>Drive Tunnel lists, sorts and uploads the files you choose.</string>
    <key>NSDocumentsFolderUsageDescription</key><string>Drive Tunnel lists, sorts and uploads the files you choose.</string>
    <key>NSDownloadsFolderUsageDescription</key><string>Drive Tunnel lists, sorts and uploads the files you choose.</string>
</dict></plist>
PLIST
xattr -cr "$WORK/root"
codesign --force --sign - "$WORK/root/Drive Tunnel.app"  # not an Apple Developer signature

echo "Checking it..."
codesign --verify --strict "$WORK/root/Drive Tunnel.app"
ln -s "$INSIDE/drive-tunnel" "$WORK/drive-tunnel"  # the way the installer links it
"$WORK/drive-tunnel" selftest

echo "Making the installer..."
pkgbuild --analyze --root "$WORK/root" "$WORK/app.plist" >/dev/null
plutil -replace 0.BundleIsRelocatable -bool NO "$WORK/app.plist"  # always /Applications, never another copy
pkgbuild --quiet --root "$WORK/root" --component-plist "$WORK/app.plist" --scripts "$WORK/scripts" --identifier com.bptn.drive-tunnel \
    --version "$VERSION" --install-location /Applications --ownership recommended "$WORK/app.pkg"
productbuild --quiet --distribution installer/distribution.xml --resources "$WORK/pages" \
    --package-path "$WORK" "dist/Drive-Tunnel-$VERSION$PRIVATE.pkg"
# The installer file's own icon. Sending the file as a plain download can drop it, which harms nothing.
osascript -l JavaScript - "$PWD/installer/installer-icon.icns" "$PWD/dist/Drive-Tunnel-$VERSION$PRIVATE.pkg" >/dev/null <<'JS' || echo "NOTE: couldn't set the installer file's icon. The installer itself is fine."
ObjC.import('AppKit');
function run([icon, file]) {
    const image = $.NSImage.alloc.initWithContentsOfFile(icon);
    if (!$.NSWorkspace.sharedWorkspace.setIconForFileOptions(image, file, 0)) throw new Error('Could not set the icon');
}
JS
echo "Done: dist/Drive-Tunnel-$VERSION$PRIVATE.pkg"
[ -z "$PRIVATE" ] || echo "Share this one privately. Do not attach it to a public release."
