"""Tests for the deterministic defect triage of the Compatibility Laboratory (no CAD, no Wine needed)."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.compat_lab import triage

ROOT = Path(__file__).resolve().parent.parent

RUN_A = """\
0024:err:module:import_dll Library MSVCR120.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS Corp\\\\SOLIDWORKS\\\\swdocmgr.dll") not found
0024:err:module:import_dll Library MSVCR120.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS Corp\\\\SOLIDWORKS\\\\other.dll") not found
0130:fixme:listview:ListViewWndProc unknown msg 109d wp=00000001 lp=00000000
0130:fixme:listview:ListViewWndProc unknown msg 10af wp=00000000 lp=00000000
0130:fixme:listview:ListViewWndProc unknown msg 109d wp=00000000 lp=00000000
0140:trace:msg:peek_message Unhandled exception text inside a trace must be ignored
0140:warn:ole:something timed out but only a warning
0150:err:odbc:SQLConnectW driver not found
0150:fixme:ntdll:NtQuerySystemInformation info_class 0x4a stub
00a8:err:bitmap:CreateDIBSection invalid bitmap info width 0 height 46
00a8:err:bitmap:CreateDIBSection invalid bitmap info width 0 height 12
00b0:err:ole:CoGetClassObject class {A4B5D6E7-1111-2222-3333-444455556666} not registered
SOLIDWORKS closed its window but did not quit; its process is ended now.
"""

RUN_B = """\
0024:err:module:import_dll Library MSVCR120.dll (which is needed by L"C:\\\\users\\\\nazar\\\\x.dll") not found
00b0:err:ole:CoGetClassObject class {a4b5d6e7-1111-2222-3333-444455556666} not registered
00c4:err:sync:RtlpWaitForCriticalSection section 0x7bc5e880 "menu.c: menu_section" wait timed out in thread 00c4, blocked by 0024, retrying (60 sec)
wine: Unhandled page fault on read access to 0000000000000000 at address 00006FFFFF4A2B10 (thread 00c4), starting debugger...
SOLIDWORKS closed its window but did not quit; its process is ended now.
/Users/nazar/Library/Logs/thing.txt was opened
"""


class TriageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "logs").mkdir()
        (self.root / "logs/session-a.log").write_text(RUN_A, encoding="utf-8")
        (self.root / "logs/session-b.log").write_text(RUN_B, encoding="utf-8")

    def run_triage(self, name, **kwargs):
        kwargs.setdefault("logs", [self.root / "logs"])
        return triage.run(self.root / name, **kwargs)

    def group(self, result, needle):
        found = [g for g in result["groups"] if needle in g["signature"]]
        self.assertEqual(len(found), 1, [g["signature"] for g in result["groups"]])
        return found[0]

    def test_repeats_collapse_and_spread_counts_runs(self):
        result = self.run_triage("t")
        dll = self.group(result, "msvcr120.dll")
        self.assertEqual((dll["category"], dll["count"], dll["spread"]), ("MISSING_DLL", 3, 2))
        com = self.group(result, "{a4b5d6e7-1111-2222-3333-444455556666}")
        self.assertEqual((com["category"], com["count"], com["spread"]), ("COM_OLE", 2, 2))
        hang = self.group(result, "closed its window")
        self.assertEqual((hang["category"], hang["severity"], hang["count"]), ("HANG_SHUTDOWN", "critical", 2))

    def test_listview_messages_are_decoded_and_kept_apart(self):
        result = self.run_triage("t")
        enable = self.group(result, "LVM_ENABLEGROUPVIEW")
        self.assertEqual(enable["count"], 2)
        self.group(result, "LVM_ISGROUPVIEWENABLED")

    def test_variable_values_do_not_split_groups(self):
        result = self.run_triage("t")
        dib = self.group(result, "CreateDIBSection")
        self.assertEqual((dib["category"], dib["count"]), ("GDI_GRAPHICS", 2))

    def test_interface_pointer_ids_do_not_split_groups(self):
        # IPIDs carry the apartment's pid and tid, so every run prints new ones.
        (self.root / "logs/session-c.log").write_text(
            "02e0:err:ole:get_stub_manager_from_ipid not found for ipid {0000000e-02e0-02dc-8075-988ff46cdc39}\n"
            "0310:err:ole:get_stub_manager_from_ipid not found for ipid {00000027-0310-02dc-a085-e6871e64575b}\n",
            encoding="utf-8")
        result = self.run_triage("t")
        stub = self.group(result, "get_stub_manager_from_ipid")
        self.assertEqual((stub["signature"].endswith("{ipid}"), stub["count"]), (True, 2))
        self.group(result, "{a4b5d6e7-1111-2222-3333-444455556666}")   # class IDs stay as they are

    def test_warn_and_trace_lines_are_not_defects(self):
        result = self.run_triage("t")
        self.assertFalse([g for g in result["groups"] if "must be ignored" in g["signature"]])
        self.assertFalse([g for g in result["groups"] if "only a warning" in g["signature"]])

    def test_crash_records_what_came_before(self):
        result = self.run_triage("t")
        crash = self.group(result, "page fault on read access")
        self.assertEqual((crash["category"], crash["severity"]), ("CRASH", "critical"))
        before = [item["signature"] for item in crash["preceded_by"]]
        self.assertTrue(any("menu_section" in s for s in before), before)
        deadlock = self.group(result, "menu_section")
        self.assertEqual(deadlock["category"], "HANG_DEADLOCK")
        self.assertTrue(any("menu_section" in r["signature"] for r in result["root_causes"]))

    def test_user_names_do_not_reach_the_report(self):
        result = self.run_triage("t")
        text = json.dumps(result) + (self.root / "t/AGENT_BRIEF.md").read_text(encoding="utf-8")
        self.assertNotIn("nazar", text)

    def test_baseline_marks_fixed_known_new_and_regressed(self):
        first = self.run_triage("first", logs=[self.root / "logs/session-a.log"])
        self.assertTrue(first["gate"]["failed"])
        (self.root / "fixed.log").write_text(RUN_A.replace("SOLIDWORKS closed its window but did not quit; its process is ended now.\n", ""))
        second = self.run_triage("second", logs=[self.root / "fixed.log"], baseline=self.root / "first/triage.json")
        self.assertEqual(self.group(second, "closed its window")["status"], "FIXED")
        self.assertEqual(self.group(second, "msvcr120.dll")["status"], "KNOWN")
        self.assertFalse(second["gate"]["failed"])
        third = self.run_triage("third", logs=[self.root / "logs/session-a.log"], baseline=self.root / "second/triage.json")
        self.assertEqual(self.group(third, "closed its window")["status"], "REGRESSED")
        self.assertTrue(third["gate"]["failed"])
        self.assertIn("Регрессии", (self.root / "third/AGENT_BRIEF.md").read_text(encoding="utf-8"))

    def test_expected_signatures_never_fail_the_gate(self):
        rules = json.loads(triage.RULES.read_text(encoding="utf-8"))
        rules["expected"] = [{"signature": "hang.shutdown", "reason": "test"}, "err:module:import_dll",
                             "err:ole:CoGetClassObject"]
        path = self.root / "rules.json"
        path.write_text(json.dumps(rules), encoding="utf-8")
        (self.root / "quiet.log").write_text(RUN_A, encoding="utf-8")
        result = self.run_triage("t", logs=[self.root / "quiet.log"], rules=path)
        self.assertEqual(self.group(result, "closed its window")["severity"], "expected")
        self.assertFalse(result["gate"]["failed"], result["gate"])

    def test_expected_signatures_are_not_named_as_causes(self):
        rules = json.loads(triage.RULES.read_text(encoding="utf-8"))
        rules["expected"] = ["err:module:import_dll", "err:ole:CoGetClassObject"]
        path = self.root / "rules.json"
        path.write_text(json.dumps(rules), encoding="utf-8")
        (self.root / "crash.log").write_text(RUN_B, encoding="utf-8")
        result = self.run_triage("c", logs=[self.root / "crash.log"], rules=path)
        causes = [item["signature"] for item in result["root_causes"]]
        self.assertTrue(causes)
        self.assertFalse([s for s in causes if s.startswith(("err:module:import_dll", "err:ole:CoGetClassObject"))])
        self.assertTrue(any("menu_section" in s for s in causes))

    def test_lab_reports_become_groups(self):
        qa = {"schema": 1, "checks": {
            "gear-geometry": {"status": "FAILED", "attempts": [{"status": "FAILED", "signature": "volume", "detail": "6429.2 != 6400"}]},
            "save-copy": {"status": "FLAKY", "attempts": [{"status": "PASSED"}, {"status": "FAILED", "signature": "timeout"}]},
            "propertymanager": {"status": "FAILED", "attempts": [{"status": "FAILED", "signature": "ui.missing", "detail": "OK"}]},
            "quicklook": {"status": "PASSED", "attempts": []}}}
        ui = {"schema": 1, "kind": "live", "application": "SOLIDWORKS", "scenario": "boss-extrude", "status": "FAILED",
              "targets": {"accept": {"state": "MISSING_RENDER", "reason": "x"}, "cancel": {"state": "VISUAL_MATCH"}}}
        explorer = {"schema": 1, "source": "live-cad", "command_evidence": [],
                    "failure_signals": [{"api": "gdi32.dll!CreateDIBSection", "caller": "slduiu.dll", "return_rva": 9287866,
                                         "count": 4, "commands": {"Mass Properties": 4}, "examples": [{"arguments": ["0x0"]}]}],
                    "anomalies": [{"context": "part", "command": "Mass Properties", "status": "ANOMALY_UNRESPONSIVE", "evidence": "e1"}]}
        paths = []
        for name, data in (("qa", qa), ("ui", ui), ("explorer", explorer)):
            folder = self.root / name
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps(data), encoding="utf-8")
            paths.append(folder / "report.json")
        result = triage.run(self.root / "t", reports=paths)
        self.assertEqual(self.group(result, "gear-geometry")["category"], "GEOMETRY")
        self.assertEqual(self.group(result, "save-copy")["category"], "FLAKY")
        self.assertEqual(self.group(result, "qa:propertymanager")["category"], "WINDOW_UI")
        self.assertEqual(self.group(result, "accept MISSING_RENDER")["category"], "VISUAL")
        self.assertEqual(self.group(result, "CreateDIBSection")["count"], 4)
        self.assertEqual(self.group(result, "ANOMALY_UNRESPONSIVE")["severity"], "critical")
        self.assertFalse([g for g in result["groups"] if "quicklook" in g["signature"] or "cancel" in g["signature"]])

    def test_bad_inputs_are_refused(self):
        with self.assertRaises(ValueError):
            triage.run(self.root / "t")
        (self.root / "bin.log").write_bytes(b"\0\1\2err:")
        with self.assertRaises(ValueError):
            triage.run(self.root / "t2", logs=[self.root / "bin.log"])
        (self.root / "odd.json").write_text("{}")
        with self.assertRaises(ValueError):
            triage.run(self.root / "t3", reports=[self.root / "odd.json"])
        self.run_triage("exists")
        with self.assertRaises(ValueError):
            self.run_triage("exists")

    def test_cli_exit_codes(self):
        command = [sys.executable, "-B", "-m", "tools.compat_lab", "triage", "--log", str(self.root / "logs")]
        failed = subprocess.run(command + ["--out", str(self.root / "c1")], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertTrue(json.loads(failed.stdout)["gate_failed"])
        known = subprocess.run(command + ["--baseline", str(self.root / "c1/triage.json"), "--out", str(self.root / "c2")],
                               cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(known.returncode, 0, known.stderr)
        missing = subprocess.run(command[:-2] + ["--log", str(self.root / "nope"), "--out", str(self.root / "c3")],
                                 cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)

    def test_brief_stays_short(self):
        noisy = "".join(f"{i:04x}:err:foo{i % 300}:bar thing {i} failed\n" for i in range(5000))
        (self.root / "noisy.log").write_text(noisy, encoding="utf-8")
        self.run_triage("t", logs=[self.root / "noisy.log"], top=15)
        brief = (self.root / "t/AGENT_BRIEF.md").read_text(encoding="utf-8")
        self.assertLess(len(brief), 8000)
        self.assertIn("Ещё 285 групп", brief)

    def test_frequent_wine_errors_have_their_own_rules(self):
        lines = """\
