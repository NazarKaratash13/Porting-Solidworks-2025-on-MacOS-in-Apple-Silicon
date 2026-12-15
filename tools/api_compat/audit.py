"""Combine import reachability, captured PE exports and source evidence without claiming runtime proof."""
from collections import Counter
import json
from pathlib import Path
import tempfile
import subprocess

from . import image, store
from .catalog import WINDOW_DLLS
from .resolve import Resolver, metadata
from .source import source_view

CONTRACTS = Path(__file__).with_name("contracts.json")
PINNED_SOURCE_ARCHIVES = {
    "4baf68bd767aff04f3671cb8a80adca41c9a3eaf":
        "ae4bbbff30552ce2801c73eb22b57e13612f05437f59b774ed4a9fd6e018feb9"
}
WINDOW_DRIVERS = (
    ("create", "winemac.drv", "macdrv_create_win_data"),
    ("create-cocoa", "winemac.drv", "create_cocoa_window"),
    ("destroy", "winemac.drv", "macdrv_DestroyWindow"),
    ("geometry", "winemac.drv", "macdrv_WindowPosChanging"),
    ("geometry", "winemac.drv", "macdrv_WindowPosChanged"),
    ("focus", "winemac.drv", "macdrv_window_got_focus"),
    ("render", "winemac.drv", "macdrv_surface_flush"),
)


def classify(library, binary, code, name):
    if binary == "missing-export":
        return "MISSING", ["Export absent from the predicted PE provider"]
    if binary == "activation-context-dependent":
        return "PARTIAL", ["Default module lacks the export, while an indexed side-by-side candidate has it"]
    if binary != "export-present":
        return "UNKNOWN", [f"Unresolved loader route: {binary}"]
    specs = code.get("entries", [])
    bodies = code.get("bodies", [])
    if specs and all(entry["kind"] == "stub" for entry in specs):
        return "STUB", ["All eligible spec entries declare a stub"]
    if bodies and all(item["body_stub"] for item in bodies):
        return "STUB", ["Only empty or unconditional failure bodies found"]
    if (library, name) == ("glu32.dll", "gluNewNurbsRenderer") and bodies and all(
            item["constant"] in {"NULL", "0"} and "error_diagnostic" in item["markers"] for item in bodies):
        return "STUB", ["The renderer constructor has no successful path"]
    signals = {signal for item in bodies for signal in item["markers"]} - {"FIXME", "error_diagnostic"}
    if signals:
        return "PARTIAL", sorted(signals)
    if any(item.get("abi_candidates") for item in bodies):
        return "SUSPECTED_MISMATCH", ["Potential floating-point register-class discrepancy between spec and C"]
    if any(item["constant"] is not None and item["unused_candidates"] and "FIXME" in item["markers"]
           for item in bodies):
        return "SUSPECTED_MISMATCH", ["Constant return with apparently unused inputs and a diagnostic"]
    if bodies or any(entry["kind"] != "stub" for entry in specs):
        return "IMPLEMENTED_UNVERIFIED", []
    return "UNKNOWN", ["Export exists but implementation could not be tied to source"]


def source_tree(archive, target, revision):
    if image.digest(archive) != PINNED_SOURCE_ARCHIVES.get(revision):
        raise ValueError(f"Unrecognized SHA-256 for Wine source revision {revision}")
    subprocess.run(["tar", "-xf", archive, "-C", target], check=True, timeout=100)
    tree = next((p for p in Path(target).iterdir() if p.name.endswith(revision) and
                 (p / "dlls/user32/user32.spec").is_file()), None)
    if tree is None:
        raise ValueError("Pinned archive did not contain the expected Wine source tree")
    return tree


def selected(db, dlls, add_exports, source):
    libraries = {image.dll(name) for name in dlls}
    if libraries:
        markers = ",".join("?" * len(libraries))
        imported = store.rows(
            db, f"SELECT p.dll,p.symbol,p.kind,m.path,m.machine,m.id AS importer FROM imp p "
            f"JOIN image m ON m.id=p.image_id WHERE p.dll IN ({markers}) "
            f"GROUP BY p.dll,p.symbol,p.kind,m.id ORDER BY p.dll,p.symbol,m.path", sorted(libraries))
    else:
        imported = store.rows(db, "SELECT p.dll,p.symbol,p.kind,m.path,m.machine,m.id AS importer,1 AS count "
                                  "FROM imp p JOIN image m ON m.id=p.image_id GROUP BY p.dll,p.symbol,p.kind,m.id "
                                  "ORDER BY p.dll,p.symbol,m.path")
    if add_exports:
        if not libraries:
            raise ValueError("--all-exports requires an explicit library scope")
        existing = {(row["dll"], row["symbol"]) for row in imported}
        for library in sorted(libraries):
            _, specs = source.spec(library)
            for name in sorted(specs):
                if not name.startswith("#") and (library, name) not in existing:
                    imported.append({"dll": library, "symbol": name, "kind": "spec-only", "path": "audit.exe",
                                     "machine": "x64", "importer": None, "count": 0})
    return imported


