#!/usr/bin/env python3
"""Read-only coordinator / offline analysis for a managed CAD resize recording."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import selectors
import subprocess as sp
import time

HERE = Path(__file__).resolve().parent
LAB = Path.home() / "Documents/Реверс солидворкс/experiments/native-arm64-fex"
MS = 1_000_000


def mono():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)


def data(path):
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
        except json.JSONDecodeError:
            pass
    return out


def save(path, doc):
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")


def synchronize(cmd, env, log):
    """Clock interval via ping bounds; no assumption that QPC shares the host epoch."""
    records = []
    with log.open("xb") as err:
        p = sp.Popen(cmd + ["--sync"], env=env, stdin=sp.PIPE, stdout=sp.PIPE, stderr=err, bufsize=0)
        selector = selectors.DefaultSelector()
        selector.register(p.stdout, selectors.EVENT_READ)
        try:
            raw = b""
            for i in range(8):
                begin = mono()
                p.stdin.write(f"{i}\n".encode())
                until = time.monotonic() + (12 if i == 0 else 2)
                found = False
                while time.monotonic() < until and not found:
                    if not selector.select(max(0, until-time.monotonic())):
                        break
                    chunk = os.read(p.stdout.fileno(), 4096)
                    received = mono()
                    if not chunk:
                        break
                    raw += chunk
                    while b"\n" in raw:
                        line, raw = raw.split(b"\n", 1)
                        fields = line.strip().split()
                        if len(fields) == 3 and fields[0] == b"SYNC" and fields[1] == str(i).encode():
                            records.append({"id":i,"t0_host_ns":begin,"t1_host_ns":received,"qpc_ns":int(fields[2])})
                            found = True
                            break
                if not found:
                    break
        except (BrokenPipeError, OSError):
            pass
        finally:
            selector.close()
            p.stdin.close()
            try:
                p.wait(timeout=5)
            except sp.TimeoutExpired:
                p.terminate()
                p.wait(timeout=5)
            p.stdout.close()
    warm = [r for r in records if r["id"] > 0]
    if len(warm) < 3:
        return {"trusted":False,"reason":"fewer than three warmed clock pings","records":records}
    lowers = [r["t0_host_ns"]-r["qpc_ns"] for r in warm]
    uppers = [r["t1_host_ns"]-r["qpc_ns"] for r in warm]
    lower, upper = max(lowers), min(uppers)
    trusted = lower <= upper and upper-lower <= 20*MS
    return {"trusted":trusted,"offset_ns":(0 if lower<=0<=upper else (upper+lower)//2) if trusted else None,
            "offset_interval_ns":[lower,upper],"records":records,
            "reason":None if trusted else "clock bounds inconsistent or >20 ms"}


def delta(a,b):
    return round((b-a)/MS,3)


def size(row,key):
    if key=="bounds_points":
        r=row.get(key)
        return tuple(r[2:4]) if r and row.get("found") else None
    r=row.get(key)
    return (r[2]-r[0],r[3]-r[1]) if r else None


def transitions(rows,key):
    found=[]
    last=None
    for row in rows:
        t=row["ns"]
        state=size(row,key)
        if state is None:
            last=None
            continue
        if last and state!=last[1]:
            found.append({"ns":t,"sample_bounds_ns":[last[0],t],"size":state,"previous":last[1]})
        last=(t,state)
    return found


def episodes(changes):
    groups=[]
    for item in changes:
        if not groups or item["ns"]-groups[-1][-1]["ns"]>250*MS:
            groups.append([])
        groups[-1].append(item)
    return groups


def pct(values,p):
    vals=sorted(values)
    i=(len(vals)-1)*p
    k=int(i)
    return round(vals[k]+(vals[min(k+1,len(vals)-1)]-vals[k])*(i-k),3)


def stage_info(rows):
    if not rows:return None
    gaps=[delta(a["ns"],b["ns"]) for a,b in zip(rows,rows[1:]) if b["ns"]>a["ns"]]
    return {"count":len(rows),"p50_gap_ms":pct(gaps,.5) if gaps else None,
            "p95_gap_ms":pct(gaps,.95) if gaps else None,"max_gap_ms":max(gaps,default=None)}


def analyze(folder):
    folder=folder.resolve(strict=True)
    if not folder.is_relative_to(HERE):
        raise ValueError("Offline inputs and summary must be within /tmp/fex-ui-probe.")
    host=data(folder/"host.ndjson")
    guest=data(folder/"guest.ndjson")
    timing=json.loads((folder/"clock.json").read_text())
    sync=timing.get("trusted",False)
    off=timing.get("offset_ns")
    native=sorted((r for r in host if r["kind"]=="native"),key=lambda x:x["ns"])
    frames=sorted((r for r in host if r["kind"]=="sck"),key=lambda x:x["ns"])
    rows=[dict(r,ns=r["qpc_ns"]+(off or 0)) for r in guest if r["kind"]=="guest"]
    events=[dict(r,ns=r["qpc_ns"]+(off or 0)) for r in guest if r["kind"]=="winevent"]
    regions=("pane","header","seam","model","left")
    changes={role:sum(bool(f["regions"].get(role,{}).get("changed")) for f in frames) for role in regions}
    stable_flickers=[]
    stable_model_baseline=set()
    # Our normalized buffers may be rescaled during resize. Exclude native resize
    # ±100 ms and require the same SCK content-rect metadata when present.
    nchanges=transitions(native,"bounds_points")
    for a,b,c in zip(frames,frames[1:],frames[2:]):
        if c["ns"]-a["ns"]>250*MS:
            continue
        if a["ns"]==b["ns"] or b["ns"]==c["ns"]:
            continue
        if any(a["ns"]-100*MS <= e["ns"] <= c["ns"]+100*MS for e in nchanges):
            continue
        if not a.get("content_rect_metadata")==b.get("content_rect_metadata")==c.get("content_rect_metadata"):
            continue
        ar,br,cr=(f["regions"] for f in (a,b,c))
        if not all(ar.get("model",{}).get("hash")==s.get("model",{}).get("hash") for s in (br,cr)):
            continue
        stable_model_baseline.add(ar.get("model",{}).get("hash"))
        for role in ("pane","header","seam"):
            x,y,z=(r.get(role) for r in (ar,br,cr))
            if x and y and z and x["hash"]==z["hash"] and x["hash"]!=y["hash"]:
                jump=max(abs(x[k]-y[k]) for k in ("white","black","transparent"))
                mean_delta=abs(x["mean_luma"]-y["mean_luma"])
                if jump>=.18 or mean_delta>=24:
                    stable_flickers.append({"region":role,"candidate_ns":b["ns"],"visible_bound_ms":[0,delta(a["ns"],c["ns"])],
                                            "jump_in_blank_fraction":round(jump,3),"jump_in_mean_luma":round(mean_delta,3)})
    right=[]
    for r in rows:
        m,p=r.get("m"),r.get("p")
        if m and p and m[5] and p[5] and m[4]==p[4]:
            right.append({"ns":r["ns"],"edge_error_px":p[2]-m[2],"pane_width_px":p[2]-p[0],
                          "outside_mdi":p[0]<m[0] or p[2]>m[2],"valid_width":p[2]>p[0]})
    geo={
        "visible_same_dpi_samples":len(right),
        "edge_error_over_2_px_samples":sum(abs(x["edge_error_px"])>2 for x in right),
        "pane_outside_mdi_samples":sum(x["outside_mdi"] for x in right),
        "zero_or_negative_width_samples":sum(not x["valid_width"] for x in right),
        "max_abs_edge_error_px":max((abs(x["edge_error_px"]) for x in right),default=None),
        "example_anomalies": [r for r in right if abs(r["edge_error_px"])>2 or not r["valid_width"]][:16],
    }
    gchanges=transitions(rows,"f")
    pane_transitions=[]
    last_pane=None
    for r in rows:
        pane=r.get("p")
        state=(tuple(pane[:4]),pane[5],pane[6]) if pane else (None,False,None)
        if last_pane is not None and state!=last_pane[1]:
            pane_transitions.append({"ns":r["ns"],"previous_ns":last_pane[0],"visible":state[1],
                                     "width_px":pane[2]-pane[0] if pane else None})
        last_pane=(r["ns"],state)
    pane_episodes=[]
    for group in episodes(pane_transitions):
        start,finish=group[0]["ns"],group[-1]["ns"]
        around=[r for r in frames if start-100*MS<=r["ns"]<=finish+800*MS] if sync else []
        observed=[r["ns"] for r in around if any(r["regions"].get(role,{}).get("changed")
                    for role in ("pane","header","seam"))]
        pane_episodes.append({"guest_first_ns":start,"guest_last_ns":finish,"guest_samples_in_motion":len(group),
                              "last_visible":group[-1]["visible"],"last_width_px":group[-1]["width_px"],
                              "first_sck_pane_change_relative_ms":delta(start,observed[0]) if observed else None,
                              "sck_pane_changes_in_window":len(observed) if sync else None,
                              "overlaps_native_resize":any(start-100*MS<=r["ns"]<=finish+100*MS for r in nchanges) if sync else None})
    ep=[]
    previous=None
    for group in episodes(nchanges):
        a,b=group[0]["ns"],group[-1]["ns"]
        limit=b+1250*MS
        def select(scope):return [r for r in scope if a-100*MS<=r["ns"]<=limit]
        candidate=select(gchanges) if sync else []
        # This is an observed overlapping episode, not one matching WM event per AppKit event.
        sck=select(frames)
        pic={role:[r["ns"] for r in sck if r["ns"]>=a and r["regions"].get(role,{}).get("changed")] for role in regions}
        check=[]
        for r in candidate:
            # Infer observed size deltas in physical-equivalent ratios, without conflating points and px.
            (wx,wy),(px,py)=r["size"],r["previous"]
            if wx>0 and wy>0 and px>0 and py>0:
                check.append(r)
        observed_range=None
        if check:
            native_low,native_high=group[0]["sample_bounds_ns"]
            guest_low,guest_high=check[0]["sample_bounds_ns"]
            clock_low,clock_high=timing.get("offset_interval_ns",[off,off])
            observed_range=[delta(native_high,guest_low+clock_low-off),delta(native_low,guest_high+clock_high-off)]
        ep.append({"native_first_ns":a,"native_last_ns":b,"native_samples_in_motion":len(group),
                   "native_first_sample_bounds_ns":group[0]["sample_bounds_ns"],
                   "native_start_points":group[0]["previous"],"native_end_points":group[-1]["size"],
                   "native_first_to_guest_first_ms":delta(a,check[0]["ns"]) if check else None,
                   "first_observation_difference_interval_ms":observed_range,
                   "native_last_to_guest_last_ms":delta(b,check[-1]["ns"]) if check else None,
                   "guest_first_sample_bounds_ns":check[0]["sample_bounds_ns"] if check else None,
                   "guest_resize_samples":len(check) if sync else None,
                   "late_window_overlap": previous is not None and a<previous,
                   "first_observed_image_change_after_native_ms":{k:delta(a,v[0]) if v else None for k,v in pic.items()},
                   "last_observed_image_change_since_native_last_ms":{k:delta(b,v[-1]) if v else None for k,v in pic.items()},
                   "changed_samples_by_region":{k:len(v) for k,v in pic.items()}})
        previous=limit
    clocknote="Guest fields stay in QPC unless clock bounds validated; guest lead/lag omitted if unsynchronized."
    out={"clock":timing,"host_sample_cadence":stage_info(native),"guest_sample_cadence":stage_info(rows),
         "sck_complete_cadence":stage_info(frames),"sck_complete_frames":len(frames),"observed_pixel_changes":changes,
         "sck_noncomplete_status_counts":{str(x):sum(r.get("status")==x and r["kind"]=="sck_status" for r in host)
                                          for x in sorted({r["status"] for r in host if r["kind"]=="sck_status"})},
         "guest_metadata":[r for r in guest if r["kind"]=="guest_meta"],
         "stream_errors":[r for r in host if r["kind"]=="host_stream_error"],
         "guest_ends":any(r["kind"]=="guest_end" for r in guest),"host_ends":any(r["kind"]=="host_end" for r in host),
         "native_episodes":ep,"guest_pane_episodes":pane_episodes,"winevent_callback_ages_ms":{
             "n":len(events),"p95":pct([x["callback_age_ms"] for x in events],.95) if events else None},
         "guest_layout":geo,"stable_geometry_ab_a_flicker_candidates":stable_flickers,
         "stable_model_comparison_baselines":len(stable_model_baseline),
         "limitations":[clocknote,"Quartz/WindowServer geometry is an external proxy, not an NSWindow callback.",
                       "Negative lead/lag within sampling + clock bounds is unresolved ordering. Bursts may overlap.",
                       "Region hashes/blankness are sampled visual evidence, not proof of cause or an exhaustive rendering test.",
                       "Late image changes are not necessarily ongoing resize; disable other interactions and inspect PNG evidence.",
                       "Flicker candidate excludes active resize; inspect raw rows/PNG for short during-resize artifacts."]}
    save(folder/"summary.json",out)
    return out


def capture(a):
    prefix=a.prefix.resolve(strict=True)
    base=(LAB/".local/managed/prefixes").resolve(strict=True)
    if not prefix.is_relative_to(base) or prefix.name!="prefix" or prefix.parent.parent!=base:
        raise ValueError(f"Only a managed CAD lab prefix may be used: {prefix}")
    stage=(prefix/"dosdevices/z:").resolve(strict=True)
    expected_root=(LAB/".local/runs").resolve(strict=True)
    if stage.parent!=expected_root:
        raise ValueError("The active managed prefix must map Z: to a dedicated run directory.")
    tool=stage/"FexUiPane.exe"
    src=HERE/"FexUiPane.exe"
    if not tool.is_file() or tool.is_symlink() or hashlib.sha256(tool.read_bytes()).digest()!=hashlib.sha256(src.read_bytes()).digest():
        raise ValueError(f"Read-only observer binary was not staged or checksum differs: {tool}")
    if not (3<=a.seconds<=120 and min(a.host_pid,a.guest_pid,a.window)>0):
        raise ValueError("Specify positive IDs and 3–120 seconds.")
    folder=a.output.absolute()
    parent=folder.parent.resolve(strict=True)
    if not parent.is_relative_to(HERE):
        raise ValueError("Output must be a new directory within /tmp/fex-ui-probe.")
    folder.mkdir(mode=0o700,parents=False,exist_ok=False)
    env={k:v for k,v in os.environ.items() if not k.startswith(("WINE","FEX","DYLD_","METALSHARP","CX_"))}
    env.update(WINEPREFIX=str(prefix),WINESERVER=str(a.server.resolve(strict=True)),WINEDEBUG="-all")
    cmd=[str(a.wine.resolve(strict=True)),r"Z:\FexUiPane.exe"]
    before=synchronize(cmd,env,folder/"clock-stderr-before.log")
    native=[str(HERE/"HostTrace"),str(a.host_pid),str(a.window),str(a.seconds),str(folder/"host.ndjson")]
    if a.evidence:native.append(str(folder/"evidence"))
    with (folder/"host-stderr.log").open("xb") as eh,(folder/"guest-stderr.log").open("xb") as eg,         (folder/"guest.ndjson").open("xb") as g:
        h=sp.Popen(native,stdout=eh,stderr=eh)
        w=None
        try:
            # Wait for the selected-window SCK observer to actually start.
            until=time.monotonic()+12
            ready=False
            while time.monotonic()<until and h.poll() is None:
                if any(r["kind"]=="host_ready" for r in data(folder/"host.ndjson")):
                    ready=True;break
                time.sleep(.05)
            if not ready:
                raise RuntimeError("Host capture not ready; inspect host-stderr.log (no access prompt sent).")
            w=sp.Popen(cmd+[str(a.guest_pid),str(a.seconds)],env=env,stdout=g,stderr=eg)
            while w.poll() is None and not any(r["kind"]=="guest_meta" for r in data(folder/"guest.ndjson")):
                if w.poll() is not None or h.poll() is not None or time.monotonic()>=until:break
                time.sleep(.05)
            if not any(r["kind"]=="guest_meta" for r in data(folder/"guest.ndjson")):
                raise RuntimeError("Guest observer did not report readiness (inspect guest-stderr.log).")
            print("READY: both observers attached. Perform the manually labelled resize scenario now.",flush=True)
            codes={"host":h.wait(timeout=a.seconds+8),"guest":w.wait(timeout=a.seconds+8)}
        finally:
            for proc in (w,h):
                if proc is not None and proc.poll() is None:
                    proc.terminate();proc.wait(timeout=8)
    after=synchronize(cmd,env,folder/"clock-stderr-after.log")
    combined={"before":before,"after":after,"observer_exit":codes,"trusted":False,"offset_ns":None}
    if before["trusted"] and after["trusted"]:
        l=max(before["offset_interval_ns"][0],after["offset_interval_ns"][0])
        u=min(before["offset_interval_ns"][1],after["offset_interval_ns"][1])
        if l<=u:
            combined.update(trusted=True,offset_ns=0 if l<=0<=u else (l+u)//2,offset_interval_ns=[l,u])
    save(folder/"clock.json",combined)
    out=analyze(folder)
    print(folder/"summary.json")
    return 0 if all(x==0 for x in codes.values()) and not out["stream_errors"] else 1


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="action",required=True)
    g=sub.add_parser("capture")
    for s in ("host-pid","guest-pid","window","seconds"):
        g.add_argument("--"+s,required=True,type=int)
    for s in ("prefix","wine","server","output"):
        g.add_argument("--"+s,required=True,type=Path)
    g.add_argument("--evidence",action="store_true")
    x=sub.add_parser("analyze")
    x.add_argument("folder",type=Path)
    opts=parser.parse_args()
    return capture(opts) if opts.action=="capture" else (analyze(opts.folder),0)[1]

if __name__=="__main__":
    raise SystemExit(main())
