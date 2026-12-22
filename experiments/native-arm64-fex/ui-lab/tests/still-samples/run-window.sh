#!/bin/sh
# Run still_window.c with a CADMetalGL overlay in Wine on a Mac: the whole way from a paint to the picture on
# screen, without SOLIDWORKS. Makes a prefix of its own in the work folder.
#
#   WINE=/path/to/MacOS/wine LLVM_BIN=/path/to/llvm-mingw/bin sh run-window.sh <overlay> <work folder>
set -eu
overlay=$(cd "$1" && pwd -P)
mkdir -p "$2"
work=$(cd "$2" && pwd -P)
here=$(cd "$(dirname "$0")" && pwd -P)
: "${WINE:?the wine of a MetalSharp Wine app}" "${LLVM_BIN:?the bin folder of llvm-mingw}"
"$LLVM_BIN/x86_64-w64-mingw32-clang" -O2 -Wall -Werror "$here/still_window.c" -lopengl32 -lgdi32 -luser32 \
    -o "$work/still_window.exe"
# Next to the program, where launch.py puts them for SOLIDWORKS.
cp "$overlay/aarch64-windows/opengl32.dll" "$overlay/aarch64-windows/cadmetalgl.dll" "$work/"
export WINEPREFIX="$work/prefix" WINEDLLPATH="$overlay" WINEDLLOVERRIDES="opengl32=n,b;cadmetalgl=n,b;mscoree=;mshtml=" \
    WINEDEBUG=-all WINEMETALGL_SMAA=1 WINEMETALGL_STILL_SAMPLES="${WINEMETALGL_STILL_SAMPLES:-16}" \
    WINEMETALGL_LOG=wine:3,pe:3,surface:3
[ -d "$WINEPREFIX" ] || "$WINE" wineboot -i > "$work/wineboot.log" 2>&1
status=0
"$WINE" "$work/still_window.exe" > "$work/still_window.log" 2>&1 || status=$?
grep -E "^(ok|FAILED)|still sample" "$work/still_window.log" || cat "$work/still_window.log"
exit $status
