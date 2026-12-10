This update fixes the graphics driver's memory growth. The launcher, Wine modules and Quick Look extensions are the same as in v0.6.1.

- **Memory.** CADMetalGL kept the peak of its per-frame staging memory for the whole session. A full-quality redraw of a large assembly can stage about 1.6 GB: edges drawn through a geometry shader after you zoom, or after rotating stops. With frames in flight, the driver kept about 4.8 GB per OpenGL context, so SOLIDWORKS reached 16 GB and macOS swapped. The driver now releases staging memory that has been unused for one second. It keeps 32 MB per context for reuse.
- **Reuse cost.** Reusing a block no longer scans every block under the GPU queue lock.
- **Diagnostics.** With `--gl-stats`, `winemetalgl:transient` log lines show staging memory by purpose (buffer updates and clears, textures, uniforms, vertices, indices, other) and the retained pool size. `WINEMETALGL_TRANSIENT_IDLE_MS` sets the release delay (default 1000). `0` keeps the old behaviour.

## Install

Download `SOLIDWORKS-2025-AppleSilicon-v0.6.2.dmg` and drag the app to Applications. If you use v0.6.1, the **Launcher** menu offers the update. Close SOLIDWORKS before installing. Requirements are unchanged: Apple Silicon, macOS 14 or later, native arm64 Python 3.11+, the pinned MetalSharp Wine v11.0 runtime and a dedicated native FEX prefix with your licensed SOLIDWORKS 2025 SP5 installation. Follow the [setup guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.2/README.md#get-started) or [инструкцию на русском](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.2/README.ru.md#как-начать). The app is ad-hoc signed. If Gatekeeper blocks the first launch, follow [Apple’s Open Anyway instructions](https://support.apple.com/en-us/102445).

## Live validation

Apple M4, 16 GB, macOS 27.2.1, SOLIDWORKS 2025 SP5 Student Edition, RealView (Maximum preset), MyCNC assembly:

| | v0.6.1 | v0.6.2 |
|---|---|---|
| Staging memory kept by the driver | about 4.8 GB (1,223 blocks of 4 MB), never released; SOLIDWORKS reached 16 GB in a working session | 32 MB per context, one second after a redraw |
| Mapped graphics memory (IOAccelerator) | 8.0 GB in that session | 0.6 GB after loading MyCNC, unchanged after repeated zooms |
| SOLIDWORKS memory around repeated zooms | grew and stayed | up to 9.3 GB while zooming, back to 7.09 GB each time |
| Mouse rotation, RealView | 26.4 FPS (v0.6.0 measurement) | 27.8 FPS |

All 373 CADMetalGL GPU tests and 99 host tests pass. The new test `gpu_memory_transient_pool_released_when_idle` fails when release is disabled.

Known: zooming large assemblies still redraws edges through the emulated geometry shader. Each such frame takes about 85 ms of GPU time (11 FPS), compared with 36 ms for rotation.

## Source

The CADMetalGL core is WineMetalGL 4.1.0 (`72df1b5`) plus `winemetalgl-4.1.0-cadmetalgl.patch`, `cadmetalgl-gl4-realview-core.patch` and the new [`cadmetalgl-transient-memory.patch`](../experiments/native-arm64-fex/patches/cadmetalgl-transient-memory.patch), applied in that order. The Wine bridge and its patches are unchanged from v0.6.0.
