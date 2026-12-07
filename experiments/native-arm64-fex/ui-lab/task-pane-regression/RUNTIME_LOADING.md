# Test runtime requirements
MetalSharp Wine commit 4baf68bd767aff04f3671cb8a80adca41c9a3eaf puts its
packaged Wine directory before WINEDLLPATH in build_dll_path() in
dlls/ntdll/unix/loader.c. load_unixlib_by_name() tries these paths in that
order. WINEDLLPATH can locate the extra CADMetalGL library, but is not
proof that a replacement win32u.so would be selected. A successful launch
by itself cannot test this patch.

Build win32u.so from matching source with taskpane-layout-arm64,
taskpane-visibility-damage-arm64, then taskpane-motion-damage-arm64. Use
an independently built and correctly signed test runtime; no changes to
the signed release runtime or its signing requirements. Verify compatible
architectures and linked dependencies, then verify the exact loaded
win32u.so and its hash on the isolated Control fixture before MyCNC.
A compiled window.c object is only a build check, not a loaded module.

### HTML backend signal
The same run loaded Wine builtin ieframe.dll and mshtml.dll. The CAD log explicitly says it could not find Wine Gecko and HTML rendering is disabled, then reports CLASS_E_CLASSNOTAVAILABLE from create_document_object. The signed bundle contains version-matched Wine Gecko 2.47.4 for x86 and x86_64; the lab prefix does not have a GeckoPath registration. The captured content uses a same-PID DocObject, so testing discovery of the bundled engine on this exact managed prefix takes priority over changing clipping. Do not equate Engine activation on a synthetic document with visual success on MyCNC. Temporary change and exact rollback only, no vendor binary changes or Gecko download.
