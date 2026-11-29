from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from rpd_kernel.diagnostics import build_diagnostic_bundle, write_diagnostic_html
from rpd_kernel.kernel import DesignKernel
from rpd_kernel.session import DesignSession

from .helpers import load_project


class SessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()

    def test_undo_restores_previous_snapshot_and_replays_exactly(self):
        session = DesignSession(self.project)
        snapshots = session.run_sequence()
        expected_state = copy.deepcopy(snapshots[-2]["state"])
        expected_hash = snapshots[-2]["state_hash"]
        result = session.undo()
        self.assertEqual(result["status"], "UNDONE")
        self.assertTrue(result["consistent"])
        self.assertEqual(result["restored_step"], len(self.project.operations) - 1)
        self.assertEqual(session.kernel.state_hash(), expected_hash)
        self.assertEqual(session.kernel.state, expected_state)
        replay = DesignKernel(self.project)
        replay_snapshots = replay.replay(self.project.operations[:-1])
        self.assertEqual(session.kernel.snapshots, replay_snapshots)
        self.assertTrue(result["incremental_recheck"]["consistent"])

    def test_undo_refuses_to_overwrite_drifted_state(self):
        session = DesignSession(self.project)
        session.run_sequence()
        session.kernel.state["components"]["C16"]["arm_length_um"] = 1234
        before = copy.deepcopy(session.kernel.state)
        before_history = len(session.kernel.history)
        result = session.undo()
        self.assertEqual(result["status"], "INCONSISTENT_BEFORE_UNDO")
        self.assertFalse(result["mutated"])
        self.assertTrue(result["inconsistent_fields"])
        self.assertTrue(
            any(
                "arm_length_um" in difference["path"]
                for difference in result["inconsistent_fields"]
            )
        )
        self.assertEqual(session.kernel.state, before)
        self.assertEqual(len(session.kernel.history), before_history)

    def test_undo_with_no_history_is_safe(self):
        session = DesignSession(self.project)
        result = session.undo()
        self.assertEqual(result["status"], "NOTHING_TO_UNDO")
        self.assertTrue(result["consistent"])
        self.assertFalse(result["mutated"])


class DiagnosticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()
        cls.bundle = build_diagnostic_bundle(cls.project)

    def test_bundle_and_html_use_same_kernel_results(self):
        step3 = self.bundle["steps"][2]
        force = {
            item["component_id"]: item for item in step3["components"]
        }["C16"]["retention_force_mn"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "diagnostic.html"
            write_diagnostic_html(self.project, path)
            content = path.read_text(encoding="utf-8")
        initial_c16 = {
            item["component_id"]: item
            for item in self.bundle["steps"][0]["components"]
        }["C16"]["retention_force_mn"]
        self.assertIn(f"{initial_c16} mN", content)
        self.assertIn(f"{force} mN", content)
        self.assertIn("增量 / 全量差异位置", content)
        self.assertIn("REV-01-LIGHTER-PREP", content)
        self.assertIn(self.bundle["project_id"], content)
        self.assertIn(self.bundle["bundle_sha256"], content)

    def test_diagnostic_summary_matches_steps(self):
        summary = self.bundle["summary"]
        self.assertEqual(summary["step_count"], len(self.project.operations))
        self.assertEqual(
            summary["design_pass_count"] + summary["design_fail_count"],
            summary["step_count"],
        )
        self.assertEqual(
            summary["revision_consistent_count"],
            summary["revision_count"],
        )
        self.assertEqual(
            summary["undo_consistent_count"],
            summary["undo_count"],
        )


if __name__ == "__main__":
    unittest.main()
