"""Discover live command states in a disposable SOLIDWORKS session."""
import argparse
from hashlib import sha256
from collections import Counter
import json
import math
from pathlib import Path, PureWindowsPath
import re
import runpy
import selectors
import shutil
import subprocess as sp
import time

from ..api_compat import trace
from .capture import png_pixels, retina_frame, sha

ROOT = Path(__file__).resolve().parents[2]
LAB = ROOT / "experiments/native-arm64-fex/ui-lab/CADNativeUI"
WORK = PureWindowsPath("C:/QA-PM")
APIS = tuple(f"{dll}!{name}" for dll, names in {
    "user32": ("GetWindowRect", "SetWindowPos", "UpdateLayeredWindow", "GetDpiForWindow",
               "SetWindowRgn", "GetClientRect", "InvalidateRect", "BeginPaint", "EndPaint", "GetDC", "GetWindowDC",
               "ReleaseDC"),
    "gdi32": ("CreateCompatibleDC", "DeleteObject", "BitBlt", "CreateCompatibleBitmap", "CreateDIBSection",
              "ExcludeClipRect", "SelectObject", "SaveDC", "RestoreDC"),
    "uxtheme": ("BufferedPaintSetAlpha", "BeginBufferedPaint", "EndBufferedPaint"),
    "dwmapi": ("DwmRegisterThumbnail",),
    "kernel32": ("GetProcAddress",),
    "ntdll": ("LdrGetProcedureAddress",),
    "opengl32": ("wglGetProcAddress",),
}.items() for name in names)
VIEWS = {"Front": 1, "Back": 2, "Left": 3, "Right": 4, "Top": 5, "Bottom": 6,
         "Isometric": 7, "Trimetric": 8, "Dimetric": 9}
MODES = {"Wireframe": 1, "HiddenLinesRemoved": 2, "HiddenLinesVisible": 3, "Shaded": 4, "ShadedWithEdges": 5}
PANELS = ("Measure", "MassProperties", "ViewOrientation")

CALLERS = ("sldworks.exe", "sldappu", "sldmfcu", "sldui", "sldrsu", "sldgsu", "sldrgl4u", "sldgridasu",
           "sldsflasu", "gabiswengine.exe", "sldprocmon.exe", "comctl32", "uxtheme", "gdiplus")


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def evidence_manifest(directory, edges):
    manifest = {}
    for edge in edges:
        name = edge["evidence"]
        if not isinstance(name, str) or not re.fullmatch(r"edge-[0-9]+", name):
            raise ValueError("Invalid Explorer evidence directory")
        folder = directory / name
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError(f"Missing Explorer evidence for {name}")
        files = ["before.jsonl", "after.jsonl", "winevents.jsonl"]
        if edge["status"].startswith("ANOMALY_"):
            files.append("replay.json")
        for key in ("cocoa", "frame"):
            metadata = edge.get(key) or {}
            if key == "frame" and metadata.get("status") != "OBSERVED":
                continue
            if not metadata:
                continue
            filename = metadata.get("file")
            if filename not in {"cocoa.json", "compositor.png"}:
                raise ValueError(f"Invalid Explorer {key} evidence filename")
            files.append(filename)
        for filename in files:
            path = folder / filename
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Missing Explorer evidence {name}/{filename}")
            digest = sha(path)
            if filename == "cocoa.json" and digest != edge["cocoa"]["sha256"]:
                raise ValueError(f"Changed Explorer Cocoa evidence for {name}")
            if filename == "compositor.png" and digest != edge["frame"]["sha256"]:
                raise ValueError(f"Changed Explorer frame evidence for {name}")
            manifest[f"{name}/{filename}"] = digest
    return manifest


def constants(library, name):
    rows = [kind for kind in library["types"] if kind["name"].casefold() == name.casefold()]
    if len(rows) != 1:
        raise ValueError(f"{name} must be present in one installed type description")
    return {entry["name"]: entry["value"] for entry in rows[0]["values"] if type(entry["value"]) is int}


