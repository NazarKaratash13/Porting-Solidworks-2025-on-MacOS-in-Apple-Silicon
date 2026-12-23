#!/bin/sh
# Try the smoother, quicker 3D view in SOLIDWORKS without changing the installed app: builds CADMetalGL with
#   ui-lab/patches/cadmetalgl-finer-shadows.patch      the shadow of the model in a map twice as fine or finer
#   ui-lab/patches/cadmetalgl-still-samples-over.patch no more still samples once a highlight has drawn over them
#   ui-lab/patches/cadmetalgl-still-frames-count.patch the Wine side: that, and all 16 in large assemblies too
# on top of the released patches, among them those of v0.9.1 that made the view smooth:
#   patches/cadmetalgl-smooth-present.patch   smooth edges, no queue of frames, sRGB, cheaper 4x
#   patches/cadmetalgl-still-samples.patch    16 samples per pixel once the view stands still (the core)
#   patches/cadmetalgl-still-frames.patch     the same, the Wine side: asks SOLIDWORKS for those frames
#   patches/cadmetalgl-geometry-scratch.patch 64 MB instead of over 1 GB for the outlines SOLIDWORKS draws at rest
# runs the core's tests and starts SOLIDWORKS once from a copy of the app's overlay. Same options as
# try-line-stipple.sh, which does the work.
#
#   LLVM_BIN=/path/to/llvm-mingw/bin WINE_HEADERS=/path/to/metalsharp-wine \
#       sh experiments/native-arm64-fex/try-smooth-view.sh [launch.py options]
#
# Without those two folders, only the core is new, and the Wine side stays the installed app's.
# To compare, turn a part of it off:
#   --gl-env WINEMETALGL_SHADOW_MAP_SCALE=1  shadows as coarse as SOLIDWORKS asked for (up to 4: finer still)
#   --gl-env WINEMETALGL_STILL_SAMPLES=0   a still view stays as SMAA smoothed it (4 to 64: that many samples)
#   --gl-env WINEMETALGL_SMAA=0            edges as SOLIDWORKS drew them
#   --gl-env WINEMETALGL_LOW_LATENCY=0     frames queue up behind the GPU, as before
#   --gl-env WINEMETALGL_SRGB_LAYER=0      colours in the display's own space, as before
# --gl-stats writes frame times to the session log; --gl-log perf:2,wine:3,pe:3,surface:3 also when a still view
# got its samples, or why not, texture:2 what the shadow map is; --smooth-view is SOLIDWORKS' own 4x anti-aliasing,
# which SMAA leaves alone and still samples multiply. TRY_PREFIX: a copy of the prefix to run in.
#
# What it costs on this GPU, without SOLIDWORKS (after --build-only; TRY_CORE_WORK is ~/swlab/smooth-view):
#   WMGL_BENCH_WINDOW=3516x2024 ~/swlab/smooth-view/core/wmgl_gpu_tests gpu_bench_window
#   WMGL_BENCH_EDGES=8400000 ~/swlab/smooth-view/core/wmgl_gpu_tests gpu_bench_edges       (the outlines at rest)
#   WMGL_BENCH_SHADOW=2000000 ~/swlab/smooth-view/core/wmgl_gpu_tests gpu_bench_shadow    (triangles in the shadow map)
# Whether a still window is drawn again in Wine, without SOLIDWORKS: ui-lab/tests/still-samples/run-window.sh.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
export TRY_CORE_NAME=smooth-view TRY_CORE_PATCHES="${TRY_CORE_PATCHES:-} cadmetalgl-finer-shadows cadmetalgl-still-samples-over"
if [ -n "${LLVM_BIN:-}" ] && [ -n "${WINE_HEADERS:-}" ]; then
    export TRY_BRIDGE_PATCHES="${TRY_BRIDGE_PATCHES:-} still-frames-count"  # after others to try with it
fi
mode=""
case "${1:-}" in
    --remove|--build-only) exec sh "$guide/try-line-stipple.sh" "$@" ;;
    --capture|--prepare) mode=$1; shift ;;
esac
# shellcheck disable=SC2086
exec sh "$guide/try-line-stipple.sh" $mode --graphics balanced --gl-env WINEMETALGL_SMAA=1 \
    --gl-env WINEMETALGL_STILL_SAMPLES=16 --gl-env WINEMETALGL_SHADOW_MAP_SCALE=2 "$@"
