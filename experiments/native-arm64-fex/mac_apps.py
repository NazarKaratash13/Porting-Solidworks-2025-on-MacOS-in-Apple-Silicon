"""Linked Mac applications: which macOS application opens what SOLIDWORKS hands to the shell.

SOLIDWORKS opens exported tables, PDFs and reports with ShellExecute. The launcher already associates those
extensions with winebrowser for the session (launch.py, mac_document_associations), and winebrowser runs
macOS `open`, so LaunchServices picks the application. With "linked_apps" in config.json the user picks it:

    "linked_apps": {"spreadsheet": "com.apple.iWork.Numbers", "pdf": "com.apple.Preview"}

For the session, winebrowser then runs cad-open.sh instead of `open`; the script looks the extension up in a
table this module writes and runs `open -b <bundle id>`, or plain `open` for anything else. Without
"linked_apps" nothing changes. Older launchers ignore the key.
"""

from contextlib import contextmanager
import os
from pathlib import Path
import re

from launcher_runtime import temporary_registry_value

KINDS = {
    "spreadsheet": (".xlsx", ".xls", ".xlsm", ".csv"),
    "pdf": (".pdf",),
    "document": (".docx", ".doc", ".rtf", ".txt"),
    "presentation": (".pptx",),
    "image": (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"),
    "web": (".htm", ".html"),
    "cad": (".step", ".stp", ".iges", ".igs", ".stl", ".3mf", ".obj"),
}
BUNDLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,254}")
WINE_BROWSER = r"HKEY_CURRENT_USER\Software\Wine\WineBrowser"
TABLE_ENV = "CADNATIVEUI_LINKED_APPS"


def linked(cfg):
    """{".xlsx": "com.apple.iWork.Numbers", ...} from config.json; what cannot be right is left out."""
    chosen = cfg.get("linked_apps") if isinstance(cfg, dict) else None
    if not isinstance(chosen, dict):
        return {}
    table = {}
    for kind, bundle in chosen.items():
        if kind in KINDS and isinstance(bundle, str) and BUNDLE.fullmatch(bundle):
            for extension in KINDS[kind]:
                table[extension] = bundle
    return table


def write_table(path, table):
    """One "extension<TAB>bundle id" line each, written whole."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.partial")
    partial.write_text("".join(f"{extension.lstrip('.')}\t{bundle}\n" for extension, bundle in sorted(table.items())))
    os.replace(partial, path)
    return path


def open_command(path, table):
    """What cad-open.sh runs for `path`, as a list; for the launcher's own Open buttons too."""
    bundle = table.get(Path(path).suffix.lower())
    return ["/usr/bin/open", "-b", bundle, "--", str(path)] if bundle else ["/usr/bin/open", "--", str(path)]


def reveal_command(path):
    """Show in Finder: the file selected in its folder."""
    return ["/usr/bin/open", "-R", "--", str(path)]


@contextmanager
def linked_applications(reg, cfg, helper, table_path, env):
    """For the session, winebrowser runs `helper` (cad-open.sh) with the table in `env`; nothing without a choice."""
    table = linked(cfg)
    helper = Path(helper)
    if not table or "," in str(helper) or not os.access(helper, os.X_OK):
        yield None
        return
    write_table(table_path, table)
    env[TABLE_ENV] = str(table_path)
    # "Browsers" is a comma-separated list of programs winebrowser tries in turn; macOS open stays the fallback.
    with temporary_registry_value(reg, WINE_BROWSER, "Browsers", "REG_SZ", f"{helper},/usr/bin/open"):
        yield table