def plan(commands, contexts, budget, focus=None):
    families = (("orientation", VIEWS), ("display", MODES), ("panel", PANELS))
    rows = {kind: [("swCommands_" + title, kind) for title in choices
                   if "swCommands_" + title in commands] for kind, choices in families}
    if focus:
        wanted = [(name, kind) for group in rows.values() for name, kind in group if name == focus]
        if len(wanted) != 1:
            raise ValueError("The requested command has no available local inspection rule")
        return [(contexts[0], *wanted[0])]
    return [(context, *names[index]) for index in range(max(map(len, rows.values())))
            for context in contexts for kind, names in rows.items()
            if index < len(names) and not (kind == "panel" and context == "sketch")][:budget]


def prop(obj, key):
    return obj.bridge.invoke(obj.handle, key, (), "get", 8)


def orientation(model):
    result = prop(prop(prop(model, "ActiveView"), "Orientation3"), "ArrayData")[:9]
    if len(result) != 9 or not all(math.isfinite(x) for x in result):
        raise ValueError("The current view did not produce a finite orientation matrix")
    return result


def near_matrix(a, b):
    return len(a) == len(b) == 9 and all(math.isclose(x, y, abs_tol=.002) for x, y in zip(a, b))


def document_metrics(model):
    mass = prop(model, "Extension").call("CreateMassProperty2", timeout=8)
    return {"volume": prop(mass, "Volume"), "bodies": len(model.call("GetBodies2", 0, False, timeout=8) or [])}


def running(app):
    fields = app.call("GetRunningCommandInfo", None, None, None, timeout=8)
    return {"id": fields[1], "title": fields[2], "active": bool(fields[3])}


def observer(wine, pid, *args):
    return [wine, str(WORK / "Observer.exe"), str(pid), *map(str, args)]


def snapshot(wine, env, pid, path):
    result = sp.run(observer(wine, pid, "snapshot"), env=env, capture_output=True, check=True, timeout=10)
    path.write_bytes(result.stdout)
    rows = [json.loads(row) for row in result.stdout.splitlines()]
    if (not rows or rows[-1].get("kind") != "complete" or rows[-1].get("truncated") != 0
            or rows[-1].get("windows") != sum(row["kind"] == "window" for row in rows)
            or rows[-1].get("menus") != sum(row["kind"] == "menu" for row in rows)):
        raise RuntimeError("The Win32 observation is incomplete")
    return rows


def visible_owned(rows):
    return {r["hwnd"] for r in rows if r["kind"] == "window" and not r["parent"] and r["visible"]}


def health(wine, env, pid, frame):
    samples = []
    for _ in range(2):
        try:
            result = sp.run(observer(wine, pid, "ping", frame), env=env, capture_output=True, check=True, timeout=5)
            samples.append(json.loads(result.stdout))
        except (sp.SubprocessError, ValueError):
            samples.append({"status": "UNAVAILABLE"})
        time.sleep(.25)
    return samples


def watch(wine, env, pid):
    proc = sp.Popen(observer(wine, pid, "watch", 1700), env=env, stdout=sp.PIPE, stderr=sp.DEVNULL)
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            if not selector.select(6):
                raise RuntimeError("The out-of-context WinEvent hook did not start")
            ready = proc.stdout.readline()
        return proc, ready
    except BaseException:
        proc.kill()
        proc.wait(timeout=5)
        raise


def finish_watch(proc, ready, path):
    try:
        remaining, _ = proc.communicate(timeout=6)
    except sp.TimeoutExpired:
        proc.kill()
        remaining, _ = proc.communicate(timeout=5)
    path.write_bytes(ready + remaining)


