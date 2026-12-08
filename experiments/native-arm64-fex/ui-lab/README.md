# Experimental ARM64/FEX UI compatibility (not the stable release)

The patches are separate to keep measurements attributable:
- CADMetalGL fallback-view geometry: same backing scale and atomic frame/mask/visibility update; no geometry or GL-core changes. Preserves existing clipping and 250 ms new-hole policy.
- Wine Win32u Task Pane layout: former opt-in narrow Auto Hider clamp and NOCOPYBITS, using Wine's ratio DPI API. Off by default. Separate WIN32U_SW_TASKPANE_FULL_REDRAW flag preserves full-children redraw as an independent experiment.
- WineMac borderless resizable: only a narrow matching SOLIDWORKS root frame. Off by default.
- Source-only WineMac native Open: same CAD process and existing COM bridge, confined to an approved mapped directory. No Finder or save interception.
- Instrumentation-only WineMac/Win32u timing: logs only with the explicit WINEMAC_SW_RESIZE_TRACE environment flag plus macdrv/win tracing. It does not measure WPF or Metal completion directly.

- [CADNativeInput](CADNativeInput/README_RU.md) compares AppKit and GCMouse arrivals in its own native window. A Win32 positive control verifies raw mouse registration tracing.
- [CADNativeUI 0.1](CADNativeUI/README_RU.md) applies client surface transactions in WineMac and adds lifecycle diagnostics for the private CAD test session.

Wine patches target 4baf68bd767aff04f3671cb8a80adca41c9a3eaf.
CADMetalGL patches target the source from ARM64/FEX v0.4.0. Do not mix
with the historic CrossOver patch series or touch the stable signed runtime.
Check syntax and run the offline fixtures first. Next use a dedicated
license-bearing lab session with the same resolution, view, model quality and
renderer, compare live window/Win32/pane measurements, and check MyCNC FPS
against clean v0.4.0. Nothing here is approved for the production launcher.
