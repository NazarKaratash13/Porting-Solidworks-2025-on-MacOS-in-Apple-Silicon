# SOLIDWORKS 2025 for Apple Silicon v0.6.0

**RealView at 26 FPS, working Simulation, Finder previews and a multilingual Mac launcher.**

![MyCNC with RealView, shadows and ambient occlusion on an Apple M4](assets/v060-mycnc-realview.jpg)

v0.6.0 turns the ARM64/FEX + CADMetalGL lab build into a Mac app you install into Applications. One release covers the full product: graphics, CAD workflows, Finder integration and the launcher.

## MyCNC rotation with RealView

The benchmark assembly is MyCNC, 733 components with full detail. The test rotates it with the middle mouse button, sent straight to the SOLIDWORKS view window. Frame times come from the CADMetalGL frame log.

| Build | What SOLIDWORKS draws | Median FPS |
| --- | --- | ---: |
| v0.4.0 | Shaded with edges, shadows, ambient occlusion. RealView unavailable. | **1.4** |
| v0.6.0 | **RealView** materials and floor reflections, shadows, ambient occlusion, anti-aliased edges | **26.4** |

The v0.6.0 run was a 1800×943 view on an Apple M4 with 16 GB. Frames took 37.9 ms (median) and 39.9 ms (90th percentile). The GPU was busy for 33.1 ms of each frame. The roughly 19× ratio applies to these two configurations. The [v0.4.0 release](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/tag/v0.4.0) reported 11.43 visible FPS in a separate Retina test with a different input schedule and frame counting method.

What changed under the hood:

- **RealView works.** SOLIDWORKS draws RealView through its OpenGL 4 render system. That path asks Windows for `WGL_SWAP_COPY_ARB` pixel formats, and the old driver offered none, so the context was never created. CADMetalGL now offers a swap-copy twin of every double-buffered window format and copies the back buffer to the front on swap. The legacy `wglChoosePixelFormat` path now honours `PFD_SWAP_COPY` too.
- **GL4 indirect draws stay on the GPU.** Before, 73,700 of the 76,700 draw commands in a MyCNC frame were read back and rebuilt on the CPU. Now a compute kernel rewrites the element buffers for the flat-shading convention SOLIDWORKS uses, so no commands are read back. Frame time dropped from 130–250 ms to about 38 ms.
- **Window updates got cheap.** Wine's Mac driver copied the entire 31 MB window surface on every update, which took 66 % of SOLIDWORKS' CPU time. Now it copies only the regions that changed in the last two frames. A verify mode compared the results and found zero mismatched pixels.
- Shader translation fixes in SPIRV-Cross for Metal (`interpolant` type names, `gl_SampleMaskIn`), and the full `GL_EXTENSIONS` list for SOLIDWORKS' compatibility context.

## What works now

- **RealView, shadows, ambient occlusion** in every document. The *Maximum* graphics preset is the default.
- **Simulation.** *New Study* no longer crashes. A static study meshes, solves (4.1 s for the test cylinder) and plots von Mises stress.
- **Finder.** Thumbnails and Quick Look cover parts, assemblies, drawings, templates, library features, forming tools, blocks and sheet formats. That includes files saved by SOLIDWORKS 2014 and earlier, and the 8-bit previews of much older releases. Tested on 3,300 files on disk, every file whose stored preview isn't blank shows it. Double-click opens the file in SOLIDWORKS. If SOLIDWORKS is already running, the file opens in that window.
- **Native Mac feel.** A real macOS menu bar. Finder Open/Save panels, Pack and Go, and STEP AP214 export work. ⌘ shortcuts work with any keyboard layout. SOLIDWORKS no longer steals focus from the app you're typing in.
- **Excel.** Bills of materials export to CSV, which opens in Microsoft Excel for Mac or Numbers. `.xlsx` and `.csv` files you open from inside SOLIDWORKS go to your Mac's Excel.
- **A new launcher** in nine languages: English, Русский, Українська, 简体中文, Deutsch, Français, Español, 日本語, Português (Brasil). The launcher also switches SOLIDWORKS' own interface language among the languages installed in your prefix. Choose the *Maximum*, *Balanced* or *Compatible* graphics preset. Check and repair the Finder integration, and open the logs, from the same window.

![Launcher](assets/v060-launcher-en.png)

## 20 bugs fixed since v0.4.0

