#!/usr/bin/env python3
"""Verify WGL client window lifetimes without launching SOLIDWORKS."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from launch import cad_native_ui_runtime, lock, verify_overlay


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab_root", type=Path)
    parser.add_argument("--pe-compiler", default="/opt/homebrew/bin/x86_64-w64-mingw32-gcc")
    args = parser.parse_args()
    version = args.lab_root.resolve(strict=True) / ".local/versions/cadnativeui-v0.1"
    config = version / "config.json"
    cfg = json.loads(config.read_text())
    prefix = Path(cfg["prefix"]).resolve(strict=True)
    stock = Path(cfg["runtime_app"]) / "Contents"
    overlay = Path(cfg["overlay"]).resolve(strict=True)
    driver, slot_lock = cad_native_ui_runtime(config, prefix, stock, overlay, verify_overlay(overlay), False)
    server = stock / "MacOS/wineserver"
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("CADNATIVEUI_", "WINE", "FEX", "DYLD_", "METALSHARP", "CX_"))}
    env.update(WINEPREFIX=str(prefix), WINESERVER=str(server), WINEDEBUG="-all",
               XDG_CACHE_HOME=str(slot_lock.parent.parent / "cache"))
    report = Path(tempfile.mkdtemp(prefix="wgl-ab-", dir=version))
    print(report, flush=True)
    with lock(slot_lock):
        sp.run([server, "-w"], env=env, check=True, timeout=8)
        with tempfile.TemporaryDirectory(prefix="CADNativeUIWgl-", dir=prefix / "drive_c") as temp:
            target = Path(temp) / "Fixture.exe"
            source = Path(__file__).with_name("wgl_window_fixture.c")
            sp.run([args.pe_compiler, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    source, "-o", target, "-lopengl32", "-lgdi32", "-luser32"], check=True, timeout=30)
            guest = fr"C:\{target.parent.name}\Fixture.exe"
            result = {}
            for name, wine in (("stock", stock / "MacOS/wine"), ("candidate", driver)):
                opt = {"CADNATIVEUI_TRANSACTIONS": "1", "CADNATIVEUI_TRACE": "1"} if name == "candidate" else {}
                log = report / f"{name}.log"
                try:
                    with log.open("wb") as stream:
                        result[name] = sp.run([wine, guest], env=env | opt, stdout=stream,
                                              stderr=sp.STDOUT, timeout=55).returncode
                except sp.TimeoutExpired:
                    result[name] = "timeout"
                finally:
                    try:
                        sp.run([server, "-w"], env=env, check=True, timeout=12)
                    except sp.TimeoutExpired:
                        sp.run([server, "-k"], env=env, check=True, timeout=12)
                        sp.run([server, "-w"], env=env, check=True, timeout=12)
    trace = (report / "candidate.log").read_text(errors="replace")
    summaries = [dict(re.findall(r"(\w+)=([\w-]+)", row))
                 for row in trace.splitlines() if row.startswith("CADNativeUI pid=")]
    result["native_transactions_observed"] = any(
        row.get("backend") == "transactions" and int(row["commits"]) > 0 for row in summaries)
    result["all_windows_closed_observed"] = any(
        row.get("wine_windows") == "0" and int(row["window_closed"]) > 0 for row in summaries)
    result["diagnostics"] = summaries
    print(json.dumps(result, indent=2))
    (report / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0 if (result["stock"] == result["candidate"] == 0
                 and result["native_transactions_observed"] and result["all_windows_closed_observed"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
