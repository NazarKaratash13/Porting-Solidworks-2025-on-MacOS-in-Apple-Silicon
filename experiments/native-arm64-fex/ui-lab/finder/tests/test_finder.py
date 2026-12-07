import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile
import threading
import time
import unittest

CANDIDATE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CANDIDATE))
from finder_route import FinderError, Mapping, Server, send_warm, start_cad


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".t-",dir=CANDIDATE)
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.state = self.dir / "s"
        self.state.mkdir(mode=0o700)
        self.prefix = self.dir / "prefix"
        (self.prefix / "dosdevices").mkdir(parents=True)
        self.bridge = self.prefix / "drive_c/sw-v3/file-bridge.exe"
        self.bridge.parent.mkdir(parents=True)
        self.bridge.touch()
        self.root = self.dir / "Projects"
        self.root.mkdir()
        self.other = self.dir / "Projects-Sibling"
        self.other.mkdir()
        self.link = self.prefix / "dosdevices/m:"
        self.link.symlink_to(self.root)
        self.config = {"root": str(self.root), "drive": "m", "state_dir": str(self.state)}
        self.mapping = Mapping(self.prefix, self.config)
        self.part = self.root / "Деталь [01].SLDPRT"
        self.part.touch()
        self.assembly = self.other / "Assembly.sldasm"
        self.assembly.touch()

    def test_allowed_unicode_deduplicated(self):
        self.assertEqual(self.mapping.resolve([str(self.part), str(self.part)]),
                         [r"M:\Деталь [01].SLDPRT"])

    def test_alias_escape_and_sibling(self):
        alias = self.root / "Alias.sldasm"
        alias.symlink_to(self.assembly)
        for path in (alias, self.assembly, self.root):
            with self.assertRaises(FinderError):
                self.mapping.resolve([str(path)])
        alias = self.root / "Alias.sldprt"
        alias.symlink_to(self.part)
        self.assertEqual(self.mapping.resolve([str(alias)]), [r"M:\Деталь [01].SLDPRT"])

    def test_revalidate_mount(self):
        self.link.unlink()
        self.link.symlink_to(self.other)
        with self.assertRaisesRegex(FinderError, "map exactly"):
            self.mapping.resolve([str(self.part)])

    def test_bad_path_names_and_types(self):
        paths = ["http://localhost/test.sldprt", "relative.sldprt", str(self.root / "Missing.sldprt")]
        for entry in ("colon:name.sldasm", "con.sldasm", "A\nB.sldasm", "note.txt"):
            file = self.root / entry
            file.touch()
            paths.append(str(file))
        for path in paths:
            with self.subTest(path=path), self.assertRaises(FinderError):
                self.mapping.resolve([path])

    def test_config_unsafe_drives_and_state(self):
        for drive in ("C", "Z", "Qx"):
            with self.assertRaises(FinderError):
                Mapping(self.prefix, {**self.config, "drive": drive})
        with self.assertRaises(FinderError):
            Mapping(self.prefix, {**self.config, "root": "/"})
        self.state.chmod(0o755)
        with self.assertRaisesRegex(FinderError, "0700"):
            Mapping(self.prefix, self.config)

    def test_warm_dispatch_uses_existing_server(self):
        calls = []
        self.assertFalse(send_warm(self.mapping, [str(self.part)]))
        with Server(self.mapping, calls.append):
            self.assertTrue(send_warm(self.mapping, [str(self.part)]))
            with self.assertRaisesRegex(FinderError, "outside"):
                send_warm(self.mapping, [str(self.assembly)])
            self.assertEqual(calls, [[r"M:\Деталь [01].SLDPRT"]])
        self.assertFalse(self.mapping.endpoint.exists())

    def test_second_listener_cannot_replace_live_one(self):
        with Server(self.mapping, lambda _: None):
            with self.assertRaisesRegex(FinderError, "already listening"):
                with Server(self.mapping, lambda _: self.fail("unexpected request")):
                    pass
            self.assertTrue(send_warm(self.mapping, [str(self.part)]))

    def test_stale_socket_but_not_regular_entry(self):
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(self.mapping.endpoint))
        with Server(self.mapping, lambda _: None):
            self.assertTrue(send_warm(self.mapping, [str(self.part)]))
        self.mapping.endpoint.write_text("test file")
        with self.assertRaisesRegex(FinderError, "unexpected"):
            with Server(self.mapping, lambda _: None):
                pass
        self.assertEqual(self.mapping.endpoint.read_text(), "test file")

    def test_fake_cold_then_warm_calls_bridge_without_second_cad(self):
        log = self.dir / "calls"
        finish = self.dir / "finish"
        wine = self.dir / "fake-wine"
        wine.write_text("#!" + sys.executable + "\n" + """import os, sys, time
from pathlib import Path
log = Path(os.environ["CALL_LOG"])
if sys.argv[1].startswith("C:"):
    with log.open("a") as out:
        print("bridge|" + "|".join(sys.argv[1:]) + "|cor=" + str("COR_PROFILER" in os.environ), file=out)
else:
    with log.open("a") as out:
        print("cad|" + "|".join(sys.argv[1:]), file=out)
    while not Path(os.environ["FINISH_FILE"]).exists():
        time.sleep(0.01)
""")
        wine.chmod(0o700)
        env = {**os.environ, "CALL_LOG": str(log), "FINISH_FILE": str(finish), "COR_PROFILER": "test"}
        status = []
        mapped = self.mapping.resolve([str(self.part)])
        worker = threading.Thread(target=lambda: status.append(start_cad(
            self.mapping, wine, [wine, "Synthetic-Only", *mapped], env, self.dir)))
        worker.start()
        try:
            self.assertTrue(send_warm(self.mapping, [str(self.part)], wait=3))
        finally:
            finish.touch()
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(status, [0])
        events = log.read_text().splitlines()
        self.assertEqual(sum(event.startswith("cad|") for event in events), 1)
        self.assertIn("cad|Synthetic-Only|" + mapped[0], events)
        self.assertIn(r"bridge|C:\sw-v3\file-bridge.exe|open|" + mapped[0] + "|cor=False", events)


if __name__ == "__main__":
    unittest.main(verbosity=2)
