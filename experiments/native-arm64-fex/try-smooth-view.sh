#!/bin/sh
# Try the smoother, quicker 3D view (ui-lab/patches/cadmetalgl-smooth-present.patch) in SOLIDWORKS without
# changing the installed app: builds the CADMetalGL core with it, runs the core's tests and starts SOLIDWORKS
# once from a copy of the app's overlay. Same options as try-line-stipple.sh, which does the work.
#
#   sh experiments/native-arm64-fex/try-smooth-view.sh [launch.py options]
#
# To compare, turn a part of it off:
#   --gl-env WINEMETALGL_SMAA=0          edges as SOLIDWORKS drew them
#   --gl-env WINEMETALGL_LOW_LATENCY=0   frames queue up behind the GPU, as before
#   --gl-env WINEMETALGL_SRGB_LAYER=0    colours in the display's own space, as before
# --gl-stats writes frame times to the session log; --smooth-view is SOLIDWORKS' own 4x anti-aliasing,
# which SMAA leaves alone.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
export TRY_CORE_NAME=smooth-view TRY_CORE_PATCHES=cadmetalgl-smooth-present
case "${1:-}" in
    --remove|--build-only) exec sh "$guide/try-line-stipple.sh" "$@" ;;
    --capture) shift; set -- --capture --graphics balanced --gl-env WINEMETALGL_SMAA=1 "$@" ;;
    *) set -- --graphics balanced --gl-env WINEMETALGL_SMAA=1 "$@" ;;
esac
exec sh "$guide/try-line-stipple.sh" "$@"
