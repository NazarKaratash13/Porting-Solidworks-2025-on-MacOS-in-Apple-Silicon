# SOLIDWORKS 2025 for Apple Silicon v0.7.5

RealView setup uses the GPU name reported by CADMetalGL, including names with unfamiliar model numbers or suffixes. The Maximum and Balanced presets can supply the WineMetalGL vendor and per-renderer shader profiles on the first launch, before SOLIDWORKS has recorded the GPU in its Wine prefix.

The launcher keeps any existing shader profile and removes its temporary setting when SOLIDWORKS exits. This extends the [v0.7.4 RealView fix](RELEASE-v0.7.4.md) to new GPU names. Hardware support follows the capabilities of the installed graphics runtime.

## Validation

Tested SOLIDWORKS 2025 on Apple M4 with macOS 27.2.1, using a copy of the laboratory prefix. CADMetalGL reported the test renderer name `Prototype GPU (WineMetalGL)`. Each run started without the cached adapter identity or settings for that renderer. RealView stayed off on MyCNC with v0.7.4 and with a candidate that supplied the shader profile alone. With both profiles present, the signed v0.7.5 build enabled RealView when the assembly opened and the control switched it off and back on. SOLIDWORKS exited cleanly and the launcher removed both temporary registry values.

All 54 launcher regression tests and the Swift launcher checks passed. The repository suite completed with 52 passing and 8 skipped tests. The app, both Quick Look extensions and the update manifest use the existing release signing keys.

## Install

Choose **Launcher › Check for updates**, or download `SOLIDWORKS-2025-AppleSilicon-v0.7.5.dmg` and drag the app to Applications. Close SOLIDWORKS before installing.
