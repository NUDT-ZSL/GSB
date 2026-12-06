"""GSB 裁决内核验收测试（仅标准库 unittest）。

包含：
- 紧急度公式单调性与精确值；
- 匹配与三类业务拒绝 + 来源行号；
- 窗口容量、位点、延后与最高优先级插队位移（手工可算的最小场景）；
- 确认缺口两类划分、回执期限重算、去重归因与双来源主因时序；
- 订阅变更前后差异、同刻生效次序、旧排队规则快照保留；
- 固定种子生成器字节级可复现；
- 错误码以整数写入 result.json；
- 对工作区 data/sample 跑完整验收核对脚本。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from gsb_kernel.cli import main as cli_main  # noqa: E402
from gsb_kernel.generator import generate_sample  # noqa: E402
from gsb_kernel.model import AppConfig, Event, EventTypeSpec  # noqa: E402
from gsb_kernel.urgency import urgency_components  # noqa: E402
import acceptance_check  # noqa: E402


def write_scenario(base: Path, files: dict[str, str]) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return base


def run_cli(input_dir: Path, output_dir: Path, *extra: str) -> int:
    return cli_main(["run", "--input", str(input_dir), "--output", str(output_dir), *extra])


def load_account(output_dir: Path, name: str) -> dict:
    with open(output_dir / name, encoding="utf-8") as handle:
        return json.load(handle)


CATALOG_MIN = json.dumps(
    {
        "event_types": {
            "DEICE": {"name": "除冰保障", "base_weight": 100.0, "priority": 4, "preempt": True},
            "STAND_CLOSE": {"name": "机位关闭", "base_weight": 92.0, "priority": 4, "preempt": True},
            "NORMAL_STATUS": {"name": "普通状态", "base_weight": 8.0, "priority": 1},
            "GATE_STATUS": {"name": "机位状态", "base_weight": 18.0, "priority": 1},
            "BOARDING": {"name": "登机", "base_weight": 38.0, "priority": 2},
        },
        "stands": ["S1", "S2"],
        "flights": {"F1": {"release_time": 100}, "F2": {"release_time": 200}},
    },
    ensure_ascii=False,
)


def config_json(horizon: int = 20, ack: int = 10, origin: int = 0, cadence: int = 10) -> str:
    return json.dumps(
        {
            "seed": 7,
            "window_origin": origin,
            "cadence_minutes": cadence,
            "horizon_time": horizon,
            "ack_timeout_minutes": ack,
            "resend_max": 1,
            "urgency": {"approach_window_minutes": 120, "urgency_boost": 2.0},
        }
    )


def teams_json(teams: list[dict]) -> str:
    return json.dumps({"teams": teams}, ensure_ascii=False)


def jsonl(records: list[dict]) -> str:
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n"


class UrgencyTests(unittest.TestCase):
    def test_exact_score_and_monotonicity(self):
        spec = EventTypeSpec("DEICE", "除冰", 100.0, 4, True)
        config = AppConfig()
        event = Event("E", "F1", "S1", "DEICE", 5, "T", "f.jsonl", 1)
        comp = urgency_components(event, spec, 100, config)
        # distance=95 -> proximity=(120-95)/120=5/24 -> factor=17/12
        self.assertAlmostEqual(comp["urgency"], 100.0 * 17 / 12, places=5)
        self.assertEqual(comp["distance_minutes"], 95)

        scores = []
        for occur in range(-20, 121):  # 从远到近跨越放行时刻
            ev = Event("E", "F1", "S1", "NORMAL_STATUS", occur, "T", "f", 1)
            c = urgency_components(ev, EventTypeSpec("N", "普通", 8.0, 1, False), 100, config)
            scores.append(c["urgency"])
        self.assertTrue(all(scores[i] <= scores[i + 1] + 1e-9 for i in range(len(scores) - 1)))
        # 放行之后取最大因子 3.0
        late = urgency_components(
            Event("E", "F1", "S1", "NORMAL_STATUS", 120, "T", "f", 1),
            EventTypeSpec("N", "普通", 8.0, 1, False),
            100,
            config,
        )
        self.assertAlmostEqual(late["urgency"], 24.0, places=6)


class MatchingRejectionTests(unittest.TestCase):
    def test_rejections_with_line_numbers_and_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "scn"
            files = {
                "catalog.json": CATALOG_MIN,
                "config.json": config_json(),
                "teams.json": teams_json([{"team_id": "T1", "name": "一班", "capacity": 5}]),
                "subscriptions.jsonl": jsonl(
                    [{"rule_id": "R1", "team_id": "T1", "stands": ["S1"], "event_types": ["*"], "min_priority": 1}]
                ),
                "events.jsonl": jsonl(
                    [
                        {"event_id": "E-OK", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 5, "report_team": "T1"},
                        {"event_id": "E-BADST", "flight_id": "F1", "stand": "S9", "event_type": "NORMAL_STATUS", "occur_time": 6, "report_team": "T1"},
                        {"event_id": "E-BADTY", "flight_id": "F1", "stand": "S1", "event_type": "NOPE", "occur_time": 7, "report_team": "T1"},
                        {"event_id": "E-BADFL", "flight_id": "NOFLIGHT", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 8, "report_team": "T1"},
                    ]
                ),
            }
            write_scenario(base, files)
            out = Path(tmp) / "out"
            rc = run_cli(base, out)
            self.assertEqual(rc, 0)
            result = load_account(out, "result.json")
            self.assertEqual(result["error_code"], 0)
            rej = load_account(out, "rejections.json")
            by_id = {r["event_id"]: r for r in rej["rejections"]}
            self.assertEqual(set(by_id), {"E-BADST", "E-BADTY", "E-BADFL"})
            self.assertEqual(by_id["E-BADST"]["reason_code"], "UNKNOWN_STAND")
            self.assertEqual(by_id["E-BADTY"]["reason_code"], "UNKNOWN_EVENT_TYPE")
            self.assertEqual(by_id["E-BADFL"]["reason_code"], "UNKNOWN_FLIGHT")
            self.assertEqual([r["source_line"] for r in rej["rejections"]], [2, 3, 4])
            db = load_account(out, "delivery_batches.json")
            self.assertEqual([d["event_id"] for d in db["deliveries"]], ["E-OK"])
            self.assertEqual(db["deliveries"][0]["matched_rule_ids"], ["R1"])


class WindowPreemptTests(unittest.TestCase):
    def test_capacity_order_preemption_and_delay(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "scn"
            files = {
                "catalog.json": CATALOG_MIN,
                "config.json": config_json(horizon=20, ack=10),
                "teams.json": teams_json([{"team_id": "T1", "name": "除冰班", "capacity": 2, "ack_timeout_minutes": 10}]),
                "subscriptions.jsonl": jsonl(
                    [{"rule_id": "R1", "team_id": "T1", "stands": ["S1"], "event_types": ["*"], "min_priority": 1}]
                ),
                "events.jsonl": jsonl(
                    [
                        {"event_id": "E-A", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 2, "report_team": "T1"},
                        {"event_id": "E-B", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 2, "report_team": "T1"},
                        {"event_id": "E-C", "flight_id": "F1", "stand": "S1", "event_type": "DEICE", "occur_time": 5, "report_team": "T1"},
                    ]
                ),
                "receipts.jsonl": jsonl(
                    [
                        {"receipt_id": "RC-C", "team_id": "T1", "event_id": "E-C", "ack_time": 8},
                        {"receipt_id": "RC-A", "team_id": "T1", "event_id": "E-A", "ack_time": 12},
                        {"receipt_id": "RC-B", "team_id": "T1", "event_id": "E-B", "ack_time": 25},
                    ]
                ),
            }
            write_scenario(base, files)
            out = Path(tmp) / "out"
            self.assertEqual(run_cli(base, out), 0)
            db = load_account(out, "delivery_batches.json")
            prm = [p for p in db["preemption_reorders"] if p["trigger_event_id"] == "E-C"][0]
            self.assertEqual([x["event_id"] for x in prm["before_order"]], ["E-A", "E-B"])
            self.assertEqual([x["event_id"] for x in prm["after_order"]], ["E-C", "E-A", "E-B"])
            self.assertEqual(prm["deferred_event_count"], 1)
            self.assertEqual(prm["deferred_by_preemption"][0]["event_id"], "E-B")
            self.assertEqual(prm["deferred_by_preemption"][0]["delay_windows_due_to_preemption"], 1)
            self.assertTrue(prm["capacity_check"]["within_capacity"])

            w1 = [b for b in db["batches"] if b["window_index"] == 1 and b["team_id"] == "T1"][0]
            w2 = [b for b in db["batches"] if b["window_index"] == 2 and b["team_id"] == "T1"][0]
            self.assertEqual([i["event_id"] for i in w1["items"]], ["E-C", "E-A"])
            self.assertEqual([i["delivery_position"] for i in w1["items"]], [1, 2])
            self.assertEqual(w1["delivered_count"], 2)
            self.assertEqual([i["event_id"] for i in w2["items"]], ["E-B"])
            b_delivery = [d for d in db["deliveries"] if d["event_id"] == "E-B"][0]
            self.assertEqual(b_delivery["window_index"], 2)
            self.assertEqual(b_delivery["delay_windows"], 1)
            self.assertTrue(b_delivery["deferred"])
            c_delivery = [d for d in db["deliveries"] if d["event_id"] == "E-C"][0]
            self.assertAlmostEqual(c_delivery["urgency"], 100.0 * 17 / 12, places=5)
            gaps = load_account(out, "confirmation_gaps.json")
            self.assertEqual(gaps["gaps"], [])
            audit = load_account(out, "audit_summary.json")
            self.assertTrue(all(c["ok"] for c in audit["invariant_checks"]))


class GapDedupTests(unittest.TestCase):
    def test_gap_classes_and_attribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "scn"
            files = {
                "catalog.json": CATALOG_MIN,
                "config.json": config_json(horizon=20, ack=10),
                "teams.json": teams_json(
                    [
                        {"team_id": "T_O", "name": "去重班", "capacity": 5, "ack_timeout_minutes": 10},
                        {"team_id": "T_D", "name": "容量班", "capacity": 1, "ack_timeout_minutes": 10},
                    ]
                ),
                "subscriptions.jsonl": jsonl(
                    [
                        {"rule_id": "R_O1", "team_id": "T_O", "stands": ["S1"], "event_types": ["*"], "min_priority": 1},
                        {"rule_id": "R_O2", "team_id": "T_O", "stands": ["S1"], "event_types": ["DEICE"], "min_priority": 4},
                        {"rule_id": "R_O3", "team_id": "T_O", "stands": ["S2"], "event_types": ["NORMAL_STATUS"], "min_priority": 1},
                        {"rule_id": "R_D1", "team_id": "T_D", "stands": ["S2"], "event_types": ["*"], "min_priority": 1},
                    ]
                ),
                "events.jsonl": jsonl(
                    [
                        {"event_id": "E-OV", "flight_id": "F1", "stand": "S1", "event_type": "DEICE", "occur_time": 3, "report_team": "T_O"},
                        {"event_id": "E-OV3", "flight_id": "F1", "stand": "S1", "event_type": "DEICE", "occur_time": 6, "report_team": "T_O"},
                        {"event_id": "E-TO", "flight_id": "F1", "stand": "S2", "event_type": "NORMAL_STATUS", "occur_time": 7, "report_team": "T_O"},
                        {"event_id": "E-DX", "flight_id": "F1", "stand": "S2", "event_type": "NORMAL_STATUS", "occur_time": 18, "report_team": "T_D"},
                        {"event_id": "E-DY", "flight_id": "F1", "stand": "S2", "event_type": "NORMAL_STATUS", "occur_time": 19, "report_team": "T_D"},
                    ]
                ),
                "receipts.jsonl": jsonl(
                    [
                        {"receipt_id": "RC-OV3", "team_id": "T_O", "event_id": "E-OV3", "ack_time": 9},
                        {"receipt_id": "RC-TO-D", "team_id": "T_D", "event_id": "E-TO", "ack_time": 12},
                        {"receipt_id": "RC-DY-D", "team_id": "T_D", "event_id": "E-DY", "ack_time": 24},
                    ]
                ),
            }
            write_scenario(base, files)
            out = Path(tmp) / "out"
            self.assertEqual(run_cli(base, out), 0)
            gaps = load_account(out, "confirmation_gaps.json")
            self.assertEqual(gaps["summary"]["confirmation_gap_count"], 4)
            self.assertEqual(gaps["summary"]["deferred_undelivered_count"], 1)
            deferred = [g for g in gaps["gaps"] if g["gap_type"] == "DEFERRED_UNDELIVERED"]
            self.assertEqual([(g["team_id"], g["event_id"]) for g in deferred], [("T_D", "E-DX")])
            self.assertFalse(deferred[0]["counts_as_confirmation_gap"])
            delivered_gap_pairs = {(g["team_id"], g["event_id"]) for g in gaps["gaps"] if g["gap_type"] == "DELIVERED_UNACKED"}
            self.assertEqual(
                delivered_gap_pairs,
                {("T_O", "E-OV"), ("T_O", "E-TO"), ("T_O", "E-DX"), ("T_O", "E-DY")},
            )

            dup = load_account(out, "duplicate_attribution.json")
            attr = {(a["team_id"], a["event_id"]): a for a in dup["attributions"]}
            self.assertEqual(len(attr), 5)
            combined = attr[("T_O", "E-OV")]
            self.assertEqual(combined["primary_attribution"], "SUBSCRIPTION_OVERLAP")
            self.assertEqual(combined["secondary_attributions"], ["ACK_TIMEOUT_RESEND"])
            self.assertEqual([s["source_kind"] for s in combined["sources"]],
                             ["SUBSCRIPTION_OVERLAP", "ACK_TIMEOUT_RESEND"])
            self.assertEqual(combined["sources"][0]["trigger_time"], 3)
            self.assertEqual(combined["sources"][1]["trigger_time"], 20)
            self.assertEqual(attr[("T_O", "E-OV3")]["primary_attribution"], "SUBSCRIPTION_OVERLAP")
            self.assertEqual(attr[("T_O", "E-TO")]["primary_attribution"], "ACK_TIMEOUT_RESEND")
            # 去重后每班组每事件仅剩一条 canonical 投递
            db = load_account(out, "delivery_batches.json")
            pairs = [(d["team_id"], d["event_id"]) for d in db["deliveries"]]
            self.assertEqual(len(pairs), len(set(pairs)))


class SubscriptionChangeTests(unittest.TestCase):
    def test_change_diff_and_queue_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "scn"
            files = {
                "catalog.json": json.dumps(
                    {
                        "event_types": {"NORMAL_STATUS": {"name": "普通", "base_weight": 8.0, "priority": 1}},
                        "stands": ["S1", "S2"],
                        "flights": {"F1": {"release_time": 100}},
                    },
                    ensure_ascii=False,
                ),
                "config.json": config_json(horizon=30, ack=10),
                "teams.json": teams_json([{"team_id": "T_S", "name": "变更班", "capacity": 1, "ack_timeout_minutes": 10}]),
                "subscriptions.jsonl": jsonl(
                    [{"rule_id": "R_S1", "team_id": "T_S", "stands": ["S1"], "event_types": ["*"], "min_priority": 1}]
                ),
                "subscription_changes.jsonl": jsonl(
                    [
                        {
                            "change_id": "CH-1",
                            "change_time": 15,
                            "team_id": "T_S",
                            "action": "UPDATE_RULE",
                            "rule": {"rule_id": "R_S1", "team_id": "T_S", "stands": ["S2"], "event_types": ["*"], "min_priority": 1},
                        }
                    ]
                ),
                "events.jsonl": jsonl(
                    [
                        {"event_id": "E-Q1", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 2, "report_team": "T_S"},
                        {"event_id": "E-Q2", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 2, "report_team": "T_S"},
                        {"event_id": "E-NEW", "flight_id": "F1", "stand": "S2", "event_type": "NORMAL_STATUS", "occur_time": 16, "report_team": "T_S"},
                        {"event_id": "E-GONE", "flight_id": "F1", "stand": "S1", "event_type": "NORMAL_STATUS", "occur_time": 18, "report_team": "T_S"},
                    ]
                ),
                "receipts.jsonl": jsonl(
                    [
                        {"receipt_id": "RC-Q1", "team_id": "T_S", "event_id": "E-Q1", "ack_time": 12},
                        {"receipt_id": "RC-NEW", "team_id": "T_S", "event_id": "E-NEW", "ack_time": 24},
                        {"receipt_id": "RC-Q2", "team_id": "T_S", "event_id": "E-Q2", "ack_time": 34},
                    ]
                ),
            }
            write_scenario(base, files)
            out = Path(tmp) / "out"
            self.assertEqual(run_cli(base, out), 0)
            changes = load_account(out, "subscription_changes.json")
            self.assertEqual(len(changes["changes"]), 1)
            ch = changes["changes"][0]
            diff = ch["match_diff"]
            self.assertEqual([(x["event_id"], x["rule_id"]) for x in diff["added_rule_hits"]], [("E-NEW", "R_S1")])
            self.assertEqual([(x["event_id"], x["rule_id"]) for x in diff["removed_rule_hits"]], [("E-GONE", "R_S1")])
            self.assertEqual([a["event_id"] for a in ch["affected_queued_events"]], ["E-Q2"])
            self.assertEqual(ch["affected_queued_events"][0]["locked_rule_ids"], ["R_S1"])

            db = load_account(out, "delivery_batches.json")
            q2 = [d for d in db["deliveries"] if d["team_id"] == "T_S" and d["event_id"] == "E-Q2"][0]
            self.assertEqual(q2["window_index"], 3)
            self.assertEqual(q2["delay_windows"], 2)
            self.assertEqual(q2["matched_rule_ids"], ["R_S1"])
            self.assertEqual(q2["matched_rules_snapshot"][0]["stands"], ["S1"])
            new = [d for d in db["deliveries"] if d["team_id"] == "T_S" and d["event_id"] == "E-NEW"][0]
            self.assertEqual(new["window_index"], 2)
            self.assertEqual(new["matched_rules_snapshot"][0]["stands"], ["S2"])
            audit = load_account(out, "audit_summary.json")
            unmatched = {u["event_id"] for u in audit["unmatched_events"]}
            self.assertIn("E-GONE", unmatched)
            self.assertTrue(all(c["ok"] for c in audit["invariant_checks"]))


class ErrorCodeTests(unittest.TestCase):
    def test_missing_path_writes_integer_error_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            rc = cli_main(["run", "--input", str(Path(tmp) / "no-such-dir"), "--output", str(out)])
            self.assertEqual(rc, 2)
            result = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertIsInstance(result["error_code"], int)
            self.assertEqual(result["error_code"], 2)
            self.assertEqual(result["status"], "error")

    def test_corrupt_jsonl_code_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "scn"
            write_scenario(
                base,
                {
                    "catalog.json": CATALOG_MIN,
                    "config.json": config_json(),
                    "teams.json": teams_json([{"team_id": "T1", "name": "一班", "capacity": 5}]),
                    "subscriptions.jsonl": jsonl(
                        [{"rule_id": "R1", "team_id": "T1", "stands": ["S1"], "event_types": ["*"], "min_priority": 1}]
                    ),
                    "events.jsonl": '{"event_id": "E-OK", }\n{not valid json\n',
                },
            )
            out = Path(tmp) / "out"
            rc = cli_main(["run", "--input", str(base), "--output", str(out)])
            self.assertEqual(rc, 3)
            result = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["error_code"], 3)


class GeneratorReproTests(unittest.TestCase):
    def test_same_seed_byte_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp) / "a"
            b = Path(tmp) / "b"
            ma = generate_sample(str(a), seed=20261206)
            mb = generate_sample(str(b), seed=20261206)
            self.assertEqual(ma["events"], mb["events"])
            for name in sorted(os.listdir(a)):
                self.assertEqual((a / name).read_bytes(), (b / name).read_bytes(), f"{name} 不可复现")


class SampleArtifactTests(unittest.TestCase):
    def test_sample_pipeline_and_independent_checker(self):
        sample_in = ROOT / "data" / "sample"
        self.assertTrue((sample_in / "events.jsonl").exists())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "sample-out"
            rc = run_cli(sample_in, out)
            self.assertEqual(rc, 0)
            result = load_account(out, "result.json")
            self.assertEqual(result["error_code"], 0)
            audit = load_account(out, "audit_summary.json")
            self.assertTrue(audit["counts"]["all_invariants_ok"])

            db = load_account(out, "delivery_batches.json")
            prm = [p for p in db["preemption_reorders"] if p["trigger_event_id"] == "EV-GC1" and p["team_id"] == "T_GATE"][0]
            self.assertEqual([x["event_id"] for x in prm["deferred_by_preemption"]], ["EV-GL2"])

            dup = load_account(out, "duplicate_attribution.json")
            keyed = {(a["team_id"], a["event_id"]): a for a in dup["attributions"]}
            self.assertEqual(keyed[("T_DEICE", "EV-DC-05")]["primary_attribution"], "SUBSCRIPTION_OVERLAP")
            self.assertIn("ACK_TIMEOUT_RESEND", keyed[("T_DEICE", "EV-DC-05")]["secondary_attributions"])

            gaps = load_account(out, "confirmation_gaps.json")
            deferred = {(g["team_id"], g["event_id"]) for g in gaps["gaps"] if g["gap_type"] == "DEFERRED_UNDELIVERED"}
            self.assertIn(("T_RAMP", "EV-RP-11"), deferred)

            changes = load_account(out, "subscription_changes.json")
            ch3 = [c for c in changes["changes"] if c["change_id"] == "CH-003"][0]
            removed = {(x["event_id"], x["rule_id"]) for x in ch3["match_diff"]["removed_rule_hits"]}
            self.assertIn(("EV-CO-19", "R_CO1"), removed)

            checker = acceptance_check.Checker(str(sample_in), str(out))
            with contextlib.redirect_stdout(io.StringIO()):
                code = checker.run()
            self.assertEqual(code, 0, "独立验收核对脚本存在失败项")

    def test_committed_outputs_pass_checker(self):
        checker = acceptance_check.Checker(str(ROOT / "data" / "sample"), str(ROOT / "output" / "sample"))
        with contextlib.redirect_stdout(io.StringIO()):
            code = checker.run()
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
