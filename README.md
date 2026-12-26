# SOLIDWORKS 2025 on Apple Silicon

[![Latest release](https://img.shields.io/github/v/release/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon)](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest)
![macOS 14 or later](https://img.shields.io/badge/macOS-14%2B-blue)
![Apple Silicon](https://img.shields.io/badge/Apple%20Silicon-arm64-blue)
[![MIT license](https://img.shields.io/github/license/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon)](LICENSE)

Run the Windows edition of SOLIDWORKS 2025 on a Mac with Apple Silicon, without a Windows virtual machine. RealView and Simulation work, and SOLIDWORKS files open, preview and turn in 3D in Finder.

**[Download for Mac](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg)** · [All releases](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases) · [What's new in v0.11.0](docs/RELEASE-v0.11.0.md) · [Русская версия](README.ru.md)

![An assembly of 733 components with RealView, shadows and ambient occlusion on an Apple M4](docs/assets/v060-mycnc-realview.jpg)

This is an unofficial project, independent of Dassault Systèmes. It contains no SOLIDWORKS files: you need your own SOLIDWORKS 2025 SP5 kit and license.

## What you need

- A Mac with Apple Silicon and macOS 14 or later. Development and testing happen on an M4 with 16 GB of memory.
- The complete **SOLIDWORKS 2025 SP5** installation kit and a valid license.
- About 27 GB of free disk space for SOLIDWORKS.

## Install

1. Download the [DMG](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/releases/latest/download/SOLIDWORKS-2025-AppleSilicon.dmg), open it and drag the app to Applications.
2. The app isn't notarized by Apple, so macOS blocks its first start. Follow Apple's [Open Anyway instructions](https://support.apple.com/en-us/102445) once.
3. Get the kit from [SOLIDWORKS downloads](https://www.solidworks.com/support/downloads). In Installation Manager on Windows, choose **Download and share all files** ([official guide](https://help.solidworks.com/2025/english/SolidWorks/install_guide/t_download_software_.htm?id=36.0.0.2)), then copy the whole folder to the Mac or mount the ISO.
4. In the launcher, open the menu next to the product name and choose **Install a Program…**. The installer checks the kit, downloads Wine, prepares WebView2 and opens Installation Manager.
5. Finish the installation and activate it with your license.

If you already have a compatible Wine prefix with SOLIDWORKS, choose **Use an existing installation…** instead.

> [!IMPORTANT]
> A complete installation from the kit has not been confirmed on a clean Mac yet. Installation Manager opens and loads, but one user's attempt to install the MSI directly failed while registering Document Manager. Follow or add to [issue #5](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues/5).

## Build it yourself

One command in Terminal gets the source, checks your Mac, runs the tests, and builds and verifies the app:

```sh
git clone --depth 1 https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon.git solidworks-mac && ./solidworks-mac/build.sh
```

It needs a Mac with Apple Silicon, macOS 14 or later, Apple's Command Line Tools with Swift 6 and 5 GB of free space. If Python, Rust or MinGW is missing, it offers to install them with [Homebrew](https://brew.sh). Add `--install` to put the finished app into Applications; `--help` lists the other options.

The launcher, its helpers and the Finder extensions are compiled on your Mac. The graphics driver and the rebuilt Wine modules are taken from the published release and checked by SHA-256; [their sources and how to build them](experiments/native-arm64-fex/launcher/README.md#build) are here too.

If the build fails, the script shows the error and offers to send its log to the author, with names, addresses and serial numbers removed. Nothing is sent unless you agree.

## What works

### SOLIDWORKS

- **Graphics.** RealView, shadows and ambient occlusion through CADMetalGL, an OpenGL driver on top of Metal. An assembly of 733 components turned at 26.4 FPS with all three on, in a 1800×943 view on an M4 (measured with v0.6.0). Edges are smoothed, and the picture gets sharper once the view stands still.
- **Simulation.** Studies mesh, solve and plot results.
- **Toolbox** with its standard parts in the Design Library.
- **Design tables** in Excel for Mac, in both directions. A new value reaches the model about a second after you enter it, without saving the workbook; new rows, new columns and cleared cells do when you save the workbook.
- **Printing.** ⌘P prints a drawing through the macOS print dialog, at the right scale.
- **Mac behaviour.** The macOS menu bar, Finder's Open and Save panels, ⌘ shortcuts with any keyboard layout, and a macOS window for every open document. Files can be anywhere on the Mac, including external disks.

| RealView | Simulation |
| --- | --- |
| ![RealView steel with a floor reflection](docs/assets/v060-realview-steel.jpg) | ![Static study with von Mises stress](docs/assets/v060-simulation.jpg) |

### Launcher

<img src="docs/assets/v090-launcher-en.png" alt="The launcher with an assembly in 3D" width="860">

- **Files.** Recent documents with search and filters. Turn parts and assemblies in 3D and page through all sheets of a drawing without starting SOLIDWORKS.
- **Projects.** Keep versions of a folder of models with comments, go back to any of them, or save one as ZIP. The history is a git repository on your Mac; nothing is uploaded and git doesn't have to be installed.
- **Loading.** See how far SOLIDWORKS has got after you press the launch button.
- **Recovery.** After a crash the launcher offers the documents SOLIDWORKS had saved by itself. A restored document is always a new file beside the original.
- **Drawings to PDF.** **Save as PDF…** writes every sheet as vector graphics, also without SOLIDWORKS.
- **Programs.** Several SOLIDWORKS versions side by side, a five-step installer with a trial mode, and other Windows programs through **Other Program…**.
- **Settings.** Graphics preset, edge smoothing, units of new documents, and the language of SOLIDWORKS. The port's files can move to another folder or disk: the copy is compared with the original, and the old folder stays until you delete it.
- **Updates.** Signed updates that keep your settings and can be undone ([how they work](docs/UPDATES.md)).
- **Problem reports.** Crashes and hangs of SOLIDWORKS are recorded, with names, paths and serial numbers removed. The launcher asks before it sends a report to the author; in Settings you can choose always or never.
- 14 languages, light and dark.

<img src="docs/assets/v090-drawing-en.png" alt="A drawing sheet in the large preview" width="860">

### Finder

<img src="docs/assets/v060-finder.png" alt="SOLIDWORKS thumbnails in Finder" width="640">

- Thumbnails and Quick Look for parts, assemblies, drawings and templates. Press Space, then drag to turn the model.
- Right-click a drawing to choose **Save Drawing as PDF**.
- Double-click a file to open it in SOLIDWORKS, or in the session that is already running.

The previews use the display data SOLIDWORKS saves in the file. A file without that data shows its stored picture.

## Known limitations

- **PDF without SOLIDWORKS** shows a drawing as it was last saved. Shaded views are drawn as lines, and drawings saved by SOLIDWORKS 2014 or earlier can't be converted. Small text in some title blocks can overlap. The launcher warns when part of a drawing is missing. [Details](experiments/native-arm64-fex/sw-drawing/README.md#limits).
- **Large assemblies in the launcher** need memory: 1,860 components took up to 1.7 GB while shown.
- **Stray shadow.** A dark wedge with a straight edge can appear on the empty background of a part.
- ***Smooth edges* in Settings** adds 4× anti-aliasing while the model moves and slows large assemblies down. The view has smooth edges without it.
- **Windows Excel automation isn't available**, so Excel-based BOMs don't work, and *Save as Excel* for a BOM reports success but writes nothing. Export the BOM to CSV instead.
- **Centerlines** in drawing views can be drawn solid.
- **An assembly last saved in an older SOLIDWORKS** can freeze the window for minutes while it opens. Save the top assembly once in SOLIDWORKS 2025: in our test of 2,010 components that removed a freeze of about 100 seconds. A file saved in 2025 no longer opens in older versions, so keep a copy.
- **SOLIDWORKS can still crash or hang.** An automated run through the commands found rare cases that are being investigated. Save often, and keep copies of important files.
- **Experimental:** SOLIDWORKS versions other than 2025, ANSYS (Workbench opens, but no project has been run) and other Windows programs.

## If something goes wrong

- Open **Log** in the launcher: it lists the steps of the last start.
- Choose **Report a problem** in the launcher. You can send it to the author directly, or attach the ZIP file it makes to a [new issue](https://github.com/NazarKaratash13/Porting-Solidworks-on-MacOS-in-Apple-Silicon/issues). Issues are public, so leave out license details and private models.
- To return to the version before an update, use **Settings › Updates**.

## How it works

```
SOLIDWORKS 2025 (x86-64, Windows)
  └─ FEX             runs x86-64 code on ARM64
  └─ Wine (ARM64EC)  Windows API; CADNativeUI patches for menus, windows and Finder panels
  └─ CADMetalGL      OpenGL 4 on Metal
macOS app: SwiftUI launcher with a Rust core, Quick Look extensions
```

The app uses [MetalSharp Wine](https://github.com/MetalSharp/MetalSharp-Wine) v11.0, which the installer downloads, and brings its own rebuilt Wine modules and graphics driver.

| Folder | Contents |
| --- | --- |
| [`experiments/native-arm64-fex`](experiments/native-arm64-fex/README.md) | The engine: start script, CADMetalGL and Wine patches |
| [`…/launcher2`](experiments/native-arm64-fex/launcher2/README.md) | The launcher (SwiftUI and Rust, documentation in Russian) |
| [`…/launcher`](experiments/native-arm64-fex/launcher/README.md) | Building, signing and packaging the app |
| [`…/sw-drawing`](experiments/native-arm64-fex/sw-drawing/README.md) | Drawings to PDF |
| [`…/sw-setup`](experiments/native-arm64-fex/sw-setup) | Installation helper |
| [`tools/solidworks-quicklook`](tools/solidworks-quicklook) | Finder previews and thumbnails |
| [`tools/display-sweep`](tools/display-sweep/README_RU.md) | Automatic tester of SOLIDWORKS commands and windows (Russian) |
| [`recompiler`](recompiler), [`cad-native-compiler`](experiments/cad-native-compiler) | Research into ahead-of-time compilation; not part of the app |

## Development

- [Build the app](#build-it-yourself) with `./build.sh`; [its parts in detail](experiments/native-arm64-fex/launcher/README.md#build)
- [Development and architecture](docs/DEVELOPMENT.md), [contributing](CONTRIBUTING.md)
- [Benchmarks](docs/BENCHMARKS.md)
- [Publish a release](docs/UPDATES.md#publishing-a-release)

Run the portable checks with `python3 tools/dev.py check`.

## License

The launcher and tools are [MIT licensed](LICENSE). The Wine patches keep the [Wine license (LGPL 2.1)](licenses/Wine-LGPL-2.1.txt), and the CADMetalGL patches keep the [WineMetalGL license (LGPL 3.0)](licenses/WineMetalGL-LGPL-3.0.txt). Edge smoothing follows [SMAA (MIT)](experiments/native-arm64-fex/licenses/SMAA-MIT.txt).

SOLIDWORKS is a trademark of Dassault Systèmes. Get SOLIDWORKS and its license from Dassault Systèmes or a reseller.
