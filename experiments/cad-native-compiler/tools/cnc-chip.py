#!/usr/bin/env python3
"""Describe this Mac's processor for cnc-lift (--profile), from what macOS itself reports.

No chip names are interpreted. Every hw.optional.arm.FEAT_* value is recorded as it is; cnc-lift uses the ones it has
a use for and ignores the rest. A Mac newer than this script therefore works without any change here.

    cnc-chip.py > chip.json       write the profile of this Mac
    cnc-chip.py --jobs            how many cnc-lift shards to run in parallel (the fastest cores)
"""
import json
import subprocess
import sys


def parse(text):
    """sysctl's "name: value" lines -> (features, other integer values, brand string)."""
    features, numbers, brand = {}, {}, ""
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if not sep:
            continue
        if name == "machdep.cpu.brand_string":
            brand = value
        elif value.isdigit():
            if name.startswith("hw.optional.arm.FEAT_"):
                features[name.rsplit(".", 1)[1]] = value == "1"
            else:
                numbers[name] = int(value)
    return features, numbers, brand


def profile(text):
    features, numbers, brand = parse(text)
    if not features.get("FEAT_LSE"):  # every Apple Silicon Mac has it: anything else is not a usable answer
        raise SystemExit("cnc-chip: macOS reported no ARM features; not an Apple Silicon Mac?")
    return {
        "schema": 2,
        "chip": brand,  # for people; nothing is decided by it
        "arm_features": dict(sorted(features.items())),
        "jobs": jobs(numbers),
    }


def jobs(numbers):
    """Cores of the fastest level; perflevel0 is the fastest whatever the levels are called."""
    return numbers.get("hw.perflevel0.physicalcpu") or numbers.get("hw.physicalcpu") or 1


def main(argv):
    out = subprocess.run(["/usr/sbin/sysctl", "hw", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout
    p = profile(out)
    print(p["jobs"] if "--jobs" in argv else json.dumps(p, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
