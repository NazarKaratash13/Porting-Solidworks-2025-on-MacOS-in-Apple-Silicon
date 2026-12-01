# SOLIDWORKS Native FEX Lab

This source preview documents the Apple Silicon runtime tested with the Windows x64 edition of SOLIDWORKS 2025 SP05. A signed ARM64 MetalSharp Wine host runs ARM64EC Windows system libraries and translates guest x64 instructions with FEX. CADMetalGL implements the OpenGL bridge to Apple Metal.

## What is included

- The WMI adapter projection fix for the repeated network-adapter queries observed during application startup.
- Separate WGL patches for share-group lifetime and thread-detach cleanup.
- The CADMetalGL source delta, a controlled Parallel STL worker setting, and regression probe sources.
- Pinned runtime versions and measured results from the Apple M4 validation machine.

## Reproduce the source configuration

Use the signed [MetalSharp Wine v11.0 runtime](https://github.com/metalsharp/MetalSharp-Wine/releases/tag/v11.0) on Apple Silicon and a separately licensed local SOLIDWORKS 2025 SP05 installation. Verify the runtime archive against [runtime.lock.json](runtime.lock.json). Use a dedicated test prefix and copies of CAD documents.

1. Check out [WineMetalGL at b71b1cb](https://github.com/metalsharp/WineMetalGL/tree/b71b1cb1540e6af5850d6b0a18897342459b296c). Apply `patches/cadmetalgl-source.patch`, then the share-group and thread-detach patches. Build the ARM64 Unix bridge and ARM64X PE companion against the matching Wine headers.
2. Use the [Wine 11.22 source revision](https://github.com/metalsharp/MetalSharp-Wine/tree/4baf68bd767aff04f3671cb8a80adca41c9a3eaf) from the runtime lock. Apply the WMI projection patch to `wbemprox`. The Parallel STL patch is an optional control for the staged quality experiment.
3. Use the tests in [tests/](tests/) to check WGL context deletion and thread cleanup under both ARM64 and x64 guest execution. The quality-sequence fixture is compiled into a CAD automation harness and uses the harness's COM helpers. The [validation data](validation.json) specifies the measured assembly and display conditions.

## Current validation

The staged maximum-quality runs used all 733 MyCNC occurrences at 3606 × 2158 on Apple M4 with 16 GB of unified memory. The frozen control reached a 4.8 GiB physical footprint peak. The four staged WGL comparison runs peaked between 4.7 and 4.9 GiB and completed document close and reopen. The staged process changes the quality of each part individually before the final assembly rebuild.

Standard parallel Image Quality reached tessellation 106 in 210.6 seconds, with a 10.7 GiB peak during application. Cold zoom and orbit can keep accepting input while taking longer than the original automation batch limit. Parts can appear temporarily incomplete during tessellation. App shutdown can return Windows code 3 or leave a thread waiting after the window closes. Background redraw and endurance qualification remain open.

## Licenses

Wine changes follow [Wine's LGPL 2.1 license](licenses/Wine-LGPL-2.1.txt). The WineMetalGL source delta and WGL bridge patches follow [WineMetalGL's LGPL 3.0 license](licenses/WineMetalGL-LGPL-3.0.txt). Upstream license notices and source history apply at the linked revisions. The signed runtime and the licensed CAD installation are obtained separately.
