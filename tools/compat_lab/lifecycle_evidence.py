"""Summarize private COM lifecycle traces without treating missing data as success."""
import argparse
import json
from pathlib import Path
import re

from .capture import sha


DIAGNOSTIC = re.compile(r"^DIAG tick=(\d+) (.*)$")


def fields(parts):
    result = {}
    for part in parts:
        if "=" in part:
            key, value = part.split("=", 1)
            if key in result:
                raise ValueError(f"duplicate trace field: {key}")
            result[key] = value
    return result


def analyze(session, trace):
    """Return observations; an interrupted trace is evidence, not a passing test."""
    if not Path(trace).is_file() or Path(trace).stat().st_size > 64 << 20:
        raise ValueError("Missing or oversized COM trace")
    calls, seen, events = {}, set(), {}
    pending_unadvise, pending_release, destroy = {}, {}, []
    late_calls, completed_calls, completed_after_destroy, cleanup_during_calls, reentrant_events = [], [], [], [], []
    completed_unadvise = completed_release = 0
    records = 0
    with Path(trace).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            match = DIAGNOSTIC.match(line.strip())
            if not match:
                continue
            tick, message = int(match.group(1)), match.group(2)
            parts = message.split()
            if not parts:
                continue
            kind = parts[0]
            if kind not in {"COM_BEGIN", "COM_END", "EVENT_BEGIN", "EVENT_END",
                            "DestroyNotify", "UNADVISE_BEGIN", "UNADVISE_END", "RELEASE_BEGIN", "RELEASE_END"}:
                continue
            records += 1
            if records > 100000 or len(calls) > 256 or len(parts) > 32:
                raise ValueError("COM trace exceeds the diagnostic budget")
            data = fields(parts[1:])
            if kind == "COM_BEGIN":
                seq, thread, depth, closing = (int(data[key]) for key in ("seq", "thread", "depth", "closing"))
                nested = sum(call["thread"] == thread for call in calls.values())
                if seq in seen or depth != nested + 1 or closing not in (0, 1):
                    raise ValueError("invalid or duplicate COM begin")
                seen.add(seq)
                calls[seq] = {"sequence": seq, "thread": thread, "depth": depth, "method": data["method"],
                              "begin_tick": tick, "closing_at_begin": bool(closing)}
                if closing:
                    late_calls.append({"sequence": seq, "method": data["method"], "tick": tick})
            elif kind == "COM_END":
                seq, thread, depth = (int(data[key]) for key in ("seq", "thread", "depth"))
                call = calls.get(seq)
                nested = [key for key, value in calls.items() if value["thread"] == thread]
                closing = int(data["closing"])
                if (not call or not nested or nested[-1] != seq or call["thread"] != thread
                        or call["depth"] != depth or tick < call["begin_tick"] or closing not in (0, 1)):
                    raise ValueError("unmatched COM end")
                del calls[seq]
                completed_calls.append({"sequence": seq, "method": call["method"], "thread": thread,
                                        "begin_tick": call["begin_tick"], "end_tick": tick,
                                        "closing_at_end": bool(closing), "hr": data.get("hr")})
                if destroy and call["begin_tick"] <= destroy[-1]["tick"] <= tick:
                    completed_after_destroy.append({"sequence": seq, "method": call["method"],
                                                    "begin_tick": call["begin_tick"], "end_tick": tick,
                                                    "hr": data.get("hr")})
            elif kind == "EVENT_BEGIN":
                thread, depth = int(data["thread"]), int(data["depth"])
                events.setdefault(thread, []).append({"id": data["id"], "depth": depth})
                if depth:
                    reentrant_events.append({"id": data["id"], "thread": thread, "depth": depth, "tick": tick})
            elif kind == "EVENT_END":
                thread = int(data["thread"])
                stack = events.get(thread, [])
                if not stack or stack[-1]["id"] != data["id"] or stack[-1]["depth"] != int(data["depth"]):
                    raise ValueError("unmatched event end")
                stack.pop()
            elif kind == "DestroyNotify":
                active_events = [(thread, stack[-1]) for thread, stack in events.items() if stack]
                if len(active_events) != 1:
                    raise ValueError("DestroyNotify lacks an unambiguous active event")
                thread, event = active_events[0]
                current = [dict(call) for call in calls.values() if call["thread"] == thread]
                if event["depth"] != len(current):
                    raise ValueError("event depth and active COM calls disagree")
                destroy.append({"tick": tick, "thread": thread, "event_id": event["id"], "inflight": current})
            elif kind in {"UNADVISE_BEGIN", "RELEASE_BEGIN"}:
                thread = int(data["thread"])
                pending = pending_unadvise if kind == "UNADVISE_BEGIN" else pending_release
                if thread in pending:
                    raise ValueError(f"duplicate {kind}")
                depth = int(data["depth"])
                pending[thread] = {"thread": thread, "begin_tick": tick, "depth": depth}
                if depth:
                    cleanup_during_calls.append({"kind": kind, "thread": thread, "tick": tick, "depth": depth})
            elif kind in {"UNADVISE_END", "RELEASE_END"}:
                thread = int(data["thread"])
                pending = pending_unadvise if kind == "UNADVISE_END" else pending_release
                start = pending.pop(thread, None)
                if not start or tick < start["begin_tick"]:
                    raise ValueError(f"unmatched {kind}")
                if kind == "UNADVISE_END":
                    completed_unadvise += 1
                else:
                    completed_release += 1
    complete = session.get("status") == "PASSED" and session.get("exit") == 0
    valid_source = session.get("source_intact") is True and session.get("discarded_matches") == 0
    event_pending = sum(map(len, events.values()))
    if not records or not destroy or not valid_source:
        verdict = "INCONCLUSIVE"
    elif (complete and not calls and not pending_unadvise and not pending_release and not event_pending
          and completed_unadvise and completed_release and not cleanup_during_calls):
        verdict = "OBSERVED_COMPLETED"
    elif not complete and (calls or pending_unadvise or pending_release or event_pending):
        verdict = "INTERRUPTED_WITH_OUTSTANDING_OPERATIONS"
    else:
        verdict = "INCONCLUSIVE"
    return {"verdict": verdict, "session_status": session.get("status"), "exit": session.get("exit"),
            "source_intact": session.get("source_intact"), "discarded_matches": session.get("discarded_matches"),
            "destroy_events": destroy, "completed_calls": completed_calls, "completed_after_destroy": completed_after_destroy,
            "reentrant_events": reentrant_events,
            "late_calls": late_calls, "outstanding_calls": list(calls.values()),
            "outstanding_unadvise": list(pending_unadvise.values()), "outstanding_release": list(pending_release.values()),
            "completed_unadvise": completed_unadvise, "completed_release": completed_release,
            "cleanup_during_calls": cleanup_during_calls, "outstanding_events": event_pending,
            "limitations": ["Trace records are observations from an instrumented bridge and may affect timing.",
                            "An in-flight COM call at DestroyNotify is not, by itself, a failure.",
                            "The session does not cryptographically bind this diagnostic log."]}


def collect(runs):
    reports, seen = [], {}
    duplicates = 0
    for run in runs:
        session_path, trace_path = run / "session.json", run / "bridge.log"
        if (not session_path.is_file() or session_path.stat().st_size > 8 << 20 or
                not trace_path.is_file() or trace_path.stat().st_size > 64 << 20):
            raise ValueError("Missing or oversized COM session")
        session = json.loads(session_path.read_text(encoding="utf-8"))
        session_hash, trace_hash = sha(session_path), sha(trace_path)
        observation = analyze(session, trace_path)
        if session_hash in seen:
            if seen[session_hash] != trace_hash:
                raise ValueError("identical session reports have different unbound bridge traces")
            duplicates += 1
            continue
        seen[session_hash] = trace_hash
        reports.append({"session_sha256": session_hash, "trace_sha256": trace_hash, "result": observation,
                        "version": session.get("identity", {}).get("package_version")})
    return {"schema": 1, "duplicates_removed": duplicates, "runs": reports}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = collect(args.run)
        data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        args.out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as output:
            output.write(data)
        print(json.dumps([row["result"]["verdict"] for row in result["runs"]]))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"Lifecycle evidence: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
