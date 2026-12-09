#!/usr/bin/env python3
"""Use the existing CAD harness to exercise the same MyCNC slot under either WineMac."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess as sp
import sys


VIEW_TOOLS = r"""
static int report_view_tools(IDispatch *app, const WCHAR *fixture)
{
    if (!ready(app, fixture)) return 3;
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return 4;
    IDispatch *view = get_object(doc, L"ActiveView", DISPATCH_PROPERTYGET);
    IDispatch_Release(doc);
    if (!view) return 5;
    VARIANT value;
    VariantInit(&value);
    HRESULT hr = invoke(view, L"VisibilityViewTools", DISPATCH_PROPERTYGET, NULL, 0, &value);
    IDispatch_Release(view);
    BOOL valid = SUCCEEDED(hr) && V_VT(&value) == VT_BOOL;
    if (valid) printf("heads_up_visible=%d\n", V_BOOL(&value) != VARIANT_FALSE);
    VariantClear(&value);
    return valid ? 0 : 6;
}
"""


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise RuntimeError(f"The local CAD harness changed at {old!r}")
    return source.replace(old, new)


def inspect_panels(run, process, capture, wine_command, observer_env, guest_pid, compiler, probe, document):
    """Record full-window pixels and Win32 hit targets without changing the layout."""
    project = Path(__file__).resolve().parent.parent / "task-pane-regression"
    if not guest_pid.isdecimal() or (Path(observer_env["WINEPREFIX"]) / "dosdevices/z:").resolve() != run:
        raise RuntimeError("Panel inventory requires the exact managed MyCNC process and run directory.")
    visibility = sp.run(wine_command(probe, "heads-up-visibility", document),
                        env=observer_env, text=True, capture_output=True, timeout=15)
    (run / "nativeui-heads-up-property.log").write_text(visibility.stdout + visibility.stderr)
    heads_up = {"heads_up_visible=0": False, "heads_up_visible=1": True}.get(visibility.stdout.strip())
    for source, output in (("pane_layer_probe.c", "nativeui-pane-layers.exe"),
                           ("lwa-point-owner.c", "nativeui-pane-owner.exe")):
        sp.run([compiler, "-std=c11", "-O2", "-municode", "-Wall", "-Wextra", "-Werror",
                project / source, "-o", run / output, "-luser32"], check=True, timeout=30)
    samples = sp.check_output(wine_command(r"Z:\nativeui-pane-layers.exe", guest_pid, "3"),
                              env=observer_env, text=True, timeout=20)
    (run / "nativeui-pane-layers.jsonl").write_text(samples)
    rows = [json.loads(line) for line in samples.splitlines() if line.startswith("{")]
    state = next((row for row in reversed(rows) if row.get("kind") == "guest" and row.get("m")), None)
    if state is None:
        raise RuntimeError("Task Pane and Heads-Up inventory could not establish the Win32 MDI geometry.")
    mdi = state["m"]
    mid = (mdi[0] + mdi[2]) // 2
    points = {"top-edge": (mid, mdi[1] + 8), "view-toolbar": (mid, mdi[1] + 27)}
    for name, key in (("resources-header", "h"), ("task-pane-tabs", "t"), ("resources-body", "p")):
        rect = state.get(key)
        if rect and rect[5] and rect[0] < rect[2] and rect[1] < rect[3]:
            y = min(rect[1] + 12, rect[3] - 1) if key == "h" else (rect[1] + rect[3]) // 2
            points[name] = ((rect[0] + rect[2]) // 2, y)
    capture_result = sp.run([str(capture), str(process.pid), "3606", "2158",
                             str(run / "nativeui-panels.png")], timeout=15, check=False)
    statuses = {}
    for name, (x, y) in points.items():
        with (run / f"nativeui-{name}.log").open("wb") as stream:
            statuses[name] = sp.run(wine_command(r"Z:\nativeui-pane-owner.exe", guest_pid, str(x), str(y)),
                                    env=observer_env, stdout=stream, stderr=sp.STDOUT,
                                    timeout=12, check=False).returncode
    return {"capture_exit": capture_result.returncode, "hit_test_exit": statuses, "points": points,
            "heads_up_visible": heads_up, "heads_up_readback_exit": visibility.returncode, "layout": state}


def session_code(path):
    source = path.read_text()
    probe_anchor = '    workflow_probe = (ROOT / "tests/cad_edit_workflow.c").read_text()'
    source = replace_once(source, probe_anchor, probe_anchor + " + ui_view_tools")
    dispatch_anchor = '               + ready.replace("if", "else if", 1))'
    dispatch = ('        else if (argc == 3 && !wcscmp(argv[1], L"heads-up-visibility"))\n'
                '            result = report_view_tools(app, argv[2]);\n')
    source = replace_once(source, dispatch_anchor, "               " + repr(dispatch) + "\n" + dispatch_anchor)
    source = replace_once(source, "1 <= args.edit_minutes <= 60", "1 <= args.edit_minutes <= 180")
    source = replace_once(source, "1 and 60 minutes", "1 and 180 minutes")
    source = replace_once(source, "duration = 60 * args.edit_minutes",
                          "duration = 60 * args.edit_minutes - args.observe_session")
    source = replace_once(source, "process = sp.Popen(wine_command(guest_exe, part), cwd=exe.parent,",
                          '''cad_command = wine_command(guest_exe, part)
            if ui_mode == "candidate":
                cad_command[0] = str(ui_loader)
                cad_env.update(CADNATIVEUI_TRANSACTIONS="1", CADNATIVEUI_TRACE="1", **ui_flush_env)
                result["cadnativeui_partial_flush"] = ui_flush_mode
            if ui_wine_signal_test:
                cad_env["WINEMETALGL_CRASH_HANDLER"] = "0"
            result["cadnativeui_backend"] = ui_mode
            result["cadmetalgl_crash_reporter"] = cad_env.get("WINEMETALGL_CRASH_HANDLER", "default")
            process = sp.Popen(cad_command, cwd=exe.parent,''')
    source = replace_once(source, '                if bridge_overlay:\n                    mapping =',
                          '''                if ui_mode == "candidate":
                    mapping = (run / f"cad-{process.pid}.vmmap.txt").read_text(errors="replace")
                    result["cadnativeui_mapped"] = str(ui_module) in mapping
                    if not result["cadnativeui_mapped"]:
                        raise RuntimeError("The candidate WineMac was not mapped in SOLIDWORKS.")
                if bridge_overlay:
                    mapping =''')
    source = replace_once(source, "                def workflow(stopped):",
                          """                original_assembly = sha256(fixture / ASSEMBLY)
                def workflow(stopped):""")
    source = replace_once(source, '                        try:\n                            status = invoke(wine_command(guest_probe, "edit-workflow",',
                          '''                        try:
                            window_log = run / f"session-windows-{index:03d}.log"
                            with window_log.open("wb") as stream:
                                sp.run(["/bin/ps", "-p", str(process.pid), "-o", "rss=,time="],
                                       stdout=stream, timeout=5, check=True)
                                sp.run(["/bin/ps", "-M", "-p", str(process.pid)],
                                       stdout=stream, timeout=5, check=True)
                            invoke(wine_command(guest_probe, "cad-ui-windows"),
                                   run / f"session-guest-windows-{index:03d}.log", env=env, timeout=12)
                            status = invoke(wine_command(guest_probe, "edit-workflow",''')
    source = replace_once(source, "                    observer, env, args.observe_session, workflow if args.edit_workflow else None)",
                          '''                    observer, env, args.observe_session, workflow if args.edit_workflow else None)
                observation = result["session_observation"]
                observation["source_assembly_intact"] = sha256(fixture / ASSEMBLY) == original_assembly
                requested = args.edit_minutes * 60 if args.edit_minutes else args.observe_session
                if (not observation["source_assembly_intact"] or
                    observation["elapsed_seconds"] < requested - 1):
                    raise RuntimeError("The session ended early or the source assembly changed.")
                if ui_panels:
                    result["panel_inventory"] = inspect_panels(
                        run, process, cad_diagnostics().capture_helper(run),
                        wine_command, env, guest_pid, args.pe_compiler, guest_probe, active_fixture)''')
    return compile(source, str(path), "exec")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab-root", type=Path, required=True)
    parser.add_argument("--licensed-prefix", type=Path, required=True)
    parser.add_argument("--mode", choices=("stock", "candidate"), required=True)
    durations = parser.add_mutually_exclusive_group(required=True)
    durations.add_argument("--minutes", type=int, choices=(15, 60, 180))
    durations.add_argument("--smoke", action="store_true", help="Run one edit in a two-minute session")
    durations.add_argument("--panels-only", action="store_true",
                           help="Inspect top and right panels on MyCNC without editing or forced redraw")
    durations.add_argument("--measure-viewport", type=int, choices=range(1, 6), metavar="REPEATS",
                           help="Measure MyCNC rotation FPS at maximum image quality, camera and mouse orbits, "
                                "in a run of its own")
    parser.add_argument("--overlay", type=Path,
                        help="A verified CADMetalGL overlay instead of the configured one (A/B of bridges)")
    parser.add_argument("--panels", action="store_true",
                        help="Capture an unforced full-window image and Win32 hit targets after editing")
    parser.add_argument("--pe-compiler", default="/opt/homebrew/bin/x86_64-w64-mingw32-gcc")
    parser.add_argument("--startup-timeout", type=int, default=240, metavar="SECONDS")
    parser.add_argument("--partial-flush", choices=("on", "off", "verify"), default="on",
                        help="Candidate only: copy changed window-surface areas (on), whole surfaces (off), "
                             "or partial copies checked against the DIB after every flush (verify)")
    args = parser.parse_args()
    if args.partial_flush != "on" and args.mode != "candidate":
        parser.error("--partial-flush applies to the candidate WineMac")
    if not 60 <= args.startup_timeout <= 600:
        parser.error("--startup-timeout must be between 60 and 600 seconds")
    root = args.lab_root.resolve(strict=True)
    duration = 0 if args.panels_only or args.measure_viewport else (2 if args.smoke else args.minutes)
    rounds = {0: 0, 2: 1, 15: 6, 60: 12, 180: 20}[duration]
    warmup = 8 if args.panels_only else (15 if args.smoke else 60)
    version = root / ".local/versions/cadnativeui-v0.1"
    config_path = version / "config.json"
    cfg = json.loads(config_path.read_text())
    # Opt-in A/B for the renderer's supplementary reporter. Wine's
    # exception handling stays enabled in both legs.
    ui_wine_signal_test = os.environ.get("WINEMETALGL_CRASH_HANDLER") == "0"
    source = root / "scripts/cad-smoke.py"
    script = session_code(source)
    launch_path = Path(__file__).resolve().parents[2] / "launch.py"
    spec = importlib.util.spec_from_file_location("cadnativeui_launcher", launch_path)
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    stock = Path(cfg["runtime_app"]) / "Contents"
    overlay = (args.overlay or Path(cfg["overlay"])).resolve(strict=True)
    loader, _ = launch.cad_native_ui_runtime(config_path, Path(cfg["prefix"]), stock, overlay,
                                             launch.verify_overlay(overlay), args.mode == "stock")
    for key in list(os.environ):
        if key.startswith(("CADNATIVEUI_", "CADMETALGL_", "SWV3_WMGL_", "TASKPANE_", "EGP_")):
            del os.environ[key]
    os.environ.update(launch.FLAGS)
    sys.path.insert(0, str(source.parent))
    os.chdir(root)
    sys.argv = [str(source), cfg["runtime_app"], "--overlay", str(root / ".local/overlay"),
                "--bridge-overlay", str(overlay), "--core-candidate",
                str(overlay / "aarch64-unix/libcadmetalgl.dylib"),
                "--licensed-prefix", str(args.licensed_prefix.resolve(strict=True)),
                "--prefix-slot", "mycnc-full-detail", "--reuse-prefix-slot",
                "--pe-compiler", args.pe_compiler, "--motion-message-alias", "--startup-timeout",
                str(args.startup_timeout),
                "--wmi-candidate", cfg["wbemprox.dll"], "--stl-candidate", cfg["msvcp140_atomic_wait.dll"],
                "--stl-workers", "1", "--shutdown-profiler", cfg["shutdown_helper"],
                "--assembly", "--tessellation-only", "--skip-realview"]
    if args.measure_viewport:
        # cad-smoke.py measures only in a maximum-quality run with a fixed camera and no session.
        sys.argv += ["--quality-sequence", "apply", "--fixed-quality-frame",
                     "--measure-viewport", str(args.measure_viewport), "--viewport-motion", "both"]
    else:
        sys.argv += ["--quality-sequence", "inspect", "--observe-session", str(warmup),
                     "--edit-workflow", str(rounds), "--edit-minutes", str(duration)]
    exec(script, {"__name__": "__main__", "__file__": str(source), "ui_mode": args.mode,
                  "ui_panels": args.panels or args.panels_only, "inspect_panels": inspect_panels,
                  "ui_view_tools": VIEW_TOOLS,
                  "ui_wine_signal_test": ui_wine_signal_test,
                  "ui_flush_mode": args.partial_flush,
                  "ui_flush_env": {"on": {}, "off": {"CADNATIVEUI_PARTIAL_FLUSH": "0"},
                                   "verify": {"CADNATIVEUI_PARTIAL_FLUSH_VERIFY": "1"}}[args.partial_flush],
                  "ui_loader": loader, "ui_module": Path(loader).parents[1] / "lib/wine/aarch64-unix/winemac.so"})


if __name__ == "__main__":
    main()
