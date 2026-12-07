#!/usr/bin/env python3
"""Configure the release for an existing licensed FEX prefix; copies no Windows files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", required=True, type=Path)
    parser.add_argument("--prefix", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    runtime = args.runtime.expanduser().resolve(strict=True)
    prefix_input = args.prefix.expanduser().absolute()
    prefix = prefix_input.resolve(strict=True)
    if prefix_input != prefix:
        parser.error("Provide the original path of the dedicated native FEX prefix, not a symlink")
    config = args.config.expanduser().absolute()
    dll = base / "compat/WpfShutdownProfiler.dll"
    expected = json.loads((base / "compat/checksums.json").read_text())
    for item in ("WpfShutdownProfiler.dll", "wbemprox.dll", "msvcp140_atomic_wait.dll"):
        if hashlib.sha256((base / "compat" / item).read_bytes()).hexdigest() != expected[item]:
            parser.error(f"Release asset did not pass checksum validation: {item}")
    data = {"runtime_app": str(runtime), "prefix": str(prefix),
            "overlay": str(base / "overlay"), "shutdown_helper": str(dll),
            "shutdown_helper_sha256": expected[dll.name],
            **{name: str(base / "compat" / name) for name in
               ("wbemprox.dll", "msvcp140_atomic_wait.dll")}}
    with config.open("x") as f:
        json.dump(data, f, indent=2)
    result = sp.run([sys.executable, base / "launch.py", "--config", config, "--check"])
    if result.returncode:
        config.unlink()
        return result.returncode
    print("Validated the local release config. Start launch.py --initialize-adapter first on a new prefix.")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    raise SystemExit(main())
