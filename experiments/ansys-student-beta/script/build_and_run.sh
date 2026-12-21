#!/bin/bash
set -euo pipefail
source_dir=$(cd "$(dirname "$0")/.." && pwd)
repo=$(cd "$source_dir/../.." && pwd)
out="$repo/work/ansys-beta-app"
app="$out/CAD Launcher Beta.app"
mkdir -p "$out"
stage=$(/usr/bin/mktemp -d "$out/.build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
bundle="$stage/CAD Launcher Beta.app"
mkdir -p "$bundle/Contents/MacOS"
/usr/bin/clang++ -std=c++20 -Wall -Wextra -Werror -fobjc-arc -O2 -framework Foundation -framework AppKit \
    "$source_dir/Session.mm" "$source_dir/main.mm" -o "$bundle/Contents/MacOS/CADLauncherBeta"
python3 - "$bundle/Contents/Info.plist" <<'PY'
import os, plistlib, sys
values = dict(CFBundlePackageType="APPL", CFBundleExecutable="CADLauncherBeta",
              CFBundleIdentifier="org.swv3.cad-launcher.beta", CFBundleName="CAD Launcher Beta",
              CFBundleShortVersionString="0.7.5.25", CFBundleVersion="0.7.5.25",
              LSMinimumSystemVersion="15.0", NSPrincipalClass="NSApplication")
for env, key in {"CAD_BETA_LAB": "CADBetaLabRoot", "CAD_BETA_RUNTIME": "CADBetaWineRuntime",
                 "CAD_BETA_SETUP_PROBE": "CADBetaSetupProbe", "CAD_BETA_INSTALL_ROOM": "CADBetaInstallRoom"}.items():
    if env in os.environ:
        values[key] = int(os.environ[env]) if env.endswith("_ROOM") else os.path.abspath(os.environ[env])
with open(sys.argv[1], "wb") as output:
    plistlib.dump(values, output)
PY
/usr/bin/codesign --force --sign - "$bundle"
if /bin/ps -axo command= | /usr/bin/awk -v executable="$app/Contents/MacOS/CADLauncherBeta" '$0 == executable { busy=1 } END { exit !busy }'; then
    echo "Close the running CAD Launcher Beta before rebuilding." >&2
    exit 1
fi
if [[ -e "$app" ]]; then rm -rf -- "$app"; fi
mv "$bundle" "$app"
/usr/bin/codesign --verify --strict "$app"
printf '%s\n' "$app"
if [[ ${1:-} != --build-only ]]; then /usr/bin/open "$app"; fi
