"""Exit-hang regression: N independent launch -> part -> quit cycles in Autonomous QA prefix clones.

Each cycle starts SOLIDWORKS from a fresh APFS clone of the QA seed, opens the control part, closes it and
quits with ISldWorks::ExitApp (run_pm_api_trace.py does the launch and judges the exit: a launcher that had to
be killed or a log with "closed its window but did not quit" fails the cycle).  Every --cancel-every-th cycle
first makes the part dirty, closes the frame as a user would, presses Cancel in "Save changes?", checks that
the document survived and that the bridge takes up SOLIDWORKS again, then quits as above.

With --bridge the cycles run a clone of --app whose cadnativeui_bridge.exe is replaced (the manifest checksum
follows), and the bridge writes its lifecycle marks (CADNATIVEUI_LIFECYCLE=1) to bridge.log in each cycle.
The installed application and the user's prefixes are never written.

  python3 run_exit_cycles.py --lab LAB --runtime MetalSharp-Wine.app --out DIR [--bridge EXE] [--cycles 20]
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
HELPER_POPEN = 'cwd=prefix / "drive_c", stdout=sp.PIPE, stderr=sp.DEVNULL, text=True)'
FOLLOW = "threading.Thread(target=steps.follow, args=(helper.stdout,), daemon=True).start()"
RELEASE_QA_REFS = False
MARKS = ("COMMAND_PRE", "DestroyNotify", "UNADVISE_END", "RELEASE_END")


def bridge_summary(log):
    """Counts of the lifecycle marks and of calls the bridge started after DestroyNotify outside an event."""
    counts = dict.fromkeys(MARKS, 0)
    late_calls = events = 0
    if not log.is_file():
        return {"present": False}
    for line in log.read_text(errors="replace").splitlines():
        if not line.startswith("DIAG "):
            continue
        kind = line.split()[2]
        if kind in counts:
            counts[kind] += 1
        if kind == "EVENT_BEGIN":
            events += 1
        elif kind == "EVENT_END":
            events -= 1
        elif kind == "COM_BEGIN" and "closing=1" in line and not events:
            late_calls += 1
    return {"present": True, **counts, "calls_after_destroy": late_calls}


def candidate_app(app, bridge, temp):
    copy = Path(temp) / app.name
    sp.run(["/bin/cp", "-cR", app, copy], check=True, timeout=120)
    native = copy / "Contents/Resources/engine/cadnativeui"
    shutil.copyfile(bridge, native / "cadnativeui_bridge.exe")
    manifest = native / "runtime-manifest.json"
    data = json.loads(manifest.read_text())
    data["bridge_sha256"] = hashlib.sha256(bridge.read_bytes()).hexdigest()
    manifest.write_text(json.dumps(data, indent=2) + "\n")
    return copy, data["bridge_sha256"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--app", type=Path, default=Path("/Applications/SOLIDWORKS 2025.app"))
    parser.add_argument("--bridge", type=Path, help="cadnativeui_bridge.exe to test in a clone of --app")
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--quit", choices=("plain", "close"), default="close",
                        help="close: the frame is closed as by the user; plain: CloseDoc and ISldWorks::ExitApp")
    parser.add_argument("--no-native-menu", action="store_true",
                        help="Diagnosis: SOLIDWORKS without the WineMac native menu (the bridge still runs)")
    parser.add_argument("--no-bridge", action="store_true",
                        help="Diagnosis: the launcher publishes its session but starts no CADNativeUI bridge "
                             "(implies --no-native-menu; no closed-window watchdog either)")
    parser.add_argument("--release-qa-refs", action="store_true",
                        help="Diagnosis: the QA COM client lets go of every SOLIDWORKS reference (disconnect) "
                             "after CloseDoc and before the frame is closed")
    parser.add_argument("--no-realview", action="store_true",
                        help="Diagnosis: the bridge does not turn RealView on for the documents")
    parser.add_argument("--cancel-every", type=int, default=4, help="0: no cancelled quits")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sys.argv = [sys.argv[0]]
    helper = runpy.run_path(str(HERE / "run_pm_api_trace.py"))
    global RELEASE_QA_REFS
    RELEASE_QA_REFS = args.release_qa_refs
    state = {"log": None, "no_native_menu": args.no_native_menu or args.no_bridge, "no_bridge": args.no_bridge,
             "no_realview": args.no_realview}
    original_build = helper["build_launcher"]

    def build_launcher(engine, temp, graphics, trace, wine_debug=helper["TRACE"]):
        command = original_build(engine, temp, graphics, trace, wine_debug)
        if state["log"] or state["no_native_menu"] or state["no_realview"]:
            path = Path(command[2])
            text = path.read_text()
            helper["check"](text.count(HELPER_POPEN) == 1, "The launcher no longer starts the bridge as expected")
            anchor = "                process_env = env.copy()"
            if state["log"]:
                text = text.replace(anchor, anchor + "\n                process_env['CADNATIVEUI_LIFECYCLE'] = '1'")
                text = text.replace(HELPER_POPEN, 'cwd=prefix / "drive_c", stdout=sp.PIPE, text=True, '
                                    f'stderr=open({str(state["log"])!r}, "ab", buffering=0))')
            if state.get("no_native_menu"):
                menu = 'CADNATIVEUI_MAC_COMMIT="1")'
                helper["check"](text.count(menu) == 1, "The launcher no longer turns the native menu on as expected")
                text = text.replace(menu, menu + "\n                    process_env.pop('CADNATIVEUI_NATIVE_MENU', None)")
            if state.get("no_realview"):
                realview = 'process_env["CADNATIVEUI_REALVIEW"] = "1"'
                helper["check"](text.count(realview) == 1, "The launcher no longer turns RealView on as expected")
                text = text.replace(realview, "pass")
            if state.get("no_bridge"):
                start = 'helper = sp.Popen([wine, fr"C:\\{bridge_dir.name}\\{bridge.name}"]'
                begin = text.index(start)
                end = text.index(FOLLOW, begin) + len(FOLLOW)
                text = text[:begin] + "helper = None" + text[end:]
            path.write_text(text)
        return command

    helper["run"].__globals__["build_launcher"] = build_launcher  # run_path() returned a copy of the globals
    summary = {"cycles": [], "bridge": None, "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with tempfile.TemporaryDirectory(prefix="exit-cycles-app-") as temp:
        app = args.app
        if args.bridge:
            app, summary["bridge"] = candidate_app(args.app.resolve(strict=True), args.bridge.resolve(strict=True), temp)
        for number in range(1, args.cycles + 1):
            kind = "cancel" if args.cancel_every and number % args.cancel_every == 1 % args.cancel_every else args.quit
            folder = out / f"cycle-{number:02d}-{kind}"
            state["log"] = folder.with_suffix(".bridge.log") if args.bridge else None
            run_args = argparse.Namespace(lab=args.lab, runtime=args.runtime, app=app, out=folder, qa_checkout=ROOT,
                                          pe_compiler=None, trace=False, graphics="maximum", action="accept",
                                          overlay=None, resource_monitor_stall=False, host_capture=None)
            started = time.monotonic()
            helper["run"](run_args, exercise={"cancel": cancel, "plain": plain, "close": close}[kind],
                                 report_name="session.json")
            report = json.loads((folder / "session.json").read_text())
            if kind == "close" and report.get("error") == "quit by closing the frame":
                report["error"] = None
                report["status"] = "PASSED" if report.get("exit") == 0 else "FAILED"
            entry = {"cycle": number, "kind": kind, "status": report.get("status"), "exit": report.get("exit"),
                     "seconds": round(time.monotonic() - started), "error": report.get("error")}
            wine_log = folder / "wine.log"
            entry["hang"] = (entry["exit"] is None or entry["exit"] < 0 or (wine_log.is_file() and
                             "closed its window but did not quit" in wine_log.read_text(errors="replace")))
            if state["log"]:
                log = state["log"]
                if log.is_file():
                    shutil.move(log, folder / "bridge.log")
                entry["bridge"] = bridge_summary(folder / "bridge.log")
            summary["cycles"].append(entry)
            print(json.dumps(entry), flush=True)
            (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    passed = sum(c["status"] == "PASSED" for c in summary["cycles"])
    summary["result"] = {"passed": passed, "cycles": args.cycles,
                         "hangs": sum(c["hang"] for c in summary["cycles"]),
                         "nonzero_exit": sum(c["exit"] not in (0, None) for c in summary["cycles"]),
                         "cancel_failed": sum(c["kind"] == "cancel" and c["error"] is not None for c in summary["cycles"])}
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary["result"]))
    return 0 if not summary["result"]["hangs"] and not summary["result"]["cancel_failed"] else 1


def close(bridge, model, out, work, mark, host_pid, wine, env):
    """Close the part, then the frame as the user does (WM_CLOSE, the path of Cmd+Q), and wait for the end.
    run_pm_api_trace.py's own CloseDoc then fails on purpose: the cycle is judged by the launcher's exit."""
    app = bridge.application
    app.call("CloseDoc", model.call("GetTitle", timeout=10), timeout=12)
    mark("document-closed-by-cycle")
    if RELEASE_QA_REFS:
        bridge.request("disconnect", 30)  # window requests below need no COM
        mark("qa-refs-released")
    state = bridge.request("windows", 10, children=False)
    bridge.request("window_command", 10, hwnd=state["frame"], action="close")
    mark("frame-closed")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if not bridge.request("windows", 5, children=False).get("frame"):
                break
        except Exception:  # SOLIDWORKS is gone and with it the QA bridge's server
            break
        time.sleep(.5)
    mark("frame-gone")
    raise RuntimeError("quit by closing the frame")


def plain(bridge, model, out, work, mark, host_pid, wine, env):
    mark("plain")
    return {"scenario": "close_and_exit_app"}


CANCEL_TEXT = {"cancel", "отмена", "скасувати"}


def cancel(bridge, model, out, work, mark, host_pid, wine, env):
    """Dirty part, close the frame as a user, Cancel in "Save changes?", check the part survived, save it."""
    path = model.call("GetPathName", timeout=10)
    model.call("SetSaveFlag", timeout=10)
    if not model.call("GetSaveFlag", timeout=10):
        raise RuntimeError("The test document did not become dirty")
    state = bridge.request("windows", 10, children=True)
    frame, pid = state.get("frame"), state.get("pid")
    if not frame or not pid:
        raise RuntimeError("The isolated frame is unavailable")
    mark("cancel-before-close")
    bridge.request("window_command", 10, hwnd=frame, action="close")
    deadline, found, seen = time.monotonic() + 35, None, []
    while time.monotonic() < deadline and not found:
        state = bridge.request("windows", 10, children=True)
        dialogs = [w for w in state.get("windows", []) if w.get("pid") == pid and w.get("visible")
                   and w.get("hwnd") != frame and w.get("dialog")]
        seen = dialogs or seen
        for window in dialogs:
            for control in window.get("controls", []):
                if (control.get("visible") and control.get("enabled")
                        and control.get("text", "").replace("&", "").strip().casefold() in CANCEL_TEXT):
                    found = (window, control)
        time.sleep(.25)
    (out / "cancel-dialogs.json").write_text(json.dumps(seen, ensure_ascii=False, indent=2) + "\n")
    if not found:
        raise RuntimeError("No Save changes dialog with a Cancel button appeared")
    window, control = found
    mark("cancel-dialog-observed")
    bridge.request("window_command", 10, hwnd=window["hwnd"], action="click", control_id=control.get("id"))
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        state = bridge.request("windows", 10, children=False)
        if state.get("frame_enabled") and not any(w.get("hwnd") == window["hwnd"] and w.get("visible")
                                                  for w in state.get("windows", [])):
            break
        time.sleep(.25)
    else:
        raise RuntimeError("The Save changes dialog did not close or the frame stays disabled")
    mark("cancel-dialog-dismissed")
    if model.call("GetPathName", timeout=10).casefold() != path.casefold() or not model.call("GetSaveFlag", timeout=10):
        raise RuntimeError("The dirty document did not survive the cancelled quit")
    time.sleep(20)  # the bridge takes SOLIDWORKS up again after 15 s of a window that answers
    saved, errors, warnings = model.call("Save3", 1, None, None, timeout=30)
    if not saved or errors:
        raise RuntimeError(f"Saving the disposable test copy failed: {errors}, {warnings}")
    mark("cancel-document-saved")
    return {"scenario": "cancel_exit", "dialog": window.get("text"), "button": control.get("text"),
            "dirty_document_survived": True}


if __name__ == "__main__":
    raise SystemExit(main())
