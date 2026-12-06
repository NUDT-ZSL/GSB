from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dns_rollout.generator import generate_sample  # noqa: E402
from dns_rollout.io_utils import write_jsonl
from dns_rollout.persistence import ReviewStore  # noqa: E402
from dns_rollout.pipeline import run_pipeline  # noqa: E402

CORE_OUTPUT_FILES = [
    "load_errors.jsonl",
    "batch_attribution.json",
    "attribution_conflicts.jsonl",
    "associations.jsonl",
    "causal_chains.jsonl",
    "batch_decisions.json",
    "consistency.json",
    "unassociated_alerts.jsonl",
]


class PipelineAcceptanceTests(unittest.TestCase):
    def test_deterministic_sample_truth_decisions_consistency_and_versions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            first_input = work / "sample_a"
            second_input = work / "sample_b"
            generate_sample(first_input, seed=20261207, releases=2)
            generate_sample(second_input, seed=20261207, releases=2)

            for filename in [
                "batch_events.jsonl",
                "alerts.jsonl",
                "instance_mapping.jsonl",
                "truth.json",
                "manifest.json",
            ]:
                self.assertEqual(
                    (first_input / filename).read_bytes(),
                    (second_input / filename).read_bytes(),
                    f"相同种子生成的 {filename} 必须逐字节相同",
                )

            output_one = work / "out_one"
            store = work / "review_store"
            report = run_pipeline(
                input_dir=first_input,
                output_dir=output_one,
                store_dir=store,
                run_id="acceptance-run",
                submitted_at="2026-01-01T00:00:00Z",
            )
            result = report["result"]
            truth_check = report["truth_check"]
            self.assertIsNotNone(truth_check)
            self.assertTrue(truth_check["passed"], json.dumps(truth_check, ensure_ascii=False, indent=2))

            error_codes = {error["code"] for error in result["load_errors"]}
            for code in [
                "BATCH_ID_EMPTY",
                "EVENT_TYPE_NOT_ALLOWED",
                "LOGICAL_TIME_INVALID",
                "MAPPING_ENDPOINT_EMPTY",
                "ALERT_ENDPOINT_NOT_IN_MAPPING",
                "SEVERITY_NOT_ALLOWED",
            ]:
                self.assertIn(code, error_codes)

            conflict_codes = {
                code
                for conflict in result["batch_attribution"]["conflicts"]
                for code in conflict["codes"]
            }
            self.assertIn("INSTANCE_CREATION_NOT_FOUND", conflict_codes)
            self.assertIn("TERMINATED_BEFORE_READY", conflict_codes)
            self.assertIn("CROSS_BATCH_DUPLICATE_READY", conflict_codes)

            decisions = {
                (decision["release_id"], decision["batch_id"]): decision
                for decision in result["batch_decisions"]
            }
            self.assertEqual(decisions[("R1", "B01")]["decision"], "rollback")
            self.assertEqual(decisions[("R1", "B02")]["decision"], "hold")
            self.assertEqual(decisions[("R1", "B03")]["decision"], "hold")
            self.assertEqual(decisions[("R1", "B04")]["decision"], "hold")
            self.assertEqual(decisions[("R1", "B05")]["decision"], "proceed")
            self.assertIn("AL-R1-CAUSE", decisions[("R1", "B01")]["evidence"]["alert_ids"])
            self.assertTrue(decisions[("R1", "B01")]["evidence"]["probe_failure_sequences"])

            cause_chain = next(
                chain for chain in result["causal_chains"]
                if chain["alert_id"] == "AL-R1-CAUSE"
            )
            self.assertEqual(cause_chain["causal_status"], "established")
            self.assertGreaterEqual(cause_chain["confidence_score"], 90.0)
            self.assertEqual(cause_chain["probe_failure_count_before_alert"], 2)
            self.assertTrue(cause_chain["traffic_assigned_at_trigger"])

            timing_chain = next(
                chain for chain in result["causal_chains"]
                if chain["alert_id"] == "AL-R1-TIMING"
            )
            self.assertEqual(timing_chain["causal_status"], "not_established")
            self.assertEqual(timing_chain["causal_code"], "PROBE_FAILURE_AFTER_ALERT")
            self.assertIn("早于", timing_chain["conclusion"])

            cross_pairs = [
                pair for pair in result["associations"]
                if pair["alert_id"] == "AL-R1-CROSS"
            ]
            self.assertEqual(len(cross_pairs), 2)
            self.assertTrue(all(pair["cross_batch_simultaneous"] for pair in cross_pairs))
            self.assertEqual({pair["batch_id"] for pair in cross_pairs}, {"B03", "B04"})
            self.assertEqual({pair["participating_instance_count"] for pair in cross_pairs}, {2})
            self.assertTrue(all(pair["association_strength"] == 70.71 for pair in cross_pairs))

            first_diff = result["consistency"]["first_gate_failure_alert_difference"]
            self.assertIsNotNone(first_diff)
            self.assertEqual(first_diff["batch_seq"], 1)
            self.assertEqual(first_diff["batch_id"], "B01")
            self.assertIn("causal_flip", first_diff["difference_sources"])
            self.assertIn("decision_change", first_diff["difference_sources"])

            output_two = work / "out_two"
            second_report = run_pipeline(
                input_dir=first_input,
                output_dir=output_two,
                store_dir=store,
                run_id="acceptance-run",
                submitted_at="2026-01-01T00:00:00Z",
                check_embedded_truth=False,
            )
            for filename in CORE_OUTPUT_FILES:
                self.assertEqual(
                    (output_one / filename).read_bytes(),
                    (output_two / filename).read_bytes(),
                    f"单次发布核心输出 {filename} 必须稳定",
                )

            review_store = ReviewStore(store, "dns-resolution")
            history = review_store.list_history("B01", "R1")
            self.assertEqual([record["version"] for record in history], [1, 2])
            first_version = review_store.load_bundle(history[0])
            self.assertEqual(first_version["decision"]["decision"], "rollback")
            latest = review_store.load_latest_for_batch("B01", "R1")
            self.assertEqual(latest["decision"]["decision"], "rollback")

            changed_input = work / "sample_changed"
            changed_input.mkdir()
            for filename in ["batch_events.jsonl", "instance_mapping.jsonl", "truth.json", "manifest.json"]:
                (changed_input / filename).write_bytes((first_input / filename).read_bytes())
            alerts = [
                line for line in (first_input / "alerts.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip() and json.loads(line)["alert_id"] != "AL-R1-CAUSE"
            ]
            write_jsonl(changed_input / "alerts.jsonl", [json.loads(line) for line in alerts])
            run_pipeline(
                input_dir=changed_input,
                output_dir=work / "out_changed",
                store_dir=store,
                run_id="changed-run",
                submitted_at="2026-01-02T00:00:00Z",
                check_embedded_truth=False,
            )
            history_after_change = review_store.list_history("B01", "R1")
            self.assertEqual([record["version"] for record in history_after_change], [1, 2, 3])
            old_rollback = review_store.load_bundle(history_after_change[0])
            new_latest = review_store.load_latest_for_batch("B01", "R1")
            self.assertEqual(old_rollback["decision"]["decision"], "rollback")
            self.assertEqual(new_latest["decision"]["decision"], "hold")
            self.assertTrue(Path(history_after_change[0]["decision_path"]).exists())
            self.assertTrue(Path(history_after_change[-1]["associations_path"]).exists())

    def test_cli_generate_analyze_replay_and_consistency(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            sample = work / "sample"
            output = work / "output"
            store = work / "store"
            commands = [
                [sys.executable, str(ROOT / "main.py"), "generate", "--out", str(sample), "--seed", "4242", "--releases", "2"],
                [
                    sys.executable, str(ROOT / "main.py"), "analyze",
                    "--input", str(sample), "--output", str(output), "--store", str(store),
                    "--run-id", "cli-test", "--submitted-at", "2026-02-01T00:00:00Z",
                ],
                [
                    sys.executable, str(ROOT / "main.py"), "replay",
                    "--store", str(store), "--service", "dns-resolution",
                    "--batch", "B01", "--release", "R1",
                ],
                [
                    sys.executable, str(ROOT / "main.py"), "consistency",
                    "--store", str(store), "--service", "dns-resolution",
                ],
            ]
            results = [subprocess.run(command, capture_output=True, text=True, cwd=ROOT) for command in commands]
            for index, completed in enumerate(results):
                self.assertEqual(
                    completed.returncode,
                    0,
                    f"命令 {index} 失败:\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}",
                )
            self.assertIn("确定性样本已生成", results[0].stdout)
            self.assertIn("通过 7/7", results[1].stdout)
            self.assertIn("AL-R1-CAUSE", results[2].stdout)
            self.assertIn("回滚", results[2].stdout)
            self.assertIn("causal_flip", results[3].stdout)
            self.assertTrue((output / "truth_check.json").exists())
            self.assertTrue((store / "dns-resolution" / "consistency").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
