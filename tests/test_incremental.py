from __future__ import annotations

import unittest

from rpd_kernel.incremental import IncrementalRunner

from .helpers import load_annotations, load_project


class IncrementalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = load_project()
        cls.annotations = load_annotations()
        cls.runner = IncrementalRunner(cls.project)

    def test_revision_closure_and_consistency_match_truth(self):
        expected = {
            item["revision_id"]: item for item in self.annotations["revisions"]
        }
        for revision in self.project.revisions:
            report = self.runner.run_revision(revision["id"])
            truth = expected[revision["id"]]
            self.assertEqual(report["affected_components"], truth["affected_components"])
            self.assertEqual(report["affected_teeth"], truth["affected_teeth"])
            self.assertEqual(report["consistent"], truth["consistent"])
            self.assertEqual(
                report["consistency_report"]["difference_count"],
                truth["difference_count"],
            )
            for step in report["steps"]:
                self.assertTrue(step["comparison"]["metrics_consistent"])
                self.assertEqual(step["comparison"]["differences"], [])
                self.assertEqual(
                    step["incremental"]["state_hash"],
                    step["full"]["state_hash"],
                )
                for component in step["comparison"]["components"]:
                    for field_name, values in component["fields"].items():
                        self.assertEqual(
                            values["incremental"],
                            values["full"],
                            msg=f"{revision['id']} step {step['step']} "
                            f"{component['component_id']} {field_name}",
                        )

    def test_only_closure_components_are_recomputed(self):
        report = self.runner.run_revision("REV-02-CLASP-ARM")
        unaffected = (
            set(self.project.component_ids()) - set(report["affected_components"])
        )
        for component_id in unaffected:
            self.assertEqual(report["component_recompute_counts"][component_id], 0)
        for component_id in report["affected_components"]:
            self.assertGreater(report["component_recompute_counts"][component_id], 0)
        for step in report["steps"]:
            self.assertEqual(
                step["incremental"]["recomputed_component_ids"],
                report["affected_components"],
            )

    def test_local_revision_changes_affected_metric(self):
        baseline_step3 = self.runner.baseline_snapshots[2]
        report = self.runner.run_revision("REV-02-CLASP-ARM")
        revised_step3 = report["steps"][0]["full"]
        baseline_c16 = {
            item["component_id"]: item for item in baseline_step3["components"]
        }["C16"]
        revised_c16 = {
            item["component_id"]: item for item in revised_step3["components"]
        }["C16"]
        self.assertNotEqual(
            baseline_c16["retention_force_mn"],
            revised_c16["retention_force_mn"],
        )
        unaffected_c24 = {
            item["component_id"]: item for item in revised_step3["components"]
        }["C24"]
        baseline_c24 = {
            item["component_id"]: item for item in baseline_step3["components"]
        }["C24"]
        self.assertEqual(
            unaffected_c24["retention_force_mn"],
            baseline_c24["retention_force_mn"],
        )


if __name__ == "__main__":
    unittest.main()