Graphics
1. RealView was never drawn: the GL4 render system found no swap-copy pixel format.
2. `wglChoosePixelFormat` ignored `PFD_SWAP_COPY`.
3. The first document view sometimes stayed black. With full-scene anti-aliasing on, SOLIDWORKS asks for an 8× multisample format, but Apple GPUs stop at 4×. The launcher's presets now use anti-aliased edges instead.
4. GL4 multi-draw-indirect commands were rebuilt on the CPU every frame.
5. Shader translation failures (SPIRV-Cross for Metal).
6. A truncated extension list hid OpenGL features from SOLIDWORKS.
7. The Heads-Up View toolbar and the Task Pane header vanished: the GPU overlay ignored window regions.
8. Every window update copied the whole surface.

CAD workflows

9. Ctrl+A in a drawing crashed SOLIDWORKS (a managed exception on Wine font paths).
10. Simulation's *New Study* crashed.
11. Dimension text in drawings vanished at normal zoom: rotated glyphs had the wrong sign on 64-bit macOS.
12. PropertyManager OK/Cancel ignored clicks.
13. Pack and Go passed its arguments in the wrong order.
14. STEP export ignored the chosen AP214 protocol.

macOS integration

15. SOLIDWORKS stole focus from other apps whenever it opened a window.
16. ⌘ shortcuts in the Finder panels failed under Russian and other non-Latin layouts.
17. Opening attachments in Mac apps from SOLIDWORKS did nothing.
18. Quitting could hang: the menu bridge polled SOLIDWORKS every 400 ms.
19. Files saved by SOLIDWORKS 2014 and earlier had no Finder preview.
20. Thumbnails were drawn into a quarter of the icon on Retina displays.

## Install

1. Download `SOLIDWORKS-2025-AppleSilicon-v0.6.0.dmg` and drag **SOLIDWORKS 2025** to Applications.
2. Install native **arm64 Python 3.11 or later** before launching. Use Homebrew or the macOS universal2 installer from [python.org](https://www.python.org/downloads/macos/). Follow the [current setup guide](../README.md#get-started) to verify the interpreter.
3. If macOS blocks the ad-hoc-signed download, verify it is from this release. After the first launch attempt, use **System Settings → Privacy & Security → Open Anyway**. [Apple’s instructions](https://support.apple.com/en-us/102445)
4. In the launcher, select [MetalSharp Wine v11.0](../experiments/native-arm64-fex/runtime.lock.json) and a dedicated native FEX prefix with licensed SOLIDWORKS 2025 SP5, then press **Launch SOLIDWORKS**.
5. Grant access to Documents if your prefix is there. Confirm the file association if you want Finder to open SOLIDWORKS documents in this launcher.

The launcher requires an Apple Silicon Mac and macOS 14 or later. The download includes the launcher, graphics overlay, compatibility modules and Finder extensions. Obtain SOLIDWORKS and its license separately.

## Known limitations

- **Full-scene anti-aliasing** stays off. SOLIDWORKS requests 8× multisampling per view, and Apple GPUs support up to 4×. We wrote here that anti-aliased edges give smooth silhouettes instead. They don't: CADMetalGL doesn't draw that option. v0.7.0 has a switch for 4× anti-aliasing.
- **Features that drive Windows Excel through automation** need Microsoft Excel for Windows: *Save as Excel* for a BOM, Excel-based BOMs and design tables. *Save as Excel* reports success but writes nothing. Use the CSV export.
- The tested machine is an M4 with 16 GB. Other Apple GPUs should work, but frame rates will differ.
- The build isn't notarized yet.

## Source and licenses

All changes are in this repository: the [launcher](../experiments/native-arm64-fex/launcher), the [Quick Look extensions](../tools/solidworks-quicklook), the [Wine patches](../experiments/native-arm64-fex/ui-lab/CADNativeUI) and the [CADMetalGL patches](../experiments/native-arm64-fex/patches). The CADMetalGL changes are WineMetalGL 4.1.0 (`72df1b5`) plus `winemetalgl-4.1.0-cadmetalgl.patch` and `cadmetalgl-gl4-realview-core.patch`. Its Wine bridge adds `cadmetalgl-window-shape-holes.patch`, `cadmetalgl-swap-copy.patch` and `cadmetalgl-choose-swap-copy.patch`, applied in that order.

The launcher and tooling are MIT-licensed. Wine modules stay under the LGPL 2.1, and WineMetalGL under the LGPL 3.0. Notices ship inside the app. This project is independent of Dassault Systèmes. SOLIDWORKS is a trademark of Dassault Systèmes.
