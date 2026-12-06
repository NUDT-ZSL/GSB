import tempfile
import unittest
from pathlib import Path

from germplasm_review.storage import SQLiteStore


def result(version: str, labels: list[str]) -> dict:
    return {
        "application_id": "APP-1",
        "text": "黄豆发芽正常",
        "normalized_text": "大豆 发芽正常",
        "normalized_tokens": [{"text": "黄豆", "start": 0, "end": 2}],
        "thresholded_labels": labels,
        "labels": labels,
        "probabilities": {"大豆": 0.9},
        "corrections": [],
        "violations": [],
        "review_items": [],
        "feature_dimension": 100,
        "training_samples": 20,
        "unknown_feature_count": 1,
        "threshold_version": version,
        "hierarchy_version": "hierarchy-v1",
        "model_version": "model-v1",
        "source_type": "pending",
    }


class StorageTests(unittest.TestCase):
    def test_duplicate_application_replaces_and_keeps_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "review.sqlite3"
            with SQLiteStore(db) as store:
                first = store.upsert_application(result("thr-old", ["大豆"]))
                second = store.upsert_application(result("thr-new", ["大豆", "豆科"]))
                queried = store.query_application("APP-1")
            self.assertFalse(first["revision_written"])
            self.assertTrue(second["revision_written"])
            self.assertEqual(queried["threshold_version"], "thr-new")
            self.assertEqual(queried["labels"], ["大豆", "豆科"])
            self.assertEqual(len(queried["revisions"]), 1)
            self.assertEqual(queried["revisions"][0]["previous_snapshot"]["threshold_version"], "thr-old")
            self.assertEqual(queried["feature_dimension"], 100)


if __name__ == "__main__":
    unittest.main()
