"""引擎与裁决内核的边界构成测试。"""

from __future__ import annotations

import csv
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bus_adjudicator.adjudicator import run_audit, run_simulation
from bus_adjudicator.db import open_db
from bus_adjudicator.generate import ScenarioConfig, generate_scenario
from bus_adjudicator.model import (
    F_CONFIG,
    F_GROUPS,
    F_MESSAGES,
    GROUPS_HEADER,
    MESSAGES_HEADER,
    CATEGORY_NAME,
    CATEGORY_REVIEW,
    CATEGORY_UPDATE,
    CATEGORY_ARCHIVE,
)
from bus_adjudicator.verify import verify_run


def _write_minimal(base: str, messages: list[tuple], groups: list[tuple],
                   slots: int, config_extra: dict | None = None) -> None:
    os.makedirs(base, exist_ok=True)
    with open(f"{base}/{F_GROUPS}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(GROUPS_HEADER)
        for gid, weight, tier in groups:
            writer.writerow([gid, weight, tier])
    with open(f"{base}/{F_MESSAGES}", "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(MESSAGES_HEADER)
        for mid, category, gid, priority, tick, payload in messages:
            writer.writerow([mid, CATEGORY_NAME[category], gid, priority,
                             tick, payload])
    config = {
        "slots": slots,
        "seed": 42,
        "service_min": 1,
        "service_max": 3,
        "fail_rate": 0.0,
        "preempt_prob": 0.0,
    }
    if config_extra:
        config.update(config_extra)
    with open(f"{base}/{F_CONFIG}", "w") as fh:
        json.dump(config, fh)
    # 可选文件占位
    for name in ("config_events.csv", "preemption_decl.csv",
                 "requeue_decl.csv", "delivery_events.csv"):
        path = f"{base}/{name}"
        if not os.path.exists(path):
            with open(path, "w") as fh:
                fh.write("")


class BoundaryTests(unittest.TestCase):
    def test_single_message(self):
        base = ".work/unit/single/input"
        out = ".work/unit/single/output"
        _write_minimal(
            base,
            [("M0000001", CATEGORY_REVIEW, 0, 3, 0, 1024)],
            [(0, 1, "T1_LOW"), (1, 2, "T2_MID")],
            slots=4,
        )
        verdict = run_simulation(base, out)
        self.assertTrue(verdict["passed"], verdict)
        result = verify_run(base, out)
        self.assertTrue(result["passed"])

    def test_single_group_owns_all_slots(self):
        base = ".work/unit/solgroup/input"
        out = ".work/unit/solgroup/output"
        messages = [
            (f"M{i + 1:07d}", CATEGORY_ARCHIVE, 0,
             (i % 3) + 1, i % 5, 512)
            for i in range(200)
        ]
        _write_minimal(
            base, messages,
            [(0, 5, "T2_MID"), (1, 3, "T2_MID"), (2, 2, "T1_LOW")],
            slots=8,
            config_extra={"preempt_prob": 0.9},
        )
        verdict = run_simulation(base, out)
        self.assertTrue(verdict["passed"], verdict)
        self.assertTrue(verify_run(base, out)["passed"])

    def test_preemption_at_completion_boundary(self):
        # 高优先级消息恰好在低优先级消息完成的同一逻辑时刻到达
        base = ".work/unit/boundary/input"
        out = ".work/unit/boundary/output"
        messages = [
            ("M0000001", CATEGORY_ARCHIVE, 0, 1, 0, 512),
            ("M0000002", CATEGORY_ARCHIVE, 1, 1, 0, 512),
            ("M0000003", CATEGORY_UPDATE, 2, 3, 2, 512),
            ("M0000004", CATEGORY_REVIEW, 3, 3, 2, 512),
        ]
        _write_minimal(
            base, messages,
            [(g, 2, "T2_MID") for g in range(4)],
            slots=2,
            config_extra={"service_min": 2, "service_max": 2,
                          "preempt_prob": 1.0, "fail_rate": 0.0},
        )
        verdict = run_simulation(base, out)
        self.assertTrue(verdict["passed"], verdict)
        conn = open_db(f"{out}/adjudication.sqlite")
        states = dict(conn.execute(
            "SELECT message_id, final_state FROM message_trace"
        ).fetchall())
        self.assertTrue(all(v == "DELIVERED" for v in states.values()))
        conn.close()

    def test_audit_detects_duplicate_and_missing(self):
        base = ".work/unit/fault/input"
        out = ".work/unit/fault/output"
        _write_minimal(
            base,
            [("M0000001", CATEGORY_REVIEW, 0, 3, 0, 256),
             ("M0000002", CATEGORY_UPDATE, 1, 2, 0, 256)],
            [(0, 1, "T1_LOW"), (1, 1, "T1_LOW")],
            slots=2,
        )
        run_simulation(base, out)
        # 故障注入：复制一条成功投递记录，并删除另一条
        delivery_path = f"{base}/delivery_events.csv"
        with open(delivery_path) as fh:
            rows = list(csv.reader(fh))
        header, data_rows = rows[0], rows[1:]
        delivered = [r for r in data_rows if r[4] == "DELIVERED"]
        duplicated = delivered + [delivered[0]]
        duplicated = [r for r in duplicated if r[2] != delivered[1][2]]
        with open(delivery_path, "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(header)
            writer.writerows(duplicated)
        verdict = run_audit(base, ".work/unit/fault/audit")
        self.assertFalse(verdict["passed"])
        fault_conn = open_db(".work/unit/fault/audit/adjudication.sqlite")
        codes = {
            row[0] for row in fault_conn.execute(
                "SELECT DISTINCT code FROM findings"
            ).fetchall()
        }
        fault_conn.close()
        self.assertIn("DUPLICATE_DELIVERY", codes)
        self.assertIn("MISSING_DELIVERY_RECORD", codes)


class ScenarioTests(unittest.TestCase):
    def test_medium_smoke(self):
        cfg = ScenarioConfig(n_messages=80_000, n_groups=8, slots=16,
                             seed=7, preempt_prob=0.8)
        in_dir = ".work/unit/medium/input"
        out_dir = ".work/unit/medium/output"
        generate_scenario(in_dir, cfg)
        verdict = run_simulation(in_dir, out_dir)
        self.assertTrue(verdict["passed"], verdict)
        self.assertTrue(verify_run(in_dir, out_dir)["passed"])

    def test_burst_scenario(self):
        cfg = ScenarioConfig(n_messages=80_000, n_groups=12, slots=12,
                             seed=11, burst_fraction=0.6,
                             burst_multiplier=5, preempt_prob=0.8,
                             heavy_group=3, heavy_multiplier=16)
        in_dir = ".work/unit/burst/input"
        out_dir = ".work/unit/burst/output"
        generate_scenario(in_dir, cfg)
        verdict = run_simulation(in_dir, out_dir)
        self.assertTrue(verdict["passed"], verdict)
        self.assertTrue(verify_run(in_dir, out_dir)["passed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
