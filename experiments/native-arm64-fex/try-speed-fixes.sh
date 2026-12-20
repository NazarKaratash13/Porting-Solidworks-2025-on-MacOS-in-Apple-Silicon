#!/bin/sh
# Try the startup and opening speed fixes in SOLIDWORKS without changing the installed app:
#   1. builds the patched Wine modules with ui-lab/CADNativeUI/build_pe.py from the laboratory's
#      MetalSharp Wine build tree (LAB, default ~/swlab/experiments/native-arm64-fex):
#        user32.dll: user32-mdi-children.patch + user32-hook-module-cache.patch
#      (each module is built once and kept in the work folder until a patch changes),
#   2. copies the app's CADNativeUI release package to "release-speed" in Application Support with
#      the new modules in it and their checksums in its manifest,
#   3. starts SOLIDWORKS once from the app's engine with a session config that names that copy.
# The launcher keeps using its own package; quit SOLIDWORKS in the launcher first.
#
#   sh experiments/native-arm64-fex/try-speed-fixes.sh [launch.py options]   (default: --graphics balanced)
#   sh experiments/native-arm64-fex/try-speed-fixes.sh --control [options]   (same way, the app's own modules:
#                                                                             the measurement to compare with)
#   sh experiments/native-arm64-fex/try-speed-fixes.sh --build-only          (build and stage, no SOLIDWORKS)
#   sh experiments/native-arm64-fex/try-speed-fixes.sh --remove              (deletes the copies and the build)
#
# display-sweep speed --launch-command "sh …/try-speed-fixes.sh" times it (tools/display-sweep).
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
support="$HOME/Library/Application Support/SOLIDWORKS ARM64"
work=${SPEED_FIXES_WORK:-"$HOME/swlab/speed-fixes"}
lab=${LAB:-"$HOME/swlab/experiments/native-arm64-fex"}
release_copy="$support/release-speed"
session="$support/session-speed.json"
control="$support/session-speed-control.json"
mode=fixes
case "${1:-}" in
    --remove)
        rm -rf "$release_copy" "$session" "$control" "$work"
        echo "Removed $release_copy, the session configs and $work. The app was not changed."
        exit 0 ;;
    --control) mode=control; shift ;;
    --build-only) mode=build; shift ;;
esac
[ "$(uname -m)" = arm64 ] || { echo "Run this on Apple silicon." >&2; exit 1; }
[ -f "$support/session.json" ] || { echo "Start SOLIDWORKS once from the launcher first (no session.json)." >&2; exit 1; }
if [ "$mode" != build ] && pgrep -qf 'SLDWORKS.exe|sldworks.exe'; then echo "Quit SOLIDWORKS first." >&2; exit 1; fi
mkdir -p "$work"

# The app's package and engine, as its launcher last wrote them.
eval "$(/usr/bin/python3 -I - "$support/session.json" <<'EOF'
import json, shlex, sys
from pathlib import Path
config = json.load(open(sys.argv[1]))
release = config.get("cadnativeui_release")
if not release or not config.get("runtime_cache"):
    sys.exit("session.json has no CADNativeUI release package (cadnativeui_release, runtime_cache)")
print(f"release={shlex.quote(str(Path(release).resolve()))}")
print(f"engine={shlex.quote(str(Path(config['overlay']).resolve().parent))}")
EOF
)"

python=""
for candidate in "$engine/../python/bin/python3.11" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$candidate" ] && "$candidate" -I -c 'import sys,platform; sys.exit(not (sys.version_info >= (3, 11) and platform.machine() == "arm64"))'; then
        python=$candidate
        break
    fi
done
[ -n "$python" ] || { echo "No arm64 Python 3.11 or later." >&2; exit 1; }
[ "$#" -gt 0 ] || set -- --graphics balanced

if [ "$mode" = control ]; then
    /usr/bin/python3 -I -c 'import json,sys; c=json.load(open(sys.argv[1])); open(sys.argv[2],"w").write(json.dumps(c, indent=2))' \
        "$support/session.json" "$control"
    echo "Control run: the app's own Wine modules, started the same way."
    cd "$engine"
    exec "$python" -E -s -B launch.py --config "$control" "$@"
fi

# 1. The patched modules, rebuilt only when their patches change.
[ -d "$lab/.local/tools/wmi-build" ] || { echo "No laboratory Wine build tree in $lab/.local/tools/wmi-build (set LAB)." >&2; exit 1; }
cadnativeui="$guide/ui-lab/CADNativeUI"
stamp=$(cat "$cadnativeui/build_pe.py" "$cadnativeui/user32-mdi-children.patch" "$cadnativeui/user32-hook-module-cache.patch" | shasum -a 256 | cut -c1-16)
user32="$work/user32-$stamp.dll"
if [ ! -f "$user32" ]; then
    echo "Building user32.dll (log: $work/build-user32.log)..."
    # Not -I: build_pe.py imports build.py from its own folder.
    "$python" -E -s "$cadnativeui/build_pe.py" "$lab" user32 "$user32.tmp" > "$work/build-user32.log" 2>&1 ||
        { tail -40 "$work/build-user32.log"; rm -f "$user32.tmp"; exit 1; }
    mv "$user32.tmp" "$user32"
fi

# 2. The package copy with the new modules and their checksums.
rm -rf "$release_copy"
/bin/cp -c -R -p "$release" "$release_copy" 2>/dev/null || /bin/cp -R -p "$release" "$release_copy"
chmod -R u+w "$release_copy"
cp "$user32" "$release_copy/user32.dll"
/usr/bin/python3 -I - "$release_copy" "$support/session.json" "$session" <<'EOF'
import hashlib, json, sys
from pathlib import Path
copy, source, target = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
manifest_path = copy / "runtime-manifest.json"
manifest = json.loads(manifest_path.read_text())
for name, key in (("user32.dll", "user32"),):
    manifest[f"{key}_sha256"] = hashlib.sha256((copy / name).read_bytes()).hexdigest()
manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
config = json.loads(source.read_text())
config["cadnativeui_release"] = str(copy)
target.write_text(json.dumps(config, indent=2))
EOF
echo "Staged $release_copy (user32.dll: hook module looked up once)."
[ "$mode" = build ] && exit 0

echo "Starting SOLIDWORKS with the speed fixes. To undo: sh $0 --remove"
cd "$engine"
exec "$python" -E -s -B launch.py --config "$session" "$@"
