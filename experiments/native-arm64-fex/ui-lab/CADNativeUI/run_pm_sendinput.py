#!/usr/bin/env python3
"""Click PropertyManager OK/Cancel through Wine's SendInput path and check the command ran.

Unlike run_property_manager.py this needs no macOS Screen Recording or
Accessibility permission: PmInput.exe moves, rests and clicks inside the
prefix, so the input still goes through the Wine server, win32u and the
button's own window procedure.  The result is read back over COM.

Variants: stock   signed MetalSharp Wine (control)
          rebuild rebuilt win32u.so without CADNATIVEUI_SW_COMPAT (rebuild control)
          compat  rebuilt win32u.so with CADNATIVEUI_SW_COMPAT=1
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
from threading import Thread
import time

HERE = Path(__file__).resolve().parent
TRACE = "-all,err+all,+timestamp,+tid,+pid,+message,+win"
EVENTS = re.compile(rb"err:|CADNativeUI launcher|WM_LBUTTON|WM_CAPTURECHANGED|WM_COMMAND|"
                    rb"capture stays on|keeping PropertyManager header|"
                    # Launcher failures (Python tracebacks, launcher errors) must survive the filter.
                    rb"Traceback|^\s+File |Error|SOLIDWORKS ARM64:|wine: ")


def parse_buttons(text):
    rows = [dict(re.findall(r"(\w+)=(\S+)", line)) for line in text.splitlines() if line.startswith("pm_button")]
    state = re.search(r"pm_state buttons=(\d+) headers=(\d+) zero_width_headers=(\d+)", text)
    picked = {kind: dict(re.findall(r"(\w+)=(\S+)", match[0]))
              for kind in ("accept", "cancel") for match in [re.search(rf"^pm_{kind} .*$", text, re.M)] if match}
    return {"buttons": rows, "accept_visible": "accept" in picked, "targets": picked,
            "headers": int(state[2]) if state else None, "zero_width_headers": int(state[3]) if state else None,
            "header_widths": [int(w) for w in re.findall(r"pm_header \S+ width=(-?\d+)", text)]}


def trace_hwnd(value):
    """PmInput prints HWNDs with %p; Wine's +message trace writes (0x50f5c)."""
    return f"(0x{int(value, 16):x})".encode()


