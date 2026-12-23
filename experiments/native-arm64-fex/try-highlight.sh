#!/bin/sh
# Find out how SOLIDWORKS draws the highlight under the pointer, without changing the installed app: builds
# CADMetalGL as released with
#   ui-lab/patches/cadmetalgl-frame-compare.patch        says which GL calls differ from one frame to the next (the core)
#   ui-lab/patches/cadmetalgl-buffer-regions.patch       WGL_ARB_buffer_region: a drawn scene kept and put back (the core)
#   ui-lab/patches/cadmetalgl-buffer-regions-wine.patch  the same, the Wine side: offers it to programs
# runs the core's tests and starts SOLIDWORKS once from a copy of the app's overlay. Same options as
# try-line-stipple.sh, which does the work.
#
#   LLVM_BIN=/path/to/llvm-mingw/bin WINE_HEADERS=/path/to/metalsharp-wine \
#       sh experiments/native-arm64-fex/try-highlight.sh [launch.py options]
#
# Without the two, only the core is new, and SOLIDWORKS is not offered regions.
# In SOLIDWORKS, with the view at rest:
#   touch ~/Library/Logs/WineMetalGL/compare-frames
# and move the pointer over faces without turning the view. The next 400 frames, or 60 seconds, are compared; the
# report is <program>-compare-<time>.txt in the same folder. It has names of calls, numbers and hashes, no shaders and
# nothing of the model. SOLIDWORKS is slower meanwhile.
# With --gl-log pe:3 the session log says "buffer region ... saved" and "restored" if SOLIDWORKS uses regions.
# Still samples are off: a scene saved in one of them would be shifted by a part of a pixel.
# The way through Wine without SOLIDWORKS: ui-lab/tests/buffer-region/run-window.sh.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
export TRY_CORE_NAME=highlight TRY_CORE_PATCHES="cadmetalgl-smooth-present cadmetalgl-still-samples \
cadmetalgl-geometry-scratch cadmetalgl-frame-compare cadmetalgl-buffer-regions"
if [ -n "${LLVM_BIN:-}" ] && [ -n "${WINE_HEADERS:-}" ]; then
    export TRY_BRIDGE_PATCHES="${TRY_BRIDGE_PATCHES:-} ancestor-regions still-frames buffer-regions-wine"
fi
mode=""
case "${1:-}" in
    --remove|--build-only) exec sh "$guide/try-line-stipple.sh" "$@" ;;
    --capture|--prepare) mode=$1; shift ;;
esac
# shellcheck disable=SC2086
exec sh "$guide/try-line-stipple.sh" $mode --graphics balanced --gl-env WINEMETALGL_SMAA=1 \
    --gl-env WINEMETALGL_STILL_SAMPLES=0 --gl-env WINEMETALGL_BUFFER_REGION=1 "$@"
