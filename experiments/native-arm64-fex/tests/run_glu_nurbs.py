#!/usr/bin/env python3
"""Run glu_nurbs_test.exe under the port's Wine + FEX + CADMetalGL in a laboratory prefix.

    run_glu_nurbs.py RESULTS [--glu32 PATH] [--prefix NAME] [--exe PATH] [--env NAME=VALUE ...]

Build the test program first (x86-64, like SOLIDWORKS):

    x86_64-w64-mingw32-gcc -std=gnu11 -O2 -Wall -Wextra -Wno-missing-field-initializers \
        glu_nurbs_test.c -o glu_nurbs_test.exe -lglu32 -lopengl32 -lgdi32 -luser32

Without --glu32 the runtime's own glu32 is used (Wine's stub: the run stops at the assert).
With --glu32 the given DLL is put next to the test program and loaded with glu32=n,b, the
same way the launcher stages CADMetalGL's opengl32.dll next to SLDWORKS.exe.

The prefix is locked with the lab's lock file; the live prefix mycnc-full-detail is refused.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import tempfile
import time
import zlib

# The checkout that holds .local (the managed prefixes); a worktree may point at another with --lab.
LAB = Path(__file__).resolve().parents[1]
APP_ENGINE = Path("/Applications/SOLIDWORKS 2025.app/Contents/Resources/engine")
RUNTIME = Path.home() / "Library/Application Support/SOLIDWORKS ARM64/runtime/wine-4fea990ad35cfbc9/MetalSharp-Wine.app/Contents"
# launch.py FLAGS of v0.7.1
FLAGS = dict.fromkeys((
    "SWV3_WMGL_BATCH_VERTEX3FV", "SWV3_WMGL_COMPACT_IMMEDIATE",
    "SWV3_WMGL_CONTEXT_LOCAL_VERTICES", "SWV3_WMGL_VERTEX_SPANS",
    "SWV3_WMGL_MERGE_IMMEDIATE", "SWV3_WMGL_ZORDER_CLIP",
    "CADMETALGL_COMPACT_NORMALS", "CADMETALGL_IMMEDIATE_FAST_PATH",
    "CADMETALGL_INDEXED_IMMEDIATE", "CADMETALGL_FUSED_IMMEDIATE",
), "1") | {"CADMETALGL_PARALLEL_IMMEDIATE": "0", "WINEMETALGL_X87": "0", "WINEMETALGL_EXTENSIONS_LENGTH": "0"}


def png(ppm: Path, out: Path):
    data = ppm.read_bytes()
    header, rest = data.split(b"\n", 1)
    dims, rest = rest.split(b"\n", 1)
    _, raw = rest.split(b"\n", 1)
    w, h = map(int, dims.split())
    rows = b"".join(b"\0" + raw[y * w * 3:(y + 1) * w * 3] for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    out.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", type=Path)
    ap.add_argument("--glu32", type=Path)
    ap.add_argument("--prefix", default="cadperf-mycnc-v063")
    ap.add_argument("--exe", type=Path, default=Path(__file__).with_name("glu_nurbs_test.exe"))
    ap.add_argument("--env", action="append", default=[])
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--debug", default="-all,err+all")
    ap.add_argument("--lab", type=Path, default=LAB, help="experiments/native-arm64-fex holding .local")
    args = ap.parse_args()
    lab = args.lab.resolve(strict=True)
    if args.prefix == "mycnc-full-detail":
        raise SystemExit("The live prefix is not a laboratory prefix")
    prefix = (lab / ".local/managed/prefixes" / args.prefix / "prefix").resolve(strict=True)
    overlay = APP_ENGINE / "overlay"
    server = RUNTIME / "MacOS/wineserver"
    wine = RUNTIME / "MacOS/wine"
    results = args.results.resolve()
    results.mkdir(parents=True, exist_ok=True)
    lock_path = lab / f".local/managed/locks/prefix.{args.prefix}.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(f"{lock_path.name} is held by another session")
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "CADMETALGL_", "SWV3_WMGL_", "CADNATIVEUI_"))}
    env.update(FLAGS)
    overrides = "opengl32=n,b;cadmetalgl=n,b;winedbg.exe=d" + (";glu32=n,b" if args.glu32 else "")
    env.update(WINEPREFIX=str(prefix), WINESERVER=str(server), WINEDLLPATH=str(overlay),
               WINEDLLOVERRIDES=overrides, WINEDEBUG=args.debug)
    for item in args.env:
        name, _, value = item.partition("=")
        env[name] = value
    sp.run([server, "-w"], env=env, timeout=30)
    work = Path(tempfile.mkdtemp(prefix="GluNurbsTest-", dir=prefix / "drive_c"))
    try:
        shutil.copy2(args.exe, work / "glu_nurbs_test.exe")
        for name in ("opengl32.dll", "cadmetalgl.dll"):
            shutil.copy2(overlay / "aarch64-windows" / name, work / name)
        if args.glu32:
            shutil.copy2(args.glu32, work / "glu32.dll")
        guest = fr"C:\{work.name}"
        start = time.monotonic()
        with (results / "output.txt").open("wb") as out:
            try:
                code = sp.run([wine, guest + r"\glu_nurbs_test.exe", guest], env=env, cwd=work,
                              stdout=out, stderr=sp.STDOUT, timeout=args.timeout).returncode
            except sp.TimeoutExpired:
                code = "timeout"
        elapsed = time.monotonic() - start
        try:
            sp.run([server, "-w"], env=env, timeout=20)
        except sp.TimeoutExpired:
            sp.run([server, "-k"], env=env, timeout=20)
        for ppm in sorted(work.glob("*.ppm")):
            png(ppm, results / (ppm.stem + ".png"))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    text = (results / "output.txt").read_text(errors="replace")
    checks = [line.split()[1:3] for line in text.splitlines() if line.startswith("CHECK ")]
    summary = {"exit": code, "seconds": round(elapsed, 1), "glu32": str(args.glu32) if args.glu32 else "runtime",
               "passed": sum(c[1] == "PASS" for c in checks), "failed": [c[0] for c in checks if c[1] != "PASS"]}
    (results / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(text)
    print(json.dumps(summary, indent=2))
    return 0 if code == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
