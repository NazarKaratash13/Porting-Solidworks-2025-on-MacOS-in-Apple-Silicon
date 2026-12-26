from pathlib import Path, PureWindowsPath
import io
import json
import os
import tempfile
import time
import unittest
import zlib
from contextlib import redirect_stdout

import design_tables as dt
import drawing_pdf as dp

A3 = (420.0, 297.0)
A4 = (297.0, 210.0)


def points(mm):
    return mm / dp.POINT_MM


def plain_pdf(sizes, inherit=False, rotate=()):
    """A small PDF; with `inherit` the size is on the page tree, not on the pages."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + index} 0 R" for index in range(len(sizes)))
    tree = f"<< /Type /Pages /Kids [{kids}] /Count {len(sizes)}"
    if inherit:
        tree += f" /MediaBox [0 0 {points(sizes[0][0]):.3f} {points(sizes[0][1]):.3f}]"
    objects.append(tree + " >>")
    for index, (width, height) in enumerate(sizes):
        page = "<< /Type /Page /Parent 2 0 R"
        if not inherit:
            page += f" /MediaBox [0 0 {points(width):.3f} {points(height):.3f}]"
        if index in rotate:
            page += " /Rotate 90"
        objects.append(page + " >>")
    body = b"%PDF-1.7\n"
    for number, text in enumerate(objects, 1):
        body += f"{number} 0 obj\n{text}\nendobj\n".encode()
    return body + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


def compressed_pdf(sizes):
    """Pages inside a FlateDecode object stream, as SOLIDWORKS and most writers save them."""
    inner = [(2, f"<< /Type /Pages /Kids [{' '.join(f'{3 + i} 0 R' for i in range(len(sizes)))}] >>")]
    for index, (width, height) in enumerate(sizes):
        inner.append((3 + index, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {points(width):.3f} "
                                 f"{points(height):.3f}] >>"))
    offsets, content = [], b""
    for number, text in inner:
        offsets.append(f"{number} {len(content)}")
        content += text.encode() + b"\n"
    header = (" ".join(offsets) + "\n").encode()
    stream = zlib.compress(header + content)
    return (b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            + f"9 0 obj\n<< /Type /ObjStm /N {len(inner)} /First {len(header)} /Filter /FlateDecode "
              f"/Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream\nendobj\n%%EOF\n")


class Fake:
    """A COM object: answers by name, from values or functions."""

    def __init__(self, **answers):
        self.answers, self.log = answers, []

    def call(self, name, *arguments, timeout=0):
        self.log.append((name, *arguments))
        answer = self.answers.get(name)
        return answer(*arguments) if callable(answer) else answer

    get = call

    def put(self, name, value):
        self.log.append((f"put {name}", value))


def sheet(name, size):
    return Fake(GetName=name, GetProperties2=[12, 0, 1, 1, 0, size[0] / 1000, size[1] / 1000, 1])


class Session:
    """A prefix with SOLIDWORKS showing a drawing of `sizes`; `writes` decides what SaveAs leaves."""

    def __init__(self, root, sizes, kind=dp.DRAWING, writes=None, saved=True):
        self.prefix = Path(root) / "prefix"
        (self.prefix / "drive_c").mkdir(parents=True)
        self.sheets = [sheet(f"Sheet{index}", size) for index, size in enumerate(sizes, 1)]
        self.saves, self.chosen = [], []
        self.data = Fake(SetSheets=lambda which, names: self.chosen.extend(getattr(names, "value", names)) or True)
        size = {s.answers["GetName"]: tuple(sizes[i]) for i, s in enumerate(self.sheets)}

        def save_as(target, version, options, data, errors, warnings):
            self.saves.append((target, options))
            path = self.prefix / "drive_c" / Path(*PureWindowsPath(target).parts[1:])
            chosen = [size[name] for name in self.chosen]  # SOLIDWORKS saves the sheets it was given
            content = writes(chosen) if writes else plain_pdf(chosen)
            if content is not None:
                path.write_bytes(content)
            return (saved, 0 if saved else 1, 0)

        self.extension = Fake(SaveAs=save_as)
        self.document = Fake(GetType=kind, GetTitle="bracket - Sheet1", Extension=self.extension,
                             GetCurrentSheet=self.sheets[0] if self.sheets else None,
                             GetSheetNames=[s.answers["GetName"] for s in self.sheets],
                             Sheet=lambda name: next(s for s in self.sheets if s.answers["GetName"] == name))
        self.application = Fake(ActiveDoc=self.document, GetExportFileData=self.data)
        self.scratch = self.prefix / "drive_c/users/Public/Temp/cad-print"
        self.jobs = Path(root) / "Caches/print"


def texts(values):
    return list(values)


class DrawingPdfTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_reads_page_sizes(self):
        pages = dp.pdf_pages(self.write("a.pdf", plain_pdf([A3, A4])))
        self.assertEqual([(round(w, 1), round(h, 1)) for w, h in pages], [A3, A4])

    def test_reads_inherited_rotated_and_compressed_pages(self):
        inherited = dp.pdf_pages(self.write("b.pdf", plain_pdf([A3, A3], inherit=True)))
        self.assertEqual(len(inherited), 2)
        self.assertAlmostEqual(inherited[1][0], 420.0, places=1)
        rotated = dp.pdf_pages(self.write("c.pdf", plain_pdf([A3], rotate=(0,))))
        self.assertAlmostEqual(rotated[0][0], 297.0, places=1)
        packed = dp.pdf_pages(self.write("d.pdf", compressed_pdf([A4, A3, A3])))
        self.assertEqual([dp.paper_name(*page) for page in packed], ["A4", "A3", "A3"])

    def test_refuses_what_is_not_a_pdf(self):
        with self.assertRaises(dp.PdfError) as caught:
            dp.pdf_pages(self.write("e.pdf", b"<html>"))
        self.assertEqual(caught.exception.code, "not_pdf")

    def test_paper_names(self):
        self.assertEqual(dp.paper_name(420, 297), "A3")
        self.assertEqual(dp.paper_name(279.4, 431.8), "ANSI B")
        self.assertEqual(dp.paper_name(400, 300), "custom")

    def test_check_counts_pages_and_sizes(self):
        path = self.write("f.pdf", plain_pdf([A3]))
        a3, a4 = dp.Sheet("1", *A3), dp.Sheet("2", *A4)
        self.assertEqual(dp.check(path, [a3]), [])
        self.assertEqual(dp.check(path, [dp.Sheet("1", 297.0, 420.0)]), [])  # either orientation
        self.assertIn("1 pages for 2 sheets", dp.check(path, [a3, a4])[0])
        self.assertIn("page 1", dp.check(path, [a4])[0])
        self.assertTrue(dp.check(path, [dp.Sheet("1", 420.6, 297.0)]))  # more than 0.5 mm off

    def test_guest_path(self):
        prefix = self.root / "prefix"
        (prefix / "drive_c/tmp").mkdir(parents=True)
        self.assertEqual(dp.guest_path(prefix, prefix / "drive_c/tmp/a.pdf"), "C:\\tmp\\a.pdf")
        self.assertIsNone(dp.guest_path(prefix, self.root / "elsewhere.pdf"))

    def test_exports_all_sheets_and_cleans_up(self):
        session = Session(self.root, [A3, A4])
        destination = self.root / "out/drawing.pdf"
        job = dp.export(session.application, session.prefix, session.scratch, destination, "all", texts)
        self.assertEqual([s["paper"] for s in job["sheets"]], ["A3", "A4"])
        self.assertEqual(job["sheets"][0]["orientation"], "landscape")
        self.assertTrue(destination.is_file())
        self.assertEqual(list(session.scratch.iterdir()), [])
        target, options = session.saves[0]
        self.assertTrue(target.startswith("C:\\users\\Public\\Temp\\cad-print\\cad-print-"))
        self.assertEqual(options, dp.SILENT_COPY)  # the drawing keeps its own name
        self.assertIn(("SetSheets", dp.ALL_SHEETS, ["Sheet1", "Sheet2"]), session.data.log)
        self.assertIn(("put ExportAs3D", False), session.data.log)

    def test_exports_the_current_sheet(self):
        session = Session(self.root, [A3, A4])
        job = dp.export(session.application, session.prefix, session.scratch, self.root / "one.pdf",
                        "current", texts, wait=0)
        self.assertEqual([s["name"] for s in job["sheets"]], ["Sheet1"])
        self.assertIn(("SetSheets", dp.CURRENT_SHEET, ["Sheet1"]), session.data.log)

    def test_refuses_a_part(self):
        session = Session(self.root, [A3], kind=1)
        with self.assertRaises(dp.PdfError) as caught:
            dp.export(session.application, session.prefix, session.scratch, self.root / "p.pdf", "all", texts)
        self.assertEqual(caught.exception.code, "not_drawing")
        self.assertEqual(session.saves, [])

    def test_failures_leave_nothing(self):
        cases = {"save_failed": dict(saved=False), "no_file": dict(writes=lambda sizes: None),
                 "pages": dict(writes=lambda sizes: plain_pdf(sizes[:1])),
                 "size": dict(writes=lambda sizes: plain_pdf([A4 for _ in sizes]))}
        for code, options in cases.items():
            with self.subTest(code=code), tempfile.TemporaryDirectory() as root:
                session = Session(root, [A3, A3], **options)
                destination = Path(root) / "out/x.pdf"
                with self.assertRaises(dp.PdfError) as caught:
                    dp.export(session.application, session.prefix, session.scratch, destination, "all",
                              texts, wait=0)
                self.assertEqual(caught.exception.code, code)
                self.assertFalse(destination.exists())
                self.assertEqual(list(session.scratch.iterdir()), [])

    def test_printing_answers_a_request_with_a_job_file(self):
        session = Session(self.root, [A3])
        messages = []
        printing = dp.Printing(session.prefix, session.scratch, session.jobs, messages.append)
        job_file = printing(session.application, "print")
        job = json.loads(job_file.read_text())
        self.assertEqual(job["action"], "print")
        self.assertTrue(Path(job["pdf"]).is_file())
        self.assertEqual(job["sheets"][0]["paper"], "A3")
        refused = Session(self.root / "part", [A3], kind=2)
        self.assertIsNone(dp.Printing(refused.prefix, refused.scratch, refused.jobs, messages.append)(
            refused.application, "export-pdf"))
        self.assertIn("Only a drawing", messages[-1])

    def test_clean_removes_old_jobs_only(self):
        folder = self.root / "jobs"
        folder.mkdir()
        old, new = folder / "cad-print-old.pdf", folder / "cad-print-new.pdf"
        old.write_bytes(b"%PDF-")
        new.write_bytes(b"%PDF-")
        os.utime(old, (time.time() - 3 * 86400,) * 2)
        (folder / "keep.pdf").write_bytes(b"%PDF-")
        self.assertEqual(dp.clean(folder), ["cad-print-old.pdf"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["cad-print-new.pdf", "keep.pdf"])

    def test_command_line_inspect(self):
        path = self.write("g.pdf", plain_pdf([A3]))
        output = io.StringIO()
        with redirect_stdout(output):
            code = dp.main(["--inspect", str(path)])
        self.assertEqual(code, dp.EXIT_OK)
        self.assertEqual(json.loads(output.getvalue())["pages"][0]["paper"], "A3")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(dp.main(["--inspect", str(self.write("h.pdf", b"nope"))]), dp.EXIT_FAILED)


class DesignTableHandlerTests(unittest.TestCase):
    def test_other_request_kinds_go_to_their_handler(self):
        with tempfile.TemporaryDirectory() as root:
            requests = Path(root) / "requests"
            requests.mkdir()
            seen, opened = [], []
            application = object()
            bridge = type("Bridge", (), {"ready": lambda self: True, "release": lambda self: None, "let_go": lambda self: None,
                                         "application": application})()
            tables = dt.DesignTables(lambda: bridge, lambda path: None, dt.Words(), Path(root) / "state",
                                     (requests,), lambda: {},
                                     handlers={"print": lambda app, kind: seen.append((app, kind))})
            tables.open_active = opened.append
            (requests / "1.request").write_text("print 7\n")  # after the start, which drops old requests
            (requests / "2.request").write_text("design-table 9\n")
            tables.step()
            self.assertEqual(seen, [(application, "print")])
            self.assertEqual(opened, [["design-table"]])
            self.assertEqual(list(requests.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
