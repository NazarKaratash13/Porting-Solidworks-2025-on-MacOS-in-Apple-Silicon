"""Printing drawings: SOLIDWORKS saves the active drawing as a PDF through COM, the Mac prints that PDF.

Wine has no working printer path in this port, so printing goes through a PDF. SOLIDWORKS writes it with
ModelDocExtension.SaveAs and ExportPdfData (all sheets or the current one) into a folder inside the prefix;
this module moves it to a Mac folder, checks it (a PDF, one page per sheet, each page the size of its sheet)
and leaves a job file beside it. The launcher reads the job file and opens the macOS print panel (PDFKit) at
the drawing's paper size, scale 1:1; the PDF is deleted after printing or cancelling.

Only the active document is printed, and only a drawing: a part or an assembly is refused with a plain
reason. Nothing here prints by itself, and nothing reaches a printer without the user's own print panel.

Without Wine: `python3 drawing_pdf.py --inspect drawing.pdf` lists the page sizes of a PDF.
"""

import argparse
import json
import os
import re
import sys
import time
import uuid
import zlib
from pathlib import Path, PureWindowsPath

from solidworks_com import ComError

DRAWING = 3  # swDocDRAWING
EXPORT_PDF = 1  # swExportPdfData
ALL_SHEETS, CURRENT_SHEET = 1, 2  # swExportDataSheetsToExport_e
SILENT_COPY = 1 | 2  # swSaveAsOptions_Silent | swSaveAsOptions_Copy: the drawing keeps its own path
CURRENT_VERSION = 0
POINT_MM = 25.4 / 72
TOLERANCE_MM = 0.5
KINDS = ("print", "export-pdf")

# ISO A and ANSI sizes in mm, portrait. A sheet of another size is "custom".
PAPERS = {"A0": (841, 1189), "A1": (594, 841), "A2": (420, 594), "A3": (297, 420), "A4": (210, 297),
          "ANSI A": (215.9, 279.4), "ANSI B": (279.4, 431.8), "ANSI C": (431.8, 558.8),
          "ANSI D": (558.8, 863.6), "ANSI E": (863.6, 1117.6)}


class PdfError(Exception):
    """code: no_document, not_drawing, save_failed, no_file, not_pdf, pages, size, outside_prefix."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class Sheet:
    def __init__(self, name, width_mm, height_mm):
        self.name, self.width_mm, self.height_mm = name, width_mm, height_mm

    @property
    def paper(self):
        return paper_name(self.width_mm, self.height_mm)

    @property
    def landscape(self):
        return self.width_mm > self.height_mm

    def stored(self):
        return {"name": self.name, "width_mm": round(self.width_mm, 2), "height_mm": round(self.height_mm, 2),
                "paper": self.paper, "orientation": "landscape" if self.landscape else "portrait"}


def paper_name(width_mm, height_mm, tolerance=1.0):
    short, long = sorted((width_mm, height_mm))
    for name, (w, h) in PAPERS.items():
        if abs(short - w) <= tolerance and abs(long - h) <= tolerance:
            return name
    return "custom"


# ---------------------------------------------------------------------- paths


def guest_path(prefix, path):
    """The Windows path of a Mac path under the prefix's drive_c, as C:\\...; None outside it."""
    try:
        relative = Path(path).resolve().relative_to((Path(prefix) / "drive_c").resolve())
    except ValueError:
        return None
    return str(PureWindowsPath("C:\\", *relative.parts))


# ---------------------------------------------------------------------- SOLIDWORKS side


def sheet_of(sheet):
    """Name and size of an ISheet. GetProperties2: paper, template, scale, scale, first angle, width, height (m)."""
    properties = sheet.call("GetProperties2") or []
    if len(properties) < 7:
        raise PdfError("save_failed", "SOLIDWORKS gave no size for a sheet")
    return Sheet(sheet.call("GetName"), float(properties[5]) * 1000, float(properties[6]) * 1000)


def drawing_sheets(document, which):
    if which == "current":
        return [sheet_of(document.call("GetCurrentSheet"))]
    names = document.call("GetSheetNames") or []
    return [sheet_of(document.call("Sheet", name)) for name in names]


