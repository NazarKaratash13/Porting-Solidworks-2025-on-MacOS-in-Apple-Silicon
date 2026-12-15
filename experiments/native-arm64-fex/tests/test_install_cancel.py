"""Exercise CLI cancellation using test processes only, without Wine or installers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


NATIVE = Path(__file__).resolve().parents[1]


class InstallCancellationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.prefix = self.root / "prefix"
        (self.prefix / "dosdevices").mkdir(parents=True)
        (self.prefix / "drive_c").mkdir()
        (self.prefix / "system.reg").touch()
        (self.prefix / "dosdevices/z:").symlink_to("/")
        self.home = self.root / "home"
        self.home.mkdir()
        runtime = self.root / "runtime"
        (runtime / "Contents").mkdir(parents=True)
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({"runtime_app": str(runtime)}))
        self.media = self.root / "media"
        self.media.mkdir()
        self.fixture = self.media / "fixture.exe"
        self.fixture.write_bytes(b"not an executable; never opened")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.wine = self.bin / "wine"
        self.server = self.bin / "wineserver"
        self.script(self.wine, '''import os,sys,time\nfrom pathlib import Path\np=Path(os.environ["WINEPREFIX"])\nif sys.argv[1:2]==["reg"]: sys.exit(0)\nparent=os.getppid()\n(p/"ready").touch()\nif (p/"exit-early").exists(): sys.exit(0)\nwhile os.getppid()==parent and not (p/"fake-wine-stop").exists(): time.sleep(0.02)\n(p/"fake-wine-exited").touch()\n''')
        self.script(self.server, '''import os,signal,sys,time\nfrom pathlib import Path\np=Path(os.environ["WINEPREFIX"])\nif sys.argv[1:2]==["-w"]: sys.exit(0)\nif sys.argv[1:2]!=["-k"]: sys.exit(2)\nif signal.getsignal(signal.SIGTERM)==signal.SIG_IGN: (p/"inherited-ignored").touch()\n(p/"stopping").touch()\ntime.sleep(0.8)\nif (p/"fail-stop").exists():\n print("fake server failed",file=sys.stderr)\n sys.exit(7)\n(p/"fake-wine-stop").touch()\n(p/"stopped").touch()\n''')

    def script(self, path, body):
        path.write_text(f"#!{sys.executable}\n" + body)
        path.chmod(0o700)

    def wait_for(self, path, child, seconds=8):
        deadline = time.monotonic() + seconds
        while not path.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(path.exists(), f"test process did not reach {path.name}")

    def run_cancel(self, repeat, fail_stop=False, during_stop=False):
        # Only the Wine runtime resolver is replaced. programs.py executes as
        # __main__, including the real CLI SIGTERM handler and normal cleanup.
        harness = '''import runpy,sys\nfrom pathlib import Path\nsys.path.insert(0,sys.argv[1])\nimport launch\nwine=Path(sys.argv[2])\nlaunch.release_runtime=lambda *args:(wine,None,None)\nprogram=Path(sys.argv[1])/"programs.py"\nsys.argv=[str(program),"install","--config",sys.argv[3],"--release",sys.argv[4],"--cache",sys.argv[4],"--prefix",sys.argv[5],"--installer",sys.argv[6]]\nrunpy.run_path(str(program),run_name="__main__")\n'''
        env = os.environ.copy()
        env["HOME"] = str(self.home)
        env["TMPDIR"] = str(self.root)
        if fail_stop:
            (self.prefix / "fail-stop").touch()
        if during_stop:
            (self.prefix / "exit-early").touch()
        child = subprocess.Popen([sys.executable, "-c", harness, str(NATIVE), str(self.wine), str(self.config),
                                  str(self.root), str(self.prefix), str(self.fixture)], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        try:
            self.wait_for(self.prefix / "ready", child)
            if during_stop:
                self.wait_for(self.prefix / "stopping", child)
            child.terminate()
            if repeat:
                self.wait_for(self.prefix / "stopping", child)
                child.terminate()
            stdout, stderr = child.communicate(timeout=10)
            self.assertEqual(child.returncode, 1, stderr)
            messages = [json.loads(line) for line in stdout.splitlines()]
            self.assertFalse((self.prefix / "inherited-ignored").exists(), "cleanup child inherited SIGTERM ignored")
            if fail_stop or during_stop:
                self.assertEqual(messages[-1]["error"], "failed")
                if fail_stop:
                    self.assertIn("status 7", messages[-1]["detail"])
                    self.assertIn("fake server failed", stderr)
                else:
                    self.assertIn("interrupted", messages[-1]["detail"])
                self.assertEqual((self.prefix / "dosdevices/d:").resolve(), self.media)
                self.assertEqual((self.prefix / "dosdevices/h:").resolve(), self.home)
                self.assertFalse(os.path.lexists(self.prefix / "dosdevices/z:"))
            else:
                self.assertEqual(messages[-1], {"error": "cancelled"})
                self.assertTrue((self.prefix / "stopped").is_file(), "cleanup was interrupted")
                self.assertFalse(os.path.lexists(self.prefix / "dosdevices/d:"))
                self.assertFalse(os.path.lexists(self.prefix / "dosdevices/h:"))
                self.assertEqual(os.readlink(self.prefix / "dosdevices/z:"), "/")
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

    def test_single_termination_runs_cleanup(self):
        self.run_cancel(repeat=False)

    def test_repeated_termination_does_not_interrupt_cleanup(self):
        self.run_cancel(repeat=True)

    def test_failed_stop_is_reported_and_keeps_mappings(self):
        self.run_cancel(repeat=True, fail_stop=True)

    def test_first_termination_during_stop_reports_incomplete_cleanup(self):
        self.run_cancel(repeat=False, during_stop=True)
