#!/usr/bin/env python3
"""Compare CADMetalGL's mask of the model view with the visible region of Wine itself, on random window trees.

    run.py <patched WineMetalGL source> [--wine wine] [--cc x86_64-w64-mingw32-gcc] [--events old|patched|engine]

--events: which window events the test sends for a Wine that is not the port's engine. "patched" (default) is
the engine with win32u-solidworks-reorder-event.patch. "old" is the engine without it: the check then fails, as
it does without cadmetalgl-reorder-holes.patch. "engine" sends none: Wine is the patched engine itself.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess as sp
import sys
import tempfile

HEADER = Path("src/wine/include/wmgl_wine.h")
SOURCE = Path("src/wine/pe/winemetalgl.c")
# First seed, seeds, views, round window regions
CASES = ((1, 60, 1, 0), (1001, 60, 1, 1), (2001, 25, 3, 0), (3001, 4, 24, 0))


def between(text, first, last):
    if text.count(first) != 1 or text.count(last) != 1:
        raise SystemExit(f"The source lacks one of: {first!r}, {last!r}")
    return text[text.index(first):text.index(last)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("--wine", default="wine")
    parser.add_argument("--cc", default="x86_64-w64-mingw32-gcc")
    parser.add_argument("--events", choices=("old", "patched", "engine"), default="patched")
    args = parser.parse_args()
    header = (args.source / HEADER).read_text()
    source = (args.source / SOURCE).read_text()
    with tempfile.TemporaryDirectory(prefix="visible-region-") as name:
        work = Path(name)
        (work / "types.inc").write_text(between(header, "#define WMGL_MAX_HOLES", "struct wmgl_init_params"))
        (work / "holes.inc").write_text(
            between(source, "static SRWLOCK windows_lock", "/* TRUE: the window is new here. */")
            + between(source, "static BOOL is_tracked( HWND hwnd )", "/* Where a DC's window is. */"))
        exe = work / "visible_region.exe"
        sp.run([args.cc, "-O1", "-Wall", "-Werror", "-D_WIN32_WINNT=0x0A00", "-I", str(work), "-o", str(exe),
                str(Path(__file__).with_name("visible_region.c")), "-lgdi32", "-luser32"], check=True)

        def run(case):
            command = [args.wine, str(exe), *map(str, case), str(("old", "patched", "engine").index(args.events))]
            return sp.run(command, stdout=sp.PIPE, text=True, timeout=300)

        with ThreadPoolExecutor(len(CASES)) as pool:
            results = list(pool.map(run, CASES))
    for result in results:
        print(result.stdout, end="")
    return int(any(result.returncode for result in results))


if __name__ == "__main__":
    sys.exit(main())