def active_drawing(application):
    document = application.get("ActiveDoc")
    if not document:
        raise PdfError("no_document", "No document is open in SOLIDWORKS")
    if document.call("GetType") != DRAWING:
        raise PdfError("not_drawing", "Only a drawing can be printed; open the drawing of this model first")
    return document


def save_pdf(application, document, guest_target, sheets, which, texts):
    """ModelDocExtension.SaveAs to `guest_target`; the drawing itself is neither renamed nor saved."""
    data = application.call("GetExportFileData", EXPORT_PDF)
    if not data:
        raise PdfError("save_failed", "SOLIDWORKS offered no PDF export")
    data.call("SetSheets", CURRENT_SHEET if which == "current" else ALL_SHEETS, texts([s.name for s in sheets]))
    try:
        data.put("ExportAs3D", False)
    except Exception:  # an older ExportPdfData has no 3D PDF
        pass
    answer = document.get("Extension").call("SaveAs", guest_target, CURRENT_VERSION, SILENT_COPY, data, 0, 0)
    saved, errors, warnings = answer if isinstance(answer, (list, tuple)) else (answer, None, None)
    if not saved:
        raise PdfError("save_failed", f"SOLIDWORKS did not save the PDF (errors {errors}, warnings {warnings})")


# ---------------------------------------------------------------------- the PDF


def _objects(data):
    """{number: dictionary text}, from plain objects and from compressed object streams."""
    found = {}
    for match in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)endobj", data, re.S):
        body = match[2]
        stream = re.search(rb"stream\r?\n(.*?)\r?\n?endstream", body, re.S)
        head = body[:stream.start()] if stream else body
        found[int(match[1])] = head
        if stream and re.search(rb"/Type\s*/ObjStm\b", head):
            try:
                content = zlib.decompress(stream[1]) if b"/FlateDecode" in head else stream[1]
                first = int(re.search(rb"/First\s+(\d+)", head)[1])
                count = int(re.search(rb"/N\s+(\d+)", head)[1])
            except (zlib.error, TypeError, ValueError):
                continue
            numbers = [int(item) for item in content[:first].split()][:2 * count]
            pairs = list(zip(numbers[::2], numbers[1::2]))
            for index, (number, offset) in enumerate(pairs):
                end = pairs[index + 1][1] if index + 1 < len(pairs) else len(content) - first
                found.setdefault(number, content[first + offset:first + end])
    return found


def _value(objects, number, key, seen=()):
    """A key of a page, or of the page tree above it (MediaBox and Rotate are inherited)."""
    text = objects.get(number, b"")
    match = re.search(rb"/" + key + rb"\s*(\[[^\]]*\]|-?\d+(?:\.\d+)?|\d+\s+\d+\s+R)", text)
    if match:
        found = match[1]
        reference = re.fullmatch(rb"(\d+)\s+\d+\s+R", found)
        return objects.get(int(reference[1]), b"").strip() if reference else found
    parent = re.search(rb"/Parent\s+(\d+)\s+\d+\s+R", text)
    if parent and int(parent[1]) not in seen:
        return _value(objects, int(parent[1]), key, (*seen, number))
    return None


def _kids(objects, number, depth=0):
    text = objects.get(number, b"")
    if depth > 32:
        return []
    if re.search(rb"/Type\s*/Page\b", text):
        return [number]
    kids = re.search(rb"/Kids\s*\[([^\]]*)\]", text)
    pages = []
    for kid in re.findall(rb"(\d+)\s+\d+\s+R", kids[1]) if kids else ():
        pages += _kids(objects, int(kid), depth + 1)
    return pages


