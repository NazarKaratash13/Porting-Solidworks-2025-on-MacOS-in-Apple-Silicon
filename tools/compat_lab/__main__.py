"""Compare UI evidence and report current compatibility observations."""
import argparse
import json
from pathlib import Path
import sys

from . import controls, dashboard, visual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    inspect = commands.add_parser("inspect-ui", help="Compare paired compositor captures")
    for name in ("reference", "candidate", "out"):
        inspect.add_argument("--" + name, required=True, type=Path)
    control = commands.add_parser("selftest-ui", help="Check that a removed glyph is detected on a copy")
    for name in ("reference", "candidate", "out"):
        control.add_argument("--" + name, required=True, type=Path)
    control.add_argument("--target", required=True)
    report = commands.add_parser("report", help="Build a local compatibility dashboard from saved evidence")
    report.add_argument("--out", required=True, type=Path)
    for name in ("qa", "api", "ui", "explorer"):
        report.add_argument("--" + name, action="append", default=[], type=Path)
    args = parser.parse_args()
    try:
        if args.action == "inspect-ui":
            result = visual.inspect(args.reference, args.candidate, args.out)
            print(json.dumps({key: result[key] for key in ("status", "kind", "counts")}, ensure_ascii=False))
            return {"PASSED": 0, "FAILED": 1, "INCONCLUSIVE": 2}[result["status"]]
        if args.action == "selftest-ui":
            detected = controls.omission(args.reference, args.candidate, args.target, args.out)
            print(json.dumps({"detected": detected, "target": args.target, "kind": "negative-control"}))
            return 0 if detected else 1
        dashboard.aggregate(args.out, args.qa, args.api, args.ui, args.explorer)
        print(args.out / "dashboard.html")
    except (OSError, ValueError, TypeError, KeyError, ImportError) as error:
        print(f"Compatibility Laboratory: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
