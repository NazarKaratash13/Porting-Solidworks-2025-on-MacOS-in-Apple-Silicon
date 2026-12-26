"""SwBridge against a stand-in for SOLIDWORKS under Wine: what it leaves behind when it goes.

Needs Wine, MinGW and, without a screen, Xvfb; skipped without them."""
import os
from pathlib import Path
import queue
import shutil
import subprocess as sp
import tempfile
from threading import Thread
import time
import unittest

from solidworks_com import Bridge, ComError

HERE = Path(__file__).resolve().parent
COMPILER, WINE = shutil.which("x86_64-w64-mingw32-gcc"), shutil.which("wine")
SCREEN = os.environ.get("DISPLAY") or shutil.which("Xvfb")
HELD, RELEASED = "held 1", "held 0"
LIBRARIES = ("-lole32", "-loleaut32", "-luuid", "-luser32", "-ladvapi32")


@unittest.skipUnless(COMPILER and WINE and SCREEN, "needs Wine, MinGW and a screen")
class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        for name, source, options in (("SLDWORKS", HERE / "com_bridge_server.c", ()),
                                      ("SwBridge", HERE.parent / "com-bridge/sw_bridge.c",
                                       ("-municode", "-Wno-unused-parameter"))):
            sp.run([COMPILER, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *options, source,
                    "-o", cls.folder / f"{name}.exe", *LIBRARIES], check=True)
        cls.env = {name: os.environ[name] for name in ("PATH", "HOME", "DISPLAY") if name in os.environ}
        cls.env |= {"LANG": "C.UTF-8", "WINEPREFIX": str(cls.folder / "prefix"), "WINEDEBUG": "-all",
                   "WINEDLLOVERRIDES": "mscoree,mshtml="}
        if "DISPLAY" not in cls.env:  # one screen for all: the Wine desktop stays on the first
            screen = sp.Popen([SCREEN, "-displayfd", "1", "-screen", "0", "800x600x24"], text=True,
                              stdout=sp.PIPE, stderr=sp.DEVNULL)
            cls.addClassCleanup(screen.stdout.close)
            cls.addClassCleanup(screen.wait)
            cls.addClassCleanup(screen.terminate)
            cls.env["DISPLAY"] = f":{screen.stdout.readline().strip()}"
        sp.run([WINE, "wineboot", "-i"], env=cls.env, check=True, timeout=180,
               stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        server = shutil.which("wineserver") or "/usr/lib/wine/wineserver"
        sp.run([server, "-w"], env=cls.env, check=True, timeout=60)  # programs cannot start while the first boot ends
        cls.addClassCleanup(sp.run, [server, "-k"], env=cls.env)

    def setUp(self):
        self.lines = queue.Queue()
        self.server = sp.Popen([WINE, self.folder / "SLDWORKS.exe"], env=self.env, text=True,
                               stdout=sp.PIPE, stderr=sp.DEVNULL)
        self.addCleanup(self.server.stdout.close)
        self.addCleanup(self.server.wait)
        self.addCleanup(sp.run, [WINE, "taskkill", "/f", "/im", "SLDWORKS.exe"], env=self.env,
                        stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        Thread(target=lambda: [self.lines.put(line.strip()) for line in self.server.stdout], daemon=True).start()
        self.expect("ready")

    def expect(self, wanted, seconds=40):
        until, seen = time.monotonic() + seconds, []
        while time.monotonic() < until:
            try:
                seen.append(self.lines.get(timeout=0.2))
            except queue.Empty:
                continue
            if seen[-1] == wanted:
                return
        self.fail(f"no {wanted!r} in {seen}")

    def bridge(self):
        bridge = Bridge([WINE, str(self.folder / "SwBridge.exe")], self.env, self.folder)
        self.addCleanup(bridge.process.stdout.close)
        self.addCleanup(bridge.close)
        bridge.request("connect", 60, timeout_ms=20000)
        self.assertEqual(bridge.application.call("RevisionNumber"), "33.5.0")
        self.expect(HELD)
        return bridge

    def test_nothing_is_held_after_it_was_closed(self):
        self.bridge().close()
        self.expect(RELEASED)

    def test_nothing_is_held_after_it_was_closed_in_a_call_that_does_not_end(self):
        bridge = self.bridge()
        with self.assertRaises(ComError) as caught:
            bridge.application.call("Block", timeout=1)
        self.assertEqual(caught.exception.code, "timeout")
        self.expect("blocked")
        started = time.monotonic()
        bridge.close()
        self.assertEqual(bridge.process.returncode, 0, "it was killed")
        self.assertLess(time.monotonic() - started, 7)
        self.expect(RELEASED)

    def test_it_lets_go_and_connects_again(self):
        bridge = self.bridge()
        for _ in range(2):
            bridge.let_go()
            self.expect(RELEASED)
            self.assertTrue(bridge.ready())
            self.assertEqual(bridge.application.call("RevisionNumber"), "33.5.0")
            self.expect(HELD)

    def test_the_end_of_the_session_ends_the_wait(self):
        bridge = self.bridge()
        bridge.wanted = lambda: False
        started = time.monotonic()
        with self.assertRaises(ComError) as caught:
            bridge.application.call("Block", timeout=600)
        self.assertTrue(caught.exception.gone)
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
