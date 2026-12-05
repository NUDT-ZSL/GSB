import unittest

from overlap_diag.comparison import evaluate_schemes
from overlap_diag.generator import _make_bucket_scheme, generate_events, scheme_specs
from overlap_diag.incidents import inject_incidents
from overlap_diag.storage import store_evaluation, get_history
from overlap_diag.validation import validate_inputs


class ComparisonIncidentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = generate_events(seed=20261206, steps=12)
        cls.schemes = [_make_bucket_scheme(spec) for spec in scheme_specs()]
        cls.comparison = evaluate_schemes(cls.events, cls.schemes)
        cls.recommended_scheme = next(
            scheme
            for scheme in cls.schemes
            if scheme["scheme_id"] == cls.comparison["recommendation"]["scheme_id"]
        )
        cls.prepared = validate_inputs(cls.events, cls.recommended_scheme).prepared

    def test_recommendation_is_overlap_first_then_step(self):
        rows = sorted(
            self.comparison["comparison"],
            key=lambda row: (
                -row["overlap_ratio"],
                row["avg_step_us"],
                row["bucket_count"],
            ),
        )
        self.assertEqual(rows[0]["scheme_id"], self.comparison["recommendation"]["scheme_id"])
        self.assertEqual(
            self.comparison["recommendation"]["overlap_ratio"],
            rows[0]["overlap_ratio"],
        )
        self.assertGreater(
            self.comparison["recommendation"]["overlap_ratio"],
            0,
        )
        self.assertIn("tradeoffs", self.comparison["recommendation"])

    def test_bandwidth_injection_is_bandwidth_bottleneck(self):
        result = inject_incidents(
            self.prepared,
            bandwidth_steps=[7],
            bandwidth_factor=0.05,
            startup_steps=[],
            startup_factor=1.0,
        )
        self.assertEqual(result["affected_steps"], [7])
        self.assertEqual(result["primary_bottleneck"], "bandwidth_not_recovered")
        self.assertGreater(result["added_communication_wait_us"], 0)
        self.assertTrue(
            any(
                item["class"] == "bandwidth_not_recovered"
                for item in result["bottlenecks"]
            )
        )
        self.assertTrue(
            any(
                record["dominant_class_changed"]
                and record["after_dominant_class"] == "bandwidth_insufficient"
                for record in result["changed_attributions"]
            )
        )

    def test_startup_injection_is_small_bucket_bottleneck(self):
        result = inject_incidents(
            self.prepared,
            bandwidth_steps=[],
            bandwidth_factor=1.0,
            startup_steps=[9],
            startup_factor=8.0,
        )
        self.assertEqual(result["affected_steps"], [9])
        self.assertEqual(result["primary_bottleneck"], "small_bucket_startup")
        self.assertGreater(result["aggregate_added_wait_by_class_us"]["startup_overhead"], 0)

    def test_repeat_and_changed_inputs_append_versions(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "history.sqlite3"
            simulation = self.comparison["simulations"][self.recommended_scheme["scheme_id"]]
            first = store_evaluation(
                db_path,
                events=self.events,
                scheme=self.recommended_scheme,
                simulation=simulation,
                recommendation=self.comparison["recommendation"],
            )
            second = store_evaluation(
                db_path,
                events=self.events,
                scheme=self.recommended_scheme,
                simulation=simulation,
                recommendation=self.comparison["recommendation"],
            )
            self.assertNotEqual(first["run_id"], second["run_id"])
            self.assertEqual(first["input_version"], second["input_version"])

            changed_scheme = dict(self.recommended_scheme)
            changed_scheme["description"] = "changed input"
            third = store_evaluation(
                db_path,
                events=self.events,
                scheme=changed_scheme,
                simulation=simulation,
                recommendation=self.comparison["recommendation"],
            )
            self.assertEqual(third["input_version"], 2)
            history = get_history(db_path, scheme_id=self.recommended_scheme["scheme_id"])
            self.assertEqual(len(history["runs"]), 3)
            self.assertEqual(
                [run["input_version"] for run in history["runs"]],
                [1, 1, 2],
            )
            self.assertTrue(history["runs"][2]["input_changed_from_previous"])
            self.assertEqual(
                history["runs"][1]["metric_diff"]["overlap_ratio"]["delta"],
                0.0,
            )
            self.assertEqual(len(history["runs"][0]["timeline"]["steps"]), 12)


if __name__ == "__main__":
    unittest.main()

