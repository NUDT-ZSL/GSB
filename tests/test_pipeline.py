"""端到端与单元验收测试（仅标准库 unittest）。

运行方式（在仓库根目录）:
    python3 -m unittest discover -s tests -v
    python3 main.py selftest
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from prefetch.config import load_bundle, load_json  # noqa: E402
from prefetch.credential import verify_credential_independently  # noqa: E402
from prefetch.generate_samples import generate_all  # noqa: E402
from prefetch.hashing import canonical_summary, sha256_file  # noqa: E402
from prefetch.ledger import Ledger  # noqa: E402
from prefetch.manifest import build_mapping, parse_manifest, parse_volumes  # noqa: E402
from prefetch.pipeline import execute_run, verify_existing  # noqa: E402
from prefetch.scheduler import unique_order, verify_order_respects_dependencies  # noqa: E402


class SeedDeterminismTests(unittest.TestCase):
    def setUp(self):
        self.bundle = load_bundle()
        self.config = load_json(self.bundle.config_path)

    def test_regeneration_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            gen1 = generate_all(self.config, repo_root=Path(first))
            gen2 = generate_all(self.config, repo_root=Path(second))
            dir1, dir2 = Path(gen1["sample_dir"]), Path(gen2["sample_dir"])
            files1 = sorted(p.relative_to(dir1) for p in dir1.rglob("*") if p.is_file())
            files2 = sorted(p.relative_to(dir2) for p in dir2.rglob("*") if p.is_file())
            self.assertEqual(files1, files2)
            for rel in files1:
                self.assertEqual(
                    (dir1 / rel).read_bytes(),
                    (dir2 / rel).read_bytes(),
                    msg=f"重生成文件不一致: {rel}",
                )

    def test_committed_samples_match_seed_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            generated = generate_all(self.config, repo_root=Path(tmp))
            gen_dir = Path(generated["sample_dir"])
            for rel in ["manifest.json", "volumes.json", "events.json", "truth.json"]:
                self.assertEqual(
                    sha256_file(gen_dir / rel),
                    sha256_file(self.bundle.sample_dir / rel),
                    msg=f"仓库样本 {rel} 与固定种子重生成结果不一致",
                )

    def test_event_sequences_and_interrupt_stable(self):
        events = load_json(self.bundle.events_path)["events"]
        seqs = [event["seq"] for event in events]
        self.assertEqual(seqs, list(range(1, len(events) + 1)))
        interrupt = [e for e in events if e["kind"] == "transfer_interrupt"]
        self.assertEqual(len(interrupt), 1)
        truth = load_json(self.bundle.truth_path)
        self.assertEqual(interrupt[0]["seq"], truth["interrupt"]["event_seq"])
        self.assertEqual(interrupt[0]["order_index"], truth["interrupt"]["order_index"])


class ManifestAndOrderTests(unittest.TestCase):
    def setUp(self):
        self.bundle = load_bundle()
        self.version, self.shards = parse_manifest(self.bundle.manifest_path)
        self.volumes = parse_volumes(self.bundle.volumes_path)
        self.entries = build_mapping(self.shards, self.volumes)
        self.order = unique_order(self.entries)
        self.truth = load_json(self.bundle.truth_path)

    def test_unschedulable_fixtures_reported_with_reasons(self):
        ghost = self.entries["P90-GHOST"]
        self.assertFalse(ghost.schedulable)
        self.assertTrue(any("vol-missing-x" in reason for reason in ghost.reasons))
        for sid in ("P91-CYC-A", "P92-CYC-B"):
            entry = self.entries[sid]
            self.assertFalse(entry.schedulable)
            self.assertTrue(any("环" in reason for reason in entry.reasons))
            self.assertIsNotNone(entry.cycle_path)
        self.assertNotIn("P90-GHOST", self.order)
        self.assertNotIn("P91-CYC-A", self.order)
        self.assertNotIn("P92-CYC-B", self.order)

    def test_order_matches_truth_and_respects_dependencies(self):
        self.assertEqual(self.order, self.truth["order"])
        self.assertEqual(verify_order_respects_dependencies(self.order, self.entries), [])

    def test_tiebreak_key_ordering_within_each_available_set(self):
        done = set()
        for chosen in self.order:
            available = [
                sid
                for sid, entry in self.entries.items()
                if entry.schedulable
                and sid not in done
                and all(dep in done for dep in entry.shard.dependencies)
            ]
            expected = min(available, key=lambda sid: self.entries[sid].priority_key)
            self.assertEqual(chosen, expected)
            done.add(chosen)


class SummaryTests(unittest.TestCase):
    def test_canonical_summary_order_independent(self):
        items_a = [("P01", "a" * 64), ("P02", "b" * 64)]
        items_b = [("P02", "b" * 64), ("P01", "a" * 64)]
        self.assertEqual(canonical_summary("v1", items_a), canonical_summary("v1", items_b))
        self.assertNotEqual(canonical_summary("v1", items_a), canonical_summary("v2", items_a))
        self.assertEqual(len(canonical_summary("v1", items_a)), 64)


class EndToEndRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = execute_run()
        cls.bundle = cls.ctx["bundle"]
        cls.acceptance = cls.ctx["acceptance"]
        cls.credential = cls.ctx["credential"]
        cls.truth = load_json(cls.bundle.truth_path)

    def test_acceptance_all_pass(self):
        failed = [c for c in self.acceptance["checks"] if not c["ok"]]
        self.assertEqual(failed, [], msg=json.dumps(failed, ensure_ascii=False, indent=2))
        self.assertTrue(self.acceptance["overall_pass"])

    def test_ready_set_and_summary_match_truth(self):
        self.assertEqual(set(self.credential["ready_shard_ids"]), set(self.truth["ready_shard_ids"]))
        self.assertEqual(self.credential["digest_summary"], self.truth["expected_digest_summary"])

    def test_credential_independent_recompute(self):
        check = verify_credential_independently(
            self.credential,
            parse_manifest(self.bundle.manifest_path)[1],
            self.bundle.local_shard_dir,
        )
        self.assertTrue(check["ok"], msg=json.dumps(check, ensure_ascii=False, indent=2))

    def test_resume_boundary_and_no_ready_duplication(self):
        resume = self.ctx["result"]["resume"]
        self.assertEqual(resume["resume_shard_ids"], self.truth["resume_shard_ids"])
        self.assertEqual(resume["checkpoint"]["after_shard_id"],
                         self.truth["interrupt"]["resume_after_shard_id"])
        for item in resume["resume_list"]:
            self.assertNotEqual(item["state_at_decision"], "ready")
        first_prefix = self.truth["order"][: self.truth["interrupt"]["resume_from_order_index"]]
        self.assertFalse(set(first_prefix) & set(resume["resume_shard_ids"]))

    def test_fallback_and_hard_failure_outcomes(self):
        fb = {item["shard_id"]: item for item in self.ctx["result"]["fallbacks"]}
        for sid in self.truth["fallback_recovered_shard_ids"]:
            self.assertIn(sid, fb)
            self.assertEqual(fb[sid]["post_switch_verification"], "verified_ok")
            self.assertTrue(fb[sid]["backup_digest_match"])
        failed = {item["shard_id"] for item in self.ctx["result"]["final_failures"]}
        self.assertTrue(set(self.truth["final_failed_shard_ids"]) <= failed)
        blocked = {
            item["affected_shard"]
            for item in self.ctx["result"]["downstream_affected"]
        }
        self.assertTrue(set(self.truth["blocked_downstream_ids"]) <= blocked)

    def test_ledger_reload_restores_state(self):
        reloaded = Ledger.load(self.bundle.ledger_path)
        self.assertEqual(set(reloaded.data.keys()), set(self.ctx["ledger"].data.keys()))
        self.assertEqual(len(reloaded.all_shard_records()), self.credential["manifest_shard_count"])
        for sid, record in self.ctx["ledger"].all_shard_records().items():
            self.assertEqual(reloaded.shard_record(sid)["status"], record["status"])
            self.assertEqual(reloaded.shard_record(sid).get("ready_at"), record.get("ready_at"))
        self.assertIsNotNone(reloaded.data["credential"])
        self.assertTrue(self.ctx["restore_check"]["ok"])

    def test_verify_command_artifacts(self):
        verification = verify_existing()
        self.assertTrue(verification["ok"])
        self.assertTrue(verification["ledger_check"]["consistent"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
