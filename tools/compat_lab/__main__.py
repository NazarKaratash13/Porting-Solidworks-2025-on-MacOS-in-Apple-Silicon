"""Compare UI evidence and report current compatibility observations."""
import argparse
import json
from pathlib import Path
import sys

from . import command_coverage, controls, dashboard, visual, wine_doctor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    wine_doctor.configure(commands.add_parser("doctor", help="Diagnose Wine logs, UI observations and FEX phases"))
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
    coverage = commands.add_parser("command-coverage", help="Summarize observed and untested Explorer catalog entries")
    coverage.add_argument("--run", type=Path, action="append", required=True)
    coverage.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "doctor":
            return wine_doctor.run(args)
        if args.action == "inspect-ui":
            result = visual.inspect(args.reference, args.candidate, args.out)
            print(json.dumps({key: result[key] for key in ("status", "kind", "counts")}, ensure_ascii=False))
            return {"PASSED": 0, "FAILED": 1, "INCONCLUSIVE": 2}[result["status"]]
        if args.action == "selftest-ui":
            detected = controls.omission(args.reference, args.candidate, args.target, args.out)
            print(json.dumps({"detected": detected, "target": args.target, "kind": "negative-control"}))
            return 0 if detected else 1
        if args.action == "command-coverage":
            if args.out.exists() or args.out.is_symlink():
                raise ValueError("Refusing to overwrite an existing report")
            result = command_coverage.summarize(args.run)
            args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            serialized = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
            with args.out.open("x", encoding="utf-8") as output:
                output.write(serialized)
            print(json.dumps({key: group["counts"] for key, group in result["groups"].items()}))
            return 0
        dashboard.aggregate(args.out, args.qa, args.api, args.ui, args.explorer)
        print(args.out / "dashboard.html")
    except (OSError, ValueError, TypeError, KeyError, ImportError) as error:
        print(f"Compatibility Laboratory: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
