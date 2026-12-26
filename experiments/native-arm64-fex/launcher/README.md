# SOLIDWORKS 2025.app: the Mac launcher

`build-app.py` builds the app that the [v0.6.0 release](../../../docs/RELEASE-v0.6.0.md) ships: a SwiftUI launcher with the ARM64/FEX engine, the CADMetalGL overlay, the CADNativeUI Wine modules and the Quick Look extensions.

```
SOLIDWORKS 2025.app/Contents
├── MacOS/SOLIDWORKS                 the launcher (Sources/*.swift), arm64, macOS 14+
├── Helpers/sw-setup                 installing, finding, moving and running programs; ANSYS (../sw-setup, Rust)
├── PlugIns/SOLIDWORKSThumbnail.appex  Finder thumbnails  (tools/solidworks-quicklook)
├── PlugIns/SOLIDWORKSPreview.appex    Quick Look preview
└── Resources/engine
    ├── launch.py                    the engine: prefix checks, graphics presets, Wine and FEX start
    ├── launcher_runtime.py         prefix session handoff and local activity
    ├── product.py                   SOLIDWORKS versions
    ├── design_tables.py, workbook.py, embedded_table.py, solidworks_com.py   Excel design tables
    ├── menu_icons.py, windows_image.py   icons of the SOLIDWORKS menus for the macOS menu bar
    ├── overlay/                     CADMetalGL: core dylib, Wine bridge, opengl32 forwarders, manifest
    ├── compat/                      wbemprox, msvcp140_atomic_wait, WPF shutdown helper (Wine builds)
    └── cadnativeui/                 rebuilt Wine modules, cadnativeui_bridge.exe, SwBridge.exe
```

The app holds no SOLIDWORKS files, license, Wine runtime or Windows components. Users choose their own MetalSharp Wine runtime and their own prefix with a licensed SOLIDWORKS 2025 SP5. The launcher saves both paths in `~/Library/Application Support/SOLIDWORKS ARM64/config.json`.

In `config.json` the main installation stays at the top level, where earlier launchers read it. Other versions are entries of `programs`, each with its own `prefix`, `program` (path of `SLDWORKS.exe` in the prefix), `year` and `version`; `active_program` names the one in use. `design_tables` holds `enabled` and `update_table`. `moving` is there only while `sw-setup programs move` moves a folder, and the next start uses it to finish or undo an interrupted move.

## Keyboard and preview

- The switcher at the top of the sidebar chooses **SOLIDWORKS** or **ANSYS**. ⌃Tab switches between them. Each keeps its own page, colour, status and launch button, and a dot marks the one that is running. Starting SOLIDWORKS from Finder or ⌘O switches to it.
- For SOLIDWORKS use ⌘1–⌘4 for Recent, Excel, Programs and Settings; for ANSYS ⌘1 is Workbench and ⌘2 Settings. ⌘O opens a file picker. ⌘Return starts the selected application, or brings the running SOLIDWORKS session forward.
- In Recent, ⌘F filters by file name or extension. Return leaves the search field. Left and Right step through the results. Escape restores the filmstrip or clears the filter. Select the expand button in the preview to hide thumbnails without leaving the model.
- The filmstrip and viewer share stored images. Small decoded meshes can be reused. Cache keys include file identity, size and timestamps, so the next refresh detects changes at the same path. Large meshes wait briefly during rapid selection, while a saved image can appear immediately.
- Programs reuses folder sizes for up to a minute when switching tabs. Installation checks actual available space separately.

## What the launcher does

