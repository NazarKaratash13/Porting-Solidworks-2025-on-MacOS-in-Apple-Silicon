#!/bin/bash
# Builds the launcher app: Rust core → Swift app → .app bundle → signature.
#
#   scripts/build.sh                    preview build (default): build/Port Launcher Preview.app
#   scripts/build.sh --production       production bundle (bundle id and update keys of release.json)
#   scripts/build.sh --debug            debug Swift build, faster to compile
#   IDENTITY="SOLIDWORKS ARM64 Release" KEYCHAIN=… scripts/build.sh --production   sign with the release certificate
#
# Needs Xcode command-line tools (Swift 6) and Rust (cargo).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODE=preview
CONFIG=release
for arg in "$@"; do
  case "$arg" in
    --production) MODE=production ;;
    --debug) CONFIG=debug ;;
    *) echo "unknown option $arg" >&2; exit 2 ;;
  esac
done

VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/core/Cargo.toml" | head -1)"
BUILD_NUMBER="$(date +%Y%m%d%H%M)"
if [[ $MODE == production ]]; then
  NAME="${APP_NAME:-SOLIDWORKS 2025}"
  BUNDLE_ID="org.swv3.arm64-fex"     # the 0.7.x id: its updater accepts only this
  PREVIEW=false
else
  NAME="Port Launcher Preview"
  BUNDLE_ID="org.port.launcher.preview"
  PREVIEW=true
fi
OUT="$ROOT/build"
APP="$OUT/$NAME.app"

echo "▸ core (Rust)"
# The C code inside the core (libgit2) must run where the app does.
export MACOSX_DEPLOYMENT_TARGET=14.0
cargo build --release --quiet --manifest-path "$ROOT/core/Cargo.toml"
# A broken catalog or a missing key stops the build; untranslated keys (they fall back) only warn.
if ! L10N="$("$ROOT/core/target/release/port-cli" l10n-check --swift "$ROOT/app/Sources")"; then
  echo "$L10N" >&2; echo "localization check failed" >&2; exit 1
fi
echo "$L10N" | grep -v '^warning' || true

echo "▸ app (Swift, $CONFIG)"
# A failed compile must not bundle the previous binary.
if ! SWIFT_LOG="$(swift build --package-path "$ROOT/app" -c "$CONFIG" --arch arm64 2>&1)"; then
  echo "$SWIFT_LOG" | grep -E 'error' >&2 || echo "$SWIFT_LOG" >&2
  echo "Swift build failed" >&2; exit 1
fi
echo "$SWIFT_LOG" | grep -E 'error|warning: unre|Build' | grep -v '^\[' || true
BIN="$(swift build --package-path "$ROOT/app" -c "$CONFIG" --arch arm64 --show-bin-path)/PortLauncher"
[[ -x "$BIN" ]] || { echo "Swift build failed" >&2; exit 1; }

echo "▸ bundle $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/PortLauncher"

# Icon from assets/app-icon.png.
ICONSET="$OUT/AppIcon.iconset"
rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for s in 16 32 64 128 256 512; do
  sips -z $s $s "$ROOT/assets/app-icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  d=$((s * 2)); sips -z $d $d "$ROOT/assets/app-icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

# Languages: the system localizes its own menus only for languages the bundle declares.
LANGS=()
for f in "$ROOT"/locales/*.json; do
  id="$(basename "$f" .json)"; LANGS+=("$id")
  mkdir -p "$APP/Contents/Resources/$id.lproj"
  printf '"CFBundleDisplayName" = "%s";\n' "$NAME" > "$APP/Contents/Resources/$id.lproj/InfoPlist.strings"
done

PLIST="$APP/Contents/Info.plist"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>PortLauncher</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$BUILD_NUMBER</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundleDevelopmentRegion</key><string>en</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.graphics-design</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSSupportsAutomaticTermination</key><false/>
  <key>PortPreview</key><$PREVIEW/>
  <key>PortRepository</key><string>NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon</string>
  <key>PortUpdateProduct</key><string>org.swv3.arm64-fex</string>
</dict></plist>
EOF
plutil -insert CFBundleLocalizations -json "$(printf '%s\n' "${LANGS[@]}" | python3 -c 'import json,sys; print(json.dumps([l.strip() for l in sys.stdin if l.strip()]))')" "$PLIST"

if [[ $MODE == production ]]; then
  RELEASE="$ROOT/release.json"
  [[ -f "$RELEASE" ]] || { echo "production needs release.json (repository, update_keys)" >&2; exit 1; }
  REPO="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["repository"])' "$RELEASE")"
  plutil -replace PortRepository -string "$REPO" "$PLIST"
  plutil -insert PortUpdateFeeds -json "[\"https://github.com/$REPO/releases/latest/download/update.json\"]" "$PLIST"
  plutil -insert PortUpdateKeys -json "$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["update_keys"]))' "$RELEASE")" "$PLIST"
  # The 0.7.x updater reads these names: keep them so a later 0.7.x copy can still update.
  plutil -insert SWUpdateFeeds -json "[\"https://github.com/$REPO/releases/latest/download/update.json\"]" "$PLIST"
  plutil -insert SWUpdateKeys -json "$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))["update_keys"]))' "$RELEASE")" "$PLIST"
  plutil -insert CFBundleDocumentTypes -json "$("$ROOT/core/target/release/port-cli" catalog-doc-types | tr -d '\n')" "$PLIST"
fi
plutil -lint "$PLIST" >/dev/null

echo "▸ sign"
if [[ -n "${IDENTITY:-}" ]]; then
  codesign --force --options runtime --timestamp=none --sign "$IDENTITY" ${KEYCHAIN:+--keychain "$KEYCHAIN"} "$APP"
else
  codesign --force --sign - "$APP"
fi
codesign --verify --strict "$APP"
echo "✓ $APP ($VERSION, $MODE, $(du -sh "$APP" | cut -f1))"
