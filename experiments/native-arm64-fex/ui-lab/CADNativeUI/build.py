#!/usr/bin/env python3
"""Build a pinned WineMac in a thin local runtime, reusing signed Wine components."""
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
SIGNED = "signed/MetalSharp-Wine.app/Contents"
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
        sp.run(["/usr/bin/clang", "-arch", "arm64", "-I" + str(source / DRIVER),
                *argv, "-I" + str(headers), "-o", str(obj)], cwd=configured, check=True)
        return obj

    with ThreadPoolExecutor(max_workers=2) as pool:
        objects = list(pool.map(build_object, names))
    frameworks = ("Accelerate", "AppKit", "Carbon", "Foundation", "IOKit", "IOSurface",
                  "Metal", "OpenGL", "QuartzCore", "Security")
    sp.run(["/usr/bin/clang", "-arch", "arm64", "-dynamiclib", "-install_name", "@rpath/winemac.so",
            "-Wl,-rpath,@loader_path/", "-o", output, *objects,
            stock / MODULES / "ntdll.so", stock / MODULES / "win32u.so",
            *(arg for framework in frameworks for arg in ("-framework", framework)),
            "-weak_framework", "GameController"], check=True)
    symbols = sp.check_output(["/usr/bin/nm", output], text=True)
    for symbol in ("_macdrv_place_client_view", "_macdrv_exchange_client_views"):
        if not any(row.endswith(" " + symbol) for row in symbols.splitlines()):
            raise RuntimeError(f"The linked WineMac lacks the transaction implementation: {symbol}")
    sp.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", output], check=True)
    sp.run(["/usr/bin/codesign", "--verify", "--strict", output], check=True)


def thin_runtime(stock, output, candidate):
    # The loader path and ntdll.so determine Wine's built-in DLL directory.
    # Keep these real files and preserve the original signed loader bundles.
    copies = {MODULES / "ntdll.so", MODULES / "win32u.so", MODULES / "wine.app"}
    leaves = copies | {MODULES / "winemac.so"}

    def populate(relative):
        target = output / relative
        target.mkdir()
        for item in (stock / relative).iterdir():
            path = relative / item.name
            dest = output / path
            if path == MODULES / "winemac.so":
                shutil.copy2(candidate, dest)
            elif path in copies:
                if item.is_dir():
                    sp.run(["/usr/bin/ditto", item, dest], check=True)
                else:
                    sp.run(["/bin/cp", "-p", item, dest], check=True)
            elif any(leaf.is_relative_to(path) for leaf in leaves):
                populate(path)
            elif item.is_symlink() and not Path(item.readlink()).is_absolute():
                dest.symlink_to(item.readlink())
            else:
                dest.symlink_to(item, target_is_directory=item.is_dir())

    populate(Path("."))
    for name in ("wine.app", "ntdll.so", "win32u.so", "winemac.so"):
        sp.run(["/usr/bin/codesign", "--verify", "--strict", output / MODULES / name], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    parser.add_argument("version", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stock-test", action="store_true", help="Reuse the stock driver to test thin runtime relocation")
    mode.add_argument("--provenance", action="store_true", help="Add opt-in GDI, IOSurface and input checkpoints")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    version = args.version.resolve(strict=True)
    if version.parent != local / "versions" or digest(stock / MODULES / "winemac.so") != STOCK_DRIVER:
        raise RuntimeError("Expected the pinned local Wine and a managed version directory")
    name = "stock-layout" if args.stock_test else "runtime"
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
        thin_runtime(stock, staging / name, candidate)
        (staging / name).rename(target)
    if not args.stock_test:
        (version / "runtime-manifest.json").write_text(json.dumps({
            "wine_revision": REV, "stock_winemac_sha256": STOCK_DRIVER,
            "winemac_sha256": digest(target / MODULES / "winemac.so"),
        }, indent=2) + "\n")
    print(target)


if __name__ == "__main__":
    main()
