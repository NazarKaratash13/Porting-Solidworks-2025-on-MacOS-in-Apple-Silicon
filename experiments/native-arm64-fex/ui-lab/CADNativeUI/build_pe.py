#!/usr/bin/env python3
"""Build a Windows module of Wine (ARM64X) with its patch:

- mshtml.dll, mshtml-document-open-null.patch: SOLIDWORKS Simulation calls IHTMLDocument2::open with a
  NULL result pointer when it creates a study; Internet Explorer accepts that and Wine crashed writing
  through it;
- user32.dll, user32-mdi-children.patch: Window > Tile and Cascade arranged the SOLIDWORKS Task Pane like
  a document, and closing a document could activate it; user32-hook-module-cache.patch: a hook's module is
  looked up once, not for every call, so a window move no longer waits on the loader lock (CADMetalGL's
  in-context child-window event hook runs on every window create, show and move);
- ntdll.dll, ntdll-arm64ec-exec-tracking.patch: FEX's list of executable memory fell behind the real
  protections (an unmap of free memory dropped everything below it), x64 code faulted "execute access"
  and SOLIDWORKS died opening an assembly. FEX hears only of unmaps of mapped views, and a fault on a page
  that is executable to Wine runs again (CADNATIVEUI_EXEC_TRACKING=1);
- windowscodecs.dll, windowscodecs-component-cache.patch: SOLIDWORKS decodes hundreds of PNG icons when it
  opens a document, and Wine listed the image codecs in the registry again for each one and for each
  metadata block in it; one request now checks that the list has not changed;
- kernelbase.dll, kernelbase-last-locale.patch: LCMapStringEx and CompareStringEx searched the table of
  locales by name for every string; the locale of the last call is checked first.
open_speed_fixture.c times these two and checks what they must not change.

  build_pe.py LAB MODULE OUTPUT        (MODULE is kernelbase, mshtml, ntdll, user32 or windowscodecs)

--plain builds the module without its patch, as a control of the rebuild itself.

LAB is experiments/native-arm64-fex holding .local.  The pinned MetalSharp Wine source
and its configured ARM64X tree come from .local/tools/wmi-build (the tree that built the
release's wbemprox.dll), the compilers from .local/tools/wmi-toolchain.  Only a private
copy of the module's folder is patched; Homebrew bison is needed for wrc.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from build import REV

HERE = Path(__file__).resolve().parent
PATCHES = {"mshtml": ["mshtml-document-open-null.patch"], "ntdll": ["ntdll-arm64ec-exec-tracking.patch"],
           "user32": ["user32-mdi-children.patch", "user32-hook-module-cache.patch"],
           "windowscodecs": ["windowscodecs-component-cache.patch"],
           "kernelbase": ["kernelbase-last-locale.patch", "kernelbase-clang-import.patch"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path)
    parser.add_argument("module", choices=sorted(PATCHES))
    parser.add_argument("output", type=Path)
    parser.add_argument("--bison", type=Path, default=Path("/opt/homebrew/opt/bison/bin"))
    parser.add_argument("--plain", action="store_true", help="build without the patch")
    args = parser.parse_args()
    tools = args.lab.resolve(strict=True) / ".local/tools"
    source = tools / f"wmi-build/MetalSharp-Wine-{REV}"
    configured = tools / "wmi-build/arm64x-relative"
    compilers = next((tools / "wmi-toolchain").glob("llvm-mingw-*/bin"))
    makefile = (configured / "Makefile").read_text()
    old_source = next(line.split("=", 1)[1].strip() for line in makefile.splitlines()
                      if line.startswith("srcdir ="))
    # make cannot take the lab path (spaces), so the work happens in a temporary folder.
    with tempfile.TemporaryDirectory(prefix=f"cadnativeui-{args.module}-") as temp:
        work = Path(temp)
        overlay = work / "source"
        (overlay / "dlls").mkdir(parents=True)
        for item in source.iterdir():
            if item.name != "dlls":
                (overlay / item.name).symlink_to(item)
        for item in (source / "dlls").iterdir():
            if item.name != args.module:
                (overlay / "dlls" / item.name).symlink_to(item)
        shutil.copytree(source / "dlls" / args.module, overlay / "dlls" / args.module)
        if not args.plain:
            for patch in PATCHES[args.module]:
                sp.run(["patch", "-p1", "--forward", "-i", HERE / patch], cwd=overlay, check=True)
        build = work / "build"
        sp.run(["/bin/cp", "-R", "-p", configured, build], check=True)
        (build / "Makefile.patched").write_text(makefile.replace(old_source, str(overlay)))
        env = dict(os.environ, PATH=f"{args.bison}:{compilers}:{os.environ['PATH']}")
        target = f"dlls/{args.module}/aarch64-windows/{args.module}.dll"
        sp.run(["make", "-f", "Makefile.patched", f"-j{os.cpu_count()}", target], cwd=build, env=env, check=True)
        shutil.copy2(build / target, args.output)
    print(args.output)


if __name__ == "__main__":
    main()
