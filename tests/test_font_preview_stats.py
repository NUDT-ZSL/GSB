import json
import math
import os
import sqlite3
import tempfile
import unittest

from font_preview_stats import (
    ValidationError,
    classify_interval,
    compare_snapshots,
    diagnostics_view,
    estimate_dataset,
    generate_dataset,
    initialize_database,
    list_snapshots,
    load_logs_and_config,
    normalise_config,
    read_snapshot,
    save_snapshot,
)


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANUAL_CONFIG = os.path.join(ROOT, "samples", "manual", "config.json")
MANUAL_LOGS = os.path.join(ROOT, "samples", "manual", "logs.jsonl")


def _layer_config():
    return {
        "config_version": "test-v1",
        "confidence_level": 0.95,
        "layers": [
            {"name": "critical", "sampling_rate": 0.5},
            {"name": "standard", "sampling_rate": 0.25},
        ],
        "slis": {
            "cache_hit_rate": {"target": 0.5, "error_tolerance": 0.02},
            "artifact_reuse_rate": {"target": 0.5, "error_tolerance": 0.02},
        },
    }


def _generator_spec(seed=12345, version="generated-v1"):
    return {
        "seed": seed,
        "config_version": version,
        "confidence_level": 0.95,
        "slis": {
            "cache_hit_rate": {"target": 0.8, "error_tolerance": 0.02},
            "artifact_reuse_rate": {"target": 0.75, "error_tolerance": 0.02},
        },
        "layers": [
            {
                "name": "critical",
                "requests": 100,
                "sampling_rate": 0.5,
                "cache_hit_rate": 0.9,
                "artifact_reuse_rate": 0.85,
            },
            {
                "name": "standard",
                "requests": 200,
                "sampling_rate": 0.2,
                "cache_hit_rate": 0.8,
                "artifact_reuse_rate": 0.75,
            },
            {
                "name": "debug",
                "requests": 300,
                "sampling_rate": 0.05,
                "cache_hit_rate": 0.7,
                "artifact_reuse_rate": 0.65,
            },
        ],
    }


def _write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _rows_for_manual_layers():
    rows = []
    for index in range(12):
        rows.append(
            {
                "request_id": "critical-%02d" % (index + 1),
                "layer": "critical",
                "sampled": index < 6,
                "cache_hit": index < 5,
                "artifact_reuse": index < 4,
            }
        )
    for index in range(16):
        rows.append(
            {
                "request_id": "standard-%02d" % (index + 1),
                "layer": "standard",
                "sampled": index < 4,
                "cache_hit": index < 1,
                "artifact_reuse": index < 2,
            }
        )
    return rows


