# SOLIDWORKS 2025 for Apple Silicon v0.7.4

The launcher now configures RealView for the Apple GPU reported by CADMetalGL. A user with an M1 Pro reported that the RealView button was greyed out in the Maximum preset until they added the GPU’s shader profile in the Wine registry. [GitHub issue #4](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/issues/4).

The Maximum and Balanced presets supply the missing shader profile before SOLIDWORKS starts. This also works when SOLIDWORKS has yet to record the GPU in its Wine prefix. The launcher preserves an existing shader profile and removes its temporary setting when SOLIDWORKS exits. Maximum continues to turn RealView on when it opens a document. Balanced uses each document’s saved setting.

This release uses the compatibility modules from [v0.7.3](RELEASE-v0.7.3.md).

## Validation

Tested SOLIDWORKS 2025 (33.5) on an Apple M4 with macOS 27.2.1, in a copy of the laboratory prefix. CADMetalGL reported `M1 Pro (WineMetalGL)` in both runs to reproduce the adapter name from issue #4. The prefix started without a shader profile for that name. On the same read-only MyCNC assembly, RealView stayed off after an explicit request to enable it in v0.7.3. In v0.7.4 it came on when the assembly opened and could be switched off and back on. The launcher removed the temporary value after SOLIDWORKS quit.

All 55 launcher regression tests and the Swift launcher checks passed. The repository suite completed with 52 passing and 8 skipped tests. The app, both Quick Look extensions and the update manifest use the existing release signing keys.

## Install

Choose **Launcher › Check for updates**, or download `SOLIDWORKS-2025-AppleSilicon-v0.7.4.dmg` and drag the app to Applications. Close SOLIDWORKS before installing.
