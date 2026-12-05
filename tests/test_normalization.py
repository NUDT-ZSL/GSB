import unittest

import numpy as np

from aqcolumn.generator import generate_dataset
from aqcolumn.schema import (
    SCHEMAS,
    U_CONC,
    U_OBS_TIME,
    U_POLLUTANT,
    U_SITE,
    U_SOURCE,
    normalize_block,
    version_difference_report,
)


class NormalizationTest(unittest.TestCase):
    def setUp(self):
        self.dataset = generate_dataset(seed=20260101, n_sites=3, n_hours=12)

    def test_all_three_versions_present_and_round_trip(self):
        versions = {block.version for block in self.dataset.blocks}
        self.assertEqual(versions, {"v1", "v2", "v3"})
        truth_by_id = {row.global_id: row for row in self.dataset.truth}
        cursor = 0
        for raw in self.dataset.blocks:
            unified = normalize_block(raw)
            self.assertEqual(unified.n_rows, raw.n_rows)
            self.assertEqual(set(unified.field_mapping), set(SCHEMAS[raw.version].field_names))
            for local in range(raw.n_rows):
                global_id = cursor + local
                truth = truth_by_id[global_id]
                self.assertEqual(unified.columns[U_SITE][local], truth.site_id)
                self.assertEqual(
                    int(unified.columns[U_POLLUTANT][local]), truth.pollutant
                )
                self.assertEqual(
                    int(unified.columns[U_SOURCE][local]), truth.source
                )
                self.assertEqual(
                    int(unified.columns[U_OBS_TIME][local]), truth.obs_time
                )
                if np.isnan(truth.concentration):
                    self.assertTrue(np.isnan(unified.columns[U_CONC][local]))
                    self.assertTrue(unified.null_masks[U_CONC][local])
                else:
                    self.assertAlmostEqual(
                        unified.columns[U_CONC][local], truth.concentration, places=6
                    )
                    self.assertFalse(unified.null_masks[U_CONC][local])
                self.assertEqual(
                    unified.null_masks[U_OBS_TIME][local], truth.obs_time < 0
                )
            cursor += raw.n_rows
        self.assertEqual(cursor, self.dataset.n_rows)

    def test_version_report_documents_every_difference_axis(self):
        report = version_difference_report(self.dataset.blocks)
        self.assertEqual([entry["version"] for entry in report], ["v1", "v2", "v3"])
        for entry in report:
            self.assertIn("field_mapping", entry)
            self.assertIn("null_encoding", entry)
            self.assertIn("source_encoding", entry)
            self.assertIn("time_scale", entry)
            self.assertEqual(entry["unified_columns"],
                             [U_SITE, U_POLLUTANT, U_OBS_TIME, U_CONC, U_SOURCE])
        self.assertEqual(report[0]["time_scale"], "epoch_seconds")
        self.assertEqual(report[1]["time_scale"], "epoch_centiseconds")
        self.assertEqual(report[2]["time_scale"], "iso8601_string")

    def test_centisecond_alignment_recorded(self):
        v2_block = next(block for block in self.dataset.blocks if block.version == "v2")
        spec = SCHEMAS["v2"]
        raw_ticks = v2_block.columns[spec.raw_name(U_OBS_TIME)]
        raw_ticks[0] = raw_ticks[0] + 7  # inject a sub-second tick
        unified = normalize_block(v2_block)
        aligned = {entry["row"]: entry for entry in unified.time_alignment}
        self.assertIn(0, aligned)
        self.assertEqual(aligned[0]["aligned_epoch_seconds"], int(raw_ticks[0] // 10))


if __name__ == "__main__":
    unittest.main()
