#!/bin/sh
# Try document windows that leave no trail over the 3D view of another one in SOLIDWORKS, without changing the
# installed app: SOLIDWORKS fills with magenta what other windows hide of a view, and CADMetalGL now keeps the picture
# that was there, as Windows does. Builds CADMetalGL as released with
#   ui-lab/patches/cadmetalgl-whole-picture.patch  the core keeps the picture of the hidden parts
#   ui-lab/patches/cadmetalgl-covered-view.patch   the Wine side says what is hidden, and no longer waits for a frame
# runs the core's tests and starts SOLIDWORKS once from a copy of the app's overlay. Same options as
# try-line-stipple.sh, which does the work.
#
#   LLVM_BIN=/path/to/llvm-mingw/bin WINE_HEADERS=/path/to/metalsharp-wine \
#       sh experiments/native-arm64-fex/try-covered-view.sh [launch.py options]
#
# Both patches are needed: without those two folders only the core is new, which changes nothing.
#   --gl-env WINEMETALGL_KEEP_COVERED=0   as before, for comparison
# Check: two assemblies side by side and overlapping, drag one's title bar slowly and quickly over the other's view;
# switch between maximized documents with Ctrl+Tab. No magenta, no strips of title bars, no picture of the other
# document. A panel closed over a view that stands still uncovers the model at once.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
export TRY_CORE_NAME=covered-view TRY_CORE_PATCHES="cadmetalgl-finer-shadows cadmetalgl-still-samples-over \
cadmetalgl-frame-compare cadmetalgl-scene-reuse cadmetalgl-whole-picture"
if [ -n "${LLVM_BIN:-}" ] && [ -n "${WINE_HEADERS:-}" ]; then
    export TRY_BRIDGE_PATCHES="still-frames-count reorder-holes moving-view covered-view"
fi
mode=""
case "${1:-}" in
    --remove|--build-only) exec sh "$guide/try-line-stipple.sh" "$@" ;;
    --capture|--prepare) mode=$1; shift ;;
esac
# shellcheck disable=SC2086
exec sh "$guide/try-line-stipple.sh" $mode --graphics balanced --gl-log wine:3 "$@"
