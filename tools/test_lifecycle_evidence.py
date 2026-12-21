"""Safety checks for lifecycle diagnostics; no licensed application is required."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from tools.compat_lab.lifecycle_evidence import analyze, collect


def result(lines, *, status="PASSED", exit_code=0, source_intact=True, discarded=0):
    session = {"status": status, "exit": exit_code, "source_intact": source_intact, "discarded_matches": discarded}
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "bridge.log"
        path.write_text("\n".join(lines) + "\n")
        return analyze(session, path)


BEGIN = "DIAG tick=10 COM_BEGIN seq=1 depth=1 thread=7 closing=0 method=GetMenu object=0x1 flags=1"
EVENT = ["DIAG tick=11 EVENT_BEGIN id=3 depth=1 thread=7 closing=0",
         "DIAG tick=11 DestroyNotify", "DIAG tick=11 EVENT_END id=3 depth=1 thread=7 closing=1"]
END = "DIAG tick=12 COM_END seq=1 depth=1 thread=7 closing=1 hr=00000000"
CLEANUP = ["DIAG tick=13 UNADVISE_BEGIN depth=0 thread=7 closing=1",
           "DIAG tick=14 UNADVISE_END depth=0 thread=7 closing=1",
           "DIAG tick=15 RELEASE_BEGIN depth=0 thread=7 closing=1",
           "DIAG tick=16 RELEASE_END depth=0 thread=7 closing=1"]


class LifecycleEvidenceTests(unittest.TestCase):
    def test_inflight_call_can_drain_after_destroy(self):
        observation = result([BEGIN, *EVENT, END, *CLEANUP])
        self.assertEqual(observation["verdict"], "OBSERVED_COMPLETED")
        self.assertEqual(observation["destroy_events"][0]["inflight"][0]["method"], "GetMenu")
        self.assertEqual(observation["completed_after_destroy"][0]["method"], "GetMenu")

    def test_forced_exit_keeps_the_unfinished_call_visible(self):
        observation = result([BEGIN, *EVENT], status="FAILED", exit_code=-9)
        self.assertEqual(observation["verdict"], "INTERRUPTED_WITH_OUTSTANDING_OPERATIONS")
        self.assertEqual(observation["outstanding_calls"][0]["method"], "GetMenu")

    def test_unadvise_wait_is_not_confused_with_a_stuck_getmenu(self):
        observation = result([BEGIN, *EVENT, END, CLEANUP[0]], status="FAILED", exit_code=-9)
        self.assertEqual(observation["verdict"], "INTERRUPTED_WITH_OUTSTANDING_OPERATIONS")
        self.assertFalse(observation["outstanding_calls"])
        self.assertEqual(len(observation["outstanding_unadvise"]), 1)

    def test_missing_cleanup_or_untrusted_session_cannot_pass(self):
        self.assertEqual(result([BEGIN, *EVENT, END])["verdict"], "INCONCLUSIVE")
        self.assertEqual(result([BEGIN, *EVENT, END, *CLEANUP], source_intact=False)["verdict"], "INCONCLUSIVE")
        self.assertEqual(result([BEGIN, *EVENT, END, *CLEANUP], discarded=1)["verdict"], "INCONCLUSIVE")

    def test_cleanup_inside_active_call_and_unmatched_end_are_rejected(self):
        bad_cleanup = CLEANUP.copy()
        bad_cleanup[0] = bad_cleanup[0].replace("depth=0", "depth=1")
        self.assertEqual(result([BEGIN, *EVENT, *bad_cleanup, END])["verdict"], "INCONCLUSIVE")
        with self.assertRaisesRegex(ValueError, "unmatched COM end"):
            result([END])

    def test_duplicates_are_not_independent_and_conflicting_logs_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            first, copy = root / "first", root / "copy"
            first.mkdir()
            (first / "session.json").write_text(json.dumps({"status": "PASSED", "exit": 0,
                                                            "source_intact": True, "discarded_matches": 0}))
            (first / "bridge.log").write_text("\n".join([BEGIN, *EVENT, END, *CLEANUP]))
            shutil.copytree(first, copy)
            self.assertEqual(collect([first, copy])["duplicates_removed"], 1)
            with (copy / "bridge.log").open("a") as trace:
                trace.write("\nextra unrelated line\n")
            with self.assertRaisesRegex(ValueError, "different unbound bridge traces"):
                collect([first, copy])


if __name__ == "__main__":
    unittest.main()
