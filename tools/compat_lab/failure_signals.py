"""Extract observed failure returns without assuming that inputs met the API contract."""
from collections import Counter
import json

ZERO_FAILURE = {
    "gdi32.dll!BitBlt": (0, 5),
    "gdi32.dll!CreateDIBSection": (1,),
    "gdi32.dll!CreateCompatibleBitmap": (0,),
    "gdi32.dll!SelectObject": (0, 1),
    "user32.dll!GetWindowRect": (0, 1),
    "user32.dll!SetWindowPos": (0,),
    "user32.dll!UpdateLayeredWindow": (0,),
}


def find(db, run_id, pid, spans, edges):
    cad = {row[0].casefold() for row in db.execute("SELECT DISTINCT name FROM image WHERE role='cad' AND error IS NULL")}
    contexts = {row["evidence"]: row for row in edges}
    pending, findings = {}, {}
    order = db.execute("SELECT kind,dll,symbol,line,thread,detail FROM event WHERE run_id=? "
                       "AND kind IN ('call','return') ORDER BY line", (run_id,))
    for row in order:
        key = f'{row["dll"]}!{row["symbol"]}'
        if key not in ZERO_FAILURE:
            continue
        detail = json.loads(row["detail"])
        owner = detail.get("pid")
        if owner is None or int(owner, 16) != pid:
            continue
        if row["kind"] == "call":
            arguments = [a.get("value") for a in detail["arguments"]]
            caller = detail.get("caller") or {}
            edge = next((name for name, start, end in spans if start < row["line"] <= end), None)
            if (edge and caller.get("module", "").casefold() in cad
                    and all(index < len(arguments) and arguments[index] for index in ZERO_FAILURE[key])):
                pending[row["line"]] = (edge, caller, arguments)
            continue
        call_line = detail.get("call_line")
        observed = pending.pop(call_line, None)
        if observed is None or detail.get("retval") != 0:
            continue
        edge_id, caller, arguments = observed
        edge = contexts[edge_id]
        location = (key, caller["module"], caller["rva"])
        signal = findings.setdefault(location, {"api": key, "status": "OBSERVED_FAILURE_RETURN",
                                               "caller": caller["module"], "return_rva": caller["rva"],
                                               "count": 0, "commands": Counter(), "examples": [],
                                               "replay": {"context": edge["context"], "command": edge["command"],
                                                          "run": run_id, "scope": "suspected contract failure"}})
        signal["count"] += 1
        signal["commands"][edge["command"]] += 1
        if len(signal["examples"]) < 8:
            signal["examples"].append({"edge": edge_id, "call_line": call_line, "return_line": row["line"],
                                       "thread": row["thread"], "arguments": arguments})
    return sorted(findings.values(), key=lambda item: (-len(item["commands"]), -item["count"], item["api"]))
