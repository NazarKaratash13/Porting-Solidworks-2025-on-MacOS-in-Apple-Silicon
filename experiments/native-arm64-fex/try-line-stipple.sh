#!/bin/sh
# Try dashed lines (GL_LINE_STIPPLE, patches/cadmetalgl-line-stipple.patch) in SOLIDWORKS
# without changing the installed app:
#   1. builds the CADMetalGL core from pinned WineMetalGL 4.1.0 and the core patches,
#   2. runs its host tests and GPU tests (including compat_line_stipple),
#   3. copies the app's CADMetalGL overlay to "overlay-line-stipple" in Application Support
#      with the new core in it,
#   4. starts SOLIDWORKS once from the app's engine with that copy.
# The launcher keeps using its own overlay; quit SOLIDWORKS in the launcher first.
#
#   sh experiments/native-arm64-fex/try-line-stipple.sh [launch.py options]   (default: --graphics balanced)
#   sh experiments/native-arm64-fex/try-line-stipple.sh --capture [options]   (also records GL calls of a few frames)
#   sh experiments/native-arm64-fex/try-line-stipple.sh --build-only          (builds and tests without launching CAD)
#   sh experiments/native-arm64-fex/try-line-stipple.sh --prepare [options]   (all but the start: writes start.command)
#   sh experiments/native-arm64-fex/try-line-stipple.sh --remove              (deletes the copy and the build)
#
# Needs Xcode command line tools, cmake (brew install cmake) and network access to GitHub.
# WINEMETALGL_LINE_STIPPLE=0 turns the dashes off, WINEMETALGL_LINE_STIPPLE_SCALE=2 makes them
# twice as long (pass them as --gl-env NAME=VALUE).
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
support="$HOME/Library/Application Support/SOLIDWORKS ARM64"
# try-smooth-view.sh tries more patches in the same way, under a name of its own: TRY_CORE_PATCHES for the core,
# TRY_BRIDGE_PATCHES for the Wine side. TRY_PREFIX=/path/to/a/copy/of/the/prefix starts SOLIDWORKS in that copy,
# TRY_SESSION=/path/to/session.json starts it as that session of the app does. TRY_REUSE_CORE=1 keeps the core of
# the last build and its tests, for a change to the Wine side only.
name=${TRY_CORE_NAME:-line-stipple}
work=${TRY_CORE_WORK:-${LINE_STIPPLE_WORK:-"$HOME/swlab/$name"}}
overlay="$support/overlay-$name"
session="$support/session-$name.json"
# --capture (first option): also record a few frames of GL calls once SOLIDWORKS is up (CADMetalGL's
# frame capture, ~/Library/Logs/WineMetalGL/capture-frame) and sum up their line calls in frame-lines.txt.
capture=0
if [ "${1:-}" = --capture ]; then capture=1; shift; fi
prepare=0
if [ "${1:-}" = --prepare ]; then prepare=1; shift; fi
app_session=${TRY_SESSION:-"$support/session.json"}
if [ "${1:-}" = --remove ]; then
    rm -rf "$overlay" "$session" "$work"
    echo "Removed $overlay, $session and $work. The app was not changed."
    exit 0
fi
[ "$(uname -m)" = arm64 ] || { echo "Run this on Apple silicon." >&2; exit 1; }
command -v cmake >/dev/null || { echo "cmake is missing: brew install cmake" >&2; exit 1; }
if [ "${1:-}" != --build-only ]; then
    [ -f "$app_session" ] || { echo "Start SOLIDWORKS once from the launcher first (no session.json)." >&2; exit 1; }
    [ "$prepare" = 1 ] || ! pgrep -qf 'SLDWORKS.exe|sldworks.exe' || { echo "Quit SOLIDWORKS first." >&2; exit 1; }
fi