- **Launch.** It writes a session config that points `launch.py` at the engine inside the bundle, then starts it. Files opened from Finder while SOLIDWORKS starts are queued. Once the supervisor publishes a live session, the launcher can send documents even with the window on another Space. It checks the session identity before each attempt and retries only an explicit bridge-not-ready response from the guest bridge (`cadnativeui_bridge.exe --open`).
- **Graphics presets.** *Maximum*, the default, starts SOLIDWORKS' OpenGL 4 render system and turns on RealView in each document through the bridge, plus shadows and ambient occlusion. *Balanced* also uses the OpenGL 4 render system, with shadows, and leaves RealView as each document saved it. *Compatible* keeps SOLIDWORKS' standard render system and changes only full-scene anti-aliasing. Full-scene anti-aliasing is off unless the user turns on *Smooth edges in the 3D view* (`--smooth-view`). SOLIDWORKS then asks WGL for an 8× multisample format for each new view, and the bridge gives it the 4× that Apple GPUs have.
- **Units of new documents.** `--new-units` gives the guest bridge the unit system, and the bridge sets it when SOLIDWORKS announces a new document.
- **Toolbox.** `sw-setup programs toolbox` takes the models from the installation files, unpacks the missing ones into the Toolbox folder of the prefix, replaces the Toolbox index and lets the add-in start with SOLIDWORKS.
- **Updates.** The launcher reads the signed `update.json` of the latest release (`Updates.swift`), shows the notes, and after confirmation with no CAD session running downloads the zip, checks its SHA-256, bundle ID, version and code signature, copies the settings into `Backups`, swaps the app in place and keeps the replaced one in `Updates/Previous` for *Go Back*. `release.json` names the repository, the update keys and the release certificate. [docs/UPDATES.md](../../../docs/UPDATES.md) covers the feed, the release keys, publishing and renaming the repository. If the app's folder is not writable, the launcher says so and opens the release page.
- **Activity and reports.** The supervisor records time with SOLIDWORKS running in local `usage.json`, excluding system sleep. The launcher shows totals and 53 weeks of daily activity. A report is a ZIP file in `~/Library/Logs/SOLIDWORKS-ARM64/reports` with the description, versions, a screenshot the user picks and the end of the last session log (`Reports.swift` replaces names, paths, addresses and serial numbers). The launcher can open a public GitHub issue draft, but it uploads nothing. Crashes, hangs and display defects of a session are recorded too, and sent only with consent: [docs/INCIDENTS_RU.md](../../../docs/INCIDENTS_RU.md).
- **Recent files.** `recents.json` keeps what Finder and the launcher opened. `RecentFiles.swift` merges it with the *Recent File List* in the registry of the prefix. The 3D view is `SWModelView` of `tools/solidworks-quicklook`, imported through `Bridging.h`.
- **Programs.** `sw-setup programs install` runs an installer the user downloaded, in a new prefix or in an APFS clone of an existing one, which already has the Windows components. `sw-setup programs move` holds the launch locks of all prefixes, renames or copies, compares every file and rewrites the paths in `config.json`; with `--keep-old` a folder copied to another disk also stays at its old place (listed in `moved`) until `discard`, and `restore` returns to it. `sw-setup programs prepare` compiles the .NET assemblies of SOLIDWORKS that have no native image, with the ngen.exe of the prefix; `--undo` removes them. SOLIDWORKS 2025 started no faster with them (median of three starts: 33.8 s against 33.7 on an M4; only one of the 63 new images was loaded), so the launcher does not offer it. Nothing is downloaded.
- **Design tables.** `launch.py` starts `design_tables.py` with the session. The guest bridge and the launcher leave request files for it, and `SwBridge.exe` makes its SOLIDWORKS API calls.
- **Languages.** The interface comes in English, Russian, Ukrainian, Simplified Chinese, German, French, Spanish, Japanese and Brazilian Portuguese (`Strings.swift`, `SupportStrings.swift`, `PanelStrings.swift`). Separately, the launcher lists the SOLIDWORKS languages installed in the prefix (`Program Files/SOLIDWORKS/lang`) and sets the one you choose for the next launch. Automatic mode selects the first installed macOS preference, then English if it is installed. The engine applies Wine’s UI locale and SOLIDWORKS’s English-menu setting for the session.
- **Finder.** On the first run of each version, and from the **Repair** button, it registers the app and both extensions. It also makes the app the default for each SOLIDWORKS extension's declared type (`com.solidworks.*`) and for the type Finder resolves the extension to, which another installed app may own. macOS asks the user to confirm the default app.

## Build

You need Xcode command-line tools and Python 3.11 or later, plus three prepared inputs:

