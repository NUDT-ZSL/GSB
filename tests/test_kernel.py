from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import random
import tempfile
import unittest

from sync_kernel.engine import verify_project
from sync_kernel.generator import generate_sample
from sync_kernel.incremental import (
    apply_patch_sequence,
    compare_event_rows,
    verify_incremental,
)


class KernelFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        files = generate_sample(cls.temp_dir.name, seed=20261130)
        cls.project = json.loads(Path(files["project"]).read_text(encoding="utf-8"))
        cls.telemetry = json.loads(Path(files["telemetry"]).read_text(encoding="utf-8"))
        cls.patches = json.loads(Path(files["patches"]).read_text(encoding="utf-8"))
        cls.report = verify_project(cls.project, cls.telemetry)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def trace_at(self, device_id: str, logical_time_ms: int) -> dict:
        rows = self.report["lock_traces"][device_id]["rows"]
        return next(row for row in rows if row["logical_time_ms"] == logical_time_ms)

    def trigger(self, event_id: str, device_id: str) -> dict:
        return next(
            row
            for row in self.report["trigger_offsets"]
            if row["event_id"] == event_id and row["device_id"] == device_id
        )


class NormalizationTests(KernelFixture):
    def test_rejections_are_isolated_and_explained(self) -> None:
        self.assertEqual(self.report["summary"]["accepted_devices"], 8)
        rejected = {
            item["device_id"]: item
            for item in self.report["normalization"]["rejected"]
        }
        self.assertEqual(
            rejected["legacy-video"]["reasons"][0]["code"],
            "UNSUPPORTED_TIMECODE_FORMAT",
        )
        self.assertEqual(
            rejected["unconfigured-audio"]["reasons"][0]["code"],
            "MISSING_OR_INVALID_LOCK_TIMEOUT",
        )
        self.assertIn(
            "snd-b",
            self.report["normalization"]["field_provenance"],
        )

    def test_drop_and_non_drop_devices_are_normalized(self) -> None:
        devices = {
            device["device_id"]: device
            for device in self.report["normalized_project"]["normalized_devices"]
        }
        self.assertTrue(devices["vid-a"]["timecode_format"]["drop_frame"])
        self.assertFalse(devices["snd-b"]["timecode_format"]["drop_frame"])
        self.assertEqual(devices["lx-a"]["internal_format"]["marker"], "30")

    def test_event_ms_fallback_is_not_quantized_to_a_frame(self) -> None:
        project = deepcopy(self.project)
        event = next(item for item in project["events"] if item["event_id"] == "E02")
        event.pop("at_timecode")
        event["at_ms"] = 5481
        report = verify_project(project, self.telemetry)
        row = next(
            item
            for item in report["trigger_offsets"]
            if item["event_id"] == "E02" and item["device_id"] == "lx-a"
        )
        self.assertEqual(row["expected_ms"], 5481.0)


class LockStateTests(KernelFixture):
    def test_short_timeout_loses_lock_and_relocks(self) -> None:
        self.assertEqual(self.trace_at("lx-a", 6200)["state"], "UNLOCKED")
        self.assertEqual(
            self.trace_at("lx-a", 6200)["reason_code"],
            "LOCK_TIMEOUT_EXCEEDED",
        )
        self.assertEqual(self.trace_at("lx-a", 6750)["state"], "RELOCKED")

    def test_timeout_longer_than_gap_holds_with_drift(self) -> None:
        row = self.trace_at("lx-b", 6500)
        self.assertEqual(row["state"], "LOCKED")
        self.assertEqual(row["reason_code"], "HOLDOVER_WITHIN_TIMEOUT")
        self.assertGreater(row["clock_drift_ms"], 0)
        self.assertLess(abs(row["clock_drift_ms"]), 100)

    def test_no_holdover_is_not_locked_by_heartbeat(self) -> None:
        row = self.trace_at("vid-a", 6000)
        self.assertEqual(row["state"], "UNLOCKED")
        self.assertEqual(row["reason_code"], "CONSOLE_REPORTED_UNLOCKED")
        self.assertEqual(row["time_since_last_valid_ms"], 250)

    def test_false_locked_report_is_detected(self) -> None:
        row = self.trace_at("rig-a", 6500)
        self.assertEqual(row["state"], "UNLOCKED")
        self.assertTrue(row["reported_lock_conflict"])
        self.assertEqual(row["reported_lock"], "locked")


