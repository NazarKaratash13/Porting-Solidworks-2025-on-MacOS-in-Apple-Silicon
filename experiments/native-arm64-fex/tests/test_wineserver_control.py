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

import programs

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tools.solidworks_qa.wine_server_fence import FenceUnavailable, server_fence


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

    def test_program_stop_with_idle_and_running_server(self):
        session = object.__new__(programs.Wine)
        session.server, session.env = self.server, self.env
        session.stop()  # A non-running server legitimately returns 1 without diagnostics.
        with (self.root / "program-stop.log").open("wb") as log:
            child = subprocess.Popen([self.server, "-f", "-p"], env=self.env, stdout=log, stderr=subprocess.STDOUT)
            try:
                time.sleep(0.5)
                self.assertIsNone(child.poll(), "native server did not start")
                session.stop()
                self.assertEqual(child.wait(timeout=10), 0)
                session.stop()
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

    def test_server_cannot_start_while_prefix_lock_is_held(self):
        self.assertEqual(self.command("-k"), 1)
        with server_fence(self.prefix):
            # The candidate is the server process only; no guest code runs.
            self.assertEqual(self.command("-f", "-p", timeout=10), 2)

        with (self.root / "server-after-unlock.log").open("wb") as log:
            child = subprocess.Popen([self.server, "-f", "-p"], env=self.env, stdout=log, stderr=subprocess.STDOUT)
            try:
                time.sleep(0.5)
                self.assertIsNone(child.poll(), "native server did not start after unlock")
                self.assertEqual(self.command("-k"), 0)
                self.assertEqual(self.command("-w"), 0)
                self.assertEqual(child.wait(timeout=10), 0)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_running_server_refuses_the_fence(self):
        with (self.root / "server-busy.log").open("wb") as log:
            child = subprocess.Popen([self.server, "-f", "-p"], env=self.env, stdout=log, stderr=subprocess.STDOUT)
            try:
                time.sleep(0.5)
                self.assertIsNone(child.poll(), "native server did not start")
                with self.assertRaises(FenceUnavailable):
                    with server_fence(self.prefix):
                        self.fail("must not acquire a live server's lock")
                self.assertIsNone(child.poll())
                self.assertEqual(self.command("-k"), 0)
                self.assertEqual(child.wait(timeout=10), 0)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_closing_another_descriptor_can_release_process_lock(self):
        self.assertEqual(self.command("-k"), 1)
        st = self.prefix.stat()
        lock = Path(f"/tmp/.wine-{os.getuid()}/server-{st.st_dev:x}-{st.st_ino:x}/lock")
        with (self.root / "server-after-close.log").open("wb") as log:
            child = None
            try:
                with server_fence(self.prefix):
                    # POSIX record locks belong to the process, and closing an
                    # unrelated descriptor for the same inode releases them.
                    fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW)
                    os.close(fd)
                    child = subprocess.Popen([self.server, "-f", "-p"], env=self.env,
                                             stdout=log, stderr=subprocess.STDOUT)
                    time.sleep(0.5)
                    self.assertIsNone(child.poll(), "server did not start after lock was lost")
                # Do not signal through wineserver -k while a fence might still be held.
                self.assertEqual(self.command("-k"), 0)
                self.assertEqual(child.wait(timeout=10), 0)
            finally:
                if child is not None and child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)

    def test_isolated_lock_owner_survives_parent_descriptor_close(self):
        self.assertEqual(self.command("-k"), 1)
        st = self.prefix.stat()
        lock = Path(f"/tmp/.wine-{os.getuid()}/server-{st.st_dev:x}-{st.st_ino:x}/lock")
        ready = self.root / "fence-ready"
        repository = Path(__file__).resolve().parents[3]
        helper = '''import sys\nsys.path.insert(0,sys.argv[1])\nfrom pathlib import Path\nfrom tools.solidworks_qa.wine_server_fence import server_fence\nwith server_fence(sys.argv[2]):\n Path(sys.argv[3]).touch()\n sys.stdin.readline()\n'''
        child = subprocess.Popen([sys.executable, "-c", helper, str(repository), str(self.prefix), str(ready)],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 text=True)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.is_file(), "own fence helper did not start")
            self.assertIsNone(child.poll())
            fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW)
            os.close(fd)
            self.assertEqual(self.command("-f", "-p", timeout=10), 2)
            self.assertIsNone(child.poll())
            child.stdin.write("release\n")
            child.stdin.flush()
            self.assertEqual(child.wait(timeout=5), 0)
            with (self.root / "server-after-helper.log").open("wb") as log:
                server_process = subprocess.Popen([self.server, "-f", "-p"], env=self.env,
                                                  stdout=log, stderr=subprocess.STDOUT)
                try:
                    time.sleep(0.5)
                    self.assertIsNone(server_process.poll(), "server did not start after helper released lock")
                    self.assertEqual(self.command("-k"), 0)
                    self.assertEqual(server_process.wait(timeout=10), 0)
                finally:
                    if server_process.poll() is None:
                        server_process.kill()
                        server_process.wait(timeout=5)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdin.close()

    def test_isolated_owner_crash_releases_the_fence(self):
        self.assertEqual(self.command("-k"), 1)
        ready = self.root / "fence-ready"
        repository = Path(__file__).resolve().parents[3]
        helper = '''import sys,time\nsys.path.insert(0,sys.argv[1])\nfrom pathlib import Path\nfrom tools.solidworks_qa.wine_server_fence import server_fence\nwith server_fence(sys.argv[2]):\n Path(sys.argv[3]).touch()\n while True: time.sleep(1)\n'''
        child = subprocess.Popen([sys.executable, "-c", helper, str(repository), str(self.prefix), str(ready)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 5
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.is_file(), "own fence helper did not start")
            self.assertIsNone(child.poll())
            self.assertEqual(self.command("-f", "-p", timeout=10), 2)
            child.kill()
            self.assertEqual(child.wait(timeout=5), -signal.SIGKILL)
            with (self.root / "server-after-crash.log").open("wb") as log:
                server_process = subprocess.Popen([self.server, "-f", "-p"], env=self.env,
                                                  stdout=log, stderr=subprocess.STDOUT)
                try:
                    time.sleep(0.5)
                    self.assertIsNone(server_process.poll(), "server did not start after helper crash")
                    self.assertEqual(self.command("-k"), 0)
                    self.assertEqual(server_process.wait(timeout=10), 0)
                finally:
                    if server_process.poll() is None:
                        server_process.kill()
                        server_process.wait(timeout=5)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)

    def test_fence_refuses_a_replaced_lock_file(self):
        self.assertEqual(self.command("-k"), 1)
        st = self.prefix.stat()
        lock = Path(f"/tmp/.wine-{os.getuid()}/server-{st.st_dev:x}-{st.st_ino:x}/lock")
        target = self.root / "must-not-be-opened"
        target.write_text("intact")
        lock.unlink()
        lock.symlink_to(target)
        with self.assertRaises(FenceUnavailable):
            with server_fence(self.prefix):
                self.fail("must not follow a lock-file symlink")
        self.assertEqual(target.read_text(), "intact")
