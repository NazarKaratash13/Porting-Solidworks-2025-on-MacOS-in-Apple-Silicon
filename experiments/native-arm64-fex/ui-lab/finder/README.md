# Experimental Finder file routing for v0.4.0

This opt-in experiment reuses the known v0.4.0 runtime/overlay transaction
and historical V3 `tools/solidworks-v3-file-bridge.c`. It creates no menu,
new rendering surface, special file copies, global keyboard handlers, or
drive mappings. It has no application window or Dock icon.

- **Cold:** resolve Finder file URLs into existing DOS drive paths and
  give them to the normal v0.4.0 CAD command only after acquiring its
  original exclusive prefix/profile lock. The launcher retains ownership
  of WPF, sidecar, shutdown, registry restoration and server drain logic.
- **Warm:** the same locked launcher owns a private Unix socket. A request
  is checked against the live session's approved drive/root again and sent
  only to the same prefix's ROT-only file bridge. It never respawns CAD.
  A concurrent cold request waits for the lock owner's listener, then
  fails if it cannot verify a session. A lost reply never triggers a
  duplicate cold attempt.
- The socket lives in an existing user-only 0700 directory and is keyed
  by prefix, drive, and mapped root. Stale endpoint cleanup is only by a
  lock holder; a normal file is never replaced. A trusted local user who
  races modifications to their own prefix/drive map is not in this threat
  boundary. Active CAD may finish an operation after a bridge timeout.

## Separate local test installation only

1. Use a disposable source checkout at `08d3e651461a8cd5748edde0238beafa7a4b4b52`.
   `git apply --check fex-launch-finder.patch` then apply that patch,
   which adds `finder_route.py` and modifies the experimental launcher.
   Use native Python 3.11+ as required by the original launcher.
2. In an existing experimental FEX prefix, place a local x64 guest build
   of the public V3 file bridge at `drive_c/sw-v3/file-bridge.exe`. Use the
   already-authorized CAD project drive, not C or Z; assembly dependencies
   are not copied. Set this in the existing local launch JSON:
   ```json
   {
     "finder": {
       "root": "/absolute/approved/project/folder",
       "drive": "M",
       "state_dir": "/absolute/short/private/state"
     }
   }
   ```
   Keep other configuration keys unchanged. Use a short private directory
   with mode 0700. The setting does not create or remap a DOS drive.
3. For an eventual live test, make a **separate** accessory bundle from
   `Info.plist.template`; fill in its three local paths, and compile
   `swiftc -target arm64-apple-macos14.0 FinderOpen.swift -o FinderOpen`.
   Package locally as `Contents/Info.plist` and `Contents/MacOS/FinderOpen`.
   No association setter is used. Select this alternate app from Finder's
   Open With menu for fixture files. Do not copy its bundle identifier or
   app over the stable app. The accessory logs errors without bringing up
   a second interface; guests display their existing UIs and warnings.
4. Confirm cold document opens, multiple batch launches open in the same
   CAD PID, and warm document opens while lock and profile remain intact.
   Also test non-ASCII names, same-suffix symlink escapes, cold race,
   shutdown during warm request, and invalid path behavior. Cold success
   means CAD received initial CLI arguments; its actual document
   acceptance still requires live observation.

For a separate Save experiment, use the existing file bridge's supported
`command 2` (`ISldWorks::RunCommand`) in the verified active CAD session.
This requests normal Save (including existing prompts and unsaved-doc
behavior), not Save As or a silent writer. Keep this out of Finder's
open-only socket protocol and verify Save/cancel and dirty docs before
enabling any UI shortcut.

## Offline checks

- `PYTHONDONTWRITEBYTECODE=1 python3 tests/test_finder.py` (9 tests, including
  synthetic single cold launcher + warm bridge, duplicate active listener,
  path confinement, and stale socket recovery).
- `swiftc -typecheck FinderOpen.swift`; no AppKit application launched.
- `plutil -lint Info.plist.template`.
- Patch apply and Python syntax checked against copied pinned source.
  No real Finder association, CAD runtime, or document was opened.
