# CAD Native Compiler (experimental)

Ahead-of-time recompiler for hot x86-64 functions of Windows programs that run on Apple Silicon under
Wine (ARM64EC) + FEX, built for the SOLIDWORKS 2025 port in this repository. It is not part of the app and
changes nothing unless its runtime DLL is loaded and asked to install.

```
x86-64 PE --cnc-lift--> LLVM IR (SSA, verified) --O3--> ARM64EC object + gateways
  --cnc-build-ec.sh--> cache/<key>/cncrt.dll --LoadLibrary + cnc_install--> x64 calls run the AOT code
```

* `lifter/` — `cnc-lift`: LLVM MC decoder, CFG, stack/flags/GPR analyses, IR emission with x86 TSO (as FEX
  maps it), strict SSE floating point, deoptimization back to FEX (fast and precise exits), manifest and cache key.
* `runtime/` — `cncrt.c` (ARM64EC): verifies module and code hashes in memory, writes the entry patch in memory
  only, trampolines W^X, kill switch `CNC_AOT=0` / `cnc_set_enabled(0)`, `cnc_uninstall()`.
* `bench/` — reference kernels, x86 oracle under Rosetta, macOS differential harness, Windows drivers for
  FEX-vs-AOT and deoptimization tests under Wine.
* `hwprofile/` — hardware profile and microbenchmarks of the M4 (`hardware-profile.json`).
* `tools/guestprof.py` — guest x86 profile of a Wine + FEX process from a macOS `sample` and FEX's perf map
  (`FEX_BLOCKJITNAMING=1`).

Status and measurements (Russian): [docs/REPORT_RU.md](docs/REPORT_RU.md). Results are bit-identical to x86
on the test kernels; under Wine + FEX the AOT code is 1.11x FEX on geometric mean (0.85x to 2.43x). Native speed
is not reached. A CADPerf sample has since been used for static planning. SOLIDWORKS has no AOT integration.

Requirements include Python 3.11+, Homebrew LLVM 22 or 23 (`llvm-config`), Xcode command line tools, llvm-mingw for the ARM64EC parts
(`CNC_MINGW`). FEX sources (`third_party/fex`, read-only reference) are not part of this folder. No SOLIDWORKS
binaries or derived executables belong in source control.

The [measurement and build guide](../../docs/CAD_PERFORMANCE_RU.md) covers the compact build,
the artifact budget, profile selection and its limits. Set `CNC_MINGW` to the llvm-mingw bin directory.
Use `tools/measure_compact.py` for a byte-for-byte comparison of compiler outputs and
`tools/test_profile.py` for profile, PE and cache boundary tests. Both use the local bench DLL.
The profile planner `python3 -m tools.profile_aot` runs from the repository root.
