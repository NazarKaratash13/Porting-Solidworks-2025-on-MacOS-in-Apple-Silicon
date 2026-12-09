#!/usr/bin/env python3
"""Check that a Wine process does not ask macOS for the foreground when it shows a later window.

Process A shows a window, then process B does. A then shows a new top-level window
without Win32 activation, and another with SW_SHOW. activation_watch counts the
WineAppWillActivateNotification that WineMac posts before each activation request,
so the result does not depend on whether macOS grants it: macOS 14 and later refuse
activation while the user works in another application. The frontmost application
after each step is recorded for reference. Runs on the signed WineMac (stock), the
candidate, and the candidate with CADNATIVEUI_ACTIVATE_ON_SHOW=1. Wine windows may
come to the front for a few seconds.
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from launch import cad_native_ui_runtime, lock, verify_overlay

SETTLE = 2.5


def front_pid():
    asn = sp.run(["/usr/bin/lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    info = sp.run(["/usr/bin/lsappinfo", "info", "-only", "pid", asn], capture_output=True, text=True).stdout
    found = re.search(r'pid"?\s*=\s*(\d+)', info)
    return int(found[1]) if found else None


def idle_seconds():
    rows = sp.run(["/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True).stdout
    found = re.search(r'"HIDIdleTime" = (\d+)', rows)
    return int(found[1]) / 1e9 if found else None


def guest_pid(role):
    rows = sp.run(["/bin/ps", "-axo", "pid=,args="], capture_output=True, text=True).stdout
    for row in rows.splitlines():
        pid, _, args = row.strip().partition(" ")
        if "Focus.exe" in args and args.rstrip().endswith(" " + role):
            return int(pid)
    return None


def wait_line(log, text, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if text in log.read_text(errors="replace"):
            return True
        time.sleep(.1)
    return False


def requests(watch, since, until):
    rows = []
    for row in watch.read_text(errors="replace").splitlines():
        stamp, _, pid = row.partition(" ")
        if pid and since <= float(stamp) <= until:
            rows.append(int(pid))
    return rows


def run_variant(wine, env, guest, host_dir, guest_dir, report, name, watch):
    steps = []
    procs = []
    logs = {role: report / f"{name}-{role}.log" for role in "AB"}

    def check(step, since):
        time.sleep(SETTLE)
        idle = idle_seconds()
        steps.append({"step": step, "since": since, "until": time.time(), "front": front_pid(),
                      "idle_s": round(idle, 2) if idle is not None else None})

    try:
        for role in "AB":
            since = time.time()
            stream = logs[role].open("wb")
            procs.append(sp.Popen([wine, guest, guest_dir, role], env=env, stdout=stream, stderr=sp.STDOUT))
            if not wait_line(logs[role], f"{role} shown"):
                raise RuntimeError(f"{name}: {role} did not show its window")
            check(f"{role} shown", since)
        for popup in ("popup1", "popup2"):
            since = time.time()
            (host_dir / popup).touch()
            if not wait_line(logs["A"], f"A {popup} shown"):
                raise RuntimeError(f"{name}: A did not show {popup}")
            check(f"A {popup}", since)
        pids = {role: guest_pid(role) for role in "AB"}
    finally:
        (host_dir / "quit").touch()
        for proc in procs:
            try:
                proc.wait(timeout=20)
            except sp.TimeoutExpired:
                proc.terminate()
        for item in ("popup1", "popup2", "quit"):
            (host_dir / item).unlink(missing_ok=True)
    roles = {pid: role for role, pid in pids.items()}
    for step in steps:
        step["front_is"] = roles.get(step["front"], "other")
        step["activation_requests"] = [roles.get(pid, str(pid)) for pid in
                                       requests(watch, step.pop("since"), step.pop("until"))]
    return {"pids": pids, "steps": steps, "exits": [proc.returncode for proc in procs]}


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
    report = Path(tempfile.mkdtemp(prefix="focus-ab-", dir=version))
    print(report, flush=True)
    watcher = report / "activation_watch"
    sp.run(["/usr/bin/swiftc", "-O", Path(__file__).with_name("activation_watch.swift"), "-o", watcher],
           check=True, timeout=180)
    watch = report / "activation-requests.log"
    result = {}
    with lock(slot_lock), watch.open("wb") as stream:
        observer = sp.Popen([watcher], stdout=stream)
        if not wait_line(watch, "ready", 10):
            raise RuntimeError("activation_watch did not start")
        sp.run([server, "-w"], env=env, check=True, timeout=8)
        with tempfile.TemporaryDirectory(prefix="CADNativeUIFocus-", dir=prefix / "drive_c") as temp:
            host_dir = Path(temp)
            target = host_dir / "Focus.exe"
            source = Path(__file__).with_name("focus_fixture.c")
            sp.run([args.pe_compiler, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
                    source, "-o", target, "-luser32", "-lgdi32"], check=True, timeout=30)
            guest_dir = fr"C:\{host_dir.name}"
            guest = guest_dir + r"\Focus.exe"
            variants = (("stock", stock / "MacOS/wine", {}),
                        ("candidate", driver, {}),
                        ("candidate-activate-on-show", driver, {"CADNATIVEUI_ACTIVATE_ON_SHOW": "1"}))
            for name, wine, extra in variants:
                try:
                    result[name] = run_variant(wine, env | extra, guest, host_dir, guest_dir, report, name, watch)
                except RuntimeError as error:
                    result[name] = {"error": str(error)}
                finally:
                    try:
                        sp.run([server, "-w"], env=env, check=True, timeout=12)
                    except sp.TimeoutExpired:
                        sp.run([server, "-k"], env=env, check=True, timeout=12)
                        sp.run([server, "-w"], env=env, check=True, timeout=12)
        observer.terminate()

    def asked(name, step, role):
        rows = {row["step"]: row for row in result.get(name, {}).get("steps", [])}
        return role in rows.get(step, {}).get("activation_requests", ["missing"])

    def front(name, step):
        rows = {row["step"]: row for row in result.get(name, {}).get("steps", [])}
        return rows.get(step, {}).get("front_is")

    # First windows may ask; a later window of A must not, unless the switch restores MetalSharp.
    # A process that is already active posts nothing, so "A in front" also counts as no theft.
    result["candidate_first_windows_ask"] = asked("candidate", "A shown", "A") and asked("candidate", "B shown", "B")
    done = {row["step"] for row in result.get("candidate", {}).get("steps", [])}
    result["candidate_later_windows_do_not_ask"] = ({"A popup1", "A popup2"} <= done and not any(
        asked("candidate", step, "A") for step in ("A popup1", "A popup2")))
    result["switch_restores_metalsharp"] = (asked("candidate-activate-on-show", "A popup1", "A")
                                            or front("candidate-activate-on-show", "A popup1") == "A")
    result["stock_asks_for_later_windows"] = asked("stock", "A popup1", "A")
    print(json.dumps(result, indent=2))
    (report / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0 if (result["candidate_first_windows_ask"] and result["candidate_later_windows_do_not_ask"]
                 and result["switch_restores_metalsharp"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
