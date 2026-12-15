"""Tests for command selection and evidence classification, with no licensed inputs."""
import json
from pathlib import Path
import tempfile
import unittest

from tools.api_compat import image, store, trace
from tools.compat_lab import command_coverage, dashboard, explorer, explorer_evidence, failure_signals
from tools.compat_lab.capture import sha


def coverage_run(root, name, outcome="VERIFIED_EFFECT", context="part", bound=True):
    run = root / name
    edge_dir = run / "edge-01"
    edge_dir.mkdir(parents=True)
    edge = {"command": "swCommands_Front", "id": 161, "evidence": "edge-01",
            "status": outcome, "context": context}
    for filename in ("before.jsonl", "after.jsonl", "winevents.jsonl"):
        (edge_dir / filename).write_text(name + filename)
    if outcome.startswith("ANOMALY_"):
        (edge_dir / "replay.json").write_text("{}")
    catalog = {"revision": "33.5.0", "commands": {"swCommands_Front": 161, "swCommands_Other": 162}}
    (run / "catalog.json").write_text(json.dumps(catalog))
    (run / "graph.json").write_text(json.dumps({"edges": [edge]}))
    case = {"revision": "33.5.0", "catalog_names": 2, "statuses": {outcome: 1}, "planned": 1, "executed": 1}
    if bound:
        case.update({"catalog_sha256": sha(run / "catalog.json"), "graph_sha256": sha(run / "graph.json"),
                     "evidence_sha256": explorer.evidence_manifest(run, [edge])})
    session = {"status": "PASSED", "exit": 0, "source_intact": True, "discarded_matches": 0,
               "revision": "33.5.0", "identity": {"version": "0.7.5"}, "case": case,
               "marks": [{"phase": "edge-01-start", "line": 1}, {"phase": "edge-01-end", "line": 2}]}
    (run / "session.json").write_text(json.dumps(session))
    return run