def run(args, root, cfg, out):
    lab = runpy.run_path(str(HERE / "run_property_manager.py"))
    prefix = Path(cfg["prefix"]).resolve(strict=True)
    if prefix != root / ".local/managed/prefixes/mycnc-full-detail/prefix":
        raise RuntimeError("The replay is scoped to the existing MyCNC laboratory slot.")
    drive = prefix / "drive_c"
    source = drive / "FexFixtures/Control.SLDPRT"
    initial = hashlib.sha256(source.read_bytes()).hexdigest()
    stock = Path(cfg["runtime_app"]) / "Contents/MacOS"
    launch_path = HERE.parents[1] / "launch.py"
    launch = runpy.run_path(str(launch_path))
    slot_lock = prefix.parents[2] / "locks/prefix.mycnc-full-detail.lock"
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "COR_", "CORECLR_", "CADNATIVEUI_"))}
    env.update(WINEPREFIX=str(prefix), WINESERVER=str(stock / "wineserver"), WINEDEBUG="-all",
               XDG_CACHE_HOME=str(slot_lock.parent.parent / "cache"))
    report = {"variant": args.variant, "action": args.action, "entry": args.entry}
    with tempfile.TemporaryDirectory(prefix="CADNativeUIReplay-", dir=drive) as temp:
        folder = Path(temp)
        path = fr"C:\{folder.name}\Control.SLDPRT"

        def guest(exe, *argv, timeout=12, check=True):
            return sp.run([stock / "wine", fr"C:\{folder.name}\{exe}", *map(str, argv)],
                          env=env, text=True, capture_output=True, timeout=timeout, check=check)

        with launch["lock"](slot_lock):
            sp.run([stock / "wineserver", "-w"], env=env, check=True, timeout=8)
            shutil.copyfile(source, folder / source.name)
            lab["build_com_probe"](root, folder, args.pe_compiler)
            for name, exe, libs in (("pm_input.c", "PmInput.exe", ["-luser32"]),
                                    ("replay_pixels.c", "Pixels.exe", ["-lgdi32", "-luser32"])):
                sp.run([args.pe_compiler, "-std=c11", "-municode", "-O2", "-Wall", "-Wextra", "-Werror",
                        HERE / name, "-o", folder / exe, *libs], check=True, timeout=60)

        code = lab["once"](launch_path.read_text(), "                process_env = env.copy()",
                           f"                process_env = env.copy()\n                process_env['WINEDEBUG'] = {TRACE!r}")
        driver = ["--stock-winemac"]
        if args.variant in ("rebuild", "compat"):
            driver.append("--sw-compat")
        if args.variant == "rebuild":
            code = lab["once"](code, '                    process_env["CADNATIVEUI_SW_COMPAT"] = "1"',
                               "                    pass")
        if args.entry == "inner":
            # Diagnostic: enter the same runtime through lib/wine/.../wine.app, as the
            # hand-made thin runtimes of cadnativeui-v0.1 and swcompat-v0.1 do.
            code = lab["once"](code, '    return app / "MacOS/wine"\n',
                               '    return app / WINE_MODULES / "wine.app/Contents/MacOS/wine"\n')
        local_launcher = out / "diagnostic-launch.py"
        local_launcher.write_text(code)
        with (out / "wine-trace.log").open("xb") as trace:
            process = sp.Popen([sys.executable, local_launcher, "--config", args.config, *driver, path],
                               stdout=sp.PIPE, stderr=sp.STDOUT, stdin=sp.DEVNULL)

            def drain():
                kept = 0
                for line in process.stdout:
                    if kept < 32 * 1024 * 1024 and EVENTS.search(line):
                        trace.write(line)
                        kept += len(line)

            tail = Thread(target=drain, daemon=True)
            tail.start()
            started = time.monotonic()
            guest_pid = None
            try:
                listed = 0
                while time.monotonic() - started < 180 and process.poll() is None:
                    if time.monotonic() - started > 60 * (listed + 1):
                        # A modal window at startup is the usual reason for no COM answer.
                        listed += 1
                        shown = guest("PmInput.exe", 0, "windows", check=False).stdout
                        (out / f"windows-{listed}.txt").write_text(shown)
                    if lab["owned_child"](process.pid):
                        try:
                            if guest("Probe.exe", "ready", path, timeout=8, check=False).returncode == 0:
                                report["ready_s"] = round(time.monotonic() - started, 1)
                                break
                        except sp.TimeoutExpired:
                            pass
                    time.sleep(2)
                else:
                    raise RuntimeError("The disposable document did not open.")
                guest_pid = guest("Probe.exe", "process-id", path).stdout.strip()
                if not guest_pid.isdecimal():
                    raise RuntimeError("The exact guest process was not established.")

                def count():
                    state = guest("Probe.exe", "cadui-boss-count", path, timeout=15).stdout
                    match = re.search(r"cad_state features=(\d+) bosses=(\d+)(?: last=(\S*))?", state)
                    if not match:
                        raise RuntimeError(state)
                    return {"features": int(match[1]), "bosses": int(match[2]), "last": match[3]}

                listings = []

                def pm():
                    shown = guest("PmInput.exe", guest_pid, "list", check=False)
                    listings.append(shown.stdout + shown.stderr)
                    (out / "pm-last.txt").write_text(listings[-1])
                    return parse_buttons(shown.stdout)

                report["initial_model"] = count()
                opened = guest("Probe.exe", "cadui-open-boss", path, timeout=40, check=False)
                (out / "open-boss.log").write_text(opened.stdout + opened.stderr)
                if opened.returncode:
                    raise RuntimeError(f"Opening Boss-Extrude returned {opened.returncode}.")
                for _ in range(20):
                    before = pm()
                    if before["accept_visible"]:
                        break
                    time.sleep(.5)
                else:
                    raise RuntimeError("The PropertyManager OK button did not appear.")
                time.sleep(1.5)
                report["before"] = pm()
                (out / "pm-before.txt").write_text(listings[-1])
                report["before_model"] = count()
                click = guest("PmInput.exe", guest_pid, "click", args.action, check=False)
                report["click"] = (click.stdout + click.stderr).strip()
                if click.returncode:
                    raise RuntimeError(f"PmInput click returned {click.returncode}: {report['click']}")
                clicked = time.monotonic()
                after = None
                while time.monotonic() - clicked < 10:
                    time.sleep(.5)
                    after = pm()
                    if not after["accept_visible"]:
                        break
                report["pm_closed_s"] = None if after["accept_visible"] else round(time.monotonic() - clicked, 1)
                report["after"] = after
                (out / "pm-after.txt").write_text(listings[-1])
                report["after_model"] = count()
                expected = report["before_model"]["bosses"] + (args.action == "accept")
                report["command_pass"] = (not after["accept_visible"]
                                          and report["after_model"]["bosses"] == expected)
            except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
                report["error"] = str(error)
                print(report["error"], flush=True)
            finally:
                report["launcher_exit_during_run"] = process.poll()
                if process.poll() is None and guest_pid:
                    try:
                        guest("Probe.exe", "close-document", path, timeout=15, check=False)
                        guest("Pixels.exe", guest_pid, "--close", timeout=8, check=False)
                        report["cad_exit"] = process.wait(timeout=40)
                    except (OSError, sp.SubprocessError):
                        pass
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=90)
                tail.join(timeout=8)
                report["original_intact"] = hashlib.sha256(source.read_bytes()).hexdigest() == initial
    log = (out / "wine-trace.log").read_bytes()
    report["trace"] = {
        "capture_changed": len(re.findall(rb"WM_CAPTURECHANGED sent", log)),
        "capture_kept": len(re.findall(rb"capture stays on", log)),
        "headers_kept": len(re.findall(rb"keeping PropertyManager header", log)),
        "launcher": re.search(rb"CADNativeUI launcher: ([^\n]+)", log)[1].decode() if b"CADNativeUI launcher" in log else None,
    }
    target = (report.get("before") or {}).get("targets", {}).get(args.action)
    if target:
        hwnd, wp = trace_hwnd(target["hwnd"]), f"wp=0000{int(target['id']) & 0xffff:04x}".encode()
        lines = [line for line in log.splitlines() if hwnd in line]
        report["trace"]["target"] = {
            "hwnd": target["hwnd"], "id": int(target["id"]),
            "lbuttondown": sum(b"[0201] WM_LBUTTONDOWN dispatched" in line for line in lines),
            "lbuttonup": sum(b"[0202] WM_LBUTTONUP dispatched" in line for line in lines),
            "capture_changed": sum(b"WM_CAPTURECHANGED sent" in line for line in lines),
            # BN_CLICKED: WM_COMMAND to the sheet, wParam = id, lParam = the button.
            "bn_clicked": len(re.findall(rb"\[0111\] WM_COMMAND (?:sent|posted|dispatched)[^\n]*" + wp
                                         + rb" lp=0*" + hwnd[3:-1], log)),
        }
    (out / "result.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--action", choices=("accept", "cancel"), required=True)
    parser.add_argument("--variant", choices=("stock", "rebuild", "compat"), required=True)
    parser.add_argument("--entry", choices=("bundle", "inner"), default="bundle",
                        help="diagnostic: start the rebuilt runtime through its inner wine.app")
    parser.add_argument("--pe-compiler", type=Path, default=Path("/opt/homebrew/bin/x86_64-w64-mingw32-gcc"))
    args = parser.parse_args()
    if args.entry == "inner" and args.variant == "stock":
        parser.error("--entry inner applies to the rebuilt runtime")
    root = args.lab_root.resolve(strict=True)
    args.config = root / ".local/versions/cadnativeui-v0.1/config.json"
    cfg = json.loads(args.config.read_text())
    parent = args.output.resolve(strict=True)
    if not parent.is_relative_to(root / ".local/versions"):
        parser.error("Output must be in the laboratory artifact directory")
    tag = "" if args.entry == "bundle" else f"-{args.entry}"
    out = Path(tempfile.mkdtemp(prefix=f"pm-{args.variant}{tag}-{args.action}-", dir=parent))
    print(out, flush=True)
    report = run(args, root, cfg, out)
    print(json.dumps({k: v for k, v in report.items() if k not in ("before", "after")}, indent=2))
    return 0 if report.get("command_pass") and report["original_intact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
