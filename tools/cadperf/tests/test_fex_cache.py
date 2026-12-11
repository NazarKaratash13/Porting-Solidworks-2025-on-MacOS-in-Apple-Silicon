import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cadperf.fex_cache import MAX_TEST_DATABASE_BYTES, cache_key, prepare_cache
from cadperf.fex_stats import HEADER, THREAD, decode_stats, delta, read_stats


PROVENANCE = dict.fromkeys(("fex_pe_sha256", "fex_unix_sha256", "wine_sha256",
                            "cad_sha256", "graphics_sha256"), "a" * 64) | {"os_build": "26B131"}


class FexCacheTests(unittest.TestCase):
    def test_namespace_changes_with_each_runtime_input(self):
        baseline = cache_key(PROVENANCE)
        for key in PROVENANCE:
            changed = "26B132" if key == "os_build" else "b" * 64
            self.assertNotEqual(baseline, cache_key(PROVENANCE | {key: changed}))

    def test_cache_is_local_and_keeps_relocation_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp)
            settings = prepare_cache(drive, PROVENANCE)
            self.assertEqual(settings["FEX_DISKCACHEANONCACHING"], "0")
            self.assertEqual(settings["FEX_DISKCACHERELOCATIONFILTER"], "1")
            self.assertEqual(settings["FEX_ENABLECODECACHINGWIP"], "0")
            slot = drive / "CADPerfFEXCache" / cache_key(PROVENANCE)
            self.assertTrue(slot.is_dir())
            (slot / "escape").symlink_to(drive)
            with self.assertRaises(ValueError):
                prepare_cache(drive, PROVENANCE)

    def test_expanded_database_has_own_namespace_and_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            drive = Path(tmp)
            standard = prepare_cache(drive, PROVENANCE)
            expanded = prepare_cache(drive, PROVENANCE, database_bytes=MAX_TEST_DATABASE_BYTES)
            self.assertNotEqual(standard["FEX_DISKCACHEPATH"], expanded["FEX_DISKCACHEPATH"])
            self.assertEqual(expanded["FEX_DISKCACHEMAXFILESIZE"], str(MAX_TEST_DATABASE_BYTES))
            with self.assertRaises(ValueError):
                prepare_cache(drive, PROVENANCE, database_bytes=MAX_TEST_DATABASE_BYTES + 1)

    def test_live_counters_ignore_retired_slots_and_reject_cycles(self):
        def image(compile_ticks, hits, next_offset=0):
            return (HEADER.pack(2, 2, THREAD.size, b"2610-test", HEADER.size, HEADER.size + THREAD.size, 0)
                    + THREAD.pack(next_offset, 10, compile_ticks, *([0] * 8), hits, 0, 0, 0))

        before, after = map(decode_stats, (image(100, 4), image(190, 9)))
        self.assertEqual(delta(before, after)["compile_ticks"], 90)
        self.assertEqual(delta(before, after)["disk_hits"], 5)
        with self.assertRaises(ValueError):
            decode_stats(image(100, 4, HEADER.size))

    def test_stats_reads_the_logical_extent_of_a_preallocated_object(self):
        logical_size = HEADER.size + THREAD.size
        image = (HEADER.pack(2, 2, THREAD.size, b"2610-test", HEADER.size, logical_size, 0)
                 + THREAD.pack(0, 10, 123, *([0] * 12)))
        with tempfile.TemporaryFile() as backing:
            backing.write(image)
            backing.truncate(4 * 1024**2)
            backing.flush()
            with patch("cadperf.fex_stats.ctypes.CDLL") as darwin:
                darwin.return_value.shm_open.return_value = os.dup(backing.fileno())
                snapshot = read_stats(42)
        self.assertEqual(snapshot["threads"][10]["compile_ticks"], 123)
