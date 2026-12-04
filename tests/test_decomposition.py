import unittest

from tunnel_adjudicator.config import Config, InterfaceSpec, SloSpec
from tunnel_adjudicator.decomposition import (
    decompose_records,
    split_dependency_resources,
    union_intervals,
)
from tunnel_adjudicator.models import DependencyCall, RequestRecord


def build_config():
    slo = SloSpec(percentile=90, threshold_ms=100, error_budget=1000)
    spec = InterfaceSpec(
        name="api", kind="upload", weight=1, base_bytes=100, bytes_jitter=0.0,
        concurrency=1, arrival_mean_ms=10, process_base_ms=10, process_jitter_ms=0,
        bytes_per_ms=10, overlap_probability=0.0, dependencies=(), slo=slo,
    )
    return Config(
        seed=1, period_ms=1_000, window_ms=500, target_requests=10,
        tail_percentile=90, tie_precision=0.02, interfaces=(spec,), resources=(),
    )


class DecompositionTest(unittest.TestCase):
    def test_three_segment_ground_truth(self):
        record = RequestRecord(
            request_id="r1", interface="api", bytes_count=100,
            arrival_ms=0, process_start_ms=30, process_end_ms=130,
            dependencies=[DependencyCall("store", 40, 90)],
        )
        decomposed, anomalies = decompose_records([record], build_config())
        self.assertEqual(anomalies, [])
        item = decomposed[0]
        self.assertEqual((item.queue_ms, item.exec_ms, item.dependency_ms), (30, 50, 50))
        self.assertEqual(item.queue_ms + item.exec_ms + item.dependency_ms, item.end_to_end_ms)
        self.assertEqual(item.end_to_end_ms, 130)

    def test_overlapping_resources_are_split_equally(self):
        dependencies = [
            DependencyCall("a", 0, 80),
            DependencyCall("b", 60, 120),
        ]
        split, segments = split_dependency_resources(dependencies)
        self.assertEqual(union_intervals([(0, 80), (60, 120)]), [(0, 120)])
        self.assertEqual(segments, [(0, 60), (60, 80), (80, 120)])
        self.assertAlmostEqual(split["a"], 70.0)
        self.assertAlmostEqual(split["b"], 50.0)
        self.assertAlmostEqual(sum(split.values()), 120.0)

    def test_anomalies_are_listed_not_silently_dropped(self):
        reversed_record = RequestRecord(
            "bad1", "api", 100, 10, 20, 10,
            [DependencyCall("store", 12, 18)],
        )
        oob_record = RequestRecord(
            "bad2", "api", 100, 0, 10, 40,
            [DependencyCall("store", 12, 45)],
        )
        negative_queue = RequestRecord(
            "bad3", "api", 100, 100, 90, 120,
            [DependencyCall("store", 95, 110)],
        )
        decomposed, anomalies = decompose_records(
            [reversed_record, oob_record, negative_queue], build_config()
        )
        self.assertEqual(decomposed, [])
        self.assertEqual(
            [item.reason_code for item in anomalies],
            ["REVERSED_PROCESS", "DEPENDENCY_OUT_OF_PROCESS", "PROCESS_BEFORE_ARRIVAL"],
        )


if __name__ == "__main__":
    unittest.main()
