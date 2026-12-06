from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from pottery_nmf.preprocessing import PreprocessConfig, preprocess_measurements


MEASUREMENTS = """artifact_id,layer,manual_type,length,width,height,caliber,base_diameter
V001,L1,form_A,100,50,80,60,30
V002,L1,form_A,102,52,82,61,31
V003,L1,form_A,104,51,81,,32
V004,L1,form_A,600,49,79,62,29
V005,L1,form_A,98,50,83,59,30
V006,L2,form_B,150,80,120,90,50
"""

COOCCURRENCE = """artifact_id,cooc_L1,cooc_L2
V001,4,1
V002,4,1
V003,3,1
V004,3,0
V005,3,1
V006,0,4
"""


class PreprocessingTests(unittest.TestCase):
    def test_missing_imputation_and_retained_anomaly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            measurement_path = Path(directory) / "measurements.csv"
            cooccurrence_path = Path(directory) / "cooccurrence.csv"
            measurement_path.write_text(MEASUREMENTS, encoding="utf-8")
            cooccurrence_path.write_text(COOCCURRENCE, encoding="utf-8")
            result = preprocess_measurements(
                measurement_path,
                cooccurrence_path,
                config=PreprocessConfig(
                    relative_deviation_threshold=0.5,
                    robust_z_threshold=3.5,
                ),
            )
            self.assertEqual(result.aligned_matrix.shape, (6, 5))
            self.assertTrue(np.all(result.aligned_matrix >= 0))

            missing_row = next(
                row
                for row in result.quality_rows
                if row["artifact_id"] == "V003" and row["feature"] == "caliber"
            )
            self.assertTrue(missing_row["is_missing"])
            self.assertTrue(missing_row["is_imputed"])
            self.assertEqual(
                missing_row["imputation_basis"], "same_layer_same_manual_type_median"
            )
            self.assertEqual(missing_row["imputation_sample_count"], 4)
            self.assertAlmostEqual(missing_row["used_value"], 60.5)

            anomaly_row = next(
                row
                for row in result.quality_rows
                if row["artifact_id"] == "V004" and row["feature"] == "length"
            )
            self.assertTrue(anomaly_row["is_suspected_anomaly"])
            self.assertEqual(anomaly_row["raw_value"], 600.0)
            self.assertEqual(anomaly_row["used_value"], 600.0)
            self.assertEqual(anomaly_row["physical_max"], 500.0)
            self.assertIn("above_physical_maximum", anomaly_row["anomaly_reasons"])

            thresholds = result.quality_thresholds
            self.assertEqual(
                thresholds["physical_ranges_mm"]["length"]["maximum"], 500.0
            )
            self.assertEqual(
                thresholds["anomaly_rule"]["relative_deviation_threshold"], 0.5
            )

    def test_negative_reading_is_flagged_and_nonnegative_matrix_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            measurement_path = Path(directory) / "measurements.csv"
            cooccurrence_path = Path(directory) / "cooccurrence.csv"
            measurement_path.write_text(
                "artifact_id,layer,manual_type,length,width,height,caliber,base_diameter\n"
                "V001,L1,form_A,-3,50,80,60,30\n"
                "V002,L1,form_A,100,50,80,60,30\n"
                "V003,L1,form_A,102,50,80,60,30\n",
                encoding="utf-8",
            )
            cooccurrence_path.write_text(
                "artifact_id,cooc_L1\nV001,3\nV002,3\nV003,3\n",
                encoding="utf-8",
            )
            result = preprocess_measurements(measurement_path, cooccurrence_path)
            self.assertEqual(result.aligned_matrix[0, 0], 0.0)
            row = next(
                row
                for row in result.quality_rows
                if row["artifact_id"] == "V001" and row["feature"] == "length"
            )
            self.assertEqual(row["raw_value"], -3.0)
            self.assertTrue(row["is_suspected_anomaly"])
            self.assertIn(
                "negative_value_clipped_to_zero_for_nonnegative_matrix",
                row["matrix_adjustment"],
            )


if __name__ == "__main__":
    unittest.main()
