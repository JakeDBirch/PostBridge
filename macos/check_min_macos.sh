#!/usr/bin/env bash
# Check that nothing inside a built .app needs a newer macOS than the app
# says it does (LSMinimumSystemVersion).
#
#   macos/check_min_macos.sh path/to/PostBridge.app x86_64|arm64
set -euo pipefail

APP="${1:?usage: check_min_macos.sh path/to/App.app arch}"
ARCH="${2:?usage: check_min_macos.sh path/to/App.app arch}"
MIN="$(plutil -extract LSMinimumSystemVersion raw "$APP/Contents/Info.plist")"
bad=0
n=0

while IFS= read -r -d '' f; do
    file -b "$f" | grep -q "Mach-O" || continue
    rel="${f#"$APP"/}"
    # tkinterdnd2 carries a library for each kind of Mac and loads its own.
    case "$rel" in
        */tkdnd/osx-arm64*) [[ "$ARCH" == "arm64" ]] || continue ;;
        */tkdnd/osx-x64*)   [[ "$ARCH" == "x86_64" ]] || continue ;;
    esac
    if ! lipo -archs "$f" | grep -qw "$ARCH"; then
        echo "::error::no $ARCH code in $rel"; bad=1; continue
    fi
    # "minos 13.0" (LC_BUILD_VERSION) or "version 10.9" (LC_VERSION_MIN_MACOSX)
    need="$(vtool -arch "$ARCH" -show-build "$f" 2>/dev/null \
            | awk '$1 == "minos" || $1 == "version" {print $2; exit}' || true)"
    if [[ -z "$need" ]]; then
        echo "::warning::no macOS version recorded in $rel"; continue
    fi
    n=$((n + 1))
    if [[ "$(printf '%s\n%s\n' "$need" "$MIN" | sort -V | tail -1)" != "$MIN" ]]; then
        echo "::error::$rel needs macOS $need; the app says $MIN"; bad=1
    fi
done < <(find "$APP" -type f -print0)

echo "$n binaries checked against macOS $MIN"
[[ "$n" -gt 0 && "$bad" == 0 ]]
