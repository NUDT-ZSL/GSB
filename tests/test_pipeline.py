"""端到端与关键规则的标准库 unittest（可重复运行，不依赖网络）。"""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lab_sched.acceptance import run_pipeline  # noqa: E402
from lab_sched.generator import generate  # noqa: E402
from lab_sched.model import canonical_json  # noqa: E402
from lab_sched.normalize import normalize_raw  # noqa: E402
from lab_sched.reference import run_reference  # noqa: E402
from lab_sched.storage import Store  # noqa: E402


class PipelineAcceptanceTests(unittest.TestCase):
    def test_default_seed_full_acceptance(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lab_test_") as tmp:
            result = run_pipeline(seed=20261203, out_dir=tmp,
                                  db_path=pathlib.Path(tmp) / "t.db")
            failed = [c for c in result["checks"] if not c["passed"]]
            self.assertEqual(failed, [], msg="\n".join(
                f"FAIL {c['name']}: {c['detail']}" for c in failed))
            self.assertTrue(result["all_passed"])

    def test_seed_determinism_and_reference_rebuild(self) -> None:
        raw_a = generate(7)
        raw_b = generate(7)
        self.assertEqual(canonical_json(raw_a.to_dict()), canonical_json(raw_b.to_dict()))
        norm_a = normalize_raw(raw_a)
        norm_b = normalize_raw(raw_b)
        ref_a = run_reference(norm_a.bundle)["trace"]
        ref_b = run_reference(norm_b.bundle)["trace"]
        self.assertEqual(ref_a["checkpoint_times"], ref_b["checkpoint_times"])
        self.assertEqual(ref_a["admission_order"], ref_b["admission_order"])
        self.assertEqual(len(norm_a.diffs), len(norm_b.diffs))

    def test_other_seeds_still_match_reference(self) -> None:
        from lab_sched.engine import run_simulation
        from lab_sched.compare import compare_traces
        for seed in (1, 42, 999):
            raw = generate(seed)
            norm = normalize_raw(raw)
            main = run_simulation(norm.bundle, norm=norm, run_id=f"seed{seed}")
            ref = run_reference(norm.bundle)["trace"]
            report = compare_traces(main.trace_view(), ref, "main", "ref")
            self.assertTrue(report["matched"],
                            msg=f"seed={seed} mismatches={report['mismatches'][:3]}")

    def test_sqlite_query_basis(self) -> None:
        with tempfile.TemporaryDirectory(prefix="lab_db_") as tmp:
            db = pathlib.Path(tmp) / "q.db"
            result = run_pipeline(seed=20261203, out_dir=tmp, db_path=db)
            store = Store(str(db))
            try:
                rows = store.query_decisions("T-A03", at_time=60)
                self.assertTrue(rows)
                self.assertEqual(rows[-1]["task_id"], "T-A03")
                self.assertTrue(any(r["decision"] == "queue" for r in rows))
                counts = store.table_counts()
                self.assertGreater(counts["decisions"], 100)
                self.assertGreater(counts["ledger_entries"], 100)
                self.assertEqual(counts["recompute_scenarios"],
                                 len(result["incremental_outcomes"]))
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
