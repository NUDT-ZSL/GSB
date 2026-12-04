import unittest

from tunnel_adjudicator.attribution import attribute_timeout, build_recommendations
from tunnel_adjudicator.models import DecomposedRequest
from tunnel_adjudicator.slo import evaluate_windows
from tunnel_adjudicator.config import Config, InterfaceSpec, SloSpec


def request(request_id, e2e, queue, exec_ms, dep, threshold=100, window=0):
    process_start = queue
    process_end = process_start + exec_ms + dep
    return DecomposedRequest(
        request_id=request_id, interface="api", bytes_count=100,
        window_index=window, window_start_ms=0, window_end_ms=500,
        arrival_ms=0, process_start_ms=process_start, process_end_ms=process_end,
        end_to_end_ms=e2e, queue_ms=queue, exec_ms=exec_ms, dependency_ms=dep,
        union_dependency_ms=dep, is_timeout=e2e > threshold,
        slo_threshold_ms=threshold, overshoot_ms=max(0, e2e - threshold),
        crafted=False, crafted_kind="", dependencies=[], resource_split={},
    )


class TimeoutAttributionTest(unittest.TestCase):
    def test_unique_dominant_segment(self):
        item = request("q", 180, 150, 20, 10)
        result = attribute_timeout(item, tie_precision=0.02)
        self.assertFalse(result["needs_review"])
        self.assertEqual(result["dominant"], "queue")
        self.assertEqual(result["evidence"]["arrival_to_process"], [0, 150])

    def test_close_segments_marked_for_review(self):
        item = request("tie", 102, 40, 42, 20)
        result = attribute_timeout(item, tie_precision=0.02)
        self.assertTrue(result["needs_review"])
        self.assertEqual(result["dominant"], "review")
        self.assertIn("queue", result["tied_segments"])
        self.assertIn("exec", result["tied_segments"])

    def test_self_consistent_shares(self):
        item = request("d", 200, 20, 30, 150)
        result = attribute_timeout(item, tie_precision=0.02)
        self.assertAlmostEqual(
            result["queue_share"] + result["exec_share"] + result["dependency_share"], 1.0
        )


class RecommendationTest(unittest.TestCase):
    def test_review_group_gets_observe_only(self):
        attributions = [
            attribute_timeout(request("tie1", 102, 40, 42, 20), 0.02),
            attribute_timeout(request("tie2", 103, 41, 42, 20), 0.02),
        ]
        recommendations = build_recommendations(attributions, [request(f"n{i}", 50, 5, 35, 10)
                                                               for i in range(20)], window_count=2)
        self.assertEqual(len(recommendations), 1)
        self.assertEqual(recommendations[0]["action"], "observe_only")
        self.assertEqual(recommendations[0]["evidence_strength"], "insufficient")


class SloBoundaryTest(unittest.TestCase):
    def _config(self):
        slo = SloSpec(percentile=50, threshold_ms=100, error_budget=1000)
        spec = InterfaceSpec(
            name="api", kind="upload", weight=1, base_bytes=100, bytes_jitter=0.0,
            concurrency=1, arrival_mean_ms=10, process_base_ms=10, process_jitter_ms=0,
            bytes_per_ms=10, overlap_probability=0.0, dependencies=(), slo=slo,
        )
        return Config(1, 1000, 500, 10, 90, 0.02, (spec,), ())

    def test_threshold_equality_is_not_timeout_but_plus_one_consumes_budget(self):
        on_threshold = request("on", 100, 10, 80, 10)
        over = request("over", 101, 10, 81, 10)
        over.crafted = True
        over.crafted_kind = "boundary_out"
        results = evaluate_windows([on_threshold, over], self._config())
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["timeout_count"], 1)
        self.assertEqual(result["budget_consumed_ms"], 1)
        judgments = {item["request_id"]: item for item in result["boundary_judgments"]}
        self.assertFalse(judgments["on"]["is_timeout"])
        self.assertEqual(judgments["on"]["budget_delta_ms"], 0)
        self.assertTrue(judgments["over"]["is_timeout"])
        self.assertEqual(judgments["over"]["budget_delta_ms"], 1)
        self.assertEqual(judgments["over"]["relation_to_quantile"], "crafted_slo_boundary_sample")


if __name__ == "__main__":
    unittest.main()