if [ -z "${TRY_REUSE_CORE:-}" ] || [ ! -f "$work/core/libwinemetalgl.dylib" ]; then
    base=72df1b5d59ec6d7e4e8eb0514c2f3779a8170321
    mkdir -p "$work"
    if [ "$(git -C "$work/source" rev-parse HEAD 2>/dev/null)" != "$base" ]; then
        rm -rf "$work/source"
        git init -q "$work/source"
        git -C "$work/source" fetch -q --depth 1 https://github.com/MetalSharp/WineMetalGL "$base"
        git -C "$work/source" checkout -q FETCH_HEAD
    fi
    git -C "$work/source" reset -q --hard "$base"
    git -C "$work/source" clean -qfdx
    for patch in winemetalgl-4.1.0-cadmetalgl cadmetalgl-gl4-realview-core cadmetalgl-transient-memory \
                 cadmetalgl-inline-geometry-shader cadmetalgl-gpu-texture-clear cadmetalgl-gpu-draw-count \
                 cadmetalgl-line-stipple cadmetalgl-smooth-present cadmetalgl-still-samples \
                 cadmetalgl-geometry-scratch ${TRY_CORE_PATCHES:-}; do
        # The core patches of the release inputs, in order (ui-lab/patches holds unreleased experiments).
        file="$guide/patches/$patch.patch"
        [ -f "$file" ] || file="$guide/ui-lab/patches/$patch.patch"
        git -C "$work/source" apply "$file"
    done
    echo "Building the CADMetalGL core (log: $work/build.log)..."
    cmake -S "$work/source" -B "$work/core" -DWMGL_HOST_ONLY=ON -DWMGL_LTO=ON -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_OSX_ARCHITECTURES=arm64 > "$work/build.log" 2>&1 || { tail -30 "$work/build.log"; exit 1; }
    cmake --build "$work/core" --parallel "${CADMETALGL_BUILD_JOBS:-4}" \
        --target winemetalgl_core wmgl_host_tests wmgl_gpu_tests >> "$work/build.log" 2>&1 || { tail -40 "$work/build.log"; exit 1; }
    "$work/core/wmgl_host_tests" > "$work/host-tests.log" 2>&1 || { grep -E "FAIL|failed" "$work/host-tests.log"; exit 1; }
    tail -1 "$work/host-tests.log"
    "$work/core/wmgl_gpu_tests" compat_line_stipple > "$work/gpu-stipple.log" 2>&1 || { cat "$work/gpu-stipple.log"; exit 1; }
    grep -E "compat_line_stipple" "$work/gpu-stipple.log"
    # Every GPU test, for regressions (their failures are reported, not fatal).
    if "$work/core/wmgl_gpu_tests" > "$work/gpu-tests.log" 2>&1; then tail -1 "$work/gpu-tests.log"
    else echo "Some GPU tests failed ($work/gpu-tests.log):"; grep -E "^FAIL" "$work/gpu-tests.log" | head -20; fi
fi

if [ -n "${TRY_BRIDGE_PATCHES:-}" ]; then
    # The Wine side of CADMetalGL as the release builds it (launcher/README.md), and these patches.
    : "${LLVM_BIN:?the bin folder of llvm-mingw}" "${WINE_HEADERS:?a MetalSharp Wine folder with include/wine/windows}"
    rm -rf "$work/bridge" "$work/overlay"
    cp -R "$work/source" "$work/bridge"
    for patch in window-shape-holes swap-copy choose-swap-copy moving-holes four-samples sharp-reflections window-size \
                 ancestor-regions still-frames $TRY_BRIDGE_PATCHES; do
        file="$guide/patches/cadmetalgl-$patch.patch"
        [ -f "$file" ] || file="$guide/ui-lab/patches/cadmetalgl-$patch.patch"
        # The core patches have the change to driver.h already.
        git -C "$work/bridge" apply --whitespace=nowarn --exclude=include/winemetalgl/driver.h "$file"
    done
    echo "Building the Wine side (log: $work/bridge.log)..."
    /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' && builder=/usr/bin/python3 || builder=python3
    "$builder" "$guide/build-overlay.py" "$WINE_HEADERS" --llvm-bin "$LLVM_BIN" --core "$work/core/libwinemetalgl.dylib" \
        --source "$work/bridge" --output "$work/overlay" > "$work/bridge.log" 2>&1 || { tail -40 "$work/bridge.log"; exit 1; }
fi

if [ "${1:-}" = --build-only ]; then
    printf '%s\n' "$work/core/libwinemetalgl.dylib"
    if [ -n "${TRY_BRIDGE_PATCHES:-}" ]; then printf '%s\n' "$work/overlay"; fi
    exit 0
fi

# The app's overlay, as its launcher last wrote it, copied with the new core.
current=$(/usr/bin/python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["overlay"])' "$app_session")
engine=$(dirname "$current")
rm -rf "$overlay"
cp -R "$current" "$overlay"
chmod -R u+w "$overlay"
if [ -n "${TRY_BRIDGE_PATCHES:-}" ]; then
    # Not opengl32.dll: the app keeps its forwarders.
    for file in aarch64-windows/cadmetalgl.dll i386-windows/cadmetalgl.dll aarch64-unix/cadmetalgl.so; do
        cp "$work/overlay/$file" "$overlay/$file"
    done
fi
dylib="$overlay/aarch64-unix/libcadmetalgl.dylib"
cp "$work/core/libwinemetalgl.dylib" "$dylib"
/usr/bin/install_name_tool -id @rpath/libcadmetalgl.dylib "$dylib"
/usr/bin/codesign --force --sign - --timestamp=none "$dylib"
/usr/bin/python3 -I - "$overlay" "$app_session" "$session" "${TRY_PREFIX:-}" <<'EOF'
import hashlib, json, sys
from pathlib import Path
overlay, source, target = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
digests = {name: hashlib.sha256((overlay / name).read_bytes()).hexdigest()
           for name in ("aarch64-unix/libcadmetalgl.dylib", "aarch64-unix/cadmetalgl.so",
                        "aarch64-windows/cadmetalgl.dll", "i386-windows/cadmetalgl.dll")}
