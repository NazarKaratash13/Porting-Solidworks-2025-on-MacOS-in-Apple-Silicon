#!/usr/bin/env python3
"""Build the pinned win32u.so with the SOLIDWORKS patches.

The result is a symlink tree of the signed MetalSharp-Wine.app with the
loaders and bundle metadata copied and only win32u.so rebuilt
(build.wine_tree), entered through Contents/MacOS/wine like the signed build.

- win32u-solidworks-compat.patch and win32u-solidworks-releasedc.patch do
  nothing unless the process runs with CADNATIVEUI_SW_COMPAT=1.  The second
  keeps a check box's paint DC usable when SOLIDWORKS releases it through the
  parent dialog (invisible PropertyManager check boxes, task 03).
- win32u-solidworks-nested-menu.patch (also CADNATIVEUI_SW_COMPAT=1): TrackPopupMenu
  fails while a menu of the same thread is tracking, as on Windows (stacks of
  CommandManager context menus left on screen, the "ghost strip").
- win32u-solidworks-region-redraw.patch (also CADNATIVEUI_SW_COMPAT=1): what a
  SetWindowRgn without redraw reveals is repainted by the next call with redraw
  (PropertyManager blank after the main window came back from minimized).
- win32u-solidworks-frame-edges.patch (CADNATIVEUI_FRAME_EDGES=1): the main window,
  which has a sizing border but no title bar of macOS, is resized by a band inside
  each of its edges and corners (before: one pixel).
- win32u-solidworks-reorder-event.patch (also CADNATIVEUI_SW_COMPAT=1): an event when
  windows only change their order or WM_SETREDRAW shows one again, so CADMetalGL
  (cadmetalgl-reorder-holes.patch) uncovers a panel raised over a model at rest.
  CADNATIVEUI_REORDER_EVENT=0 turns it off.
- win32u-solidworks-topmost-child.patch (off; also CADNATIVEUI_TOPMOST_CHILD=1): a child window keeps
  its place when SetWindowPos gets HWND_TOPMOST or HWND_NOTOPMOST and no flags, as on Windows;
  the compat patch did so for PropertyManager headers only. Not tried in SOLIDWORKS yet.
- win32u-glyph-matrix-sign.patch always applies: GetGlyphOutline turned a
  negative MAT2 entry into +65535 on 64-bit hosts, so rotated glyphs came back
  65535 times too large (SOLIDWORKS drawing dimension values disappeared).
- win32u-window-tree-cache.patch keeps GetWindow's window tree replies with
  CADNATIVEUI_WINDOW_TREE_CACHE=1 while the window tree count of the rebuilt
  wineserver (build_wineserver.py) stands; with another server it keeps none.
  The shared memory layout comes from the include/ part of the server's patch.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import tarfile
import tempfile

from build import wine_tree

REV = "4baf68bd767aff04f3671cb8a80adca41c9a3eaf"
MODULES = Path("lib/wine/aarch64-unix")
SIGNED = "signed/MetalSharp-Wine.app/Contents"
STOCK_WIN32U = "d28c7ff5223547bdfd4efc9852a01a168932975289b15b3b83bba701b3b58f40"
# The configured wmi-build tree was set up without Vulkan; the signed MetalSharp
# win32u.so loads this library, so the rebuild must keep the same backend.
DEFINES = ['-DSONAME_LIBVULKAN="libvulkan.1.dylib"']
PATCHES = tuple(Path(__file__).with_name(name) for name in
                ("win32u-solidworks-compat.patch", "win32u-solidworks-releasedc.patch", "win32u-glyph-matrix-sign.patch",
                 "win32u-window-tree-cache.patch", "win32u-solidworks-nested-menu.patch",
                 "win32u-solidworks-region-redraw.patch", "win32u-solidworks-frame-edges.patch",
                 "win32u-solidworks-reorder-event.patch",
                 "win32u-solidworks-topmost-child.patch"))
PROTOCOL_PATCH = Path(__file__).with_name("wineserver-window-tree-serial.patch")
# The signed runtime's deployment target; without it the rebuild would ask for the build Mac's macOS.
MIN_MACOS = "-mmacosx-version-min=15.0"
VERSION = "cadnativeui-swcompat-v0.18"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(archive, target):
    base = f"MetalSharp-Wine-{REV}/"
    wanted = ("dlls/win32u/", "include/")
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            name = member.name.removeprefix(base)
            if not member.isfile() or not member.name.startswith(base) or not name.startswith(wanted):
                continue
            relative = Path(name)
            if ".." in relative.parts or member.size > 8_000_000:
                raise RuntimeError(f"Unexpected Wine source entry: {relative}")
            output = target / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as original, output.open("xb") as copy:
                shutil.copyfileobj(original, copy)


def unix_rows(configured):
    rows = json.loads((configured / "compile_commands.json").read_text())
    picked = {}
    for row in rows:
        argv = row.get("arguments") or shlex.split(row["command"])
        if "/dlls/win32u/" not in row["file"] or "-DWINE_UNIX_LIB" not in argv:
            continue
        output = argv[argv.index("-o") + 1]
        picked[output] = (row, argv)
    return picked


def link_objects(configured):
    rules = (configured / "Makefile").read_text()
    start = rules.index("\ndlls/win32u/win32u.so:") + 1
    recipe = rules[start:rules.index("\n\t", start)]
    names = [word for word in recipe.replace("\\\n", " ").split()[1:] if word.endswith(".o")]
    if len(names) != 46 or len(set(names)) != len(names):
        raise RuntimeError(f"The pinned win32u object list changed ({len(names)})")
    return names


def compile_win32u(source, configured, stock, output, log):
    rows = unix_rows(configured)
    names = link_objects(configured)
    missing = [name for name in names if name not in rows]
    if missing:
        raise RuntimeError(f"No compile command for {missing}")
    objects = output.parent / "objects"
    # Generated IDL headers the partial configured tree lacks, as in build.py.
    headers = configured.parents[2] / "runtime/metalsharp-wine-11.0-arm64/include/wine/windows"

    def build(name):
        row, argv = rows[name]
        old_root = row["file"].removesuffix("/" + name.removesuffix(".o") + Path(row["file"]).suffix)
        args, skip = [], False
        for arg in argv[1:]:
            if skip:
                skip = False
            elif arg == "-o":
                skip = True
            else:
                args.append(arg.replace(old_root, str(source)))
        target = objects / name
        target.parent.mkdir(parents=True, exist_ok=True)
        result = sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, *args, *DEFINES, "-I" + str(headers), "-o", str(target)],
                        cwd=configured, capture_output=True, text=True)
        log.write(f"== {name}\n{result.stdout}{result.stderr}")
        if result.returncode:
            raise RuntimeError(f"{name} failed:\n{result.stderr[-4000:]}")
        return target

    with ThreadPoolExecutor(max_workers=6) as pool:
        built = list(pool.map(build, names))
    sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, "-dynamiclib", "-install_name", "@rpath/win32u.so",
            "-Wl,-rpath,@loader_path/", "-o", output, *built, stock / MODULES / "ntdll.so",
            "-framework", "CoreText", "-framework", "AppKit", "-framework", "CoreFoundation", "-lm"],
           check=True)
    exported = lambda path: sorted(sp.check_output(["/usr/bin/nm", "-gU", "-j", path], text=True).split())
    if exported(output) != exported(stock / MODULES / "win32u.so"):
        raise RuntimeError("The rebuilt win32u.so exports differ from the signed one")
    # Every readable message of the signed build must survive the rebuild; a
    # missing one means a different configuration or source revision.
    def messages(path):
        text = sp.check_output(["/usr/bin/strings", "-a", "-n", "12", path], text=True, errors="replace")
        return {line for line in text.splitlines() if " " in line and line.isprintable()}
    lost = sorted(messages(stock / MODULES / "win32u.so") - messages(output))
    if lost:
        raise RuntimeError(f"The rebuild lacks {len(lost)} messages of the signed win32u.so: {lost[:8]}")
    sp.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", output], check=True)
    sp.run(["/usr/bin/codesign", "--verify", "--strict", output], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path, help="experiments/native-arm64-fex holding .local")
    parser.add_argument("--plain", action="store_true", help="rebuild without the patch (rebuild control)")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    if digest(stock / MODULES / "win32u.so") != STOCK_WIN32U:
        raise RuntimeError("Expected the pinned signed MetalSharp Wine")
    name = VERSION + ("-plain" if args.plain else "")
    version = local / "versions" / name
    # A version keeps its tests/ across rebuilds of the runtime.
    if (version / "MetalSharp-Wine.app").exists():
        raise FileExistsError(version / "MetalSharp-Wine.app")
    tools = local / "tools/wmi-build"
    configured = tools / "arm64x-relative"
    with tempfile.TemporaryDirectory(prefix=".build-" + name + "-", dir=local / "versions") as temp:
        staging = Path(temp)
        source = staging / "source"
        extract(tools / "wine-source.tar.gz", source)
        if not args.plain:
            sp.run(["git", "init", "--quiet"], cwd=source, check=True)
            for patch in PATCHES:
                sp.run(["git", "apply", "--check", patch], cwd=source, check=True)
                sp.run(["git", "apply", "--verbose", patch], cwd=source, check=True)
            sp.run(["git", "apply", "--verbose", "--include=include/*", PROTOCOL_PATCH], cwd=source, check=True)
        candidate = staging / "win32u.so"
        with (staging / "build.log").open("w") as log:
            compile_win32u(source, configured, stock, candidate, log)
        result = staging / "result"
        result.mkdir()
        wine_tree(stock, result / "MetalSharp-Wine.app/Contents", "win32u.so", candidate)
        shutil.copy2(staging / "build.log", result / "build.log")
        if not args.plain:
            for patch in PATCHES:
                shutil.copy2(patch, result / patch.name)
        (result / "runtime-manifest.json").write_text(json.dumps({
            "wine_revision": REV,
            "patches": {} if args.plain else {patch.name: digest(patch) for patch in (*PATCHES, PROTOCOL_PATCH)},
            "stock_win32u_sha256": STOCK_WIN32U,
            "win32u_sha256": digest(result / "MetalSharp-Wine.app/Contents" / MODULES / "win32u.so"),
            "layout": "symlink tree of signed MetalSharp-Wine.app, loaders copied, win32u.so rebuilt",
            "entry": "MetalSharp-Wine.app/Contents/MacOS/wine",
            "opt_in": ["CADNATIVEUI_SW_COMPAT=1", "CADNATIVEUI_WINDOW_TREE_CACHE=1", "CADNATIVEUI_FRAME_EDGES=1"],
        }, indent=2) + "\n")
        version.mkdir(exist_ok=True)
        for item in result.iterdir():
            item.rename(version / item.name)
    print(version)


if __name__ == "__main__":
    main()
