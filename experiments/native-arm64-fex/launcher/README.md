# SOLIDWORKS 2025.app: the Mac launcher

`build-app.py` builds the app that the [v0.6.0 release](../../../docs/RELEASE-v0.6.0.md) ships: a SwiftUI launcher with the ARM64/FEX engine, the CADMetalGL overlay, the CADNativeUI Wine modules and the Quick Look extensions.

```
SOLIDWORKS 2025.app/Contents
├── MacOS/SOLIDWORKS                 the launcher (Sources/*.swift), arm64, macOS 14+
├── PlugIns/SOLIDWORKSThumbnail.appex  Finder thumbnails  (tools/solidworks-quicklook)
├── PlugIns/SOLIDWORKSPreview.appex    Quick Look preview
└── Resources/engine
    ├── launch.py                    the engine: prefix checks, graphics presets, Wine and FEX start
    ├── launcher_runtime.py         prefix session handoff and local activity
    ├── overlay/                     CADMetalGL: core dylib, Wine bridge, opengl32 forwarders, manifest
    ├── compat/                      wbemprox, msvcp140_atomic_wait, WPF shutdown helper (Wine builds)
    └── cadnativeui/                 winemac.so, win32u.so, mshtml.dll, cadnativeui_bridge.exe
```

The app holds no SOLIDWORKS files, license, Wine runtime or Windows components. Users choose their own MetalSharp Wine runtime and their own prefix with a licensed SOLIDWORKS 2025 SP5. The launcher saves both paths in `~/Library/Application Support/SOLIDWORKS ARM64/config.json`.

## What the launcher does

- **Launch.** It writes a session config that points `launch.py` at the engine inside the bundle, then starts it. Files opened from Finder while SOLIDWORKS starts are queued. Once it runs, they go to the running copy through the guest bridge (`cadnativeui_bridge.exe --open`).
- **Graphics presets.** *Maximum*, the default, starts SOLIDWORKS' OpenGL 4 render system and turns on RealView in each document through the bridge, plus shadows, ambient occlusion and anti-aliased edges. *Balanced* also uses the OpenGL 4 render system, with shadows and anti-aliased edges, and leaves RealView as each document saved it. *Compatible* keeps SOLIDWORKS' standard render system and changes only full-scene anti-aliasing. Every preset turns full-scene anti-aliasing off. With it on, SOLIDWORKS asks WGL for an 8× multisample format for each new view, and Apple GPUs stop at 4×, so that view would stay black.
- **Updates.** The launcher checks GitHub Releases in the background. Installation requires confirmation and an idle CAD session. The launcher checks the official asset’s SHA-256, app version, bundle ID and code signature before replacement. If Applications requires administrator access, it opens the verified disk image for the standard drag-to-install flow.
- **Activity and reports.** The supervisor records time with SOLIDWORKS running in local `usage.json`, excluding system sleep. The launcher shows totals and 53 weeks of daily activity. Reporting opens a public GitHub issue draft for review. It includes versions and an available exit code. Documents and logs stay on the Mac.
- **Languages.** The interface comes in English, Russian, Ukrainian, Simplified Chinese, German, French, Spanish, Japanese and Brazilian Portuguese (`Strings.swift`). Separately, the launcher lists the SOLIDWORKS languages installed in the prefix (`Program Files/SOLIDWORKS/lang`) and sets the one you choose for the next launch. Automatic mode selects the first installed macOS preference, then English if it is installed. The engine applies Wine’s UI locale and SOLIDWORKS’s English-menu setting for the session.
- **Finder.** On the first run of each version, and from the **Repair** button, it registers the app and both extensions. It also makes the app the default for each SOLIDWORKS extension's declared type (`com.solidworks.*`) and for the type Finder resolves the extension to, which another installed app may own. macOS asks the user to confirm the default app.

## Build

You need Xcode command-line tools and Python 3.11 or later, plus three prepared inputs:

1. **The CADMetalGL overlay.** Check out [WineMetalGL `72df1b5`](https://github.com/MetalSharp/WineMetalGL/tree/72df1b5d59ec6d7e4e8eb0514c2f3779a8170321) and apply `../patches/winemetalgl-4.1.0-cadmetalgl.patch`, then `../patches/cadmetalgl-gl4-realview-core.patch`. Build the core with CMake (target `winemetalgl_core`). Concatenate the bridge patches in order: `cadmetalgl-window-shape-holes.patch`, `cadmetalgl-swap-copy.patch`, `cadmetalgl-choose-swap-copy.patch`. Then run:
   ```sh
   python3 ../build-overlay.py /path/to/wine-headers/ --llvm-bin /path/to/llvm-mingw/bin \
     --core build/libwinemetalgl.dylib --source /path/to/patched/WineMetalGL \
     --bridge-patch bridge.patch --output overlay-dir
   ```
   Keep the original `opengl32.dll` forwarders from the v0.4.0 overlay, and regenerate `manifest.json`.
2. **Compatibility DLLs.** `wbemprox.dll`, `msvcp140_atomic_wait.dll` and `WpfShutdownProfiler.dll`, with `checksums.json`. [The engine README](../README.md#rebuild-auxiliary-modules) shows how to build them.
3. **CADNativeUI modules.** Build them with `../ui-lab/CADNativeUI/build_release.py` from the patches in that folder.

Then build the app:

```sh
python3 build-app.py "SOLIDWORKS 2025.app" --overlay overlay-dir --compat compat-dir \
  --cadnativeui cadnativeui-dir --version 0.6.4
```

The script compiles the launcher, the guest bridge (`x86_64-w64-mingw32-gcc`) and the Quick Look extensions. It writes the document types into `Info.plist`, copies the license notices and signs the bundle ad hoc.

For an isolated launcher trial, pass `--no-finder-registration` to skip automatic changes to the default Finder associations. Finder's **Open With** still works.

Run the launcher tests with `bash test-launcher.sh`. GitHub Actions builds this app, verifies its code signature and creates the DMG and ZIP. CI recompiles the Swift launcher, the Quick Look extensions and the guest bridge. It uses the checksummed overlay and Wine modules of the pinned release as inputs. Update the release pin and SHA-256 in `.github/workflows/macos-package.yml` when shipping rebuilt compatibility modules.

## Quick Look

The extensions read the preview SOLIDWORKS stores in each file, without starting SOLIDWORKS:

- **SOLIDWORKS 2015 and later.** The preview is a deflated stream in the document container: a PNG, or in files saved by some older releases a DIB.
- **SOLIDWORKS 2014 and earlier.** The file is a Compound File Binary container. The extension follows the sector chains of its `PreviewPNG` stream, or the `Preview` DIB of very old files. ImageIO can't decode 8-bit run-length DIBs, so the extension decodes those itself.

Thumbnails are cropped to the model with a margin, because SOLIDWORKS draws the model small on a 640×480 canvas.
