#!/bin/sh
# Run region_window.c with a CADMetalGL overlay built with cadmetalgl-buffer-regions.patch (the core) and
# cadmetalgl-buffer-regions-wine.patch (the Wine side), in Wine on a Mac, without SOLIDWORKS. Makes a prefix of its
# own in the work folder.
#
#   WINE=/path/to/MacOS/wine LLVM_BIN=/path/to/llvm-mingw/bin sh run-window.sh <overlay> <work folder>
set -eu
overlay=$(cd "$1" && pwd -P)
mkdir -p "$2"
work=$(cd "$2" && pwd -P)
here=$(cd "$(dirname "$0")" && pwd -P)
: "${WINE:?the wine of a MetalSharp Wine app}" "${LLVM_BIN:?the bin folder of llvm-mingw}"
"$LLVM_BIN/x86_64-w64-mingw32-clang" -O2 -Wall -Werror "$here/region_window.c" -lopengl32 -lgdi32 -luser32 \
    -o "$work/region_window.exe"
# Next to the program, where launch.py puts them for SOLIDWORKS.
cp "$overlay/aarch64-windows/opengl32.dll" "$overlay/aarch64-windows/cadmetalgl.dll" "$work/"
export WINEPREFIX="$work/prefix" WINEDLLPATH="$overlay" WINEDLLOVERRIDES="opengl32=n,b;cadmetalgl=n,b;mscoree=;mshtml=" \
    WINEDEBUG=-all WINEMETALGL_LOG=wine:3,pe:3,surface:3
[ -d "$WINEPREFIX" ] || "$WINE" wineboot -i > "$work/wineboot.log" 2>&1
status=0
WINEMETALGL_BUFFER_REGION=1 "$WINE" "$work/region_window.exe" > "$work/offered.log" 2>&1 || status=$?
REGION_NOT_OFFERED=1 "$WINE" "$work/region_window.exe" > "$work/not-offered.log" 2>&1 || status=$?
grep -hE "^(ok|FAILED)|buffer region" "$work/offered.log" "$work/not-offered.log" ||
    cat "$work/offered.log" "$work/not-offered.log"
exit $status