def panel_target(before, after, native):
    """Only capture a new dialog if both the HWND and its projection are unique."""
    from .explorer_evidence import projected_windows
    new = visible_owned(after) - visible_owned(before)
    dialogs = [r["hwnd"] for r in after if r.get("kind") == "window"
               and r["hwnd"] in new and r["class"] == "#32770"]
    if len(dialogs) != 1:
        return None
    mappings = projected_windows(after, native)
    ids = [row["cocoa_ids"][0] for row in mappings
           if row["hwnd"] == dialogs[0] and row["status"] == "MATCHING_BOUNDS"]
    if len(ids) == 1 and sum(ids[0] in row["cocoa_ids"] for row in mappings) == 1:
        return ids[0]
    return None


def record_frame(tool, pid, out, target=None, *, rows, native):
    from .explorer_evidence import projected_windows
    if tool is None:
        return {"status": "NOT TESTED"}
    if not native or native.get("pid") != pid:
        return {"status": "UNAVAILABLE", "reason": "Missing Cocoa inventory for Retina validation"}
    command = [tool.resolve(strict=True), "capture", str(pid), out]
    if target is not None:
        command.append(str(target))
    capture = sp.run(command,
                     capture_output=True, text=True, timeout=14)
    if capture.returncode or not out.is_file():
        return {"status": "UNAVAILABLE", "reason": capture.stderr.strip()[:400], "exit": capture.returncode}
    window = json.loads(capture.stdout)
    if window.get("pid") != pid or (target is not None and window.get("id") != target):
        return {"status": "UNAVAILABLE", "reason": "Unexpected capture owner or window"}
    matching = [m for m in projected_windows(rows, native) if window["id"] in m["cocoa_ids"]]
    if len(matching) != 1 or matching[0]["status"] != "MATCHING_BOUNDS":
        return {"status": "UNAVAILABLE", "reason": "Ambiguous Win32 frame for Retina validation"}
    root = next(r for r in rows if r.get("kind") == "window" and r["hwnd"] == matching[0]["hwnd"])
    pixels = png_pixels(out)
    if root.get("dpi") != 192 or not retina_frame(pixels, window["bounds"], guest=root["rect"]):
        return {"status": "UNAVAILABLE", "reason": "Retina 2x and 192 DPI required",
                "pixels": pixels, "guest_dpi": root.get("dpi")}
    return {"status": "OBSERVED", "file": out.name, "sha256": sha(out), "window": window,
            "pixels": pixels, "scale": 2, "guest_dpi": root["dpi"], "guest_hwnd": root["hwnd"]}


def command_effect(app, model, ident, family, expected, before, after):
    old = document_metrics(model)
    started = time.monotonic_ns()
    accepted = app.call("RunCommand", ident, "", timeout=6)
    call_ms = (time.monotonic_ns() - started) / 1e6
    if not accepted:
        return "UNAVAILABLE", {"accepted": False, "run_command_ms": call_ms}
    if family == "panel":
        time.sleep(.35)
        extra = sorted(visible_owned(after()) - visible_owned(before))
        run = running(app)
        actual = {"opened_windows": extra, "running": run}
        state = "OBSERVED_UI" if extra or run["active"] and run["id"] == ident else "UNVERIFIED"
    else:
        def read():
            return orientation(model) if family == "orientation" else prop(prop(model, "ActiveView"), "DisplayMode")
        def matches(value):
            return near_matrix(value, expected) if family == "orientation" else value == expected
        expires = time.monotonic() + 2.5
        actual = read()
        while not matches(actual) and time.monotonic() < expires:
            time.sleep(.15)
            actual = read()
        state = "VERIFIED_EFFECT" if matches(actual) else "ANOMALY_EFFECT"
    new = document_metrics(model)
    if old["bodies"] != new["bodies"] or not math.isclose(old["volume"], new["volume"], rel_tol=1e-8, abs_tol=1e-12):
        return "ANOMALY_GEOMETRY", {"before": old, "after": new, "accepted": True, "actual": actual}
    return state, {"accepted": True, "actual": actual, "expected": expected, "run_command_ms": call_ms}



