#!/bin/sh
# Build display-sweep (macOS, arm64) and sw-sweep.exe (Windows x64, runs in the SOLIDWORKS prefix).
# sw-sweep.exe is linked with LLVM-MinGW: LLVM_BIN, or the lab toolchain under $LAB/.local/tools.
set -eu
cd "$(dirname "$0")"
cargo build --release -p display-sweep
if [ -z "${LLVM_BIN:-}" ]; then
    for dir in "${LAB:-/nonexistent}"/.local/tools/wmi-toolchain/llvm-mingw-*/bin; do
        [ -x "$dir/x86_64-w64-mingw32-clang" ] && LLVM_BIN=$dir
    done
fi
if [ -z "${LLVM_BIN:-}" ] || [ ! -x "$LLVM_BIN/x86_64-w64-mingw32-clang" ]; then
    echo "Нужен LLVM-MinGW: задайте LLVM_BIN=…/llvm-mingw-…/bin или LAB=<корень FEX-лаборатории>" >&2
    exit 2
fi
rustup target add x86_64-pc-windows-gnullvm >/dev/null
CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER="$LLVM_BIN/x86_64-w64-mingw32-clang" \
    cargo build --release -p sw-sweep --target x86_64-pc-windows-gnullvm
# If the exe still needs LLVM's unwinder DLL, keep it beside the exe: the night run copies it too.
if "$LLVM_BIN/llvm-objdump" -p target/x86_64-pc-windows-gnullvm/release/sw-sweep.exe 2>/dev/null | grep -qi 'libunwind.dll'; then
    cp "$LLVM_BIN/../x86_64-w64-mingw32/bin/libunwind.dll" target/x86_64-pc-windows-gnullvm/release/
fi
echo "OK: target/release/display-sweep и target/x86_64-pc-windows-gnullvm/release/sw-sweep.exe"
