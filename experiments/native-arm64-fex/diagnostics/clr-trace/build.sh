#!/bin/sh
# Build the diagnostic CLR helper: the shutdown fix plus a log of every thrown managed exception.
set -eu
source_dir=$(cd "$(dirname "$0")" && pwd -P)
[ "$#" -eq 2 ] || { echo "Usage: $0 CLR_HEADERS_DIRECTORY OUTPUT_DLL" >&2; exit 2; }
[ -f "$1/corprof.h" ] || { echo "corprof.h is required from a matching SDK." >&2; exit 2; }
[ ! -e "$2" ] || { echo "Output already exists." >&2; exit 2; }
"${CXX:-x86_64-w64-mingw32-g++}" -std=c++17 -O2 -shared -static -I"$1" \
    -o "$2" "$source_dir/clr-trace-profiler.cc" -lbcrypt -lole32 -luuid