def pdf_pages(path):
    """[(width_mm, height_mm)] of each page in reading order, as shown (after /Rotate)."""
    data = Path(path).read_bytes()
    if not data.startswith(b"%PDF-"):
        raise PdfError("not_pdf", f"{Path(path).name} is not a PDF")
    objects = _objects(data)
    order = []
    for number, text in objects.items():
        if re.search(rb"/Type\s*/Catalog\b", text):
            root = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", text)
            order = _kids(objects, int(root[1])) if root else []
            break
    if not order:
        order = sorted(number for number, text in objects.items() if re.search(rb"/Type\s*/Page\b", text))
    pages = []
    for number in order:
        box = _value(objects, number, b"MediaBox")
        try:
            x0, y0, x1, y1 = (float(item) for item in box.strip(b"[]").split())
        except (AttributeError, ValueError):
            raise PdfError("size", f"page {len(pages) + 1} of {Path(path).name} has no size") from None
        width, height = abs(x1 - x0) * POINT_MM, abs(y1 - y0) * POINT_MM
        rotate = _value(objects, number, b"Rotate")
        if rotate and int(float(rotate)) % 180:
            width, height = height, width
        pages.append((width, height))
    return pages


def check(path, sheets, tolerance=TOLERANCE_MM):
    """Problems with the PDF of `sheets`: page count, then size of each page (either orientation)."""
    pages = pdf_pages(path)
    if len(pages) != len(sheets):
        return [f"{len(pages)} pages for {len(sheets)} sheets"]
    problems = []
    for index, ((width, height), sheet) in enumerate(zip(pages, sheets), 1):
        if not any(abs(width - w) <= tolerance and abs(height - h) <= tolerance
                   for w, h in ((sheet.width_mm, sheet.height_mm), (sheet.height_mm, sheet.width_mm))):
            problems.append(f"page {index}: {width:.1f}×{height:.1f} mm, sheet {sheet.name!r} is "
                            f"{sheet.width_mm:.1f}×{sheet.height_mm:.1f} mm")
    return problems


# ---------------------------------------------------------------------- one print job


