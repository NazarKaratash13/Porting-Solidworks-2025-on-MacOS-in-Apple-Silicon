#!/usr/bin/env python3
"""Check when CADMetalGL's mask makes room at once for a document window over the whole view. No Wine, no macOS.

    run.py <patched WineMetalGL source> [--cc cc]

Fails for a source without patches/cadmetalgl-covered-view.patch.
"""
import argparse
from pathlib import Path
import subprocess as sp
import sys
import tempfile

SOURCE = Path("src/wine/unix/unix_window.m")
FIRST = "static int covers_view("
LAST = "static int picture_in_hole("


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cc", default="cc")
    args = parser.parse_args()
    source = (args.source / SOURCE).read_text()
    if source.count(FIRST) != 1 or source.count(LAST) != 1:
        raise SystemExit(f"The source lacks one of: {FIRST!r}, {LAST!r}")
    with tempfile.TemporaryDirectory(prefix="covered-view-") as name:
        work = Path(name)
        (work / "covers.inc").write_text(source[source.index(FIRST):source.index(LAST)])
        exe = work / "covered_view"
        sp.run([args.cc, "-std=gnu11", "-Wall", "-Werror", "-I", str(work), "-I", str((args.source / SOURCE).parent),
                "-o", str(exe), str(Path(__file__).with_name("covered_view.c"))], check=True)
        return sp.run([str(exe)]).returncode


if __name__ == "__main__":
    sys.exit(main())
