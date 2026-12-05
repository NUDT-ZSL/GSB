"""归因内核验收测试：恒等式、瓶颈归属、证据、复算与确定性。"""

import ast
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from attribution.parser import (
    build_step_index,
    parse_events,
)
from attribution.persistence import ReportStore
from attribution.pipeline import diff_reports, run_attribution
from tools import generate_samples

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
SCENARIOS = generate_samples.SCENARIOS
SEED = 20261206


def _paths(scenario: str) -> dict[str, Path]:
    base = SAMPLES / scenario
    return {
        "events": base / "events.jsonl",
        "quotas": base / "quotas.jsonl",
        "specs": base / "device_specs.jsonl",
    }


def _run(scenario: str) -> dict:
    paths = _paths(scenario)
    return run_attribution(
        paths["events"],
        paths["quotas"],
        paths["specs"],
        batch_id=f"batch-{scenario}",
    )


class ThreeWaySplitTests(unittest.TestCase):
    def test_sum_identity_for_every_device_step(self) -> None:
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                report = _run(scenario)
                invalid_ids = {
                    (
                        item["group_id"],
                        item["step_id"],
                        item["device_id"],
                    )
                    for item in report["device_step_breakdowns"]
                    if not item["sum_check_ok"]
                }
                if scenario == "contradiction":
                    self.assertEqual(
                        invalid_ids,
                        {
                            ("pg-b", "step-02", "pg-b-d00"),
                            ("pg-b", "step-03", "pg-b-d00"),
                        },
                    )
                else:
                    self.assertEqual(invalid_ids, set())

                for item in report["device_step_breakdowns"]:
                    if not item["sum_check_ok"]:
                        continue
                    total = (
                        item["compute_sec"]
                        + item["comm_sec"]
                        + item["idle_sec"]
                    )
                    self.assertAlmostEqual(
                        total, item["total_sec"], places=6
                    )

    def test_step_window_covers_every_event(self) -> None:
        report = _run("baseline")
        paths = _paths("baseline")
        events = parse_events(paths["events"])
        windows = {
            (item["group_id"], item["step_id"]): item
            for item in report["step_windows"]
        }
        for event in events:
            window = windows[(event.group_id, event.step_id)]
            self.assertGreaterEqual(event.start, window["start"])
            self.assertLessEqual(event.end, window["end"])

    def test_parser_indexes_by_step_and_validates(self) -> None:
        events = parse_events(_paths("contradiction")["events"])
        index, groups, devices = build_step_index(events)
        self.assertIn(("pg-b", "step-02"), index)
        self.assertEqual(groups["pg-a"], {f"step-{i:02d}" for i in range(8)})
        self.assertEqual(len(devices["pg-a"]), 4)


