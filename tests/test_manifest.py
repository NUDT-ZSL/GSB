from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wwtp_http.dataset import generate_dataset, validate_dataset


class ManifestTests(unittest.TestCase):
    def test_generation_is_deterministic_and_manifest_is_truth(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first_path = Path(first_dir)
            second_path = Path(second_dir)
            first = generate_dataset(first_path)
            second = generate_dataset(second_path)

            self.assertEqual(first.manifest, second.manifest)
            self.assertEqual(first.records, second.records)
            self.assertEqual(validate_dataset(first_path), [])
            for name, entry in first.files.items():
                first_body = (first_path / entry["relative_path"]).read_bytes()
                second_body = (second_path / entry["relative_path"]).read_bytes()
                self.assertEqual(first_body, second_body)
                self.assertEqual(len(first_body), entry["length"])

    def test_each_station_has_missing_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_dir:
            dataset = generate_dataset(Path(temporary_dir))
            for station in dataset.stations:
                records = [
                    record
                    for record in dataset.records
                    if record["station_id"] == station
                ]
                self.assertTrue(
                    any(
                        record[field] is None
                        for record in records
                        for field in (
                            "cod_mg_l",
                            "ammonia_n_mg_l",
                            "ph",
                            "flow_m3_h",
                        )
                    )
                )


if __name__ == "__main__":
    unittest.main()
