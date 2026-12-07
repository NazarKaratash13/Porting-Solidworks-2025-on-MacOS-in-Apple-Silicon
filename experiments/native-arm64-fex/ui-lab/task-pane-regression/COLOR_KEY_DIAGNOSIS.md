# Task Pane exact magenta: what pinned Wine does

Static inspection of MetalSharp Wine `4baf68bd767aff04f3671cb8a80adca41c9a3eaf`.
No runtime launch, user session access, or changes to the main/frozen builds.

The screenshot proves a contiguous painted color, not a transparency API
call. The controlling evidence is `GetLayeredWindowAttributes` succeeding
with `LWA_COLORKEY` (0x1) and the observed RGB key on the HWND that supplies
those pixels. The Windows API supports this on child windows. A false return
does NOT disprove `UpdateLayeredWindow(ULW_COLORKEY)` or a drawing-time
operation such as GDI TransparentBlt, so observe those if needed.
[SetLayeredWindowAttributes](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setlayeredwindowattributes) ·
[GetLayeredWindowAttributes](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getlayeredwindowattributes)

## The concrete branches

- `win32u/window.c:2724` sends the attributes to wineserver, then calls
  macdrv and updates window state. `server/window.c:3311` stores the
  attributes when `WS_EX_LAYERED` is set. `winemac.drv/window.c:1426`
  uses uniform opacity for a Cocoa window (the key is logged, not
  propagated at this callback; another path propagates it to GDI below).
- For a real color-keyed GDI window surface,
  `win32u/window.c:2311–2320` installs the key and
  `win32u/dce.c:340–554` calculates exact shape bits. Cocoa-backed
  `winemac.drv/surface.c:198–229` applies those bits (or alpha) when
  publishing the IOSurface. The generic machinery exists; it is not
  correct to say Wine cannot process color keys anywhere.
- Same-process non-remote children normally share their parent surface
  (`win32u/window.c:2223–2247, 2281`, special per-pixel paths differ);
  `winemac.drv/window.c:623–648, 1755–1760` creates a Cocoa window only
  for the desktop-parent case and otherwise prefers the default surface
  unless a child is remote. A child's Win32 key can therefore be registered
  without an independently composited GDI window surface to apply it.
- Concrete independent defect: if the parent is in another process
  (`winemac.drv/window.c:580`), GDI can publish into a remote layer. The
  remote flush branch (`winemac.drv/surface.c:155–197`) copies raw RGB into
  a `kCGImageAlphaNoneSkipFirst` image and returns before shape/alpha
  compositing. Even a confirmed valid GDI shape mask would be lost at
  this point. It is not yet known that SOLIDWORKS Resources takes this
  route or uses a shape mask; an embedded child is a hypothesis.

## Minimal discriminating run, after authorization on test runner

1. Reproduce in a small standalone Win32 fixture first: blue parent,
   child paints a magenta field plus an opaque entry/button, with a second
   unkeyed magenta swatch outside the child as a negative control.
   Put the key on a top-level window, a same-process WS_CHILD, and then a
   foreign-process WS_CHILD (attach a child owned by a second fixture
   process); log API return/flags; compare exact interior colors and
   hit-testing on Windows or already-known-good runtime. Also shrink/hide
   the child and check the previous area fills from behind.
2. In disposable SOLIDWORKS, match collapsed / Resources opened /
   unpin and press viewport / collapsed again. Use the existing timed
   pane probe, plus `lwa-point-owner.c` at a point within the magenta
   area and a point in the gray bar (guest screen coordinates after DPI
   transform, not cropped screenshot coordinates). The extension lists
   all visible intersecting descendants, including any from a different
   PID, and records parent/owner PID and API result. `WindowFromPoint`
   logs the hit candidate, not an assertion about painter ownership.
   If necessary, correlate only those HWNDs with trace of
   NtUserSetLayeredWindowAttributes and NtUserUpdateLayeredWindow;
   absence of those calls shifts the inquiry to GDI repaint/bitmap
   transfer rather than forcing opacity.
3. If and only if a matching foreign child plus shape data is proven:
   experiment locally in remote `macdrv_surface_flush` only. If its
   native mask is present, use the existing GDI-provided 1-bit mask,
   output premultiplied BGRA, and preserve the current memcpy/opaque
   path when no mask exists. Honor buffer stride/extent and mask bit
   ordering; do not compare against hard-coded magenta. Test that other
   magenta still displays, no-alpha children remain unchanged, and the
   surface/panel operation does not hurt MyCNC. Do not mix this with
   the in-progress layout/Metal masks.
4. If the matching child is same-process and the fixture fails, changing
   the remote branch cannot help. Trace the actual shared GDI paint and
   test a scoped redirected-child/composition path; simply allowing
   `needs_surface` is insufficient because same-process children have
   no corresponding Winemac layer and DCE/server clip relationships and
   hit tests must be preserved. Don't preemptively patch core routing.
5. If Win32 hides the actual owner while pixels persist, prioritize the
   old bounds dirty/invalidate path or remote order/clip state; if Win32
   never hides it, prioritize pin/Auto Hider window transitions. Assess
   the Heads-Up gray-bar overlap independently by hit target and guest
   rects. Removing color alone does not fix a panel that won't collapse.

`lwa-point-owner.c` passed the project's x86_64 MinGW syntax check with
`-fsyntax-only -municode -Wall -Wextra -Werror`. No PE produced and no
actual app or fixture was launched.
