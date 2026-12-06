import tempfile
import unittest
from pathlib import Path

from cache_kernel.acceptance import run_acceptance
from cache_kernel.generator import DEFAULT_SEED, generate_dataset
from cache_kernel.util import read_json


class KernelAcceptanceTests(unittest.TestCase):
    def test_seed_is_byte_reproducible_and_acceptance_passes(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".kernel-test-", dir=Path.cwd()) as tmp_name:
            tmp = Path(tmp_name)
            first = tmp / "seed-a"
            second = tmp / "seed-b"
            generate_dataset(first, DEFAULT_SEED)
            generate_dataset(second, DEFAULT_SEED)

            first_files = {
                path.relative_to(first): path.read_bytes()
                for path in (first / "scenarios").rglob("*") if path.is_file()
            }
            second_files = {
                path.relative_to(second): path.read_bytes()
                for path in (second / "scenarios").rglob("*") if path.is_file()
            }
            self.assertEqual(set(first_files), set(second_files))
            for relative, content in first_files.items():
                self.assertEqual(content, second_files[relative])

            first_manifest = read_json(first / "manifest.json")
            second_manifest = read_json(second / "manifest.json")
            first_manifest["output_root"] = "<output>"
            second_manifest["output_root"] = "<output>"
            self.assertEqual(first_manifest, second_manifest)

            report = run_acceptance(
                first,
                runs_root=tmp / "runs",
                ledger_root=tmp / "ledger",
            )
            self.assertTrue(report["ok"])
            self.assertEqual(
                {item["scenario_id"] for item in report["scenarios"]},
                {
                    "comment-only",
                    "dependency-version",
                    "build-parameter",
                    "declaration-conflict",
                },
            )

            comment_decision = read_json(tmp / "runs" / f"seed-{DEFAULT_SEED}" / "comment-only" / "decision.json")
            self.assertEqual(
                {target["target_id"] for target in comment_decision["target_decisions"]},
                {"core-service", "payment-service"},
            )
            self.assertTrue(comment_decision["account"]["test_totals"]["skipped_count"] >= 3)

            conflict_decision = read_json(
                tmp / "runs" / f"seed-{DEFAULT_SEED}" / "declaration-conflict" / "decision.json"
            )
            billing = conflict_decision["target_decisions"][0]
            self.assertEqual(billing["target_id"], "billing-service")
            self.assertEqual(billing["verdict"], "rebuild")
            self.assertTrue(billing["cache"]["cache_hit"])


if __name__ == "__main__":
    unittest.main()
