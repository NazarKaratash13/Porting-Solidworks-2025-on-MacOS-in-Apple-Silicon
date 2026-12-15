"""Correlate a live exploration run with candidates from a private API index."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from ..api_compat import catalog, store, trace
from . import failure_signals
from .capture import sha
from .explorer import write

RISK = {"PARTIAL", "STUB", "SUSPECTED_MISMATCH", "MISSING"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def phases(session):
    marks = {item["phase"]: item["line"] for item in session["marks"]}
    return [(name.removesuffix("-start"), start, marks[name.replace("-start", "-end")])
            for name, start in marks.items() if name.startswith("edge-") and name.endswith("-start")
            and name.replace("-start", "-end") in marks]


def phase_for(line, spans):
    return next((name for name, start, end in spans if start < line <= end), None)


def observed_calls(db, run_id, pid, spans):
    owned, other, by_edge = Counter(), Counter(), defaultdict(Counter)
    examples = {}
    for row in db.execute("SELECT dll,symbol,line,detail FROM event WHERE run_id=? AND kind='call'", (run_id,)):
        payload = json.loads(row["detail"])
        owner = payload.get("pid")
        key = f'{row["dll"]}!{row["symbol"]}'
        if owner is None or int(owner, 16) != pid:
            other[key] += 1
            continue
        owned[key] += 1
        edge = phase_for(row["line"], spans)
        if edge:
            by_edge[edge][key] += 1
        if key not in examples or not examples[key]["caller"]:
            examples[key] = {"line": row["line"], "caller": payload["caller"], "edge": edge}
    return owned, other, by_edge, examples


def classify(audit, selected, owned, other, by_edge, examples):
    rows = []
    for item in audit:
        if item["status"] not in RISK:
            continue
        key = f'{item["dll"]}!{item["symbol"]}'
        if owned[key]:
            status = "OBSERVED_IN_CAD"
        elif other[key]:
            status = "OBSERVED_OTHER_PROCESS"
        elif key in selected:
            status = "TRACED_UNOBSERVED"
        else:
            status = "NOT_TRACED"
        evidence = json.loads(item["detail"])
        rows.append({"api": key, "static_status": item["status"], "runtime_status": status,
                     "cad_calls": owned[key], "other_calls": other[key],
                     "edges": {edge: counts[key] for edge, counts in by_edge.items() if counts[key]},
                     "example": examples.get(key), "source": evidence.get("source_revision")})
    order = {"OBSERVED_IN_CAD": 0, "OBSERVED_OTHER_PROCESS": 1, "TRACED_UNOBSERVED": 2, "NOT_TRACED": 3}
    return sorted(rows, key=lambda row: (order[row["runtime_status"]], -row["cad_calls"], row["api"]))


def linked_gdi_events(db, run_id, pid, spans):
    """Use only handle ownership established by a returned GetDC and scoped by ReleaseDC."""
    pending, handles = {}, {}
    observations = []
    watched = {"GetDC", "GetWindowDC", "ReleaseDC", "BitBlt", "ExcludeClipRect"}
    marks = db.execute("SELECT kind,symbol,line,detail FROM event WHERE run_id=? AND kind in ('call','return')"
                       " ORDER BY line", (run_id,))
    for row in marks:
        if row["symbol"] not in watched:
            continue
        detail = json.loads(row["detail"])
        owner = detail.get("pid")
        if owner is None or int(owner, 16) != pid:
            continue
        phase = phase_for(row["line"], spans)
        symbol = row["symbol"]
        if row["kind"] == "return":
            call = pending.pop(detail["call_line"], None)
            if call and detail.get("retval") and call[0] == phase and phase:
                if symbol == "ReleaseDC":
                    handles.pop((phase, call[1][1]), None)
                elif call[1][0]:
                    handles[phase, detail["retval"]] = call[1][0]
        elif phase:
            args = [argument.get("value") for argument in detail["arguments"]]
            if symbol in {"GetDC", "GetWindowDC"} and len(args) >= 1 or symbol == "ReleaseDC" and len(args) >= 2:
                pending[row["line"]] = (phase, args)
            elif symbol in {"BitBlt", "ExcludeClipRect"} and args:
                surfaces = [("destination", args[0])]
                if symbol == "BitBlt" and len(args) > 5:
                    surfaces.append(("source", args[5]))
                evidence = [{"role": role, "hdc": handle, "hwnd": handles[(phase, handle)]}
                            for role, handle in surfaces if (phase, handle) in handles]
                if evidence:
                    observations.append({"phase": phase, "line": row["line"], "api": symbol, "surfaces": evidence})
    return observations


def projected_windows(windows, cocoa):
    """Propose an HWND to Cocoa mapping when transformed bounds match uniquely."""
    roots = [r for r in windows if r.get("kind") == "window" and not r["parent"] and r["visible"]]
    native = [r for r in cocoa.get("windows", []) if r["layer"] == 0]
    def area(rect):
        return max(0, rect[2]-rect[0]) * max(0, rect[3]-rect[1])
    if not roots or not native:
        return []
    guest = max(roots, key=lambda row: area(row["rect"]))["rect"]
    host = max(native, key=lambda row: area(row["bounds"]))["bounds"]
    if not area(guest) or not area(host):
        return []
    sx, sy = (host[2]-host[0])/(guest[2]-guest[0]), (host[3]-host[1])/(guest[3]-guest[1])
    if abs(sx/sy - 1) > .035:
        return []
    mappings = []
    for row in roots:
        projected = [host[i % 2] + (value-guest[i % 2]) * (sx if i % 2 == 0 else sy)
                     for i, value in enumerate(row["rect"])]
        matches = [item["id"] for item in native if all(abs(a-b) < 6
                   for a, b in zip(projected, item["bounds"]))]
        mappings.append({"hwnd": row["hwnd"], "cocoa_ids": matches,
                         "status": "MATCHING_BOUNDS" if len(matches) == 1 else "INCONCLUSIVE"})
    return mappings


def collect(directory, index, out, cohort, supplements=()):
    session_file = directory / "session.json"
    session = read(session_file)
    graph = read(directory / "graph.json")
    case = session["case"]
    if session.get("discarded_matches") or not session.get("source_intact"):
        raise ValueError("The live run has dropped relay evidence or its source fixture changed")
    if len(phases(session)) != len(graph["edges"]):
        raise ValueError("Some command phases were not recorded")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    copy = out / "compat.sqlite3"
    copy.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(index.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as source:
        with closing(sqlite3.connect(copy)) as destination:
            source.backup(destination)
    with closing(store.connect(copy)) as db, db:
        row = db.execute("SELECT value FROM meta WHERE key=?", (f"cohort:{cohort}",)).fetchone()
        if row is None:
            raise ValueError(f"No indexed package for {cohort}")
        profile = json.loads(row[0])
        identity = session["identity"]
        runtime = identity["native_manifest"]
        overlay = session["actual_overlay"]
        components = overlay | identity["compat_manifest"] | {
            name: runtime[f"{key}_sha256"] for name, (key, _) in catalog.REBUILT.items()}
        hashes = {name: component["sha256"] for name, component in profile["components"].items()}
        if not overlay or runtime["wine_revision"] != profile["wine_revision"] or components != hashes:
            raise ValueError("The index and CAD session have different runtime component hashes")
        audit = list(db.execute("SELECT dll,symbol,status,detail FROM audit WHERE cohort=?", (cohort,)))
        if not audit:
            raise ValueError(f"No static audit for {cohort}")
        refs = case["relay_filters"]
        run = trace.ingest(db, directory / "wine.log", cohort, refs, max_events=250000, origin="cad")
        spans = phases(session)
        owned, other, by_edge, examples = observed_calls(db, run["run"], case["guest_pid"], spans)
        linked = linked_gdi_events(db, run["run"], case["guest_pid"], spans)
        failures = failure_signals.find(db, run["run"], case["guest_pid"], spans, graph["edges"])
        selected = {f"{dll}!{name}" for dll, name in map(trace.api, refs)}
        supplemental_runs = []
        for supplement in supplements:
            metadata = read(supplement / "session.json")
            if (metadata.get("discarded_matches") or not metadata.get("source_intact") or
                    metadata["actual_overlay"] != overlay or metadata["identity"] != identity):
                raise ValueError(f"{supplement.name}: incomplete capture or different overlay")
            case_extra = metadata["case"]
            refs_extra = case_extra["relay_filters"]
            extra = trace.ingest(db, supplement / "wine.log", cohort, refs_extra, max_events=250000, origin="cad")
            subspans = phases(metadata)
            subgraph_path = supplement / "graph.json"
            subgraph = read(subgraph_path)
            if len(subspans) != len(subgraph["edges"]):
                raise ValueError(f"{supplement.name}: some command phases were not recorded")
            failures.extend(failure_signals.find(db, extra["run"], case_extra["guest_pid"], subspans, subgraph["edges"]))
            subowned, subother, by_subphase, subexamples = observed_calls(db, extra["run"], case_extra["guest_pid"], subspans)
            owned.update(subowned)
            other.update(subother)
            selected.update(f"{dll}!{name}" for dll, name in map(trace.api, refs_extra))
            examples.update({key: value | {"run": extra["run"]} for key, value in subexamples.items() if key not in examples})
            for name, calls in by_subphase.items():
                by_edge[f'{extra["run"]}:{name}'] = calls
            supplemental_runs.append({"trace": extra, "session_sha256": sha(supplement / "session.json"),
                                      "graph_sha256": sha(subgraph_path),
                                      "loaded_win32_trace": store.rows(db,
                                          "SELECT symbol,count(*) AS events FROM event WHERE run_id=? "
                                          "AND kind='window-layer' GROUP BY symbol ORDER BY events DESC", (extra["run"],)),
                                      "cad_calls": dict(subowned)})
        candidates = classify(audit, selected, owned, other, by_edge, examples)
        paths = []
        for edge in graph["edges"]:
            identifier = edge["evidence"]
            folder = directory / identifier
            window_events = [json.loads(row) for row in (folder / "winevents.jsonl").read_text().splitlines()]
            # WinEvent uses the guest tick clock. Relay positions are correlated by the host
            # command window, without assigning one clock's ticks to the other.
            counts = Counter(str(event["event"]) for event in window_events if event["kind"] == "event")
            cocoa_path = folder / "cocoa.json"
            projection = []
            if cocoa_path.is_file():
                win32 = [json.loads(row) for row in (folder / "after.jsonl").read_text().splitlines()]
                projection = projected_windows(win32, read(cocoa_path))
            paths.append({"edge": identifier, "command": edge["command"], "context": edge["context"],
                          "cocoa_candidates": projection,
                          "outcome": edge["status"], "win_events": dict(counts),
                          "watch": window_events[0] if window_events else None,
                          "window_event_sha256": sha(folder / "winevents.jsonl"),
                          "before_sha256": sha(folder / "before.jsonl"), "after_sha256": sha(folder / "after.jsonl"),
                          "frame": edge.get("frame"), "relay_cad_calls": dict(by_edge[identifier])})
    report = {"schema": 1, "cohort": cohort, "source": "live-cad", "session_sha256": sha(session_file),
              "graph_sha256": sha(directory / "graph.json"), "trace": run, "supplemental_runs": supplemental_runs,
              "relay_callers": case["relay_callers"],
              "cad_calls": dict(owned), "candidate_statuses": dict(Counter(item["runtime_status"] for item in candidates)),
              "candidates": candidates, "command_evidence": paths, "anomalies": graph["anomalies"], "gdi_window_links": linked,
              "failure_signals": sorted(failures, key=lambda row: (-len(row["commands"]), -row["count"], row["api"])),
              "limitations": ["A session-phase match is not a causal relationship.",
                              "The audit candidates outside relay scope remain untested.",
                              "WinEvent is not the Win32 WM_PAINT or Cocoa event stream."]}
    write(out / "evidence.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("run", "index", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--cohort", default="v0.7.5")
    parser.add_argument("--supplement", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        report = collect(args.run, args.index, args.out, args.cohort, args.supplement)
        print(json.dumps({key: report[key] for key in ("cohort", "trace", "candidate_statuses", "cad_calls")}))
    except (OSError, sqlite3.Error, ValueError, KeyError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
