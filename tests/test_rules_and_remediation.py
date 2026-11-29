from __future__ import annotations

import itertools
import unittest

from rpd_kernel.evaluator import evaluate_step
from rpd_kernel.model import select_rule

from .helpers import load_annotations, load_project


class RuleAndRemediationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()
        from rpd_kernel.kernel import DesignKernel

        cls.kernel = DesignKernel(cls.project)
        cls.snapshots = cls.kernel.replay()
        cls.annotations = load_annotations()

    def test_rule_conflict_is_resolved_by_priority(self):
        rule, matching = select_rule(self.project, "C16")
        self.assertEqual(rule["id"], "R-CLASP-MOLAR-STRICT")
        self.assertEqual(rule["priority"], 30)
        self.assertIn("R-CLASP-GENERAL", matching)
        component = {
            item["component_id"]: item for item in self.snapshots[0]["components"]
        }["C16"]
        self.assertEqual(
            component["rule"]["selected_rule_id"],
            "R-CLASP-MOLAR-STRICT",
        )
        self.assertEqual(component["rule"]["conflict_resolved_by"], "priority")

    def test_all_required_failure_categories_are_present(self):
        labels = {
            snapshot["design_primary_label"] for snapshot in self.snapshots
        }
        self.assertIn("UNDERCUT_LOW", labels)
        self.assertIn("INTERFERENCE_EXCEEDED", labels)
        self.assertIn("RETENTION_HIGH", labels)
        self.assertIn("MULTIPLE_FAILURES", labels)

    def test_failure_deviation_is_attributed_to_the_correct_dimension(self):
        step1 = self.snapshots[0]
        self.assertEqual(step1["deviation"]["interference_excess_um"], 10)
        self.assertEqual(step1["deviation"]["undercut_shortfall_um"], 0)
        step3 = self.snapshots[2]
        self.assertEqual(step3["deviation"]["retention_above_max_mn"], 601)
        step5 = self.snapshots[4]
        self.assertEqual(step5["deviation"]["undercut_shortfall_um"], 3)
        self.assertEqual(step5["deviation"]["interference_excess_um"], 0)
        step6 = self.snapshots[5]
        self.assertEqual(step6["design_primary_label"], "MULTIPLE_FAILURES")
        self.assertEqual(step6["deviation"]["undercut_shortfall_um"], 3)
        self.assertEqual(step6["deviation"]["interference_excess_um"], 35)

    def test_failed_steps_have_verified_joint_remediation_plans(self):
        for snapshot in self.snapshots:
            if snapshot["design_status"] != "FAIL":
                continue
            feasible = snapshot["feasible_adjustments"]
            plan = feasible["joint_plan"]
            self.assertIsNotNone(plan, msg=f"step {snapshot['step']}")
            self.assertTrue(plan["verification_passed"])
            self.assertTrue(feasible["target_intervals"])

    def test_joint_remediation_intervals_recompute_to_pass(self):
        for snapshot in self.snapshots:
            if snapshot["design_status"] != "FAIL":
                continue
            plan = snapshot["feasible_adjustments"]["joint_plan"]
            groups = []
            for adjustment in plan["adjustments"]:
                low, high = adjustment["interval"]
                groups.append(sorted({low, (low + high) // 2, high}))
            for values in itertools.product(*groups):
                component_overrides = {}
                prep_overrides = {}
                for adjustment, value in zip(plan["adjustments"], values):
                    if adjustment["scope"] == "tooth":
                        prep_overrides[adjustment["tooth_id"]] = {
                            adjustment["field"]: value
                        }
                        continue
                    component_id = adjustment["component_id"]
                    field_name = adjustment["field"]
                    if field_name in {"offset_um[0]", "offset_um[1]"}:
                        index = int(field_name[-2])
                        offset = list(
                            snapshot["state"]["components"][component_id]["offset_um"]
                        )
                        offset[index] = value
                        component_overrides[component_id] = {"offset_um": offset}
                    else:
                        component_overrides[component_id] = {field_name: value}
                evaluation = evaluate_step(
                    self.project,
                    snapshot["state"],
                    component_overrides=component_overrides,
                    prep_overrides=prep_overrides,
                )
                self.assertEqual(
                    evaluation["status"],
                    "PASS",
                    msg=f"step {snapshot['step']} values {values}",
                )

    def test_multiple_failure_plan_contains_one_adjustment_per_failing_component(self):
        multiple = next(
            snapshot
            for snapshot in self.snapshots
            if snapshot["design_primary_label"] == "MULTIPLE_FAILURES"
        )
        failing_components = {
            item["component_id"]
            for item in multiple["components"]
            if item["status"] == "FAIL"
        }
        plan_components = {
            adjustment["component_id"]
            for adjustment in multiple["feasible_adjustments"]["joint_plan"][
                "adjustments"
            ]
        }
        self.assertEqual(failing_components, plan_components)


if __name__ == "__main__":
    unittest.main()
