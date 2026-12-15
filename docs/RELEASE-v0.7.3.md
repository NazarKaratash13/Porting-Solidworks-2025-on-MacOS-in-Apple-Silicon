# SOLIDWORKS 2025 for Apple Silicon v0.7.3

This release fixes two engine issues that could interrupt assembly loading. FEX could lose track of executable pages, and two Wine threads could deadlock while drawing a window. This update also brings the [v0.7.2](RELEASE-v0.7.2.md) fix for Equation Driven Curves, for anyone who went back from v0.7.2.

## Fixed

- **SOLIDWORKS stopped while opening an assembly.** The session log ended with *Unhandled page fault on execute access to 00006FFFC6…56E3*, an address consistent with the Parasolid module (`pskernel.dll`) in a laboratory run. The same intermittent fault appeared in v0.7.1 logs.
- **What the engine test found.** A failed request to unmap a view could leave Wine’s memory mappings intact while FEX discarded valid executable ranges. Later execution in one of those ranges could fault.
- **The fix** is in the engine's `ntdll.dll`, rebuilt from the same MetalSharp Wine source with `ntdll-arm64ec-exec-tracking.patch`:
  - FEX now hears of an unmap only for an address in a mapped view (an image or a file mapping). Any other unmap fails without changing memory, so FEX has nothing to update.
  - If FEX still refuses code on a page that Wine has as committed and executable, FEX is given that page's protection again and the instruction runs again, at most three times for one address. On Windows an instruction fetch from such a page never faults. Pages that aren't executable, and guard pages, fault as before.
- To run with the signed `ntdll.dll` behaviour, add `"exec_tracking": false` to `~/Library/Application Support/SOLIDWORKS ARM64/config.json`.
- **SOLIDWORKS hung while opening an assembly.** The model was drawn, the status bar kept saying *Loading file*, and SOLIDWORKS used no CPU. Its main thread and its model loading thread were waiting for each other. Wine's `win32u` flushes a window surface while it holds its user lock, and the Mac driver takes its window data lock in that flush. Moving a window does it the other way round: the Mac driver holds its window data lock and reads window properties, which takes the user lock. The flush now tries the window data lock for a few milliseconds and otherwise leaves the surface dirty, so the next flush draws it (`winemac-flush-lock-order.patch`). The same lock order is in the signed Wine. `"flush_trylock": false` in `config.json` waits as before.

## Install

From v0.7.0, v0.7.1 or v0.7.2, use **Launcher › Check for updates** or the update notice. Otherwise download `SOLIDWORKS-2025-AppleSilicon-v0.7.3.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. Requirements are those of [v0.7.0](RELEASE-v0.7.0.md).

## Validation

Apple M4, 16 GB, macOS 27.2. SOLIDWORKS ran in a separate laboratory prefix with the engine of this release's app.

- **FEX executable-page tracking.** The separate engine test triggered an execute-access fault with the previous runtime. With the new runtime, the failed unmap returned Windows error 487 and the program completed. In a separate test of the retry path, execution resumed on the first retry.
- **Unmaps that are real still reach FEX.** A view with code is mapped at one address, run, unmapped and mapped again with different code three times; each time the new code runs.
- **The hang, reproduced.** One thread moves its window and another changes its window region. Without the fix both threads stop within a second. With it they ran 30 s, about 23,000 times each.
- **SOLIDWORKS.** Started with `RP1.3.4整机.SLDASM` (2,010 components) as the file to open, the way a double click in Finder does. That is where the crashes in the logs happened. With the v0.7.2 engine and only the new `ntdll.dll`, this start hung in the window drawing code; that is how the second bug was found. With this release, SOLIDWORKS was ready with the assembly loaded after 8.3 minutes, stayed up past the moment the crashes used to happen, and turned the assembly. In a new session MyCNC (733 components) opened in 32.8 s, turned, saved a copy, and SOLIDWORKS quit in 6.4 s with the prefix as it was.
- The separate engine test verified the FEX fix. The RP1 run verified that the assembly could load with both fixes present. The RP1 log did not show either FEX recovery message (*is not in a mapped view* or *was not executable to the emulator*), so the exact cause of the earlier intermittent SOLIDWORKS faults remains unconfirmed.
- **The app** and both Quick Look extensions are signed with the release certificate, and `update.json` is signed with the update key. All 51 launcher regression tests and the Swift launcher checks passed. The repository suite ran 60 tests, with 52 passing and 8 skipped.

## Known issues

- Construction geometry is drawn as solid lines, not dashed (as in v0.7.2).
- In the laboratory, closing the 2,010-component RP1 assembly through the API ended SOLIDWORKS. With the v0.7.2 engine the same call left 135 documents open and SOLIDWORKS showed *R6025 pure virtual function call* when it quit. Neither session showed the new code acting. This is not investigated yet.
- Everything else is as in [v0.7.0](RELEASE-v0.7.0.md#known-issues).

## Source

- `experiments/native-arm64-fex/ui-lab/CADNativeUI/ntdll-arm64ec-exec-tracking.patch`, built by `build_pe.py LAB ntdll OUTPUT`. `--plain` builds the same module without the patch; its exports match the signed `ntdll.dll`.
- `ui-lab/CADNativeUI/winemac-flush-lock-order.patch`, applied by `build.py` after the other `winemac` patches.
- `ui-lab/CADNativeUI/build_release.py --ntdll-pe`, `launcher/build-app.py` and `launch.py`: shipping the module. A release package lists `ntdll_pe_sha256` in its manifest, and `launch.py` builds the runtime tree with it. Older packages keep the signed module.
- Licence: Wine's code is LGPL-2.1. The text is in the app's `Contents/Resources/licenses`.
