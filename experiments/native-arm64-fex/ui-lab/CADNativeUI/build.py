#!/usr/bin/env python3
"""Build a pinned WineMac into a symlink tree of the signed Wine.

Wine finds ntdll.so next to the executable it starts from and its modules next
to ntdll.so, so the tree holds real copies of Contents/MacOS/wine, the loader
modules and wine.app, and links everything else to MetalSharp-Wine.app.  It is
entered through Contents/MacOS/wine like the signed build: the earlier thin
runtime was entered through lib/wine/aarch64-unix/wine.app, and SOLIDWORKS
never got past its splash screen that way (WINDOWS_RU.md, 4.1).  An APFS clone
would work as well, but the laboratory storage budget charges clones in full.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import tarfile
import tempfile

REV = "4baf68bd767aff04f3671cb8a80adca41c9a3eaf"
DRIVER = Path("dlls/winemac.drv")
MODULES = Path("lib/wine/aarch64-unix")
WINE_LIB = Path("lib/wine")
SERVER = Path("MacOS/wineserver")
SIGNED = "signed/MetalSharp-Wine.app/Contents"
# As the signed runtime and the other rebuilt modules: without it the module asks for the macOS of the build machine.
MIN_MACOS = "-mmacosx-version-min=15.0"
STOCK_DRIVER = "f085e8238eeaa2d4d90c18621aaef013e890e06c7c585f2e65b2c4dcff681e87"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract_driver(archive, target):
    base = f"MetalSharp-Wine-{REV}/"
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            if not member.isfile() or not member.name.startswith(base + str(DRIVER) + "/"):
                continue
            relative = Path(member.name.removeprefix(base))
            if ".." in relative.parts or member.size > 2_000_000:
                raise RuntimeError(f"Unexpected WineMac source: {relative}")
            output = target / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as original, output.open("xb") as copy:
                shutil.copyfileobj(original, copy)


def compile_driver(source, tools, stock, output, provenance=False):
    configured = tools / "arm64x-relative"
    headers = tools.parents[1] / "runtime/metalsharp-wine-11.0-arm64/include/wine/windows"
    commands = json.loads((configured / "compile_commands.json").read_text())
    vendor = tools / f"MetalSharp-Wine-{REV}"
    rules = (configured / "Makefile").read_text()
    recipe = re.search(r"^dlls/winemac.drv/winemac.so:(.*?)(?=^\t)", rules, re.M | re.S)
    if not recipe:
        raise RuntimeError("The WineMac link prerequisites were not found")
    names = re.findall(r"dlls/winemac\.drv/(\w+)\.o", recipe[1])
    if len(names) != 25 or len(set(names)) != len(names):
        raise RuntimeError("The pinned WineMac object list changed")
    by_file = {Path(row["file"]).name: row for row in commands
               if str(DRIVER) + "/" in row["file"]}
    patch = Path(__file__).with_name("winemac-native-ui.patch")
    # git apply inside an enclosing checkout silently skips paths outside
    # the current subdirectory. The extraction must be its own patch root.
    sp.run(["git", "init", "--quiet"], cwd=source, check=True)
    sp.run(["git", "apply", "--check", patch], cwd=source, check=True)
    sp.run(["git", "apply", "--verbose", patch], cwd=source, check=True)
    # A process that has been active once no longer takes the foreground when it shows a window.
    foreground_patch = patch.with_name("winemac-foreground.patch")
    sp.run(["git", "apply", "--check", foreground_patch], cwd=source, check=True)
    sp.run(["git", "apply", "--verbose", foreground_patch], cwd=source, check=True)
    # Copy only the changed part of a window surface; runtime opt-in, on with the transactions.
    # The provenance build compares the whole DIB with the IOSurface and keeps full copies.
    if not provenance:
        flush_patch = patch.with_name("winemac-partial-flush.patch")
        sp.run(["git", "apply", "--check", flush_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", flush_patch], cwd=source, check=True)
        # The application's Win32 menu in the macOS menu bar, Finder panels; runtime opt-in.
        menu_patch = patch.with_name("winemac-native-menu.patch")
        sp.run(["git", "apply", "--check", menu_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", menu_patch], cwd=source, check=True)
        # Close every popup the macOS menu bar has asked the application to prepare.
        close_patch = patch.with_name("winemac-native-menu-close.patch")
        sp.run(["git", "apply", "--check", close_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", close_patch], cwd=source, check=True)
        # The documents as windows of macOS: the Dock menu, Show All Windows, Command-`.
        documents_patch = patch.with_name("winemac-documents.patch")
        sp.run(["git", "apply", "--check", documents_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", documents_patch], cwd=source, check=True)
        # Do not deliver a stale Cocoa menu action behind a modal guest owner.
        # On by default; CADNATIVEUI_MENU_GUARD=0 (config "menu_guard": false) turns it off.
        target_patch = patch.with_name("winemac-native-menu-target.patch")
        sp.run(["git", "apply", "--check", target_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", target_patch], cwd=source, check=True)
        # A surface flush no longer waits for ever for a window's data while win32u holds the user lock;
        # runtime opt-in (CADNATIVEUI_FLUSH_TRYLOCK=1, since 0.7.3).
        lock_patch = patch.with_name("winemac-flush-lock-order.patch")
        sp.run(["git", "apply", "--check", lock_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", lock_patch], cwd=source, check=True)
        # Command+click is Ctrl+click where Command is Ctrl, not a switch of the cursor confinement.
        click_patch = patch.with_name("winemac-command-click.patch")
        sp.run(["git", "apply", "--check", click_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", click_patch], cwd=source, check=True)
    if provenance:
        trace_patch = patch.with_name("surface-provenance.patch")
        sp.run(["git", "apply", "--check", trace_patch], cwd=source, check=True)
        sp.run(["git", "apply", "--verbose", trace_patch], cwd=source, check=True)

    def build_object(name):
        candidates = [ext for ext in (".m", ".c") if (source / DRIVER / (name + ext)).is_file()]
        if len(candidates) != 1:
            raise RuntimeError(f"Unknown WineMac translation unit: {name}")
        basename = name + candidates[0]
        row = by_file[basename]
        old_root = row["file"].removesuffix(f"/{DRIVER}/{basename}")
        raw = (row.get("arguments") or shlex.split(row["command"]))[1:]
        argv = []
        args = iter(raw)
        for arg in args:
            if arg == "-o":
                next(args)
            elif arg == row["file"]:
                argv.append(str(source / DRIVER / basename))
            else:
                argv.append(arg.replace(old_root, str(vendor)))
        obj = output.parent / (name + ".o")
        sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, "-I" + str(source / DRIVER),
                *argv, "-I" + str(headers), "-o", str(obj)], cwd=configured, check=True)
        return obj

    with ThreadPoolExecutor(max_workers=2) as pool:
        objects = list(pool.map(build_object, names))
    frameworks = ("Accelerate", "AppKit", "Carbon", "Foundation", "IOKit", "IOSurface",
                  "Metal", "OpenGL", "QuartzCore", "Security")
    sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, "-dynamiclib", "-install_name", "@rpath/winemac.so",
            "-Wl,-rpath,@loader_path/", "-o", output, *objects,
            stock / MODULES / "ntdll.so", stock / MODULES / "win32u.so",
            *(arg for framework in frameworks for arg in ("-framework", framework)),
            "-weak_framework", "GameController"], check=True)
    symbols = sp.check_output(["/usr/bin/nm", output], text=True)
    expected = ("_macdrv_place_client_view", "_macdrv_exchange_client_views",
                *(() if provenance else ("_macdrv_partial_flush_enabled", "_macdrv_set_native_menu_bar",
                                         "_macdrv_show_native_panel", "_macdrv_name_app", "_macdrv_set_documents")))
    for symbol in expected:
        if not any(row.endswith(" " + symbol) for row in symbols.splitlines()):
            raise RuntimeError(f"The linked WineMac lacks the transaction implementation: {symbol}")
    sp.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", output], check=True)
    sp.run(["/usr/bin/codesign", "--verify", "--strict", output], check=True)


# Real files (APFS clones); everything else links to the signed app.  The
# kernel kills Contents/MacOS/wine (SIGKILL at exec) unless the bundle's
# Info.plist, provisioning profile and signature files are real files too.
REAL = (Path("MacOS/wine"), Path("Info.plist"), Path("embedded.provisionprofile"), Path("CodeResources"),
        Path("_CodeSignature"), MODULES)


def wine_tree(stock, output, module, candidate=None):
    """Mirror `stock` (a signed Contents directory) at `output`, with `module` rebuilt.

    `module` may instead map several modules to their rebuilt files: a bare name is a
    library in lib/wine/aarch64-unix, a path such as aarch64-windows/mshtml.dll is
    relative to lib/wine, and wineserver is next to the loader in MacOS."""
    modules = module if isinstance(module, dict) else {module: candidate}
    replaced = {(SERVER if name == "wineserver" else WINE_LIB / name if "/" in str(name) else MODULES / name): rebuilt
                for name, rebuilt in modules.items()}

    def populate(relative):
        (output / relative).mkdir()
        for item in (stock / relative).iterdir():
            path = relative / item.name
            dest = output / path
            if path in REAL:
                sp.run(["/bin/cp", "-c", "-R", "-p", item, dest], check=True)
            elif any(leaf != path and leaf.is_relative_to(path) for leaf in (*REAL, *replaced)):
                populate(path)
            elif item.is_symlink() and not Path(item.readlink()).is_absolute():
                dest.symlink_to(item.readlink())
            else:
                dest.symlink_to(item, target_is_directory=item.is_dir())

    output.parent.mkdir()
    populate(Path("."))
    for path, rebuilt in replaced.items():
        (output / path).unlink()
        shutil.copy2(rebuilt, output / path)
    for path in (Path("MacOS/wine"), MODULES / "ntdll.so", MODULES / "win32u.so", MODULES / "winemac.so"):
        if path not in replaced and digest(output / path) != digest(stock / path):
            raise RuntimeError(f"The tree changed {path}")
    # codesign on MacOS/wine would check the outer bundle seal, which lists the
    # signed module; the nested wine.app bundle and the rebuilt libraries are whole.
    # Rebuilt PE modules are not code-signed, as in the signed app.
    for path in (MODULES / "wine.app", *(path for path in replaced if path.suffix == ".so" or path == SERVER)):
        sp.run(["/usr/bin/codesign", "--verify", "--strict", output / path], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    parser.add_argument("version", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stock-test", action="store_true", help="Use the stock driver to test the tree layout")
    mode.add_argument("--provenance", action="store_true", help="Add opt-in GDI, IOSurface and input checkpoints")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    version = args.version.resolve(strict=True)
    if version.parent != local / "versions" or digest(stock / MODULES / "winemac.so") != STOCK_DRIVER:
        raise RuntimeError("Expected the pinned local Wine and a managed version directory")
    name = "MetalSharp-Wine-stock-layout.app" if args.stock_test else "MetalSharp-Wine.app"
    target = version / name
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(prefix=".build-", dir=version) as temp:
        staging = Path(temp)
        candidate = stock / MODULES / "winemac.so"
        if not args.stock_test:
            tools = local / "tools/wmi-build"
            source = staging / "source"
            extract_driver(tools / "wine-source.tar.gz", source)
            candidate = staging / "winemac.so"
            compile_driver(source, tools, stock, candidate, args.provenance)
        wine_tree(stock, staging / name / "Contents", "winemac.so", candidate)
        (staging / name).rename(target)
    if not args.stock_test:
        manifest = version / "runtime-manifest.json"
        built = digest(target / "Contents" / MODULES / "winemac.so")
        if manifest.exists():
            previous = json.loads(manifest.read_text()).get("winemac_sha256")
            print(f"winemac.so {'matches' if previous == built else 'differs from'} the previous build")
        manifest.write_text(json.dumps({
            "wine_revision": REV, "stock_winemac_sha256": STOCK_DRIVER, "winemac_sha256": built,
            "layout": "symlink tree of signed MetalSharp-Wine.app, loaders copied, winemac.so rebuilt",
            "entry": f"{name}/Contents/MacOS/wine",
            "command_click": not args.provenance,  # winemac-command-click.patch leaves no name in the module
        }, indent=2) + "\n")
    print(target)


if __name__ == "__main__":
    main()
