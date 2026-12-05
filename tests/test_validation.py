import copy
import unittest

from overlap_diag.generator import _make_bucket_scheme, generate_events, scheme_specs
from overlap_diag.validation import validate_inputs


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.events = generate_events(seed=99, steps=3)
        self.scheme = _make_bucket_scheme(
            next(spec for spec in scheme_specs() if spec.scheme_id == "balanced_4")
        )

    def test_valid_scheme_reports_readiness(self):
        result = validate_inputs(self.events, self.scheme)
        self.assertTrue(result.ok)
        self.assertEqual(len(result.partition), 4)
        self.assertEqual(set(result.readiness), {"1", "2", "3"})
        for buckets in result.readiness.values():
            self.assertEqual(set(buckets), {"1", "2", "3", "4"})

    def test_missing_gradient_identifies_step_and_bucket(self):
        events = copy.deepcopy(self.events)
        del events["steps"][1]["layers"][3]["grad_elements"]
        result = validate_inputs(events, self.scheme)
        self.assertFalse(result.ok)
        missing = next(issue for issue in result.issues if issue.code == "E_GRAD_MISSING")
        self.assertEqual(missing.affected_steps, [2])
        self.assertTrue(missing.affected_buckets)
        self.assertIn("bucket_ready_at_us", result.as_dict())
        self.assertNotIn("steps", result.as_dict())

    def test_unknown_bucket_layer_is_business_code_22(self):
        scheme = copy.deepcopy(self.scheme)
        scheme["buckets"][0]["layers"].append("L99.ghost")
        result = validate_inputs(self.events, scheme)
        first = result.issues[0]
        self.assertEqual(first.code, "E_BUCKET_UNKNOWN_LAYER")
        self.assertEqual(first.business_code, 22)
        self.assertIn(1, first.affected_buckets)
        self.assertEqual(first.affected_steps, [1, 2, 3])

    def test_discontinuous_bucket_ids_are_rejected(self):
        scheme = copy.deepcopy(self.scheme)
        scheme["buckets"][1]["bucket_id"] = 9
        result = validate_inputs(self.events, scheme)
        codes = {issue.code for issue in result.issues}
        self.assertIn("E_BUCKET_ID_GAP", codes)
        gap = next(issue for issue in result.issues if issue.code == "E_BUCKET_ID_GAP")
        self.assertEqual(gap.business_code, 21)
        self.assertIn(2, gap.affected_buckets)
        self.assertIn(5, gap.affected_buckets)

    def test_overlapping_buckets_are_rejected(self):
        scheme = copy.deepcopy(self.scheme)
        layer_id = scheme["buckets"][0]["layers"][0]
        scheme["buckets"][1]["layers"].append(layer_id)
        result = validate_inputs(self.events, scheme)
        overlap = next(
            issue for issue in result.issues if issue.code == "E_BUCKET_OVERLAP"
        )
        self.assertEqual(overlap.business_code, 23)
        self.assertEqual(overlap.affected_buckets, [1, 2])

    def test_union_coverage_is_required(self):
        scheme = copy.deepcopy(self.scheme)
        removed = scheme["buckets"][3]["layers"].pop()
        scheme["buckets"][3]["capacity_elements"] -= next(
            layer["grad_elements"]
            for layer in self.events["model"]["layers"]
            if layer["layer_id"] == removed
        )
        result = validate_inputs(self.events, scheme)
        coverage = next(
            issue for issue in result.issues if issue.code == "E_BUCKET_COVERAGE"
        )
        self.assertEqual(coverage.business_code, 24)
        self.assertIn(removed, coverage.details["missing_layers"])

    def test_declared_bucket_capacity_must_match_steps(self):
        scheme = copy.deepcopy(self.scheme)
        scheme["buckets"][2]["capacity_elements"] += 1
        result = validate_inputs(self.events, scheme)
        size = next(
            issue for issue in result.issues if issue.code == "E_BUCKET_SIZE_MISMATCH"
        )
        self.assertEqual(size.business_code, 25)
        self.assertEqual(size.affected_buckets, [3])
        self.assertEqual(size.affected_steps, [1, 2, 3])


if __name__ == "__main__":
    unittest.main()

