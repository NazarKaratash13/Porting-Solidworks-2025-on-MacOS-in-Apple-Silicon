#!/usr/bin/env python3
"""Build the pinned wineserver with the window tree count.

wineserver-window-tree-serial.patch adds a count of window tree changes (sibling
order, parent, owner, a window gone) to the desktop's shared memory.  win32u.so
(win32u-window-tree-cache.patch) keeps a GetWindow reply while the count is the one
it was read at, so a change by any process makes every kept reply stale at once.
The two fields are at the end of desktop_shm_t, which stays smaller than the largest
shared object: stock and rebuilt servers and clients work together, and win32u.so
keeps no replies with a server that does not count.

The configured wmi-build tree leaves the install directories as make variables; the
signed runtime's are used, so the server finds its NLS files next to itself
(Contents/MacOS/../share/wine/nls).  The rebuild must keep every message of the
signed server, links the same libraries and carries its entitlements.

The result is a symlink tree of the signed MetalSharp-Wine.app with the loaders and
bundle metadata copied and only wineserver rebuilt (build.wine_tree).  --plain
rebuilds without the patch, as a control of the rebuild itself.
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
SERVER = Path("MacOS/wineserver")
SIGNED = "signed/MetalSharp-Wine.app/Contents"
STOCK_WINESERVER = "755bd62437e09962a775df84eb4c2afc6c7a7b1c6a0647c142a499cc9f9b61d6"
INSTALL = "/Volumes/AverySSD/MetalSharp-Wine-main-build/install"
DIRECTORIES = {"${bindir}": f"{INSTALL}/bin", "${datadir}": f"{INSTALL}/share"}
MIN_MACOS = "-mmacosx-version-min=15.0"
OBJECTS = 46
PATCHES = (Path(__file__).with_name("wineserver-window-tree-serial.patch"),)
VERSION = "cadnativeui-wineserver-v0.1"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def extract(archive, target):
    base = f"MetalSharp-Wine-{REV}/"
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            name = member.name.removeprefix(base)
            if not member.isfile() or not member.name.startswith(base) or not name.startswith(("server/", "include/")):
                continue
            relative = Path(name)
            if ".." in relative.parts or member.size > 8_000_000:
                raise RuntimeError(f"Unexpected Wine source entry: {relative}")
            output = target / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as original, output.open("xb") as copy:
                shutil.copyfileobj(original, copy)


def link_objects(configured):
    rules = (configured / "Makefile").read_text()
    start = rules.index("\nserver/wineserver:") + 1
    recipe = rules[start:rules.index("\n\t", start)]
    names = [word for word in recipe.replace("\\\n", " ").split()[1:] if word.endswith(".o")]
    if len(names) != OBJECTS or len(set(names)) != len(names):
        raise RuntimeError(f"The pinned wineserver object list changed ({len(names)})")
    return names


def compile_commands(configured):
    picked = {}
    for row in json.loads((configured / "compile_commands.json").read_text()):
        argv = row.get("arguments") or shlex.split(row["command"])
        if "/server/" in row["file"] and "-o" in argv:
            for variable, value in DIRECTORIES.items():
                argv = [arg.replace(variable, value) for arg in argv]
            if any("${" in arg for arg in argv):
                raise RuntimeError(f"Unknown make variable in the compile command of {row['file']}")
            picked[argv[argv.index("-o") + 1]] = (row, argv)
    return picked


def messages(path):
    text = sp.check_output(["/usr/bin/strings", "-a", "-n", "12", path], text=True, errors="replace")
    return {line for line in text.splitlines() if " " in line and line.isprintable()}


def compile_wineserver(source, configured, stock, output, log):
    rows, names = compile_commands(configured), link_objects(configured)
    missing = [name for name in names if name not in rows]
    if missing:
        raise RuntimeError(f"No compile command for {missing}")
    objects = output.parent / "objects"

    def build(name):
        row, argv = rows[name]
        old_root = row["file"].removesuffix("/" + name.removesuffix(".o") + ".c")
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
        result = sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, *args, "-o", str(target)],
                        cwd=configured, capture_output=True, text=True)
        log.write(f"== {name}\n{result.stdout}{result.stderr}")
        if result.returncode:
            raise RuntimeError(f"{name} failed:\n{result.stderr[-4000:]}")
        return target

    with ThreadPoolExecutor(max_workers=6) as pool:
        built = list(pool.map(build, names))
    sp.run(["/usr/bin/clang", "-arch", "arm64", MIN_MACOS, "-o", output, *built], check=True)
    signed = stock / SERVER
    libraries = lambda path: [line.split(" (")[0] for line in
                              sp.check_output(["/usr/bin/otool", "-L", path], text=True).splitlines()[1:]]
    if libraries(output) != libraries(signed):
        raise RuntimeError("The rebuilt wineserver links other libraries than the signed one")
    lost = sorted(messages(signed) - messages(output))
    if lost:
        raise RuntimeError(f"The rebuild lacks {len(lost)} messages of the signed wineserver: {lost[:8]}")
    entitlements = output.parent / "entitlements.plist"
    entitlements.write_bytes(sp.check_output(
        ["/usr/bin/codesign", "-d", "--entitlements", "-", "--xml", signed], stderr=sp.DEVNULL))
    sp.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", "--options", "runtime",
            "--entitlements", entitlements, "--identifier", "wineserver", output], check=True)
    sp.run(["/usr/bin/codesign", "--verify", "--strict", output], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path, help="experiments/native-arm64-fex holding .local")
    parser.add_argument("--plain", action="store_true", help="rebuild without the patch (rebuild control)")
    args = parser.parse_args()
    local = args.lab.resolve(strict=True) / ".local"
    stock = local / SIGNED
    if digest(stock / SERVER) != STOCK_WINESERVER:
        raise RuntimeError("Expected the pinned signed MetalSharp Wine")
    name = VERSION + ("-plain" if args.plain else "")
    version = local / "versions" / name
    if version.exists():
        raise FileExistsError(version)
    tools = local / "tools/wmi-build"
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
        candidate = staging / "wineserver"
        with (staging / "build.log").open("w") as log:
            compile_wineserver(source, tools / "arm64x-relative", stock, candidate, log)
        result = staging / "result"
        result.mkdir()
        wine_tree(stock, result / "MetalSharp-Wine.app/Contents", "wineserver", candidate)
        shutil.copy2(staging / "build.log", result / "build.log")
        for patch in () if args.plain else PATCHES:
            shutil.copy2(patch, result / patch.name)
        (result / "runtime-manifest.json").write_text(json.dumps({
            "wine_revision": REV,
            "patches": {} if args.plain else {patch.name: digest(patch) for patch in PATCHES},
            "stock_wineserver_sha256": STOCK_WINESERVER,
            "wineserver_sha256": digest(result / "MetalSharp-Wine.app/Contents" / SERVER),
            "layout": "symlink tree of signed MetalSharp-Wine.app, loaders copied, wineserver rebuilt",
            "entry": "MetalSharp-Wine.app/Contents/MacOS/wine",
        }, indent=2) + "\n")
        result.rename(version)
    print(version)


if __name__ == "__main__":
    main()