class ExplorerTests(unittest.TestCase):
    def test_command_coverage_deduplicates_and_does_not_claim_full_functionality(self):
        with tempfile.TemporaryDirectory() as work:
            run = coverage_run(Path(work), "first")
            group = next(iter(command_coverage.summarize([run, run])["groups"].values()))
            self.assertEqual(group["counts"], {"PARTIAL": 1, "NOT TESTED": 1})
            self.assertEqual(len(group["runs"]), 1)
            self.assertEqual(group["runs"][0]["binding"]["evidence"], "BOUND")

    def test_command_coverage_detects_changed_evidence(self):
        with tempfile.TemporaryDirectory() as work:
            run = coverage_run(Path(work), "first")
            (run / "edge-01" / "before.jsonl").write_text("changed")
            with self.assertRaisesRegex(ValueError, "evidence hash mismatch"):
                command_coverage.summarize([run])

    def test_command_coverage_keeps_old_provenance_and_contexts_separate(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            good = coverage_run(root, "good", bound=False)
            other_context = coverage_run(root, "other", "ANOMALY_EFFECT", "sketch")
            group = next(iter(command_coverage.summarize([good, other_context])["groups"].values()))
            self.assertEqual(group["commands"]["swCommands_Front"]["status"], "PARTIAL")
            self.assertEqual(group["runs"][0]["binding"]["evidence"], "LEGACY_UNBOUND")
            same_context = coverage_run(root, "same", "ANOMALY_EFFECT")
            group = next(iter(command_coverage.summarize([good, same_context])["groups"].values()))
            self.assertEqual(group["commands"]["swCommands_Front"]["status"], "FLAKY")

    def test_selects_installed_commands_and_never_uses_an_unknown_command(self):
        names = {"swCommands_Front": 161, "swCommands_Wireframe": 334, "swCommands_Measure": 92,
                 "swCommands_DebugSomething": 980002}
        plan = explorer.plan(names, ["part", "sketch"], 20)
        self.assertIn(("part", "swCommands_Measure", "panel"), plan)
        self.assertNotIn(("sketch", "swCommands_Measure", "panel"), plan)
        self.assertNotIn("swCommands_DebugSomething", [name for _, name, _ in plan])
        with self.assertRaises(ValueError):
            explorer.plan(names, ["part"], 1, "swCommands_DebugSomething")

    def test_hidden_mass_output_cannot_confirm_volume(self):
        row = {"hwnd": 40, "visible": False, "content": "Volume = 10.00 cubic millimeters"}
        self.assertEqual(explorer.compare_volume([row], 1e-8)["status"], "NOT TESTED")
        row["visible"] = True
        self.assertEqual(explorer.compare_volume([row], 1.00001e-8)["status"], "MATCH")
        self.assertEqual(explorer.compare_volume([row], 1.5e-8)["status"], "MISMATCH")

    def test_unobserved_targets_stay_separate(self):
        audit = [{"status": "STUB", "detail": "{}", "dll": "user32.dll", "symbol": x}
                 for x in ("First", "Second", "Third")]
        ledger = explorer_evidence.classify(audit, {"user32.dll!First", "user32.dll!Second"},
                                            explorer.Counter({"user32.dll!First": 2}), explorer.Counter(), {}, {})
        self.assertEqual([x["runtime_status"] for x in ledger],
                         ["OBSERVED_IN_CAD", "TRACED_UNOBSERVED", "NOT_TRACED"])

    def test_cocoa_bounds_are_a_candidate_not_an_identity(self):
        main = {"kind": "window", "parent": 0, "visible": True, "hwnd": 123, "rect": [0, 0, 1600, 1200]}
        child = {"kind": "window", "parent": 0, "visible": True, "hwnd": 124, "rect": [200, 200, 600, 400]}
        cocoa = {"windows": [{"layer": 0, "id": 10, "bounds": [10, 10, 810, 610]},
                             {"layer": 0, "id": 11, "bounds": [110, 110, 310, 210]}]}
        rows = explorer_evidence.projected_windows([main, child], cocoa)
        self.assertEqual(rows[1]["cocoa_ids"], [11])
        self.assertEqual(rows[1]["status"], "MATCHING_BOUNDS")

    def test_failed_calls_need_a_resolved_cad_caller_and_matched_return(self):
        with tempfile.TemporaryDirectory() as work, store.create(Path(work) / "trace.db") as db:
            db.execute("INSERT INTO image(role,path,name) VALUES ('cad','slduiu.dll','slduiu.dll')")
            db.execute("INSERT INTO trace_run(id,label) VALUES (1,'live')")
            caller = {"module": "slduiu.dll", "rva": 0x8db8ba}
            args = trace.raw_arguments("gdi32.dll", "BitBlt", "42,0,0,10,10,43,0,0,6fff00cc0020")
            call = {"pid": "4a", "caller": caller, "arguments": args}
            rows = [(1, "call", call), (2, "return", {"pid": "4a", "call_line": 1, "retval": 0}),
                    (3, "call", call | {"pid": "4b"}),
                    (4, "return", {"pid": "4b", "call_line": 3, "retval": 0}),
                    (5, "call", call), (6, "return", {"pid": "4a", "call_line": 5, "retval": 1}),
                    (7, "return", {"pid": "4a", "call_line": None, "retval": 0})]
            db.executemany("INSERT INTO event(run_id,line,kind,dll,symbol,detail) "
                           "VALUES (1,?,?,'gdi32.dll','BitBlt',?)",
                           ((line, kind, store.dumps(detail)) for line, kind, detail in rows))
            findings = failure_signals.find(db, 1, 0x4a, [("edge-01", 0, 7)],
                                            [{"evidence": "edge-01", "command": "Front", "context": "part"}])
            self.assertEqual(len(findings), 1)
            finding = findings[0]
            self.assertEqual(finding["status"], "OBSERVED_FAILURE_RETURN")
            self.assertEqual(finding["commands"], {"Front": 1})
            self.assertEqual(finding["examples"][0]["arguments"][-1], 0x00cc0020)

    def test_normalizes_unsigned_dword_before_a_contract_review(self):
        dib = trace.raw_arguments("gdi32.dll", "CreateDIBSection", "1,2,0,3,0,100000000")
        self.assertEqual(dib[-1], {"index": 5, "type": "DWORD", "value": 0, "redacted": False})

    def test_legacy_ne_is_not_a_pe_parse_failure(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "legacy.dll"
            header = bytearray(160)
            header[:2] = b"MZ"
            header[60:64] = (96).to_bytes(4, "little")
            header[96:98] = b"NE"
            path.write_bytes(header)
            self.assertTrue(image.is_legacy_ne(path))
            header[96:98] = b"PE"
            path.write_bytes(header)
            self.assertFalse(image.is_legacy_ne(path))

    def test_byte_identical_reports_count_once(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            first, copy = root / "report.json", root / "report-copy.json"
            first.write_text(json.dumps({"cohort": "v0.7.5", "audit": {}, "inventory": {"statistics": {}},
                                         "risks": [], "observation_runs": []}))
            copy.write_bytes(first.read_bytes())
            result = dashboard.aggregate(root / "out", [], [first, copy], [])
            self.assertEqual(result["duplicates_removed"]["api"], 1)
            self.assertEqual(len(result["api"]), 1)


if __name__ == "__main__":
    unittest.main()
