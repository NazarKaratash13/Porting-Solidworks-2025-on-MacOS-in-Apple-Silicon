#!/usr/bin/env python3
"""Build Wine's mshtml.dll (ARM64X) with mshtml-document-open-null.patch.

SOLIDWORKS Simulation calls IHTMLDocument2::open with a NULL result pointer when it
creates a study; Internet Explorer accepts that and Wine crashed writing through it.

  build_mshtml.py LAB OUTPUT

LAB is experiments/native-arm64-fex holding .local.  The pinned MetalSharp Wine source
and its configured ARM64X tree come from .local/tools/wmi-build (the tree that built the
release's wbemprox.dll), the compilers from .local/tools/wmi-toolchain.  Only a private
copy of dlls/mshtml is patched; Homebrew bison is needed for wrc.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from build import REV

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lab", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--bison", type=Path, default=Path("/opt/homebrew/opt/bison/bin"))
    args = parser.parse_args()
    tools = args.lab.resolve(strict=True) / ".local/tools"
    source = tools / f"wmi-build/MetalSharp-Wine-{REV}"
    configured = tools / "wmi-build/arm64x-relative"
    compilers = next((tools / "wmi-toolchain").glob("llvm-mingw-*/bin"))
    makefile = (configured / "Makefile").read_text()
    old_source = next(line.split("=", 1)[1].strip() for line in makefile.splitlines()
                      if line.startswith("srcdir ="))
    # make cannot take the lab path (spaces), so the work happens in a temporary folder.
    with tempfile.TemporaryDirectory(prefix="cadnativeui-mshtml-") as temp:
        work = Path(temp)
        overlay = work / "source"
        (overlay / "dlls").mkdir(parents=True)
        for item in source.iterdir():
            if item.name != "dlls":
                (overlay / item.name).symlink_to(item)
        for item in (source / "dlls").iterdir():
            if item.name != "mshtml":
                (overlay / "dlls" / item.name).symlink_to(item)
        shutil.copytree(source / "dlls/mshtml", overlay / "dlls/mshtml")
        sp.run(["patch", "-p1", "--forward", "-i", HERE / "mshtml-document-open-null.patch"],
               cwd=overlay, check=True)
        build = work / "build"
        sp.run(["/bin/cp", "-R", "-p", configured, build], check=True)
        (build / "Makefile.mshtml").write_text(makefile.replace(old_source, str(overlay)))
        env = dict(os.environ, PATH=f"{args.bison}:{compilers}:{os.environ['PATH']}")
        target = "dlls/mshtml/aarch64-windows/mshtml.dll"
        sp.run(["make", "-f", "Makefile.mshtml", f"-j{os.cpu_count()}", target], cwd=build, env=env, check=True)
        shutil.copy2(build / target, args.output)
    print(args.output)


if __name__ == "__main__":
    main()
