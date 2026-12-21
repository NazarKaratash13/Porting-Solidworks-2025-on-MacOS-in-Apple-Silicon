"""Level 1 of "Speed up SOLIDWORKS": warm the caches SOLIDWORKS fills on first use, without changing documents.

In a running session, through SwBridge, it opens the user's own recent documents read-only and silently,
rebuilds them in memory, turns the view through the standard orientations, and closes them without saving.
That fills what persists in the prefix (SOLIDWORKS' first-use setup, shader and graphics caches, .NET
native images) and what macOS keeps in its file cache. With no recent documents it opens a new part from the
user's default template and closes it unsaved. A document the user already has open is left alone.

It checks the space first (disk_budget, with its 25 GiB reserve), reports the time of every step, and stops
between steps when cancelled. Nothing is saved, nothing of SOLIDWORKS is replaced, FEX settings are unchanged.

    python3 warmup.py --plan --prefix PREFIX --recents ~/Library/Application\\ Support/.../recents.json
    python3 warmup.py --run  --prefix PREFIX --recents ... --wine WINE --bridge 'C:\\...\\SwBridge.exe'
"""

import argparse
import json
import os
from pathlib import Path, PureWindowsPath
import sys
import time

import disk_budget

KINDS = {".sldprt": 1, ".sldasm": 2, ".slddrw": 3}  # swDocumentTypes_e
SILENT_READ_ONLY = 1 | 2  # swOpenDocOptions_Silent | swOpenDocOptions_ReadOnly
VIEWS = (("*Front", 1), ("*Top", 5), ("*Right", 4), ("*Isometric", 7))
DEFAULT_PART_TEMPLATE = 8  # swDefaultTemplatePart
ESTIMATE = 2 * disk_budget.GIB  # caches and logs a warm-up may add


def recent_documents(path, limit=3):
    """Existing SOLIDWORKS documents from the launcher's recents.json, newest first, one of each kind first."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return []
    opened, hidden = data.get("opened") or {}, data.get("hidden") or {}

    def when(value):
        return value if isinstance(value, (int, float)) else 0

    found = []
    for name, date in sorted(opened.items(), key=lambda item: when(item[1]), reverse=True):
        path = Path(name)
        if name in hidden or path.suffix.lower() not in KINDS or not path.is_file():
            continue
        found.append(path)
    first, kinds = [], set()
    for path in found:  # the newest part, assembly and drawing before a second of any kind
        if path.suffix.lower() not in kinds:
            kinds.add(path.suffix.lower())
            first.append(path)
    return (first + [path for path in found if path not in first])[:limit]


def drives(prefix):
    """{Mac folder: drive letter} of the prefix's dosdevices."""
    mapped = {}
    for link in Path(prefix, "dosdevices").glob("?:"):
        try:
            mapped[link.resolve(strict=True)] = link.name[0].upper()
        except OSError:
            continue
    return mapped


def guest_of(prefix, path, mapped=None):
    """The Windows path of a Mac file through the drive whose folder holds it most closely; None if none does."""
    mapped = drives(prefix) if mapped is None else mapped
    path = Path(path).resolve()
    best = None
    for folder, letter in mapped.items():
        if path == folder or folder in path.parents:
            if best is None or len(folder.parts) > len(best[0].parts):
                best = (folder, letter)
    if best is None:
        return None
    return str(PureWindowsPath(f"{best[1]}:\\", *path.relative_to(best[0]).parts))


def space(prefix, free=None):
    return disk_budget.plan(prefix, ESTIMATE, free=free)


class Cancelled(Exception):
    pass