class LoadingTests(unittest.TestCase):
    def test_manual_sample_loads_all_rows_and_both_layers(self):
        rows, config, summary = load_logs_and_config(MANUAL_LOGS, MANUAL_CONFIG)
        self.assertEqual(len(rows), 28)
        self.assertEqual(summary["sampled_count"], 10)
        self.assertEqual(len(config["layers"]), 2)

    def test_duplicate_layer_is_rejected_with_layer_name(self):
        config = _layer_config()
        config["layers"].append({"name": "critical", "sampling_rate": 0.1})
        with self.assertRaises(ValidationError) as caught:
            normalise_config(config)
        self.assertEqual(caught.exception.code, "E_LAYER")
        self.assertEqual(caught.exception.layer, "critical")
        self.assertIn("重复", str(caught.exception))

    def test_sampling_rate_must_be_in_half_open_interval(self):
        for rate in (0.0, -0.1, 1.0001, True):
            config = _layer_config()
            config["layers"][1]["sampling_rate"] = rate
            with self.assertRaises(ValidationError) as caught:
                normalise_config(config)
            self.assertEqual(caught.exception.code, "E_LAYER")
            self.assertEqual(caught.exception.layer, "standard")

    def test_missing_and_unexpected_layer_reject_whole_batch(self):
        config = _layer_config()
        with tempfile.TemporaryDirectory() as directory:
            config_path = os.path.join(directory, "config.json")
            logs_path = os.path.join(directory, "logs.jsonl")
            with open(config_path, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
            _write_jsonl(logs_path, [row for row in _rows_for_manual_layers() if row["layer"] != "standard"])
            with self.assertRaises(ValidationError) as caught:
                load_logs_and_config(logs_path, config_path)
            self.assertEqual(caught.exception.code, "E_LAYER")
            self.assertEqual(caught.exception.layer, "standard")

            extra_rows = _rows_for_manual_layers()
            extra_rows.append(
                {
                    "request_id": "mystery-01",
                    "layer": "mystery",
                    "sampled": True,
                    "cache_hit": True,
                    "artifact_reuse": True,
                }
            )
            _write_jsonl(logs_path, extra_rows)
            with self.assertRaises(ValidationError) as caught:
                load_logs_and_config(logs_path, config_path)
            self.assertEqual(caught.exception.code, "E_LAYER")
            self.assertEqual(caught.exception.layer, "mystery")

    def test_omitted_config_layer_is_rejected(self):
        spec_path = os.path.join(ROOT, "samples", "specs", "missing-config-layer.json")
        with open(spec_path, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        with tempfile.TemporaryDirectory() as directory:
            summary = generate_dataset(spec, directory)
            with self.assertRaises(ValidationError) as caught:
                load_logs_and_config(summary["logs_path"], summary["config_path"])
            self.assertEqual(caught.exception.code, "E_LAYER")
            self.assertEqual(caught.exception.layer, "debug")


class GeneratorTests(unittest.TestCase):
    def test_generation_is_byte_identical_for_same_parameters(self):
        spec = _generator_spec()
        with tempfile.TemporaryDirectory() as first:
            with tempfile.TemporaryDirectory() as second:
                first_summary = generate_dataset(spec, first)
                second_summary = generate_dataset(spec, second)
                for filename in ("config.json", "logs.jsonl"):
                    with open(os.path.join(first, filename), "rb") as handle:
                        first_bytes = handle.read()
                    with open(os.path.join(second, filename), "rb") as handle:
                        second_bytes = handle.read()
                    self.assertEqual(first_bytes, second_bytes)
                self.assertEqual(
                    first_summary["sampled_count"],
                    second_summary["sampled_count"],
                )

    def test_explicit_zero_sample_and_all_miss_layers(self):
        spec = _generator_spec(seed=9, version="edge")
        spec["zero_sample_layers"] = ["standard"]
        spec["all_miss_layers"] = ["debug"]
        with tempfile.TemporaryDirectory() as directory:
            summary = generate_dataset(spec, directory)
            records = []
            with open(summary["logs_path"], "r", encoding="utf-8") as handle:
                for line in handle:
                    records.append(json.loads(line))
            standard = [row for row in records if row["layer"] == "standard"]
            debug = [row for row in records if row["layer"] == "debug"]
            self.assertTrue(standard)
            self.assertTrue(debug)
            self.assertTrue(all(not row["sampled"] for row in standard))
            self.assertTrue(
                all(not row["cache_hit"] and not row["artifact_reuse"] for row in debug)
            )


class EstimatorTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.config, _ = load_logs_and_config(MANUAL_LOGS, MANUAL_CONFIG)
        self.result = estimate_dataset(self.rows, self.config)

    def test_horvitz_thompson_point_estimate_and_layer_normalisation(self):
        layer_table = {
            item["layer"]: item
            for item in self.result["normalised_layer_table"]
        }
        critical = layer_table["critical"]
        standard = layer_table["standard"]

        self.assertAlmostEqual(critical["sampling_weight"], 2.0)
        self.assertAlmostEqual(standard["sampling_weight"], 4.0)
        self.assertAlmostEqual(critical["estimated_requests"], 12.0)
        self.assertAlmostEqual(standard["estimated_requests"], 16.0)
        self.assertAlmostEqual(critical["contribution_share"], 3.0 / 7.0)
        self.assertAlmostEqual(standard["contribution_share"], 4.0 / 7.0)
        self.assertAlmostEqual(critical["weighted_hits"], 10.0)
        self.assertAlmostEqual(standard["weighted_hits"], 4.0)
        self.assertAlmostEqual(
            sum(item["contribution_share"] for item in layer_table.values()),
            1.0,
        )

        cache = self.result["slis"]["cache_hit_rate"]
        self.assertAlmostEqual(cache["point_estimate"], 0.5)
        self.assertAlmostEqual(cache["weighted_positive_count"], 14.0)

    def test_standard_error_and_normal_interval_match_manual_formula(self):
        cache = self.result["slis"]["cache_hit_rate"]
        # q_critical^2 * Var_critical/n_critical
        # + q_standard^2 * Var_standard/n_standard
        critical_part = (3.0 / 7.0) ** 2 * 0.16666666666666666 / 6.0
        standard_part = (4.0 / 7.0) ** 2 * 0.25 / 4.0
        expected_se = math.sqrt(critical_part + standard_part)

        self.assertAlmostEqual(cache["standard_error"], expected_se, places=12)
        lower = cache["point_estimate"] - 1.9599639845400538 * expected_se
        upper = cache["point_estimate"] + 1.9599639845400538 * expected_se
        self.assertAlmostEqual(cache["confidence_interval"]["lower"], lower, places=12)
        self.assertAlmostEqual(cache["confidence_interval"]["upper"], upper, places=12)
        self.assertGreaterEqual(cache["confidence_interval"]["lower"], 0.0)
        self.assertLessEqual(cache["confidence_interval"]["upper"], 1.0)

    def test_zero_sample_layer_gets_zero_share_and_support_note(self):
        spec_path = os.path.join(ROOT, "samples", "specs", "zero-sample-layer.json")
        with open(spec_path, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        with tempfile.TemporaryDirectory() as directory:
            summary = generate_dataset(spec, directory)
            rows, config, _ = load_logs_and_config(
                summary["logs_path"],
                summary["config_path"],
            )
            result = estimate_dataset(rows, config)

        debug = next(
            item
            for item in result["normalised_layer_table"]
            if item["layer"] == "debug"
        )
        self.assertTrue(debug["zero_sample"])
        self.assertEqual(debug["contribution_share"], 0.0)
        self.assertEqual(debug["weighted_hits"], 0.0)
        self.assertAlmostEqual(
            sum(
                item["contribution_share"]
                for item in result["normalised_layer_table"]
            ),
            1.0,
        )
        self.assertTrue(result["normalisation"]["sum_is_one"])
        self.assertIn("无观测层：debug", result["slis"]["cache_hit_rate"]["support_note"])
        cache = result["slis"]["cache_hit_rate"]
        for layer in cache["layers"]:
            if layer["layer"] == "debug":
                self.assertEqual(layer["variance_contribution"], 0.0)

    def test_all_miss_layer_has_zero_hit_ratio(self):
        spec_path = os.path.join(ROOT, "samples", "specs", "all-miss-layer.json")
        with open(spec_path, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        with tempfile.TemporaryDirectory() as directory:
            summary = generate_dataset(spec, directory)
            rows, config, _ = load_logs_and_config(
                summary["logs_path"],
                summary["config_path"],
            )
            result = estimate_dataset(rows, config)
        for sli in ("cache_hit_rate", "artifact_reuse_rate"):
            debug_layer = next(
                layer
                for layer in result["slis"][sli]["layers"]
                if layer["layer"] == "debug"
            )
            self.assertEqual(debug_layer["within_layer_ratio"], 0.0)

    def test_confidence_interval_is_clamped_to_unit_interval(self):
        config = normalise_config(_layer_config())
        rows = []
        for layer in ("critical", "standard"):
            for index in range(4):
                rows.append(
                    {
                        "request_id": "%s-%d" % (layer, index),
                        "layer": layer,
                        "sampled": index < 2,
                        "cache_hit": index == 0,
                        "artifact_reuse": index == 0,
                    }
                )
        result = estimate_dataset(rows, config)
        for sli in result["slis"].values():
            self.assertEqual(sli["confidence_interval"]["lower"], 0.0)
            self.assertEqual(sli["confidence_interval"]["upper"], 1.0)

    def test_diagnostics_identify_dominant_layer_and_sample_gap(self):
        cache = self.result["slis"]["cache_hit_rate"]
        self.assertEqual(cache["diagnostics"]["dominant_uncertainty_layer"], "standard")
        self.assertGreater(cache["diagnostics"]["dominant_variance_share"], 0.7)
        self.assertGreater(
            cache["diagnostics"]["required_additional_effective_samples"],
            0,
        )
        dominant_roles = [
            layer["verdict_role"]
            for layer in cache["layers"]
            if layer["layer"] == "standard"
        ]
        self.assertEqual(dominant_roles, ["主导不确定性"])
        self.assertIn("还需约", cache["diagnostics"]["warning"])


class VerdictBoundaryTests(unittest.TestCase):
    def test_strictly_above_and_below(self):
        self.assertEqual(classify_interval(0.5000000001, 0.9, 0.5)[0], "越界")
        self.assertEqual(classify_interval(0.1, 0.4999999999, 0.5)[0], "未越界")

    def test_touching_endpoint_is_never_promoted(self):
        for lower, upper in ((0.5, 0.8), (0.2, 0.5), (0.5, 0.5)):
            self.assertEqual(classify_interval(lower, upper, 0.5)[0], "证据不足")

    def test_manual_interval_against_threshold_boundaries(self):
        cache = estimate_dataset(
            *_load_manual_rows_and_config(),
        )["slis"]["cache_hit_rate"]
        low = cache["confidence_interval"]["lower"]
        high = cache["confidence_interval"]["upper"]
        self.assertEqual(classify_interval(low, high, low - 0.000001)[0], "越界")
        self.assertEqual(classify_interval(low, high, high + 0.000001)[0], "未越界")
        self.assertEqual(classify_interval(low, high, low)[0], "证据不足")
        self.assertEqual(classify_interval(low, high, high)[0], "证据不足")


def _load_manual_rows_and_config():
    rows, config, _ = load_logs_and_config(MANUAL_LOGS, MANUAL_CONFIG)
    return rows, config


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.rows, self.config, _ = load_logs_and_config(MANUAL_LOGS, MANUAL_CONFIG)
        self.result = estimate_dataset(self.rows, self.config)

    def test_transaction_rolls_back_all_rows_on_mid_write_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "snapshots.sqlite3")
            initialize_database(db_path)
            connection = sqlite3.connect(db_path)
            connection.execute(
                """
                CREATE TRIGGER force_layer_insert_failure
                BEFORE INSERT ON layer_estimates
                WHEN NEW.layer = 'standard'
                BEGIN
                    SELECT RAISE(ABORT, 'forced snapshot failure');
                END
                """
            )
            connection.commit()
            connection.close()

            with self.assertRaises(sqlite3.Error):
                save_snapshot(db_path, self.result, self.config)

            connection = sqlite3.connect(db_path)
            try:
                for table in (
                    "snapshots",
                    "layer_normalisations",
                    "sli_estimates",
                    "layer_estimates",
                    "sampling_recommendations",
                ):
                    count = connection.execute(
                        "SELECT COUNT(*) FROM %s" % table
                    ).fetchone()[0]
                    self.assertEqual(count, 0, table)
            finally:
                connection.close()

    def test_versions_can_be_read_and_compared_side_by_side(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "snapshots.sqlite3")
            first_run = save_snapshot(db_path, self.result, self.config)
            self.assertIsInstance(first_run, int)

            changed_config = json.loads(json.dumps(self.config))
            changed_config["config_version"] = "manual-v2"
            changed_config["layers"][1]["sampling_rate"] = 0.5
            result_v2 = estimate_dataset(
                self.rows,
                changed_config,
            )
            second_run = save_snapshot(db_path, result_v2, changed_config)
            self.assertGreater(second_run, first_run)

            old = read_snapshot(db_path, config_version="manual-v1")
            new = read_snapshot(db_path, config_version="manual-v2")
            self.assertEqual(old["config_version"], "manual-v1")
            self.assertEqual(new["config_version"], "manual-v2")

            comparison = compare_snapshots(db_path, "manual-v1", "manual-v2")
            self.assertEqual(len(comparison["side_by_side"]), 2)
            self.assertEqual(
                comparison["old"]["run_id"],
                first_run,
            )
            self.assertEqual(
                comparison["new"]["run_id"],
                second_run,
            )
            listed = list_snapshots(db_path)
            self.assertEqual(
                {item["config_version"] for item in listed},
                {"manual-v1", "manual-v2"},
            )

    def test_database_diagnostics_keep_layer_weights_and_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "snapshots.sqlite3")
            run_id = save_snapshot(db_path, self.result, self.config)
            view = diagnostics_view(db_path, run_id=run_id)

        cache = view["slis"]["cache_hit_rate"]
        self.assertEqual(cache["verdict"], "证据不足")
        self.assertEqual(cache["dominant_uncertainty_layer"], "standard")
        self.assertIn("还需约", cache["warning"])
        standard = next(
            layer for layer in cache["layers"] if layer["layer"] == "standard"
        )
        self.assertGreater(standard["normalised_layer_weight"], 0.5)
        self.assertEqual(standard["verdict_role"], "主导不确定性")
        self.assertEqual(standard["direction"], "向未越界")


if __name__ == "__main__":
    unittest.main()
