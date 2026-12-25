#!/bin/sh
# Translates one shard of a DLL, runs the original on this x86-64 Linux machine and the translation in qemu-aarch64 from
# the same random states, and compares the final registers and memory.
#   compare.sh DLL OUTDIR CHIP.json [SHARD/COUNT] [SEEDS]     DLL may be "insns" for the test of every instruction form
# Needs LLVM 22 clang and lld-link, qemu-aarch64 and an AArch64 Linux gcc (AARCH64_CC). QEMU_CPU=neoverse-n2 for a
# profile without FEAT_AFP. Exit status 1: a difference.
set -e
here=$(cd "$(dirname "$0")/.." && pwd)
dll=$1 out=$2 chip=$3 shard=${4:-0/1} seeds=${5:-6}
mkdir -p "$out"
if [ "$dll" = insns ]; then
  dll=$out/insns.dll
  python3 "$here/verify/insn_tests.py" > "$out/insns.s"
  clang --target=x86_64-pc-windows-msvc -c "$out/insns.s" -o "$out/insns.obj"
  lld-link /dll /noentry /nodefaultlib "$out/insns.obj" "/out:$dll"
fi
"$here/build/cnc-lift" "$dll" -o "$out" --target linux --profile "$chip" --all --continuations --shard "$shard" -O2 \
  > "$out/lift.log" 2>&1 || { tail -5 "$out/lift.log"; exit 2; }
python3 - "$out" <<'P'
import re, sys
o = sys.argv[1]
rvas = [r for n, r in re.findall(r'\{"(\w[^"]*)", (0x[0-9a-f]+),', open(o + '/entries.h').read())
        if not n.startswith('ret_')]
with open(o + '/rvas.h', 'w') as f:
    f.write('static const Entry kEntries[]={' + ','.join('{%s}' % r for r in rvas) + '};\n')
P
"${HOST_CC:-cc}" -O1 -I"$here/runtime" -I"$out" "$here/verify/replay.c" -o "$out/replay-x86"
"${AARCH64_CC:-aarch64-linux-gnu-gcc}" -O1 -static -I"$here/runtime" -I"$out" "$here/verify/replay.c" "$out/code.o" \
  -o "$out/replay-arm"
"$out/replay-x86" "$dll" "$out/result.bin" "$seeds"
qemu-aarch64 -cpu "${QEMU_CPU:-max}" "$out/replay-arm" "$dll" "$out/result.bin" | tee "$out/compare.log"
if grep -q '^DIFF' "$out/compare.log"; then exit 1; fi
