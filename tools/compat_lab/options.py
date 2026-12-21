"""Check the SP5 Options sheet and a cancelled close on a disposable dirty part."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import runpy
import shutil
import subprocess as sp
import time

from . import explorer as lab
from .propertymanager import capture

PAGES = ("General", "MBD", "Drawings", "Display Style")


def layout(rows, hwnd, title):
    dialog, = [r for r in rows if r.get("kind") == "window" and r["hwnd"] == hwnd and r["visible"]]
    if dialog["dpi"] != 192 or dialog["class"] != "#32770" or not dialog["label"].endswith(" - " + title):
        raise ValueError(f"{title} did not become active in Retina")
    children = [r for r in rows if r.get("visible") and r["parent"] == hwnd]
    page, = [r for r in children if r["class"] == "#32770"]
    items = [r for r in rows if r.get("visible") and r["parent"] == page["hwnd"]]
    if not items or not {80, 1849, 1904}.issubset({r["id"] for r in children}):
        raise ValueError("Missing sheet or page controls")
    expected = {"General": {2788, 53680, 4792}, "Drawings": {15414}}.get(title, set())
    missing = expected - {r["id"] for r in items}
    cropped = [r["id"] for r in items if r["rect"] != r["clip"] or r["rect"][0] >= r["rect"][2]
               or r["rect"][1] >= r["rect"][3]]
    return {"title": title, "controls": len(items), "cropped": cropped, "missing": sorted(missing)}


def exercise(args, helper):
    def run(bridge, model, out, work, mark, host_pid, wine, env):
        app = bridge.application
        guest = bridge.request("windows", 8, children=False)
        pid, frame = guest["pid"], guest["frame"]
        if not pid or not frame or app.call("RevisionNumber", timeout=8) != "33.5.0":
            raise ValueError("Requires a live SOLIDWORKS 2025 SP5 frame")
        helper["wait_until"](lambda: lab.document_metrics(model)["volume"] > 0, 25, "Part has no solid")
        baseline = lab.document_metrics(model)
        shutil.copyfile(args.observer.resolve(strict=True), work / "Observer.exe")
        shutil.copyfile(args.input.resolve(strict=True), work / "PmInput.exe")

        def snapshot(name):
            return lab.snapshot(wine, env, pid, out / (name + ".jsonl"))

        def modal(name, before):
            def find():
                rows = snapshot(name)
                new = lab.visible_owned(rows) - lab.visible_owned(before)
                dialogs = [r for r in rows if r.get("kind") == "window" and r["hwnd"] in new
                           and r["class"] == "#32770" and r["pid"] == pid]
                if len(dialogs) == 1:
                    return dialogs[0]["hwnd"], rows
                time.sleep(.25)
            return helper["wait_until"](find, 12, "No unique modal window")

        def project(name, before, rows, hwnd):
            native = lab.cocoa_observation(args.host, host_pid, out / (name + ".json"))
            target = lab.panel_target(before, rows, native)
            if target is None:
                raise ValueError(f"Ambiguous {name} panel")
            info = lab.record_frame(args.host, host_pid, out / (name + ".png"), target, rows=rows, native=native)
            lab.write(out / (name + "-frame.json"), info)
            if info.get("status") != "OBSERVED" or info["guest_hwnd"] != hwnd:
                raise ValueError(f"Incorrect panel or scale for {name}")

        initial = snapshot("before")
        capture(args.host, host_pid, out, "part", initial, frame)
        pages = []
        with ThreadPoolExecutor(1) as pool:
            mark("options-request")
            pending = pool.submit(app.call, "RunCommand", 342, "", timeout=45)
            time.sleep(1)
            hwnd, rows = modal("options", initial)

            def send(action):
                sp.run([wine, str(lab.WORK / "PmInput.exe"), str(pid), "options", str(hwnd), action],
                       env=env, timeout=8, check=True)

            try:
                for index, title in enumerate(PAGES):
                    name = f"page{index}" if index else "options"
                    if index:
                        send("down")
                        time.sleep(.4)
                        rows = snapshot(name)
                    pages.append(layout(rows, hwnd, title))
                    lab.write(out / "layout.json", pages)
                    project(name, initial, rows, hwnd)
            finally:
                send("cancel")
            pending.result(timeout=12)
        time.sleep(.6)
        closed = snapshot("closed")
        if hwnd in lab.visible_owned(closed):
            raise ValueError("Options remained visible after Cancel")
        mark("options-dismissed")
        path = model.call("GetPathName", timeout=8)
        if path.casefold() != str(lab.WORK / "Control.SLDPRT").casefold():
            raise ValueError("Unexpected document")
        model.call("SetSaveFlag", timeout=8)
        if not model.call("GetSaveFlag", timeout=8):
            raise ValueError("No dirty flag")
        bridge.request("window_command", 8, hwnd=frame, action="close")
        time.sleep(.75)
        prompt, rows = modal("prompt", closed)
        cancel, = [r for r in rows if r.get("visible") and r["enabled"] and r["parent"] == prompt
                   and r["class"] == "Button" and r["id"] == 2 and r["label"].replace("&", "").strip() == "Cancel"]
        try:
            project("prompt", closed, rows, prompt)
        finally:
            bridge.request("window_command", 8, hwnd=prompt, action="click", control_id=cancel["id"])
        helper["wait_until"](lambda: bridge.request("windows", 8, children=False).get("frame_enabled"),
                             15, "Frame stayed disabled after Cancel")
        restored = snapshot("restored")
        capture(args.host, host_pid, out, "restored", restored, frame)
        if (prompt in lab.visible_owned(restored) or not model.call("GetSaveFlag", timeout=8)
                or model.call("GetPathName", timeout=8) != path or lab.document_metrics(model) != baseline):
            raise ValueError("Cancelled exit did not preserve the dirty part")
        saved, errors, warnings = model.call("Save3", 1, None, None, timeout=30)
        if not saved or errors:
            raise ValueError(f"Save3 failed on the private copy ({errors}, {warnings})")
        mark("cancelled-and-saved")
        if any(page["cropped"] or page["missing"] for page in pages):
            raise ValueError("Incomplete page layout. See layout.json")
        return {"pages": pages, "cancelled_close": True, "saved_clone": True, "warnings": warnings, **baseline}
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lab", "app", "runtime", "observer", "input", "host", "out"):
        parser.add_argument("--" + name, type=lab.Path, required=True)
    args = parser.parse_args()
    helper = runpy.run_path(str(lab.LAB / "run_pm_api_trace.py"))
    settings = argparse.Namespace(**vars(args), trace=False, graphics="maximum", action="cancel",
                                  pe_compiler=None, qa_checkout=lab.ROOT, overlay=None,
                                  host_capture=None, resource_monitor_stall=False)
    return helper["run"](settings, exercise=exercise(args, helper), report_name="session.json")


if __name__ == "__main__":
    raise SystemExit(main())
