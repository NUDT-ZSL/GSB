from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from rtfilter.errors import StatsSummaryError
from rtfilter.keycodec import KeySpec
from rtfilter.stats import PartitionStats


class PartitionStatsTest(unittest.TestCase):
    def _make_db(self, path: Path, *, missing_histogram: bool = False) -> None:
        conn = sqlite3.connect(path)
        try:
            if missing_histogram:
                conn.execute(
                    "CREATE TABLE partition_stats(column_name TEXT, row_count INTEGER)"
                )
            else:
                conn.execute(
                    """
                    CREATE TABLE partition_stats(
                        column_name TEXT, row_count INTEGER, null_count INTEGER,
                        distinct_count INTEGER, min_value TEXT, max_value TEXT,
                        histogram_json TEXT
                    )
                    """
                )
                histogram = [
                    {"lo": 1, "hi": 10, "rows": 100, "distinct": 10, "values": list(range(1, 11))},
                    {"lo": 11, "hi": 20, "rows": 100, "distinct": 10, "values": list(range(11, 21))},
                ]
                conn.execute(
                    "INSERT INTO partition_stats VALUES (?,?,?,?,?,?,?)",
                    (
                        "merchant_id",
                        200,
                        0,
                        20,
                        "1",
                        "20",
                        json.dumps(histogram),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

    def test_estimate_uses_bucket_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.sqlite"
            self._make_db(path)
            stats = PartitionStats.load(path)
            spec = KeySpec("merchant_id", "int")
            estimate = stats.estimate_hit_ratio(
                "merchant_id", {"1", "2", "11"}, spec
            )
            self.assertAlmostEqual(estimate.estimated_hit_ratio, 0.15)

    def test_missing_stats_columns_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "p.sqlite"
            self._make_db(path, missing_histogram=True)
            with self.assertRaises(StatsSummaryError) as ctx:
                PartitionStats.load(path)
            self.assertEqual(
                ctx.exception.detail.get("code"), "STATS_COLUMN_MISSING"
            )


if __name__ == "__main__":
    unittest.main()
