"""Static regression checks for the lifter on the locally built project fixture."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess as sp
import tempfile
import unittest

import cache_ec


class Profile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.compiler = cache_ec.ROOT / "build/cnc-lift"
        cls.dll = cache_ec.ROOT / "build/x64/kernels.dll"
        cls.digest = cache_ec.digest(cls.dll)
        dst = cls.folder / "full"
        sp.run([cls.compiler, cls.dll, "--target", "arm64ec", "--compact", "-o", dst],
               check=True, stdout=sp.DEVNULL)
        cls.rvas = {f["name"]: int(f["rva"], 16) for f in json.loads((dst/"manifest.json").read_bytes())["functions"]}

    def key(self, blocks, *, ok=True, digest=None):
        result = sp.run([self.compiler, self.dll, "--target", "arm64ec", "--module-sha256",
                         digest or self.digest, "--hot-blocks", blocks, "--print-key"], capture_output=True)
        self.assertEqual(result.returncode, 0 if ok else 2, result.stderr)
        return result.stdout.strip()

    def test_function_boundaries_and_order(self):
        a, b = self.rvas["k_bsearch_count"], self.rvas["k_isort"]
        self.assertEqual(self.key(f"{a:x},{b:x}"), self.key(f"{b:x},{a+1:x},{a:x}"))
        self.assertNotEqual(self.key(f"{a:x}"), self.key(f"{b:x}"))

    def test_invalid_profiles(self):
        a = format(self.rvas["k_isort"], "x")
        self.key(a, digest="0"*64, ok=False)
        for blocks in ("", "0", "fffffffff", "12zz", a + ",", ",".join([a]*257)):
            self.key(blocks, ok=False)

    def test_truncated_section_table(self):
        data = self.dll.read_bytes()
        header = struct.unpack_from("<I", data, 0x3c)[0]
        truncated = self.folder / "invalid.dll"
        truncated.write_bytes(data[:header + 24 + struct.unpack_from("<H", data, header+20)[0] + 1])
        result = sp.run([self.compiler, truncated, "--print-key"], capture_output=True)
        self.assertGreater(result.returncode, 0)
        self.assertIn(b"section table", result.stderr)

    def test_modified_cache_entry(self):
        path = self.folder / "entry"
        path.mkdir()
        (path/"cncrt.dll").write_bytes(b"fixture")
        (path/"manifest.json").write_text(json.dumps({"cache_key": "test"}))
        (path/"receipt.json").write_text(json.dumps({"build_id": "id", "dll": hashlib.sha256(b"fixture").hexdigest(),
                                                  "manifest": cache_ec.digest(path/"manifest.json")}))
        cache_ec.validate(path, "test", "id")
        (path/"cncrt.dll").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            cache_ec.validate(path, "test", "id")


if __name__ == "__main__":
    unittest.main()
