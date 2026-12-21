"""Trace a real Boss-Extrude PropertyManager in an Autonomous QA prefix clone."""
import argparse
import importlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import signal
import subprocess as sp
import sys
import threading
import time

TRACE = "-all,err+all,+timestamp,+pid,+tid,+relay,+loaddll"
RELAY = ("uxtheme.BufferedPaintSetAlpha;dwmapi.DwmRegisterThumbnail;"
         "opengl32.wglGetProcAddress;kernel32.GetProcAddress;ntdll.LdrGetProcedureAddress")
KEEP = re.compile(rb"BufferedPaintSetAlpha|DwmRegisterThumbnail|wglGetProcAddress|"
                  rb"cadmetalgl-wgl|qa-wgl-caller|loaddll:build_module Loaded|"
                  rb"err:|SOLIDWORKS ARM64|closed its window but did not quit")
DOC = PureWindowsPath("C:/QA-PM/Control.SLDPRT")
OK, CANCEL, BOSS = -2, -1, 8
BUDGET = 16 * 1024**2
ROOT = Path(__file__).resolve().parents[4]


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def wait_until(fn, timeout, message):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(0.3)
    raise RuntimeError(message)


class Transcript:
    def __init__(self, path, keep=KEEP):
        self.path = path
        self.keep = keep
        self.lock = threading.Lock()
        self.bytes = self.lines = self.omitted = 0

    def drain(self, stream):
        with self.path.open("xb") as file:
            for line in stream:
                if not self.keep.search(line):
                    continue
                with self.lock:
                    if self.bytes + len(line) > BUDGET:
                        self.omitted += 1
                        continue
                    file.write(line)
                    self.bytes += len(line)
                    self.lines += 1

    def mark(self, phase):
        with self.lock:
            return {"phase": phase, "line": self.lines, "monotonic_ns": time.monotonic_ns()}


def build_launcher(engine, temp, graphics, trace, wine_debug=TRACE):
    raw = (engine / "launch.py").read_text()
    anchor = "                process_env = env.copy()"
    check(raw.count(anchor) == 1, "The release launcher no longer has the expected process scope")
    instrumentation = ""
    if trace:
        instrumentation += f"\n                process_env['WINEDEBUG'] = {wine_debug!r}"
        instrumentation += "\n                process_env['SWV3_WMGL_DIAGNOSTICS'] = '1'"
    path = temp / "qa-diagnostic-launch.py"
    path.write_text(raw.replace(anchor, anchor + instrumentation))
    return [sys.executable, "-B", path, "--graphics", graphics, "--sw-language", "english"]


def features(model):
    out = []
    node = model.call("FirstFeature")
    while node and len(out) < 400:
        out.append((node.get("Name"), node.call("GetTypeName2"), node))
        node = node.call("GetNextFeature")
    check(not node, "Unexpected feature tree length")
    return out


def model_state(model):
    types = [kind for _, kind, _ in features(model)]
    data = model.get("Extension").call("CreateMassProperty2")
    return {"feature_count": len(types), "bosses": sum(kind in {"Boss", "BossThin", "Extrusion", "ICE"}
                                                       for kind in types),
            "volume": data.get("Volume") if data else None}


def make_sketch(model):
    ext = model.get("Extension")
    sketch = model.get("SketchManager")
    model.call("ClearSelection2", True)
    check(ext.call("SelectByID2", "Front Plane", "PLANE", 0, 0, 0, False, 0, None, 0),
          "Cannot select Front Plane on the disposable part")
    before = {name for name, _, _ in features(model)}
    sketch.call("InsertSketch", False)
    check(sketch.call("CreateCircleByRadius", .023, 0.0, .021, .012), "Cannot create the test circle")
    sketch.call("InsertSketch", True)
    new = [node for name, kind, node in features(model) if kind == "ProfileFeature" and name not in before]
    check(len(new) == 1 and new[0].call("Select2", False, 0), "Cannot select the new sketch")


