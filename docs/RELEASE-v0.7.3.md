# SOLIDWORKS 2025 for Apple Silicon v0.7.3

Opening an assembly no longer stops SOLIDWORKS with *Unhandled page fault on execute access*, and it no longer hangs in the window drawing code. This update also brings the [v0.7.2](RELEASE-v0.7.2.md) fix for Equation Driven Curves, for anyone who went back from v0.7.2.

## Fixed

- **SOLIDWORKS stopped while opening an assembly.** The session log ended with *Unhandled page fault on execute access to 00006FFFC6…56E3*, an address in Parasolid code (`pskernel.dll`). The fault came and went, and it was not caused by v0.7.2: the same fault happened on v0.7.1.
- **The cause.** FEX keeps its own list of the memory that holds executable x86-64 code and refuses to run code outside it. When a program unmaps a view of a file, Wine's ARM64EC `ntdll` tells FEX before the call. FEX then drops the code ranges of the allocation that holds the address. For an address that is not mapped at all, that allocation base is 0. So everything from address 0 to the end of the free region lost its *executable* status, including every module loaded below it, although the call itself fails with `STATUS_NOT_MAPPED_VIEW` and changes nothing. The next piece of x86-64 code there that FEX had not translated yet faulted at its own address. A small test program reproduces it: one `UnmapViewOfFile` of a free address and the program dies at the return address of that call.
- **The fix** is in the engine's `ntdll.dll`, rebuilt from the same MetalSharp Wine source with `ntdll-arm64ec-exec-tracking.patch`:
  - FEX now hears of an unmap only for an address in a mapped view (an image or a file mapping). Any other unmap fails without changing memory, so FEX has nothing to update.
  - If FEX still refuses code on a page that Wine has as committed and executable, FEX is given that page's protection again and the instruction runs again, at most three times for one address. On Windows an instruction fetch from such a page never faults. Pages that aren't executable, and guard pages, fault as before.
- To run with the signed `ntdll.dll` behaviour, add `"exec_tracking": false` to `~/Library/Application Support/SOLIDWORKS ARM64/config.json`.
- **SOLIDWORKS hung while opening an assembly.** The model was drawn, the status bar kept saying *Loading file*, and SOLIDWORKS used no CPU. Its main thread and its model loading thread were waiting for each other. Wine's `win32u` flushes a window surface while it holds its user lock, and the Mac driver takes its window data lock in that flush. Moving a window does it the other way round: the Mac driver holds its window data lock and reads window properties, which takes the user lock. The flush now tries the window data lock for a few milliseconds and otherwise leaves the surface dirty, so the next flush draws it (`winemac-flush-lock-order.patch`). The same lock order is in the signed Wine. `"flush_trylock": false` in `config.json` waits as before.

## Install

From v0.7.0, v0.7.1 or v0.7.2, use **Launcher › Check for updates** or the update notice. Otherwise download `SOLIDWORKS-2025-AppleSilicon-v0.7.3.dmg` and drag the app to Applications. Close SOLIDWORKS before installing. Requirements are those of [v0.7.0](RELEASE-v0.7.0.md).

## Validation

Apple M4, 16 GB, macOS 27.2. SOLIDWORKS ran in a separate laboratory prefix with the engine of this release's app.

- **The crash, reproduced.** A test program calls `UnmapViewOfFile` on a free address and then returns. With the signed `ntdll.dll` it faults *execute access* at the return address of that call (`0x1400015E6`), the fault handler faults again, and the process ends in a stack overflow: the same signature as the SOLIDWORKS logs. With this release's `ntdll.dll` the call fails with error 487, as on Windows, and the program finishes. Each half of the fix was also tested alone: with only the second half, the refused page ran on the first retry.
- **Unmaps that are real still reach FEX.** A view with code is mapped at one address, run, unmapped and mapped again with different code three times; each time the new code runs.
- **The hang, reproduced.** One thread moves its window and another changes its window region. Without the fix both threads stop within a second. With it they ran 30 s, about 23,000 times each.
- **SOLIDWORKS.** Started with `RP1.3.4整机.SLDASM` (2,010 components) as the file to open, the way a double click in Finder does. That is where the crashes in the logs happened. With the v0.7.2 engine and only the new `ntdll.dll`, this start hung in the window drawing code; that is how the second bug was found. With this release, SOLIDWORKS was ready with the assembly loaded after 8.3 minutes, stayed up past the moment the crashes used to happen, and turned the assembly. In a new session MyCNC (733 components) opened in 32.8 s, turned, saved a copy, and SOLIDWORKS quit in 6.4 s with the prefix as it was.
- The crash came and went before, so a lab session without it doesn't prove the fix on its own. The proof is the reproduced mechanism above. The log lines of the fix (*is not in a mapped view*, *was not executable to the emulator*) did not appear in these lab sessions. Send a log that has one of them, and that is SOLIDWORKS taking this path.
- **The app** and both Quick Look extensions are signed with the release certificate, and `update.json` is signed with the update key. The launcher regression tests (51) and the repository's checks (60) pass.

## Known issues

- Construction geometry is drawn as solid lines, not dashed (as in v0.7.2).
- In the laboratory, closing the 2,010-component RP1 assembly through the API ended SOLIDWORKS. With the v0.7.2 engine the same call left 135 documents open and SOLIDWORKS showed *R6025 pure virtual function call* when it quit. Neither session showed the new code acting. This is not investigated yet.
- Everything else is as in [v0.7.0](RELEASE-v0.7.0.md#known-issues).

## Source

- `experiments/native-arm64-fex/ui-lab/CADNativeUI/ntdll-arm64ec-exec-tracking.patch`, built by `build_pe.py LAB ntdll OUTPUT`. `--plain` builds the same module without the patch; its exports match the signed `ntdll.dll`.
- `ui-lab/CADNativeUI/winemac-flush-lock-order.patch`, applied by `build.py` after the other `winemac` patches.
- `ui-lab/CADNativeUI/build_release.py --ntdll-pe`, `launcher/build-app.py` and `launch.py`: shipping the module. A release package lists `ntdll_pe_sha256` in its manifest, and `launch.py` builds the runtime tree with it. Older packages keep the signed module.
- Licence: Wine's code is LGPL-2.1. The text is in the app's `Contents/Resources/licenses`.