if (overlay / "SHA256SUMS").is_file():
    lines = []
    for line in (overlay / "SHA256SUMS").read_text().splitlines():
        h, item = line.split(None, 1)
        lines.append(f"{digests.get(item.removeprefix('./'), h)}  {item}")
    (overlay / "SHA256SUMS").write_text("\n".join(lines) + "\n")
else:
    manifest = json.loads((overlay / "manifest.json").read_text())
    manifest.update(digests)
    (overlay / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
config = json.loads(source.read_text())
config["overlay"] = str(overlay)
config["prefix"] = sys.argv[4] or config["prefix"]
target.write_text(json.dumps(config, indent=2))
EOF

# -B: the app's own Python would write __pycache__ into the app, which breaks its code signature.
python=""
for candidate in "$engine/../python/bin/python3.11" /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$candidate" ] && "$candidate" -I -B -c 'import sys,platform; sys.exit(not (sys.version_info >= (3, 11) and platform.machine() == "arm64"))'; then
        python=$candidate
        break
    fi
done
[ -n "$python" ] || { echo "No arm64 Python 3.11 or later." >&2; exit 1; }
[ "$#" -gt 0 ] || set -- --graphics balanced
if [ "$prepare" = 1 ]; then
    "$python" -I -B - "$work" "$engine" "$python" "$session" "$@" > "$work/start.command" <<'EOF'
import shlex, sys
work, engine, python, session, *options = sys.argv[1:]
print(f"""#!/bin/sh
# Starts SOLIDWORKS once with the CADMetalGL in {session}. The app stays as it is.
if pgrep -qf 'SLDWORKS.exe|sldworks.exe'; then echo "Quit SOLIDWORKS first, then open this file again."; exit 1; fi
cd {shlex.quote(engine)} || exit 1
{shlex.join([python, "-E", "-s", "-B", "launch.py", "--config", session, *options])} 2>&1 | tee {shlex.quote(work + "/session.log")}""")
EOF
    chmod +x "$work/start.command"
    echo "Ready. Open this file to start SOLIDWORKS with the $name core: $work/start.command"
    exit 0
fi
echo "Starting SOLIDWORKS with the $name core. To undo: run this script again with --remove."
if [ "$name" = line-stipple ]; then
    echo "Check: a part with a hole, View > Display > Hidden Lines Visible; a sketch with a centerline or construction"
    echo "line. With --gl-log draw:2 the summary after SOLIDWORKS quits says which path its lines took."
fi
cd "$engine"
frames_dir="$HOME/Library/Logs/WineMetalGL"
capturer=""
if [ "$capture" = 1 ]; then
    mkdir -p "$frames_dir"
    touch "$work/.capture-start"
    echo "Frame capture starts in 60 s: open the drawing and keep panning or zooming it for two minutes."
    ( sleep 60; n=0; while [ $n -lt 6 ]; do touch "$frames_dir/capture-frame"; sleep 15; n=$((n + 1)); done ) &
    capturer=$!
fi
"$python" -E -s -B launch.py --config "$session" "$@" 2>&1 | tee "$work/session.log" || true
if [ -n "$capturer" ]; then
    kill "$capturer" 2>/dev/null || true
    rm -f "$frames_dir/capture-frame"
    : > "$work/frame-lines.txt"
    for frame in $(find "$frames_dir" -name '*-frame-*.txt' -newer "$work/.capture-start" | sort); do
        echo "== $frame ($(wc -l < "$frame") calls)" >> "$work/frame-lines.txt"
        grep -E "glLineStipple|cap 0xb24\)|glPushAttrib|glPopAttrib|glCallList|glLineWidth|glUseProgram\(|glPolygonMode|glBegin\(|glDraw" "$frame" |
            sed -E 's/^[^g]*(gl[A-Za-z]+)/\1/' | uniq -c | head -400 >> "$work/frame-lines.txt"
    done
    echo "--- GL line calls of the captured frames: $work/frame-lines.txt ($(grep -c '^==' "$work/frame-lines.txt") frames)"
fi
# What CADMetalGL said about GL_LINE_STIPPLE (needs --gl-log draw:2), here and in the newest session log.
latest=$(ls -t "$HOME/Library/Logs/SOLIDWORKS-ARM64"/session-*.log 2>/dev/null | head -1 || true)
said=$(grep -h "GL_LINE_STIPPLE" "$work/session.log" ${latest:+"$latest"} 2>/dev/null |
       sed -E 's/^.*(lines \(mode|GL_LINE_STIPPLE is on|GL_LINE_STIPPLE drawn)/\1/' | sort | uniq -c || true)
printf '%s\n' "$said" > "$work/line-paths.txt"
echo "--- GL_LINE_STIPPLE in this session:"
echo "${said:-nothing: no line draw was logged (was --gl-log draw:2 given?)}"
echo "(saved to $work/line-paths.txt)"
