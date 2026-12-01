"""内核单元测试（python -m unittest discover -s tests）。"""

from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from rowing_kernel import fixtures
from rowing_kernel.cli import main as cli_main
from rowing_kernel.compare import build_compare_payload
from rowing_kernel.jsonio import load_json
from rowing_kernel.ledger import diff_pair, first_missing_in_plan, load_ledger
from rowing_kernel.planner import (
    build_plan,
    replay_step_permutation,
)
from rowing_kernel.recovery import analyze_late_arrivals, derive_recovery

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA = PROJECT_ROOT / "data"


def setUpModule() -> None:
    if not (DATA / "config" / "sampling_config.json").exists():
        fixtures.main()


class KernelTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_json(DATA / "config" / "sampling_config.json")
        cls.pre_index = load_json(DATA / "index" / "shard_index_pre.json")
        cls.post_index = load_json(DATA / "index" / "shard_index_post.json")
        events_doc = load_json(DATA / "events" / "preemption_events.json")
        cls.event = events_doc["events"][0]
        cls.plan = build_plan(cls.config, cls.pre_index)


class TestPlanExpansion(KernelTestBase):
    def test_dimensions(self) -> None:
        plan = self.plan
        self.assertEqual(plan.config.micro_batch_size, 4)
        self.assertEqual(plan.config.grad_accum_steps, 4)
        self.assertEqual(plan.config.world_size, 2)
        self.assertEqual(plan.global_step_count, 6)
        self.assertEqual(plan.total_microbatches_per_rank, 24)
        self.assertEqual(len(plan.all_key_sites()), 192)
        for rank in range(2):
            rank_plan = plan.ranks[rank]
            self.assertEqual(len(rank_plan.steps), 6)
            self.assertEqual(len(rank_plan.pool_keys), 96)
            for step in rank_plan.steps:
                self.assertEqual(len(step.microbatches), 4)
                for mb in step.microbatches:
                    self.assertEqual(len(mb.keys), 4)
                    self.assertEqual(len(mb.key_sites), 4)

    def test_deterministic_repeated_parsing(self) -> None:
        again = build_plan(self.config, self.pre_index)
        self.assertEqual(again.sequence_fingerprint, self.plan.sequence_fingerprint)
        self.assertEqual(again.to_dict(), self.plan.to_dict())

    def test_key_set_matches_index_and_unique(self) -> None:
        plan_keys = {site.key for site in self.plan.all_key_sites()}
        index_keys = {key for shard in self.pre_index["shards"] for key in shard["keys"]}
        self.assertEqual(plan_keys, index_keys)
        self.assertEqual(len(plan_keys), 192)

    def test_rank_assignment_partition(self) -> None:
        assigned = [sid for rank in range(2) for sid in self.plan.ranks[rank].shard_ids]
        self.assertEqual(sorted(assigned), sorted(s["shard_id"] for s in self.pre_index["shards"]))
        self.assertEqual(len(set(assigned)), 4)
        self.assertEqual(self.plan.ranks[0].shard_ids, ["shard-00", "shard-02"])
        self.assertEqual(self.plan.ranks[1].shard_ids, ["shard-01", "shard-03"])

    def test_permutation_replay_matches_expansion(self) -> None:
        block_size = 16
        for rank in range(2):
            for step in range(6):
                replayed = replay_step_permutation(
                    self.config["seed"], rank, step, block_size, True
                )
                self.assertEqual(replayed, self.plan.ranks[rank].steps[step].permutation)

    def test_mb_ordinal_alignment(self) -> None:
        rank_plan = self.plan.ranks[0]
        mb14 = rank_plan.microbatch(14)
        self.assertEqual((mb14.global_step, mb14.mb_index), (3, 2))
        self.assertEqual(mb14.perm_position_start, 8)
        cursor = rank_plan.locate_stream_offset(14 * 4)
        self.assertEqual(cursor["shard_id"], "shard-02")
        self.assertEqual(cursor["shard_offset"], 8)


class TestRecovery(KernelTestBase):
    def test_derive_safe_lower_bound(self) -> None:
        derivation = derive_recovery(self.event, self.plan)
        self.assertEqual(derivation.committed_updates, 3)
        self.assertEqual(derivation.active_global_step, 3)
        self.assertEqual(derivation.completed_microbatches_in_step, 2)
        self.assertEqual(derivation.done_mb_ordinal, 14)
        self.assertEqual(derivation.resume_global_step, 3)
        self.assertEqual(derivation.resume_mb_index_in_step, 2)
        for check in derivation.invariants.values():
            self.assertTrue(check["passed"], check)
        self.assertEqual(
            derivation.per_rank_lower_bound["0"]["lower_bound_cursor"],
            {
                "rank": 0,
                "stream_offset": 56,
                "shard_id": "shard-02",
                "shard_offset": 8,
                "shard_stream_interval": [48, 96],
            },
        )
        self.assertEqual(
            derivation.per_rank_lower_bound["1"]["lower_bound_cursor"]["shard_id"],
            "shard-03",
        )
        self.assertEqual(derivation.resume_segment["total_keys_across_ranks"], 80)

    def test_contradictory_event_rejected(self) -> None:
        bad = copy.deepcopy(self.event)
        bad["checkpoint"]["committed_optimizer_steps"] = 4
        with self.assertRaises(Exception):
            derive_recovery(bad, self.plan)

    def test_completed_count_out_of_range_rejected(self) -> None:
        bad = copy.deepcopy(self.event)
        bad["training_state"]["completed_microbatches_in_step"] = 4
        with self.assertRaises(Exception):
            derive_recovery(bad, self.plan)


