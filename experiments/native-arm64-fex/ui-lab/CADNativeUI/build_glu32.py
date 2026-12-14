#!/usr/bin/env python3
"""Build Wine's glu32.dll (ARM64X) with the NURBS renderer of Mesa GLU (SGI's libnurbs).

Wine's glu32 has no NURBS: gluNewNurbsRenderer returns NULL and every other NURBS entry point
is assert(0).  SOLIDWORKS draws Equation Driven Curves (and patterned sketch curves) with
gluNurbsCurve, so it stopped at "Assertion failed ... dlls/glu32/glu.c, Line 155".

    build_glu32.py LAB OUTPUT --mesa-glu glu-9.0.3.tar.xz      (the patched module)
    build_glu32.py LAB OUTPUT --stock                          (Wine's module, unchanged)
    build_glu32.py LAB OUTPUT --mesa-glu glu-9.0.3.tar.xz --strip   (as the app ships it)

LAB is experiments/native-arm64-fex holding .local.  The pinned MetalSharp Wine source and its
configured ARM64X tree come from .local/tools/wmi-build (as in build_pe.py), the compilers
from .local/tools/wmi-toolchain.  The Mesa GLU release must match its published SHA-256; only
src/libnurbs and include/GL/glu.h are used.  makedep compiles C++ only as .cpp, so the .cc files
are copied under that name; nothing else in them changes.  glu32-nurbs.patch then connects them
to glu32 (see GLU32_NURBS_RU.md for what it changes and why).

The output loads as a native DLL: the launcher stages it with glu32=n,b only when the config names
it under "glu32.dll" (launch.py), so the shipped app keeps the runtime's glu32.

Licences: Wine's glu32 code is LGPL-2.1 (licenses/Wine-LGPL-2.1.txt); libnurbs is SGI Free
Software License B, the notice is licenses/SGI-B-2.0.txt.  A built DLL that is passed on carries
both.  The Mesa source is not stored in this repository.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import tarfile
import tempfile

REV = "4baf68bd767aff04f3671cb8a80adca41c9a3eaf"
HERE = Path(__file__).resolve().parent
# SHA-256 of the release as fetched from archive.mesa3d.org; Homebrew's mesa-glu formula pins the same.
MESA_GLU = {"glu-9.0.3.tar.xz": "bd43fe12f374b1192eb15fe20e45ff456b9bc26ab57f0eee919f96ca0f8a330f"}
NURBS_DIRS = ("interface", "internals", "nurbtess")


def import_libnurbs(tarball: Path, module: Path):
    """Copy src/libnurbs/{interface,internals,nurbtess} into MODULE/libnurbs, .cc as .cpp."""
    with tarfile.open(tarball) as archive:
        top = archive.getnames()[0].split("/")[0]
        members = []
        for member in archive.getmembers():
            parts = Path(member.name).parts
            if len(parts) == 5 and parts[1:3] == ("src", "libnurbs") and parts[3] in NURBS_DIRS and member.isfile():
                members.append(member)
            elif member.name in (f"{top}/include/GL/glu.h",):
                members.append(member)
        if not members:
            raise SystemExit("The archive has no src/libnurbs")
        for member in members:
            parts = Path(member.name).parts
            if parts[1] == "include":
                target = module / "libnurbs/include/GL/glu.h"
            else:
                name = parts[4][:-3] + ".cpp" if parts[4].endswith(".cc") else parts[4]
                target = module / "libnurbs" / parts[3] / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = archive.extractfile(member).read()
            target.write_bytes(data)
    return sorted(str(p.relative_to(module)) for p in (module / "libnurbs").rglob("*.cpp"))


def mark_native(dll: Path):
    """Clear winebuild's "Wine builtin DLL" mark after the MZ header.

    Wine's loader replaces a builtin-marked file with its own builtin of the same name unless
    the load order is "n" only (ntdll/unix/loader.c, load_builtin), so the glu32=n,b override
    that stages compat DLLs would load the runtime's stub glu32 instead of this one.
    """
    data = bytearray(dll.read_bytes())
    mark = b"Wine builtin DLL".ljust(32, b"\0")
    if data[0x40:0x60] != mark:
        raise SystemExit(f"{dll}: no builtin mark at 0x40")
    data[0x40:0x60] = bytes(32)
    dll.write_bytes(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path)
    parser.add_argument("output", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--mesa-glu", type=Path)
    group.add_argument("--stock", action="store_true")
    group.add_argument("--module", type=Path, help="build this prepared dlls/glu32 folder as it is (development)")
    parser.add_argument("--patch", type=Path, default=HERE / "glu32-nurbs.patch")
    parser.add_argument("--bison", type=Path, default=Path("/opt/homebrew/opt/bison/bin"))
    parser.add_argument("--keep", type=Path, help="copy the patched module folder here (for review)")
    parser.add_argument("--extra-patch", type=Path, action="append", default=[],
                        help="a further patch applied last, e.g. glu32-nurbs-trace.patch (diagnostics)")
    parser.add_argument("--strip", action="store_true",
                        help="drop the DWARF debug sections (llvm-strip --strip-debug), as the app ships it")
    args = parser.parse_args()
    tools = args.lab.resolve(strict=True) / ".local/tools"
    source = tools / f"wmi-build/MetalSharp-Wine-{REV}"
    configured = tools / "wmi-build/arm64x-relative"
    compilers = next((tools / "wmi-toolchain").glob("llvm-mingw-*/bin"))
    makefile = (configured / "Makefile").read_text()
    old_source = next(line.split("=", 1)[1].strip() for line in makefile.splitlines()
                      if line.startswith("srcdir ="))
    if args.mesa_glu:
        digest = hashlib.sha256(args.mesa_glu.read_bytes()).hexdigest()
        expected = MESA_GLU.get(args.mesa_glu.name)
        if expected is None:
            raise SystemExit(f"{args.mesa_glu.name}: not a known Mesa GLU release ({', '.join(MESA_GLU)})")
        if digest != expected:
            raise SystemExit(f"{args.mesa_glu.name}: SHA-256 {digest} is not the published {expected}")
    # make cannot take the lab path (spaces), so the work happens in a temporary folder.
    with tempfile.TemporaryDirectory(prefix="cadnativeui-glu32-") as temp:
        work = Path(temp).resolve()  # /private/var/..., the form the compiler records
        overlay = work / "source"
        (overlay / "dlls").mkdir(parents=True)
        for item in source.iterdir():
            if item.name != "dlls":
                (overlay / item.name).symlink_to(item)
        for item in (source / "dlls").iterdir():
            if item.name != "glu32":
                (overlay / "dlls" / item.name).symlink_to(item)
        module = overlay / "dlls/glu32"
        shutil.copytree(args.module or source / "dlls/glu32", module)
        if args.mesa_glu:
            sources = import_libnurbs(args.mesa_glu, module)
            sp.run(["patch", "-p1", "--forward", "-i", args.patch.resolve()], cwd=overlay, check=True)
            listed = (module / "Makefile.in").read_text()
            missing = [s for s in sources if s not in listed]
            if missing:
                raise SystemExit(f"Makefile.in does not list {missing}")
        for extra in args.extra_patch:
            sp.run(["patch", "-p1", "--forward", "-i", extra.resolve()], cwd=overlay, check=True)
        if args.keep:
            shutil.rmtree(args.keep, ignore_errors=True)
            shutil.copytree(module, args.keep, symlinks=True)
        build = work / "build"
        sp.run(["/bin/cp", "-R", "-p", configured, build], check=True)
        patched = makefile.replace(old_source, str(overlay))
        header = patched.split("### Dependencies", 1)[0]
        (build / "Makefile.header").write_text(header)
        env = dict(os.environ, PATH=f"{args.bison}:{compilers}:{os.environ['PATH']}")
        # The new Makefile.in lists more sources: makedep regenerates the rules from the header,
        # as config.status does.
        sp.run(["tools/makedep", "-iMakefile.header", "-fMakefile.patched"], cwd=build, env=env, check=True)
        target = "dlls/glu32/aarch64-windows/glu32.dll"
        # __FILE__ (asserts in the tessellator) and debug paths name dlls/glu32/... as in the runtime's
        # glu32, not the temporary folder, so two builds of the same input give the same DLL.
        flags = [f"{arch}_{kind}=-g -O2 -ffile-prefix-map={overlay}/= -ffile-prefix-map={build}=."
                 for arch in ("aarch64", "arm64ec") for kind in ("CFLAGS", "CXXFLAGS")]
        sp.run(["make", "-f", "Makefile.patched", f"-j{os.cpu_count()}", *flags, target], cwd=build, env=env,
               check=True)
        shutil.copy2(build / target, args.output)
    if args.strip:
        sp.run([compilers / "llvm-strip", "--strip-debug", args.output], check=True)
    mark_native(args.output)
    print(args.output, hashlib.sha256(args.output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
