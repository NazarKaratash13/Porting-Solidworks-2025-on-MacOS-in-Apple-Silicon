"""Windows API Compatibility Analyzer — private, bounded PE and runtime evidence."""
import argparse
from collections import deque
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from . import audit, catalog, graphics, image, probe, store, trace
from .resolve import Resolver, metadata


def engines(pairs):
    profiles = {}
    for pair in pairs:
        name, path = pair.split("=", 1)
        if not name or ":" in name or name == "stock" or name in profiles:
            raise ValueError(f"Invalid or duplicate cohort: {name}")
        profiles[name] = Path(path).expanduser().resolve(strict=True)
    return profiles


def callers(db, dll, symbol, limit):
    rows = store.rows(
        db, "SELECT i.id,m.path,m.machine,i.kind,i.iat_rva,i.managed_rva,i.detail FROM imp i JOIN image m ON m.id=i.image_id "
        "WHERE i.dll=? AND i.symbol=? ORDER BY m.path,i.kind LIMIT ?", (dll,symbol,limit))
    for row in rows:
        row["detail"] = json.loads(row["detail"])
        row["callsites"] = store.rows(db, "SELECT rva,instruction FROM site WHERE import_id=? ORDER BY rva",
                                       (row.pop("id"),))
    return rows


def locate(db, dll, symbol, module, byte_limit):
    records = store.rows(db, "SELECT i.id,i.iat_rva,m.path,m.sha256 FROM imp i JOIN image m ON m.id=i.image_id "
                          "WHERE i.dll=? AND i.symbol=? AND i.iat_rva IS NOT NULL AND m.machine='x64' "
                          "AND lower(m.name)=? ORDER BY m.path", (dll,symbol,module.casefold()))
    if not records:
        raise ValueError("No matching indexed x64 IAT slot for this module/API")
    results = []
    for path in sorted({record["path"] for record in records}):
        rows = [r for r in records if r["path"] == path]
        if image.digest(Path(path)) != rows[0]["sha256"]:
            raise ValueError("PE content changed since the inventory; make a new scan")
        hits, scanned, truncated = image.x64_sites(Path(path), {r["iat_rva"] for r in rows}, byte_limit)
        for row in rows:
            db.executemany("INSERT OR IGNORE INTO site VALUES (?,?,?)",
                           [(row["id"], loc, kind) for slot, loc, kind in hits if slot == row["iat_rva"]])
        results.append({"path": path, "linear_executable_bytes": scanned, "truncated": truncated,
                        "potential_sites": [{"iat_rva": slot, "rva": loc, "kind": kind} for slot, loc, kind in hits]})
    return results


def dependencies(db, cohort, module, depth, limit):
    resolver = Resolver(db, cohort)
    start = store.rows(db, "SELECT id,name,path,machine FROM image WHERE role='cad' AND name=? AND error IS NULL",
                       (module.casefold(),))
    pending = deque((row, 0) for row in start)
    found, result = set(), []
    while pending and len(result) < limit:
        caller, level = pending.popleft()
        if caller["id"] in found:
            continue
        found.add(caller["id"])
        for row in store.rows(db, "SELECT dll,symbol,kind FROM imp WHERE image_id=? GROUP BY dll,symbol,kind",
                              (caller["id"],)):
            binding = resolver.resolve(row["dll"], row["symbol"], caller["path"], caller["machine"])
            result.append({"from": caller["path"], "depth": level, **row, "resolution": binding})
            if level < depth:
                for link in binding["chain"]:
                    provider = link.get("provider")
                    if provider and provider["role"] == "cad":
                        pending.append((provider, level+1))
            if len(result) >= limit:
                break
    return {"routes_are_predictions": True, "module_instances": start, "edges": result, "limited": len(result) >= limit}


def inspect(db, cohort, dll, symbol, limit):
    contract = store.rows(db, "SELECT * FROM contract WHERE cohort=? AND dll=? AND symbol=?", (cohort,dll,symbol))
    observed = store.rows(db, "SELECT e.kind,count(*) AS events FROM event e JOIN trace_run r ON e.run_id=r.id "
                              "WHERE e.dll=? AND e.symbol=? AND r.label=? GROUP BY e.kind", (dll,symbol,cohort))
    static = store.rows(db, "SELECT * FROM audit WHERE cohort=? AND dll=? AND symbol=?", (cohort,dll,symbol))
    observations = store.rows(db, "SELECT e.run_id,e.line,e.thread,e.kind,e.detail FROM event e JOIN trace_run r "
                                  "ON e.run_id=r.id WHERE e.dll=? AND e.symbol=? AND r.label=? ORDER BY e.id LIMIT ?",
                              (dll,symbol,cohort,limit))
    return {"api": f"{dll}!{symbol}", "cohort": cohort, "audit": [audit.unpack_row(row) for row in static],
            "importers": callers(db,dll,symbol,limit), "observed_counts": observed,
            "observations": [audit.unpack_row(row) for row in observations],
            "graphics_source": (metadata(db,"graphics-source:"+cohort,{})
                                if symbol == "wglGetProcAddress" else None),
            "reviewed_contracts": [audit.unpack_row(row) for row in contract]}


