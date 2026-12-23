"""Native images (ngen) of the .NET parts of an installed SOLIDWORKS.

A .NET assembly without a native image is compiled each time the program loads it, and FEX then translates
the fresh machine code as well. Microsoft's own ngen.exe of the prefix's .NET Framework compiles it once and
keeps the result in the prefix's image cache. No file of SOLIDWORKS is changed, and .NET itself ignores an
image that no longer fits its assembly (after an update of SOLIDWORKS)."""
from pathlib import Path
import struct

FRAMEWORK = "drive_c/windows/Microsoft.NET/Framework64/v4.0.30319"
IMAGES = "drive_c/windows/assembly/NativeImages_v4.0.30319_64"
CLR_HEADER = 14  # IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR
AMD64, I386 = 0x8664, 0x14C
IL_ONLY, NEEDS_32_BIT = 1, 2


def compiler(prefix):
    path = Path(prefix) / FRAMEWORK / "ngen.exe"
    return path if path.is_file() else None


def compilable(path):
    """Whether a file is a .NET assembly that a 64-bit program can load."""
    with path.open("rb") as file:
        start = file.read(4096)
        if start[:2] != b"MZ" or len(start) < 64:
            return False
        file.seek(struct.unpack_from("<I", start, 60)[0])
        header = file.read(4096)
        if len(header) < 24 or header[:4] != b"PE\0\0":
            return False
        machine, sections = struct.unpack_from("<HH", header, 4)
        size = struct.unpack_from("<H", header, 20)[0]
        directories = {0x10B: 96, 0x20B: 112}.get(struct.unpack_from("<H", header, 24)[0] if size else 0)
        at = 24 + (directories or 0) + 8 * CLR_HEADER
        if not directories or at + 8 > 24 + size or at + 8 > len(header):
            return False
        address, length = struct.unpack_from("<II", header, at)
        if not address or not length:
            return False
        for index in range(sections):
            row = 24 + size + 40 * index
            if row + 40 > len(header):
                return False
            virtual, base, stored, offset = struct.unpack_from("<IIII", header, row + 8)
            if base <= address < base + max(virtual, stored):
                file.seek(address - base + offset + 16)
                flags = file.read(4)
                if len(flags) < 4:
                    return False
                flags = struct.unpack("<I", flags)[0]
                return machine == AMD64 or (machine == I386 and bool(flags & IL_ONLY) and not flags & NEEDS_32_BIT)
    return False


def compiled(prefix):
    """The lower-case names of the assemblies with a native image."""
    return {path.name[:-len(".ni.dll")].casefold()
            for path in (Path(prefix) / IMAGES).glob("*/*/*.ni.dll")}


def missing(prefix, program):
    """The assemblies beside the program that have no native image, by name."""
    done, found = compiled(prefix), []
    for path in sorted(Path(program).parent.iterdir()):
        if path.suffix.lower() != ".dll" or path.name.lower().endswith(".resources.dll") or path.stem.casefold() in done:
            continue
        try:
            if path.is_file() and compilable(path):
                found.append(path)
        except (OSError, struct.error):
            continue
    return found