class Warmup:
    """`application` is SwBridge's ISldWorks; `progress(step, done, total)` is told before each document."""

    def __init__(self, application, convert, cancelled=lambda: False, progress=lambda *_: None,
                 clock=time.monotonic):
        self.application, self.convert, self.cancelled = application, convert, cancelled
        self.progress, self.clock, self.steps = progress, clock, []

    def timed(self, name, work):
        if self.cancelled():
            raise Cancelled()
        start = self.clock()
        try:
            result = work()
        except Exception as error:  # a failed step is reported, the next document still runs
            self.steps.append({"step": name, "seconds": round(self.clock() - start, 3), "error": str(error)})
            raise
        self.steps.append({"step": name, "seconds": round(self.clock() - start, 3)})
        return result

    def document(self, path):
        guest = self.convert(path)
        if guest is None:
            self.steps.append({"step": f"open {path.name}", "skipped": "not reachable from Windows"})
            return
        if self.application.call("GetOpenDocumentByName", guest):
            self.steps.append({"step": f"open {path.name}", "skipped": "already open"})
            return
        answer = self.timed(f"open {path.name}", lambda: self.application.call(
            "OpenDoc6", guest, KINDS[path.suffix.lower()], SILENT_READ_ONLY, "", 0, 0))
        document = answer[0] if isinstance(answer, (list, tuple)) else answer
        if not document:
            self.steps[-1]["error"] = "SOLIDWORKS did not open it"
            return
        title = document.call("GetTitle")
        try:
            self.timed(f"rebuild {path.name}", lambda: document.call("ForceRebuild3", False))
            for name, number in VIEWS:
                self.timed(f"view {name} {path.name}", lambda: (document.call("ShowNamedView2", name, number),
                                                               document.call("GraphicsRedraw2")))
        finally:
            self.application.call("QuitDoc", title)  # closes without saving

    def new_part(self):
        template = self.application.call("GetUserPreferenceStringValue", DEFAULT_PART_TEMPLATE)
        document = self.timed("new part", lambda: self.application.call("NewDocument", template, 0, 0, 0))
        if document:
            self.application.call("QuitDoc", document.call("GetTitle"))

    def run(self, documents):
        started = self.clock()
        status = "done"
        try:
            for index, path in enumerate(documents):
                self.progress(path.name, index, len(documents))
                try:
                    self.document(path)
                except Cancelled:
                    raise
                except Exception as error:
                    if getattr(error, "gone", False):
                        status = "SOLIDWORKS closed"
                        break
            if not documents:
                self.progress("new part", 0, 1)
                try:
                    self.new_part()
                except Exception as error:
                    if getattr(error, "gone", False):
                        status = "SOLIDWORKS closed"
        except Cancelled:
            status = "cancelled"
        return {"status": status, "seconds": round(self.clock() - started, 3), "steps": self.steps,
                "failed": sum(1 for step in self.steps if "error" in step)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="space and documents only; SOLIDWORKS is not touched")
    mode.add_argument("--run", action="store_true")
    parser.add_argument("--prefix", type=Path, required=True)
    parser.add_argument("--recents", type=Path, required=True)
    parser.add_argument("--wine", type=Path)
    parser.add_argument("--bridge", help="SwBridge.exe as a Windows path inside the prefix")
    args = parser.parse_args(argv)
    budget = space(args.prefix)
    documents = recent_documents(args.recents)
    plan = {"space": budget, "space_text": disk_budget.describe(budget),
            "documents": [{"path": str(path), "windows": guest_of(args.prefix, path)} for path in documents]}
    if args.plan or not budget["ok"]:
        print(json.dumps({"ok": budget["ok"], **plan}, ensure_ascii=False, indent=1))
        return 0 if budget["ok"] else 1
    if not (args.wine and args.bridge):
        parser.error("--run needs --wine and --bridge")
    from solidworks_com import Bridge
    bridge = Bridge([str(args.wine), args.bridge], {**os.environ, "WINEPREFIX": str(args.prefix)},
                    args.prefix / "drive_c")
    try:
        if not bridge.ready():
            print(json.dumps({"ok": False, "error": "SOLIDWORKS is busy or not running"}))
            return 1
        mapped = drives(args.prefix)
        report = Warmup(bridge.application, lambda path: guest_of(args.prefix, path, mapped),
                        progress=lambda name, done, total: print(f"{done + 1}/{max(total, 1)} {name}",
                                                                 file=sys.stderr, flush=True)).run(documents)
        print(json.dumps({"ok": report["status"] == "done", **plan, "report": report}, ensure_ascii=False, indent=1))
        return 0 if report["status"] == "done" else 1
    finally:
        try:
            bridge.release()
        except Exception:
            pass
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())
