#!/usr/bin/env python3
"""Verify surface provenance in the opt-in lab driver with a generated Win32 fixture."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

from PIL import Image, ImageStat
HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
from launch import digest, lock


def compare(trace):
    generations = {}
    for line in trace.splitlines():
        if not line.startswith("CADNativeUI_S "):
            continue
        row = dict(re.findall(r"(\w+)=([\w,.-]+)", line))
        generation = (row["pid"],row["hwnd"],row["frame"])
        generations.setdefault(generation,{})[row["stage"]] = row

    comparisons = {"dib_to_queue":0, "queue_to_appkit":0, "appkit_to_layer":0}
    anomalies = []
    for generation, values in generations.items():
        for metric, stages in (
            ("dib_to_queue",("wine-dib","iosurface-queued")),
            ("queue_to_appkit",("iosurface-queued","appkit-dequeue")),
            ("appkit_to_layer",("appkit-dequeue","calayer-assigned")),
        ):
            if not all(name in values for name in stages):
                continue
            a,b = (values[name] for name in stages)
            comparisons[metric] += 1
            expected = ("pixels","roi","rgb") if metric == "dib_to_queue" else (
                "surface","pixels","roi","rgb","alpha","seed")
            changed = [key for key in expected if a[key] != b[key]]
            if changed:
                anomalies.append({"generation":generation,"edge":metric,"changed":changed,
                                  "source":a,"destination":b})
    return {"generations":len(generations),"compared":comparisons,"anomalies":anomalies}


def compare_visible(process, helper, log, out, capture):
    marker = re.compile(r"MARKER (-?\d+),(-?\d+),(-?\d+),(-?\d+) client=(-?\d+),(-?\d+) "
                        r"rgb=(\d+),(\d+),(\d+)")
    deadline = time.monotonic() + 36
    while time.monotonic() < deadline and process.poll() is None:
        match = marker.search(log.read_text(errors="replace"))
        if match:
            break
        time.sleep(.15)
    else:
        return {"error":"The stable fixture generation was not observed."}
    if capture:
        sp.run([capture,"--activate",str(process.pid)],check=True,timeout=6)
    native = json.loads(sp.check_output([helper,"window",str(process.pid)],text=True,timeout=6))
    if not native["on_screen"]:
        return {"error":"The fixture had no on-screen window.", "window":native}
    file = out/"macos-stable.png"
    sp.run(["/usr/sbin/screencapture","-x","-o","-l",str(native["id"]),file],check=True,timeout=8)
    x0,y0,x1,y1,cx,cy,r,g,b = map(int, match.groups())
    with Image.open(file) as im:
        sx,sy = im.width/(x1-x0),im.height/(y1-y0)
        region = (round((cx-x0+40)*sx),round((cy-y0+65)*sy),round((cx-x0+96)*sx),
                  round((cy-y0+89)*sy))
        image = im.crop(region)
        if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] != 255:
            return {"error":"The macOS capture did not contain opaque fixture pixels.", "window":native}
        observed = ImageStat.Stat(image.convert("RGB")).median
    expected = [r,g,b]
    return {"pixels":region,"on_screen":native["on_screen"],"expected_rgb":expected,"observed_rgb":observed,
            "matches":all(abs(a-b)<=12 for a,b in zip(expected,observed))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab_root",type=Path)
    parser.add_argument("version",type=Path)
    parser.add_argument("--pe-compiler",type=Path, default=Path("/opt/homebrew/bin/x86_64-w64-mingw32-gcc"))
    parser.add_argument("--capture",type=Path, help="existing RealViewCapture helper used to activate the fixture")
    args = parser.parse_args()
    root = args.lab_root.resolve(strict=True)
    version = args.version.resolve(strict=True)
    if version.parent != root/".local/versions":
        parser.error("Use a version in the existing laboratory installation")
    cfg = json.loads((root/".local/versions/cadnativeui-v0.1/config.json").read_text())
    prefix = root/".local/managed/prefixes/mycnc-full-detail/prefix"
    if prefix != Path(cfg["prefix"]).resolve(strict=True):
        parser.error("Use the existing laboratory slot")
    # Tree from build.py --provenance, entered like the signed app.
    app = version/"MetalSharp-Wine.app/Contents"
    module = app/"lib/wine/aarch64-unix"
    manifest = json.loads((version/"runtime-manifest.json").read_text())
    if digest(module/"winemac.so") != manifest["winemac_sha256"]:
        raise RuntimeError("The diagnostic module does not match the manifest")
    sp.run(["/usr/bin/codesign","--verify","--strict",module/"winemac.so"],check=True)
    wine = app/"MacOS/wine"
    server = Path(cfg["runtime_app"])/"Contents/MacOS/wineserver"
    slot_lock = prefix.parents[2]/"locks/prefix.mycnc-full-detail.lock"
    env = {k:v for k,v in os.environ.items()
           if not k.startswith(("CADNATIVEUI_", "WINE", "FEX", "DYLD_", "METALSHARP", "CX_"))}
    env.update(WINEPREFIX=str(prefix),WINESERVER=str(server),WINEDEBUG="-all",
               XDG_CACHE_HOME=str(slot_lock.parent.parent/"cache"),CADNATIVEUI_SURFACE_ROI="40,65,56,24")
    out = Path(tempfile.mkdtemp(prefix="comparison-",dir=version))
    print(out,flush=True)
    helper = out/"ReplayHost"
    sp.run(["/usr/bin/swiftc",HERE/"ReplayHost.swift","-o",helper],check=True,timeout=30)
    with lock(slot_lock):
        sp.run([server,"-w"],env=env,check=True,timeout=8)
        with tempfile.TemporaryDirectory(prefix="CADNativeUISurface-",dir=prefix/"drive_c") as folder:
            target = Path(folder)/"Fixture.exe"
            sp.run([args.pe_compiler,"-std=c11","-municode","-O2","-Wall","-Wextra","-Werror",
                    HERE/"surface_fixture.c","-o",target,"-lgdi32","-luser32"],timeout=30,check=True)
            log = out/"stages.log"
            with log.open("wb") as stream:
                try:
                    fixture = sp.Popen([wine,fr"C:\{target.parent.name}\Fixture.exe"],
                                       env=env,stdout=stream,stderr=sp.STDOUT)
                    try:
                        macos = compare_visible(fixture,helper,log,out,args.capture)
                    except (OSError,ValueError,sp.SubprocessError) as error:
                        macos = {"error":str(error)}
                    try:
                        executed = fixture.wait(timeout=12)
                    except sp.TimeoutExpired:
                        fixture.terminate()
                        fixture.wait(timeout=8)
                        executed = "timeout"
                finally:
                    try:
                        sp.run([server,"-w"],env=env,check=True,timeout=12)
                    except sp.TimeoutExpired:
                        sp.run([server,"-k"],env=env,check=True,timeout=12)
                        sp.run([server,"-w"],env=env,check=True,timeout=12)
    result = {"fixture_exit":executed,"stable_macos":macos, **compare(log.read_text(errors="replace"))}
    (out/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({key:value for key,value in result.items() if key != "anomalies"} |
                     {"anomaly_count":len(result["anomalies"])},indent=2))
    return 0 if (executed == 0 and macos.get("matches") and all(result["compared"].values())
                 and not result["anomalies"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
