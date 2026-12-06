"""Standard-library tests for generator, loader, attribution, and CLI."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from dist_growth.analysis import AnalysisOptions, analyze_files, analyze_payloads
from dist_growth.generator import generate_bundle
from dist_growth.loader import load_payloads


ROOT = Path(__file__).resolve().parents[1]


def _linear_records(
    instance_id: str,
    role: str,
    metric: str,
    slope_per_second: float,
    *,
    base: int = 1000,
    sample_count: int = 6,
    interval: int = 60,
) -> list[dict[str, object]]:
    rows = []
    for index in range(sample_count):
        value = int(round(base + slope_per_second * interval * index))
        rows.append(
            {
                "instance_id": instance_id,
                "role": role,
                "metric": metric,
                "timestamp": index * interval,
                "value": value,
            }
        )
    return rows


def _three_instance_payload(
    *,
    threshold: float,
    events: list[dict[str, object]] | None = None,
    options: dict[str, object] | None = None,
) -> tuple[dict, dict, dict, dict]:
    telemetry = []
    for instance_id, slope in (("edge-a", 1.0), ("edge-b", 2.0), ("edge-c", 4.0)):
        telemetry.extend(
            _linear_records(instance_id, "edge", "memory", slope)
        )
        telemetry.extend(
            _linear_records(instance_id, "edge", "connections", 0.0, base=100)
        )
    roles = {
        "roles": [
            {
                "role": "edge",
                "instances": ["edge-a", "edge-b", "edge-c"],
                "quotas": {"memory": 100000, "connections": 10000},
                "deviation_threshold": threshold,
            }
        ]
    }
    telemetry_payload = {"records": telemetry}
    events_payload = {"events": events or []}
    truth = {
        "interval_seconds": 60,
        "known_growth": [],
        "normal_warmup": [],
        "expected_anomalies": [],
    }
    config = {
        "quantile": 0.75,
        "window_size": 5,
        "growth_threshold_ratio": 0.01,
        "event_pre_window_seconds": 100,
        "mad_scale": 1.4826,
    }
    config.update(options or {})
    return telemetry_payload, events_payload, roles, config


class GeneratorAndTruthTests(unittest.TestCase):
    def test_same_seed_is_byte_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            generate_bundle(20261207, first)
            generate_bundle(20261207, second)
            names = ("telemetry.json", "events.json", "roles.json", "truth.json")
            for name in names:
                left = Path(first, name).read_bytes()
                right = Path(second, name).read_bytes()
                self.assertEqual(
                    hashlib.sha256(left).hexdigest(),
                    hashlib.sha256(right).hexdigest(),
                    name,
                )

    def test_generated_truth_passes_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            generate_bundle(987654321, directory)
            report = analyze_files(
                Path(directory, "telemetry.json"),
                Path(directory, "events.json"),
                Path(directory, "roles.json"),
                truth_path=Path(directory, "truth.json"),
            )
        self.assertTrue(report["summary"]["valid_load"])
        self.assertTrue(report["truth_validation"]["all_passed"])
        self.assertEqual(report["summary"]["anomaly_instance_count"], 3)
        self.assertEqual(report["summary"]["metric_anomaly_count"], 4)
        self.assertEqual(
            sorted(
                anomaly["instance_id"]
                for anomaly in report["anomalies"]
            ),
            ["cache-06", "edge-07", "reader-05"],
        )
        self.assertEqual(
            sorted(item["instance_id"] for item in report["isolated_growth"]),
            ["edge-07", "reader-05"],
        )
        for check in report["truth_validation"]["checks"]:
            self.assertLessEqual(check["slope_absolute_error"], 1e-7)
            self.assertLessEqual(
                abs(
                    check["predicted_exhaustion_time"]
                    - check["truth_exhaustion_time"]
                ),
                check["exhaustion_tolerance_seconds"],
            )

    def test_reordered_input_has_identical_stable_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            generate_bundle(20261207, directory)
            telemetry = json.loads(
                Path(directory, "telemetry.json").read_text(encoding="utf-8")
            )
            events = json.loads(
                Path(directory, "events.json").read_text(encoding="utf-8")
            )
            roles = json.loads(
                Path(directory, "roles.json").read_text(encoding="utf-8")
            )
            truth = json.loads(
                Path(directory, "truth.json").read_text(encoding="utf-8")
            )
        original = analyze_payloads(
            telemetry, events, roles, truth_payload=truth
        )
        telemetry["records"] = list(reversed(telemetry["records"]))
        events["events"] = list(reversed(events["events"]))
        roles["roles"] = list(reversed(roles["roles"]))
        reordered = analyze_payloads(
            telemetry, events, roles, truth_payload=truth
        )
        self.assertEqual(original["actions"], reordered["actions"])
        self.assertEqual(original["anomalies"], reordered["anomalies"])
        self.assertEqual(original["forecasts"], reordered["forecasts"])


class LoaderValidationTests(unittest.TestCase):
    def test_loader_reports_paths_and_context(self) -> None:
        roles = {
            "roles": [
                {
                    "role": "edge",
                    "instances": ["edge-1", "edge-2", "edge-3"],
                    "quotas": {"memory": 1000, "connections": 200},
                    "deviation_threshold": 3.0,
                }
            ]
        }
        telemetry = {
            "records": [
                {
                    "instance_id": "edge-1",
                    "role": "edge",
                    "metric": "memory",
                    "timestamp": 0,
                    "value": 10,
                },
                {
                    "instance_id": "edge-2",
                    "role": "edge",
                    "metric": "disk",
                    "timestamp": 0,
                    "value": 10,
                },
                {
                    "instance_id": "ghost",
                    "role": "edge",
                    "metric": "memory",
                    "timestamp": 0,
                    "value": 10,
                },
                {
                    "instance_id": "edge-3",
                    "role": "other",
                    "metric": "memory",
                    "timestamp": 0,
                    "value": 10,
                },
                {
                    "instance_id": "edge-1",
                    "role": "edge",
                    "metric": "memory",
                    "timestamp": 0,
                    "value": 11,
                },
                {
                    "instance_id": "edge-2",
                    "role": "edge",
                    "metric": "connections",
                    "timestamp": 60,
                    "value": 11,
                },
                {
                    "instance_id": "edge-2",
                    "role": "edge",
                    "metric": "connections",
                    "timestamp": 0,
                    "value": 10,
                },
            ]
        }
        events = {
            "events": [
                {
                    "event_id": "bad-type",
                    "event_type": "unknown",
                    "logical_time": 0,
                    "instances": ["edge-2"],
                }
            ]
        }
        load = load_payloads(telemetry, events, roles)
        codes = {issue.code for issue in load.errors}
        self.assertIn("invalid_metric", codes)
        self.assertIn("unknown_instance", codes)
        self.assertIn("role_conflict", codes)
        self.assertIn("duplicate_timestamp", codes)
        self.assertIn("unsupported_event_type", codes)
        paths = {issue.path for issue in load.errors}
        self.assertIn("telemetry[1].metric", paths)
        self.assertIn("telemetry[2].instance_id", paths)
        self.assertIn("telemetry[3].role", paths)
        self.assertIn("telemetry[4].timestamp", paths)
        # The surviving connections series is sorted by timestamp even though
        # the input rows were not monotonic.
        series = next(
            item
            for item in load.series
            if item.instance_id == "edge-2" and item.metric == "connections"
        )
        self.assertEqual([point.timestamp for point in series.points], [0, 60])

    def test_role_quota_error_contains_role_and_instance_context(self) -> None:
        roles = {
            "roles": [
                {
                    "role": "edge",
                    "instances": ["edge-1"],
                    "quotas": {"memory": -1, "connections": 50},
                    "deviation_threshold": 3.0,
                }
            ]
        }
        telemetry = {
            "records": [
                {
                    "instance_id": "edge-1",
                    "role": "edge",
                    "metric": "memory",
                    "timestamp": 0,
                    "value": 10,
                }
            ]
        }
        load = load_payloads(telemetry, {"events": []}, roles)
        quota_error = next(
            issue for issue in load.errors if issue.code == "invalid_quota"
        )
        self.assertEqual(quota_error.path, "roles[0].quotas.memory")
        self.assertEqual(quota_error.role, "edge")


class AttributionTests(unittest.TestCase):
    def test_deviation_threshold_is_strict(self) -> None:
        below_telemetry, below_events, below_roles, below_config = _three_instance_payload(
            threshold=1.35
        )
        below = analyze_payloads(
            below_telemetry,
            below_events,
            below_roles,
            config=below_config,
        )
        self.assertEqual(below["anomalies"], [])

        above_telemetry, above_events, above_roles, above_config = _three_instance_payload(
            threshold=1.34
        )
        above = analyze_payloads(
            above_telemetry,
            above_events,
            above_roles,
            config=above_config,
        )
        self.assertEqual(
            [item["instance_id"] for item in above["anomalies"]], ["edge-c"]
        )
        metric = above["anomalies"][0]["affected_metrics"][0]
        self.assertAlmostEqual(metric["deviation_z"], 2.0 / 1.4826, places=9)
        self.assertEqual(
            metric["threshold_comparison"],
            "strictly greater than; equality is not anomalous",
        )

    def test_insufficient_same_role_sample_is_not_judged(self) -> None:
        telemetry = _linear_records("edge-a", "edge", "memory", 1.0)
        telemetry.extend(
            _linear_records("edge-b", "edge", "memory", 5.0)
        )
        roles = {
            "roles": [
                {
                    "role": "edge",
                    "instances": ["edge-a", "edge-b"],
                    "quotas": {"memory": 100000},
                    "deviation_threshold": 3.0,
                }
            ]
        }
        report = analyze_payloads(
            {"records": telemetry}, {"events": []}, roles
        )
        self.assertEqual(report["anomalies"], [])
        self.assertEqual(
            report["sample_insufficient"][0]["role"], "edge"
        )
        self.assertTrue(
            report["sample_insufficient"][0]["sample_insufficient"]
        )
        self.assertFalse(
            report["sample_insufficient"][0]["anomaly_decision_performed"]
        )

    def test_event_pre_window_boundary_is_inclusive(self) -> None:
        _, _, roles, config = _three_instance_payload(threshold=1.34)
        config["event_pre_window_seconds"] = 100
        for event_time, expected_linked in ((0 - 100, True), (0 - 101, False)):
            telemetry = _linear_records("edge-a", "edge", "memory", 1.0)
            telemetry.extend(
                _linear_records("edge-b", "edge", "memory", 2.0)
            )
            telemetry.extend(
                _linear_records("edge-c", "edge", "memory", 4.0)
            )
            telemetry.extend(
                _linear_records("edge-a", "edge", "connections", 0.0, base=100)
            )
            telemetry.extend(
                _linear_records("edge-b", "edge", "connections", 0.0, base=100)
            )
            telemetry.extend(
                _linear_records("edge-c", "edge", "connections", 0.0, base=100)
            )
            events = {
                "events": [
                    {
                        "event_id": "evt-boundary",
                        "event_type": "chapter_release",
                        "logical_time": event_time,
                        "instances": ["edge-c"],
                    }
                ]
            }
            report = analyze_payloads(
                {"records": telemetry}, events, roles, config=config
            )
            self.assertIs(bool(report["event_associations"]), expected_linked)
            self.assertIs(bool(report["isolated_growth"]), not expected_linked)

    def test_never_exhausted_context_metric_records_margin(self) -> None:
        telemetry, events, roles, config = _three_instance_payload(
            threshold=1.34
        )
        report = analyze_payloads(telemetry, events, roles, config=config)
        forecast = next(
            item
            for item in report["forecasts"]
            if item["instance_id"] == "edge-c"
        )
        connections = next(
            metric
            for metric in forecast["metrics"]
            if metric["metric"] == "connections"
        )
        self.assertEqual(connections["scope"], "instance_context")
        self.assertEqual(connections["status"], "never_exhausted")
        self.assertTrue(connections["never_exhausted"])
        self.assertEqual(connections["remaining_capacity"], 10000 - 100)
        self.assertEqual(
            forecast["context_never_exhausted_metrics"], ["connections"]
        )


class CliTests(unittest.TestCase):
    def test_default_cli_demo_writes_expected_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory, "data")
            report_dir = Path(directory, "reports")
            result = subprocess.run(
                [
                    sys.executable,
                    "main.py",
                    "demo",
                    "--data-dir",
                    str(data_dir),
                    "--report-dir",
                    str(report_dir),
                ],
                cwd=ROOT,
                check=False,
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            expected = {
                "report.json",
                "load_report.json",
                "slopes.json",
                "baselines.json",
                "anomalies.json",
                "event_associations.json",
                "forecasts.json",
                "actions.json",
                "truth_validation.json",
                "summary.txt",
            }
            self.assertTrue(expected.issubset({path.name for path in report_dir.iterdir()}))
            payload = json.loads(
                Path(report_dir, "report.json").read_text(encoding="utf-8")
            )
            self.assertTrue(payload["truth_validation"]["all_passed"])

