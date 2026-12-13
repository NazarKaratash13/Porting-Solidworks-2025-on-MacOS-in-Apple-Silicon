Excel for Mac now drives SOLIDWORKS configurations through design tables, every open document is a window of macOS, and Toolbox works. Files and previews turn in 3D in Finder and in the launcher, and saving goes through Finder panels again in every language. The launcher has new pages for recent files, Excel and installed versions. It can also move the whole port to another folder or disk.

![The launcher with a recent assembly in 3D](assets/v070-launcher-en.png)

## Fixed

- **Finder panels for saving are back.** Since v0.6 the panels depended on the English menu titles. In every other interface language, and when you saved a new document from the toolbar, with ⌘S or while closing it, the Windows dialog appeared. SOLIDWORKS now announces each file prompt itself, so Open, Save and Save As use Finder panels in all its languages. If another open document refers to the file, SOLIDWORKS asks first whether you want a new name or a copy, and the panel follows your answer.
- **Toolbox.** The Design Library showed no standard parts, because the installation lacked their models and the Toolbox add-in never started. Choose your SOLIDWORKS installation files under *Programs › Toolbox*, and the launcher adds the 1844 models and turns the add-in on. The first start afterwards needs about a minute to build the list.
- **SOLIDWORKS quits.** An assembly goes on opening for seconds after it shows. If you quit then, SOLIDWORKS forgot that it was quitting and stayed behind without a window, holding every file you opened later. Now it is reminded and ends a few seconds later. A new start also waits for the last session to end instead of failing.
- **The panel on the right can be resized,** like the other panels.
- **Sharp reflections.** SOLIDWORKS draws the floor reflection into a small picture and stretches it, which showed as blocks on a Retina display. It now gets 4096×2048 pixels.
- **Tile and Cascade.** The Task Pane was tiled like a document, and the 3D view came out stretched. Both are right now.
- **Minimizing.** The window lost 4 points of its width and height every time it came back from the Dock. *Window › Minimize* did nothing.
- **SOLIDWORKS starts about a minute sooner.** The launcher spent 69 seconds on registry checks before SOLIDWORKS started, and now spends 4. After you quit, the session ends in about 11 seconds instead of 47.
- **Other Apple chips.** The launcher used to refuse a graphics adapter other than the plain M4, and a new prefix that had no adapter yet. It now accepts the name of every M-series chip. We only have an M4 to test on.
- **The name is SOLIDWORKS 2025.** The menu bar, the Dock and Activity Monitor no longer say "MetalSharp Wine".

## New

- **Documents as windows.** SOLIDWORKS keeps all documents in one window. Windows still shows each of them on the taskbar, and macOS now does too: the Dock menu, *Show All Windows* and Mission Control list every open document with its last picture, and ⌘` and ⇧⌘` go through them. The one you choose opens in the main window. It is one SOLIDWORKS, so a change in a part shows in the assembly at once. *Window › New Window* gives a second window of the same document.
- **Units of new documents.** Choose millimetres (MMGS), SI (MKS), centimetres (CGS) or inches (IPS) in the launcher's settings. Templates and the documents you already have keep their units.
- **Smooth edges in the 3D view,** a switch in the launcher's settings, off by default. It turns on 4× anti-aliasing. Earlier notes said the presets smooth the edges; they don't.
- **Design tables in Excel for Mac.** *Insert › Tables › Design Table* makes a workbook next to the part or assembly. Each row is a configuration. Columns set dimensions, suppressed features and components, component configurations, materials, colors, custom properties and descriptions. Save the workbook and the model follows; one Undo takes it back.
  - **The other direction** works too, if *Update the table when the model changes* is on: a change in SOLIDWORKS goes into the workbook, also while Excel has it open. Formulas are never overwritten. macOS asks once whether SOLIDWORKS may control Excel.
  - A second sheet lists the parameters of the model. Mark one, save, and it becomes a column.
  - A table that a Windows SOLIDWORKS stored inside the model becomes the workbook, with its formatting and formulas.
- **3D in Finder.** Quick Look shows parts and assemblies as models you can turn, zoom and look at from the front, top or right. Thumbnails are drawn from the same geometry. Both read the display data SOLIDWORKS saves in the file, so SOLIDWORKS doesn't have to run. Drawings, and files without that data, show the stored picture as before.
- **Recent files in the launcher.** The launcher opens with your recent documents, from Finder and from SOLIDWORKS's own list, in 3D. One click opens them. You can also drop files on the window.
- **Menu icons.** Commands in the macOS menu bar have the icons of the SOLIDWORKS menus, in every interface language.
- **Installed versions (beta).** The launcher can set up another SOLIDWORKS, 2019 to 2027, in a prefix of its own and switch between versions. It opens the official download page; you sign in, download the installer with your own license and choose it in the launcher. **We haven't tried this with a real SOLIDWORKS installer yet,** so expect that some versions won't install or start.
- **Moving the port.** *Programs* moves a version, the Wine runtime, the documents folder or everything at once. On the same disk it renames the folder. On another disk it copies, compares every file by SHA-256 and only then deletes the old copy. An interrupted move is finished or undone at the next start. The disk has to be APFS or Mac OS Extended.
- **Problem reports.** *Launcher › Report an issue* makes a ZIP file with your description, a screenshot you choose and the last session log. File names, folders, user names, e-mail and IP addresses and serial numbers are replaced in the log, and you can read it before. The launcher sends nothing itself: you attach the file to a GitHub issue or share it another way.

