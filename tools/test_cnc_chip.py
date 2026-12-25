"""Processor detection for the CAD native compiler (experiments/cad-native-compiler/tools/cnc-chip.py)."""
import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / 'experiments/cad-native-compiler/tools/cnc-chip.py'
spec = importlib.util.spec_from_file_location('cnc_chip', PATH)
cnc_chip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cnc_chip)

BASE = 'hw.optional.arm.FEAT_LSE: 1\nhw.optional.arm.FEAT_AFP: 0\nhw.physicalcpu: 10\n'


class ChipTest(unittest.TestCase):
    def test_reads_features_and_fast_cores(self):
        p = cnc_chip.profile(BASE + 'hw.perflevel0.physicalcpu: 4\nmachdep.cpu.brand_string: Apple M1\n')
        self.assertEqual(p['arm_features'], {'FEAT_AFP': False, 'FEAT_LSE': True})
        self.assertEqual((p['chip'], p['jobs']), ('Apple M1', 4))

    def test_unknown_future_chip_keeps_every_reported_feature(self):
        p = cnc_chip.profile(BASE + 'hw.optional.arm.FEAT_NOT_INVENTED: 1\nmachdep.cpu.brand_string: Apple M10\n')
        self.assertTrue(p['arm_features']['FEAT_NOT_INVENTED'])
        self.assertEqual(p['jobs'], 10)

    def test_chip_name_changes_nothing_but_the_label(self):
        a = cnc_chip.profile(BASE + 'machdep.cpu.brand_string: Apple M1\n')
        b = cnc_chip.profile(BASE + 'machdep.cpu.brand_string: Apple M10\n')
        self.assertEqual(a['arm_features'], b['arm_features'])

    def test_refuses_a_machine_without_arm_features(self):
        for text in ('', 'hw.physicalcpu: 8\n', 'hw.optional.arm.FEAT_LSE: 0\n'):
            with self.assertRaises(SystemExit):
                cnc_chip.profile(text)


if __name__ == '__main__':
    unittest.main()
