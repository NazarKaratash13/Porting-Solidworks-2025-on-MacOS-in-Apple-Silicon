#!/bin/sh
# Private, compact ARM64EC cache. Usage: cnc-build-ec.sh <module.dll> [lifter options...]
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
dll=$1
shift
# llvm-mingw: CNC_MINGW, else the lab toolchain next to this project (as a sibling of experiments/ or inside it)
tc=.local/tools/wmi-toolchain/llvm-mingw-20261117-ucrt-macos-universal/bin
mingw=${CNC_MINGW:-}
for cand in "$here/../native-arm64-fex/$tc" "$here/../experiments/native-arm64-fex/$tc"; do
  [ -z "$mingw" ] && [ -x "$cand/arm64ec-w64-mingw32-clang" ] && mingw=$cand
done
[ -n "$mingw" ] || { echo "set CNC_MINGW to an llvm-mingw bin folder" >&2; exit 1; }
exec python3 "$here/tools/cache_ec.py" "$mingw" "$dll" "$@"
