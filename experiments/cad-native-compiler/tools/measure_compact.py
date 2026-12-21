"""Paired compiler measurements on the project's own x64 test DLL. No PE execution."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import subprocess as sp
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def measure(pairs):
    command = [ROOT / "build/cnc-lift", ROOT / "build/x64/kernels.dll", "--target", "arm64ec",
               "--profile", ROOT / "hardware-profile.json"]
    results = {"full": [], "compact": []}
    sizes = {}
    shared = {}
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as directory:
        for i in range(pairs):
            order = ("compact", "full") if i % 2 else ("full", "compact")
            for mode in order:
                path = Path(directory) / f"{mode}-{i}"
                start = time.perf_counter_ns()
                sp.run([*command, "-o", path, *(["--compact"] if mode == "compact" else [])],
                       check=True, stdout=sp.DEVNULL)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                results[mode].append(round(elapsed, 3))
                sizes[mode] = sum(p.stat().st_size for p in path.iterdir())
                for name in ("code.o", "manifest.json", "install.h", "entries.h", "gateways.S"):
                    digest = hashlib.sha256((path / name).read_bytes()).hexdigest()
                    if shared.setdefault(name, digest) != digest:
                        raise ValueError(f"{name} changed between compiler runs")
                for name in ("lifted.ll", "opt.ll", "code.s"):
                    if (path / name).exists() != (mode == "full"):
                        raise ValueError(f"Unexpected output for {mode}: {name}")
    medians = {mode: statistics.median(values) for mode, values in results.items()}
    return {"pairs": pairs, "compiler_ms": results, "median_ms": medians, "bytes": sizes, "sha256": shared,
            "ratio_of_medians": medians["full"] / medians["compact"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=5, choices=range(1, 21))
    print(json.dumps(measure(parser.parse_args().pairs), indent=2))
