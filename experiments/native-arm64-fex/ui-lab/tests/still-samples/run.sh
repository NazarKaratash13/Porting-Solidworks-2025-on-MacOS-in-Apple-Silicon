#!/bin/sh
# Build and run tests/wine/still_test.c of cadmetalgl-still-frames.patch: when a still view is asked for more
# frames, and when not. Any Wine will do, no OpenGL, no Mac:
#
#   sh run.sh <WineMetalGL 72df1b5 with the release patches> <empty work folder>
#
# Needs x86_64-w64-mingw32-gcc, python3 and wine (WINE names another one).
set -eu
source=$1 work=$2
cc=${CC:-x86_64-w64-mingw32-gcc}
python3 "$source/tools/gen/wine_gen.py" --registry "$source/third_party/khronos/gl.xml" \
    --extensions "$source/tools/gen/extensions.txt" --out "$work" > /dev/null
$cc -O2 -Wall -Werror -I"$source/src/wine/include" -I"$source/src/wine/pe" -I"$work" \
    "$source/tests/wine/still_test.c" "$source/src/wine/pe/still.c" -luser32 -o "$work/still_test.exe"
exec "${WINE:-wine}" "$work/still_test.exe"