002c:err:winediag:load_odbc failed to open library "libodbc.dylib": "dlopen(libodbc.dylib, 0x0002): not found"
002c:err:winediag:getaddrinfo Failed to resolve your host name IP
002c:err:oledb:get_data_source provider L"Search.CollatorDSO.1" not registered
00ec:err:ntoskrnl:ZwLoadDriver failed to create driver L"\\\\Registry\\\\Machine\\\\System\\\\CurrentControlSet\\\\Services\\\\winebth": c00000e5
0198:err:seh:start_debugger Couldn't start debugger L"winedbg --auto 404 368" (126)
02b4:err:mshtml:on_stop_nsrequest RemoveRequest failed: 80004005
0123:err:foo:bar something without a rule
"""
        (self.root / "wine.log").write_text(lines, encoding="utf-8")
        result = self.run_triage("t", logs=[self.root / "wine.log"])
        cases = {"load_odbc": ("DATABASE", "low"), "getaddrinfo": ("NETWORK", "low"),
                 "CollatorDSO": ("WINDOWS_SEARCH", "low"), "ZwLoadDriver": ("DEVICE_DRIVER", "low"),
                 "start_debugger": ("CRASH", "low"), "on_stop_nsrequest": ("WEB_UI", "medium"),
                 "err:foo:bar": ("OTHER_ERROR", "medium")}
        for needle, expected in cases.items():
            group = self.group(result, needle)
            self.assertEqual((group["category"], group["severity"]), expected, needle)

    def test_openxr_cascade_is_expected_but_other_missing_dlls_are_not(self):
        lines = """\
03e8:err:module:import_dll Library VENOpenXR.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS\\\\surfacing\\\\OpenXRRendering.dll") not found
03e8:err:module:import_dll Library OpenXRRendering.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS\\\\surfacing\\\\Rasterizer.dll") not found
03e8:err:module:import_dll Library Rasterizer.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS\\\\surfacing\\\\Renderer.dll") not found
03e8:err:module:import_dll Library Renderer.dll (which is needed by L"C:\\\\Program Files\\\\SOLIDWORKS\\\\surfacing\\\\VisREBase.dll") not found
"""
        (self.root / "xr.log").write_text(lines, encoding="utf-8")
        result = self.run_triage("xr", logs=[self.root / "xr.log"])
        for name in ("venopenxr", "openxrrendering", "rasterizer.dll", "renderer.dll"):
            found = [g for g in result["groups"] if g["signature"].endswith(name if "." in name else name + ".dll")]
            self.assertEqual([g["severity"] for g in found], ["expected"], name)
        self.assertFalse(result["gate"]["failed"], result["gate"])
        other = self.run_triage("t")
        self.assertEqual(self.group(other, "msvcr120")["severity"], "high")


if __name__ == "__main__":
    unittest.main()