class TestLedger(KernelTestBase):
    def test_safe_pair_exactly_once(self) -> None:
        before = load_ledger(DATA / "ledger" / "ledger_preempted.jsonl")
        after = load_ledger(DATA / "ledger" / "ledger_resume_safe.jsonl")
        universe = set(self.plan.key_site_index())
        diff = diff_pair(before, after, universe=universe)
        self.assertEqual(diff["overlap_key_count"], 0)
        self.assertEqual(diff["missing_keys_in_universe"], [])
        self.assertTrue(diff["no_duplication"])
        self.assertTrue(diff["no_omission"])

    def test_naive_pair_first_overlap_location(self) -> None:
        before = load_ledger(DATA / "ledger" / "ledger_preempted.jsonl")
        naive = load_ledger(DATA / "ledger" / "ledger_resume_naive.jsonl")
        diff = diff_pair(before, naive, universe=set(self.plan.key_site_index()))
        self.assertEqual(diff["overlap_key_count"], 16)
        first = diff["first_overlap"]["after"]
        self.assertEqual(diff["first_overlap"]["key"], "ROW-B03-AM-S02-0001")
        self.assertEqual(
            (first["rank"], first["global_step"], first["mb_index"],
             first["shard_id"], first["shard_offset"]),
            (0, 3, 0, "shard-02", 0),
        )

    def test_first_missing_localization(self) -> None:
        safe = load_ledger(DATA / "ledger" / "ledger_resume_safe.jsonl")
        truncated = [
            r for r in safe
            if not (r.rank == 1 and r.mb_ordinal == 18 and r.consumption_position == 0)
        ]
        before = load_ledger(DATA / "ledger" / "ledger_preempted.jsonl")
        covered = {r.key for r in before} | {r.key for r in truncated}
        missing = first_missing_in_plan(self.plan, covered)
        self.assertIsNotNone(missing)
        self.assertEqual(missing["key"], "ROW-B04-AM-S03-0027")
        self.assertEqual((missing["rank"], missing["global_step"], missing["mb_ordinal"]),
                         (1, 4, 18))

    def test_safe_ledger_matches_plan_slice(self) -> None:
        from rowing_kernel.ledger import verify_ledger_against_plan

        safe = load_ledger(DATA / "ledger" / "ledger_resume_safe.jsonl")
        result = verify_ledger_against_plan(
            safe, self.plan, mb_ordinal_range=(14, 24), check_sequence=True
        )
        self.assertTrue(result["sequence_matches"], result["mismatches"])
        self.assertEqual(result["mismatch_count"], 0)


class TestLateArrivals(KernelTestBase):
    def test_late_analysis(self) -> None:
        samples = {}
        for record in load_jsonl_records(DATA / "stream" / "rowing_samples.jsonl"):
            samples[record["key"]] = record
        result = analyze_late_arrivals(
            self.pre_index, self.post_index, samples, self.config
        )
        self.assertEqual(result["affected_shard_count"], 2)
        self.assertEqual(result["affected_shard_ids"], ["shard-00", "shard-01"])
        self.assertEqual(result["total_added_keys"], 9)
        self.assertEqual(len(result["skipped_retransmission_keys"]), 9)
        self.assertEqual(set(result["backfill_shard_ids"]), {"shard-00", "shard-01"})
        windows = {
            wid
            for shard in result["shards"]
            for wid in shard["window_impact"]["newly_flagged_windows"]
        }
        self.assertEqual(windows, {"20261120T0621", "20261120T0619"})


def load_jsonl_records(path: Path):
    import json

    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class TestCompare(KernelTestBase):
    def test_compare_payload(self) -> None:
        event = self.event
        derivation = derive_recovery(event, self.plan)
        payload = build_compare_payload(DATA, self.config, self.plan, derivation)
        self.assertTrue(payload["sequence_matches"])
        self.assertTrue(payload["plan_replay_matches"])
        self.assertTrue(payload["metrics"]["fingerprint_match"])
        self.assertEqual(payload["set_diff"]["intersection"], 80)
        self.assertEqual(payload["set_diff"]["resume_only"], 0)
        self.assertEqual(payload["metrics"]["resume"]["flagged_window_count"], 2)


class TestCliSmoke(KernelTestBase):
    def test_four_actions_with_tmp_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(cli_main(["sites", "--out-dir", str(out)]), 0)
            self.assertTrue((out / "sites.json").exists())
            self.assertTrue((out / "sites.csv").exists())
            self.assertEqual(cli_main(["recover", "--out-dir", str(out)]), 0)
            self.assertTrue((out / "recovery_report.md").exists())
            self.assertTrue((out / "recovery_report.json").exists())
            self.assertEqual(cli_main(["ledger", "--out-dir", str(out)]), 0)
            self.assertTrue((out / "ledger_diff.json").exists())
            self.assertEqual(cli_main(["compare", "--out-dir", str(out)]), 0)
            self.assertTrue((out / "resume_compare.md").exists())

    def test_chinese_alias_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cli_main(["位点解析", "--out-dir", tmp]), 0)
            self.assertTrue((Path(tmp) / "sites.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
