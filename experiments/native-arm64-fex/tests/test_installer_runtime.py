"""Opt-in Wine integration: no licensed CAD, disposable prefixes and test EXEs only.

Set INSTALL_QA_HELPER (a build of sw-setup), INSTALL_QA_RUNTIME, INSTALL_QA_RELEASE,
INSTALL_QA_CACHE and INSTALL_QA_TMPDIR explicitly. The temporary root and HOME are created under INSTALL_QA_TMPDIR. CACHE
must be a dedicated lab cache because Wine's runtime builder may clean its contents.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REQUIRED = ("INSTALL_QA_HELPER", "INSTALL_QA_RUNTIME", "INSTALL_QA_RELEASE", "INSTALL_QA_CACHE", "INSTALL_QA_TMPDIR")


@unittest.skipUnless(all(os.environ.get(key) for key in REQUIRED), "isolated Wine runtime not configured")
class InstallerRuntimeTests(unittest.TestCase):
    def test_independent_prefixes_execute_real_32_and_64_bit_installers(self):
        helper = Path(os.environ["INSTALL_QA_HELPER"]).resolve(strict=True)
        parent = Path(os.environ["INSTALL_QA_TMPDIR"]).resolve(strict=True)
        release = Path(os.environ["INSTALL_QA_RELEASE"]).resolve(strict=True)
        runtime = Path(os.environ["INSTALL_QA_RUNTIME"]).resolve(strict=True)
        cache = Path(os.environ["INSTALL_QA_CACHE"]).resolve(strict=True)
        compilers = [shutil.which(name) for name in ("x86_64-w64-mingw32-gcc", "i686-w64-mingw32-gcc")]
        if not all(compilers):
            self.skipTest("both MinGW compilers are required")
        source = Path(__file__).with_name("installer_probe.c")
        with tempfile.TemporaryDirectory(prefix="installer-qa-", dir=parent) as tmp:
            root = Path(tmp).resolve()
            home, temp = root / "home", root / "tmp"
            home.mkdir()
            temp.mkdir()
            results = []
            env = os.environ | {"HOME": str(home), "TMPDIR": str(temp)}
            config = root / "config.json"
            config.write_text(json.dumps({"runtime_app": str(runtime)}))
            for index, compiler in enumerate(compilers):
                media = root / ("носитель %d" % index)
                media.mkdir()
                payload = ("independent prefix %d" % index).encode("ascii")
                (media / "payload.dat").write_bytes(payload)
                for target, flags in (("setup.exe", []), ("child.exe", ["-DCHILD"])):
                    subprocess.run([compiler, *flags, str(source), "-o", str(media / target)], check=True)
                prefix = root / ("prefix%d" % index)
                output = subprocess.run([helper, "programs", "install", "--config", config, "--release", release,
                                         "--cache", cache, "--prefix", prefix, "--installer", media / "setup.exe"],
                                        env=env, stdout=subprocess.PIPE, text=True).stdout
                messages = [json.loads(line) for line in output.splitlines()]
                self.assertTrue(messages[-1]["finished"])
                self.assertEqual(messages[-1]["status"], 0)
                self.assertEqual((prefix / "drive_c/install-probe-marker.txt").read_bytes(), payload)
                results.append((prefix, payload))
            for prefix, payload in results:
                self.assertEqual((prefix / "drive_c/install-probe-marker.txt").read_bytes(), payload)