def cocoa_observation(tool, pid, path):
    if tool is None:
        return None
    command = sp.run([tool.resolve(strict=True), "inspect", str(pid)], text=True,
                     capture_output=True, timeout=12)
    if command.returncode:
        return {"status": "UNAVAILABLE", "reason": command.stderr.strip()[:400]}
    result = json.loads(command.stdout)
    if result["pid"] != pid:
        raise RuntimeError("Cocoa inventory reported a different process")
    write(path, result)
    return result


def compare_volume(rows, model_volume):
    # Only use a visible dialog value whose unit and printed precision are explicit.
    pattern = re.compile(r"^\s*Volume\s*=\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*"
                         r"(cubic millimeters|cubic centimeters|cubic meters|mm³|cm³|m³)\s*$",
                         re.I | re.M)
    units = {"cubic millimeters": 1e-9, "cubic centimeters": 1e-6, "cubic meters": 1.0,
             "mm³": 1e-9, "cm³": 1e-6, "m³": 1.0}
    matches = [(row, match) for row in rows if row.get("visible")
               for match in pattern.finditer(row.get("content", "").replace("\r", ""))]
    if len(matches) != 1:
        return {"status": "NOT TESTED", "matching_values": len(matches)}
    row, match = matches[0]
    value, unit = match.groups()
    scale = units[unit.casefold()]
    actual = float(value.replace(",", "")) * scale
    tolerance = .51 * 10**(-len(value.partition(".")[2])) * scale
    return {"status": "MATCH" if abs(actual-model_volume) <= tolerance else "MISMATCH",
            "control": row["hwnd"], "observed_m3": actual, "model_m3": model_volume, "rounding_m3": tolerance}


def layout_hints(rows):
    # Owner-drawn placeholders can legitimately have zero area when a group is collapsed.
    hints = []
    for row in rows:
        if row.get("kind") != "window" or not row["visible"] or not row["label"]:
            continue
        left, top, right, bottom = row["rect"]
        if left >= right or top >= bottom:
            hints.append({key: row[key] for key in ("hwnd", "parent", "label", "class", "id", "rect")})
    return hints


def state_node(nodes, context, running_command, rows, observed=None):
    state = {"context": context, "command": running_command if running_command["active"] else None,
             "visible_top": sorted({(row["class"], row["label"]) for row in rows
                                    if row["kind"] == "window" and not row["parent"] and row["visible"]})}
    if isinstance(observed, (list, int)):
        state["observed_view"] = observed
    key = sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()[:14]
    nodes[key] = state
    return key


def dismiss_panel(bridge, app, name, ident, now, before, after, wine, env, pid, folder):
    if now["active"] and now["id"] == ident:
        app.call("RunCommand", -1, "", timeout=6)
    extra = visible_owned(after) - visible_owned(before)
    labels = {"swCommands_Measure": "measure", "swCommands_MassProperties": "mass properties",
              "swCommands_ViewOrientation": "orientation"}
    for row in after:
        if row.get("hwnd") in extra and row.get("owner") and labels[name] in row.get("label", "").casefold():
            bridge.request("window_command", 6, hwnd=row["hwnd"], action="close")
    if extra:
        time.sleep(.3)
        closed = snapshot(wine, env, pid, folder / "dismissed.jsonl")
        return "OBSERVED" if not visible_owned(closed) - visible_owned(before) else "INCONCLUSIVE"
    return "OBSERVED" if not running(app)["active"] else "INCONCLUSIVE"


