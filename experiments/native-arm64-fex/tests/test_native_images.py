import contextlib
import fcntl
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

import native_images
import programs


def module(machine=0x14C, flags=1, managed=True):
    """A Windows module that has a CLR header, or none."""
    wide = machine == 0x8664
    optional = bytearray(240 if wide else 224)
    struct.pack_into("<H", optional, 0, 0x20B if wide else 0x10B)
    if managed:
        struct.pack_into("<II", optional, (112 if wide else 96) + 8 * 14, 0x2000, 72)
    header = b"MZ" + b"\0" * 58 + struct.pack("<I", 64)
    header += b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, len(optional), 0) + bytes(optional)
    start = len(header) + 40
    header += struct.pack("<8sIIIIIIHHI", b".text", 72, 0x2000, 72, start, 0, 0, 0, 0, 0)
    return header + b"\0" * 16 + struct.pack("<I", flags) + b"\0" * 52


# Takes the place of Wine: it makes or removes the image, or fails for "Broken".
WINE = """import pathlib, sys
_, images, tool, action, assembly, *_ = sys.argv
name = assembly.rsplit("\\\\", 1)[1][:-4]
folder = pathlib.Path(images, name, "1")
if name == "Broken":
    raise SystemExit(255)
if action == "install":
    folder.mkdir(parents=True)
    (folder / (name + ".ni.dll")).touch()
else:
    (folder / (name + ".ni.dll")).unlink()
"""


class PrepareTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.prefix = self.root / "prefix"
        self.program = self.prefix / "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe"
        self.images = self.prefix / native_images.IMAGES
        framework = self.prefix / native_images.FRAMEWORK
        for folder in (self.program.parent, self.images / "Ready/1", framework):
            folder.mkdir(parents=True)
        (framework / "ngen.exe").touch()
        (self.images / "Ready/1/Ready.ni.dll").touch()
        self.program.write_bytes(module(managed=False, machine=0x8664))
        for name, data in {"First.dll": module(), "Second.dll": module(0x8664), "ready.dll": module(),
                           "Broken.dll": module(), "Native.dll": module(0x8664, managed=False),
                           "Narrow.dll": module(flags=3), "First.resources.dll": module(), "Junk.dll": b"MZ"}.items():
            (self.program.parent / name).write_bytes(data)
        self.cfg = {"prefix": str(self.prefix)}
        (self.root / "wine.py").write_text(WINE)
        launcher = self.root / "wine"
        launcher.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{self.root / 'wine.py'}' '{self.images}' \"$@\"\n")
        launcher.chmod(0o755)
        self.waits = waits = []

        class FakeWine:
            def __init__(self, *_args, **_options):
                self.wine, self.env = str(launcher), {}

            def wait(self, timeout=None):
                waits.append(timeout)

            def stop(self):
                raise AssertionError("wineserver must not be killed")

        self.enterContext(patch.object(programs, "Wine", FakeWine))

    def prepare(self, **options):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(sys, "stderr", open("/dev/null", "w")) as errors, errors:
            programs.prepare(self.cfg, self.root, self.root, self.prefix, **options)
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def recorded(self):
        return json.loads((self.prefix / programs.PREPARED).read_text())

    def test_finds_only_64_bit_assemblies_without_an_image(self):
        found = native_images.missing(self.prefix, self.program)
        self.assertEqual([path.name for path in found], ["Broken.dll", "First.dll", "Second.dll"])

    def test_plan_starts_nothing(self):
        self.assertEqual(self.prepare(plan=True), [{"finished": True, "count": 3, "added": 0}])
        self.assertEqual(self.waits, [])

    def test_compiles_then_undoes_only_its_own(self):
        messages = self.prepare()
        self.assertEqual(messages[-1], {"finished": True, "count": 2, "failed": 1})
        self.assertEqual(messages[-2], {"stage": "compile", "bytes": 3, "total": 3})
        self.assertEqual(self.recorded()["added"], ["First.dll", "Second.dll"])
        self.assertEqual(list(self.recorded()["refused"]), ["Broken.dll"])
        self.assertEqual(self.prepare(), [{"finished": True, "count": 0, "failed": 0}])
        self.assertEqual(self.prepare(undo=True)[-1], {"finished": True, "count": 2, "failed": 0})
        self.assertEqual(native_images.compiled(self.prefix), {"ready"})
        self.assertEqual(self.recorded(), {"added": [], "refused": {}})

    def test_nothing_left(self):
        for name in ("Broken", "First", "Second"):
            (self.program.parent / f"{name}.dll").unlink()
        self.assertEqual(self.prepare(), [{"finished": True, "count": 0, "failed": 0}])
        self.assertEqual(self.waits, [])

    def test_refuses_while_solidworks_runs(self):
        with (self.prefix / ".swv3-fex.lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(programs.Problem) as raised:
                self.prepare()
        self.assertEqual(raised.exception.code, "busy")
        self.assertEqual(self.waits, [])

    def test_cancel_lets_the_running_part_finish(self):
        wait, calls = programs.sp.Popen.wait, []

        def interrupted(process, timeout=None):
            calls.append(timeout)
            if len(calls) == 1:
                raise KeyboardInterrupt
            return wait(process, timeout)

        with patch.object(programs.sp.Popen, "wait", interrupted), self.assertRaises(KeyboardInterrupt):
            self.prepare()
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.waits), 1)

    def test_a_refused_part_is_tried_again_once_it_changes(self):
        self.prepare()
        with (self.program.parent / "Broken.dll").open("ab") as file:
            file.write(b"\0")
        self.assertEqual(self.prepare(plan=True)[-1]["count"], 1)

    def test_ends_only_its_own_leftover_workers(self):
        command = ["/bin/sh", "-c", "sleep 60; : mscorsvw.exe"]
        own, other = (programs.sp.Popen(command, start_new_session=True) for _ in range(2))
        try:
            with patch.object(sys, "stderr", io.StringIO()):
                programs.end_workers({own.pid})
            self.assertEqual(own.wait(10), -programs.signal.SIGTERM)
            self.assertIsNone(other.poll())
        finally:
            for process in (own, other):
                with contextlib.suppress(ProcessLookupError):
                    programs.os.killpg(process.pid, programs.signal.SIGKILL)
                process.wait()

    def test_says_when_dotnet_is_absent(self):
        native_images.compiler(self.prefix).unlink()
        with self.assertRaises(programs.Problem) as raised:
            self.prepare()
        self.assertEqual(raised.exception.code, "dotnet")


if __name__ == "__main__":
    unittest.main()
