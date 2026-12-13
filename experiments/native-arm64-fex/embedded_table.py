"""The Excel design table that Windows SOLIDWORKS keeps inside a part or assembly."""
import struct
import zlib

RECORD = b"\x14\x00\x06\x00\x08\x00"
COMPOUND_FILE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
LIMIT = 64 * 1024 * 1024
END = 0xFFFFFFFA  # this and higher sector numbers are markers


def document_stream(data, wanted):
    """One stream of a SOLIDWORKS document, such as Contents/OleItems; None when it has none."""
    at = data.find(RECORD)
    while at >= 0:
        header = at + 10
        if header + 16 > len(data):
            return None
        _, packed, size, length = struct.unpack_from("<IIII", data, header)
        start = header + 16 + length
        if 0 < length < 300 and start + packed <= len(data):
            name = bytes((byte << 4 | byte >> 4) & 255 for byte in data[header + 16:start])
            if name == wanted.encode() and size <= LIMIT:
                try:
                    content = zlib.decompressobj(-15).decompress(data[start:start + packed], size + 1)
                except zlib.error:
                    content = b""
                if len(content) == size:
                    return content
        at = data.find(RECORD, at + 1)
    return None


def compound_streams(data):
    """{name: content} of an OLE compound file."""
    sector_size = 1 << struct.unpack_from("<H", data, 30)[0]
    fat_count, directory = struct.unpack_from("<II", data, 44)
    mini_start, mini_count = struct.unpack_from("<II", data, 60)
    if sector_size not in (512, 4096) or fat_count > 109:
        raise ValueError("unusual compound file")

    def sector(number):
        return data[(number + 1) * sector_size:(number + 2) * sector_size]

    def numbers(content):
        return struct.unpack(f"<{len(content) // 4}I", content)

    table = [entry for number in struct.unpack_from(f"<{fat_count}I", data, 76) for entry in numbers(sector(number))]

    def chain(number, links, read, limit=LIMIT):
        content, seen = bytearray(), set()
        while number < END:
            if number in seen or number >= len(links) or len(content) > limit:
                raise ValueError("damaged compound file")
            seen.add(number)
            content += read(number)
            number = links[number]
        return bytes(content)

    entries = chain(directory, table, sector)
    mini = numbers(chain(mini_start, table, sector)) if mini_count else ()
    root = chain(struct.unpack_from("<I", entries, 116)[0], table, sector) if mini_count else b""
    found = {}
    for at in range(0, len(entries) - 127, 128):
        length, kind = struct.unpack_from("<HB", entries, at + 64)
        if kind != 2 or not 2 <= length <= 64:
            continue
        start, size = struct.unpack_from("<II", entries, at + 116)
        name = entries[at:at + length - 2].decode("utf-16le", "replace")
        found[name] = (chain(start, table, sector) if size >= 4096 else
                       chain(start, mini, lambda number: root[number * 64:number * 64 + 64]))[:size]
    return found


def embedded_workbook(document):
    """The .xlsx inside the SOLIDWORKS document at this path, or None.

    A table made by an Excel older than 2007 is not a .xlsx and gives None too."""
    try:
        items = document_stream(document.read_bytes(), "Contents/OleItems") or b""
        at = items.find(COMPOUND_FILE)
        while at >= 0:
            package = compound_streams(items[at:]).get("Package")
            if package and package.startswith(b"PK"):
                return package
            at = items.find(COMPOUND_FILE, at + 8)
    except (OSError, ValueError, struct.error, IndexError):
        pass
    return None
