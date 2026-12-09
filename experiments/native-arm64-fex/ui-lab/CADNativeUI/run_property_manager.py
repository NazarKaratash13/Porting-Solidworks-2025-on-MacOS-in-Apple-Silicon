#!/usr/bin/env python3
"""Replay a real PropertyManager command in a disposable copy using host mouse events."""

import argparse
from contextlib import contextmanager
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

import cv2
import numpy as np
from PIL import Image, ImageChops


HERE = Path(__file__).resolve().parent
TRACE = "-all,err+all,+timestamp,+tid,+pid,+cursor,+event,+message,+win"
EVENTS = re.compile(rb"err:|SOLIDWORKS ARM64:|CADNativeUI|WM_(?:NC)?LBUTTON|WM_NCHITTEST|WM_MOUSEACTIVATE|"
                    rb"WM_CAPTURECHANGED|WM_CANCELMODE|WM_COMMAND|RELEASE_CAPTURE|APP_DEACTIVATED|"
                    rb"macdrv_(?:mouse_button|SetCapture)|MOUSE_BUTTON|window_from_point")


def once(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError(f"Expected one anchor, found {text.count(old)}: {old}")
    return text.replace(old, new)


def build_com_probe(root, folder, compiler):
    scripts = root / "scripts"
    sys.path.insert(0, str(scripts))
    lab = runpy.run_path(str(scripts / "cad-smoke.py"))
    source = (root.parents[1] /
              "arm64-recompiler-v3/arm64-recompiler-dev/tools/solidworks-bench/Probe.c")
    lab["build_probe"](source, folder, compiler, False, folder)
    generated = folder / "Probe-with-status.c"
    text = once(generated.read_text(), "int wmain(int argc, WCHAR **argv)",
                (HERE / "property_manager_replay.c").read_text() + "\nint wmain(int argc, WCHAR **argv)")
    anchor = '        if (argc == 2 && !wcscmp(argv[1], L"startup-status"))'
    replacement = ('        if (argc == 3 && !wcscmp(argv[1], L"cadui-open-boss"))\n'
                   '            result = replay_open_boss(app, argv[2]);\n'
                   '        else if (argc == 3 && !wcscmp(argv[1], L"cadui-boss-count"))\n'
                   '            result = replay_boss_count(app, argv[2]);\n'
                   '        else if (argc == 2 && !wcscmp(argv[1], L"startup-status"))')
    generated.write_text(once(text, anchor, replacement))
    sp.run([compiler, "-municode", "-O2", "-I", str(source.parent), generated, "-o", folder/"Probe.exe",
            "-lole32", "-loleaut32", "-luuid", "-luser32", "-lpsapi"], check=True, timeout=30)


def owned_child(parent):
    rows = sp.check_output(["/bin/ps", "-axww", "-o", "pid=,ppid=,command="], text=True, timeout=8)
    return next((int(m[1]) for m in re.finditer(r"^\s*(\d+)\s+(\d+)\s+([^\n]+)$", rows, re.M)
                 if int(m[2]) == parent and "SLDWORKS.EXE" in m[3].upper()), None)


def icons(image):
    a = np.asarray(image.convert("RGB"))
    top, bottom = round(image.height * .15), round(image.height * .55)
    left = a[top:bottom, : min(220,image.width)].astype(np.int16)
    red, green, blue = (left[..., i] for i in range(3))

    def components(mask):
        _, _, boxes, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        return [(int(x+w//2), int(top+y+h//2)) for x,y,w,h,area in boxes[1:]
                if 7 <= w <= 55 and 7 <= h <= 55 and 18 <= area <= 900]

    accept = components((green > red+37) & (green > blue+37) & (green > 65))
    reject = components((red > green+57) & (red > blue+57) & (red > 105))
    pairs = [(g,r) for g in accept for r in reject
             if 27 <= r[0]-g[0] <= 115 and abs(g[1]-r[1]) < 13]
    return pairs[0] if len(pairs) == 1 else None


def rgb_delta(first, second):
    d = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
    channels = d.split()
    mask = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    return {"pixels": mask.width * mask.height, "changed": mask.width * mask.height - mask.histogram()[0],
            "mean_channel_error": round(sum(i*n for i,n in enumerate(mask.histogram())) /
                                        (mask.width*mask.height), 3)}


def replay(args, root, cfg, out):
    prefix = Path(cfg["prefix"]).resolve(strict=True)
    if prefix != root/".local/managed/prefixes/mycnc-full-detail/prefix":
        raise RuntimeError("The replay is scoped to the existing MyCNC laboratory slot.")
    drive = prefix / "drive_c"
    source = drive / "FexFixtures/Control.SLDPRT"
    initial = hashlib.sha256(source.read_bytes()).hexdigest()
    stock = Path(cfg["runtime_app"]) / "Contents/MacOS"
    launch_path = HERE.parents[1] / "launch.py"
    launch = runpy.run_path(str(launch_path))
    slot_lock = prefix.parents[2] / "locks/prefix.mycnc-full-detail.lock"
    env = {k:v for k,v in os.environ.items()
           if not k.startswith(("WINE", "FEX", "DYLD_", "METALSHARP", "CX_", "COR_", "CORECLR_"))}
    env.update(WINEPREFIX=str(prefix), WINESERVER=str(stock/"wineserver"), WINEDEBUG="-all",
               XDG_CACHE_HOME=str(slot_lock.parent.parent/"cache"))
    report = {"backend": args.provenance_version.name if args.provenance_version else "signed stock WineMac",
              "mode": args.action,
              "timestamp_note": "host monotonic timestamps bound the observations"}
    process = None
    with tempfile.TemporaryDirectory(prefix="CADNativeUIReplay-", dir=drive) as temp:
        folder = Path(temp)
        path = fr"C:\{folder.name}\Control.SLDPRT"
        def guest(exe, *argv, timeout=12, check=True):
            return sp.run([stock/"wine", fr"C:\{folder.name}\{exe}", *map(str,argv)],
                          env=env, text=True, capture_output=True, timeout=timeout, check=check)

        with launch["lock"](slot_lock):
            sp.run([stock/"wineserver", "-w"], env=env, check=True, timeout=8)
            shutil.copyfile(source, folder/source.name)
            build_com_probe(root, folder, args.pe_compiler)
            sp.run([args.pe_compiler, "-std=c11", "-municode", "-O2", "-Wall", "-Wextra", "-Werror",
                    HERE/"replay_pixels.c", "-o", folder/"Pixels.exe", "-lgdi32", "-luser32"],
                   check=True, timeout=30)
        host = out/"ReplayHost"
        sp.run(["/usr/bin/swiftc", HERE/"ReplayHost.swift", "-o", host], check=True, timeout=30)
        code = once(launch_path.read_text(), "                process_env = env.copy()",
                    f"                process_env = env.copy()\n                process_env['WINEDEBUG'] = {TRACE!r}")
        driver_mode = "--stock-winemac"
        if args.provenance_version:
            version = str(args.provenance_version)
            anchor = '    # Tree from ui-lab/CADNativeUI/build.py, only winemac.so rebuilt.\n'
            code = once(code, anchor + '    app = version / "MetalSharp-Wine.app/Contents"\n'
                        '    manifest = json.loads((version / "runtime-manifest.json").read_text())\n',
                        anchor + f'    app = Path({version!r}) / "MetalSharp-Wine.app/Contents"\n'
                        f'    manifest = json.loads((Path({version!r}) / "runtime-manifest.json").read_text())\n')
            # Keep the transaction experiment off to preserve the control's layout.
            code = once(code, '                    process_env.update(CADNATIVEUI_TRANSACTIONS="1", CADNATIVEUI_TRACE="1")',
                        '                    process_env.update(CADNATIVEUI_MOUSE_TRACE="1", '
                        'CADNATIVEUI_SURFACE_ROI="0,400,320,192")')
            driver_mode = "--native-winemac"
        local_launcher = out/"diagnostic-launch.py"
        local_launcher.write_text(code)
        with (out/"wine-input.log").open("xb") as trace:
            process = sp.Popen([sys.executable, local_launcher, "--config", args.config,
                                driver_mode, "--taskpane-gecko", path],
                               stdout=sp.PIPE, stderr=sp.STDOUT, stdin=sp.DEVNULL)

            def drain():
                kept = 0
                assert process.stdout is not None
                for line in process.stdout:
                    if kept < 16 * 1024 * 1024 and EVENTS.search(line):
                        trace.write(line)
                        kept += len(line)

            tail = Thread(target=drain, daemon=True)
            tail.start()
            started = time.monotonic()
            try:
                while time.monotonic()-started < 125 and process.poll() is None:
                    host_pid = owned_child(process.pid)
                    if host_pid:
                        try:
                            ready = guest("Probe.exe", "ready", path, timeout=8, check=False)
                            if ready.returncode == 0:
                                report["ready_s"] = round(time.monotonic()-started, 3)
                                break
                        except sp.TimeoutExpired:
                            pass
                    time.sleep(2)
                else:
                    raise RuntimeError("The disposable document did not open.")
                report["host_pid"] = host_pid
                guest_pid = guest("Probe.exe","process-id",path).stdout.strip()
                if not guest_pid.isdecimal():
                    raise RuntimeError("The exact guest process was not established.")
                report["guest_pid"] = int(guest_pid)

                def shot(label):
                    window = json.loads(sp.check_output([host,"window",str(host_pid)],text=True,timeout=8))
                    target = out/f"{label}.png"
                    begin = time.monotonic_ns()
                    sp.run(["/usr/sbin/screencapture","-x","-o","-l",str(window["id"]),target],
                           check=True,timeout=12,stdout=sp.DEVNULL)
                    return window, target, [begin,time.monotonic_ns()]

                def count():
                    state = guest("Probe.exe","cadui-boss-count",path,timeout=12).stdout
                    match = re.search(r"cad_state features=(\d+) bosses=(\d+)",state)
                    if not match:
                        raise RuntimeError(state)
                    return {"features":int(match[1]),"bosses":int(match[2])}

                report["initial_model"] = count()
                opened = guest("Probe.exe","cadui-open-boss",path,timeout=30,check=False)
                (out/"open-boss.log").write_text(opened.stdout+opened.stderr)
                if opened.returncode:
                    raise RuntimeError(f"Opening the real Boss-Extrude PropertyManager returned {opened.returncode}.")
                report["before_click_model"] = count()
                frame = guest("Pixels.exe",guest_pid).stdout
                guest_bounds = re.search(r"rect=(-?\d+),(-?\d+),(-?\d+),(-?\d+)",frame)
                if not guest_bounds:
                    raise RuntimeError(frame)
                sp.run([args.capture, "--activate", str(host_pid)], check=True, timeout=10)
                for attempt in range(1,9):
                    try:
                        win, current, capture_ns = shot(f"before-{attempt}")
                    except sp.CalledProcessError:
                        time.sleep(.25)
                        continue
                    with Image.open(current) as image:
                        buttons = icons(image)
                        width,height = image.size
                    if buttons and win["on_screen"]:
                        break
                    time.sleep(.25)
                else:
                    raise RuntimeError("The visible Accept/Cancel pair was not unambiguous.")
                report["buttons"] = buttons
                report["before_frame"] = current.name
                report["before_frame_ns"] = capture_ns
                x,y = buttons[args.action == "cancel"]
                left,top,right,bottom = map(int,guest_bounds.groups())
                gx = round(left+x*(right-left)/width)
                gy = round(top+y*(bottom-top)/height)
                hx,hy = win["x"]+x*win["width"]/width,win["y"]+y*win["height"]/height
                report["target"] = {"host_points":[hx,hy],"guest_screen":[gx,gy],"capture_pixels":[x,y],
                                    "guest_frame":[left,top,right,bottom],"window":win}

                # Compare the same top-left region, once bracketed by matching
                # present frames. This DC is a GDI readback, not IOSurface bytes.
                width_roi,height_roi = min(376,right-left),240
                y0 = max(0,gy-top-36)
                guest_image = fr"C:\{folder.name}\gdi-before.bmp"
                snap = guest("Pixels.exe",guest_pid,gx,gy,0,y0,width_roi,y0+height_roi,guest_image,check=False)
                (out/"guest-hit-and-dc.log").write_text(snap.stdout+snap.stderr)
                report["gdi_capture_exit"] = snap.returncode
                if snap.returncode == 0:
                    shutil.copyfile(folder/"gdi-before.bmp",out/"gdi-before.bmp")
                    _,after_readback,_ = shot("after-readback")
                    region = (0,round(y0*height/(bottom-top)),round(width_roi*width/(right-left)),
                              round((y0+height_roi)*height/(bottom-top)))
                    with Image.open(current) as first, Image.open(after_readback) as second, \
                            Image.open(out/"gdi-before.bmp") as gdi:
                        bracket = first.crop(region)
                        report["composited_bracket"] = rgb_delta(bracket,second.crop(region))
                        report["gdi_vs_composited"] = rgb_delta(gdi.resize(bracket.size),bracket)
                        bracket.save(out/"composited-roi.png")
                sp.run([args.capture, "--activate", str(host_pid)], check=True, timeout=10)
                post_begin = time.monotonic_ns()
                click = sp.check_output([host,"click",str(host_pid),str(hx),str(hy),"113125"],
                                        text=True,timeout=10)
                report["host_post_interval_ns"] = [post_begin,time.monotonic_ns()]
                (out/"host-click.jsonl").write_text(click)
                report["host_click"] = [json.loads(row) for row in click.splitlines()]
                for index in range(1,6):
                    time.sleep(.35)
                    _,after,_ = shot(f"after-{index}")
                    with Image.open(after) as image:
                        controls_remain = icons(image) is not None
                    model = count()
                    report.setdefault("after_click",[]).append({"model":model,"controls_remain":controls_remain,
                        "monotonic_ns":time.monotonic_ns(),"frame":after.name})
                    if not controls_remain:
                        break
                expected = report["before_click_model"]["bosses"] + (args.action == "accept")
                report["command_pass"] = not controls_remain and model["bosses"] == expected
            except (OSError, ValueError, RuntimeError, sp.SubprocessError) as error:
                report["error"] = str(error)
                print(report["error"],flush=True)
                raise
            finally:
                if process.poll() is None and report.get("ready_s"):
                    try:
                        guest("Probe.exe","close-document",path,timeout=12,check=False)
                        guest("Pixels.exe",guest_pid,"--close",timeout=8,check=False)
                        report["cad_exit"] = process.wait(timeout=20)
                    except (OSError,sp.SubprocessError):
                        pass
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=75)
                tail.join(timeout=8)
                report["original_intact"] = hashlib.sha256(source.read_bytes()).hexdigest() == initial
                (out/"replay.json").write_text(json.dumps(report,indent=2)+"\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True, help="existing RealViewCapture helper")
    parser.add_argument("--pe-compiler", type=Path, default=Path("/opt/homebrew/bin/x86_64-w64-mingw32-gcc"))
    parser.add_argument("--action", choices=("accept","cancel"), required=True)
    parser.add_argument("--provenance-version", type=Path, help="instrumented WineMac laboratory version")
    args = parser.parse_args()
    root = args.lab_root.resolve(strict=True)
    if args.provenance_version:
        args.provenance_version = args.provenance_version.resolve(strict=True)
        if (args.provenance_version.parent != root/".local/versions" or
                not args.provenance_version.name.startswith("cadnativeui-provenance-")):
            parser.error("Use a managed provenance version")
    args.config = root/".local/versions/cadnativeui-v0.1/config.json"
    cfg = json.loads(args.config.read_text())
    output_parent = args.output.resolve(strict=True)
    if not output_parent.is_relative_to(root/".local/versions"):
        parser.error("Output must be in the laboratory artifact directory")
    out = Path(tempfile.mkdtemp(prefix=f"property-{args.action}-",dir=output_parent))
    print(out,flush=True)
    report = replay(args,root,cfg,out)
    print(json.dumps(report,indent=2))
    return 0 if report.get("command_pass") and report["original_intact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
