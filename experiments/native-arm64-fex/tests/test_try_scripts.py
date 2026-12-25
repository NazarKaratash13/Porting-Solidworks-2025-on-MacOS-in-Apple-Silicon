"""try-line-stipple.sh leaves the installed app as it is."""
import re
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "try-line-stipple.sh"


class TryScriptTests(unittest.TestCase):
    def test_app_python_writes_no_cache(self):
        # Without -B it writes __pycache__ into the app, and the app's code signature no longer verifies.
        calls = re.findall(r'"\$(?:python|candidate)" (-.*)', SCRIPT.read_text())
        self.assertGreaterEqual(len(calls), 3)
        for arguments in calls:
            self.assertIn("-B", arguments.split())


if __name__ == "__main__":
    unittest.main()