def run(db, cohort, source_archive, libraries=WINDOW_DLLS, add_exports=False, mesa_glu=None):
    provenance = metadata(db, "cohort:" + cohort, {})
    if cohort not in metadata(db, "cohorts", []):
        raise ValueError(f"Unknown cohort: {cohort}")
    revision = provenance.get("wine_revision") or next(iter(PINNED_SOURCE_ARCHIVES))
    contracts = json.loads(CONTRACTS.read_text())
    resolver = Resolver(db, cohort)
    summaries = Counter()
    with tempfile.TemporaryDirectory(prefix="api-wine-src-") as work:
        source_dir = source_tree(source_archive, work, revision)
        with source_view(source_dir, provenance, mesa_glu) as (source, patches):
            from itertools import groupby
            items = selected(db, libraries, add_exports, source)
            for (lib, symbol), cohort_items in groupby(sorted(items, key=lambda row: (row["dll"], row["symbol"])),
                                                       key=lambda row: (row["dll"], row["symbol"])):
                variants = {}
                for item in cohort_items:
                    if item["kind"] == "pinvoke":
                        # CLR lookup and character-set probing are separate from the PE loader.
                        binding = {"state": "clr-binding-unobserved", "chain": []}
                    else:
                        binding = resolver.resolve(lib, symbol, item["path"], item["machine"])
                    chain = binding["chain"]
                    last = chain[-1] if chain else {}
                    provider = last.get("provider", {})
                    target_dll = last.get("dll", lib)
                    target_sym = (last.get("export") or {}).get("symbol") or last.get("symbol", symbol)
                    known_source = provider.get("role", "").startswith("wine:") or provider.get(
                        "role", "").startswith((f"{cohort}:pe:", f"{cohort}:native:glu32"))
                    if known_source:
                        evidence = source.symbol(target_dll, target_sym, item["machine"])
                    else:
                        evidence = {"entries": [], "bodies": []}
                    state, reasons = classify(target_dll, binding["state"], evidence, target_sym)
                    if any(node.get("ambiguous") for node in chain):
                        state = "UNKNOWN"
                        reasons = [*reasons, "Competing application, prefix or staged module providers"]
                    route_key = store.dumps([state, item["machine"], binding])
                    if route_key not in variants:
                        variants[route_key] = {"status": state, "binding": binding, "source": evidence,
                                               "reasons": reasons, "importer_ids": set(), "import_kinds": set(),
                                               "machine": item["machine"]}
                    route = variants[route_key]
                    if item["importer"] is not None:
                        route["importer_ids"].add(item["importer"])
                    route["import_kinds"].add(item["kind"])
                routes = list(variants.values())
                for route in routes:
                    for key in ("importer_ids", "import_kinds"):
                        route[key] = sorted(route[key])
                states = {route["status"] for route in routes}
                status = next(iter(states)) if len(states) == 1 else "PARTIAL"
                summaries[status] += 1
                detail = {"source_revision": revision, "routes": routes,
                          "contract": contracts.get(f"{lib}!{symbol}"), "binding_is_prediction": True,
                          "distinct_importers": len({i for route in routes for i in route["importer_ids"]})}
                db.execute("INSERT OR REPLACE INTO audit VALUES (?,?,?,?,?)",
                           (cohort, lib, symbol, status, store.dumps(detail)))
            driver = [{"phase": phase, "module": module, "symbol": symbol,
                       "evidence": source.symbol(module, symbol)["bodies"]}
                      for phase, module, symbol in WINDOW_DRIVERS]
            store.set_meta(db, f"audit:{cohort}", {"revision": revision,
                                                  "mesa_glu_sha256": image.digest(mesa_glu) if mesa_glu else None, "source_archive_sha256": image.digest(source_archive),
                                                  "patches": patches, "libraries": list(libraries),
                                                  "windows_driver": driver, "counts": dict(summaries)})
    return dict(summaries)


def unpack_row(row):
    return {**row, "detail": json.loads(row["detail"])}


def risks(db, cohort, maximum):
    data = [unpack_row(row) for row in store.rows(db, "SELECT * FROM audit WHERE cohort=?", (cohort,))]
    observations = {}
    for row in store.rows(db, "SELECT dll,symbol,COALESCE(json_extract(t.options,'$.origin'),'unknown') AS origin,"
                          "count(*) n FROM event e JOIN trace_run t ON t.id=e.run_id "
                          "WHERE kind IN ('call','contract') AND t.label=? GROUP BY dll,symbol,origin", (cohort,)):
        observations.setdefault((row["dll"],row["symbol"]), {})[row["origin"]] = row["n"]
    reviewed = {(row["dll"],row["symbol"]): row["status"] for row in store.rows(
        db, "SELECT dll,symbol,status FROM contract WHERE cohort=?", (cohort,))}
    points = {"CONFIRMED_MISMATCH": 9, "STUB": 7, "MISSING": 6, "PARTIAL": 4, "SUSPECTED_MISMATCH": 3}
    results = []
    for item in data:
        key = (item["dll"], item["symbol"])
        status = reviewed.get(key, item["status"])
        if status not in points:
            continue
        detail = item["detail"]
        imported = detail["distinct_importers"]
        observed = observations.get(key, {})
        severity = (detail["contract"] or {}).get("severity", 2)
        if not imported and not observed:
            continue
        score = 4*severity + points[status] + min(imported, 5) + min(observed.get("cad",0), 3)
        results.append({"dll": item["dll"], "symbol": item["symbol"], "static_status": item["status"],
                        "reviewed_status": reviewed.get(key), "score": score, "severity": severity,
                        "distinct_importers": imported, "observed_events_by_origin": observed,
                        "contract": detail["contract"], "cohort": cohort,
                        "reasons": sorted({r for route in detail["routes"] for r in route["reasons"]})})
    return sorted(results, key=lambda r: (-r["score"], r["dll"], r["symbol"]))[:maximum]
