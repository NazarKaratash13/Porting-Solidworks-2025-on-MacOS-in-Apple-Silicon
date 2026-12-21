"""Choose hot guest blocks for the experimental ARM64EC compiler using a CADPerf sample and FEX map."""
import argparse
from collections import Counter
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys

from tools.cadperf.cadperf.analysis import leaf_samples, map_addresses
from tools.compat_lab.capture import sha


def select(leaves, mapped, guest, minimum, limit):
    weights = Counter()
    ambiguous = 0
    guest = PureWindowsPath(guest)
    if not guest.is_absolute() or ".." in guest.parts:
        raise ValueError("An absolute guest path is required")
    for (_, pc), count in leaves.items():
        row = mapped.get(pc, {})
        if row.get("mapping") == "ambiguous":
            ambiguous += count
        if row.get("mapping") != "guest_location" or not row.get("guest_rva"):
            continue
        name = (row.get("guest_module") or "").removeprefix("\\??\\")
        if PureWindowsPath(name) == guest:
            weights[int(row["guest_rva"], 16)] += count
    hot = sorted((rva for rva, n in weights.items() if n >= minimum), key=lambda r: (-weights[r], r))[:limit]
    return {"module_samples": sum(weights.values()), "ambiguous_all_modules": ambiguous,
            "selected_samples": sum(weights[r] for r in hot), "blocks": {format(r, "x"): weights[r] for r in hot}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", required=True, type=Path)
    parser.add_argument("--map", required=True, type=Path)
    parser.add_argument("--guest", required=True, help="Absolute Windows path in the captured FEX process")
    parser.add_argument("--module", type=Path, required=True, help="Corresponding local x64 PE")
    parser.add_argument("--sha256", help="Module digest recorded at capture time, required for --build")
    parser.add_argument("--minimum", type=int, default=3)
    parser.add_argument("--limit", type=int, default=24)
    parser.add_argument("--build", action="store_true", help="Compile privately, never install or run")
    args = parser.parse_args()
    if not 1 <= args.limit <= 256 or args.minimum < 1:
        parser.error("Use positive sample counts and 1 to 256 blocks")
    if PureWindowsPath(args.guest).name.casefold() != args.module.name.casefold():
        parser.error("Guest and local module names differ")
    digest = sha(args.module)
    if args.sha256 and digest != args.sha256:
        parser.error("Profile does not match local module")
    if args.build and not args.sha256:
        parser.error("An independent capture-time module SHA-256 is required to build")
    leaves = leaf_samples(args.sample)
    matches = map_addresses(args.map, sorted({pc for _, pc in leaves}))
    plan = select(leaves, matches, args.guest, args.minimum, args.limit)
    plan.update(module=args.module.name, sha256=digest, capture_digest_matched=bool(args.sha256))
    print(json.dumps(plan, indent=2), flush=True)
    if not plan["blocks"]:
        return 2
    if args.build:
        script = Path(__file__).resolve().parents[1] / "experiments/cad-native-compiler/tools/cnc-build-ec.sh"
        return subprocess.call([script, args.module.resolve(), "--module-sha256", digest,
                                "--hot-blocks", ",".join(plan["blocks"])])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(f"profile-aot: {error}")