def running(app):
    fields = app.call("GetRunningCommandInfo", None, None, None, timeout=15)
    check(isinstance(fields, tuple) and len(fields) == 4, "COM cannot read current PropertyManager state")
    return {"command": fields[1], "title": fields[2], "active": fields[3]}


def capture(bridge, model, directory, label, runtime):
    windows = bridge.request("windows", 10, children=True, hidden=True)
    (directory / (label + "-windows.json")).write_text(json.dumps(windows, ensure_ascii=False))
    bitmap = runtime / (label + ".bmp")
    try:
        model.call("SaveBMP", str(DOC.parent / bitmap.name), 640, 480, timeout=12)
        if bitmap.is_file():
            shutil.copyfile(bitmap, directory / bitmap.name)
    except bridge_error():
        # SaveBMP exports the viewport only and may be unavailable in the active command.
        pass
    return windows


def bridge_error():
    return importlib.import_module("solidworks_com").ComError


def scenario(bridge, model, out, work, marks, mode, input_guest=None, inspect=None):
    app = bridge.application
    def loaded_solid():
        state = model_state(model)
        return state if state["bosses"] and state["volume"] else None

    initial = wait_until(loaded_solid, 25, "Control part has no loaded solid")
    marks("settled-document")
    make_sketch(model)
    before = model_state(model)
    marks("pm-open")
    check(app.call("RunCommand", BOSS, "", timeout=20), "SOLIDWORKS refused Boss-Extrude")
    def active():
        state = running(app)
        return state if state["active"] and state["command"] == BOSS else None
    opened = wait_until(active, 12, "Boss-Extrude PropertyManager did not become active")
    marks("pm-active")
    wid = capture(bridge, model, out, "pm-open", work)
    time.sleep(2)
    if inspect:
        inspect(wid)
    marks("pm-close-request")
    if input_guest:
        click = input_guest(wid["pid"], "click", mode)
        (out / "pm-input.log").write_text(click.stdout + click.stderr)
        check(click.returncode == 0, f"Wine SendInput did not click the PropertyManager {mode} button")
    else:
        command = CANCEL if mode == "cancel" else OK
        check(app.call("RunCommand", command, "", timeout=20), f"PropertyManager refused {mode}")
    wait_until(lambda: not running(app)["active"], 15, f"PropertyManager did not close after {mode}")
    time.sleep(1)
    after = model_state(model)
    marks("pm-closed")
    capture(bridge, model, out, "pm-closed", work)
    check(after["bosses"] == before["bosses"] + (mode == "accept"), "Unexpected boss count after PropertyManager")
    if mode == "accept":
        check(after["volume"] and before["volume"] and after["volume"] > before["volume"], "Accept did not increase volume")
    else:
        check(after["volume"] == before["volume"], "Cancel changed solid volume")
    return {"mode": mode, "input": "Wine SendInput" if input_guest else "SOLIDWORKS COM",
            "pm": opened, "initial": initial, "before": before, "after": after,
            "guest_pid": wid["pid"], "frame": wid["frame"]}


