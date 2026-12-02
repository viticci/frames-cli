#!/bin/bash
# Build the notarized download, build/release/Frames-arm64.dmg, and its .sha256.
#
#   scripts/build_release.sh [--asc | NOTARYTOOL_KEYCHAIN_PROFILE]
#
# The disk image holds Install Frames.app and, hidden, Frames Capability
# Host.app, both signed with the MacStories Developer ID. Apple notarizes the
# two apps, then the image, and each ticket is stapled, so the download opens
# offline too. --asc (the default) notarizes with the asc command's App Store
# Connect key; a name uses that `xcrun notarytool` Keychain profile instead.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROFILE="${1:---asc}"
OUT="$ROOT/build/release"
IDENTITY="Developer ID Application: Federico Viticci (4W35M4UN6R)"
PUBLISHER='anchor apple generic and certificate leaf[field.1.2.840.113635.100.6.1.13] exists and certificate leaf[subject.OU] = "4W35M4UN6R"'
HOST_ID="net.macstories.frames.capability-host"
INSTALLER_ID="net.macstories.frames.installer"
APP="$OUT/Frames Capability Host.app"
INSTALLER="$OUT/Install Frames.app"
DMG="$OUT/Frames-arm64.dmg"

step() { echo "==> $*" >&2; }

rm -rf "$OUT"
mkdir -p "$OUT"

step "Building Frames Capability Host"
BUILT="$(FRAMES_CODESIGN_IDENTITY="$IDENTITY" "$ROOT/scripts/build_capability_host.sh")"
ditto "$BUILT" "$APP"
VERSION="$(plutil -extract CFBundleShortVersionString raw -o - "$APP/Contents/Info.plist")"
PYTHON="$APP/Contents/Resources/Python/bin/python3"
[[ "$("$PYTHON" -B -I "$APP/Contents/Resources/Engine/frames" --version)" == "frames v$VERSION" ]] \
    || { echo "The engine and Info.plist disagree on the version." >&2; exit 1; }
[[ "$("$PYTHON" -B -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import frames_mcp; print(frames_mcp.VERSION)' \
    "$APP/Contents/Resources/Engine")" == "$VERSION" ]] \
    || { echo "frames_mcp and Info.plist disagree on the version." >&2; exit 1; }

step "Building Install Frames"
mkdir -p "$INSTALLER/Contents/MacOS" "$INSTALLER/Contents/Resources"
cat > "$INSTALLER/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>$INSTALLER_ID</string>
    <key>CFBundleName</key><string>Install Frames</string>
    <key>CFBundleExecutable</key><string>Install Frames</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>$VERSION</string>
    <key>CFBundleIconFile</key><string>Frames</string>
    <key>CFBundleIconName</key><string>Frames</string>
    <key>LSMinimumSystemVersion</key><string>15.0</string>
    <key>LSUIElement</key><true/>
</dict>
</plist>
PLIST
cp "$APP/Contents/Resources/Frames.icns" "$APP/Contents/Resources/Assets.car" "$INSTALLER/Contents/Resources/"
swiftc -target arm64-apple-macosx15.0 -O -framework AppKit "$ROOT/host/Installer.swift" \
    -o "$INSTALLER/Contents/MacOS/Install Frames"
codesign --force --sign "$IDENTITY" --options runtime --timestamp "$INSTALLER"
codesign --verify --deep --strict -R "=identifier \"$HOST_ID\" and $PUBLISHER" "$APP"
codesign --verify --deep --strict -R "=identifier \"$INSTALLER_ID\" and $PUBLISHER" "$INSTALLER"

submit() { # archive label
    local archive="$1" label="$2" result="$OUT/notarization-$2.json" status id
    step "Notarizing $(basename "$archive") (a few minutes)"
    if [[ "$PROFILE" == "--asc" ]]; then
        asc notarization submit --file "$archive" --wait --output json > "$result" || true
    else
        xcrun notarytool submit "$archive" --keychain-profile "$PROFILE" --wait --output-format json > "$result" || true
    fi
    status="$("$PYTHON" -B -I -c 'import json,sys; d=json.load(open(sys.argv[1])); d=d.get("data",d); print(d.get("attributes",d).get("status","Unknown"))' "$result" 2>/dev/null || echo Unknown)"
    if [[ "$status" != "Accepted" ]]; then
        id="$("$PYTHON" -B -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("data",d).get("id",""))' "$result" 2>/dev/null || true)"
        if [[ -n "$id" ]]; then
            if [[ "$PROFILE" == "--asc" ]]; then
                asc notarization log --id "$id" > "$OUT/notarization-$label-log.json" || true
            else
                xcrun notarytool log "$id" --keychain-profile "$PROFILE" > "$OUT/notarization-$label-log.json" || true
            fi
        fi
        echo "Apple did not accept $(basename "$archive") ($status). See $result and its log." >&2
        exit 1
    fi
}

# Both apps first, so their stapled tickets are inside the disk image.
APPS="$(mktemp -d "$OUT/apps.XXXXXX")"
ditto "$APP" "$APPS/$(basename "$APP")"
ditto "$INSTALLER" "$APPS/$(basename "$INSTALLER")"
ditto -c -k --keepParent "$APPS" "$OUT/apps.zip"
submit "$OUT/apps.zip" apps
for bundle in "$APP" "$INSTALLER"; do
    xcrun stapler staple "$bundle" >&2
    xcrun stapler validate "$bundle" >&2
done

step "Building the disk image"
PAYLOAD="$(mktemp -d "$OUT/payload.XXXXXX")"
ditto "$INSTALLER" "$PAYLOAD/Install Frames.app"
ditto "$APP" "$PAYLOAD/Frames Capability Host.app"
# Install Frames copies the host into place, so Finder shows only the installer.
chflags hidden "$PAYLOAD/Frames Capability Host.app"
hdiutil create -volname Frames -srcfolder "$PAYLOAD" -format UDZO "$DMG" >&2
codesign --sign "$IDENTITY" --timestamp "$DMG"
codesign --verify --strict -R "=$PUBLISHER" "$DMG"
submit "$DMG" dmg
xcrun stapler staple "$DMG" >&2
xcrun stapler validate "$DMG" >&2

spctl --assess --type execute "$APP"
spctl --assess --type execute "$INSTALLER"
spctl --assess --type open --context context:primary-signature "$DMG"
rm -rf "$APPS" "$PAYLOAD" "$OUT/apps.zip"
(cd "$OUT" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256")
echo "Notarized Frames $VERSION: $DMG" >&2
echo "$DMG"
