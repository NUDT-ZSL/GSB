"""标准库 unittest 离线测试：几何、去重裁决、接缝裁剪与端到端冒烟。"""

import json
import math
import os
import shutil
import tempfile
import unittest

from astroarchive.cli import main
from astroarchive.partition import (
    adjudicate_duplicates,
    angular_delta_ra,
    candidate_cells,
    primary_cell,
)
from astroarchive.query import full_scan, pruned_scan, ra_intersects
from astroarchive.db import connect


class GeometryTests(unittest.TestCase):
    def test_ra_wrap_distance(self):
        self.assertTrue(math.isclose(angular_delta_ra(359.5, 0.0), 0.5, abs_tol=1e-9))
        self.assertTrue(math.isclose(angular_delta_ra(0.3, 360.0), 0.3, abs_tol=1e-9))

    def test_primary_cell(self):
        self.assertEqual(primary_cell(0.0, -90.0), (0, 0))
        self.assertEqual(primary_cell(359.9, 89.9), (5, 3))

    def test_overlap_and_wrap_candidates(self):
        cells = candidate_cells(60.0, 10.0)
        ids = {(ra_idx, dec_idx) for ra_idx, dec_idx, _ in cells}
        self.assertIn((1, 2), ids)
        self.assertIn((0, 2), ids)
        wrap_cells = candidate_cells(0.2, 10.0)
        self.assertTrue(any(ra_idx == 5 for ra_idx, _, _ in wrap_cells))

    def test_ra_bbox_intersection(self):
        self.assertTrue(ra_intersects(300.0, 360.0, 330.0, 40.0))
        self.assertTrue(ra_intersects(0.0, 60.0, 330.0, 40.0))
        self.assertFalse(ra_intersects(120.0, 180.0, 330.0, 40.0))


class AdjudicationTests(unittest.TestCase):
    def _row(self, record_id, season, ts):
        return {
            "record_id": record_id,
            "season": season,
            "ra": 1.0,
            "dec": 2.0,
            "filter": "g",
            "obs_ts": ts,
        }

    def test_higher_season_wins(self):
        decisions, retained = adjudicate_duplicates(
            [self._row("A", 1, "2020-01-02T00:00:00"), self._row("B", 2, "2020-01-01T00:00:00")]
        )
        self.assertEqual(retained, {"B"})
        self.assertEqual(decisions[0]["reason"], "来源季优先级更高")

    def test_same_season_timestamp_tiebreak(self):
        _decisions, retained = adjudicate_duplicates(
            [self._row("X", 3, "2020-03-01T00:00:00"), self._row("Y", 3, "2020-02-01T00:00:00")]
        )
        self.assertEqual(retained, {"Y"})


class EndToEndTests(unittest.TestCase):
    def test_full_pipeline_acceptance(self):
        workdir = tempfile.mkdtemp(prefix="astroarchive-test-")
        try:
            main(["--out", workdir, "all"])
            conn = connect(os.path.join(workdir, "astro_archive.sqlite3"))
            with open(os.path.join(workdir, "sample", "queries.json"), encoding="utf-8") as handle:
                queries = json.load(handle)["queries"]
            for query in queries:
                baseline = full_scan(conn, query)
                pruned_rows, _scanned, _pruned = pruned_scan(conn, query)
                self.assertEqual(
                    {row["record_id"] for row in baseline},
                    {row["record_id"] for row in pruned_rows},
                    query["query_id"],
                )
            stats_bad = conn.execute(
                """
                SELECT ps.partition_id FROM partition_stats ps
                JOIN partitions p ON p.partition_id = ps.partition_id
                WHERE p.status = 'active' AND ps.record_count <> (
                    SELECT COUNT(*) FROM observation_partitions op
                    JOIN observations o ON o.record_id = op.record_id
                    WHERE op.partition_id = ps.partition_id
                      AND op.is_primary = 1 AND o.is_retained = 1
                )
                """
            ).fetchall()
            self.assertEqual(stats_bad, [])
            conn.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

