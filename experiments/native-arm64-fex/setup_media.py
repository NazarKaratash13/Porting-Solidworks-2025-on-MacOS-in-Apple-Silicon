"""Find a complete SOLIDWORKS Installation Manager kit without executing its files."""

from dataclasses import dataclass
from pathlib import Path
import re


class MediaError(ValueError):
    pass


@dataclass(frozen=True)
class Media:
    setup: Path
    year: int
    service_pack: str


def member(root, path):
    """Match Windows spelling on case-sensitive APFS and reject ambiguous paths."""
    found = root
    for part in path.split("/"):
        matches = [p for p in found.iterdir() if p.name.casefold() == part.casefold()] if found.is_dir() else []
        if len(matches) != 1 or matches[0].is_symlink():
            return None
        found = matches[0]
    return found


def inspect(selection, year):
    selection = Path(selection).resolve(strict=True)
    root = selection if selection.is_dir() else selection.parent
    setup = member(root, "setup.exe")
    if not selection.is_dir() and selection != setup:
        raise MediaError("Choose the top-level setup.exe or its media folder.")
    required = ("setup.exe", "swdata99.id", "sldim/sldim.exe", "swwi/data/solidworks.msi")
    missing = [path for path in required
               if (file := member(root, path)) is None or not file.is_file() or file.stat().st_size == 0]
    if missing:
        detail = ", ".join(missing)
        raise MediaError(f"Download and share all files in Installation Manager. Missing from this folder: {detail}")
    data = member(root, "swwi/data")
    if not any(path.is_file() and not path.is_symlink() and path.suffix.casefold() == ".cab" for path in data.iterdir()):
        raise MediaError("The SOLIDWORKS cabinet files are missing from swwi/data.")
    with member(root, "swdata99.id").open("rb") as stream:
        raw = stream.read(4096)
    marker = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "ascii", errors="replace")
    version = re.search(r"\bSOLIDWORKS\s+(20\d{2})\s+SP\s*(\d{1,2})(?:\.\d+)?\b", marker, re.IGNORECASE)
    if version is None:
        raise MediaError("Could not identify the release from swdata99.id. Choose the full vendor download.")
    actual, sp = int(version[1]), int(version[2])
    if actual != year:
        raise MediaError(f"This kit is SOLIDWORKS {actual} SP{sp}; you selected {year}.")
    if year == 2025 and sp != 5:
        raise MediaError(f"The validated 2025 kit is SP5. This download contains SP{sp}.")
    return Media(setup, actual, str(sp))


def vendor_failure(prefix):
    """Return a known failure observed in this installer's own log."""
    for user in (prefix / "drive_c/users").glob("*"):
        logs = user / "AppData/Roaming/SOLIDWORKS/Installation Logs"
        candidates = sorted(logs.glob("*/Other Logs/sldIMLog*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        for log in candidates[:1]:
            with log.open("rb") as stream:
                start = stream.read(2)
                stream.seek(max(0, log.stat().st_size - 256 * 1024) & ~1)
                data = stream.read(256 * 1024)
            content = data.decode("utf-16-le" if start == b"\xff\xfe" else "utf-8", errors="replace").casefold()
            failure = max(content.rfind("failed to create webviewcontroller"), content.rfind("corruptedwebview2 prompting"))
            navigation = content.rfind("success = yes")
            if failure > navigation:
                return "webView", "Installation Manager did not complete WebView2 initialization. " \
                    "Keep the prefix and include its SOLIDWORKS Installation Logs in a report."
    return None
