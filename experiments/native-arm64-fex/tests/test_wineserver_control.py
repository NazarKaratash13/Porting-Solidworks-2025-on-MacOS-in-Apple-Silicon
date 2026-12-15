"""Opt-in native server control tests; no Wineboot, installer or guest program.

Set SERVER_QA_BINARY to the pinned wineserver inside its existing runtime tree and
SERVER_QA_TMPDIR to an isolated scratch directory. Every test creates its own empty
WINEPREFIX. The forced case signals only a child process holding that prefix's lock.
"""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


REQUIRED = ("SERVER_QA_BINARY", "SERVER_QA_TMPDIR")


@unittest.skipUnless(all(os.environ.get(key) for key in REQUIRED), "isolated server test not configured")
class WineServerControlTests(unittest.TestCase):
    def setUp(self):
        self.server = Path(os.environ["SERVER_QA_BINARY"]).resolve(strict=True)
        parent = Path(os.environ["SERVER_QA_TMPDIR"]).resolve(strict=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="server-qa-", dir=parent))).resolve()
        self.prefix = self.root / "prefix"
        self.prefix.mkdir()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("WINE", "FEX", "DYLD_", "CADNATIVEUI_", "CADMETALGL_"))}
        self.env["WINEPREFIX"] = str(self.prefix)

    def command(self, *args, timeout=25):
        return subprocess.run([self.server, *args], env=self.env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=timeout).returncode

    def test_idle_and_running_server_exit_codes(self):
        self.assertEqual(self.command("-k"), 1)
        self.assertEqual(self.command("-w"), 0)
        with (self.root / "server.log").open("wb") as log:
            child = subprocess.Popen([self.server, "-f", "-p"], env=self.env, stdout=log, stderr=subprocess.STDOUT)
            try:
                time.sleep(0.5)
                self.assertIsNone(child.poll(), "native server did not start")
                self.assertEqual(self.command("-k"), 0)
                self.assertEqual(self.command("-w"), 0)
                self.assertEqual(child.wait(timeout=10), 0)
                self.assertEqual(self.command("-k"), 1)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_forced_stop_of_own_lock_holder(self):
        # -k creates the server lock path for this newly-created, unique prefix.
        self.assertEqual(self.command("-k"), 1)
        st = self.prefix.stat()
        lock = Path(f"/tmp/.wine-{os.getuid()}/server-{st.st_dev:x}-{st.st_ino:x}/lock")
        self.assertTrue(lock.is_file() and not lock.is_symlink())
        ready = self.root / "ready"
        helper = '''import fcntl,signal,sys,time\nf=open(sys.argv[1],"w")\nfcntl.lockf(f,fcntl.LOCK_EX,1,0)\nsignal.signal(signal.SIGINT,signal.SIG_IGN)\nsignal.signal(signal.SIGCONT,signal.SIG_IGN)\nopen(sys.argv[2],"w").close()\nwhile True: time.sleep(1)\n'''
        child = subprocess.Popen([sys.executable, "-c", helper, str(lock), str(ready)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.is_file(), "own helper did not acquire the lock")
            self.assertIsNone(child.poll())
            self.assertEqual(self.command("-k"), 0)
            self.assertEqual(self.command("-w"), 0)
            self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