## Install

Download `SOLIDWORKS-2025-AppleSilicon-v0.7.0.dmg` and drag the app to Applications, or use **Launcher › Check for updates**. Close SOLIDWORKS before installing. Requirements are unchanged: Apple Silicon, macOS 14 or later, native arm64 Python 3.11+, the pinned MetalSharp Wine v11.0 runtime and a dedicated native FEX prefix with your licensed SOLIDWORKS 2025 SP5 installation. Design tables need Microsoft Excel for Mac. Follow the [setup guide](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.7.0/README.md#get-started) or [инструкцию на русском](https://github.com/NazarKaratash13/Porting-Solidworks-2025-on-MacOS-in-Apple-Silicon/blob/v0.7.0/README.ru.md#как-начать). The app is ad-hoc signed. If Gatekeeper blocks the first launch, follow [Apple’s Open Anyway instructions](https://support.apple.com/en-us/102445).

Your settings stay as they are. Going back to v0.6.4 also works: it reads the same configuration and uses the main installation. Toolbox stays on there.

## Validation

Apple M4, 16 GB, macOS 27.2, SOLIDWORKS 2025 SP5 Student Edition, in a copy of the prefix.

| | v0.6.4 | v0.7.0 |
|---|---|---|
| Launch click to the start of SOLIDWORKS | 68.8 s | 3.6 s |
| End of SOLIDWORKS to the end of the session | 47 s | 11 s |

- **3D previews** were drawn for 1555 of 1908 parts and assemblies. The other 353 show the stored picture.
- **Installing another version** was tested with a stand-in installer only, both in a new prefix and in a copy of the 2025 prefix.
- **Menu icons** were checked on screen in the English interface only.
- **Moving** was tested on APFS and exFAT disk images, with interruptions, full disks and changed files. exFAT is refused.
- **Documents as windows** were checked with two and three documents: choosing in the Dock, in *Show All Windows* and with the keyboard, with the window minimized or hidden, and with a dialog open. Several desktops and full screen were not.
- **Toolbox** was checked with the SP5 installation files of SOLIDWORKS 2025: the standards are listed in English and Russian, and a bolt went into an assembly.
- **Speed** is that of v0.6.4. Turning the engine assembly with *Maximum* on a Retina display took 19.4–20.5 ms a picture in three runs, against 19.4–19.5 ms in two runs of v0.6.4.
- **Quitting** was checked in 16 ways, with one or two documents, a design table changed in Excel, a quit cancelled once, the window hidden by a macro and a quit 1 to 10 seconds after opening. SOLIDWORKS ended in 4 to 11 seconds every time.
- `win32u.so`, `wineserver`, `mshtml.dll` and the core of the graphics driver are those of v0.6.4.

## Known issues

- Other SOLIDWORKS versions are a beta without a successful test.
- When you change to another document, its 3D view is magenta for about 0.15 seconds.
- 4× anti-aliasing slows large assemblies down: one picture of an engine assembly took 35 ms with it and 20 ms without.
- SOLIDWORKS may suggest turning off add-ins that slow its start. Toolbox is one of them.
- A design table can't set tolerances, display states, weldment profile sizes and a few other parameters yet. The launcher and SOLIDWORKS name the cells that were not applied.
- Excel-based bills of materials still need Excel for Windows. Export to CSV works.
- The known issues of [v0.6.4](RELEASE-v0.6.4.md#known-issues) are unchanged.

## Source

Three Wine modules were rebuilt. In `winemac.so`, [`winemac-native-menu.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/winemac-native-menu.patch) has the menu icons, the program name and the Finder panels, and [`winemac-documents.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/winemac-documents.patch) the windows of the documents. In `user32.dll`, [`user32-mdi-children.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/user32-mdi-children.patch) tiles and cascades documents only. In `ntdll.so`, [`ntdll-no-stack.patch`](../experiments/native-arm64-fex/ui-lab/CADNativeUI/ntdll-no-stack.patch) ends a process that faulted without a stack; before, it ran on at 100% CPU for good.

The Wine side of CADMetalGL has four new [patches](../experiments/native-arm64-fex/patches): `cadmetalgl-moving-holes`, `cadmetalgl-four-samples`, `cadmetalgl-sharp-reflections` and `cadmetalgl-window-size`.

The guest bridge listens to SOLIDWORKS's events (`cadnativeui_bridge.c`), and a second one, [`com-bridge`](../experiments/native-arm64-fex/com-bridge), carries the API calls of [`design_tables.py`](../experiments/native-arm64-fex/design_tables.py). [`programs.py`](../experiments/native-arm64-fex/programs.py) installs, moves and adds Toolbox. The 3D decoder is in [`tools/solidworks-quicklook`](../tools/solidworks-quicklook).
