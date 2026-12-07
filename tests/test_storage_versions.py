from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from coldchain_link.pipeline import execute_pipeline
from coldchain_link.storage import query_events

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


class StorageVersionTests(unittest.TestCase):
    def test_old_run_and_config_version_remain_queryable(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coldchain-db-") as temp:
            db = Path(temp) / "history.db"
            first = execute_pipeline(SAMPLES, Path(temp) / "first", db, run_id="OLD-RUN")
            self.assertTrue(first["result"]["conservation_ok"])
            second = execute_pipeline(SAMPLES, Path(temp) / "second", db, run_id="NEW-RUN")
            self.assertTrue(second["result"]["conservation_ok"])

            old_events = query_events(db, run_id="OLD-RUN")
            new_events = query_events(db, run_id="NEW-RUN")
            self.assertEqual(len(old_events), 86)
            self.assertEqual(len(new_events), 86)
            old_versions = {row["config_version"] for row in old_events}
            self.assertIn("LINK-CONTRACT-A-20261208", old_versions)
            self.assertIn("LINK-CONTRACT-B-20261208", old_versions)


if __name__ == "__main__":
    unittest.main()