class TriggerAndRiskTests(KernelFixture):
    def test_trigger_offsets_and_missing_reports(self) -> None:
        self.assertEqual(self.trigger("E03", "lx-b")["offset_ms"], 68.0)
        self.assertFalse(self.trigger("E03", "lx-b")["within_tolerance"])
        self.assertEqual(self.trigger("E03", "lx-a")["status"], "missing")
        self.assertEqual(self.trigger("E04", "vid-b")["offset_ms"], 220.0)

    def test_reason_categories(self) -> None:
        self.assertEqual(
            self.trigger("E03", "rig-a")["reason_code"],
            "UNPERCEIVED_LOCK_LOSS",
        )
        self.assertEqual(
            self.trigger("E06", "vid-b")["reason_code"],
            "DEGRADATION_CONTINUATION_MISMATCH",
        )
        self.assertEqual(
            self.trigger("E04", "vid-b")["reason_code"],
            "OVER_TOLERANCE_OFFSET",
        )

    def test_risks_are_severity_sorted_and_located(self) -> None:
        risks = self.report["risks"]["items"]
        self.assertGreater(len(risks), 0)
        self.assertEqual(risks[0]["severity"], "critical")
        self.assertEqual(risks[1]["attribution"], "UNPERCEIVED_LOCK_LOSS")
        self.assertEqual(
            {risk["attribution"] for risk in risks},
            {
                "UNPERCEIVED_LOCK_LOSS",
                "OVER_TOLERANCE_OFFSET",
                "DEGRADATION_CONTINUATION_MISMATCH",
            },
        )

    def test_degradation_has_unique_continuations(self) -> None:
        records = self.report["degradation"]["records"]
        self.assertEqual(len(records), 12)
        self.assertEqual(self.report["degradation"]["duplicate_continuations"], 0)
        keys = {(record["group_id"], record["anomaly_id"]) for record in records}
        self.assertEqual(len(keys), len(records))


class ReplayAndIncrementalTests(KernelFixture):
    def test_telemetry_shuffle_is_summary_and_trace_stable(self) -> None:
        reordered = deepcopy(self.telemetry)
        random.Random(8).shuffle(reordered["reports"])
        random.Random(9).shuffle(reordered["triggers"])
        project = deepcopy(self.project)
        random.Random(10).shuffle(project["master"]["stream"])
        replay = verify_project(project, reordered)
        self.assertEqual(
            json.dumps(self.report["summary"], sort_keys=True),
            json.dumps(replay["summary"], sort_keys=True),
        )
        self.assertEqual(
            json.dumps(self.report["lock_traces"], sort_keys=True),
            json.dumps(replay["lock_traces"], sort_keys=True),
        )

    def test_replayed_reports_do_not_double_count(self) -> None:
        duplicated = deepcopy(self.telemetry)
        duplicated["reports"] = duplicated["reports"] + deepcopy(
            duplicated["reports"][:12]
        )
        duplicated["triggers"] = duplicated["triggers"] + deepcopy(
            duplicated["triggers"][:3]
        )
        replay = verify_project(self.project, duplicated)
        self.assertEqual(
            self.report["summary"]["reports"]["observations"],
            replay["summary"]["reports"]["observations"],
        )
        self.assertEqual(
            self.report["summary"]["reports"]["triggers"],
            replay["summary"]["reports"]["triggers"],
        )

    def test_incremental_closure_and_full_comparison(self) -> None:
        result = verify_incremental(
            self.project,
            self.telemetry,
            self.report,
            self.patches,
        )
        self.assertEqual(
            result["dependency_closure"]["affected_windows"],
            ["W2", "W3", "W4", "W5"],
        )
        self.assertNotIn("W1", result["dependency_closure"]["affected_windows"])
        self.assertTrue(result["comparison"]["consistent"])
        self.assertIsNone(result["comparison"]["first_divergence"])
        self.assertEqual(result["recomputed"]["event_device_pairs"], 48)

    def test_patch_sequence_arrival_order_is_irrelevant(self) -> None:
        forward = apply_patch_sequence(self.project, self.patches["patches"])
        reverse = apply_patch_sequence(
            self.project, list(reversed(deepcopy(self.patches["patches"])))
        )
        forward_incremental = verify_incremental(
            self.project, self.telemetry, self.report, self.patches
        )
        reverse_incremental = verify_incremental(
            self.project,
            self.telemetry,
            self.report,
            list(reversed(deepcopy(self.patches["patches"]))),
        )
        forward.pop("_applied_patch_metadata", None)
        reverse.pop("_applied_patch_metadata", None)
        self.assertEqual(
            json.dumps(forward, sort_keys=True),
            json.dumps(reverse, sort_keys=True),
        )
        self.assertEqual(
            json.dumps(forward_incremental["updated_summary"], sort_keys=True),
            json.dumps(reverse_incremental["updated_summary"], sort_keys=True),
        )

    def test_first_divergence_locator(self) -> None:
        patched = apply_patch_sequence(self.project, self.patches)
        patched.pop("_applied_patch_metadata", None)
        full = verify_project(patched, self.telemetry)
        tampered = deepcopy(full["trigger_offsets"])
        target = tampered[2]
        target["offset_ms"] = round(float(target["offset_ms"] or 0) + 500, 3)
        comparison = compare_event_rows(tampered, full["trigger_offsets"])
        self.assertFalse(comparison["consistent"])
        divergence = comparison["first_divergence"]
        self.assertEqual(divergence["event_id"], target["event_id"])
        self.assertEqual(divergence["device_id"], target["device_id"])
        self.assertEqual(divergence["field"], "offset_ms")


if __name__ == "__main__":
    unittest.main()
