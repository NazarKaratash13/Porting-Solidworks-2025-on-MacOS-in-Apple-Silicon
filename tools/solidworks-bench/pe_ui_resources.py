#!/usr/bin/env python3
"""Catalog PE resource identifiers and sizes. Resource contents are never emitted."""

import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pe_inventory import PE64, PEError


def catalog(image):
    rva, size = image.directories[2]
    if size == 0:
        return []
    first = image.rva_to_offset(rva, size)
    result = []
    visited = set()

    def read(fmt, offset):
        if offset < 0 or offset + struct.calcsize(fmt) > size:
            raise PEError("resource directory offset exceeds its section")
        return image.unpack(fmt, first + offset)

    def label(raw):
        if not raw & 0x80000000:
            return raw
        offset = raw & 0x7FFFFFFF
        length, = read("<H", offset)
        if length > 2048 or offset + 2 + length * 2 > size:
            raise PEError("resource name exceeds directory bounds")
        start = first + offset + 2
        return image.data[start:start + length * 2].decode("utf-16-le", errors="replace")

    def traverse(offset, path):
        if offset in visited or len(path) > 3 or len(visited) >= 32768:
            raise PEError("cyclic or excessive resource directory")
        visited.add(offset)
        named, numbered = read("<HH", offset + 12)
        for index in range(named + numbered):
            name, data = read("<II", offset + 16 + 8 * index)
            key = path + [label(name)]
            if data & 0x80000000:
                traverse(data & 0x7FFFFFFF, key)
            else:
                address, length, codepage, _ = read("<IIII", data)
                if len(key) != 3 or len(result) >= 65536:
                    raise PEError("invalid resource hierarchy or too many payloads")
                if length:
                    image.rva_to_offset(address, length)
                result.append({"type": key[0], "name": key[1], "language": key[2],
                               "size": length, "codepage": codepage})

    traverse(0, [])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        items = catalog(PE64(args.image))
    except (PEError, OSError) as error:
        parser.exit(1, f"{error}\n")
    totals = dict(Counter(str(item["type"]) for item in items))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({"types": totals, "resources": items}, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps(totals, ensure_ascii=False))


if __name__ == "__main__":
    main()
