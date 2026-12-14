#!/bin/sh
# Build (or reuse) the AOT artifact for a Windows x64 DLL: cache/<cache_key>/{cncrt.dll, manifest.json, ...}.
# The key covers the lifter binary, the module's SHA-256, target, CPU features, options and LLVM version, so an
# entry is reused only when all of them are unchanged. Usage: cnc-build-ec.sh <module.dll> [lifter options...]
set -eu
here=$(cd "$(dirname "$0")/.." && pwd)
dll=$1
shift
mingw=${CNC_MINGW:-$here/../experiments/native-arm64-fex/.local/tools/wmi-toolchain/llvm-mingw-20261117-ucrt-macos-universal/bin}
lift="$here/build/cnc-lift"
set -- --target arm64ec --profile "$here/hardware-profile.json" "$@"
key=$("$lift" "$dll" "$@" --print-key)
out="$here/cache/$key"
if [ -f "$out/cncrt.dll" ] && [ -f "$out/manifest.json" ]; then
  echo "reused $out"
  exit 0
fi
mkdir -p "$here/cache"
tmp="$out.tmp.$$"
rm -rf "$tmp"
"$lift" "$dll" -o "$tmp" "$@" >"$tmp.log" 2>&1 || { cat "$tmp.log"; exit 1; }
mv "$tmp.log" "$tmp/lift.log"
"$mingw/arm64ec-w64-mingw32-clang" -O2 -Wall -shared -I"$here/runtime" -I"$tmp" "$here/runtime/cncrt.c" \
  "$tmp/gateways.S" "$tmp/code.o" -o "$tmp/cncrt.dll"
rm -f "$tmp/lifted.ll"  # large and reproducible from the lifter; opt.ll and code.s stay for inspection
mv "$tmp" "$out"  # atomic publish: a reader sees either no entry or a complete one
echo "built $out"
