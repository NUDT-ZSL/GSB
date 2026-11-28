"""标准库 unittest 验收：真值聚类、跨域护栏、续算一致性与快照版本校验。"""

import json
import os
import shutil
import tempfile
import unittest

from sre_relay import config
from sre_relay.generator import generate, write_outputs
from sre_relay.pipeline import run_full, run_resume
from sre_relay.snapshot import load_snapshot, verify_snapshot
from sre_relay.verify import all_checks


class PipelineAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sre_relay_")
        self.data_dir = os.path.join(self.tmp, "data")
        self.records, self.ground_truth, self.policy = write_outputs(self.data_dir)
        self.full_dir = os.path.join(self.tmp, "run", "full")
        self.resume_dir = os.path.join(self.tmp, "run", "resume")
        self.full = run_full(self.full_dir, self.records, self.policy)
        snapshot = load_snapshot(self.full_dir)
        snapshot["merge_log"] = snapshot["merge_log"][:3]
        snapshot["stage"] = "interrupted"
        os.makedirs(self.resume_dir, exist_ok=True)
        from sre_relay.snapshot import write_snapshot
        write_snapshot(self.resume_dir, snapshot)
        self.resume = run_resume(self.resume_dir, self.records, self.policy)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_acceptance_checks_pass(self):
        checks = all_checks(self.full, self.resume, self.ground_truth)
        failures = [item for item in checks if not item["passed"]]
        self.assertEqual(failures, [])

    def test_deterministic_generation(self):
        records_a, gt_a, _ = generate()
        records_b, gt_b, _ = generate()
        self.assertEqual(
            json.dumps(records_a, sort_keys=True),
            json.dumps(records_b, sort_keys=True))
        self.assertEqual(gt_a, gt_b)

    def test_cross_domain_pair_never_suppressed(self):
        suppressed = {
            item["suppressed_event_id"] for item in self.full["suppression_records"]
        }
        self.assertFalse(
            suppressed & set(self.ground_truth["adversarial_pair"]))
        rejected = {tuple(item["pair"]) for item in self.full["guard_rejections"]}
        self.assertTrue(
            any(set(pair) == set(self.ground_truth["adversarial_pair"])
                for pair in rejected))

    def test_snapshot_rejects_version_change(self):
        snapshot = load_snapshot(self.full_dir)
        original = config.GENERATOR_VERSION
        try:
            config.GENERATOR_VERSION = "tampered-version"
            with self.assertRaises(ValueError):
                verify_snapshot(snapshot, self.records)
        finally:
            config.GENERATOR_VERSION = original

    def test_snapshot_rejects_input_change(self):
        tampered = [dict(self.records[0], logical_clock=999999)] + self.records[1:]
        snapshot = load_snapshot(self.full_dir)
        with self.assertRaises(ValueError):
            verify_snapshot(snapshot, tampered)

    def test_partition_disjoint_and_complete(self):
        partition = self.full["partition"]
        all_ids = {event["event_id"] for event in self.full["normalized_events"]}
        suppressed = set(partition["suppressed_ids"])
        reduced = set(partition["reduced_representative_ids"])
        independent = set(partition["independent_ids"])
        self.assertFalse((suppressed | reduced) & independent)
        self.assertEqual(suppressed | reduced | independent, all_ids)


if __name__ == "__main__":
    unittest.main()