def stall_owned_cad(session, launcher, bridge, marks):
    pid = session["pid"]
    parent = int(sp.check_output(["/bin/ps", "-o", "ppid=", "-p", str(pid)], timeout=5))
    check(session["owner"] == launcher.pid and parent == launcher.pid,
          "The Resource Monitor probe requires the CAD child of its own laboratory launcher")
    stamp = sp.check_output(["/bin/ps", "-o", "lstart=", "-p", str(pid)], text=True, timeout=5).strip()
    retry_resume = """import os, signal, subprocess, sys, time
time.sleep(21)
pid, original_stamp = sys.argv[1:]
current = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", pid], capture_output=True, text=True, timeout=3)
if current.returncode == 0 and current.stdout.strip() == original_stamp:
    try:
        os.kill(int(pid), signal.SIGCONT)
    except ProcessLookupError:
        pass
"""
    # The independent watchdog can resume this exact process if the test runner is interrupted.
    watchdog = sp.Popen([sys.executable, "-c", retry_resume, str(pid), stamp], start_new_session=True,
                        stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        marks("resource-monitor-before-controlled-stall")
        os.kill(pid, signal.SIGSTOP)
        try:
            time.sleep(18)
        finally:
            os.kill(pid, signal.SIGCONT)
        marks("resource-monitor-after-controlled-stall")
    finally:
        watchdog.wait(timeout=27)
    return {"stall_seconds": 18, "revision_after_resume": bridge.application.call("RevisionNumber", timeout=15)}


def resource_monitor_result(report, log):
    marks = {entry["phase"]: entry["line"] for entry in report["marks"]}
    lines = log.read_text(errors="replace").splitlines()
    stall = lines[marks["resource-monitor-before-controlled-stall"]:
                  marks["resource-monitor-after-controlled-stall"]]
    calls = re.compile(r"(?P<thread>:[a-f0-9]+:[a-f0-9]+:)Call dwmapi\.DwmRegisterThumbnail"
                       r"\([a-f0-9]+,(?P<source>[a-f0-9]+),[a-f0-9]+\) ret=(?P<ret>[a-f0-9]+)", re.I)
    returns = re.compile(r"(?P<thread>:[a-f0-9]+:[a-f0-9]+:)Ret +dwmapi\.DwmRegisterThumbnail"
                         r"\(\) retval=[a-f0-9]+ ret=(?P<ret>[a-f0-9]+)", re.I)
    pending = set()
    relevant = []
    for line in stall:
        call = calls.search(line)
        if call and int(call["source"], 16) == report["case"]["frame"]:
            pending.add((call["thread"], call["ret"]))
            relevant.append(line)
        ret = returns.search(line)
        if ret and (ret["thread"], ret["ret"]) in pending:
            pending.remove((ret["thread"], ret["ret"]))
            relevant.append(line)
    result = report["resource_monitor"]
    result["dwm_register_thumbnail"] = relevant
    results = [int(value, 16) for line in relevant if "Ret " in line
               for value in re.findall(r"retval=(?:0x)?([0-9a-f]+)", line, re.I)]
    if any((value & 0x80000000) != 0 for value in results):
        result["status"] = "FAILED"
    elif results:
        result["status"] = "PARTIAL"
    else:
        result["status"] = "NOT TESTED"


def close_owned_launcher(proc, bridge=None, *, mark=None):
    if bridge:
        if mark:
            mark("exit-requested")
        try:
            bridge.application.call("ExitApp", timeout=10)
            if mark:
                mark("exit-returned")
        except bridge_error():
            if mark:
                mark("exit-com-error")
        bridge.close()
        if mark:
            mark("bridge-closed")
    try:
        return proc.wait(timeout=45)
    except sp.TimeoutExpired:
        if mark:
            mark("launcher-timeout")
        proc.send_signal(signal.SIGTERM)
        try:
            return proc.wait(timeout=15)
        except sp.TimeoutExpired:
            proc.kill()
            return proc.wait(timeout=10)


def run(args, *, exercise=None, trace_options=None, keep=KEEP, report_name="propertymanager.json"):
    sys.path[:0] = [str(ROOT), str(args.qa_checkout.resolve(strict=True))]
    from tools.solidworks_qa import runtime as qa
    from tools.solidworks_qa.engine import sha, write

    # Resolve the bridge type before handling package or prefix setup failures.
    qa.modules()
    out = args.out.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    report = {"marks": [], "status": "FAILED"}
    fixture = args.lab.resolve()/".local/managed/prefixes/dev-v070/prefix/drive_c/FexFixtures/Control.SLDPRT"
    original = sha(fixture)
    try:
        adapter = qa.Mac(args.lab, "dev-v070", args.runtime, args.app, [])
        with adapter.package() as identity, adapter.clone() as (prefix, env):
            report["identity"] = identity
            env["PYTHONPATH"] = str(adapter.engine)
            work = prefix / "drive_c/QA-PM"
            work.mkdir()
            shutil.copyfile(fixture, work / DOC.name)
            shutil.copyfile(adapter.bridge, work / "SwBridge.exe")
            input_guest = None
            if args.pe_compiler:
                source = Path(__file__).with_name("pm_input.c")
                sp.run([args.pe_compiler, "-std=c11", "-municode", "-O2", "-Wall", "-Wextra", "-Werror",
                        source, "-o", work / "PmInput.exe", "-luser32"], check=True, timeout=30)

                def input_guest(pid, *arguments):
                    return sp.run([adapter.wine, str(DOC.parent / "PmInput.exe"), str(pid), *arguments],
                                  env=env, text=True, capture_output=True, timeout=15)
            if args.trace:
                values = {"RelayInclude": (trace_options or {}).get("RelayInclude", RELAY)}
                if trace_options and "RelayFromInclude" in trace_options:
                    values["RelayFromInclude"] = trace_options["RelayFromInclude"]
                with (out / "relay-setup.log").open("wb") as stream:
                    for key, value in values.items():
                        register = [adapter.wine, "reg", "add", r"HKCU\Software\Wine\Debug", "/v", key,
                                    "/t", "REG_SZ", "/d", value, "/f"]
                        sp.run(register, env=env, cwd=work, stdout=stream, stderr=sp.STDOUT, check=True, timeout=35)
                sp.run([adapter.server, "-w"], env=env, check=True, timeout=30)
            config = prefix.parent / "config.json"
            overlay = args.overlay.resolve(strict=True) if args.overlay else adapter.engine / "overlay"
            report["actual_overlay"] = importlib.import_module("launch").read_hashes(overlay)
            compat = {name: str(adapter.engine / "compat" / name)
                      for name in ("glu32.dll", "wbemprox.dll", "msvcp140_atomic_wait.dll")}
            sidecars = {}
            if args.overlay:
                sidecars["original_sidecars"] = {
                    "opengl32.dll": identity["overlay_manifest"]["aarch64-windows/opengl32.dll"],
                }
            write(config, {"prefix": str(prefix), "home_drive": False, "runtime_app": str(adapter.runtime),
                           "runtime_cache": str(adapter.cache), "overlay": str(overlay),
                           "cadnativeui_release": str(adapter.engine / "cadnativeui"),
                           "shutdown_helper": str(adapter.engine / "compat/WpfShutdownProfiler.dll"),
                           "shutdown_helper_sha256": adapter.compat["WpfShutdownProfiler.dll"],
                           "menu_icons": False, "design_tables": {"enabled": False}, **sidecars, **compat})
            command = build_launcher(adapter.engine, prefix.parent, args.graphics, args.trace,
                                     (trace_options or {}).get("wine_debug", TRACE))
            proc = sp.Popen([*command, "--config", config, str(DOC)], cwd=prefix.parent, env=env,
                            stdout=sp.PIPE, stderr=sp.STDOUT)
            log = Transcript(out / "wine.log", keep)
            observer = threading.Thread(target=log.drain, args=(proc.stdout,), daemon=True)
            observer.start()
            mark = lambda phase: report["marks"].append(log.mark(phase))
            mark("launcher-started")
            bridge = None
            try:
                marker = prefix / importlib.import_module("launcher_runtime").SESSION_FILE
                wait_until(lambda: proc.poll() is not None or marker.is_file(), 90, "Launcher failed to publish a session")
                check(marker.is_file() and json.loads(marker.read_text())["owner"] == proc.pid,
                      "The PM probe did not find its owned CAD session")
                session = json.loads(marker.read_text())
                report["host_pid"] = session["pid"]
                bridge = qa.modules().Bridge([adapter.wine, str(DOC.parent / "SwBridge.exe")], env, work)
                wait_until(bridge.ready, 110, "CAD did not become ready")
                app = bridge.application
                def owned_doc():
                    part = app.get("ActiveDoc")
                    return part if part and part.call("GetPathName", timeout=15).casefold() == str(DOC).casefold() else None
                model = wait_until(owned_doc, 45, "CAD did not open the isolated control document")
                report["revision"] = app.call("RevisionNumber", timeout=10)
                inspect = None
                if args.host_capture:
                    from tools.compat_lab.capture import propertymanager

                    def inspect(windows):
                        try:
                            report["ui_capture"] = propertymanager(
                                out, args.host_capture.resolve(strict=True), session["pid"], input_guest,
                                windows["pid"], windows["frame"], report["revision"],
                                {"launcher_sha256": identity["launcher"],
                                 "package_version": identity["package_version"], "overlay": report["actual_overlay"],
                                 "graphics": args.graphics})
                        except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
                            report["ui_error"] = str(error)
                if exercise:
                    report["case"] = exercise(bridge, model, out, work, mark, session["pid"], adapter.wine, env)
                else:
                    report["case"] = scenario(bridge, model, out, work, mark, args.action, input_guest, inspect)
                if args.resource_monitor_stall:
                    report["resource_monitor"] = stall_owned_cad(session, proc, bridge, mark)
                title = model.call("GetTitle", timeout=10)
                # The command and its measurements are complete. Drop private COM references
                # to views, documents and properties before asking the application to close.
                bridge.release()
                mark("objects-released")
                app.call("CloseDoc", title, timeout=12)
                mark("document-closed")
                report["status"] = "FAILED" if "ui_error" in report else "PASSED"
            finally:
                report["exit"] = close_owned_launcher(proc, bridge, mark=mark)
                mark("launcher-ended")
                observer.join(timeout=8)
                report["log_lines"] = log.lines
                report["discarded_matches"] = log.omitted
                if "resource_monitor" in report:
                    resource_monitor_result(report, log.path)
                    if report["resource_monitor"]["status"] != "PARTIAL":
                        report["status"] = "FAILED"
                if report["exit"] != 0 or log.omitted or "closed its window but did not quit" in log.path.read_text(errors="replace"):
                    report["status"] = "FAILED"
    except (OSError, ValueError, RuntimeError, sp.SubprocessError, bridge_error()) as error:
        report["error"] = str(error)
        report["status"] = "FAILED"
    finally:
        report["source_intact"] = sha(fixture) == original
        if not report["source_intact"]:
            report["status"] = "FAILED"
        if "ui_capture" in report:
            observation = report.pop("ui_capture")
            observation["functional_status"] = report["status"]
            write(out / "capture.json", observation)
            report["ui_capture"] = "capture.json"
        write(out / report_name, report)
    print(json.dumps({key: report[key] for key in ("status", "exit", "case", "error", "ui_error", "log_lines") if key in report}))
    return 0 if report["status"] == "PASSED" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("lab", "runtime", "out"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--qa-checkout", type=Path, default=ROOT)
    parser.add_argument("--app", type=Path, default=Path("/Applications/SOLIDWORKS 2025.app"))
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--host-capture", type=Path, help="Record independent compositor evidence with ReplayHost")
    parser.add_argument("--pe-compiler", type=Path, help="Build and use the existing Wine SendInput helper")
    parser.add_argument("--action", choices=("accept","cancel"), default="accept")
    parser.add_argument("--graphics", choices=("maximum","balanced","compatible"), default="maximum")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--resource-monitor-stall", action="store_true",
                        help="Briefly stop and resume the owned CAD process to exercise the ghost window")
    args = parser.parse_args()
    if args.host_capture and not args.pe_compiler:
        parser.error("--host-capture requires --pe-compiler for the paired Win32 observation")
    if args.resource_monitor_stall and not args.trace:
        parser.error("--resource-monitor-stall requires --trace")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