def exercise(args, helper, trace_active):
    def run(bridge, model, out, work, mark, host_pid, wine, env):
        app = bridge.application
        helper["wait_until"](lambda: document_metrics(model)["volume"] > 0, 25, "Part has no loaded solid")
        shutil.copyfile(args.observer.resolve(strict=True), work / "Observer.exe")
        bridge.request("dump_typelib", 20, path=r"C:\Program Files\SOLIDWORKS\swcommands.tlb",
                       out=str(WORK / "commands.json"))
        library = json.loads((work / "commands.json").read_text())
        commands = constants(library, "swCommands_e")
        revision = app.call("RevisionNumber", timeout=8)
        fixture = sha(work / "Control.SLDPRT")
        if args.replay_data and (revision != args.replay_data["revision"] or fixture != args.replay_data["fixture_sha256"]):
            raise ValueError("The replay needs the original CAD revision and fixture")
        guest = bridge.request("windows", 8, children=False)
        pid = guest["pid"]
        if not pid or not guest["frame"]:
            raise RuntimeError("The CAD process is missing its owned Win32 frame")
        initial = snapshot(wine, env, pid, out / "initial-win32.jsonl")
        menus = [r for r in initial if r["kind"] == "menu"]
        native = cocoa_observation(args.host_inventory, host_pid, out / "initial-cocoa.json")
        write(out / "catalog.json", {"revision": revision, "source": "installed COM type library and live UI",
                                     "commands": commands, "windows": initial[-1], "menu": menus,
                                     "native_menu": native.get("menu") if native else None})
        edges, nodes, defects = [], {}, []
        selected = plan(commands, args.contexts, args.limit, args.focus)
        orientation_oracles = {}
        for _, name, kind in selected:
            if kind == "orientation" and name not in orientation_oracles:
                model.call("ShowNamedView2", "", VIEWS[name.removeprefix("swCommands_")], timeout=8)
                time.sleep(.35)
                orientation_oracles[name] = orientation(model)
        last_context = None
        sketch = False
        stop = False
        for context, name, family in selected:
            if context != last_context:
                if sketch:
                    prop(model, "SketchManager").call("InsertSketch", True, timeout=8)
                    sketch = False
                if context == "sketch":
                    helper["make_sketch"](model)
                    model.call("EditSketch", timeout=8)
                    sketch = bool(prop(prop(model, "SketchManager"), "ActiveSketch"))
                    if not sketch:
                        raise RuntimeError("The sketch context did not become active")
                last_context = context
            ident = commands[name]
            folder = out / f"edge-{len(edges)+1:02d}"
            folder.mkdir(mode=0o700)
            if family == "orientation":
                expected = orientation_oracles[name]
                model.call("ShowNamedView2", "", 1 if name != "swCommands_Front" else 7, timeout=8)
                time.sleep(.25)
            elif family == "display":
                expected = MODES[name.removeprefix("swCommands_")]
                view = prop(model, "ActiveView")
                view.bridge.invoke(view.handle, "DisplayMode", (1 if expected != 1 else 5,), "put", 8)
            else:
                expected = None
            before = snapshot(wine, env, pid, folder / "before.jsonl")
            current = running(app)
            node = state_node(nodes, context, current, before)
            after_rows = None

            def after():
                nonlocal after_rows
                if after_rows is None:
                    after_rows = snapshot(wine, env, pid, folder / "after.jsonl")
                return after_rows

            proc, ready = watch(wine, env, pid)
            mark(f"edge-{len(edges)+1:02d}-start")
            trace_active[0] = True
            try:
                status, result = command_effect(app, model, ident, family, expected, before, after)
            except helper["bridge_error"]() as error:
                samples = health(wine, env, pid, guest["frame"])
                hung = all(sample.get("responded") == 0 and sample.get("window_hung") for sample in samples)
                status = "ANOMALY_UNRESPONSIVE" if hung else "INCONCLUSIVE"
                result = {"com_error": str(error), "health": samples}
            finally:
                finish_watch(proc, ready, folder / "winevents.jsonl")
                trace_active[0] = False
                mark(f"edge-{len(edges)+1:02d}-end")
            after()
            result["layout_hints"] = layout_hints(after_rows)
            if name == "swCommands_MassProperties" and status == "OBSERVED_UI":
                volume_check = compare_volume(after_rows, document_metrics(model)["volume"])
                result["volume_check"] = volume_check
                if volume_check["status"] == "MISMATCH":
                    status = "ANOMALY_PRESENTATION"
            if family == "panel" or status.startswith("ANOMALY") or not edges:
                try:
                    native = cocoa_observation(args.host_inventory or args.host_capture, host_pid, folder / "cocoa.json")
                    if native and (folder / "cocoa.json").is_file():
                        result["cocoa"] = {"file": "cocoa.json", "sha256": sha(folder / "cocoa.json")}
                    target_id = panel_target(before, after_rows, native) if family == "panel" and native else None
                    result["frame"] = record_frame(args.host_capture, host_pid, folder / "compositor.png", target_id,
                                                   rows=after_rows, native=native)
                    result["frame"]["scope"] = "dialog-by-bounds" if target_id is not None else "main-window"
                except sp.SubprocessError as error:
                    result["frame"] = {"status": "UNAVAILABLE", "reason": str(error)}
            stop = status in {"ANOMALY_UNRESPONSIVE", "INCONCLUSIVE"}
            now = {"active": False} if stop else running(app)
            target = state_node(nodes, context, now, after_rows, result.get("actual"))
            row = {"context": context, "command": name, "id": ident, "family": family, "from": node, "to": target,
                   "status": status, "evidence": folder.name, **result}
            edges.append(row)
            if status.startswith("ANOMALY"):
                replay = {"context": context, "command": name, "status": status, "revision": revision,
                          "source": "live", "fixture_sha256": fixture, "evidence": folder.name, "result": result}
                write(folder / "replay.json", replay)
                defects.append(replay)
            if family == "panel" and not stop:
                row["dismissal"] = dismiss_panel(bridge, app, name, ident, now, before, after_rows,
                                                 wine, env, pid, folder)
            write(out / "graph.json", {"nodes": nodes, "edges": edges, "anomalies": defects})
            if stop or row.get("dismissal") == "INCONCLUSIVE":
                break
        if sketch and not stop:
            prop(model, "SketchManager").call("InsertSketch", True, timeout=8)
        write(out / "graph.json", {"nodes": nodes, "edges": edges, "anomalies": defects})
        return {"revision": revision, "fixture_sha256": fixture, "catalog_names": len(commands), "menu_entries": len(menus),
                "catalog_sha256": sha(out / "catalog.json"), "graph_sha256": sha(out / "graph.json"),
                "evidence_sha256": evidence_manifest(out, edges),
                "relay_filters": list(APIS), "relay_callers": list(CALLERS),
                "statuses": dict(Counter(row["status"] for row in edges)), "untested_names": len(commands)-len(
                    {edge["command"] for edge in edges}), "guest_pid": pid, "anomalies": len(defects), "planned": len(selected), "executed": len(edges)}
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("lab", "runtime", "out", "observer"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--host-capture", type=Path)
    parser.add_argument("--host-inventory", type=Path)
    parser.add_argument("--window-debug", action="store_true", help="Collect Wine window messages for one focused replay")
    parser.add_argument("--gdi-debug", action="store_true", help="Include Wine bitmap and blitter diagnostics during command phases")
    parser.add_argument("--dib-debug", action="store_true", help="Only bitmap/blitter warnings for a focused DIB probe")
    parser.add_argument("--menu-debug", action="store_true", help="Keep only the SP5 expired popup diagnostic from Wine menu warnings")
    parser.add_argument("--app", type=Path, default=Path("/Applications/SOLIDWORKS 2025.app"))
    parser.add_argument("--contexts", nargs="+", choices=("part", "sketch"), default=["part", "sketch"])
    parser.add_argument("--limit", type=int, default=14)
    focus = parser.add_mutually_exclusive_group()
    focus.add_argument("--focus")
    focus.add_argument("--replay", type=Path)
    args = parser.parse_args()
    args.replay_data = None
    if args.replay:
        with args.replay.open(encoding="utf-8") as file:
            args.replay_data = json.load(file)
        if args.replay_data.get("source") != "live" or not args.replay_data.get("status", "").startswith("ANOMALY"):
            parser.error("--replay needs a live anomaly record")
        args.focus = args.replay_data["command"]
        args.contexts = [args.replay_data["context"]]
    if not 1 <= args.limit <= 30 or len(args.contexts) != len(set(args.contexts)) or args.focus and len(args.contexts) != 1:
        parser.error("Use a bounded budget of 1–30 transitions. A replay requires one context.")
    if args.window_debug and not args.focus:
        parser.error("--window-debug needs a single focused command")
    if args.dib_debug and (not args.focus or args.gdi_debug):
        parser.error("--dib-debug needs one focused command without --gdi-debug")
    helper = runpy.run_path(str(LAB / "run_pm_api_trace.py"))
    runtime_args = argparse.Namespace(**vars(args))
    for name, value in {"qa_checkout": ROOT, "pe_compiler": None, "trace": True, "graphics": "maximum",
                        "action": "cancel", "overlay": None, "resource_monitor_stall": False, "host_capture": None}.items():
        setattr(runtime_args, name, value)
    options = trace.plan(APIS)
    options["RelayFromInclude"] = ";".join(CALLERS)
    pattern = b"|".join(re.escape(api.replace("!", ".").encode()) for api in APIS)
    operation = re.compile(rb"(?:Call|Ret)\s+(?:" + pattern + rb")\(", re.I)
    always = re.compile(rb"loaddll:build_module Loaded|err:|SOLIDWORKS ARM64|closed its window but did not quit|CADNativeUI skipped expired popup", re.I)
    if args.menu_debug:
        options["wine_debug"] += ",warn+menu"
    if args.window_debug:
        options["wine_debug"] += ",+msg,+macdrv"
    if args.gdi_debug:
        options["wine_debug"] += ",+bitmap,+bitblt"
    if args.dib_debug:
        options["wine_debug"] += ",warn+bitmap,warn+bitblt"
    layers = re.compile(rb":trace:(?:msg|macdrv):.*(?:WM_(?:PAINT|NCPAINT|SIZE|SHOWWINDOW)|Cocoa win|remote layer|whole_rect)")
    graphics = re.compile(rb":(?:trace|warn|fixme|err):(?:bitmap|bitblt):")
    active = [False]

    class Scope:
        def search(self, line):
            return always.search(line) or active[0] and (
                operation.search(line) or args.window_debug and layers.search(line)
                or (args.gdi_debug or args.dib_debug) and graphics.search(line))

    status = helper["run"](runtime_args, exercise=exercise(args, helper, active), trace_options=options,
                           keep=Scope(), report_name="session.json")
    if args.replay_data and status == 0:
        graph = json.loads((args.out / "graph.json").read_text())
        edge, = graph["edges"]
        original = args.replay_data["status"]
        if edge["status"] == original:
            result = "REPRODUCED"
        elif ((original == "ANOMALY_PRESENTATION" and edge.get("volume_check", {}).get("status") == "MATCH")
              or (original in {"ANOMALY_EFFECT", "ANOMALY_GEOMETRY"} and edge["status"] == "VERIFIED_EFFECT")):
            result = "INVARIANT_PASSED"
        else:
            result = "INCONCLUSIVE"
        write(args.out / "replay-result.json", {"status": result, "source": sha(args.replay),
                                               "command": edge["command"], "outcome": edge["status"]})
        return {"INVARIANT_PASSED": 0, "REPRODUCED": 1, "INCONCLUSIVE": 2}[result]
    return status


if __name__ == "__main__":
    raise SystemExit(main())
