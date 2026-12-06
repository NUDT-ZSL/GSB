from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from rigcheck.math3d import matrix_to_rotvec, rotvec_to_matrix
from rigcheck.naming import canonical_joint_name
from rigcheck.verify import run_acceptance_suite


class FastUnitTests(unittest.TestCase):
    def test_symmetric_alias_resolution(self) -> None:
        self.assertEqual(canonical_joint_name("LeftElbow"), "elbow_L")
        self.assertEqual(canonical_joint_name("R_Shoulder"), "shoulder_R")
        self.assertEqual(canonical_joint_name("左肩"), "shoulder_L")
        self.assertEqual(canonical_joint_name("Wrist.R"), "wrist_R")
        with self.assertRaises(Exception):
            canonical_joint_name("NoSuchJoint")

    def test_rotvec_roundtrip(self) -> None:
        rng = np.random.default_rng(0)
        for _ in range(20):
            rv = rng.normal(0.0, 0.8, size=3)
            matrix = rotvec_to_matrix(rv)
            recovered = matrix_to_rotvec(matrix)
            error_rad = np.arccos(
                np.clip((np.trace(rotvec_to_matrix(recovered) @ matrix.T) - 1) / 2,
                        -1, 1))
            self.assertLess(error_rad, 1e-6)


class AcceptanceSystemTest(unittest.TestCase):
    def test_full_acceptance_suite(self) -> None:
        workdir = Path(tempfile.mkdtemp(prefix="rigcheck_unittest_"))
        result = run_acceptance_suite(workdir=workdir)
        if not result["ok"]:
            for check in result["checks"]:
                if not check["ok"]:
                    print("FAILED CHECK:", check["name"])
                    print(check.get("traceback", check["detail"]))
        self.assertTrue(result["ok"], "Acceptance suite had failing checks; see output.")
        self.assertEqual(result["passed_count"], result["check_count"])


if __name__ == "__main__":
    unittest.main()
