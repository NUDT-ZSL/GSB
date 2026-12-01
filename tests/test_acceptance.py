"""Headline acceptance: independent reference + synthetic fault + clamp."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.verify import run_acceptance, render_acceptance


class TestAcceptanceSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run_acceptance()

    def test_all_acceptance_checks_pass(self):
        failures = [c for c in self.report["checks"] if not c["ok"]]
        if failures:
            rendered = render_acceptance(self.report)
            self.fail("验收自检存在失败项:\n" + rendered)
        self.assertTrue(self.report["ok"])
        self.assertGreaterEqual(len(self.report["checks"]), 70)

    def test_report_renders(self):
        text = render_acceptance(self.report)
        self.assertIn("总体结果: 全部通过", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
