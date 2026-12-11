from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from tide_platform.constants import (
    STATUS_NORMAL,
    STATUS_REJECTED,
    STATUS_VOID,
    Observation,
    make_identity,
)
from tide_platform.engine import EngineConfig, TideEngine
from tide_platform.model import TideModel
from tide_platform.output import write_results
from tide_platform.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def observe(
    sample_id: str,
    station_id: str,
    *,
    arrival: int,
    values: np.ndarray | None = None,
    mask: np.ndarray | None = None,
    tail: int = 0,
    weight: float = 1.0,
    void: bool = False,
) -> Observation:
    if values is None:
        values = np.asarray(
            [int(80 * np.sin(2 * np.pi * 2.0 * index / 128)) for index in range(128)],
            dtype=np.int32,
        )
    if mask is None:
        mask = np.ones(values.size, dtype=bool)
    return Observation(
        sample_id=sample_id,
        station_id=station_id,
        depth_band="D0",
        values=values,
        mask=mask,
        tail_padding=tail,
        arrival_seq=arrival,
        sample_weight=weight,
        duplicate_flag=False,
        void_flag=void,
        declared_length=int(values.size),
        content_hash=f"{sample_id}:{station_id}:{arrival}:{tail}:{weight}",
    )


class PlatformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.model = TideModel(
            ROOT / "artifacts" / "model_spec.json",
            ROOT / "artifacts" / "model_weights.npz",
        )
        cls.engine = TideEngine(
            cls.model,
            EngineConfig(
                microbatch_size=3,
                window_count=4,
                parallel_threshold=10**9,
            ),
        )

    def test_padding_is_inert_and_single_valid_is_normal(self) -> None:
        values = np.arange(64, dtype=np.int32)
        mask = np.ones(64, dtype=bool)
        padded = observe("P1", "ST1", arrival=1, values=values, mask=mask, tail=40)
        altered = copy.deepcopy(padded)
        altered.values[24:] = np.int32(2_000_000_000)
        original_probability = self.model.predict_probabilities([padded])
        altered_probability = self.model.predict_probabilities([altered])
        self.assertTrue(np.array_equal(original_probability, altered_probability))
        self.assertEqual(padded.valid_count, 24)

        single_mask = np.zeros(32, dtype=bool)
        single_mask[7] = True
        single = observe("P2", "ST1", arrival=2, values=values[:32], mask=single_mask)
        result = self.engine.run([padded, single])
        by_id = {item.sample_id: item for item in result.predictions}
        self.assertEqual(by_id["P2"].status, STATUS_NORMAL)
        self.assertEqual(by_id["P2"].valid_positions, 1)
        self.assertIsNotNone(by_id["P2"].category)
        self.assertEqual(by_id["P1"].valid_weight_sum, padded.sample_weight * 24)

    def test_rejected_void_and_duplicate_identity(self) -> None:
        invalid_mask = np.zeros(16, dtype=bool)
        rejected = observe("R1", "ST1", arrival=1, values=np.arange(16), mask=invalid_mask)
        void = observe("V1", "ST1", arrival=2, void=True)
        first = observe("D1", "ST2", arrival=3)
        duplicate = copy.deepcopy(first)
        duplicate.arrival_seq = 30
        duplicate.content_hash = first.content_hash
        result = self.engine.run([rejected, void, first, duplicate])
        by_id = {item.sample_id: item for item in result.predictions}
        self.assertEqual(by_id["R1"].status, STATUS_REJECTED)
        self.assertEqual(by_id["R1"].window_id, "")
        self.assertEqual(by_id["V1"].status, STATUS_VOID)
        self.assertEqual(by_id["V1"].window_id, "")
        self.assertEqual(by_id["D1"].copy_count, 2)
        self.assertEqual(result.audit["duplicate_copies_collapsed"], 1)
        self.assertEqual(result.audit["duplicate_window_assignments"], 0)
        self.assertEqual(sum(result.status_counts.values()), 3)

    def test_arrival_reordering_preserves_identity_results(self) -> None:
        records = [
            observe(f"S{index:03d}", f"ST{index % 3}", arrival=index)
            for index in range(12)
        ]
        duplicate = copy.deepcopy(records[2])
        duplicate.arrival_seq = 50
        duplicate.content_hash = records[2].content_hash
        forward = self.engine.run(records + [duplicate])
        reverse_records = []
        for index, record in enumerate(reversed(records)):
            changed = copy.deepcopy(record)
            changed.arrival_seq = index
            reverse_records.append(changed)
        reverse_duplicate = copy.deepcopy(reverse_records[-2])
        reverse_duplicate.arrival_seq = 60
        reverse_duplicate.content_hash = reverse_records[-2].content_hash
        reverse = self.engine.run(reverse_records + [reverse_duplicate])

        forward_map = {
            (item.sample_id, item.station_id, item.depth_band): item
            for item in forward.predictions
        }
        reverse_map = {
            (item.sample_id, item.station_id, item.depth_band): item
            for item in reverse.predictions
        }
        self.assertEqual(set(forward_map), set(reverse_map))
        for key in forward_map:
            self.assertEqual(forward_map[key].window_id, reverse_map[key].window_id)
            self.assertEqual(forward_map[key].category, reverse_map[key].category)
            self.assertTrue(
                np.array_equal(
                    forward_map[key].probabilities,
                    reverse_map[key].probabilities,
                )
            )
        self.assertEqual(
            [item.as_dict() for item in forward.windows],
            [item.as_dict() for item in reverse.windows],
        )

    def test_station_counts_and_web_queries(self) -> None:
        records = [
            observe(f"S{index:03d}", "ST1" if index < 5 else "ST2", arrival=index)
            for index in range(7)
        ]
        invalid_mask = np.zeros(16, dtype=bool)
        records.append(
            observe("BAD", "ST2", arrival=20, values=np.arange(16), mask=invalid_mask)
        )
        result = self.engine.run(records)
        station_counts = {item.station_id: item.record_count for item in result.stations}
        self.assertEqual(station_counts, {"ST1": 5, "ST2": 2})

        temp_dir = Path(tempfile.mkdtemp(prefix="tide-test-", dir=ROOT / "tests"))
        try:
            write_results(result, temp_dir)
            app = create_app(temp_dir)
            client = app.test_client()
            sample_response = client.get("/api/samples/S000")
            station_response = client.get("/api/stations/ST1")
            rejected_response = client.get("/api/samples/BAD")
            self.assertEqual(sample_response.status_code, 200)
            self.assertEqual(station_response.status_code, 200)
            self.assertEqual(rejected_response.status_code, 200)
            self.assertEqual(
                station_response.get_json()["record_count"],
                5,
            )
            self.assertEqual(
                rejected_response.get_json()["record"]["status"],
                STATUS_REJECTED,
            )
            summary = json.loads((temp_dir / "summary.json").read_text(encoding="utf-8"))
            self.assertTrue(summary["audit"]["coverage_complete_unique"])
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
