This update makes the model view faster and removes a false low-memory warning. The launcher and the Quick Look extensions are the same as in v0.6.2.

- **Faster shaded and RealView views.** SOLIDWORKS clears two window-sized textures every frame, four with RealView. The graphics driver filled each one on the CPU and uploaded it: about 28 MB per texture for a full-screen Retina window, and most of the time of SOLIDWORKS's graphics thread. These clears now run on the GPU. In the SPECapc for SOLIDWORKS 2025 graphics tests, shaded views became 1.6–4.1 times faster and RealView views 1.3–4.8 times faster on six of the eight models. The other two never used these clears and ran at the same speed.
- **Faster zoom on large assemblies.** After a zoom, and when rotation stops, SOLIDWORKS redraws edges through a geometry shader. The driver emulated it with a separate compute pass and a copy of every emitted vertex. It now runs the shader inside the vertex stage that draws. On the MyCNC assembly, zoom went from 12 to 20–22 FPS. `WINEMETALGL_GS_INLINE=0` restores the old path.
- **No false "critically low on memory" warning.** SOLIDWORKS Resource Monitor compares the commit charge with the commit limit. Wine counted only free and inactive memory and the swap files that already exist. macOS adds swap files only when it needs them, so on a busy 16 GB Mac the charge reached about 93% and SOLIDWORKS warned while macOS still had room. A rebuilt `ntdll.so` now takes available memory from the kernel's own estimate, the figure `memory_pressure` prints. It also lets swap grow into the free space of the VM volume. It keeps a quarter of that space in reserve, at least 10 GB, and adds at most twice the RAM. The launcher turns this on with `CADNATIVEUI_MAC_COMMIT=1`.

## Install

Download `SOLIDWORKS-2025-AppleSilicon-v0.6.3.dmg` and drag the app to Applications. If you use v0.6.1 or v0.6.2, the **Launcher** menu offers the update. Close SOLIDWORKS before installing. Requirements are unchanged: Apple Silicon, macOS 14 or later, native arm64 Python 3.11+, the pinned MetalSharp Wine v11.0 runtime and a dedicated native FEX prefix with your licensed SOLIDWORKS 2025 SP5 installation. Follow the [setup guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.3/README.md#get-started) or [инструкцию на русском](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.3/README.ru.md#как-начать). The app is ad-hoc signed. If Gatekeeper blocks the first launch, follow [Apple’s Open Anyway instructions](https://support.apple.com/en-us/102445).

## Validation

Apple M4, 16 GB, macOS 27.2, SOLIDWORKS 2025 SP5 Student Edition, Maximum graphics preset (RealView, shadows, ambient occlusion).

**SPECapc for SOLIDWORKS 2025**, graphics tests, run as the official interface runs them (`bench.exe -f 100 -r 2 -all -silent -nocpu`), in a copy of the prefix. 1.0 is SPEC's reference workstation. The window was 3516×2028 pixels at 200% scaling. SPEC's rules ask for 1920×1080 at 100%, so this run drew about 3.4 times as many pixels. Eight of the ten models ran; Super car is listed under Known issues. The CPU tests need SOLIDWORKS Visualize and were not run. No score was submitted to SPEC.

| Score | Without the GPU clear | v0.6.3 |
|---|---|---|
| **Graphics composite** | **0.091** | **0.160** |
| Shaded | 0.071 | 0.133 |
| Shaded with edges | 0.078 | 0.133 |
| RealView, shadows, ambient occlusion | 0.078 | 0.167 |
| The same, with edges | 0.097 | 0.190 |
| Hidden lines removed | 0.193 | 0.197 |
| Drawing | 0.254 | 0.236 |
| Model load (not in the composite) | 0.327 | 0.330 |

Benchmark screenshots before and after the change differ by less than 1/255 on average.

**Zoom, MyCNC assembly, fit view:** 20.3–22.1 FPS (GPU 38–46 ms a frame), compared with 12.1–12.5 FPS (78–80 ms) on the old path. Rotation draws no geometry shader and stays at 25–27 FPS.

**Memory figures, MyCNC loaded:** the commit charge was 87.2% of a 37 GB limit with the stock module, and 41.4% of 69 GB with the new one. Available RAM read 7.2 GB, the 45% free that `memory_pressure` showed. With all 733 parts open, SOLIDWORKS exited in 5.4 s with no dialog. The stock module showed no dialog in that session either; in working sessions the warnings came at about 93%.

All 375 CADMetalGL GPU tests pass with and without the inline geometry shader, as do the 99 host tests and the launcher tests. New tests cover the GPU clear for every format family and the `ntdll.so` replacement in the runtime tree.

## Known issues

- **Super car** (SPECapc model) does not open: SOLIDWORKS stops responding while it loads `car body.SLDPRT`. The model-load thread repeats one emulated instruction, which points to the x86 emulator.
- **Hidden lines removed** is still slow on very large assemblies. For the SPECapc Jet Engine it took 211 s, against 8 s on the reference workstation.
- Model load runs at about a third of the reference speed. That time is SOLIDWORKS's own code running under emulation.
- Once in testing, SOLIDWORKS stayed at 100% CPU after **Exit**, with its documents already closed. Its main thread was looping through Win32 menu calls. Later exits, with this build and with v0.6.2, took 5–6 s. If it happens, quit `SLDWORKS.exe` in Activity Monitor.

## Source

The CADMetalGL core is WineMetalGL 4.1.0 (`72df1b5`) plus `winemetalgl-4.1.0-cadmetalgl.patch`, `cadmetalgl-gl4-realview-core.patch`, `cadmetalgl-transient-memory.patch` and the new [`cadmetalgl-inline-geometry-shader.patch`](../experiments/native-arm64-fex/patches/cadmetalgl-inline-geometry-shader.patch) and [`cadmetalgl-gpu-texture-clear.patch`](../experiments/native-arm64-fex/patches/cadmetalgl-gpu-texture-clear.patch), applied in that order. The new `ntdll.so` is MetalSharp Wine `4baf68bd767a` with [`ntdll-macos-commit.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/ntdll-macos-commit.patch), built by `ui-lab/CADNativeUI/build_ntdll.py`. The other Wine modules are unchanged from v0.6.0.
