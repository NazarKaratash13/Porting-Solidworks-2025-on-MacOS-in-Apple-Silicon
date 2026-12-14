# SOLIDWORKS 2025 for Apple Silicon v0.7.2

Equation Driven Curves work. Selecting or highlighting one used to stop SOLIDWORKS with an assertion inside Wine's GLU library. Everything else runs as in v0.7.1.

## Fixed

- **Equation Driven Curves.** Selecting, highlighting or showing one as construction geometry stopped SOLIDWORKS with *Assertion failed! … dlls/glu32/glu.c, Line 155*. Wine's `glu32` has no NURBS renderer: `gluNewNurbsRenderer` returns NULL and the other 14 NURBS functions are `assert(0)`. SOLIDWORKS draws a highlighted Equation Driven Curve with `gluNurbsCurve` (from `sldrgl4u.dll`) and draws the rest of its geometry without GLU. That is why only these curves failed.
- The engine now carries `compat/glu32.dll`. It is built from the same MetalSharp Wine source with the NURBS renderer of Mesa GLU 9.0.3, the SGI libnurbs code that also ships in libGLU on Linux. Curves of a higher order than the OpenGL evaluator accepts are evaluated directly, and the tessellator mode returns affine vertices as GLU 1.3 requires. The launcher puts the DLL into the prefix only for the session and puts the original back afterwards, like the other compatibility modules.
- To keep Wine's own `glu32`, add `"glu32_nurbs": false` to `~/Library/Application Support/SOLIDWORKS ARM64/config.json`.

## Install

From v0.7.0 or v0.7.1, use **Launcher › Check for updates** or the update notice. Otherwise download `SOLIDWORKS-2025-AppleSilicon-v0.7.2.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. Requirements are those of [v0.7.0](RELEASE-v0.7.0.md).

## Validation

Apple M4, 16 GB, macOS 27.2. SOLIDWORKS ran in a separate laboratory prefix with the engine of this release's app.

- **The shipped DLL** passes all 23 checks of `tests/glu_nurbs_test.c` under Wine, FEX and CADMetalGL. The test draws every curve through GLU and as an 8192-point reference polyline computed on the CPU, then compares the pixels. It covers cubic curves at tolerances 5, 1 and 0.5, orders 2, 8 and 12, a rational circle, perspective, display lists, dashes through a 1D texture, tessellator callbacks into x86-64 code, error codes and trimmed and lit surfaces. A cubic curve takes 73.5 µs.
- **SOLIDWORKS.** An explicit and two parametric Equation Driven Curves and a spline through points were created, then selected one by one and all together. A boss was extruded from a profile bounded by an Equation Driven Curve. Neither the log nor the screen showed an assertion or GLU error. MyCNC (733 components) then opened in 30.1 s with RealView. SOLIDWORKS quit in 6.3 s, and the prefix had its original `glu32` back.
- **Speed.** Opening and turning MyCNC makes no NURBS calls. In the glu32 work, MyCNC with RealView turned at 32.6–32.8 FPS (4 runs) against 33.1–33.5 FPS with Wine's `glu32` (6 runs). A diagnostic build of the same code gave 33.1–33.3 FPS.
- **The app** and both Quick Look extensions are signed with the release certificate. `update.json` is signed with the update key. The launcher regression tests and the repository's quality checks pass.

## Known issues

- Construction geometry is drawn as solid lines, not dashed. CADMetalGL stores `GL_LINE_STIPPLE` but does not apply it yet, and this affects every construction line, not only Equation Driven Curves.
- NURBS surfaces of order above 8 drawn through GLU still raise `GL_INVALID_VALUE`. SOLIDWORKS does not draw surfaces through GLU.
- Everything else is as in [v0.7.0](RELEASE-v0.7.0.md#known-issues).

## Also in the source (not in the app)

- [`experiments/cad-native-compiler`](../experiments/cad-native-compiler): **CAD Native Compiler**, an experimental ahead-of-time recompiler from x86-64 to ARM64EC. It lifts hot functions to LLVM IR, keeps x86 floating point and memory ordering, and falls back to FEX where it cannot prove equivalence. Its runtime patches only memory, verifies the module and code hashes, and has a kill switch. On 13 test kernels under Wine + FEX the results are bit-identical to x86. Against FEX it is 1.11× on geometric mean, from 0.85× to 2.43×. SOLIDWORKS itself is not yet profiled or accelerated with it. Full report (Russian): [docs/REPORT_RU.md](../experiments/cad-native-compiler/docs/REPORT_RU.md).
- [`tools/cadperf`](../tools/cadperf): CADPerf, an MCP server for performance runs. It records Instruments and `sample` traces, maps FEX host code back to x86 functions, compares A/B series, runs FEX disk-cache experiments and reads FEX counters, with a fix for shared-memory growth when profiling FEX on Darwin.
- [`ui-lab/CADNativeUI/GLU32_NURBS_RU.md`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/GLU32_NURBS_RU.md): how the glu32 failure was traced, built and tested (Russian).

## Source

- `experiments/native-arm64-fex/ui-lab/CADNativeUI/build_glu32.py` and `glu32-nurbs.patch`: the build (`--mesa-glu glu-9.0.3.tar.xz --strip`). The Mesa archive is checked against its published SHA-256. Two builds of the same input differ only in the PE timestamp.
- `experiments/native-arm64-fex/tests/glu_nurbs_test.c` and `run_glu_nurbs.py`: the test.
- `launcher/Sources/Engine.swift`, `launcher/build-app.py` and `launch.py`: shipping and staging the DLL.
- Licences: Wine's code is LGPL-2.1 and libnurbs is SGI Free Software License B 2.0. Both texts are in the app's `Contents/Resources/licenses`.
