import json
import os
import tempfile
import unittest

from hydrorule.generator import SEED, generate_dataset, write_dataset
from hydrorule.parser import load_dataset
from hydrorule.pipeline import run_analysis
from hydrorule.report import (
    content_hash,
    list_versions,
    persist_versioned_report,
)
from hydrorule.verification import verify_against_truth


class GeneratorReportTest(unittest.TestCase):
    def test_deterministic_generation(self):
        first = generate_dataset()
        second = generate_dataset()
        self.assertEqual(content_hash(first), content_hash(second))
        self.assertEqual(first["seed"], SEED)

    def test_embedded_truth_verification(self):
        dataset = generate_dataset()
        report = run_analysis(dataset)
        verification = verify_against_truth(report, dataset)
        self.assertTrue(verification["passed"], verification["failures"])
        self.assertGreaterEqual(verification["checks"], 30)

    def test_dataset_directory_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_dir = os.path.join(temp_dir, "dataset")
            write_dataset(dataset_dir)
            loaded = load_dataset(dataset_dir)
            self.assertEqual(loaded["seed"], SEED)
            report = run_analysis(loaded)
            self.assertTrue(
                verify_against_truth(report, loaded)["passed"]
            )

    def test_versioned_report_is_reproducible(self):
        dataset = generate_dataset()
        first_report = run_analysis(dataset)
        second_report = run_analysis(dataset)
        with tempfile.TemporaryDirectory() as temp_dir:
            reports_dir = os.path.join(temp_dir, "reports")
            first = persist_versioned_report(first_report, reports_dir)
            second = persist_versioned_report(second_report, reports_dir)
            self.assertEqual(first["content_hash"], second["content_hash"])
            self.assertEqual(first["version"], second["version"])
            self.assertEqual(second["reused"], "true")
            versions = list_versions(reports_dir)
            self.assertEqual(len(versions), 1)
            with open(os.path.join(
                reports_dir, first["window_key"], "v1", "manifest.json"
            ), encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["content_hash"], first["content_hash"])


if __name__ == "__main__":
    unittest.main()

