"""Private ARM64EC artifact cache. Build only, never load guest code."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache"
LIMIT = 512 << 20
RESERVE = 25 << 30


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def validate(folder, key, build_id):
    artifact = folder / "cncrt.dll"
    manifest = folder / "manifest.json"
    receipt = folder / "receipt.json"
    if any(p.is_symlink() for p in (folder, artifact, manifest, receipt)):
        raise ValueError("Unexpected symlink in cache")
    meta = json.loads(receipt.read_bytes())
    if (meta["build_id"] != build_id or digest(artifact) != meta["dll"]
            or digest(manifest) != meta["manifest"] or json.loads(manifest.read_bytes())["cache_key"] != key):
        raise ValueError("Invalid cached artifact. Preserve it for inspection and use a clean cache.")


def build(mingw, dll, options):
    compiler = Path(mingw) / "arm64ec-w64-mingw32-clang"
    runtime = ROOT / "runtime"
    lift = [ROOT / "build/cnc-lift", Path(dll).resolve(strict=True), "--target", "arm64ec",
            "--profile", ROOT / "hardware-profile.json", "--compact", *options]
    if any(opt in options for opt in ("-o", "--target", "--print-key", "--profile")):
        raise ValueError("The cache owns target, output directory and hardware profile")
    key = sp.check_output([*lift, "--print-key"], text=True).strip()
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Invalid lifter key")
    inputs = {"key": key, "version": sp.check_output([compiler, "--version"], text=True),
              "builder": digest(Path(__file__)), "profile": digest(ROOT / "hardware-profile.json")}
    for name in ("cncrt.c", "sha256.h", "cnc_state.h"):
        inputs[name] = digest(runtime / name)
    build_id = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    if CACHE.is_symlink():
        raise ValueError("Symlink cache root")
    CACHE.mkdir(mode=0o700, exist_ok=True)
    folder = CACHE / build_id
    with os.fdopen(os.open(CACHE / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if folder.is_symlink() or folder.exists():
            validate(folder, key, build_id)
            print("reused", folder)
            return
        used = sum(p.stat().st_size for p in CACHE.rglob("*") if not p.is_symlink() and p.is_file())
        if used >= LIMIT or shutil.disk_usage(CACHE).free < RESERVE + (128 << 20):
            raise ValueError("AOT cache or free disk budget exhausted")
        with tempfile.TemporaryDirectory(dir=CACHE) as td:
            temp = Path(td)
            output = temp / "entry"
            sp.run([*lift, "-o", output], check=True, stdout=sp.DEVNULL)
            manifest = output / "manifest.json"
            data = json.loads(manifest.read_bytes())
            if (data["cache_key"] != key or data["module"]["sha256"] != digest(Path(dll))
                    or not any(fn["ok"] for fn in data["functions"])):
                raise ValueError("No lifted functions or input changed during build")
            artifact = output / "cncrt.dll"
            sp.run([compiler, "-O2", "-Wall", "-shared", "-I", runtime, "-I", output, runtime / "cncrt.c",
                    output / "gateways.S", output / "code.o", "-o", artifact], check=True)
            receipt = {"build_id": build_id, "dll": digest(artifact), "manifest": digest(manifest), "inputs": inputs}
            (output / "receipt.json").write_text(json.dumps(receipt, indent=2))
            if used + sum(p.stat().st_size for p in output.iterdir()) > LIMIT or shutil.disk_usage(CACHE).free < RESERVE:
                raise ValueError("Artifact exceeds AOT cache or free disk budget")
            output.rename(folder)
            print("built", folder)


if __name__ == "__main__":
    try:
        build(sys.argv[1], sys.argv[2], sys.argv[3:])
    except (OSError, KeyError, ValueError, sp.CalledProcessError) as error:
        sys.exit(f"cnc-build: {error}")