1. **The CADMetalGL overlay.** Check out [WineMetalGL `72df1b5`](https://github.com/MetalSharp/WineMetalGL/tree/72df1b5d59ec6d7e4e8eb0514c2f3779a8170321) and apply `../patches/winemetalgl-4.1.0-cadmetalgl.patch`, then the other core patches in this order: `cadmetalgl-gl4-realview-core.patch`, `cadmetalgl-transient-memory.patch`, `cadmetalgl-inline-geometry-shader.patch`, `cadmetalgl-gpu-texture-clear.patch`, `cadmetalgl-gpu-draw-count.patch`, `cadmetalgl-line-stipple.patch`, `cadmetalgl-smooth-present.patch`, `cadmetalgl-still-samples.patch`, `cadmetalgl-geometry-scratch.patch`, `cadmetalgl-finer-shadows.patch`, `cadmetalgl-still-samples-over.patch`, `cadmetalgl-frame-compare.patch`, `cadmetalgl-scene-reuse.patch`, `cadmetalgl-whole-picture.patch`, `cadmetalgl-last-vertex.patch`. Build the core with CMake (target `winemetalgl_core`). Concatenate the bridge patches in order: `cadmetalgl-window-shape-holes.patch`, `cadmetalgl-swap-copy.patch`, `cadmetalgl-choose-swap-copy.patch`, `cadmetalgl-moving-holes.patch`, `cadmetalgl-four-samples.patch`, `cadmetalgl-sharp-reflections.patch`, `cadmetalgl-window-size.patch`, `cadmetalgl-ancestor-regions.patch`, `cadmetalgl-still-frames.patch`, `cadmetalgl-still-frames-count.patch`, `cadmetalgl-reorder-holes.patch`, `cadmetalgl-moving-view.patch`, `cadmetalgl-covered-view.patch`. Then run:
   ```sh
   python3 ../build-overlay.py /path/to/wine-headers/ --llvm-bin /path/to/llvm-mingw/bin \
     --core build/libwinemetalgl.dylib --source /path/to/patched/WineMetalGL \
     --bridge-patch bridge.patch --output overlay-dir
   ```
   Keep the original `opengl32.dll` forwarders from the v0.4.0 overlay, and regenerate `manifest.json`.
2. **Compatibility DLLs.** `wbemprox.dll`, `msvcp140_atomic_wait.dll` and `WpfShutdownProfiler.dll`, with `checksums.json`. [The engine README](../README.md#rebuild-auxiliary-modules) shows how to build them.
3. **CADNativeUI modules.** Build them with `../ui-lab/CADNativeUI/build_release.py` from the patches in that folder. `build_pe.py` there makes `mshtml.dll` and `user32.dll`.

Then build the app:

```sh
python3 build-app.py "SOLIDWORKS 2025.app" --overlay overlay-dir --compat compat-dir \
  --cadnativeui cadnativeui-dir --version 0.8.0
```

The script compiles the launcher, the two guest bridges (`x86_64-w64-mingw32-gcc`) and the Quick Look extensions. It writes the document types and the update settings of `release.json` into `Info.plist`, copies the license notices and signs the bundle ad hoc, or with `--identity` and `--keychain` with the release certificate (`release-keys.sh`).

The build bundles an ARM64 CPython 3.11 runtime pinned by SHA-256. Pass
`--python-archive` to reuse the verified archive. For a public release, build
with `--identity "Developer ID Application: …" --developer-id`, then run
`package-app.sh APP OUTPUT --notary-profile KEYCHAIN_PROFILE` to submit and
staple both the app and the DMG. Without a Developer ID, the default package is
for local testing.

For an isolated launcher trial, pass `--no-finder-registration` to skip automatic changes to the default Finder associations. Finder's **Open With** still works. With `SOLIDWORKS_LAUNCHER_TEST=/some/folder` in the environment the launcher keeps its settings and logs in that folder instead of your library; after an update it reopens with both. A test copy shares the UserDefaults of `org.swv3.arm64-fex` unless its bundle ID is changed.

Run the launcher tests with `bash test-launcher.sh`. GitHub Actions builds this app, verifies its code signature and creates the DMG and ZIP. CI recompiles the Swift launcher, the Quick Look extensions and the guest bridge. It uses the checksummed overlay and Wine modules of the pinned release as inputs. Update the release pin and SHA-256 in `.github/workflows/macos-package.yml` when shipping rebuilt compatibility modules.

## ANSYS Student beta

Choose **ANSYS** in the sidebar switcher. Its Workbench page has three steps: **Choose ZIP…** takes the original Windows x64 Student archive, **Install** is enabled if there is space for the extracted media and the installation reserve, and **Launch Workbench** becomes available when the executable is found in the ANSYS prefix. Follow the vendor's installer and keep its default destination. Once Workbench is installed, the sidebar button and ⌘Return launch it. The two applications use separate prefixes. Testing reached the ANSYS installer window. A complete ANSYS installation, Workbench launch and concurrent use with SOLIDWORKS still need verification.

If the installation does not fit, **Check wizard** uses just the ANSYS setup files in an independent test prefix. This can verify the window's startup. Workbench and dependency packages are excluded from this test. Wine and installer logs are under `ansys-student-271` in the launcher's support directory. The beta build uses a conservative 60 GB reserve beyond extracted media. A review build can enforce a project storage limit with `SWAnsysStorageLimit` and `SWAnsysStorageRoots` in its property list.

## Quick Look

`StoredModel.m` reads the display geometry that SOLIDWORKS saves with parts and assemblies, `ModelScene.m` turns it into a SceneKit scene and `ModelView.m` shows it. For drawings and files without that geometry, the extensions use the picture stored in the file, without starting SOLIDWORKS:

- **SOLIDWORKS 2015 and later.** The preview is a deflated stream in the document container: a PNG, or in files saved by some older releases a DIB.
- **SOLIDWORKS 2014 and earlier.** The file is a Compound File Binary container. The extension follows the sector chains of its `PreviewPNG` stream, or the `Preview` DIB of very old files. ImageIO can't decode 8-bit run-length DIBs, so the extension decodes those itself.

Thumbnails are cropped to the model with a margin, because SOLIDWORKS draws the model small on a 640×480 canvas.
