#!/usr/bin/env bash
# Wrap a built, signed .app in a disk image: the app beside a shortcut to
# /Applications, so installing is "open the .dmg, drag PostBridge across".
#
#   macos/make_dmg.sh dist/PostBridge.app PostBridge-mac-arm64.dmg
#
# The app is copied as it is -- never re-signed (see verify_signing.sh) -- so
# staple its notarization ticket BEFORE running this.  With
# PB_CODESIGN_IDENTITY set ("Developer ID Application: Name (TEAMID)") the
# image itself is signed too, ready to be notarized and stapled in its turn.
set -euo pipefail

APP="${1:?usage: make_dmg.sh path/to/PostBridge.app out.dmg}"
DMG="${2:?usage: make_dmg.sh path/to/PostBridge.app out.dmg}"
VOL="$(basename "$APP" .app)"

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT

# ditto keeps what the signature covers: symlinks, exec bits, extended
# attributes and the stapled ticket.
ditto "$APP" "$stage/$(basename "$APP")"
ln -s /Applications "$stage/Applications"

rm -f "$DMG"
# hdiutil now and then fails with "Resource busy" on hosted runners; it
# succeeds on a retry.
ok=0
for attempt in 1 2 3 4; do
    if hdiutil create -volname "$VOL" -srcfolder "$stage" -fs HFS+ \
         -format UDZO -imagekey zlib-level=9 -ov "$DMG"; then
        ok=1; break
    fi
    echo "hdiutil create failed (attempt $attempt); retrying"
    sleep 5
done
[[ "$ok" == 1 ]] || { echo "could not create the disk image" >&2; exit 1; }

if [[ -n "${PB_CODESIGN_IDENTITY:-}" ]]; then
    codesign --sign "$PB_CODESIGN_IDENTITY" --timestamp "$DMG"
    codesign --verify --verbose=2 "$DMG"
fi

hdiutil verify "$DMG"
echo "Wrote $DMG ($(du -h "$DMG" | cut -f1))"
