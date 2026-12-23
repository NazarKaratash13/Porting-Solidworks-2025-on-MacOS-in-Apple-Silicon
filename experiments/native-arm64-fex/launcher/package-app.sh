#!/bin/bash
set -euo pipefail

if [[ "$#" -ne 2 && "$#" -ne 4 ]] || [[ "$#" -eq 4 && "$3" != --notary-profile ]]; then
    printf 'Usage: %s APP OUTPUT [--notary-profile KEYCHAIN_PROFILE]\n' "$0" >&2
    exit 2
fi
profile="${4:-}"
app="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
output="$(cd "$2" && pwd -P)"
plist="$app/Contents/Info.plist"
test "$(plutil -extract CFBundleIdentifier raw "$plist")" = org.swv3.arm64-fex
version=$(plutil -extract CFBundleShortVersionString raw "$plist")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]
stem="SOLIDWORKS-2025-AppleSilicon-v$version"
# The same disk image once more under a name without a version: releases/latest/download/<that name> is a
# permanent link that always leads to the newest release.
permanent="SOLIDWORKS-2025-AppleSilicon.dmg"
test ! -e "$output/$stem.zip" && test ! -e "$output/$stem.dmg" && test ! -e "$output/$permanent"
codesign --verify --deep --strict "$app"

stage=$(mktemp -d "$output/.solidworks-package.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/payload"
ditto "$app" "$stage/payload/SOLIDWORKS 2025.app"
ln -s /Applications "$stage/payload/Applications"
ditto -c -k --keepParent "$stage/payload/SOLIDWORKS 2025.app" "$stage/$stem.zip"
unzip -tq "$stage/$stem.zip"
if [[ -n "$profile" ]]; then
    codesign -dv --verbose=4 "$app" 2>&1 | /usr/bin/grep '^Authority=Developer ID Application:' >/dev/null
    xcrun notarytool submit "$stage/$stem.zip" --keychain-profile "$profile" --wait
    xcrun stapler staple "$stage/payload/SOLIDWORKS 2025.app"
    xcrun stapler validate "$stage/payload/SOLIDWORKS 2025.app"
    ditto -c -k --keepParent "$stage/payload/SOLIDWORKS 2025.app" "$stage/$stem.zip"
    unzip -tq "$stage/$stem.zip"
fi
# hdiutil create has failed with no message on GitHub's macos-15 runners right after the ZIP, and passed on
# a rerun of the same commit (runs 50629007690 and 50712675250). Try three times, keep its error, and stop if
# the last try fails.
for attempt in 1 2 3; do
    rm -f "$stage/$stem.dmg"
    if hdiutil create -quiet -fs APFS -format UDZO -volname "SOLIDWORKS 2025" \
        -srcfolder "$stage/payload" "$stage/$stem.dmg" 2> "$stage/hdiutil.err"; then
        break
    fi
    printf 'hdiutil create failed (attempt %s): %s\n' "$attempt" "$(cat "$stage/hdiutil.err")" >&2
    [[ "$attempt" -lt 3 ]] || exit 1
    sleep 10
done
# Verifying has also failed there with no message, on a commit whose other run passed (run 51305837674). The image
# itself is not made again: a damaged one fails all three times.
for attempt in 1 2 3; do
    if hdiutil verify -quiet "$stage/$stem.dmg" 2> "$stage/hdiutil.err"; then
        break
    fi
    printf 'hdiutil verify failed (attempt %s): %s\n' "$attempt" "$(cat "$stage/hdiutil.err")" >&2
    [[ "$attempt" -lt 3 ]] || exit 1
    sleep 10
done
if [[ -n "$profile" ]]; then
    xcrun notarytool submit "$stage/$stem.dmg" --keychain-profile "$profile" --wait
    xcrun stapler staple "$stage/$stem.dmg"
    xcrun stapler validate "$stage/$stem.dmg"
fi
cp "$stage/$stem.dmg" "$stage/$permanent"
(cd "$stage" && shasum -a 256 "$stem.dmg" "$stem.zip" "$permanent" > SHA256SUMS.txt)
mv "$stage/$stem.zip" "$stage/$stem.dmg" "$stage/$permanent" "$stage/SHA256SUMS.txt" "$output/"
