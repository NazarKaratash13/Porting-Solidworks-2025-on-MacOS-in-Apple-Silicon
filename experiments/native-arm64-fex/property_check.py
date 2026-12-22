"""Does SOLIDWORKS accept file properties that the launcher's core wrote without it?

Needs a running SOLIDWORKS without documents, on a copy of the prefix, never the user's own. Everything
happens on files this script makes or copies into the prefix's Public\\Temp\\property-check:

1. SOLIDWORKS saves a part and a drawing whose notes show the drawing's and the part's property.
2. `port-cli` changes both properties while the files are closed.
3. SOLIDWORKS opens them: no errors, new values in the property list and in the notes; saved again, the
   files still read the same without SOLIDWORKS.
4. The same change is made in copies of the documents given with --documents, next to an untouched copy.

    python3 property_check.py --wine WINE --prefix PREFIX --bridge 'C:\\...\\SwBridge.exe' \\
        --cli port-cli --documents DIR

Prints one JSON object; `ok` is true only if every check passed.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from drawing_pdf import guest_path
from solidworks_com import Bridge, ComError

PART, ASSEMBLY, DRAWING = 1, 2, 3  # swDocumentTypes_e
TYPES = {".sldprt": PART, ".sldasm": ASSEMBLY, ".slddrw": DRAWING}
SILENT = 1  # swOpenDocOptions_Silent, swSaveAsOptions_Silent
TEXT, REPLACE = 30, 1  # swCustomInfoText, swCustomPropertyReplaceValue
TEMPLATES = "C:\\ProgramData\\SOLIDWORKS\\SOLIDWORKS 2025\\templates\\"
NAME, BEFORE, AFTER = "Разработал", "Иванов", "Петрова-Водкина № 2"


class Check:
    def __init__(self, args, application):
        self.args, self.application, self.results = args, application, []
        self.folder = args.prefix / "drive_c/users/Public/Temp/property-check"
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True)

    def expect(self, what, actual, wanted):
        self.results.append({"check": what, "ok": actual == wanted, "actual": actual, "expected": wanted})

    def cli(self, method, path, **fields):
        done = subprocess.run([self.args.cli, "call", method, json.dumps({"path": str(path), **fields})],
                              capture_output=True, text=True)
        return json.loads(done.stdout) if done.returncode == 0 else {"error": done.stderr.strip()}

    def stored(self, path):
        report = self.cli("properties.read", path)
        return {item["name"]: item["value"] for item in report.get("properties", [])}

    def open(self, path):
        answer = self.application.call("OpenDoc6", guest_path(self.args.prefix, path), TYPES[path.suffix.lower()],
                                       SILENT, "", 0, 0)
        document, errors, warnings = answer if isinstance(answer, tuple) else (answer, None, None)
        return document, errors, warnings

    def close(self, document):
        self.application.call("CloseDoc", document.call("GetTitle"))

    @staticmethod
    def manager(document):
        return document.get("Extension").get("CustomPropertyManager", "")

    def shown(self, document, name):
        answer = self.manager(document).call("Get5", name, False, "", "", False)
        return answer[2] if isinstance(answer, tuple) and len(answer) > 2 else answer

    def save_as(self, document, path):
        answer = document.get("Extension").call("SaveAs", guest_path(self.args.prefix, path), 0, SILENT, None, 0, 0)
        saved = answer[0] if isinstance(answer, tuple) else answer
        if not saved:
            raise ComError("save", f"SOLIDWORKS did not save {path.name}: {answer}")

    def linked_drawing(self):
        part, drawing = self.folder / "Деталь.SLDPRT", self.folder / "Чертёж.SLDDRW"
        document = self.application.call("NewDocument", TEMPLATES + "Part.PRTDOT", 0, 0, 0)
        self.manager(document).call("Add3", NAME, TEXT, BEFORE, REPLACE)
        self.save_as(document, part)
        sheet = self.application.call("NewDocument", TEMPLATES + "Drawing.DRWDOT", 0, 0, 0)
        self.manager(sheet).call("Add3", NAME, TEXT, BEFORE, REPLACE)
        view = sheet.call("CreateDrawViewFromModelView3", guest_path(self.args.prefix, part), "*Front", 0.1, 0.1, 0)
        self.expect("the drawing has a view of the part", bool(view), True)
        for source in ("PRP", "PRPSHEET"):
            note = sheet.call("InsertNote", f'${source}:"{NAME}"')
            note.call("SetName", source)
        sheet.call("ForceRebuild3", False)
        self.save_as(sheet, drawing)
        self.close(sheet)
        self.close(document)

        for path in (part, drawing):
            self.expect(f"{path.name}: read without SOLIDWORKS", self.stored(path).get(NAME), BEFORE)
            answer = self.cli("properties.write", path, changes=[{"name": NAME, "value": AFTER}])
            self.expect(f"{path.name}: written", answer.get("error"), None)
        sheet, errors, _ = self.open(drawing)
        self.expect("drawing: open errors", errors, 0)
        self.expect("drawing: property", self.shown(sheet, NAME), AFTER)
        self.expect("drawing: notes right after opening", self.notes(sheet), {"PRP": AFTER, "PRPSHEET": AFTER})
        sheet.call("ForceRebuild3", False)
        self.expect("drawing: notes after a rebuild", self.notes(sheet), {"PRP": AFTER, "PRPSHEET": AFTER})
        self.save_as(sheet, drawing)
        self.close(sheet)
        self.expect("drawing: saved by SOLIDWORKS", self.stored(drawing).get(NAME), AFTER)

    @staticmethod
    def notes(sheet):
        found, view = {}, sheet.call("GetFirstView")
        while view:
            for note in view.call("GetNotes") or []:
                if note.call("GetName") in ("PRP", "PRPSHEET"):
                    found[note.call("GetName")] = note.call("GetText")
            view = view.call("GetNextView")
        return found

    def document(self, source):
        opened = {}
        for kind in ("untouched", "changed"):
            folder = self.folder / kind
            folder.mkdir(exist_ok=True)
            path = folder / source.name
            shutil.copy2(source, path)
            path.chmod(0o644)
            wanted = self.stored(path)
            if kind == "changed":
                edits = [item["name"] for item in self.cli("properties.read", path).get("properties", []) if item["editable"]]
                changes = [{"name": name, "value": AFTER} for name in [*edits[:1], NAME]]
                answer = self.cli("properties.write", path, changes=changes)
                if "error" in answer:
                    self.results.append({"check": f"{source.name}: refused", "ok": True, "actual": answer["error"]})
                    return
                wanted.update({item["name"]: item["value"] for item in changes})
            document, errors, warnings = self.open(path)
            opened[kind] = (errors, warnings)
            if not document:
                continue
            if kind == "changed":
                shown = {name: self.shown(document, name) for name in {item["name"] for item in changes}}
                self.expect(f"{source.name}: properties", shown, {name: AFTER for name in shown})
                self.save_as(document, path)
            self.close(document)
        self.expect(f"{source.name}: opens as the untouched copy", opened["changed"], opened["untouched"])
        after = self.stored(self.folder / "changed" / source.name)
        self.expect(f"{source.name}: saved by SOLIDWORKS", {name: after.get(name) for name in wanted}, wanted)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--wine", type=Path, required=True)
    parser.add_argument("--prefix", type=Path, required=True, help="a copy of the prefix")
    parser.add_argument("--bridge", required=True, help="SwBridge.exe as a Windows path inside the prefix")
    parser.add_argument("--cli", required=True, help="port-cli")
    parser.add_argument("--documents", type=Path, help="copies of real documents to try")
    args = parser.parse_args()
    bridge = Bridge([str(args.wine), args.bridge], {**os.environ, "WINEPREFIX": str(args.prefix)}, args.prefix / "drive_c")
    try:
        if not bridge.ready():
            sys.exit("SOLIDWORKS is busy or not running")
        if bridge.application.get("ActiveDoc"):
            sys.exit("Close the documents in SOLIDWORKS first")
        check = Check(args, bridge.application)
        steps = [("linked drawing", check.linked_drawing)]
        for source in sorted(args.documents.iterdir()) if args.documents else []:
            if source.suffix.lower() in TYPES:
                steps.append((source.name, lambda source=source: check.document(source)))
        for name, step in steps:
            try:
                step()
            except ComError as error:
                check.results.append({"check": name, "ok": False, "actual": f"{error.code}: {error}"})
                if error.gone:
                    break
        ok = all(item["ok"] for item in check.results)
        print(json.dumps({"ok": ok, "results": check.results}, ensure_ascii=False, indent=1))
        return 0 if ok else 1
    finally:
        try:
            bridge.release()
        except ComError:
            pass
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())
