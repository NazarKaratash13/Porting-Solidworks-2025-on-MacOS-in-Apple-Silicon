"""Task 03 regression: PropertyManager and Mass Properties check boxes must leave pixels in their window.

SOLIDWORKS releases a check box's BeginPaint DC from the parent dialog while comctl32 draws the box
(DrawThemeParentBackground -> WM_PRINTCLIENT -> slduiu.dll ReleaseDC(<dialog>, <box DC>)).  Stock Wine
then disables the DC and the box and its caption never appear although the HWND is visible
(MISSING_RENDER).  win32u-solidworks-releasedc.patch keeps the DC with its owner under
CADNATIVEUI_SW_COMPAT=1.

The probe (paint_probe.c + paint_probe_hook.c) runs inside SOLIDWORKS: it repaints every visible check
box / radio button below a window and counts pixels that differ clearly from the control's dominant
colour ("ink").  A case passes when it found at least --min-boxes boxes and every one has ink.
Negative control: the same run with the installed application (stock release DC handling) must fail.

  python3 run_checkbox_paint.py --lab LAB --runtime MetalSharp-Wine.app --pe-compiler x86_64-w64-mingw32-gcc \
      --out DIR [--app CANDIDATE.app]
"""
import argparse
import json
from pathlib import Path
import subprocess as sp
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run_pm_api_trace as trace  # noqa: E402

MASS_PROPERTIES = 343  # swCommands_MassProperties
MIN_INK = 40


def build(compiler, work):
    flags = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror"]
    sp.run([compiler, *flags, "-shared", HERE / "paint_probe_hook.c", "-o", work / "PaintProbeHook.dll",
            "-luser32", "-lgdi32"], check=True, timeout=60)
    sp.run([compiler, *flags, "-municode", HERE / "paint_probe.c", "-o", work / "PaintProbe.exe", "-luser32"],
           check=True, timeout=60)


def probe(wine, env, work, hwnd, option=None):
    result = work / "paint-probe.txt"
    result.unlink(missing_ok=True)
    run = sp.run([wine, r"C:\QA-PM\PaintProbe.exe", str(hwnd), r"C:\QA-PM\PaintProbeHook.dll",
                  *([option] if option else [])], env=env, cwd=work, capture_output=True, text=True, timeout=60)
    trace.check(run.returncode == 0 and result.is_file(), f"paint probe failed: {run.stderr.strip()[-300:]}")
    boxes = []
    for line in result.read_text(encoding="utf-8-sig").splitlines():
        hwnd_text, ident, size, enabled, ink, text = line.split("\t", 5)
        boxes.append({"hwnd": hwnd_text, "id": int(ident), "size": size, "enabled": enabled == "1",
                      "ink": int(ink), "text": text})
    return boxes


def verdict(name, boxes, minimum):
    blank = [box for box in boxes if box["ink"] < MIN_INK]
    status = "PASSED" if len(boxes) >= minimum and not blank else "FAILED"
    return {"case": name, "status": status, "boxes": len(boxes), "blank": [box["text"] or box["id"] for box in blank],
            "details": boxes}


def exercise(args):
    def run(bridge, model, out, work, mark, pid, wine, env):
        app = bridge.application
        build(args.pe_compiler, work)
        trace.wait_until(lambda: trace.model_state(model)["volume"], 25, "Control part has no loaded solid")
        trace.make_sketch(model)
        trace.check(app.call("RunCommand", trace.BOSS, "", timeout=20), "SOLIDWORKS refused Boss-Extrude")
        trace.wait_until(lambda: trace.running(app)["active"], 12, "Boss-Extrude PropertyManager did not open")
        time.sleep(1.5)
        mark("boss-extrude")
        frame = bridge.request("windows", 10)["frame"]
        cases = [verdict("Boss-Extrude", probe(wine, env, work, frame, "pm"), args.min_boxes)]
        app.call("RunCommand", trace.CANCEL, "", timeout=60)
        trace.wait_until(lambda: not trace.running(app)["active"], 15, "PropertyManager did not close")
        # The new sketch leaves the part out of date; Mass Properties would ask "Rebuild this document?".
        model.call("ForceRebuild3", False, timeout=30)
        trace.check(app.call("RunCommand", MASS_PROPERTIES, "", timeout=20), "SOLIDWORKS refused Mass Properties")

        def dialog():
            tops = bridge.request("windows", 10)["windows"]
            return next((top["hwnd"] for top in tops if top["title"] == "Mass Properties"), None)
        hwnd = trace.wait_until(dialog, 20, "Mass Properties did not open")
        time.sleep(1.5)
        mark("mass-properties")
        cases.append(verdict("Mass Properties", probe(wine, env, work, hwnd, "close"), 3))
        trace.wait_until(lambda: not dialog(), 15, "Mass Properties did not close")
        (out / "checkbox-paint.json").write_text(json.dumps(cases, ensure_ascii=False, indent=2))
        print(json.dumps([{key: case[key] for key in ("case", "status", "boxes", "blank")} for case in cases],
                         ensure_ascii=False))
        trace.check(all(case["status"] == "PASSED" for case in cases), "check boxes without pixels")
        return [{key: case[key] for key in ("case", "status", "boxes")} for case in cases]
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for key in ("lab", "runtime", "out", "pe-compiler"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--qa-checkout", type=Path, default=trace.ROOT)
    parser.add_argument("--app", type=Path, default=Path("/Applications/SOLIDWORKS 2025.app"))
    parser.add_argument("--min-boxes", type=int, default=4, help="check boxes the Boss-Extrude page must show")
    args = parser.parse_args()
    args.overlay = None
    args.host_capture = None
    args.action = "accept"
    args.graphics = "maximum"
    args.trace = False
    args.resource_monitor_stall = False
    return trace.run(args, exercise=exercise(args), report_name="checkbox-paint-run.json")


if __name__ == "__main__":
    sys.exit(main())
