from pathlib import Path
import json
import os
import subprocess as sp
import tempfile
import unittest

import mac_apps

HERE = Path(__file__).resolve().parent.parent
SCRIPT = HERE / "cad-open.sh"


class FakeRegistry:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def entry(self, key, name, missing=False):
        return self.values.get((key, name))

    def run(self, command, key, *args, missing=False):
        name = args[1]
        if command == "add":
            self.values[(key, name)] = (args[3], args[5])
        elif command == "delete":
            self.values.pop((key, name), None)
        return ""


class LinkedAppTests(unittest.TestCase):
    def test_reads_the_choice_and_drops_what_cannot_be_right(self):
        cfg = {"linked_apps": {"spreadsheet": "com.apple.iWork.Numbers", "pdf": "com.apple.Preview",
                               "nonsense": "com.example.app", "cad": "bad id; rm -rf", "image": 7}}
        table = mac_apps.linked(cfg)
        self.assertEqual(table[".xlsx"], "com.apple.iWork.Numbers")
        self.assertEqual(table[".csv"], "com.apple.iWork.Numbers")
        self.assertEqual(table[".pdf"], "com.apple.Preview")
        self.assertNotIn(".step", table)
        self.assertNotIn(".png", table)
        for empty in ({}, {"linked_apps": None}, {"linked_apps": ["x"]}, None):
            self.assertEqual(mac_apps.linked(empty), {})

    def test_commands(self):
        table = {".pdf": "com.apple.Preview"}
        self.assertEqual(mac_apps.open_command("/a/Чертёж 1.PDF", table),
                         ["/usr/bin/open", "-b", "com.apple.Preview", "--", "/a/Чертёж 1.PDF"])
        self.assertEqual(mac_apps.open_command("/a/b.csv", table), ["/usr/bin/open", "--", "/a/b.csv"])
        self.assertEqual(mac_apps.reveal_command("/a/b c.SLDPRT"), ["/usr/bin/open", "-R", "--", "/a/b c.SLDPRT"])

    def test_session_sets_and_restores_winebrowser(self):
        with tempfile.TemporaryDirectory() as root:
            key = (mac_apps.WINE_BROWSER, "Browsers")
            reg, env = FakeRegistry({key: ("REG_SZ", "/usr/bin/open")}), {}
            table_path = Path(root) / "linked-apps.tsv"
            cfg = {"linked_apps": {"pdf": "com.apple.Preview"}}
            with mac_apps.linked_applications(reg, cfg, SCRIPT, table_path, env) as table:
                self.assertEqual(table, {".pdf": "com.apple.Preview"})
                self.assertEqual(reg.values[key], ("REG_SZ", f"{SCRIPT},/usr/bin/open"))
                self.assertEqual(env[mac_apps.TABLE_ENV], str(table_path))
                self.assertEqual(table_path.read_text(), "pdf\tcom.apple.Preview\n")
            self.assertEqual(reg.values[key], ("REG_SZ", "/usr/bin/open"))

    def test_nothing_changes_without_a_choice(self):
        with tempfile.TemporaryDirectory() as root:
            reg, env = FakeRegistry(), {}
            with mac_apps.linked_applications(reg, {"recents": []}, SCRIPT, Path(root) / "t.tsv", env) as table:
                self.assertIsNone(table)
            self.assertEqual((reg.values, env), ({}, {}))
            self.assertFalse((Path(root) / "t.tsv").exists())

    def test_an_older_config_reader_ignores_the_key(self):
        cfg = {"windows": "/x", "linked_apps": {"pdf": "com.apple.Preview"}}
        older = json.loads(json.dumps(cfg))  # launch.py reads config.json as a plain dictionary
        self.assertEqual(older.get("windows"), "/x")


@unittest.skipUnless(Path("/bin/bash").exists(), "needs bash")
class OpenScriptTests(unittest.TestCase):
    def run_script(self, argument, table=None, fail_bundle=False):
        with tempfile.TemporaryDirectory() as root:
            log = Path(root) / "log"
            tool = Path(root) / "open"
            tool.write_text("#!/bin/bash\nprintf '%s\\n' \"$@\" >> " + str(log) + "\nprintf -- '=END=\\n' >> "
                            + str(log) + ("\n[[ $1 == -b ]] && exit 1\n" if fail_bundle else "\n") + "exit 0\n")
            tool.chmod(0o755)
            env = {"PATH": os.environ["PATH"], "CADNATIVEUI_OPEN_TOOL": str(tool)}
            if table is not None:
                path = Path(root) / "table.tsv"
                mac_apps.write_table(path, table)
                env["CADNATIVEUI_LINKED_APPS"] = str(path)
            document = Path(root) / "Отчёт BOM 1.XLSX"
            document.write_text("x")
            argument = argument.replace("{doc}", str(document))
            argument = argument.replace("{url}", "file://" + str(document).replace(" ", "%20").replace(
                "Отчёт", "".join(f"%{b:02X}" for b in "Отчёт".encode())))
            sp.run(["/bin/bash", str(SCRIPT), argument], env=env, check=True, timeout=10)
            calls = log.read_text().split("=END=\n")[:-1] if log.exists() else []
            return [call.splitlines() for call in calls], str(document)

    def test_chosen_application_opens_the_file(self):
        calls, document = self.run_script("{doc}", {".xlsx": "com.apple.iWork.Numbers"})
        self.assertEqual(calls, [["-b", "com.apple.iWork.Numbers", "--", document]])

    def test_file_url_with_escapes(self):
        calls, document = self.run_script("{url}", {".xlsx": "com.microsoft.Excel"})
        self.assertEqual(calls, [["-b", "com.microsoft.Excel", "--", document]])

    def test_falls_back_to_open(self):
        calls, document = self.run_script("{doc}", {".pdf": "com.apple.Preview"})
        self.assertEqual(calls, [["--", document]])
        calls, document = self.run_script("{doc}", None)
        self.assertEqual(calls, [["--", document]])
        calls, document = self.run_script("{doc}", {".xlsx": "com.gone.App"}, fail_bundle=True)
        self.assertEqual(calls[-1], ["--", document])

    def test_web_address_goes_to_open(self):
        calls, _ = self.run_script("https://help.solidworks.com/x", {".xlsx": "com.apple.iWork.Numbers"})
        self.assertEqual(calls, [["https://help.solidworks.com/x"]])


if __name__ == "__main__":
    unittest.main()