class BottleneckAttributionTests(unittest.TestCase):
    def test_compute_tail_attribution_and_preempt_evidence(self) -> None:
        report = _run("compute_tail")
        self.assertEqual(
            [item["object_id"] for item in report["bottleneck_ranking"]["by_device"]],
            ["pg-a-d01"],
        )
        device_entry = report["bottleneck_ranking"]["by_device"][0]
        self.assertEqual(device_entry["bottleneck_type"], "compute_tail")
        self.assertEqual(device_entry["score"], 3)
        self.assertEqual(
            [item["step_id"] for item in device_entry["evidence"]],
            ["step-02", "step-03", "step-04"],
        )
        suggestion = report["suggestions"][0]
        self.assertEqual(suggestion["action"], "preempt")
        self.assertEqual(suggestion["object_id"], "pg-a-d01")
        self.assertTrue(suggestion["evidence"][0]["evidence_events"])

    def test_comm_spike_attribution_and_hotspot_window(self) -> None:
        report = _run("comm_spike")
        device_entry = report["bottleneck_ranking"]["by_device"][0]
        self.assertEqual(device_entry["object_id"], "pg-a-d02")
        self.assertEqual(device_entry["bottleneck_type"], "comm_spike")

        group_entry = report["bottleneck_ranking"]["by_group"][0]
        self.assertEqual(group_entry["object_id"], "pg-a")
        self.assertEqual(group_entry["bottleneck_type"], "comm_hotspot")

        window = report["comm_hotspot_windows"][0]
        self.assertEqual(window["group_id"], "pg-a")
        self.assertEqual(window["window_start_step"], "step-03")
        self.assertEqual(window["window_end_step"], "step-04")
        self.assertTrue(window["evidence"][0]["comm_events"])

        actions = {
            (item["scope"], item["object_id"]): item["action"]
            for item in report["suggestions"]
        }
        self.assertEqual(actions[("device", "pg-a-d02")], "comm_optimize")
        self.assertEqual(actions[("group", "pg-a")], "comm_optimize")

    def test_quota_boundary_exact_and_over_limit(self) -> None:
        report = _run("quota_boundary")
        by_group = {
            item["group_id"]: item for item in report["quota_violations"]
        }
        self.assertEqual(by_group["pg-a"]["status"], "at_limit")
        self.assertEqual(by_group["pg-a"]["recommended_action"], "preempt")
        self.assertEqual(by_group["pg-a"]["target_device_quota"], 3)
        self.assertEqual(by_group["pg-b"]["status"], "over_limit")
        self.assertEqual(
            by_group["pg-b"]["recommended_action"], "scale_down"
        )
        self.assertEqual(by_group["pg-b"]["target_device_quota"], 4)
        self.assertEqual(by_group["pg-a"]["evidence"][0]["device_quota"], 4)

        ranking = {
            item["object_id"]: item
            for item in report["bottleneck_ranking"]["by_group"]
        }
        self.assertEqual(
            ranking["pg-a"]["bottleneck_type"], "quota_contention"
        )
        self.assertEqual(
            ranking["pg-b"]["bottleneck_type"], "quota_over_limit"
        )

    def test_contradictions_keep_raw_evidence(self) -> None:
        report = _run("contradiction")
        codes = {item["code"] for item in report["contradictions"]}
        self.assertEqual(
            codes,
            {
                "overlapping_intervals",
                "comm_before_compute",
                "sum_mismatch",
            },
        )
        for item in report["contradictions"]:
            self.assertTrue(item["evidence"])
            self.assertTrue(item["event_ids"])

    def test_suggestion_coverage_invariant(self) -> None:
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                report = _run(scenario)
                marked = {
                    ("device", item["object_id"])
                    for item in report["bottleneck_ranking"]["by_device"]
                } | {
                    ("group", item["object_id"])
                    for item in report["bottleneck_ranking"]["by_group"]
                }
                covered = {
                    (item["scope"], item["object_id"])
                    for item in report["suggestions"]
                }
                self.assertEqual(marked, covered)


