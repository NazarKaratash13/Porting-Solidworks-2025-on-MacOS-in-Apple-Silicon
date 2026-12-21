#!/usr/bin/env bash
set -euo pipefail

source_dir=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$source_dir/../.." && pwd)
dist="$root/dist"
mkdir -p "$dist"
scratch=$(mktemp -d "$dist/.native-ui.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT

label='SOLIDWORKS 2025 V3 Experimental'
app="$scratch/$label.app"
service="$app/Contents/XPCServices/SurfaceService.xpc"
mkdir -p "$app/Contents/"{MacOS,Resources} "$service/Contents/MacOS"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.swv3.native</string>
<key>CFBundleExecutable</key><string>SWV3Native</string>
<key>CFBundleName</key><string>SOLIDWORKS 2025 V3</string>
<key>CFBundleDisplayName</key><string>SOLIDWORKS 2025 V3 Experimental</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundleShortVersionString</key><string>0.1</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
</dict></plist>
PLIST
cat > "$service/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.swv3.native.surface-lab</string>
<key>CFBundleExecutable</key><string>SurfaceService</string>
<key>CFBundlePackageType</key><string>XPC!</string>
<key>XPCService</key><dict><key>ServiceType</key><string>Application</string></dict>
</dict></plist>
PLIST
x86_64-w64-mingw32-gcc -municode -O2 -Wall -Wextra -Werror "$root/tools/solidworks-bench/Probe.c" \
    -o "$app/Contents/Resources/probe.exe" -lole32 -loleaut32 -loleacc -luuid
xcrun clang -target x86_64-apple-macos14 -O2 -fobjc-arc -Wall -Wextra -Werror -DSW_SURFACE_PRODUCER \
    "$source_dir/SurfaceProbe.m" -o "$service/Contents/MacOS/SurfaceService" \
    -framework Foundation -framework IOSurface -framework Metal
xcrun clang -target arm64-apple-macos14 -O2 -fobjc-arc -Wall -Wextra -Werror \
    -c "$source_dir/SurfaceProbe.m" -o "$scratch/SurfaceProbe.o"
xcrun swiftc -target arm64-apple-macos14 -swift-version 6 -O -whole-module-optimization \
    -import-objc-header "$source_dir/SurfaceProbe.h" -framework Metal -framework IOSurface \
    "$source_dir/"*.swift "$scratch/SurfaceProbe.o" -o "$app/Contents/MacOS/SWV3Native"
codesign --force --sign - "$service"
codesign --force --sign - "$app"
codesign --verify --strict --deep "$app"

if [[ ${1:-} == --surface-check ]]; then
    "$app/Contents/MacOS/SWV3Native" --surface-check
    exit
fi
if pgrep -x SWV3Native >/dev/null; then
    echo "Close the experimental wrapper before replacing its bundle." >&2
    exit 1
fi
finished="$dist/$label.app"
if [[ -e "$finished" ]]; then mv "$finished" "$scratch/previous.app"; fi
if ! mv "$app" "$finished"; then
    if [[ -e "$scratch/previous.app" ]]; then mv "$scratch/previous.app" "$finished"; fi
    exit 1
fi
printf '%s\n' "$finished"
if [[ ${1:-} == --run ]]; then
    shift
    /usr/bin/open -n "$finished" --args "$@"
fi
