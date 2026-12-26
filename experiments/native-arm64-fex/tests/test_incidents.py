import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import incidents
from launch import Registry, release_watcher, digest

FEX = Path(__file__).resolve().parents[1]
MINGW = shutil.which("x86_64-w64-mingw32-gcc")
# SW_TEST_WINE: the wine of the port on a Mac (…/MetalSharp-Wine.app/Contents/MacOS/wine), its server beside it.
WINE = os.environ.get("SW_TEST_WINE") or next((w for w in ("/usr/lib/wine/wine64", shutil.which("wine64") or "") if w and Path(w).is_file()), None)


class NoRegistry:
    def __init__(self):
        self.imported = []

    def import_lines(self, lines, drive):
        self.imported.append("\n".join(lines))


def make_prefix(root):
    (root / "drive_c").mkdir(parents=True)
    (root / "system.reg").write_text('WINE REGISTRY Version 2\n\n[Software\\\\Microsoft\\\\Windows NT\\\\CurrentVersion\\\\AeDebug] 1\n'
                                     '#time=1\n"Auto"="1"\n"Debugger"="C:\\\\tools\\\\dbg.exe \\"%ld\\" %ld"\n')
    return root


def minidump(code, address, module, base, size):
    """The two streams read_minidump looks at."""
    name = module.encode("utf-16-le")
    exception = struct.pack("<IIIIQQII", 7, 0, code, 0, 0, address, 2, 0) + struct.pack("<15Q", 0, 0x18, *[0] * 13) + bytes(8)
    exception_at = 32 + 24
    modules_at = exception_at + len(exception)
    name_at = modules_at + 4 + 108
    modules = struct.pack("<I", 1) + struct.pack("<QIIII", base, size, 0, 99, name_at) + bytes(108 - 24)
    directory = struct.pack("<3I", 6, len(exception), exception_at) + struct.pack("<3I", 4, len(modules), modules_at)
    return struct.pack("<4I", 0x504D444D, 0, 2, 32) + bytes(16) + directory + exception + modules + struct.pack("<I", len(name)) + name


class IncidentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.prefix = make_prefix(self.root / "prefix")
        self.watcher = self.root / "SwWatch.exe"
        self.watcher.write_bytes(b"MZ")
        self.folder = self.root / "logs/incidents"
        self.registry = NoRegistry()

    def recorder(self, program="SLDWORKS.exe"):
        return incidents.Recorder(self.prefix, self.watcher, self.folder, self.registry, program, ["graphics=maximum"],
                                  say=lambda text: None)

    def written(self):
        return [json.loads(p.read_text()) for p in sorted(self.folder.glob("2*/incident.json"))]

    def journal(self, text):
        path = self.prefix / "drive_c/users/me/AppData/Roaming/SOLIDWORKS/SOLIDWORKS 2025/swxJRNL.swj"
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")

    def test_a_clean_session_leaves_nothing_and_the_old_debugger(self):
        with self.recorder() as recorder:
            self.assertIn('--crash %ld %ld"', self.registry.imported[0])
            self.assertTrue((recorder.guest / "SwWatch.exe").is_file())
            recorder.result = 0
        self.assertFalse(self.folder.exists())
        self.assertIn(r'"Debugger"="C:\\tools\\dbg.exe \"%ld\" %ld"', self.registry.imported[1])
        self.assertEqual(list((self.prefix / "drive_c").iterdir()), [])

    def test_a_debugger_of_an_interrupted_session_is_not_kept(self):
        registry = self.prefix / "system.reg"
        registry.write_text(registry.read_text().replace("dbg.exe", "SwWatch.exe"))
        self.assertEqual(incidents.debugger_of(self.prefix), incidents.WINE_DEBUGGER)
        registry.unlink()
        self.assertEqual(incidents.debugger_of(self.prefix), incidents.WINE_DEBUGGER)

    def test_a_crash_names_the_module_and_the_journal_loses_its_texts(self):
        with self.recorder() as recorder:
            self.journal("' C:\\Projects\\Secret.SLDPRT\n"
                         'boolstatus = Part.Extension.SelectByID2("Секрет@Origin", "EXTSKETCHPOINT", 0, 0, 0, False, 0, Nothing, 0)\n'
                         'Set Part = swApp.OpenDoc6("C:\\Projects\\Secret.SLDPRT", 1, 0, "", longstatus, longwarnings)\n'
                         "Part.ClearSelection2 True\nswApp.ExitApp()\n")
            (recorder.guest / "events.jsonl").write_text('{"event":"seen"}\n{"event":"closed"}\n{"event":"disp')
            (recorder.guest / "crash-12.json").write_text(json.dumps({
                "program": r"C:\Program Files\SOLIDWORKS\SLDWORKS.exe", "pid": 12, "thread": 3, "code": "0xc0000005",
                "address": "0x14ad9c0dc0000", "parameters": ["0x0", "0x14ad9c0dc0000"],
                "threads": [{"id": 3, "crashed": True, "registers": {"rip": "0x1"}, "frames": [
                    {"address": "0x14ad9c0dc0000"}, {"address": "0x7010", "module": "ntdll.dll", "rva": "0x10"},
                    {"address": "0x8020", "module": "slduiu.dll", "rva": "0x20"}]}, {"id": 4, "crashed": False, "frames": []}],
                "modules": [{"path": r"C:\Program Files\SOLIDWORKS\slduiu.dll", "base": "0x8000", "size": 4096, "stamp": 5}]}))
            recorder.result = 5
        incident, = self.written()
        self.assertEqual((incident["kind"], incident["phase"], incident["exit_status"]), ("crash", "closing", 5))
        self.assertEqual(incident["title"], "SLDWORKS.exe: ACCESS_VIOLATION reading 0x14ad9c0dc0000 in slduiu.dll+0x20, closing")
        self.assertEqual(incident["fingerprint"], ["crash", "SLDWORKS.exe", "0xc0000005", "slduiu.dll+0x20"])
        self.assertEqual(incident["modules"][0]["name"], "slduiu.dll")
        self.assertEqual(incident["journal"], [
            'boolstatus = Part.Extension.SelectByID2("", "", 0, 0, 0, False, 0, Nothing, 0)',
            'Set Part = swApp.OpenDoc6("", 1, 0, "", longstatus, longwarnings)', "swApp.ExitApp()"])
        text = json.dumps(incident, ensure_ascii=False)
        for private in ("Secret", "Секрет", "Projects"):
            self.assertNotIn(private, text)

    def test_a_hang_that_never_ended_an_error_and_display_defects(self):
        defect = '{"event":"display","kind":"covered","class":"Task Pane Tabs Wnd","id":13}\n'
        for events, result, kind in (('{"event":"seen"}\n{"event":"hang","seconds":60}\n', None, "hang"),
                                     ('{"event":"seen"}\n{"event":"hang","seconds":60}\n{"event":"responding","seconds":70}\n', 3, "exit"),
                                     ('{"event":"seen"}\n' + defect + defect.replace("covered", "clipped"), 0, "display")):
            with self.recorder() as recorder:
                (recorder.guest / "events.jsonl").write_text(events)
                recorder.result = result
            incident = next(i for i in self.written() if i["kind"] == kind)
            self.assertEqual(incident["phase"], "running")
        self.assertEqual(incident["fingerprint"], ["display", "covered Task Pane Tabs Wnd"])

    def test_a_thread_that_works_without_an_end_is_a_hang(self):
        load = incidents.Load()
        for now in range(0, 400, 2):   # 7 pauses now and then, 8 stops, 9 only starts late
            load.look({7: "SW Load Model Thread"} if now % 20 else {}, now)
            load.look({7: "SW Load Model Thread"} | ({8: "a"} if now < 350 else {}) | ({9: "b"} if now > 200 else {}), now + 1)
        self.assertEqual(load.stuck(), (7, "SW Load Model Thread", 398))
        load.look(None, 1000)          # the program has gone
        self.assertEqual(load.stuck()[0], 7)
        with self.recorder() as recorder:
            (recorder.guest / "events.jsonl").write_text('{"event":"seen"}\n')
            recorder.load, recorder.result = load, 1
        incident, = self.written()
        self.assertEqual((incident["kind"], incident["busy"]["seconds"]), ("hang", 398))
        self.assertEqual(incident["title"], "SLDWORKS.exe: worked for 6 min without an end (SW Load Model Thread), running")
        load.look({}, 1001)            # it ended by itself
        self.assertIsNone(load.stuck())

    @unittest.skipUnless(sys.platform == "darwin", "reads the threads of macOS")
    def test_the_busy_thread_of_a_program_is_found(self):
        for code, busy in (("while True: pass", 1), ("import time; time.sleep(60)", 0)):
            program = sp.Popen([sys.executable, "-c", code])
            try:
                end = time.monotonic() + (60 if busy else 5)   # a Mac with other work gives it a core late
                while time.monotonic() < end and not (found := incidents.busy_threads(program.pid)):
                    time.sleep(0.5)
                self.assertEqual(len(found), busy, code)
            finally:
                program.kill()
                program.wait()
        self.assertIsNone(incidents.busy_threads(program.pid))

    def test_the_dump_of_solidworks_itself_is_read(self):
        dump = self.prefix / "drive_c/users/me/AppData/Local/Temp/swdump.dmp"
        dump.parent.mkdir(parents=True)
        dump.write_bytes(b"old")
        os.utime(dump, (1, 1))
        with self.recorder() as recorder:
            dump.with_name("new.dmp").write_bytes(minidump(0xC0000005, 0x8020, "C:\\sw\\sldappu.dll", 0x8000, 0x1000))
            recorder.result = 0
        incident, = self.written()
        self.assertEqual(incident["fingerprint"][3], "sldappu.dll+0x20")
        self.assertEqual(incident["source"], "dump of SOLIDWORKS")

    def test_only_the_newest_incidents_are_kept(self):
        for i in range(incidents.KEPT + 4):
            (self.folder / f"20200101-0000{i:02}-crash").mkdir(parents=True)
        (self.folder / "notes").mkdir()
        with self.recorder() as recorder:
            recorder.result = 1
        self.assertEqual(len(list(self.folder.glob("2*"))), incidents.KEPT)
        self.assertTrue((self.folder / "notes").is_dir())
        self.assertEqual(len(self.written()), 1)

    def test_names_of_visual_c(self):
        self.assertEqual(incidents.readable("?OnIdle@uiFrame_c@@UEAAHJ@Z"), "uiFrame_c::OnIdle")
        self.assertEqual(incidents.readable("??0uiFrame_c@@QEAA@XZ"), "??0uiFrame_c@@QEAA@XZ")
        self.assertEqual(incidents.readable("DllMain"), "DllMain")

    def test_a_release_without_or_with_another_watcher(self):
        release = self.root / "release"
        release.mkdir()
        manifest = release / "runtime-manifest.json"
        manifest.write_text("{}")
        self.assertIsNone(release_watcher(release))
        shutil.copyfile(self.watcher, release / "SwWatch.exe")
        manifest.write_text(json.dumps({"watcher_sha256": digest(self.watcher)}))
        self.assertEqual(release_watcher(release), release / "SwWatch.exe")
        (release / "SwWatch.exe").write_bytes(b"other")
        with self.assertRaises(RuntimeError):
            release_watcher(release)


