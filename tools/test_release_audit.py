from pathlib import Path
import io
import struct
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout, redirect_stderr

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_audit as ra  # noqa: E402


def font(copyright, manufacturer="", collection=False):
    """A minimal sfnt with only a name table (Windows platform, UTF-16BE)."""
    records, strings = [], b""
    for name_id, text in ((0, copyright), (8, manufacturer)):
        raw = text.encode("utf-16-be")
        records.append(struct.pack(">6H", 3, 1, 0x409, name_id, len(raw), len(strings)))
        strings += raw
    table = struct.pack(">HHH", 0, len(records), 6 + 12 * len(records)) + b"".join(records) + strings
    head = 16 if collection else 0  # ttcf, version, one font, its offset
    offset = head + 12 + 16
    sfnt = struct.pack(">IHHHH", 0x00010000, 1, 16, 0, 0) + struct.pack(">4sIII", b"name", 0, offset, len(table))
    if collection:
        return b"ttcf" + struct.pack(">HHII", 1, 0, 1, head) + sfnt + table
    return sfnt + table


def windows_file(company, wine=False):
    stub = b"MZ" + b"\0" * 0x3e + (b"Wine builtin DLL" if wine else b"\0" * 16) + b"\0" * 0x100
    key = "CompanyName\0".encode("utf-16-le")
    key += b"\0" * ((-(len(stub) + len(key))) % 4)
    return stub + key + (company + "\0").encode("utf-16-le")


class ReleaseAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / "SOLIDWORKS 2025.app"
        self.files = {
            "Contents/Resources/engine/launch.py": b"print()",
            "Contents/Resources/fonts/LiberationSans-Regular.ttf": font("Copyright (c) 2012 Red Hat, Inc."),
            "Contents/Resources/fonts/Carlito-Regular.ttf": font("Copyright (c) 2010-2013 by tyPoland"),
            "Contents/Resources/wine/lib/wine/x86_64-windows/msvcp140.dll": windows_file("Microsoft Corporation", wine=True),
            "Contents/Resources/wine/share/wine/fonts/tahoma.ttf": font("Copyright (c) 2004 Larry Snyder, Wine"),
            "Contents/Resources/engine/SwBridge.exe": windows_file(""),
        }
        for name, data in self.files.items():
            path = self.app / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def add(self, name, data=b"x"):
        path = self.app / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_a_clean_release_passes(self):
        self.assertEqual(ra.audit(self.app), [])

    def test_finds_what_may_not_be_shipped(self):
        self.add("Contents/Resources/templates/Part.PRTDOT")
        self.add("Contents/Resources/toolbox/swbrowser.sldedb")
        self.add("Contents/Resources/fonts/arial.ttf", font("© 2017 The Monotype Corporation"))
        self.add("Contents/Resources/fonts/calibri.ttc", font("© 2014 Microsoft Corporation", collection=True))
        self.add("Contents/Resources/x/sldworks.exe", windows_file("Dassault Systemes SolidWorks Corp."))
        self.add("Contents/Resources/x/helper.dll", windows_file("Microsoft Corporation"))
        self.add("Contents/Resources/x/VC_redist.x64.exe", b"MZ")
        self.add("Contents/Resources/x/data1.cab")
        found = {item["path"].rsplit("/", 1)[-1]: item["reason"] for item in ra.audit(self.app)}
        self.assertEqual(sorted(found), sorted(["Part.PRTDOT", "swbrowser.sldedb", "arial.ttf", "calibri.ttc",
                                               "sldworks.exe", "helper.dll", "VC_redist.x64.exe", "data1.cab"]))
        self.assertIn("Monotype", found["arial.ttf"])

    def test_reads_a_zip_and_allows_checked_paths(self):
        self.add("Contents/Resources/samples/demo.SLDPRT")
        archive = Path(self.temp.name) / "release.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            for path in self.app.rglob("*"):
                if path.is_file():
                    stream.write(path, f"SOLIDWORKS 2025.app/{path.relative_to(self.app)}")
        found = ra.audit(archive)
        self.assertEqual([item["path"] for item in found], ["SOLIDWORKS 2025.app/Contents/Resources/samples/demo.SLDPRT"])
        self.assertEqual(ra.audit(archive, {found[0]["path"]}), [])

    def test_command_line(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(ra.main([str(self.app)]), 0)
            self.add("Contents/Resources/a.sldmat")
            self.assertEqual(ra.main([str(self.app), "--json"]), 1)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ra.main([str(self.app / "missing.zip")]), 2)


if __name__ == "__main__":
    unittest.main()
