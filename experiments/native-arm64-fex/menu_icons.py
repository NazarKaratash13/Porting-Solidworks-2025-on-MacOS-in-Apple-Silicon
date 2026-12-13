"""Icons of the SOLIDWORKS menus for the macOS menu bar.

SOLIDWORKS draws its own menus; the Win32 menu that the macOS bar shows has no pictures. They are
read from the user's own installation and kept in a private cache: nothing of them is in this project.

- swStyleBlueu.dll holds every command picture as a PNG resource, PNG_<NAME>_<SIZE>.
- sldappu.dll registers them by command identifier in two ways, both plain x86-64 code:
    lea rdx, L"PNG_STANDARD_OPEN" ... mov r8d, 57601
    mov [row], 40781 ; mov [row+4], 55001 ; lea rdx, L"PNG_PACK_GO"
  The identifiers are those of the menu items, the same in every interface language.

A version that registers them otherwise simply has no icons.
"""
from pathlib import Path
import re
import shutil
import struct
import tempfile

from windows_image import open_image

PREFIX = "PNG_".encode("utf-16le")
SIZE = 32  # 16 points on a Retina display
CALL = re.compile(rb"\x48\x8d\x15(....)", re.S)
ROW = re.compile(rb"\xc7\x05....(....)\xc7\x05........\x48\x8d\x15(....)", re.S)
# Registered for the same command in the 3DEXPERIENCE edition.
OTHER_EDITION = "3DEXP"


def text(data, offset):
    """The UTF-16 resource name at `offset`, or None."""
    if offset is None or data[offset:offset + 8] != PREFIX:
        return None
    raw = data[offset:offset + 256]
    end = next((i for i in range(0, len(raw) - 1, 2) if raw[i:i + 2] == b"\0\0"), None)
    return None if end is None else raw[:end].decode("utf-16le", "replace")


def command_icons(image):
    """{menu command: resource name} from the registration code of sldappu.dll."""
    data, found = image.data, {}

    def add(command, name):
        if name and 0 < command < 65536 and (command not in found or OTHER_EDITION in found[command]):
            found[command] = name

    for section, address, _, stored, offset in image.sections:
        if not section.startswith(b".text"):
            continue
        code = data[offset:offset + stored]
        for match in CALL.finditer(code):
            end = match.end()
            name = text(data, image.offset(address + end + struct.unpack("<i", match[1])[0]))
            if name:
                call = code[end:end + 53]
                at = call.find(b"\x41\xb8")
                if 0 <= at <= len(call) - 6:
                    add(struct.unpack_from("<I", call, at + 2)[0], name)
        for match in ROW.finditer(code):
            end = match.end()
            name = text(data, image.offset(address + end + struct.unpack("<i", match[2])[0]))
            add(struct.unpack("<I", match[1])[0], name)
    return found


def extract(program, output):
    """Write <command>.png for every command picture of the SOLIDWORKS folder `program`."""
    with open_image(program / "sldappu.dll") as image:
        icons = command_icons(image)
    by_name = {}
    for command, name in icons.items():
        by_name.setdefault(f"{name}_{SIZE}", []).append(command)
    written = 0
    with open_image(program / "swStyleBlueu.dll") as image:
        for name, offset, size in image.resource("PNG"):
            picture = image.data[offset:offset + size] if name in by_name else b""
            if picture.startswith(b"\x89PNG\r\n\x1a\n"):
                for command in by_name[name]:
                    (output / f"{command}.png").write_bytes(picture)
                    written += 1
    return written


def menu_icons(program, cache):
    """The folder of icons for this installation, made once; None when it has none we can read."""
    try:
        stats = [(program / name).stat() for name in ("sldappu.dll", "swStyleBlueu.dll")]
        key = "-".join(f"{item.st_size:x}.{int(item.st_mtime):x}" for item in stats)
        folder = cache / key
        if folder.is_dir():
            return folder
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".icons-", dir=cache) as temporary:
            staged = Path(temporary) / "icons"
            staged.mkdir()
            if not extract(program, staged):
                return None
            for old in cache.iterdir():
                if old.is_dir() and not old.name.startswith("."):
                    shutil.rmtree(old, ignore_errors=True)
            staged.rename(folder)
        return folder
    except (OSError, ValueError, struct.error) as error:
        print(f"No menu icons: {type(error).__name__}: {error}", flush=True)
        return None
