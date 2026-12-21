#!/usr/bin/env python3
"""Build a local component registry from named live scanner captures."""

import argparse
from collections import defaultdict
import hashlib
import json
import re
import unicodedata
from pathlib import Path


def source_groups(report):
    if "windows" in report:
        yield "win32", report["windows"], "hwnd"
    for source in ("uia_raw", "msaa"):
        if source in report:
            yield source, report[source]["nodes"], "node"


def normalized_title(value):
    text = " ".join(unicodedata.normalize("NFC", value or "").casefold().split())
    if text.startswith("solidworks") and " - " in text:
        return text.split(" - ", 1)[0]
    if re.fullmatch(r".+\.sld(?:prt|asm|drw)(?:\s*\*)?", text):
        return "<document>"
    return text


def description(source, node):
    class_name = node.get("class") or ""
    tokens = class_name.split(":")
    family = f"Afx:{tokens[2]}" if len(tokens) >= 3 and tokens[0] == "Afx" else class_name
    if source == "win32":
        control = node.get("control_id")
        if isinstance(control, int) and 0 < control < 65536:
            return family, f"control:{control}"
        return family, normalized_title(node.get("title"))
    role = node.get("role", node.get("type"))
    identifier = node.get("automation_id")
    if identifier:
        return family, role, f"automation:{identifier}"
    return family, role, normalized_title(node.get("name"))


def spatial_order(node):
    bounds = node.get("frame_relative_bounds") or node.get("bounds")
    if isinstance(bounds, list) and len(bounds) == 4 and all(isinstance(n, int) for n in bounds):
        return bounds[1], bounds[0], bounds[3] - bounds[1], bounds[2] - bounds[0]
    return float("inf"), float("inf"), 0, 0


def collect(registry, state, source, nodes, key):
    by_parent = defaultdict(list)
    captured = {entry[key] for entry in nodes}
    if len(captured) != len(nodes):
        raise ValueError(f"duplicate node in {source} capture")
    visited = set()
    for node in nodes:
        parent = node.get("parent")
        by_parent[parent if parent in captured else None].append(node)

    def visit(parent_key, hierarchy, parent_id):
        counts = defaultdict(int)
        for node in sorted(by_parent[parent_key], key=spatial_order):
            original = node[key]
            visited.add(original)
            label = description(source, node)
            counts[label] += 1
            address = hierarchy + [(label, counts[label])]
            identity = json.dumps([source, address], ensure_ascii=False, separators=(",", ":"))
            component_id = hashlib.sha256(identity.encode()).hexdigest()
            component = registry.setdefault(component_id, {
                "id": component_id,
                "parent": parent_id,
                "source": source,
                "label": label,
                "identity": "control-or-semantic-ancestry",
                "statuses": {
                    "detected": True,
                    "scanned": True,
                    "reproduced": False,
                    "connected": False,
                    "tested": False,
                },
                "fallback": "original",
                "observations": [],
            })
            observation = {field: value for field, value in node.items() if field not in (key, "parent")}
            component["observations"].append({"state": state, **observation})
            visit(original, address, component_id)

    visit(None, [], None)
    if visited != captured:
        raise ValueError(f"unreachable nodes in {source} capture")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("captures", nargs="+", metavar="STATE=JSON")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    registry = {}
    states = set()
    providers = []
    for argument in sorted(args.captures):
        state, separator, input_path = argument.partition("=")
        if not state or not separator or not input_path:
            parser.error("expected STATE=JSON for each capture")
        if state in states:
            parser.error(f"duplicate capture state: {state}")
        report = json.loads(Path(input_path).read_text(encoding="utf-8"))
        if report.get("ok") is not True:
            parser.error(f"{input_path} has no successful scan")
        states.add(state)
        for source, nodes, key in source_groups(report):
            collect(registry, state, source, nodes, key)
            provider = report.get(source, {}) if source != "win32" else report
            providers.append({
                "state": state, "source": source, "count": len(nodes),
                "hresult": provider.get("hresult"), "truncated": bool(provider.get("truncated")),
            })

    output = {
        "schema": 2,
        "states": sorted(states),
        "coverage": providers,
        "components": sorted(registry.values(), key=lambda item: item["id"]),
    }
    rendered = json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(rendered + "\n")
    print(f"{len(registry)} components across {len(states)} observed states")


if __name__ == "__main__":
    main()
