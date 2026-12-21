"""Replay SP5 PropertyManager on an isolated part and measure the actual 2x compositor image."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import time

from . import explorer as lab
from .capture import retina_frame, sha
from .visual import frame_image

# SP5 command IDs and controls. Closing a section can leave another expanded.
CASES = {
    73: ("CircularPattern", (53404, 53404, 3963, 46469, 53422, 46471, 46470, 53422, 3714, 3714)),
    18: ("LinearPattern", (53400, 53400, 45974, 45972, 3714, 3714)),
    83: ("Mirror", (53403, 53403, 53406, 5542, 5542, 53406)),
    9: ("Fillet", (53400, 53400, 5151, 5151)),
    8: ("ExtrudedBossBase", (53400, 53400, 53421, 53421, 2593, 2593)),
}
TOGGLES = {2, 3, 4, 9}  # Win32 Button styles with check/radio glyphs


def buttons(rows):
    live = {r["hwnd"]: r for r in rows if r.get("kind") == "window" and r["visible"]}
    found = {}
    for r in live.values():
        grandparent = live.get(live.get(r["parent"], {}).get("parent"), {})
        if r["class"] != "Button" or grandparent.get("label") != "dvePage ScrollView":
            continue
        if r["style"] & 15 not in TOGGLES and not (r["style"] & 15 == 11 and r["exstyle"] & 32):
            continue
        if r["id"] in found:
            raise ValueError(f"Ambiguous live control {r['id']}")
        found[r["id"]] = r
    return found


def contrast(image, box):
    """Count contrasting pixels against the dominant shade. A border alone cannot prove text."""
    levels = image.crop(box).convert("L").histogram()
    base = max(range(256), key=levels.__getitem__)
    return sum(count for level, count in enumerate(levels) if abs(level - base) >= 26)


def inspect(rows, frame, image):
    roots = [r for r in rows if r.get("kind") == "window" and r["hwnd"] == frame.get("guest_hwnd")
             and r["visible"] and not r["parent"]]
    if (frame.get("status") != "OBSERVED" or len(roots) != 1 or frame.get("guest_dpi") != 192
            or not retina_frame(image.size, frame["window"]["bounds"], dpi=roots[0]["dpi"])):
        raise ValueError("Missing or ambiguous 192 DPI / 2x frame")
    left, top, right, bottom = roots[0]["rect"]
    # Pixel crops require exact alignment. Never infer a scale from a decoration mismatch.
    if image.size != (right-left, bottom-top) or tuple(frame["pixels"]) != image.size:
        raise ValueError("Cannot map native pixels to Win32 control rectangles")
    controls = {}
    for ident, r in buttons(rows).items():
        x, y, x2, y2 = [v - (left if i % 2 == 0 else top) for i, v in enumerate(r["rect"])]
        toggle = r["style"] & 15 in TOGGLES
        state = {"type": "toggle" if toggle else "section", "rect": [x, y, x2, y2],
                 "enabled": bool(r["enabled"]), "hit": r["hwnd"] == r["hit"], "checked": r.get("checked")}
        if not (0 <= x < x2 <= image.width and 0 <= y < y2 <= image.height and r["clip"] == r["rect"]):
            state["status"] = "CLIPPED"
        elif min(x2-x, y2-y) < 10:
            state["status"] = "EMPTY"
        else:
            if toggle:
                state["glyph_pixels"] = contrast(image, (x, y, min(x+26, x2), y2))
                # The small square to the left of a section can lose the
                # middle of both vertical strokes after a layout change.
                if (x2-x, y2-y) == (24, 24) and r["enabled"] and r["style"] & 15 in (2, 3):
                    state["edge_rows"] = sum(contrast(image, (x, row, x2, row+1)) >= 2
                                             for row in range(y+2, y2-2))
            if r["label"].strip():
                start, end = (x+30, x2) if toggle else (x+2, x2-26)
                state["text_pixels"] = contrast(image, (start, y+2, end, y2-2)) if start < end else 0
            if state.get("text_pixels", 20) < 20 or state.get("glyph_pixels", 10) < 10:
                state["status"] = "BLANK"
            elif state.get("edge_rows", 20) < 18:
                state["status"] = "PARTIAL"
            elif state["enabled"] and not state["hit"]:
                state["status"] = "OBSCURED"
            else:
                state["status"] = "DRAWN"
        controls[ident] = state
    if not controls:
        raise ValueError("No visible PropertyManager controls")
    return controls


def verify_click(before, after, ident, first, second):
    from PIL import ImageChops
    old, new = before[ident], after.get(ident)
    if (not new or old["status"] != "DRAWN" or new["status"] != "DRAWN" or not old["enabled"]
            or not old["hit"] or first.size != second.size):
        raise ValueError(f"Cannot verify click on {ident}")
    x, y, x2, y2 = old["rect"]
    if old["type"] == "section":
        # The arrow and hover color alone do not count as a section layout change.
        layout = lambda controls: {k: v["rect"] for k, v in controls.items()}
        changed = layout(before) != layout(after)
        region = (x, y2+2, x2, min(y2+500, first.height))
    else:
        changed = {old["checked"], new["checked"]} == {0, 1}
        region = (x+3, y+3, min(x2-3, x+23), min(y2-3, y+23))
    if region[1] >= region[3]:
        raise ValueError("Target extends beyond the captured frame")
    diff = ImageChops.difference(first.crop(region), second.crop(region)).convert("L")
    changed_pixels = sum(diff.histogram()[26:])
    return {"id": ident, "changed": changed, "changed_pixels": changed_pixels,
            "passed": changed and changed_pixels >= (32 if old["type"] == "section" else 6)}


def read_observation(out, name):
    paths = [out / (name + suffix) for suffix in ("-frame.json", ".jsonl", ".png")]
    for path, limit in zip(paths, (16384, 8 << 20, 64 << 20)):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise ValueError(f"Missing or oversized evidence for {name}")
    frame = json.loads(paths[0].read_text())
    if frame.get("file") != name + ".png":
        raise ValueError("Frame file does not match the recorded operation")
    image = frame_image(out, frame)
    with paths[1].open() as stream:
        rows = [json.loads(line) for line in stream]
    if (not rows or rows[-1].get("kind") != "complete" or rows[-1].get("truncated") != 0
            or rows[-1]["windows"] != sum(r["kind"] == "window" for r in rows)):
        raise ValueError("Incomplete observation")
    return inspect(rows, frame, image), image


def summarize(out):
    """Recheck saved pixel evidence, including recordings made before this detector."""
    from .wine_doctor import read
    session = read(out / "session.json")
    history = out / "interactions.json"
    commands = read(history)["commands"] if history.exists() else []
    records = {entry["id"]: entry for entry in commands}
    if len(records) != len(commands) or not set(records).issubset(CASES):
        raise ValueError("Unexpected or duplicate command")
    result = []
    for cmd, (name, plan) in CASES.items():
        if cmd not in records and not (out / f"pm{cmd}-frame.json").exists():
            continue
        clicks = records.get(cmd, {}).get("clicks", [])
        if len(clicks) > 24:
            raise ValueError("Unexpected number of clicks")
        errors, verified, previous, prior = [], 0, None, None
        for n in range(len(clicks)+1):
            label = f"pm{cmd}" + (f"-{n}" if n else "")
            states, image = read_observation(out, label)
            for ident, control in states.items():
                if control["status"] != "DRAWN":
                    errors.append({"frame": n, "control": ident, "status": control["status"]})
            if n:
                ident = clicks[n-1]["id"]
                if ident in previous and ident in states:
                    try:
                        verified += int(verify_click(previous, states, ident, prior, image)["passed"])
                    except ValueError:
                        pass
            previous, prior = states, image
        complete = tuple(c["id"] for c in clicks) == plan and session.get("source_intact") is True
        result.append({"command": name, "frames": len(clicks)+1, "verified": verified, "clicks": len(clicks),
                       "ms": records.get(cmd, {}).get("run_command_ms"), "errors": errors,
                       "status": "FAILED" if errors or verified != len(clicks) else
                       "PASSED" if complete and session.get("status") == "PASSED" else "INCONCLUSIVE"})
    if not result:
        raise ValueError("No PropertyManager observations")
    return {"exit": session.get("exit"), "commands": result,
            "version": session["identity"]["package_version"], "revision": session["revision"]}


def capture(tool, pid, out, name, rows, expected, target=None):
    native = lab.cocoa_observation(tool, pid, out / (name + ".json"))
    frame = lab.record_frame(tool, pid, out / (name + ".png"), target, rows=rows, native=native)
    lab.write(out / (name + "-frame.json"), frame)
    if frame.get("status") != "OBSERVED" or expected != frame.get("guest_hwnd"):
        raise ValueError(f"{name} requires the exact 192 DPI / 2x window")
    return frame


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
        initial = lab.snapshot(wine, env, pid, out / "before.jsonl")
        root = next(r for r in initial if r.get("hwnd") == frame and r["kind"] == "window")
        x, y, x2, y2 = root["rect"]
        if x2-x < 2400 or y2-y < 1800:
            # Ask Wine to recompute the work area on a fresh maximize transition.
            if root.get("maximized"):
                bridge.request("window_command", 8, hwnd=frame, action="restore")
                time.sleep(.5)
            bridge.request("window_command", 8, hwnd=frame, action="maximize")
            time.sleep(.6)
            initial = lab.snapshot(wine, env, pid, out / "maximized.jsonl")
        capture(args.host, host_pid, out, "part", initial, frame)
        report = {"fixture": sha(work / "Control.SLDPRT"), "commands": [], "failures": []}

        def snap(name, ident):
            state = lab.running(app)
            if not state["active"] or state["id"] != ident:
                raise ValueError(f"Unexpected active operation during {name}")
            rows = lab.snapshot(wine, env, pid, out / (name + ".jsonl"))
            info = capture(args.host, host_pid, out, name, rows, frame)
            image = frame_image(out, info)
            items = inspect(rows, info, image)
            lab.write(out / (name + "-controls.json"), items)
            for key, item in items.items():
                if item["status"] != "DRAWN":
                    report["failures"].append([name, key, item["status"]])
            return buttons(rows), items, image

        for cmd in args.commands:
            title, actions = CASES[cmd]
            if cmd == 8:
                helper["make_sketch"](model)
            else:
                model.call("ClearSelection2", True, timeout=8)
            start = time.monotonic()
            if not app.call("RunCommand", cmd, "", timeout=20):
                raise ValueError(f"{title} refused")
            entry = {"command": title, "id": cmd, "run_command_ms": round((time.monotonic()-start)*1000, 2),
                     "clicks": []}
            report["commands"].append(entry)
            mark(f"opened-{cmd}")
            try:
                helper["wait_until"](lambda: lab.running(app)["active"], 10, "No active operation")
                time.sleep(.65)
                targets, before, image = snap(f"pm{cmd}", cmd)
                entry["initial_controls"] = len(before)
                for n, ident in enumerate(actions, 1):
                    target = targets.get(ident)
                    if (not target or not before[ident]["enabled"] or not before[ident]["hit"] or
                            before[ident]["status"] != "DRAWN" or lab.running(app)["id"] != cmd):
                        report["failures"].append([cmd, ident, "NOT_ACTIONABLE"])
                        break
                    sp.run([wine, str(lab.WORK / "PmInput.exe"), str(pid), "press", str(target["hwnd"]),
                            str(ident)], timeout=8, env=env, check=True)
                    time.sleep(.28)
                    targets, after, new_image = snap(f"pm{cmd}-{n}", cmd)
                    click = verify_click(before, after, ident, image, new_image)
                    entry["clicks"].append(click)
                    if not click["passed"]:
                        report["failures"].append([cmd, ident, "NO_VERIFIED_CHANGE"])
                    before, image = after, new_image
            finally:
                lab.write(out / "interactions.json", report)
                state = lab.running(app)
                if state["active"] and state["id"] == cmd:
                    if not app.call("RunCommand", -1, "", timeout=15):
                        raise ValueError(f"Cannot cancel {title}")
                    helper["wait_until"](lambda: not lab.running(app)["active"], 12, "Cancel timed out")
            if lab.document_metrics(model) != baseline:
                raise ValueError(f"{title} changed the part despite Cancel")
            mark(f"cancelled-{cmd}")
        if report["failures"]:
            raise ValueError("Missing or unverifiable PropertyManager controls. See interactions.json")
        return {"commands": len(report["commands"]), "verified_clicks": sum(
            len(entry["clicks"]) for entry in report["commands"]), "guest_pid": pid, **baseline}
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lab", "app", "runtime", "observer", "input", "host", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--commands", nargs="+", type=int, choices=CASES, default=list(CASES))
    args = parser.parse_args()
    if len(set(args.commands)) != len(args.commands) or (8 in args.commands and args.commands[-1] != 8):
        parser.error("Use each command once, with the sketch-based operation last")
    helper = runpy.run_path(str(lab.LAB / "run_pm_api_trace.py"))
    settings = argparse.Namespace(**vars(args), trace=False, graphics="maximum", action="cancel",
                                  pe_compiler=None, qa_checkout=lab.ROOT, overlay=None,
                                  host_capture=None, resource_monitor_stall=False)
    return helper["run"](settings, exercise=exercise(args, helper), report_name="session.json")


if __name__ == "__main__":
    raise SystemExit(main())
