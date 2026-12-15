# SOLIDWORKS 2025 on Apple Silicon

Run the Windows edition of SOLIDWORKS 2025 on an Apple Silicon Mac at full speed, with RealView, Simulation and real Finder integration. The ARM64 build runs through FEX and Wine, and it draws through CADMetalGL, an OpenGL driver for Metal tuned for CAD.

**[Download v0.7.4](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/tag/v0.7.4)** · [Release notes](docs/RELEASE-v0.7.4.md) · [v0.7.0](docs/RELEASE-v0.7.0.md) · [Русская версия](README.ru.md)

![MyCNC with RealView, shadows and ambient occlusion on an Apple M4](docs/assets/v060-mycnc-realview.jpg)

## New in v0.7.0

- **Design tables in Excel for Mac.** One model, many configurations: a workbook sets dimensions, materials, suppressed features and custom properties. Changes in SOLIDWORKS go back into the workbook.
- **3D in Finder.** Turn parts and assemblies in Quick Look without starting SOLIDWORKS. Thumbnails are drawn from the same geometry.
- **A new launcher** with recent files in 3D, installed versions and a way to move the port to another folder or disk. Other SOLIDWORKS versions, 2019 to 2027, are a beta that hasn't been tried with real installers yet.
- **Every open document is a window of macOS.** Choose one in the Dock, in Show All Windows or with ⌘`. There is still one SOLIDWORKS and one main window.
- **Toolbox works,** with its standard parts in the Design Library. The launcher adds the models from your SOLIDWORKS installation files.
- **Units of new documents.** Choose millimetres, SI, centimetres or inches in the launcher.
- **Finder panels for every save,** in every interface language. Menu bar commands have their SOLIDWORKS icons.
- **SOLIDWORKS starts about a minute sooner.**

[v0.7.1](docs/RELEASE-v0.7.1.md): signed updates that keep your settings and can go back. [v0.7.2](docs/RELEASE-v0.7.2.md): Equation Driven Curves work; the engine brings a `glu32` with a NURBS renderer. [v0.7.3](docs/RELEASE-v0.7.3.md): fixes FEX executable-page tracking and a Wine window drawing deadlock that could interrupt assembly loading.

Between v0.6.0 and v0.6.4: [launcher updates and activity](docs/RELEASE-v0.6.1.md), [less memory](docs/RELEASE-v0.6.2.md), [faster zoom](docs/RELEASE-v0.6.3.md), [shaded views twice as fast](docs/RELEASE-v0.6.4.md).

## Highlights of v0.6.0

- **26.4 FPS with RealView** on MyCNC (733 components), up from 1.4 FPS in v0.4.0, which couldn't show RealView at all. The run had shadows and ambient occlusion on, at a 1800×943 view on an Apple M4.
- **Simulation works.** Studies mesh, solve and plot results.
- **Finder previews** for parts, assemblies, drawings and templates, including files from SOLIDWORKS 2014 and earlier. Double-click any SOLIDWORKS file to open it.
- **Feels like a Mac app.** A macOS menu bar, Finder Open and Save panels, and ⌘ shortcuts with any keyboard layout. It doesn't steal focus.
- **A launcher in nine languages** that also switches SOLIDWORKS' own interface language, with *Maximum* graphics by default.
- **20 bugs fixed** since v0.4.0. [See the full list](docs/RELEASE-v0.6.0.md#20-bugs-fixed-since-v040).

## The launcher

<img src="docs/assets/v070-launcher-en.png" alt="SOLIDWORKS 2025 launcher" width="860">

- **Recent.** Documents you opened from Finder, the launcher or SOLIDWORKS, in 3D. Open one with a click, or drop files on the window.
- **Excel.** Turns design tables on, opens the table of the active model and lists the linked workbooks.
- **Programs.** Installed versions, the Toolbox models, the beta of other versions, and moving the files of the port.
- **Graphics.** *Maximum* (the default) turns on SOLIDWORKS' OpenGL 4 engine, RealView in every document, shadows and ambient occlusion. *Balanced* keeps the OpenGL 4 engine and shadows, and leaves RealView as each document saved it. *Compatible* uses SOLIDWORKS' standard engine and its own settings. *Smooth edges in the 3D view* adds 4× anti-aliasing to the first two; large assemblies then turn slower.
- **Units of new documents.** Millimetres (MMGS), SI (MKS), centimetres (CGS), inches (IPS), or whatever the template says.
- **SOLIDWORKS language.** Pick any interface language installed in your prefix, or follow macOS.
- **Launcher language.** English, Русский, Українська, 简体中文, Deutsch, Français, Español, 日本語 and Português (Brasil).
- **Finder.** Shows whether previews and file opening are set up, and repairs them with one click.

## Finder

<img src="docs/assets/v060-finder.png" alt="SOLIDWORKS thumbnails in Finder" width="640">

The bundled Quick Look extensions draw parts and assemblies in 3D from the display data SOLIDWORKS saves in the file, so Finder doesn't need to start SOLIDWORKS. Press Space, then drag to turn the model. Drawings and files without that data show the stored preview image. The extensions cover parts, assemblies and drawings, their templates, library features, forming tools, blocks and sheet formats. They read both the current file format and the compound files from SOLIDWORKS 2014 and earlier.

Double-clicking a file opens it in SOLIDWORKS, or in the copy that's already running.

## RealView and Simulation

| RealView | Simulation |
| --- | --- |
| ![RealView steel with floor reflection](docs/assets/v060-realview-steel.jpg) | ![Static study with von Mises stress](docs/assets/v060-simulation.jpg) |

## Get started

1. Download the DMG from [Releases](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/latest) and drag **SOLIDWORKS 2025** to Applications.
2. Install a native **arm64 Python 3.11 or later**, for example with `brew install python` or the macOS universal2 installer from [python.org](https://www.python.org/downloads/macos/). Verify that `python3 -c 'import platform, sys; print(platform.machine(), sys.version.split()[0])'` reports `arm64` and 3.11 or later.
3. Install the pinned [MetalSharp Wine v11.0 runtime](experiments/native-arm64-fex/runtime.lock.json). Install licensed SOLIDWORKS 2025 SP5 in a dedicated [ARM64/FEX prefix](experiments/native-arm64-fex/README.md#launch).
4. Open the launcher. If macOS blocks the ad-hoc-signed download, verify it is from the official release, then use **System Settings → Privacy & Security → Open Anyway** after the first launch attempt. [Apple’s instructions](https://support.apple.com/en-us/102445)
5. Select the runtime and prefix and click **Launch SOLIDWORKS**. Grant access to Documents if the prefix is there. Confirm the file association if you want SOLIDWORKS to open its documents from Finder.

You need an Apple Silicon Mac and macOS 14 or later. v0.7.0 was tested on an Apple M4 with 16 GB running macOS 27.2. The app holds the launcher, the graphics driver, the Wine modules and the Finder extensions. It contains no SOLIDWORKS files, license, Wine runtime or Windows components.

The launcher updates itself: a new version shows under the version tags, with its notes. Updates are signed, change only the app, copy your settings first and can be undone in *Settings › Updates* ([how updates work](docs/UPDATES.md)). Close SOLIDWORKS before installing an update. **Report an issue** makes a ZIP file with your description, a screenshot and a redacted log for you to review and send yourself. **SOLIDWORKS activity** shows your total time and a daily calendar stored on this Mac. The **SOLIDWORKS language** picker applies the selected installed language on the next CAD launch. Automatic mode follows the first installed match in the macOS language list.

## Excel and data exchange

| Works | Needs Windows Excel |
| --- | --- |
| [Design tables](docs/RELEASE-v0.7.0.md#new) in Excel for Mac, in both directions | Excel-based BOMs, which automate Excel over OLE |
| Export a bill of materials to CSV, then open it in Excel for Mac or Numbers | *Save as Excel* for a BOM: it reports success but writes nothing |
| `.xlsx` and `.csv` files opened from SOLIDWORKS go to your Mac apps | |
| STEP AP214 and STL export | |

## Known limitations

- **Edges aren't smoothed by default.** Full-scene anti-aliasing is a switch in the launcher and uses the 4 samples Apple GPUs have; SOLIDWORKS asks for 8. One picture of an engine assembly on a Retina display took 35 ms with it and 20 ms without. SOLIDWORKS' own *anti-aliased edges* option has no effect.
- Windows Excel automation isn't available, as described above.
- The app isn't notarized yet.
- Construction lines are drawn solid, not dashed.

## Research

Work in this repository that isn't part of the app yet:

- [CAD Native Compiler](experiments/cad-native-compiler): an experimental ahead-of-time recompiler from x86-64 to ARM64EC that runs hot functions natively inside FEX, with x86 floating point and memory ordering kept. On test kernels under Wine + FEX it is bit-identical to x86 and 1.11× FEX on geometric mean. SOLIDWORKS is not yet accelerated with it. [Report (Russian)](experiments/cad-native-compiler/docs/REPORT_RU.md).
- [CADPerf](tools/cadperf): an MCP server for performance runs. It records Instruments and `sample` traces, maps FEX code back to x86 functions of SOLIDWORKS and compares A/B series.
- [glu32 with NURBS](experiments/native-arm64-fex/ui-lab/CADNativeUI/GLU32_NURBS_RU.md): how the Equation Driven Curve failure was traced and fixed (Russian).
- [Benchmarks](docs/BENCHMARKS.md) and the [engineering audit](docs/SOLIDWORKS_V3_ENGINEERING_AUDIT_RU.md).

## Build from source

- [The launcher, app bundle and how to build them](experiments/native-arm64-fex/launcher/README.md)
- [The ARM64/FEX engine, CADMetalGL and its patches](experiments/native-arm64-fex/README.md)
- [The Quick Look extensions](tools/solidworks-quicklook)
- [The CADNativeUI Wine patches](experiments/native-arm64-fex/ui-lab/CADNativeUI): menu bar, Finder panels, window updates, focus, Simulation and drawing text
- [Older V3/Rosetta launcher and documentation](docs/DEVELOPMENT.md), with releases up to [v0.3.0](docs/RELEASE-v0.3.0.md)

## License

This project is independent of Dassault Systèmes. SOLIDWORKS is a trademark of Dassault Systèmes. Get SOLIDWORKS, its license and the Wine runtime from their providers.

The launcher and tooling are [MIT licensed](LICENSE). The Wine patches keep the [Wine license (LGPL 2.1)](licenses/Wine-LGPL-2.1.txt), and the CADMetalGL patches keep the [WineMetalGL license (LGPL 3.0)](licenses/WineMetalGL-LGPL-3.0.txt). [Contributing](CONTRIBUTING.md).