SERVER = str(Path(WINE).with_name("wineserver")) if os.environ.get("SW_TEST_WINE") else "wineserver"


@unittest.skipUnless(MINGW and WINE and (os.environ.get("DISPLAY") or os.environ.get("SW_TEST_WINE")),
                     "needs MinGW, Wine and a display")
class WineTests(unittest.TestCase):
    """The recorder against programs that go wrong on purpose, in an ordinary Wine."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temporary.cleanup)
        root = cls.root = Path(cls.temporary.name).resolve()
        cls.prefix = root / "prefix"
        flags = [MINGW, "-municode", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter", "-s"]
        for source, name in (("sw_watch.c", "SwWatch.exe"), ("tests/faulty.c", "faulty.exe")):
            sp.run([*flags, FEX / "incident-recorder" / source, "-o", root / name, "-luser32"], check=True)
        cls.env = {k: v for k, v in os.environ.items() if not k.startswith("WINE")} | {
            "WINEPREFIX": str(cls.prefix), "WINEDEBUG": "-all,err+all", "WINEDLLOVERRIDES": "winedbg.exe=d;mscoree,mshtml="}
        if SERVER != "wineserver":
            cls.env["WINESERVER"] = SERVER
        sp.run([WINE, "wineboot", "-i"], env=cls.env, check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=300)
        cls.wait()
        shutil.copyfile(root / "faulty.exe", cls.prefix / "drive_c/faulty.exe")

    @classmethod
    def wait(cls):
        sp.run([SERVER, "-w"], env=cls.env, check=True, timeout=60)

    def session(self, mode, *times):
        folder = self.root / mode
        with incidents.Recorder(self.prefix, self.root / "SwWatch.exe", folder, Registry(WINE, self.env), "faulty.exe",
                                say=lambda text: None) as recorder:
            program = sp.Popen([WINE, r"C:\faulty.exe", mode], env=self.env, stderr=sp.DEVNULL)
            if times:
                watcher = sp.Popen([WINE, recorder.guest_watcher, "--watch", "faulty.exe", *times], env=self.env)
            started = time.monotonic()
            recorder.result = program.wait(timeout=60)
            self.assertLess(time.monotonic() - started, 40)
            if times:
                self.assertEqual(watcher.wait(timeout=20), 0)
                self.events = recorder.events()
            self.wait()
        self.wait()
        self.assertEqual(incidents.debugger_of(self.prefix), incidents.WINE_DEBUGGER)
        found = [json.loads(p.read_text()) for p in folder.glob("2*/incident.json")]
        if os.environ.get("SW_TEST_KEEP"):
            shutil.copytree(folder, Path(os.environ["SW_TEST_KEEP"]) / mode) if folder.is_dir() else None
        return found

    def test_a_bad_read_has_its_function_and_its_caller(self):
        incident, = self.session("read")
        self.assertEqual(incident["exception"]["text"], "ACCESS_VIOLATION reading 0x10")
        self.assertEqual([f["function"].split("+")[0] for f in incident["frames"][:2]], ["faulty_read", "faulty_caller"])
        self.assertTrue(incident["threads"] and incident["modules"])

    def test_a_jump_into_nowhere_still_names_the_caller(self):
        incident, = self.session("jump")
        self.assertEqual(incident["exception"]["address"], "0x61600007460")
        self.assertNotIn("module", incident["frames"][0])
        self.assertTrue(incident["frames"][1]["function"].startswith("faulty_jump+"), incident["frames"][:3])

    def test_a_hang_that_ends_and_display_defects(self):
        self.assertEqual(self.session("fine", "1500", "300", "600"), [])
        self.assertEqual(self.session("hang", "1500", "300", "600"), [])  # it answered again and quit well
        incident, = self.session("defects", "1500", "300", "600")
        found = {(d["kind"], d["class"], d["id"]) for d in incident["display"]}
        self.assertEqual(found, {("unpainted", "Faulty", 0), ("covered", "Task Pane Tabs Wnd", 13)})
        clipped, = (e for e in self.events if e.get("kind") == "clipped")  # not 15, which is under a panel
        self.assertEqual((clipped["id"], clipped["panels"][0][0]), (12, "Static"))
        self.assertNotIn("SECRET", json.dumps(incident))


if __name__ == "__main__":
    unittest.main()
