# SOLIDWORKS 2025 on Apple Silicon: ARM64/FEX + CADMetalGL

This is the project's main performance build for the tested Apple M4 configuration.
The previous Rosetta/V3 launcher is retained as a fallback. This is an independent
compatibility project, not a native SOLIDWORKS release or a certified GPU driver.

## Source and build

- [WineMetalGL 4.1.0, pinned source](https://github.com/MetalSharp/WineMetalGL/tree/72df1b5d59ec6d7e4e8eb0514c2f3779a8170321) plus [the corresponding CADMetalGL core, Wine bridge, generators and test changes](patches/winemetalgl-4.1.0-cadmetalgl.patch).
- [MetalSharp Wine/FEX v11.0, exact runtime pin and hashes](runtime.lock.json). Use that upstream runtime and matching Wine headers; don't reuse an x86-64 CrossOver prefix.
- Optional open-source [Wine WMI adapter](patches/wbemprox-macos-adapter-projection.patch) and [C++ thread budget](patches/msvcp140-atomic-wait-stl-budget.patch) changes were used in benchmarking; build these Wine DLLs from the matching Wine tree if needed. The WMI change preserves actual MAC addresses; it does not change the GPU vendor. The benchmark used a local WPF shutdown companion that is not included. With the source-only launcher, the control part opened but SOLIDWORKS returned exit code 3 on shutdown; the registry and DLL rollback still completed. Keep V3 as a fallback for workflows that require validated clean shutdown.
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
DLL backups. The launcher reports any unfinished registry transaction before opening Wine or staging DLLs. Verify and restore the original settings before launching again; do not delete the registry backup just to dismiss the warning.

## Measured result on MyCNC

Four fresh sessions on an M4, 733 occurrences, Retina 3606×2158, full detail:
**2.67 → 17.32 visible FPS** median when rotating through COM and
**2.77 → 11.43 FPS** median with the original mouse-input script. The latter
used 80 ms between events; it is not the maximum drag FPS. Camera and
resolution match; global RealView readback differed between modes. The
older 16.66 COM / 12.42 drag checkpoint is a separate observed run. All four
registry rollbacks passed. Native SOLIDWORKS GL4 was not loaded. This is
the faster shader route, not a 30 FPS or fully verified RealView claim.
