#!/usr/bin/env python3
"""Apply the port's Wine patches to the source of MetalSharp Wine 17.0.

    apply.py <clean checkout of MetalSharp-Wine at the revision below> [--check]

`series` lists them in order. A name with ../ is the patch the released engine (v11.0) uses, which applies
unchanged; the others are here because 17.0 needs a different one. Nothing in the released build reads this folder.
"""
import argparse
from pathlib import Path
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
REV = "dd674e68b19fa02d8c8fdc4d0da47112602b225c"


def series():
    return [(HERE / line).resolve(strict=True) for line in (HERE / "series").read_text().split()]


def git(source, *args):
    return sp.run(["git", "-C", source, *args], check=True, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path)
    parser.add_argument("--check", action="store_true", help="put the source back afterwards")
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    if git(source, "rev-parse", "HEAD") != REV or git(source, "status", "--porcelain"):
        raise SystemExit(f"Expected a clean checkout of {REV}")
    try:
        for patch in series():
            result = sp.run(["git", "-C", source, "apply", "--index", "--whitespace=nowarn", patch], stderr=sp.PIPE, text=True)
            if result.returncode:
                raise SystemExit(f"{patch.name} does not apply:\n{result.stderr}")
            print(patch.name)
    except SystemExit:
        git(source, "reset", "--hard", "--quiet")
        raise
    if args.check:
        git(source, "reset", "--hard", "--quiet")
    return 0


if __name__ == "__main__":
    sys.exit(main())
