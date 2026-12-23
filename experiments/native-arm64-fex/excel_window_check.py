#!/usr/bin/env python3
"""Checks on a Mac, without SOLIDWORKS, that unsaved cells of a workbook can be read from Microsoft Excel.

    python3 -B excel_window_check.py          makes a workbook in a temporary folder, opens it in Excel, changes
                                              it there without saving, reads it back, closes it without saving
    python3 -B excel_window_check.py --watch BOOK.xlsx
                                              only reads: prints every second what an open workbook holds, to see
                                              what happens while a cell is being typed into

Other workbooks open in Excel are not touched. macOS asks once whether the terminal may control Excel."""
import argparse
import atexit
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time

from design_tables import Excel, View
import workbook as xlsx

SHEET = "Таблица"
EXPECTED = {(1, 1): "D1@Sketch1", (1, 2): "12.5", (1, 3): 25.25, (2, 1): "0012", (2, 2): "1000.125", (2, 3): "ok"}


def tell(book, *lines):
    script = "\n".join(['tell application id "com.microsoft.Excel"', "with timeout of 60 seconds",
                        *(line.format(book=f"workbook {Excel.literal(book)}") for line in lines), "end timeout", "end tell"])
    return sp.run(["/usr/bin/osascript", "-"], input=script, text=True, stdout=sp.PIPE, stderr=sp.PIPE)


def look(path, area="A1:F9", patient=False):
    started = time.monotonic()
    view = Excel.view(path, SHEET, area, patient)
    return view, time.monotonic() - started


def check():
    with tempfile.TemporaryDirectory(prefix="excel-window-") as folder:
        path = Path(folder).resolve() / f"window check {int(time.time())}.xlsx"
        rows = [(1, [(1, "D1@Sketch1", xlsx.TEXT), (2, 10.0, xlsx.NUMBER)]), (2, [(1, "0012", xlsx.TEXT)])]
        xlsx.write_file(path, xlsx.new_workbook([(SHEET, xlsx.new_sheet(rows))], {}))
        before, failures = path.read_bytes(), []

        def expect(what, found, wanted):
            print(f"{'ok  ' if found == wanted else 'FAIL'} {what}: {found!r}")
            if found != wanted:
                failures.append(what)

        Excel.open(path)
        for _ in range(60):
            if Excel.has_open(path) and Excel.running():
                break
            time.sleep(1)
        time.sleep(2)
        try:
            view, _ = look(path, patient=True)
            expect("an untouched workbook", view.state, "saved")
            cell = 'range "{}" of worksheet "' + SHEET + '" of '
            done = tell(path.name, *(f"set {part} of {cell.format(where)}{{book}} to {value}" for part, where, value in (
                ("value", "B1", "12.5"), ("formula", "C1", '"=B1*2+0.25"'), ("value", "B2", "1000.125"),
                ("formula", "C2", '"=IF(B1>1,\\"ok\\",\\"no\\")"'))))
            expect("setting cells", done.stderr.strip(), "")
            view, seconds = look(path)
            expect("unsaved cells", view, View("unsaved", EXPECTED, frozenset({(1, 3), (2, 3)})))
            print(f"     read in {seconds:.2f} s with the reader already running")
            times = sorted(look(path)[1] for _ in range(20))
            print(f"     20 more: middle {times[10]:.3f} s, slowest {times[-1]:.3f} s")
            print(f"     seconds since the last key or click: {Excel.idle()}")
            expect("the file is untouched", path.read_bytes() == before, True)
        finally:
            tell(path.name, "close {book} saving no")
        time.sleep(1)
        expect("closed", Excel.has_open(path), False)
    print("PASS" if not failures else f"FAILED: {', '.join(failures)}")
    return bool(failures)


def watch(path):
    sheet = xlsx.Workbook(path.read_bytes()).sheets[0].name
    while True:
        started = time.monotonic()
        view = Excel.view(path, sheet, "A1:F9")
        print(f"{time.strftime('%H:%M:%S')} {time.monotonic() - started:5.2f} s {view.state} {view.cells}", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    atexit.register(Excel.stop)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--watch", type=Path, metavar="BOOK.xlsx")
    options = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("this check needs a Mac with Microsoft Excel")
    try:
        sys.exit(watch(options.watch.resolve()) if options.watch else check())
    except KeyboardInterrupt:
        pass
