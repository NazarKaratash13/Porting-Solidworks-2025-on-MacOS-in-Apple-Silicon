#!/bin/sh
# Apply the corresponding source delta and compile the Apple Silicon overlay.
set -eu
guide=$(cd "$(dirname "$0")" && pwd -P)
[ "$#" -eq 4 ] || { echo "Usage: $0 CLEAN_WINEMETALGL WINE_HEADERS LLVM_MINGW_BIN NEW_WORK_DIR" >&2; exit 2; }
source=$(cd "$1" && pwd -P)
headers=$(cd "$2" && pwd -P)
llvm_bin=$(cd "$3" && pwd -P)
out=$4
base=72df1b5d59ec6d7e4e8eb0514c2f3779a8170321
[ "$(uname -m)" = arm64 ]
[ "$(git -C "$source" rev-parse HEAD)" = "$base" ]
[ -z "$(git -C "$source" status --porcelain --untracked-files=normal)" ]
[ -x "$llvm_bin/arm64ec-w64-mingw32-clang" ]
[ -x "$llvm_bin/i686-w64-mingw32-clang" ]
mkdir "$out"
out=$(cd "$out" && pwd -P)
mkdir "$out/source"
git -C "$source" archive "$base" | tar xf - -C "$out/source"
git -C "$out/source" apply --check "$guide/patches/winemetalgl-4.1.0-cadmetalgl.patch"
git -C "$out/source" apply "$guide/patches/winemetalgl-4.1.0-cadmetalgl.patch"
cmake -S "$out/source" -B "$out/core" -DWMGL_HOST_ONLY=ON -DWMGL_LTO=ON \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64
cmake --build "$out/core" --parallel "${CADMETALGL_BUILD_JOBS:-2}" --target wmgl_host_tests wmgl_gpu_tests
"$out/core/wmgl_host_tests"
"$out/core/wmgl_gpu_tests"
"${PYTHON:-python3}" "$guide/build-overlay.py" "$headers" --llvm-bin "$llvm_bin" \
    --core "$out/core/libwinemetalgl.dylib" --source "$out/source" --output "$out/overlay"
