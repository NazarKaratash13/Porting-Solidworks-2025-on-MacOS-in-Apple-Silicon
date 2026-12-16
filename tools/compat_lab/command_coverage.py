"""Summarize observed command transitions without treating a catalog as tested functionality."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from .capture import sha
from .explorer import evidence_manifest
from .explorer_evidence import phases


def load(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def inspect(directory):
    directory = Path(directory).resolve(strict=True)
    session_file, catalog_file, graph_file = (directory / name for name in ("session.json", "catalog.json", "graph.json"))
    session, catalog, graph = (load(path) for path in (session_file, catalog_file, graph_file))
    case = session["case"]
    commands, edges = catalog["commands"], graph["edges"]
    if (session.get("status") != "PASSED" or session.get("exit") != 0 or not session.get("source_intact")
            or session.get("discarded_matches") != 0):
        raise ValueError(f"{directory.name}: incomplete session or changed input")
    if not isinstance(commands, dict) or not all(isinstance(name, str) and type(value) is int
                                                  for name, value in commands.items()):
        raise ValueError(f"{directory.name}: invalid command catalog")
    if (len(commands) != case["catalog_names"] or catalog["revision"] != session["revision"]
            or case["revision"] != session["revision"]):
        raise ValueError(f"{directory.name}: catalog and session disagree")
    if "executed" in case and case["executed"] != len(edges):
        raise ValueError(f"{directory.name}: missing transitions")
    if "planned" in case and (type(case["planned"]) is not int or case["planned"] < len(edges)):
        raise ValueError(f"{directory.name}: invalid planned transition count")
    if dict(Counter(edge["status"] for edge in edges)) != case["statuses"]:
        raise ValueError(f"{directory.name}: transition statuses disagree with the session")
    spans = phases(session)
    names = [name for name, start, end in spans if start <= end]
    if len(names) != len(edges) or len(set(names)) != len(names):
        raise ValueError(f"{directory.name}: command phase markers are incomplete")
    recorded = {"catalog": case.get("catalog_sha256"), "graph": case.get("graph_sha256")}
    actual = {"catalog": sha(catalog_file), "graph": sha(graph_file)}
    if any(recorded[key] is not None and recorded[key] != actual[key] for key in recorded):
        raise ValueError(f"{directory.name}: catalog or graph hash mismatch")
    manifest = evidence_manifest(directory, edges)
    if case.get("evidence_sha256") is not None and case["evidence_sha256"] != manifest:
        raise ValueError(f"{directory.name}: transition evidence hash mismatch")
    binding = {key: "BOUND" if recorded[key] is not None else "LEGACY_UNBOUND" for key in recorded}
    binding["evidence"] = "BOUND" if case.get("evidence_sha256") is not None else "LEGACY_UNBOUND"
    fixture = case.get("fixture_sha256")
    comparable = (all(value == "BOUND" for value in binding.values()) and isinstance(fixture, str)
                  and re.fullmatch(r"[0-9a-f]{64}", fixture))
    seen_edges = set()
    observations = []
    history = []
    for edge in edges:
        name, identifier = edge["command"], edge["evidence"]
        if (name not in commands or commands[name] != edge["id"] or not isinstance(identifier, str)
                or not re.fullmatch(r"edge-[0-9]+", identifier) or identifier in seen_edges or identifier not in names):
            raise ValueError(f"{directory.name}: invalid transition identity")
        seen_edges.add(identifier)
        prefix = identifier + "/"
        evidence = {path[len(prefix):]: digest for path, digest in manifest.items() if path.startswith(prefix)}
        scenario = None
        source = edge.get("from")
        nodes = graph.get("nodes", {})
        if (comparable and edge.get("family") in {"orientation", "display"} and "expected" in edge
                and edge["status"] in {"VERIFIED_EFFECT", "ANOMALY_EFFECT"}
                and isinstance(nodes, dict) and isinstance(source, str) and source in nodes
                and hashlib.sha256(json.dumps(nodes[source], sort_keys=True).encode()).hexdigest()[:14] == source):
            key = {"fixture_sha256": fixture, "context": edge["context"], "command": name,
                   "family": edge["family"], "expected": edge["expected"], "source": source, "history": history}
            scenario = hashlib.sha256(json.dumps(key, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        observations.append({"command": name, "context": edge["context"], "outcome": edge["status"],
                             "edge": identifier, "evidence": evidence, "scenario_sha256": scenario})
        history.append({key: edge.get(key) for key in ("context", "command", "family", "status", "expected")})
    return {"session_sha256": sha(session_file), "identity": session["identity"], "revision": session["revision"],
            "catalog_sha256": actual["catalog"], "graph_sha256": actual["graph"], "binding": binding,
            "commands": commands, "observations": observations}


def summarize(directories):
    if not directories:
        raise ValueError("At least one live Explorer run is required")
    groups, sessions = {}, set()
    for directory in directories:
        run = inspect(directory)
        if run["session_sha256"] in sessions:
            continue
        sessions.add(run["session_sha256"])
        identity = {"revision": run["revision"], "package": run["identity"]}
        command_index = hashlib.sha256(json.dumps(run["commands"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        group = groups.setdefault(key, {"identity": identity, "command_index_sha256": command_index,
                                        "runs": [], "commands": {}})
        if group["command_index_sha256"] != command_index:
            raise ValueError("Command catalogs differ within the same release identity")
        group["runs"].append({name: run[name] for name in ("session_sha256", "catalog_sha256", "graph_sha256", "binding")})
        for name, value in run["commands"].items():
            item = group["commands"].setdefault(name, {"id": value, "observations": []})
            if item["id"] != value:
                raise ValueError("A command identifier changed within the same release identity")
        for observation in run["observations"]:
            group["commands"][observation["command"]]["observations"].append(
                {key: value for key, value in observation.items() if key != "command"}
                | {"session_sha256": run["session_sha256"]})
    for group in groups.values():
        for item in group["commands"].values():
            outcomes = defaultdict(lambda: {"ok": set(), "anomaly": set()})
            for observation in item["observations"]:
                outcome, scenario, run = observation["outcome"], observation["scenario_sha256"], observation["session_sha256"]
                if scenario and outcome == "VERIFIED_EFFECT":
                    outcomes[scenario]["ok"].add(run)
                elif scenario and outcome == "ANOMALY_EFFECT":
                    outcomes[scenario]["anomaly"].add(run)
            if any(success_run != anomaly_run for context in outcomes.values()
                   for success_run in context["ok"] for anomaly_run in context["anomaly"]):
                item["status"] = "FLAKY"
            elif any(row["outcome"] in {"VERIFIED_EFFECT", "OBSERVED_UI"} or row["outcome"].startswith("ANOMALY_")
                     for row in item["observations"]):
                item["status"] = "PARTIAL"
            else:
                item["status"] = "NOT TESTED"
        group["counts"] = dict(Counter(item["status"] for item in group["commands"].values()))
    return {"schema": 2, "groups": groups,
            "limitations": ["Enumeration names include aliases and are not a count of complete CAD features.",
                            "A transition does not establish full functional coverage.",
                            "Legacy runs without bound catalog and graph hashes retain unverified provenance.",
                            "Recorded hashes detect later changes but do not authenticate their producer.",
                            "FLAKY requires matching recorded fixture, command history, source state and effect oracle; it remains a candidate for review.",
                            "Anomalies require independent reproduction and review."]}
