"""Check a release (.app folder or .zip) for files the project may not ship.

The release may carry only the project's own builds (Wine, FEX, CADMetalGL, the launcher) and free fonts
such as Liberation, Carlito and Caladea. SOLIDWORKS files, Toolbox data, templates, Microsoft and Monotype
fonts and Microsoft redistributables come from the user's own media or from Microsoft on the user's Mac,
never from the release. This reads files as data; nothing in them is run.

    python3 tools/release_audit.py "dist/SOLIDWORKS 2025.app"
    python3 tools/release_audit.py dist/SOLIDWORKS-2025-AppleSilicon.zip --json

Exit codes: 0 nothing found, 1 something found, 2 the input cannot be read.
"""

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import struct
import sys
import zipfile

# SOLIDWORKS documents, templates, libraries and Toolbox data.
VENDOR_EXTENSIONS = {
    ".sldprt", ".sldasm", ".slddrw", ".prtdot", ".asmdot", ".drwdot", ".slddrt", ".sldstd", ".sldlfp",
    ".sldmat", ".sldtbt", ".sldblk", ".sldclr", ".sldreg", ".sldedb", ".sldsffvt", ".sldbombt", ".sldholtbt",
    ".sldrevtbt", ".sldgtolfvt", ".sldweldfvt", ".sldsymfvt",
}
# Installer payloads: never part of our release, whoever made them.
PAYLOAD_EXTENSIONS = {".msi", ".msp", ".cab"}
VENDOR_NAMES = re.compile(
    r"^(sldworks\.exe|sldim\.exe|swdata99\.id|solidworks\.msi|swbrowser\.sldedb|toolbox\.sldedb"
    r"|vc_?redist.*\.exe|microsoftedgewebview2.*\.exe|ndp\d+.*\.exe|windowsdesktop-runtime.*\.exe"
    r"|dotnet-.*-win.*\.exe)$", re.I)
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc"}
PE_EXTENSIONS = {".exe", ".dll", ".sys", ".ocx"}
# Who made a font or a Windows file. Microsoft's core fonts are Monotype's; SOLIDWORKS is Dassault's.
OWNERS = re.compile(r"microsoft|monotype|dassault|solidworks|ds solidworks|bitstream inc.*microsoft", re.I)
WINE_PE = (b"Wine builtin DLL", b"Wine placeholder DLL")
MAXIMUM_READ = 64 * 1024 * 1024


def font_names(data):
    """Copyright, trademark, manufacturer and designer of a TrueType/OpenType font (the first of a collection)."""
    if data[:4] == b"ttcf":
        if len(data) < 16:
            return []
        data_offset = struct.unpack(">I", data[12:16])[0]
    else:
        data_offset = 0
    try:
        tables = struct.unpack(">H", data[data_offset + 4:data_offset + 6])[0]
        for index in range(min(tables, 256)):
            record = data_offset + 12 + 16 * index
            tag, _, offset, length = struct.unpack(">4sIII", data[record:record + 16])
            if tag != b"name":
                continue
            table = data[offset:offset + length]
            _, count, strings = struct.unpack(">HHH", table[:6])
            names = []
            for item in range(min(count, 2048)):
                platform, _, _, name_id, size, start = struct.unpack(">6H", table[6 + 12 * item:18 + 12 * item])
                if name_id not in (0, 7, 8, 9):
                    continue
                raw = table[strings + start:strings + start + size]
                names.append(raw.decode("utf-16-be" if platform in (0, 3) else "latin-1", errors="replace"))
            return names
    except struct.error:
        return []
    return []


def version_strings(data):
    """CompanyName and LegalCopyright from a Windows file's version resource, if it has one."""
    found = []
    for key in ("CompanyName", "LegalCopyright", "ProductName"):
        pattern = (key + "\0").encode("utf-16-le")
        start = data.find(pattern)
        if start < 0:
            continue
        start += len(pattern)
        start += (-start) % 4  # the value is aligned to 32 bits
        end = start
        while end + 1 < len(data) and data[end:end + 2] != b"\0\0" and end - start < 512:
            end += 2
        found.append(data[start:end].decode("utf-16-le", errors="replace"))
    return found


def judge(name, read):
    """A reason this file may not be shipped, or None. `read()` gives its bytes (up to MAXIMUM_READ)."""
    base = PurePosixPath(name).name
    suffix = PurePosixPath(base).suffix.lower()
    if suffix in VENDOR_EXTENSIONS:
        return "SOLIDWORKS document, template or library"
    if suffix in PAYLOAD_EXTENSIONS:
        return "installer payload"
    if VENDOR_NAMES.match(base):
        return "file of the SOLIDWORKS or Microsoft installers"
    if suffix in FONT_EXTENSIONS:
        names = font_names(read())
        owner = next((text for text in names if OWNERS.search(text)), None)
        return f"font by its owner's notice: {owner.strip()[:120]}" if owner else None
    if suffix in PE_EXTENSIONS:
        data = read()
        if any(marker in data[:0x200] for marker in WINE_PE):
            return None  # Wine's own builtin, whatever its version resource says
        owner = next((text for text in version_strings(data) if OWNERS.search(text)), None)
        return f"Windows file of {owner.strip()[:120]}" if owner else None
    return None


def entries(path):
    """(name, read) for every file of a folder or a ZIP; symbolic links are not followed."""
    path = Path(path)
    if path.is_dir():
        for item in sorted(path.rglob("*")):
            if item.is_file() and not item.is_symlink():
                yield str(item.relative_to(path)), (lambda item=item: item.open("rb").read(MAXIMUM_READ))
        return
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            if info.is_dir() or (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            yield info.filename, (lambda info=info: archive.open(info).read(MAXIMUM_READ))


def audit(path, allowed=()):
    """[{"path", "reason"}] for what may not be shipped; `allowed` are exact relative paths checked by hand."""
    found = []
    for name, read in entries(path):
        if name in allowed or "/__MACOSX/" in f"/{name}":
            continue
        reason = judge(name, read)
        if reason:
            found.append({"path": name, "reason": reason})
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("release", type=Path, help="the .app folder or the release .zip")
    parser.add_argument("--allow", action="append", default=[], metavar="PATH",
                        help="a relative path checked by hand and kept (repeat)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.release.exists():
            raise OSError(f"{args.release} does not exist")
        found = audit(args.release, set(args.allow))
    except (OSError, zipfile.BadZipFile) as error:
        print(f"release_audit: {error}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": not found, "found": found}, ensure_ascii=False, indent=1))
    else:
        for item in found:
            print(f"{item['path']}: {item['reason']}")
        print("Nothing found that the release may not carry." if not found else
              f"{len(found)} file(s) must not be in the release.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
