from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from adjudicator.engine import AdjudicationEngine
from adjudicator.io import load_from_documents, load_inputs, parse_config, parse_versions
from adjudicator.storage import SQLiteSink


VERSIONS = [
    {
        "version_id": "vOLD",
        "peak_memory_mib": 300,
        "init_ticks": 0,
        "aliases": ["Old", "old-model"],
    },
    {
        "version_id": "vNEW",
        "peak_memory_mib": 400,
        "init_ticks": 4,
        "aliases": ["New", "new-model"],
    },
    {
        "version_id": "vSTABLE",
        "peak_memory_mib": 180,
        "init_ticks": 2,
        "aliases": ["STABLE"],
    },
]


def make_requests(
    start: float,
    end: float,
    per_tick: int,
    *,
    prefix: str = "r",
    classes: int = 4,
) -> list[dict]:
    requests = []
    for tick in range(int(start), int(end)):
        for index in range(per_tick):
            requests.append(
                {
                    "request_id": f"{prefix}-{tick}-{index}",
                    "arrival_tick": tick,
                    "class_id": f"class-{index % classes}",
                    "video_duration": 30 + index,
                    "priority": index % 3,
                }
            )
    return requests


def run_engine(
    requests: list[dict],
    versions: list[dict],
    config: dict,
    *,
    run_id: str = "test-run",
) -> tuple[dict, dict, dict, Path]:
    loaded = load_from_documents(requests, versions, config)
    tempdir = Path(tempfile.mkdtemp(prefix="adjudicator-test-"))
    db_path = tempdir / "audit.sqlite3"
    sink = SQLiteSink(db_path, run_id)
    try:
        result = AdjudicationEngine(loaded).run(sink, run_id)
    finally:
        sink.close()
    return result.summary, result.invariants, loaded, db_path


