"""Standard-library unittest entry point for the audit kernel acceptance.

Run:
    python3 -m unittest discover -s tests -v
or:
    python3 tests/test_kernel.py
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from orient_audit.acceptance import run_selfcheck  # noqa: E402


class KernelAcceptanceTests(unittest.TestCase):
    def test_full_constructed_sample_acceptance(self):
        exit_code = run_selfcheck()
        self.assertEqual(exit_code, 0, "acceptance suite reported failures")


if __name__ == "__main__":
    unittest.main(verbosity=2)