class TieBreakAndReplayTests(unittest.TestCase):
    def test_device_lexicographic_tie_break(self) -> None:
        rows: list[dict] = []
        event_counter = 0
        for step_index in range(2):
            step_origin = step_index * 2.0
            for device_id, compute, comm in (
                ("pg-z-d00", 2.0, 0.3),
                ("pg-a-d00", 2.0, 0.3),
                ("pg-m-d00", 0.8, 1.45),
                ("pg-n-d00", 0.8, 1.45),
                ("pg-o-d00", 0.8, 1.45),
                ("pg-p-d00", 0.8, 1.45),
            ):
                launch_offset = 0.05
                start = round(step_origin + launch_offset, 6)
                end = round(start + compute, 6)
                comm_start = round(end + 0.02, 6)
                comm_end = round(comm_start + comm, 6)
                for event_type, begin, finish in (
                    ("compute", start, end),
                    ("communication", comm_start, comm_end),
                ):
                    event_counter += 1
                    rows.append(
                        {
                            "batch_id": "batch-tie",
                            "device_id": device_id,
                            "duration": round(finish - begin, 6),
                            "end": finish,
                            "event_id": f"EVT-{event_counter:06d}",
                            "event_type": event_type,
                            "group_id": "pg-tie",
                            "start": begin,
                            "step_id": f"step-{step_index:02d}",
                        }
                    )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            events_file = tmp_path / "events.jsonl"
            events_file.write_text(
                "".join(
                    json.dumps(row, sort_keys=True) + "\n" for row in rows
                ),
                encoding="utf-8",
            )
            quotas_file = tmp_path / "quotas.jsonl"
            quotas_file.write_text(
                json.dumps(
                    {
                        "batch_id": "batch-tie",
                        "device_quota": 2,
                        "group_id": "pg-tie",
                        "quota_threshold": 4,
                    },
                    sort_keys=True,
                )
                + "\n",
                encoding="utf-8",
            )
            specs_file = tmp_path / "specs.jsonl"
            specs_file.write_text("", encoding="utf-8")
            report = run_attribution(
                events_file,
                quotas_file,
                specs_file,
                batch_id="batch-tie",
            )
            ranked = [
                item["object_id"]
                for item in report["bottleneck_ranking"]["by_device"]
            ]
            self.assertEqual(ranked, ["pg-a-d00", "pg-z-d00"])

    def test_lexicographic_tie_break(self) -> None:
        report = _run("quota_boundary")
        group_ids = [
            item["object_id"]
            for item in report["bottleneck_ranking"]["by_group"]
        ]
        self.assertEqual(group_ids, ["pg-a", "pg-b"])

    def test_replay_is_stable_per_step(self) -> None:
        paths = _paths("comm_spike")
        first = run_attribution(
            paths["events"], paths["quotas"], paths["specs"], "batch-x"
        )
        second = run_attribution(
            paths["events"], paths["quotas"], paths["specs"], "batch-x"
        )
        result = diff_reports(first, second)
        self.assertTrue(result["identical"])
        self.assertEqual(result["difference_count"], 0)

    def test_persistence_roundtrip_and_index(self) -> None:
        report = _run("baseline")
        with tempfile.TemporaryDirectory() as tmp:
            store = ReportStore(tmp)
            store.save(report)
            loaded = store.load("batch-baseline")
            self.assertEqual(
                loaded["device_step_breakdowns"],
                report["device_step_breakdowns"],
            )
            self.assertEqual(
                store.list_batches()[0]["batch_id"], "batch-baseline"
            )


class DeterminismTests(unittest.TestCase):
    def test_generator_output_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            generate_samples.generate_scenario(
                "compute_tail", Path(first_dir), SEED
            )
            generate_samples.generate_scenario(
                "compute_tail", Path(second_dir), SEED
            )
            for name in ("events.jsonl", "quotas.jsonl", "device_specs.jsonl"):
                first_bytes = (
                    Path(first_dir) / "compute_tail" / name
                ).read_bytes()
                second_bytes = (
                    Path(second_dir) / "compute_tail" / name
                ).read_bytes()
                self.assertEqual(
                    hashlib.sha256(first_bytes).digest(),
                    hashlib.sha256(second_bytes).digest(),
                )

    def test_generator_does_not_import_attribution(self) -> None:
        source = (ROOT / "tools" / "generate_samples.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            self.assertFalse(
                any(name.startswith("attribution") for name in names)
            )

    def test_committed_samples_match_generator(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for scenario in SCENARIOS:
                generate_samples.generate_scenario(
                    scenario, Path(tmp), SEED
                )
                for name in (
                    "events.jsonl",
                    "quotas.jsonl",
                    "device_specs.jsonl",
                ):
                    expected = (SAMPLES / scenario / name).read_bytes()
                    actual = (Path(tmp) / scenario / name).read_bytes()
                    self.assertEqual(expected, actual, (scenario, name))


if __name__ == "__main__":
    unittest.main()