class AdjudicatorTests(unittest.TestCase):
    def test_case_insensitive_alias_manifest(self) -> None:
        versions = parse_versions(VERSIONS)
        config = parse_config(
            {
                "memory_limit_mib": 800,
                "phases": [
                    {
                        "phase_id": "p0",
                        "start_tick": 0,
                        "end_tick": 10,
                        "target_ratios": {"OLD-MODEL": 1.0},
                    }
                ],
            },
            versions,
            max_tick=9,
        )
        self.assertEqual(config.phases[0].targets, {"vOLD": 1.0})

    def test_window_pins_opening_residency_and_quota_after_window(self) -> None:
        config = {
            "memory_limit_mib": 800,
            "initial_version": "vOLD",
            "phases": [
                {
                    "phase_id": "p0",
                    "start_tick": 0,
                    "end_tick": 10,
                    "target_ratios": {"vOLD": 1.0},
                },
                {
                    "phase_id": "p1",
                    "start_tick": 10,
                    "end_tick": 30,
                    "window_end": 14,
                    "target_ratios": {"vOLD": 0.5, "vNEW": 0.5},
                },
            ],
        }
        requests = make_requests(0, 30, 20)
        summary, invariants, _, db_path = run_engine(requests, VERSIONS, config)
        self.assertTrue(invariants["all_hard_invariants_ok"])
        self.assertEqual(summary["window_deflection_count"], 0)
        phase = next(item for item in summary["phases"] if item["phase_id"] == "p1")
        self.assertEqual(phase["window_request_count"], 80)
        self.assertLessEqual(phase["max_deviation_pp"], 2.0 + 1e-6)
        connection = sqlite3.connect(db_path)
        try:
            pinned = connection.execute(
                """
                SELECT COUNT(*) FROM requests
                 WHERE run_id = 'test-run' AND phase_id = 'p1'
                   AND in_switch_window = 1 AND record_version <> 'vOLD'
                """
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(pinned, 0)

    def test_memory_subset_records_what_was_abandoned(self) -> None:
        versions = [
            {"version_id": "vA", "peak_memory_mib": 300, "init_ticks": 0},
            {"version_id": "vB", "peak_memory_mib": 400, "init_ticks": 2},
        ]
        config = {
            "memory_limit_mib": 500,
            "initial_version": "vA",
            "phases": [
                {
                    "phase_id": "p0",
                    "start_tick": 0,
                    "end_tick": 8,
                    "target_ratios": {"vA": 1.0},
                },
                {
                    "phase_id": "p1",
                    "start_tick": 8,
                    "end_tick": 24,
                    "window_end": 10,
                    "target_ratios": {"vA": 0.4, "vB": 0.6},
                },
            ],
        }
        requests = make_requests(0, 24, 10)
        summary, invariants, _, db_path = run_engine(requests, versions, config)
        self.assertTrue(invariants["memory_over_limit_zero"])
        self.assertGreater(summary["memory_pressure_ticks"], 0)
        phase = next(item for item in summary["phases"] if item["phase_id"] == "p1")
        self.assertTrue(phase["flagged"])
        self.assertEqual(phase["kept_versions"], ["vB"])
        self.assertEqual(phase["dropped_target_versions"], ["vA"])
        self.assertIn("required_versions_cannot_co_reside", phase["flag_reasons"])
        connection = sqlite3.connect(db_path)
        try:
            decisions = connection.execute(
                "SELECT COUNT(*) FROM memory_decisions WHERE run_id = 'test-run'"
            ).fetchone()[0]
            over = connection.execute(
                "SELECT COUNT(*) FROM residency_ledger WHERE run_id = 'test-run' AND over_limit <> 0"
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertGreater(decisions, 0)
        self.assertEqual(over, 0)

    def test_rollback_reassigns_only_new_requests(self) -> None:
        config = {
            "memory_limit_mib": 800,
            "initial_version": "vOLD",
            "phases": [
                {
                    "phase_id": "p0",
                    "start_tick": 0,
                    "end_tick": 10,
                    "target_ratios": {"vOLD": 1.0},
                },
                {
                    "phase_id": "p1",
                    "start_tick": 10,
                    "end_tick": 40,
                    "window_end": 10,
                    "target_ratios": {"vNEW": 1.0},
                },
            ],
            "rollbacks": [
                {
                    "rollback_id": "rb-1",
                    "effective_tick": 20,
                    "target_version": "vOLD",
                    "source_versions": ["vNEW"],
                }
            ],
        }
        requests = make_requests(0, 40, 20)
        summary, invariants, _, db_path = run_engine(requests, VERSIONS, config)
        self.assertTrue(invariants["all_hard_invariants_ok"])
        self.assertEqual(summary["rollback_residual_count"], 0)
        connection = sqlite3.connect(db_path)
        try:
            after_wrong = connection.execute(
                """
                SELECT COUNT(*) FROM requests
                 WHERE run_id = 'test-run' AND arrival_tick >= 20
                   AND rollback_id = 'rb-1' AND record_version <> 'vOLD'
                """
            ).fetchone()[0]
            before_changed = connection.execute(
                """
                SELECT COUNT(*) FROM requests
                 WHERE run_id = 'test-run' AND arrival_tick < 20
                   AND record_version IS NOT score_version
                """
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(after_wrong, 0)
        self.assertEqual(before_changed, 0)

    def test_unknown_explicit_version_has_reason(self) -> None:
        config = {
            "memory_limit_mib": 800,
            "phases": [
                {
                    "phase_id": "p0",
                    "start_tick": 0,
                    "end_tick": 4,
                    "target_ratios": {"vOLD": 1.0},
                }
            ],
        }
        requests = [
            {
                "request_id": "bad-1",
                "arrival_tick": 1,
                "class_id": "c1",
                "video_duration": 10,
                "priority": 1,
                "version": "not-in-manifest",
            }
        ]
        summary, invariants, _, _ = run_engine(requests, VERSIONS, config)
        self.assertTrue(invariants["failure_reason_complete"])
        self.assertEqual(summary["failure_count"], 1)
        self.assertEqual(
            summary["failure_reason_counts"],
            {"unknown_requested_version": 1},
        )

    def test_chinese_csv_inputs_and_bundle(self) -> None:
        tempdir = Path(tempfile.mkdtemp(prefix="adjudicator-csv-"))
        requests_path = tempdir / "requests.csv"
        requests_path.write_text(
            "请求标识,逻辑到达时刻,班级,视频时长,优先级\n"
            "zh-1,1,一班,30,2\n"
            "zh-2,2,一班,35,1\n",
            encoding="utf-8",
        )
        versions_path = tempdir / "versions.csv"
        versions_path.write_text(
            "版本标识,单次评分峰值内存占用,初始化占用逻辑时刻数,版本别名\n"
            "旧模型,120,0,old;legacy\n"
            "新模型,180,2,new;candidate\n",
            encoding="utf-8",
        )
        config_path = tempdir / "config.json"
        config_path.write_text(
            json.dumps(
                {
                    "进程内存上限": "512 MiB",
                    "阶段": [
                        {
                            "阶段标识": "初期",
                            "起止逻辑时刻": [0, 2],
                            "目标比例": {"OLD": 1.0},
                        },
                        {
                            "阶段标识": "放量",
                            "起止逻辑时刻": [2, 6],
                            "切换窗口起止": [2, 4],
                            "目标比例": {"旧模型": 0.5, "NEW": 0.5},
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        loaded = load_inputs(requests_path, versions_path, config_path)
        self.assertEqual(loaded.requests[0].request_id, "zh-1")
        self.assertEqual(loaded.config.phases[0].start_tick, 0)
        self.assertEqual(loaded.config.phases[1].effective_window_end, 4)

        bundle = {
            "requests": [
                {
                    "request_id": "bundle-1",
                    "arrival_tick": 0,
                    "class_id": "c1",
                    "video_duration": 10,
                    "priority": 1,
                }
            ],
            "versions": VERSIONS,
            "config": {
                "memory_limit_mib": 800,
                "phases": [
                    {
                        "phase_id": "only",
                        "start_tick": 0,
                        "end_tick": 2,
                        "target_ratios": {"vOLD": 1.0},
                    }
                ],
            },
        }
        bundle_path = tempdir / "bundle.json"
        bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
        loaded_bundle = load_inputs(requests_path=bundle_path)
        self.assertEqual(len(loaded_bundle.requests), 1)
        self.assertEqual(loaded_bundle.versions[0].version_id, "vOLD")

    def test_high_rate_overlap_stress_keeps_invariants(self) -> None:
        # 20k requests, 5x baseline tight around two switch windows and a
        # rollback. The test remains small enough for routine local runs.
        config = {
            "memory_limit_mib": 800,
            "average_rate": 40,
            "initial_version": "vOLD",
            "phases": [
                {
                    "phase_id": "p0",
                    "start_tick": 0,
                    "end_tick": 20,
                    "target_ratios": {"vOLD": 1.0},
                },
                {
                    "phase_id": "p1",
                    "start_tick": 20,
                    "end_tick": 60,
                    "window_end": 24,
                    "target_ratios": {"vOLD": 0.75, "vNEW": 0.25},
                },
                {
                    "phase_id": "p2",
                    "start_tick": 60,
                    "end_tick": 100,
                    "window_end": 66,
                    "target_ratios": {"vOLD": 0.4, "vNEW": 0.6},
                },
                {
                    "phase_id": "p3",
                    "start_tick": 100,
                    "end_tick": 150,
                    "window_end": 104,
                    "target_ratios": {"vNEW": 0.8, "vSTABLE": 0.2},
                },
            ],
            "rollbacks": [
                {
                    "rollback_id": "rb-high",
                    "effective_tick": 82,
                    "target_version": "vOLD",
                    "source_versions": ["vNEW", "vSTABLE"],
                }
            ],
        }
        requests = []
        request_index = 0
        for tick in range(150):
            baseline = 40
            if 18 <= tick < 28 or 58 <= tick < 70 or 78 <= tick < 86:
                count = baseline * 5
            else:
                count = baseline
            for local in range(count):
                requests.append(
                    {
                        "request_id": f"h-{request_index}",
                        "arrival_tick": tick,
                        "class_id": f"c{local % 12}",
                        "video_duration": 20 + local % 100,
                        "priority": local % 4,
                    }
                )
                request_index += 1
        started = time.monotonic()
        summary, invariants, _, _ = run_engine(
            requests,
            VERSIONS,
            config,
            run_id="stress-run",
        )
        elapsed = time.monotonic() - started
        self.assertTrue(invariants["all_hard_invariants_ok"])
        self.assertEqual(summary["window_deflection_count"], 0)
        self.assertEqual(summary["rollback_residual_count"], 0)
        self.assertLess(elapsed, 30.0)
        self.assertIn("judgement", summary["rate_overlap"])
        for phase in summary["phases"]:
            if phase["max_deviation_pp"] > 2.0 + 1e-6:
                self.assertTrue(phase["flagged"])


if __name__ == "__main__":
    unittest.main()

