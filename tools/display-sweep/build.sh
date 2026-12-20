#!/bin/sh
# Build display-sweep (macOS, arm64) and sw-sweep.exe (Windows x64, runs in the SOLIDWORKS prefix).
# sw-sweep.exe is linked with LLVM-MinGW: LLVM_BIN, or the lab toolchain under $LAB/.local/tools.
set -eu
cd "$(dirname "$0")"
HERE=$(pwd)
TARGET=x86_64-pc-windows-gnullvm

# 1. The Windows linker from LLVM-MinGW.
if [ -z "${LLVM_BIN:-}" ]; then
    for dir in "${LAB:-/nonexistent}"/.local/tools/wmi-toolchain/llvm-mingw-*/bin; do
        [ -x "$dir/x86_64-w64-mingw32-clang" ] && LLVM_BIN=$dir
    done
fi
if [ -z "${LLVM_BIN:-}" ] || [ ! -x "$LLVM_BIN/x86_64-w64-mingw32-clang" ]; then
    echo "Нет LLVM-MinGW: не найден x86_64-w64-mingw32-clang в \$LAB/.local/tools/wmi-toolchain/llvm-mingw-*/bin." >&2
    echo "Задайте LAB=<папка, где лежит .local лаборатории> или LLVM_BIN=<…/llvm-mingw-…/bin>." >&2
    exit 2
fi

# 2. Rust's library for Windows x64. Homebrew's rust has none; rustup adds it. With rustup
# present, use its cargo and rustc even when Homebrew's come first in PATH.
if command -v rustup >/dev/null 2>&1; then
    rustup target add $TARGET >/dev/null
    RUSTC=$(rustup which rustc)
    CARGO=$(rustup which cargo)
else
    RUSTC=$(command -v rustc || echo rustc)
    CARGO=$(command -v cargo || echo cargo)
fi
export RUSTC
if [ -z "$(ls "$("$RUSTC" --print sysroot 2>/dev/null || echo /nonexistent)"/lib/rustlib/$TARGET/lib/libstd-*.rlib 2>/dev/null)" ]; then
    if command -v rustup >/dev/null 2>&1; then
        echo "rustup не поставил библиотеку Rust для $TARGET в $("$RUSTC" --print sysroot)." >&2
        exit 2
    else
        echo "Нет Rust для Windows ($TARGET), и нет rustup, который его ставит." >&2
        echo "Поставьте rustup: curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh" >&2
        echo "затем: source \"\$HOME/.cargo/env\" и проверьте, что 'which cargo' показывает ~/.cargo/bin/cargo." >&2
        echo "Если Rust стоял из Homebrew, его cargo не должен идти в PATH раньше (brew uninstall rust)." >&2
        exit 2
    fi
fi

echo "Rust: $RUSTC"
"$CARGO" build --release -p display-sweep
CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER="$LLVM_BIN/x86_64-w64-mingw32-clang" \
    "$CARGO" build --release -p sw-sweep --target $TARGET
# If the exe still needs LLVM's unwinder DLL, keep it beside the exe: the night run copies it too.
if "$LLVM_BIN/llvm-objdump" -p target/$TARGET/release/sw-sweep.exe 2>/dev/null | grep -qi 'libunwind.dll'; then
    cp "$LLVM_BIN/../x86_64-w64-mingw32/bin/libunwind.dll" target/$TARGET/release/
fi
echo "Готово:"
echo "  $HERE/target/release/display-sweep"
echo "  $HERE/target/$TARGET/release/sw-sweep.exe"
