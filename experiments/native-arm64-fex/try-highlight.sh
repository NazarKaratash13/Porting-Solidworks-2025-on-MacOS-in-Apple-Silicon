#!/bin/sh
# Try an instant highlight under the pointer in SOLIDWORKS without changing the installed app: SOLIDWORKS draws the
# whole model again at every step of the highlight. Builds CADMetalGL as released with
#   ui-lab/patches/cadmetalgl-frame-compare.patch  says which GL calls differ from one frame to the next
#   ui-lab/patches/cadmetalgl-scene-reuse.patch    keeps a scene drawn twice alike instead of drawing it again
# runs the core's tests and starts SOLIDWORKS once from a copy of the app's overlay. Same options as
# try-line-stipple.sh, which does the work.
#
#   LLVM_BIN=/path/to/llvm-mingw/bin WINE_HEADERS=/path/to/metalsharp-wine \
#       sh experiments/native-arm64-fex/try-highlight.sh [launch.py options]
#
# Without those two folders, only the core is new, and the Wine side stays the installed app's. Unreleased patches to
# try together with these go before them: TRY_CORE_PATCHES="cadmetalgl-..." TRY_BRIDGE_PATCHES="...".
#
# By default nothing is reused yet: every scene is drawn, and the session log says how often reuse would have shown
# the same picture, and what stood in its way otherwise.
#   --gl-env WINEMETALGL_SCENE_REUSE=1   really reuse scenes (try it once the log of a session shows no mistakes)
#   --gl-env WINEMETALGL_SCENE_REUSE=0   off, as in the core without this script
# Also while SOLIDWORKS runs (1, verify or 0): echo 1 > ~/Library/Logs/WineMetalGL/scene-reuse
# To see which calls differ: touch ~/Library/Logs/WineMetalGL/compare-frames with the view at rest, and move the pointer
# over faces. The next 400 frames, or 60 seconds, are compared; the report is <program>-compare-<time>.txt in the same
# folder. It has names of calls, numbers and hashes, no shaders and nothing of the model. SOLIDWORKS is slower meanwhile.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
export TRY_CORE_NAME=highlight TRY_CORE_PATCHES="cadmetalgl-smooth-present cadmetalgl-still-samples \
cadmetalgl-geometry-scratch ${TRY_CORE_PATCHES:-} cadmetalgl-frame-compare cadmetalgl-scene-reuse"
if [ -n "${LLVM_BIN:-}" ] && [ -n "${WINE_HEADERS:-}" ]; then
    export TRY_BRIDGE_PATCHES="ancestor-regions still-frames ${TRY_BRIDGE_PATCHES:-}"
fi
mode=""
case "${1:-}" in
    --remove|--build-only) exec sh "$guide/try-line-stipple.sh" "$@" ;;
    --capture|--prepare) mode=$1; shift ;;
esac
# shellcheck disable=SC2086
exec sh "$guide/try-line-stipple.sh" $mode --graphics balanced --gl-env WINEMETALGL_SMAA=1 \
    --gl-env WINEMETALGL_STILL_SAMPLES=16 --gl-env WINEMETALGL_SCENE_REUSE=verify --gl-log perf:2 "$@"
