#!/usr/bin/env python3
"""Build the pinned ntdll.so with the macOS commit figures.

ntdll-macos-commit.patch does nothing unless the process runs with
CADNATIVEUI_MAC_COMMIT=1 (launch.py sets it for the release runtime).  Then the
memory figures Windows programs read (NtQuerySystemInformation
SystemPerformanceInformation, GlobalMemoryStatusEx, GetPerformanceInfo) follow
macOS memory management: available memory is the kernel's memorystatus level,
and the swap may grow into the free space of the VM volume.  The stock figures
counted only free and inactive pages and the swap files that already existed,
so on a busy 16 GB Mac the SOLIDWORKS resource monitor (sldProcMon.exe) saw the
commit charge nearly full and warned "critically low on memory" on opening an
assembly and on exit, a modal box that also stalls automation.

ntdll-no-stack.patch ends a process whose thread faulted with a null stack pointer.
Stock Wine then loops for good in its SIGSEGV handler on macOS: SOLIDWORKS stayed
at 100 % CPU without a window when an object failed while it was closing.

The configured wmi-build tree differs from the signed build in its install
directories and version string; both are taken from the strings of the signed
ntdll.so, and the rebuild must keep its exports, messages and paths.

The result is a symlink tree of the signed MetalSharp-Wine.app with the
loaders and bundle metadata copied and only ntdll.so rebuilt (build.wine_tree).
--plain rebuilds without the patch, as a control of the rebuild itself.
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
STOCK_NTDLL = "0a15f4bfa1818c2068cdf75cdf3444ede5383cd4f8bf254e1a63c0f9898c2df9"
# The signed build's configuration, from the strings of its ntdll.so.
INSTALL = "/Volumes/AverySSD/MetalSharp-Wine-main-build/install"
DIRECTORIES = {"-DBINDIR=": f'-DBINDIR="{INSTALL}/bin"', "-DLIBDIR=": f'-DLIBDIR="{INSTALL}/lib"',
               "-DDATADIR=": f'-DDATADIR="{INSTALL}/share"', "-DSYSTEMDLLPATH=": '-DSYSTEMDLLPATH=""'}
WINE_BUILD = "wine-11.22-150-g4baf68bd767 (MetalSharp Wine 11.0)"
MIN_MACOS = "-mmacosx-version-min=15.0"
OBJECTS = 29
PATCHES = tuple(Path(__file__).with_name(name) for name in ("ntdll-macos-commit.patch", "ntdll-no-stack.patch"))
VERSION = "cadnativeui-ntdll-v0.2"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(archive, target):
    base = f"MetalSharp-Wine-{REV}/"
    wanted = ("dlls/ntdll/", "include/")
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
    # Generated at build time; the signed build's version string.
    (target / "dlls/ntdll/unix/version.c").write_text(f'const char wine_build[] = "{WINE_BUILD}";\n')


def unix_rows(configured):
    rows = json.loads((configured / "compile_commands.json").read_text())
    picked = {}
    for row in rows:
        argv = row.get("arguments") or shlex.split(row["command"])
        if "/dlls/ntdll/unix/" not in "/" + row["file"] or "-DWINE_UNIX_LIB" not in argv:
            continue
        output = argv[argv.index("-o") + 1]
        picked[output] = (row, argv)
    return picked


def link_objects(configured):
    rules = (configured / "Makefile").read_text()
    start = rules.index("\ndlls/ntdll/ntdll.so:") + 1
    recipe = rules[start:rules.index("\n\t", start)]
    names = [word for word in recipe.replace("\\\n", " ").split()[1:] if word.endswith(".o")]
    if len(names) != OBJECTS or len(set(names)) != len(names):
        raise RuntimeError(f"The pinned ntdll object list changed ({len(names)})")
    return names


def strings(path, minimum):
    text = sp.check_output(["/usr/bin/strings", "-a", "-n", str(minimum), path], text=True, errors="replace")
    return set(text.splitlines())


def compile_ntdll(source, configured, stock, output, log):
    rows = unix_rows(configured)
    names = link_objects(configured)
    # version.c is generated, so the compile database has no row for it: it takes the
    # flags of another ntdll unix unit.
    if "dlls/ntdll/unix/version.o" not in rows and "dlls/ntdll/unix/debug.o" in rows:
        row, argv = rows["dlls/ntdll/unix/debug.o"]
        unit = row["file"].removesuffix("debug.c") + "version.c"
        rows["dlls/ntdll/unix/version.o"] = ({**row, "file": unit},
                                             [unit if arg == row["file"] else arg for arg in argv])
    missing = [name for name in names if name not in rows]
    if missing:
        raise RuntimeError(f"No compile command for {missing}")
    loader = rows["dlls/ntdll/unix/loader.o"][0]["file"]
    old_root = loader.removesuffix("/dlls/ntdll/unix/loader.c")
    objects = output.parent / "objects"
    # Generated IDL headers the partial configured tree lacks, as in build.py.
    headers = configured.parents[2] / "runtime/metalsharp-wine-11.0-arm64/include/wine/windows"

    def build(name):
        row, argv = rows[name]
        unit = source / name.replace(".o", ".c")
        args, skip = [], False
        for arg in argv[1:]:
            if skip:
                skip = False
            elif arg == "-o":
                skip = True
            elif arg == row["file"]:
                args.append(str(unit))
            elif arg.startswith(tuple(DIRECTORIES)):
                args.append(next(value for key, value in DIRECTORIES.items() if arg.startswith(key)))
            else:
                args.append(arg.replace(old_root, str(source)))
        if str(unit) not in args:
            raise RuntimeError(f"The compile command of {name} names no source file")
        target = objects / name
        target.parent.mkdir(parents=True, exist_ok=True)
        result = sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, *args, "-I" + str(headers),
                         "-o", str(target)], cwd=configured, capture_output=True, text=True)
        log.write(f"== {name}\n{result.stdout}{result.stderr}")
        if result.returncode:
            raise RuntimeError(f"{name} failed:\n{result.stderr[-4000:]}")
        return target

    with ThreadPoolExecutor(max_workers=6) as pool:
        built = list(pool.map(build, names))
    sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, "-dynamiclib", "-install_name", "@rpath/ntdll.so",
            "-Wl,-rpath,@loader_path/", "-Wl,-rpath,@loader_path/../..", "-o", output, *built,
            "-framework", "IOKit", "-framework", "CoreFoundation", "-framework", "CoreServices"], check=True)
    signed = stock / MODULES / "ntdll.so"
    exported = lambda path: sorted(sp.check_output(["/usr/bin/nm", "-gU", "-j", path], text=True).split())
    if exported(output) != exported(signed):
        raise RuntimeError("The rebuilt ntdll.so exports differ from the signed one")
    libraries = lambda path: sp.check_output(["/usr/bin/otool", "-L", path], text=True).splitlines()[1:]
    if [line.split(" (")[0] for line in libraries(output)] != [line.split(" (")[0] for line in libraries(signed)]:
        raise RuntimeError("The rebuilt ntdll.so links other libraries than the signed one")
    # Every readable message and install path of the signed build must survive the
    # rebuild; a missing one means a different configuration or source revision.
    messages = lambda found: {line for line in found if " " in line and line.isprintable() and len(line) >= 12}
    paths = lambda found: {line for line in found if line.startswith(INSTALL)}
    old, new = strings(signed, 12), strings(output, 12)
    lost = sorted((messages(old) - messages(new)) | (paths(old) - paths(new)))
    if lost:
        raise RuntimeError(f"The rebuild lacks {len(lost)} strings of the signed ntdll.so: {lost[:8]}")
    if not paths(old) or WINE_BUILD not in new:
        raise RuntimeError("The rebuild does not carry the signed build's directories and version")
    sp.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", output], check=True)
    sp.run(["/usr/bin/codesign", "--verify", "--strict", output], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path, help="experiments/native-arm64-fex holding .local")
    parser.add_argument("--plain", action="store_true", help="rebuild without the patch (rebuild control)")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    if digest(stock / MODULES / "ntdll.so") != STOCK_NTDLL:
        raise RuntimeError("Expected the pinned signed MetalSharp Wine")
    name = VERSION + ("-plain" if args.plain else "")
    version = local / "versions" / name
    if (version / "MetalSharp-Wine.app").exists():
        raise FileExistsError(version / "MetalSharp-Wine.app")
    tools = local / "tools/wmi-build"
    configured = tools / "arm64x-relative"
    with tempfile.TemporaryDirectory(prefix=".build-" + name + "-", dir=local / "versions") as temp:
        staging = Path(temp)
        source = staging / "source"
        extract(tools / "wine-source.tar.gz", source)
        if not args.plain:
            # git apply inside an enclosing checkout skips paths outside the current
            # subdirectory: the extraction is its own patch root (build.py).
            sp.run(["git", "init", "--quiet"], cwd=source, check=True)
            for patch in PATCHES:
                sp.run(["git", "apply", "--check", patch], cwd=source, check=True)
                sp.run(["git", "apply", "--verbose", patch], cwd=source, check=True)
        candidate = staging / "ntdll.so"
        with (staging / "build.log").open("w") as log:
            compile_ntdll(source, configured, stock, candidate, log)
        result = staging / "result"
        result.mkdir()
        wine_tree(stock, result / "MetalSharp-Wine.app/Contents", "ntdll.so", candidate)
        shutil.copy2(staging / "build.log", result / "build.log")
        if not args.plain:
            for patch in PATCHES:
                shutil.copy2(patch, result / patch.name)
        (result / "runtime-manifest.json").write_text(json.dumps({
            "wine_revision": REV,
            "patches": {} if args.plain else {patch.name: digest(patch) for patch in PATCHES},
            "stock_ntdll_sha256": STOCK_NTDLL,
            "ntdll_sha256": digest(result / "MetalSharp-Wine.app/Contents" / MODULES / "ntdll.so"),
            "layout": "symlink tree of signed MetalSharp-Wine.app, loaders copied, ntdll.so rebuilt",
            "entry": "MetalSharp-Wine.app/Contents/MacOS/wine",
            "opt_in": "CADNATIVEUI_MAC_COMMIT=1",
        }, indent=2) + "\n")
        version.mkdir(exist_ok=True)
        for item in result.iterdir():
            item.rename(version / item.name)
    print(version)


if __name__ == "__main__":
    main()
