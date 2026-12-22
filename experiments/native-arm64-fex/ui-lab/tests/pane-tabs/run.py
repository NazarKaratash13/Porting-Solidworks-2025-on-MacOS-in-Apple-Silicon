#!/usr/bin/env python3
"""Check the holes of a patched winemetalgl.c against the windows of a pinned and an unpinned Task Pane.

    run.py <winemetalgl.c with the release patches> [--wine wine] [--cc x86_64-w64-mingw32-gcc]
"""
import argparse
from pathlib import Path
import subprocess as sp
import sys
import tempfile

FIRST = "/* `shaped`: a window shows only its window region"
LAST = "/* Where a window is (wmgl_window_placement)"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--wine", default="wine")
    parser.add_argument("--cc", default="x86_64-w64-mingw32-gcc")
    args = parser.parse_args()
    text = args.source.read_text()
    if text.count(FIRST) != 1 or text.count(LAST) != 1:
        parser.error("the source lacks cadmetalgl-window-shape-holes.patch")
    with tempfile.TemporaryDirectory(prefix="pane-holes-") as name:
        work = Path(name)
        (work / "holes.inc").write_text(text[text.index(FIRST):text.index(LAST)])
        exe = work / "pinned_pane_holes.exe"
        sp.run([args.cc, "-Wall", "-Werror", "-I", str(work), "-o", str(exe),
                str(Path(__file__).with_name("pinned_pane_holes.c")), "-lgdi32", "-luser32"], check=True)
        return sp.run([args.wine, str(exe)], timeout=60).returncode


if __name__ == "__main__":
    sys.exit(main())