def windows_tree(db, run, until, limit):
    # Latest observed sample of each HWND in this trace, at the requested line.
    rows = store.rows(db, "SELECT line,detail FROM event WHERE run_id=? AND kind='window' "
                         "AND line<=? ORDER BY line", (run,until))
    live = {}
    for row in rows:
        w = json.loads(row["detail"])
        key = (w.get("pid"), w.get("hwnd"))
        if w["message"] == 0x82:
            live.pop(key, None)
        elif w.get("hwnd"):
            live[key] = {"line": row["line"], **w}
    return {"scope": "observed fixture or imported window events only", "trace": run,
            "count": len(live), "windows": list(live.values())[:limit]}


def arguments():
    app = argparse.ArgumentParser(description=__doc__, prog="api")
    app.add_argument("--db", type=Path, default=Path("work/api-evidence/compat.sqlite3"))
    commands = app.add_subparsers(dest="action", required=True)
    scan = commands.add_parser("scan")
    scan.add_argument("--root", type=Path, action="append", required=True)
    scan.add_argument("--prefix", type=Path)
    scan.add_argument("--runtime", type=Path, required=True)
    scan.add_argument("--engine", metavar="COHORT=DIR", action="append", default=[])
    scan.add_argument("--hints", action="store_true")
    extend = commands.add_parser("add-roots")
    extend.add_argument("roots", type=Path, nargs="+")
    extend.add_argument("--hints", action="store_true")
    impl = commands.add_parser("audit")
    impl.add_argument("--cohort", required=True)
    impl.add_argument("--source-archive", type=Path, required=True)
    impl.add_argument("--mesa-glu", type=Path)
    impl.add_argument("--dll", action="append")
    impl.add_argument("--all-exports", action="store_true")
    for action in ("inspect","callers","trace"):
        parser = commands.add_parser(action)
        parser.add_argument("api")
        parser.add_argument("--cohort", default="v0.7.2")
        parser.add_argument("--limit", type=int, default=20)
        if action == "callers":
            parser.add_argument("--disassemble", metavar="MODULE_BASENAME")
            parser.add_argument("--mb", type=int, choices=range(1,65), default=8)
        if action == "trace":
            parser.add_argument("--plan", action="store_true")
            parser.add_argument("--log", type=Path)
            parser.add_argument("--include", action="append", default=[])
            parser.add_argument("--thread")
            parser.add_argument("--origin", choices=("cad","fixture","windows","unknown"), default="unknown")
    bridge = commands.add_parser("graphics-source")
    bridge.add_argument("checkout", type=Path)
    bridge.add_argument("--cohort", default="v0.7.2")
    com = commands.add_parser("com-candidates")
    com.add_argument("--module")
    com.add_argument("--limit", type=int, default=30)
    deps = commands.add_parser("dependencies")
    deps.add_argument("module")
    deps.add_argument("--cohort", default="v0.7.2")
    deps.add_argument("--depth", type=int, choices=range(0,5), default=1)
    deps.add_argument("--limit", type=int, default=40)
    for action in ("stubs","mismatches","risk","report","tasks"):
        parser = commands.add_parser(action)
        parser.add_argument("--cohort", default="v0.7.2")
        parser.add_argument("--limit", type=int, default=25)
    for action in ("window-tree","window-lifecycle"):
        parser = commands.add_parser(action)
        parser.add_argument("run", type=int)
        parser.add_argument("--hwnd", type=lambda x: int(x,0))
        parser.add_argument("--until", type=int, default=2**31-1)
        parser.add_argument("--limit", type=int, default=80)
    comp = commands.add_parser("compare")
    comp.add_argument("left")
    comp.add_argument("right")
    comp.add_argument("--runs", action="store_true")
    comp.add_argument("--limit", type=int, default=40)
    fixture = commands.add_parser("probe")
    for key in ("exe","runtime","engine","output"):
        fixture.add_argument("--"+key, type=Path, required=True)
    fixture.add_argument("--seed", type=Path)
    fixture.add_argument("--mode", action="append", choices=("glu","windows","wgl","wgl-stock","gdi"))
    review = commands.add_parser("record")
    review.add_argument("api")
    review.add_argument("--cohort", required=True)
    review.add_argument("--run", type=int, required=True)
    review.add_argument("--status", choices=["VERIFIED","PARTIAL","SUSPECTED_MISMATCH","CONFIRMED_MISMATCH"], required=True)
    review.add_argument("--reference-run", type=int)
    review.add_argument("--review", required=True)
    return app