def export(application, prefix, scratch, destination, which="current", texts=None, wait=30.0):
    """Save the active drawing as `destination` (a Mac path); returns the job (dict).

    `scratch` is a folder under the prefix's drive_c where SOLIDWORKS writes; the PDF is moved out of it.
    Nothing is left in `scratch` either way, and nothing at `destination` unless the PDF passed the check."""
    if which not in ("current", "all"):
        raise ValueError("which is 'current' or 'all'")
    if texts is None:
        from solidworks_com import texts
    scratch, destination = Path(scratch), Path(destination)
    temporary = scratch / f"cad-print-{uuid.uuid4().hex}.pdf"
    target = guest_path(prefix, temporary)
    if target is None:
        raise PdfError("outside_prefix", f"{scratch} is not inside the Wine prefix")
    document = active_drawing(application)
    sheets = drawing_sheets(document, which)
    if not sheets:
        raise PdfError("save_failed", "The drawing has no sheets")
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        save_pdf(application, document, target, sheets, which, texts)
        deadline = time.monotonic() + wait  # a SaveAs may return before Wine has closed the file
        while not (temporary.is_file() and temporary.stat().st_size) and time.monotonic() < deadline:
            time.sleep(0.2)
        if not temporary.is_file() or not temporary.stat().st_size:
            raise PdfError("no_file", "SOLIDWORKS reported the PDF as saved but no file appeared")
        problems = check(temporary, sheets)
        if problems:
            raise PdfError("pages" if "pages for" in problems[0] else "size", "; ".join(problems))
        destination.parent.mkdir(parents=True, exist_ok=True)
        if same_disk(temporary, destination.parent):
            os.replace(temporary, destination)
        else:
            move(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    job = {"pdf": str(destination), "title": document.call("GetTitle"), "which": which,
           "sheets": [sheet.stored() for sheet in sheets], "scale": "1:1", "created": time.time()}
    return job


def same_disk(path, folder):
    try:
        return path.stat().st_dev == folder.stat().st_dev
    except OSError:
        return False


def move(source, destination):
    partial = destination.with_name(f".{destination.name}.partial")
    try:
        partial.write_bytes(source.read_bytes())
        os.replace(partial, destination)
    finally:
        partial.unlink(missing_ok=True)


def write_job(job):
    """The launcher waits for <name>.job.json beside the PDF; written whole or not at all."""
    path = Path(job["pdf"]).with_suffix(".job.json")
    partial = path.with_name(f".{path.name}.partial")
    partial.write_text(json.dumps(job, ensure_ascii=False, indent=1))
    os.replace(partial, path)
    return path


def clean(folder, older_than=24 * 3600, now=None):
    """Delete print jobs (PDF and job file) left from an earlier session; returns the names removed."""
    now = time.time() if now is None else now
    removed = []
    for path in sorted(Path(folder).glob("cad-print-*")) if Path(folder).is_dir() else ():
        try:
            if now - path.stat().st_mtime > older_than:
                path.unlink()
                removed.append(path.name)
        except OSError:
            pass
    return removed


class Printing:
    """Answers "print" and "export-pdf" requests of the native menu while the design table service runs.

    `ask(text)` shows a message in SOLIDWORKS; `jobs` is the Mac folder the launcher watches."""

    def __init__(self, prefix, scratch, jobs, ask, which=lambda: "all"):
        self.prefix, self.scratch, self.jobs, self.ask, self.which = prefix, scratch, Path(jobs), ask, which
        clean(self.jobs)

    def __call__(self, application, kind, token=None):
        if token is not None:
            token = str(uuid.UUID(token))
        name = token or uuid.uuid4().hex
        destination = self.jobs / f"cad-print-{name}.pdf"
        try:
            job = export(application, self.prefix, self.scratch, destination,
                         "current" if kind == "print" else self.which())
        except (PdfError, ComError, OSError) as error:
            if token is None:
                self.ask(str(error))
                return None
            self.jobs.mkdir(parents=True, exist_ok=True)
            return write_job({"pdf": str(destination), "error": str(error)})
        job["action"] = "print" if kind == "print" else "save"
        return write_job(job)


# ---------------------------------------------------------------------- command line

EXIT_OK, EXIT_ARGUMENTS, EXIT_NOT_DRAWING, EXIT_FAILED = 0, 2, 3, 4


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect", type=Path, metavar="PDF", help="list the page sizes of a PDF (no Wine)")
    mode.add_argument("--export-pdf", type=Path, metavar="PDF", help="save the active drawing as this PDF")
    parser.add_argument("--sheet", choices=("current", "all"), default="all")
    parser.add_argument("--wine", type=Path, help="wine of the running session")
    parser.add_argument("--prefix", type=Path, help="the Wine prefix of the running session")
    parser.add_argument("--bridge", help="SwBridge.exe as a Windows path inside the prefix")
    args = parser.parse_args(argv)
    if args.inspect:
        try:
            pages = pdf_pages(args.inspect)
        except (OSError, PdfError) as error:
            print(json.dumps({"ok": False, "error": str(error)}))
            return EXIT_FAILED
        print(json.dumps({"ok": True, "pages": [{"width_mm": round(w, 2), "height_mm": round(h, 2),
                                                  "paper": paper_name(w, h)} for w, h in pages]}))
        return EXIT_OK
    if not (args.wine and args.prefix and args.bridge):
        parser.error("--export-pdf needs --wine, --prefix and --bridge")
    from solidworks_com import Bridge, ComError
    env = {**os.environ, "WINEPREFIX": str(args.prefix)}
    bridge = Bridge([str(args.wine), args.bridge], env, args.prefix / "drive_c")
    try:
        if not bridge.ready():
            print(json.dumps({"ok": False, "error": "SOLIDWORKS is busy or not running"}))
            return EXIT_FAILED
        job = export(bridge.application, args.prefix, args.prefix / "drive_c/users/Public/Temp/cad-print",
                     args.export_pdf.expanduser().resolve(), args.sheet)
        print(json.dumps({"ok": True, **job}, ensure_ascii=False))
        return EXIT_OK
    except PdfError as error:
        print(json.dumps({"ok": False, "code": error.code, "error": str(error)}))
        return EXIT_NOT_DRAWING if error.code in ("no_document", "not_drawing") else EXIT_FAILED
    except ComError as error:
        print(json.dumps({"ok": False, "code": error.code, "error": str(error)}))
        return EXIT_FAILED
    finally:
        try:
            bridge.release()
        except ComError:
            pass
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())
