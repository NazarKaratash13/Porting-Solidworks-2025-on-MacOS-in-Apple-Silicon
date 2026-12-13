"""Resources of the Windows modules in the user's SOLIDWORKS folder (PE32+)."""
import mmap
import struct
from contextlib import contextmanager

STRING_TABLE = 6


class Image:
    """The sections and resources of a PE32+ file."""

    def __init__(self, data):
        self.data = data
        header = struct.unpack_from("<I", data, 0x3C)[0]
        if data[header:header + 4] != b"PE\0\0" or struct.unpack_from("<H", data, header + 24)[0] != 0x20B:
            raise ValueError("not a 64-bit Windows module")
        count, size = struct.unpack_from("<H", data, header + 6)[0], struct.unpack_from("<H", data, header + 20)[0]
        self.resources = struct.unpack_from("<I", data, header + 24 + 112 + 16)[0]
        self.sections = []
        for index in range(count):
            name, length, address, stored, offset = struct.unpack_from("<8sIIII", data, header + 24 + size + 40 * index)
            self.sections.append((name.rstrip(b"\0"), address, max(length, stored), stored, offset))

    def offset(self, address):
        for _, start, length, _, offset in self.sections:
            if start <= address < start + length:
                return address - start + offset
        return None

    def resource(self, kind):
        """(name or number, offset, size) of the resources of a type, given by its name or number."""
        base, data = self.offset(self.resources), self.data

        def entries(table):
            names, numbers = struct.unpack_from("<HH", data, table + 12)
            for index in range(names + numbers):
                name, target = struct.unpack_from("<II", data, table + 16 + 8 * index)
                if name & 0x80000000:
                    at = base + (name & 0x7FFFFFFF)
                    length = struct.unpack_from("<H", data, at)[0]
                    name = data[at + 2:at + 2 + 2 * length].decode("utf-16le")
                yield name, base + (target & 0x7FFFFFFF)

        for name, names in entries(base):
            if name != kind:
                continue
            for resource, languages in entries(names):
                row = struct.unpack_from("<I", data, languages + 16 + 4)[0] & 0x7FFFFFFF
                address, size = struct.unpack_from("<II", data, base + row)
                yield resource, self.offset(address), size

    def strings(self):
        """{identifier: text} of the string table."""
        found = {}
        for block, offset, size in self.resource(STRING_TABLE):
            data, at = self.data[offset:offset + size], 0
            for index in range(16):
                length = struct.unpack_from("<H", data, at)[0]
                if length:
                    found[(block - 1) * 16 + index] = data[at + 2:at + 2 + 2 * length].decode("utf-16le", "replace")
                at += 2 + 2 * length
        return found


@contextmanager
def open_image(path):
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        yield Image(data)
