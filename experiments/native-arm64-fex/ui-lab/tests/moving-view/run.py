#!/usr/bin/env python3
"""Check which holes CADMetalGL's mask keeps while a document window moves. No Wine, no macOS.

    run.py <patched WineMetalGL source> [--cc cc]

Fails for a source without ui-lab/patches/cadmetalgl-moving-view.patch.
"""
import argparse
from pathlib import Path
import subprocess as sp
import sys
import tempfile

SOURCE = Path("src/wine/unix/unix_window.m")
FIRST = "static int has_hole("
LAST = "/* Another document over the whole view"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cc", default="cc")
    args = parser.parse_args()
    source = (args.source / SOURCE).read_text()
    if source.count(FIRST) != 1 or source.count(LAST) != 1:
        raise SystemExit(f"The source lacks one of: {FIRST!r}, {LAST!r}")
    holes = source[source.index(FIRST):source.index(LAST)]
    with tempfile.TemporaryDirectory(prefix="moving-view-") as name:
        work = Path(name)
        (work / "holes.inc").write_text(holes)
        exe = work / "moving_view"
        sp.run([args.cc, "-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-I", str(work),
                "-I", str((args.source / SOURCE).parent),
                *(["-DMOVE_HOLES"] if "static void move_holes(" in holes else []),
                "-o", str(exe), str(Path(__file__).with_name("moving_view.c"))], check=True)
        return sp.run([str(exe)]).returncode


if __name__ == "__main__":
    sys.exit(main())
