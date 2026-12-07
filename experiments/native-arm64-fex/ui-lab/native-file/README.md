# ARM64 Wine: native File menu experiment

Apply `fex-winemac-native-file-menu.patch` to an isolated, ABI-matched
MetalSharp Wine source tree at `4baf68bd767aff04f3671cb8a80adca41c9a3eaf`.
This replaces the previous Cmd+O-only patch; do not apply both. The
headers here are review copies and are already included in the patch.
Do not modify the stable signed v0.4.0 runner or default associations.

The new menu belongs to the existing Cocoa CAD app, not an accessory
launcher or a second window. File → Open on Mac (⌘O) uses the V3 ROT-only
bridge with paths on one explicitly approved existing drive. Add
`SWV3_NATIVE_SAVE=1` to this CAD session to expose File → Save (⌘S).
Save runs only the fixed guest bridge arguments
`C:\sw-v3\file-bridge.exe command 2`. SOLIDWORKS 2025 defines [2 as
normal Save and 620 as Save As](https://help.solidworks.com/2025/english/api/swcommands/SolidWorks.Interop.swcommands~SolidWorks.Interop.swcommands.swCommands_e.html).
The bridge attaches via GetActiveObject, then passes that command to
ISldWorks::RunCommand in the existing SOLIDWORKS instance. The native
menu sends no output path or silent-save flag and does not send Save As
as a fallback. SOLIDWORKS alone decides whether to write, ask about
modified components, or ask for a filename for an untitled document.
The bridge exit status is command acceptance, **not** a disk-write or
prompt/cancel confirmation.

Both native File menu actions share a single busy gate. ⌘S additionally
checks foreground/key-window status, skips if an AppKit sheet/modal is
up, and ignores repeated key-down events. This does not claim to detect
all Win32 modal windows or serialize against unrelated Finder requests.
If the guest refuses the request, an error is logged and the original
Windows File menu remains available. No keyboard monitor, handler for
⌘⇧S, Win32 interception, Save As, export, Pack and Go, or graphics
changes are included.

## Session requirements

1. Build/place the historical public `tools/solidworks-v3-file-bridge.c`
   x64 PE inside the test prefix at `drive_c/sw-v3/file-bridge.exe`.
   Use the same signed ARM64 FEX test runner and v0.4.0 transaction.
2. Keep the same session variables as the Cmd+O-only candidate:
   `SWV3_NATIVE_OPEN_PID` (exact Wine CAD host PID),
   `SWV3_NATIVE_OPEN_RUNTIME` (test runner .app),
   `SWV3_NATIVE_OPEN_ROOT` (approved absolute project path),
   `SWV3_NATIVE_OPEN_DRIVE` (existing matching letter, not C or Z),
   `SWV3_NATIVE_OPEN_BRIDGE` (the exact local PE file),
   and the existing verified `WINEPREFIX` / `WINESERVER`. If needed
   use the existing launcher's same-PID shell trampoline immediately
   before executing Wine. These are _per-session_, not machine settings.
3. For Save tests set `SWV3_NATIVE_SAVE=1` on that CAD process only,
   after the launch environment is sanitized. Removing it restores
   Open-only behavior. No helper is run without an explicit user action.

## Verification

- Exact-source isolated `git apply --check`: passed.
- `tests/run.sh`: ARM64 AppKit/MRC syntax check; 17 path/fixture assertions
  plus 7 protocol assertions passed. No CAD or GUI launched.
- Pending real-run gate: on disposable part and assembly copies confirm
  one CAD PID, normal screen/key focus, menu click and Cmd+S each save
  once, unsaved/dirty dependent parts show the usual prompt, Cancel leaves
  files unchanged, and Cmd+Shift+S plus the Windows File/Export commands
  are unchanged. Compare against original guest menu with the feature
  flag off. Do not test by saving over MyCNC or a user's original files.

No production file, alias, session, or association was modified.