def execute(args):
    action = args.action
    if hasattr(args, "limit") and not 1 <= args.limit <= 1000:
        raise ValueError("--limit must be between 1 and 1000")
    if action == "scan":
        with store.create(args.db) as db:
            return catalog.scan(db, [p.resolve(strict=True) for p in args.root],
                                args.prefix.resolve(strict=True) if args.prefix else None,
                                args.runtime.resolve(strict=True), engines(args.engine), args.hints)
    if action == "probe":
        return probe.run(args.exe,args.runtime,args.engine,args.output,args.seed,tuple(dict.fromkeys(args.mode or ("glu","windows"))))
    if action == "trace" and args.plan:
        return trace.plan([args.api, *args.include])
    with closing(store.connect(args.db)) as db, db:
        if action == "add-roots":
            return catalog.extend(db,[path.resolve(strict=True) for path in args.roots],args.hints)
        if action == "graphics-source":
            details = graphics.snapshot(args.checkout.resolve(strict=True))
            store.set_meta(db,"graphics-source:"+args.cohort,details)
            return details
        if action == "audit":
            return audit.run(db,args.cohort,args.source_archive,args.dll or catalog.WINDOW_DLLS,
                             args.all_exports,args.mesa_glu)
        if action == "inspect":
            return inspect(db,args.cohort,*trace.api(args.api),args.limit)
        if action == "callers":
            api = trace.api(args.api)
            report = locate(db,*api,args.disassemble,args.mb*1024**2) if args.disassemble else None
            return {"api": args.api, "disassembly": report, "potential_callers": callers(db,*api,args.limit)}
        if action == "trace":
            if args.log:
                return trace.ingest(db,args.log,args.cohort,[args.api,*args.include],thread=args.thread,origin=args.origin)
            return inspect(db,args.cohort,*trace.api(args.api),args.limit)["observations"]
        if action == "com-candidates":
            return store.rows(db,"SELECT m.path,h.kind,h.value,h.rva FROM hint h JOIN image m ON m.id=h.image_id "
                              "WHERE h.kind IN ('com-import','com-export','untyped-guid','typelib-resource') "
                              "AND (? IS NULL OR m.name=?) ORDER BY m.path,h.kind,h.value LIMIT ?",
                              (args.module,args.module.casefold() if args.module else None,args.limit))
        if action == "dependencies":
            return dependencies(db,args.cohort,args.module,args.depth,args.limit)
        if action == "stubs":
            return [audit.unpack_row(row) for row in store.rows(db,"SELECT * FROM audit WHERE cohort=? "
                                                                "AND status IN ('STUB','MISSING') "
                                                                "ORDER BY dll,symbol LIMIT ?",(args.cohort,args.limit))]
        if action == "mismatches":
            return {"reviewed": [audit.unpack_row(row) for row in store.rows(
                        db,"SELECT * FROM contract WHERE cohort=? ORDER BY dll,symbol LIMIT ?",(args.cohort,args.limit))],
                    "leads": audit.risks(db,args.cohort,args.limit)}
        if action == "risk":
            return audit.risks(db,args.cohort,args.limit)
        if action == "tasks":
            tasks = audit.risks(db,args.cohort,args.limit)
            for task in tasks:
                task["check"] = (task["contract"] or {}).get("test", "Find the exact guest provider and write a minimal API contract")
                task["acceptance"] = "Record actual providers and contract behavior, then use an affected CAD workflow as a regression check."
            return tasks
        if action == "report":
            return {"inventory": metadata(db,"scan"), "cohort": args.cohort, "audit": metadata(db,"audit:"+args.cohort),
                    "risks": audit.risks(db,args.cohort,args.limit),
                    "observation_runs": store.rows(db,"SELECT id,label,input_sha256 FROM trace_run WHERE label=?",
                                                   (args.cohort,)),
                    "architecture": ["USER32", "WIN32U", "WINEMAC.DRV/Cocoa",
                                     "GDI32/WIN32U/OpenGL/CADMetalGL", "COMCTL32/UXTheme/DWMAPI"]}
        if action == "window-tree":
            return windows_tree(db,args.run,args.until,args.limit)
        if action == "window-lifecycle":
            return [event for event in trace.events(db,args.run,("window","window-layer"),args.hwnd,args.limit)
                    if event["line"] <= args.until]
        if action == "compare":
            if args.runs:
                return probe.compare(db,int(args.left),int(args.right))[:args.limit]
            return store.rows(db, "SELECT a.dll,a.symbol,a.status AS left,b.status AS right "
                                  "FROM audit a JOIN audit b USING(dll,symbol) WHERE a.cohort=? AND b.cohort=? "
                                  "AND a.status!=b.status ORDER BY a.dll,a.symbol LIMIT ?",(args.left,args.right,args.limit))
        if action == "record":
            probe.record(db,args.cohort,args.api,args.status,args.run,args.review,args.reference_run)
            return {"recorded": args.api, "status": args.status}
    raise ValueError("Unknown command")


def main():
    args = arguments().parse_args()
    try:
        print(json.dumps(execute(args),ensure_ascii=False,indent=2,allow_nan=False))
    except (ValueError, KeyError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
