# SOLIDWORKS 2025 on Apple Silicon

Run the Windows edition of SOLIDWORKS 2025 on an Apple Silicon Mac at full speed, with RealView, Simulation and real Finder integration. The ARM64 build runs through FEX and Wine, and it draws through CADMetalGL, an OpenGL driver for Metal tuned for CAD.

**[Download v0.6.4](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/releases/tag/v0.6.4)** · [Release notes](docs/RELEASE-v0.6.4.md) · [Русская версия](README.ru.md)

![MyCNC with RealView, shadows and ambient occlusion on an Apple M4](docs/assets/v060-mycnc-realview.jpg)

## New in v0.6.4

- **Shaded views turn about twice as fast.** The shaded test of SPECapc for SOLIDWORKS 2025 went from 8.5–8.9 s to 3.8–4.3 s on the Motor model and from 9.0–9.7 s to 3.8–4.2 s on MyCNC, at full Retina resolution. RealView takes about 20% less time. The picture is the same.
- **SOLIDWORKS Performance Test (Rx) 2025:** Graphics 30.5 → 24.6 s, RealView 27.6 → 22.2 s, Overall 132.2 → 125.0 s. Opening and saving files didn't get faster.

Between v0.6.0 and v0.6.3: [launcher updates and activity](docs/RELEASE-v0.6.1.md), [less memory](docs/RELEASE-v0.6.2.md), [faster zoom and no false low-memory warning](docs/RELEASE-v0.6.3.md).

## Highlights of v0.6.0

- **26.4 FPS with RealView** on MyCNC (733 components), up from 1.4 FPS in v0.4.0, which couldn't show RealView at all. The run had shadows, ambient occlusion and anti-aliased edges on, at a 1800×943 view on an Apple M4.
- **Simulation works.** Studies mesh, solve and plot results.
- **Finder previews** for parts, assemblies, drawings and templates, including files from SOLIDWORKS 2014 and earlier. Double-click any SOLIDWORKS file to open it.
- **Feels like a Mac app.** A macOS menu bar, Finder Open and Save panels, and ⌘ shortcuts with any keyboard layout. It doesn't steal focus.
- **A launcher in nine languages** that also switches SOLIDWORKS' own interface language, with *Maximum* graphics by default.
- **20 bugs fixed** since v0.4.0. [See the full list](docs/RELEASE-v0.6.0.md#20-bugs-fixed-since-v040).

## The launcher

<img src="docs/assets/v060-launcher-en.png" alt="SOLIDWORKS 2025 launcher" width="860">

- **Graphics.** *Maximum* (the default) turns on SOLIDWORKS' OpenGL 4 engine, RealView in every document, shadows, ambient occlusion and smooth edges. *Balanced* keeps the OpenGL 4 engine, shadows and smooth edges, and leaves RealView as each document saved it. *Compatible* uses SOLIDWORKS' standard engine and its own settings.
- **SOLIDWORKS language.** Pick any interface language installed in your prefix, or follow macOS.
- **Launcher language.** English, Русский, Українська, 简体中文, Deutsch, Français, Español, 日本語 and Português (Brasil).
- **Finder.** Shows whether previews and file opening are set up, and repairs them with one click.

## Finder

<img src="docs/assets/v060-finder.png" alt="SOLIDWORKS thumbnails in Finder" width="640">

The bundled Quick Look extensions read the preview image that SOLIDWORKS stores in every file, so Finder doesn't need to start SOLIDWORKS. They cover parts, assemblies and drawings, their templates, library features, forming tools, blocks and sheet formats. They read both the current file format and the compound files from SOLIDWORKS 2014 and earlier.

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

You need an Apple Silicon Mac and macOS 14 or later. v0.6.4 was tested on an Apple M4 with 16 GB running macOS 27.2. The app holds the launcher, the graphics driver, the Wine modules and the Finder extensions. It contains no SOLIDWORKS files, license, Wine runtime or Windows components.

From v0.6.1, the **Launcher** menu checks for updates from official GitHub Releases. Close SOLIDWORKS before installing an update. **Report an issue** opens a GitHub draft to review and submit yourself. **SOLIDWORKS activity** shows your total time and a daily calendar stored on this Mac. The **SOLIDWORKS language** picker applies the selected installed language on the next CAD launch. Automatic mode follows the first installed match in the macOS language list.

## Excel and data exchange

| Works | Needs Windows Excel |
| --- | --- |
| Export a bill of materials to CSV, then open it in Excel for Mac or Numbers | *Save as Excel* for a BOM: it reports success but writes nothing |
| `.xlsx` and `.csv` files opened from SOLIDWORKS go to your Mac apps | Excel-based BOMs and design tables, which automate Excel over OLE |
| STEP AP214 and STL export | |

## Known limitations

- **Full-scene anti-aliasing stays off.** SOLIDWORKS requests 8× multisampling for each view, but Apple GPUs support up to 4×, and the view would stay black. The presets use anti-aliased edges instead.
- Windows Excel automation isn't available, as described above.
- The app isn't notarized yet.

## Build from source

- [The launcher, app bundle and how to build them](experiments/native-arm64-fex/launcher/README.md)
- [The ARM64/FEX engine, CADMetalGL and its patches](experiments/native-arm64-fex/README.md)
- [The Quick Look extensions](tools/solidworks-quicklook)
- [The CADNativeUI Wine patches](experiments/native-arm64-fex/ui-lab/CADNativeUI): menu bar, Finder panels, window updates, focus, Simulation and drawing text
- [Older V3/Rosetta launcher and documentation](docs/DEVELOPMENT.md), with releases up to [v0.3.0](docs/RELEASE-v0.3.0.md)

## License

This project is independent of Dassault Systèmes. SOLIDWORKS is a trademark of Dassault Systèmes. Get SOLIDWORKS, its license and the Wine runtime from their providers.

The launcher and tooling are [MIT licensed](LICENSE). The Wine patches keep the [Wine license (LGPL 2.1)](licenses/Wine-LGPL-2.1.txt), and the CADMetalGL patches keep the [WineMetalGL license (LGPL 3.0)](licenses/WineMetalGL-LGPL-3.0.txt). [Contributing](CONTRIBUTING.md).
