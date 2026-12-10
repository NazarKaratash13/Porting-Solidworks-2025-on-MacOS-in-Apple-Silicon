#!/bin/bash
set -euo pipefail

app="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
output="$(cd "$2" && pwd -P)"
plist="$app/Contents/Info.plist"
test "$(plutil -extract CFBundleIdentifier raw "$plist")" = org.swv3.arm64-fex
version=$(plutil -extract CFBundleShortVersionString raw "$plist")
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
stem="SOLIDWORKS-2025-AppleSilicon-v$version"
test ! -e "$output/$stem.zip" && test ! -e "$output/$stem.dmg"
codesign --verify --deep --strict "$app"

stage=$(mktemp -d "$output/.solidworks-package.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/payload"
ditto "$app" "$stage/payload/SOLIDWORKS 2025.app"
ln -s /Applications "$stage/payload/Applications"
ditto -c -k --keepParent "$stage/payload/SOLIDWORKS 2025.app" "$stage/$stem.zip"
unzip -tq "$stage/$stem.zip"
hdiutil create -quiet -fs APFS -format UDZO -volname "SOLIDWORKS 2025" \
    -srcfolder "$stage/payload" "$stage/$stem.dmg"
hdiutil verify -quiet "$stage/$stem.dmg"
(cd "$stage" && shasum -a 256 "$stem.dmg" "$stem.zip" > SHA256SUMS.txt)
mv "$stage/$stem.zip" "$stage/$stem.dmg" "$stage/SHA256SUMS.txt" "$output/"
