# SOLIDWORKS 2025 on Apple Silicon: ARM64/FEX + CADMetalGL

This is the project's main performance build for the tested Apple M4 configuration.
The previous Rosetta/V3 launcher is retained as a fallback. This is an independent
compatibility project, not a native SOLIDWORKS release or a certified GPU driver.

**v0.6.0:** the release ships this engine inside the Mac app *SOLIDWORKS 2025*, with a launcher,
Finder integration and RealView. [Release notes](../../docs/RELEASE-v0.6.0.md) and
[how the app is built](launcher/README.md). The sections below describe the engine underneath and
the manual `launch.py` route, which still works.

## Source and build

- [WineMetalGL 4.1.0, pinned source](https://github.com/MetalSharp/WineMetalGL/tree/72df1b5d59ec6d7e4e8eb0514c2f3779a8170321) plus [the corresponding CADMetalGL core, Wine bridge, generators and test changes](patches/winemetalgl-4.1.0-cadmetalgl.patch). For v0.6.0, apply [the GL4/RealView core changes](patches/cadmetalgl-gl4-realview-core.patch) on top: GPU multi-draw-indirect, swap-copy pixel formats and SPIRV-Cross fixes. For v0.6.2, also apply [the staging memory release](patches/cadmetalgl-transient-memory.patch). For v0.6.3, also apply [the inline geometry shader](patches/cadmetalgl-inline-geometry-shader.patch): SOLIDWORKS's silhouette-edge geometry shader runs in the vertex stage instead of a separate compute pass, which roughly doubles the frame rate while zooming (set `WINEMETALGL_GS_INLINE=0` to use the old path), and [the GPU texture clear](patches/cadmetalgl-gpu-texture-clear.patch): `glClearTexImage` of a whole level becomes a render pass load action instead of a CPU fill and upload. SOLIDWORKS clears two window-sized textures a frame (four with RealView), so this roughly doubles shaded and RealView frame rates on a Retina display. For v0.6.4, also apply [the GPU draw count](patches/cadmetalgl-gpu-draw-count.patch): `glMultiDraw*IndirectCount` takes its count on the GPU instead of waiting for it on the CPU (`WINEMETALGL_GPU_DRAW_COUNT=0` uses the old path), and a pass that only clears becomes the load action of the next pass on the same target (`WINEMETALGL_PARK_CLEARS=0` runs each clear at once). For v0.8.0, also apply [line stipple](patches/cadmetalgl-line-stipple.patch) after the GPU draw count: it draws `glLineStipple` dashes (hidden lines, centerlines, construction geometry) with a vertex and fragment shader variant for line draws while `GL_LINE_STIPPLE` is on (`WINEMETALGL_LINE_STIPPLE=0` keeps lines solid, `WINEMETALGL_LINE_STIPPLE_SCALE=2` doubles the dash length on Retina displays); [`try-line-stipple.sh`](try-line-stipple.sh) builds that core and starts SOLIDWORKS once with it, leaving the app unchanged. For v0.9.1, also apply, in this order, [smooth present](patches/cadmetalgl-smooth-present.patch), which smooths the edges of a frame as it is shown ([SMAA](https://github.com/iryoku/smaa), `WINEMETALGL_SMAA=1`, set by `launch.py`), waits for the frame before it so that the view follows the mouse without a queue of frames (`WINEMETALGL_LOW_LATENCY=0` queues them), marks the window's colours as sRGB (`WINEMETALGL_SRGB_LAYER=0` leaves them to the display) and lets the GPU compress 4× multisample textures; [still samples](patches/cadmetalgl-still-samples.patch), which adds up 16 frames of a view that stands still, each shifted by a part of a pixel, and shows their average (`WINEMETALGL_STILL_SAMPLES=16`, set by `launch.py`; 0 turns it off); and [geometry scratch](patches/cadmetalgl-geometry-scratch.patch), which keeps the vertices captured for geometry shaders in one 64 MB buffer instead of over 1 GB a frame. [Still frames](patches/cadmetalgl-still-frames.patch), applied last of the bridge patches, after [ancestor regions](patches/cadmetalgl-ancestor-regions.patch) (room for the tabs of a pinned Task Pane), asks SOLIDWORKS for those frames 150 ms after the last one of its own, one at a time and only without input; [`try-smooth-view.sh`](try-smooth-view.sh) builds and tries all of them in the same way. Not in a release yet: [finer shadows](ui-lab/patches/cadmetalgl-finer-shadows.patch), after the other core patches, which draws the one 1024×1024 shadow map SOLIDWORKS has for the whole model at twice the size (`WINEMETALGL_SHADOW_MAP_SCALE=2`, set by `launch.py`; up to 4, 1 leaves it alone) and shifts it by a part of its pixel in each still sample, so that shadow edges have no steps at rest; [still samples over](ui-lab/patches/cadmetalgl-still-samples-over.patch), after it, which refuses the next still sample once the program has drawn into the front buffer, as SOLIDWORKS does for a highlight under the pointer; and [still frames count](ui-lab/patches/cadmetalgl-still-frames-count.patch), last of the bridge patches, which lets large assemblies have all 16 still samples: how many fit into 1.5 seconds is counted from the second one, since the first is the slowest. It also stops when the core refuses a sample: before, SOLIDWORKS painted the whole view once more for nothing, just as the pointer reached the model. Then apply the bridge patches [window shape holes](patches/cadmetalgl-window-shape-holes.patch), [swap copy](patches/cadmetalgl-swap-copy.patch) and [PFD_SWAP_COPY choice](patches/cadmetalgl-choose-swap-copy.patch), in that order.
- [MetalSharp Wine/FEX v11.0, exact runtime pin and hashes](runtime.lock.json). Use that upstream runtime and matching Wine headers; don't reuse an x86-64 CrossOver prefix.
- Optional open-source [Wine WMI adapter](patches/wbemprox-macos-adapter-projection.patch) and [C++ thread budget](patches/msvcp140-atomic-wait-stl-budget.patch) changes were used in benchmarking; build these Wine DLLs from the matching Wine tree if needed. The WMI change preserves actual MAC addresses; it does not change the GPU vendor. The release includes the matching Wine modules and a process-local open-source WPF shutdown helper. The helper matches a known version of the installed WindowsBase using a SHA-256 digest and then rearranges only the matching locally loaded method in memory. An unrecognized WindowsBase body is left alone. No original implementation bytes or Framework files are redistributed.
- Open-source notices are included. No SOLIDWORKS binaries, product license files/keys, Wine prefix, CAD models, logs, signing material or user settings are included. Install and license SOLIDWORKS separately through the vendor.

On an Apple Silicon Mac with Xcode CLI tools, CMake, Python 3.11+ and LLVM MinGW
with ARM64EC and i686 compilers:

```sh
git clone https://github.com/MetalSharp/WineMetalGL.git
git -C WineMetalGL checkout --detach 72df1b5d59ec6d7e4e8eb0514c2f3779a8170321
./build.sh "$PWD/WineMetalGL" /path/to/matching/wine-runtime /path/to/llvm-mingw/bin "$PWD/build-local"
```

This archives the pinned tree, applies the patch, builds/tests the Metal core,
then compiles both PE slices, checks architecture, ad-hoc signs the native modules, and generates
an integrity manifest in `build-local/overlay`. Do not distribute the work folder. The source patch omits the later laboratory vertex-stream capture, which is not present in the measured bridge.

## Use the release ZIP

Unpack the ZIP to a location you keep. Obtain the pinned MetalSharp Wine/FEX runtime from its upstream publisher and install SOLIDWORKS 2025 SP05 separately in a dedicated native FEX prefix with your own license. The ZIP is not a SOLIDWORKS installer and contains no runtime or vendor files.

```sh
python3 configure-release.py --runtime /path/to/MetalSharp-Wine.app \
  --prefix /path/to/your/fex-prefix --config "$HOME/solidworks-fex.local.json"
python3 launch.py --config "$HOME/solidworks-fex.local.json" --initialize-adapter
```

With the application open, enable Enhanced Graphics Performance and disable Software OpenGL, then close it normally. Start it again without `--initialize-adapter` to use the M4 profile. If the driver identity differs, the launcher refuses the compatibility profile rather than spoofing the adapter. To make a Finder app, use `make-launcher.py` as described below.

## Rebuild auxiliary modules

- From [MetalSharp Wine commit 4baf68bd767aff04f3671cb8a80adca41c9a3eaf](https://github.com/MetalSharp/MetalSharp-Wine/tree/4baf68bd767aff04f3671cb8a80adca41c9a3eaf), apply the two matching Wine patches and configure the build with `--enable-archs=arm64ec,aarch64 --disable-tests --without-x --without-gstreamer --without-oss --without-pulse --without-alsa`. Build the `dlls/wbemprox/aarch64-windows/wbemprox.dll` and `dlls/msvcp140_atomic_wait/aarch64-windows/msvcp140_atomic_wait.dll` targets using LLVM MinGW, and strip only debug symbols. The DLL filenames do not indicate that these are Microsoft files; they are Wine builds.
- For the helper, use [the .NET Runtime v8.0.0 corprof.h API header](https://github.com/dotnet/runtime/blob/v8.0.0/src/coreclr/pal/prebuilt/inc/corprof.h), SHA-256 `c9059849050193c66a89e573ec0983f91b62177b8d67816c633741a5e312650e`, and `shutdown-compat/build.sh /path/to/headers WpfShutdownProfiler.dll`. The shipped helper uses [GCC 16.2.0](https://github.com/gcc-mirror/gcc/tree/releases/gcc-16.2.0) with the GCC Runtime Library Exception; the corresponding notices are included.

## Launch

1. Use a separate, already installed/licensed 2025 SP05 FEX prefix. The launcher
   neither clones an existing prefix nor installs SOLIDWORKS. On initial setup,
   start the app once with the matching CADMetalGL overlay so the real adapter is
   recorded in the application's Current key. Turn on Enhanced Graphics
   Performance in SOLIDWORKS, turn off Software OpenGL, and restart. Keep your
   old setup for fallback. On other devices or driver IDs this profile is not enabled.
2. Copy [config.example.json](config.example.json) outside the repository and fill
   the three paths. Use a private config; never publish it. Registry workarounds
   from other devices or virtualization platforms are not part of this build.
3. `python3 launch.py --config /path/to/local.json --check` validates the files;
   `--check-profile` checks setting and restoring the profile without opening CAD.
   Remove the check switch to launch; optional model arguments are Windows paths
   already mapped in the prefix. This does not expose the whole Mac as drive Z:.
4. Optional Finder launcher: `python3 make-launcher.py /path/to/local.json "$HOME/Applications/SOLIDWORKS 2025 ARM64.app"`. It bundles only the launcher and points to your private config. It does not contain a runtime or a copy of SOLIDWORKS.

The launcher holds an exclusive local lock, verifies the native overlay and
the real WineMetalGL/M4 labels that SOLIDWORKS observed, applies the exact
`WineMetalGL\Workarounds=0` candidate during the run, and restores the original
profile and staged modules on clean exit. Conflicting pre-existing nonzero
profiles are left alone. Parallel immediate-mode workers and experimental
diagnostic logging are off. No proprietary executable is patched and no
hardware capability or GPU identity is overridden. Following a forced process
kill, preserve the `SWV3Profile-*` registry backup and `.swv3-fex-original-*`
DLL backups. The next launch finishes an unfinished registry transaction before staging DLLs: it removes the `Workarounds=0` value it had added and restores the `Current` key from `current.reg`, as a clean exit does, and checks the result (`transaction.json` in the folder records the step the session reached). The state the crash left is exported to `before-recovery.reg` first. When anything is unexpected (an unreadable journal, an incomplete backup, files of someone else, a failed check) the launch stops and every file is kept; do not delete the registry backup just to dismiss that warning. A folder from a launcher older than this has no journal: its `Current` key is restored and the vendor value is left as found. Staged modules are recovered the same way before they are staged again: the `.swv3-fex-original-*` module goes back in place (a `.swv3-fex-added-*` marker means there was none, and the copy is removed). A module in place that is not the current candidate, for example after an update, is kept as `.swv3-fex-unknown-*` rather than overwritten.

## Measured result on MyCNC

**v0.6.0:** 26.4 FPS median with RealView, shadows, ambient occlusion and anti-aliased edges. The view was
1800×943 and the assembly was rotated with the middle mouse button, sent to the view window. Frames took
37.9 ms (median) and 39.9 ms (p90). With shadows and ambient occlusion on, v0.4.0 ran this test at about
1.4 FPS, and it couldn't show RealView.

The v0.4.0 measurement below was taken without shadows or ambient occlusion:

Four fresh sessions on an M4, 733 occurrences, Retina 3606×2158, full detail:
**2.67 → 17.32 visible FPS** median when rotating through COM and
**2.77 → 11.43 FPS** median with the original mouse-input script. The latter
used 80 ms between events; it is not the maximum drag FPS. Camera and
resolution match; global RealView readback differed between modes. The
older 16.66 COM / 12.42 drag checkpoint is a separate observed run. All four
registry rollbacks passed. Native SOLIDWORKS GL4 was not loaded. This is
the faster shader route, not a 30 FPS or fully verified RealView claim.
