"""The exit-hang regression reads the bridge's lifecycle marks (cadnativeui_bridge.c, CADNATIVEUI_LIFECYCLE=1)."""
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "ui-lab/CADNativeUI/run_exit_cycles.py"
BRIDGE = SCRIPT.with_name("cadnativeui_bridge.c")


class ExitCycleTests(unittest.TestCase):
    def setUp(self):
        self.module = runpy.run_path(str(SCRIPT), run_name="exit_cycles")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def summary(self, text):
        path = Path(self.temp.name) / "bridge.log"
        path.write_text(text)
        return self.module["bridge_summary"](path)

    def test_calls_after_destroy_are_counted_outside_events_only(self):
        result = self.summary(
            "DIAG tick=1 COM_BEGIN seq=1 method=GetMenu flags=1 depth=1 thread=9 closing=0\n"
            "DIAG tick=2 EVENT_BEGIN id=3 depth=1 thread=9 closing=0\n"
            "DIAG tick=2 DestroyNotify depth=1 thread=9 closing=1\n"
            "DIAG tick=2 EVENT_END id=3 depth=1 thread=9 closing=1\n"
            "DIAG tick=3 COM_END seq=1 hr=800706be depth=1 thread=9 closing=1\n"
            "DIAG tick=4 EVENT_BEGIN id=5 depth=0 thread=9 closing=1\n"
            "DIAG tick=4 COM_BEGIN seq=2 method=GetPathName flags=1 depth=1 thread=9 closing=1\n"
            "DIAG tick=4 COM_END seq=2 hr=00000000 depth=1 thread=9 closing=1\n"
            "DIAG tick=4 EVENT_END id=5 depth=0 thread=9 closing=1\n"
            "DIAG tick=5 COM_BEGIN seq=3 method=ActiveDoc flags=3 depth=1 thread=9 closing=1\n"
            "DIAG tick=6 UNADVISE_END depth=0 thread=9 closing=1\n"
            "noise that is not a mark\n")
        self.assertTrue(result["present"])
        self.assertEqual((result["DestroyNotify"], result["UNADVISE_END"], result["RELEASE_END"]), (1, 1, 0))
        self.assertEqual(result["calls_after_destroy"], 1)

    def test_missing_log_is_not_a_pass(self):
        self.assertEqual(self.module["bridge_summary"](Path(self.temp.name) / "none.log"), {"present": False})

    def test_marks_are_off_unless_asked_for(self):
        source = BRIDGE.read_text()
        trace = source[source.index("static void trace_lifecycle("):source.index("static HRESULT invoke(")]
        self.assertIn("if (!lifecycle_trace) return;", trace)
        self.assertIn('_wgetenv(L"CADNATIVEUI_LIFECYCLE")) && !wcscmp(graphics, L"1")', source)


if __name__ == "__main__":
    unittest.main()
