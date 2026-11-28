from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kitchen_migration.workspace import Workspace


class AcceptanceTests(unittest.TestCase):
    def test_full_demo_and_repeatability(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(Path(directory))
            first = workspace.run_demo()
            first_hash = first["hashes"]["resumed_state_hash"]
            self.assertTrue(all(first["checks"].values()))
            self.assertEqual(first["counts"]["quarantine"], 2)

            second = workspace.run_demo()
            self.assertTrue(all(second["checks"].values()))
            self.assertEqual(first_hash, second["hashes"]["resumed_state_hash"])

    def test_partial_reverse_rollback_then_resume(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            workspace = Workspace(Path(directory))
            workspace.initialize(force=True)
            completed = workspace.run_migration()
            self.assertEqual(completed["status"], "COMPLETE")
            expected_hash = workspace.status()["state"]["state_hash"]

            records = workspace.rollback_to(3)
            self.assertEqual([row["batch_no"] for row in records], [5, 4])
            state_after_rollback = workspace.status()
            self.assertTrue(state_after_rollback["ok"])
            self.assertEqual(state_after_rollback["state"]["committed_batch"], 3)

            resumed = workspace.run_migration()
            self.assertEqual(resumed["status"], "COMPLETE")
            final = workspace.status()
            self.assertTrue(final["ok"])
            self.assertEqual(final["state"]["state_hash"], expected_hash)


if __name__ == "__main__":
    unittest.main()
