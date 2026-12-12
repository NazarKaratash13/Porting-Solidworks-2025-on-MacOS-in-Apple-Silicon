This update makes shaded views about twice as fast on a Retina display and RealView about 20% faster. The picture, the resolution and the detail are the same as in v0.6.3. Opening and saving files didn't get faster.

- **Draw counts stay on the GPU.** SOLIDWORKS culls large models on the GPU and then draws with `glMultiDrawElementsIndirectCount`. The driver used to wait for the GPU and read each count on the CPU. Now the GPU takes the count itself. Programs without textures use a Metal indirect command buffer. Metal doesn't let such pipelines bind textures, so the others run a small kernel that empties the commands past the count. `WINEMETALGL_GPU_DRAW_COUNT=0` restores the old path.
- **Fewer full-screen passes.** SOLIDWORKS clears its layers well before it draws them, and each clear stored a whole Retina-sized target. The driver now holds a clear and makes it the load action of the next pass on that target. If anything reads or copies the texture first, the clear runs at that point. `WINEMETALGL_PARK_CLEARS=0` turns this off.
- **Window lookups without a server call.** After each message SOLIDWORKS walks about 640 windows, up to 65,000 `GetWindow` calls a second, and Wine asked its server every time. A rebuilt `wineserver` now counts window changes in shared memory, and `win32u.so` reuses an answer while the count stands. A change made by any process makes every stored answer stale at once; nothing is kept by time. One such call takes 0.02 µs, down from 6.4 µs. Other Windows calls are as fast as before.

The launcher and the Quick Look extensions are the same as in v0.6.3.

## Install

Download `SOLIDWORKS-2025-AppleSilicon-v0.6.4.dmg` and drag the app to Applications. From v0.6.1 on, the **Launcher** menu offers the update. Close SOLIDWORKS before installing. Requirements are unchanged: Apple Silicon, macOS 14 or later, native arm64 Python 3.11+, the pinned MetalSharp Wine v11.0 runtime and a dedicated native FEX prefix with your licensed SOLIDWORKS 2025 SP5 installation. Follow the [setup guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.4/README.md#get-started) or [инструкцию на русском](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.6.4/README.ru.md#как-начать). The app is ad-hoc signed. If Gatekeeper blocks the first launch, follow [Apple’s Open Anyway instructions](https://support.apple.com/en-us/102445).

## Validation

Apple M4, 16 GB, macOS 27.2, SOLIDWORKS 2025 SP5 Student Edition, Maximum graphics preset (RealView, shadows, ambient occlusion), 3516×2022–2024 pixels at 200% scaling, in a copy of the prefix. Times are in seconds; lower is better.

**SPECapc for SOLIDWORKS 2025**, two graphics tests. MyCNC is our own assembly run through the same benchmark. No score was submitted to SPEC.

| Model | Test | v0.6.3 | v0.6.4 |
|---|---|---|---|
| Motor | Shaded | 8.5–8.9 | 3.8–4.3 |
| Motor | RealView, shadows, ambient occlusion | 11.6–11.7 | 9.0–10.3 |
| MyCNC | Shaded | 9.0–9.7 | 3.8–4.2 |
| MyCNC | RealView, shadows, ambient occlusion | 13.5–13.9 | 11.0 (one run) |

**SOLIDWORKS Performance Test (Rx) 2025**, five passes:

| Score | v0.6.3 | v0.6.4 |
|---|---|---|
| Overall | 132.2 | **125.0** |
| Graphics | 30.5 | **24.6** |
| RealView | 27.6 | **22.2** |
| Processor | 26.8 | 26.1 |
| I/O (open and save) | 74.9 | 74.3 |
| Simulation | 19.9 | 19.3 |

Part of the Rx gain comes from two slow passes in the v0.6.3 run, which also started on battery. On the last three passes Graphics went from 27.7 to 24.6 and RealView stayed at 22.

**Image quality.** On Motor, every pixel of the benchmark screenshots matches v0.6.3 in both tests. On MyCNC the shaded screenshot is identical. With RealView, 469 of 7.1 million pixels differ; two v0.6.3 runs differ from each other in 576.

All 378 CADMetalGL GPU tests pass with and without the inline geometry shader, as do the 99 host tests and the launcher tests. A test with two processes that reorder, add and remove each other's windows checks the window lookups.

## Known issues

- **One crash we couldn't explain.** In testing, SOLIDWORKS once closed about 19 seconds into opening MyCNC, with repeated access violations in a window procedure. That was an earlier test build of the same changes. The next 16 opens were clean, the last ten of them with this release. v0.6.3 was opened only twice in the same test, so we can't say which version the crash comes from. Save your work as usual. If it happens to you, turn the window lookups off (see [Source](#source)) and report it from the **Launcher** menu.
- The known issues of [v0.6.3](RELEASE-v0.6.3.md#known-issues) are unchanged: Super car doesn't open, hidden lines removed is slow on very large assemblies, and opening files is slow because SOLIDWORKS's own code runs under emulation.

## Source

The CADMetalGL core is the one of v0.6.3 plus [`cadmetalgl-gpu-draw-count.patch`](../experiments/native-arm64-fex/patches/cadmetalgl-gpu-draw-count.patch). The [engine README](../experiments/native-arm64-fex/README.md#source-and-build) lists the patches in order. The new `wineserver` is MetalSharp Wine `4baf68bd767a` with [`wineserver-window-tree-serial.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/wineserver-window-tree-serial.patch), built by `ui-lab/CADNativeUI/build_wineserver.py`. `win32u.so` adds [`win32u-window-tree-cache.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/win32u-window-tree-cache.patch) and now targets macOS 15 like the signed runtime. The launcher turns the window lookups on with `CADNATIVEUI_WINDOW_TREE_CACHE=1`. `"window_tree_cache": false` in `~/Library/Application Support/SOLIDWORKS ARM64/config.json` turns them off.
