from pathlib import Path, PureWindowsPath
import json
import tempfile
import unittest

import disk_budget
import warmup


class Fake:
    def __init__(self, log, **answers):
        self.log, self.answers = log, answers

    def call(self, name, *arguments, timeout=0):
        self.log.append((name, *arguments))
        answer = self.answers.get(name)
        return answer(*arguments) if callable(answer) else answer


class Gone(Exception):
    gone = True


class WarmupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prefix = self.root / "prefix"
        (self.prefix / "dosdevices").mkdir(parents=True)
        (self.prefix / "drive_c").mkdir()
        self.work = self.root / "Проекты CAD"
        self.work.mkdir()
        (self.prefix / "dosdevices/c:").symlink_to(self.prefix / "drive_c")
        (self.prefix / "dosdevices/w:").symlink_to(self.work)
        (self.prefix / "dosdevices/z:").symlink_to("/")

    def recents(self, names, hidden=()):
        opened = {}
        for index, name in enumerate(names):
            path = self.work / name
            path.write_bytes(b"x")
            opened[str(path)] = 700000000.0 + index  # Swift's reference date seconds
        opened[str(self.work / "gone.SLDPRT")] = 800000000.0
        path = self.root / "recents.json"
        path.write_text(json.dumps({"opened": opened, "hidden": {str(self.work / h): 1.0 for h in hidden}}))
        return path

    def test_recent_documents_newest_and_one_of_each_kind_first(self):
        path = self.recents(["a.SLDPRT", "b.sldprt", "c.SLDASM", "d.SLDPRT", "e.SLDDRW", "notes.txt"], hidden=["e.SLDDRW"])
        names = [p.name for p in warmup.recent_documents(path)]
        self.assertEqual(names, ["d.SLDPRT", "c.SLDASM", "b.sldprt"])
        self.assertEqual(warmup.recent_documents(self.root / "missing.json"), [])

    def test_guest_path_through_the_closest_drive(self):
        self.assertEqual(warmup.guest_of(self.prefix, self.work / "a b.SLDPRT"), "W:\\a b.SLDPRT")
        self.assertEqual(warmup.guest_of(self.prefix, self.prefix / "drive_c/x.SLDPRT"), "C:\\x.SLDPRT")
        self.assertIsNone(warmup.guest_of(self.prefix, self.root / "x", mapped={}))

    def test_space_keeps_the_reserve(self):
        self.assertFalse(warmup.space(self.prefix, free=26 * disk_budget.GIB)["ok"])
        self.assertTrue(warmup.space(self.prefix, free=40 * disk_budget.GIB)["ok"])

    def run_warmup(self, documents, open_answer=None, already=(), cancel_after=None, raise_on=None):
        log = []
        model = Fake(log, GetTitle="doc", ForceRebuild3=True, ShowNamedView2=True, GraphicsRedraw2=None)

        def open_doc(guest, kind, options, configuration, errors, warnings):
            if raise_on and raise_on in guest:
                raise Gone("closed")
            return open_answer if open_answer is not None else (model, 0, 0)

        application = Fake(log, OpenDoc6=open_doc, GetOpenDocumentByName=lambda g: any(a in g for a in already),
                           QuitDoc=True, GetUserPreferenceStringValue="C:\\t\\Part.prtdot",
                           NewDocument=model)
        calls = iter(range(10_000))
        cancelled = (lambda: next(calls) >= cancel_after) if cancel_after is not None else (lambda: False)
        report = warmup.Warmup(application, lambda p: warmup.guest_of(self.prefix, p), cancelled=cancelled,
                               clock=iter(range(10_000)).__next__).run(documents)
        return report, log

    def test_opens_read_only_rebuilds_turns_and_closes_unsaved(self):
        part = self.work / "a.SLDPRT"
        part.write_bytes(b"x")
        report, log = self.run_warmup([part])
        self.assertEqual(report["status"], "done")
        self.assertIn(("OpenDoc6", "W:\\a.SLDPRT", 1, warmup.SILENT_READ_ONLY, "", 0, 0), log)
        self.assertIn(("ForceRebuild3", False), log)
        self.assertEqual([c[1] for c in log if c[0] == "ShowNamedView2"], ["*Front", "*Top", "*Right", "*Isometric"])
        self.assertEqual(log[-1], ("QuitDoc", "doc"))
        self.assertFalse([c for c in log if c[0].startswith("Save")])
        self.assertEqual(len(report["steps"]), 6)

    def test_leaves_an_open_document_alone_and_skips_unreachable_ones(self):
        a, b = self.work / "a.SLDPRT", self.root / "outside.SLDPRT"
        a.write_bytes(b"x")
        b.write_bytes(b"x")
        (self.prefix / "dosdevices/z:").unlink()  # without Z: a file outside the mapped folders is out of reach
        report, log = self.run_warmup([a, b], already=("a.SLDPRT",))
        self.assertFalse([c for c in log if c[0] in ("OpenDoc6", "QuitDoc")])
        self.assertEqual([s.get("skipped") for s in report["steps"]], ["already open", "not reachable from Windows"])

    def test_cancel_stops_between_steps_and_still_closes(self):
        part = self.work / "a.SLDPRT"
        part.write_bytes(b"x")
        report, log = self.run_warmup([part], cancel_after=2)
        self.assertEqual(report["status"], "cancelled")
        self.assertEqual(log[-1], ("QuitDoc", "doc"))

    def test_a_closed_solidworks_ends_the_run(self):
        a, b = self.work / "a.SLDPRT", self.work / "b.SLDPRT"
        a.write_bytes(b"x")
        b.write_bytes(b"x")
        report, log = self.run_warmup([a, b], raise_on="a.SLDPRT")
        self.assertEqual(report["status"], "SOLIDWORKS closed")
        self.assertFalse([c for c in log if c[0] == "OpenDoc6" and "b.SLDPRT" in c[1]])

    def test_without_documents_a_new_part_is_opened_and_dropped(self):
        report, log = self.run_warmup([])
        self.assertEqual([c[0] for c in log], ["GetUserPreferenceStringValue", "NewDocument", "GetTitle", "QuitDoc"])
        self.assertEqual(report["status"], "done")

    def test_plan_prints_without_touching_solidworks(self):
        import io
        from contextlib import redirect_stdout
        recents = self.recents(["a.SLDPRT"])
        output = io.StringIO()
        with redirect_stdout(output):
            code = warmup.main(["--plan", "--prefix", str(self.prefix), "--recents", str(recents)])
        plan = json.loads(output.getvalue())
        self.assertEqual(plan["documents"][0]["windows"], "W:\\a.SLDPRT")
        self.assertEqual(code, 0 if plan["space"]["ok"] else 1)


if __name__ == "__main__":
    unittest.main()
