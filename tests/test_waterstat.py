"""waterstat 流水线单元/集成测试（标准库 unittest，可直接 `python -m unittest`）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from waterstat.audit import independent_joint_selectivity, run_audit
from waterstat.config import (
    CorrelationConfig,
    GenConfig,
    PipelineConfig,
    StatsProfile,
)
from waterstat.correlation import compute_correlation, pearson
from waterstat.db import connect
from waterstat.generator import generate_dataset, write_database
from waterstat.histograms import build_histograms
from waterstat.multicol import build_pair_stats, evaluate_pair_range
from waterstat.pipeline import run_pipeline
from waterstat.snapshot import atomic_write_json, write_snapshot


def small_gen(**overrides) -> GenConfig:
    params = dict(seed=7, n_households=24, n_batches=12, n_rows=1500, n_queries=12)
    params.update(overrides)
    return GenConfig(**params)


class TestDeterministicGenerator(unittest.TestCase):
    def test_same_seed_produces_identical_records_and_queries(self):
        cfg = small_gen()
        ds1 = generate_dataset(cfg)
        ds2 = generate_dataset(cfg)
        self.assertEqual(ds1.readings_sha256, ds2.readings_sha256)
        self.assertEqual(ds1.records, ds2.records)
        self.assertEqual(ds1.queries, ds2.queries)

    def test_different_seed_changes_hash(self):
        ds1 = generate_dataset(small_gen(seed=1))
        ds2 = generate_dataset(small_gen(seed=2))
        self.assertNotEqual(ds1.readings_sha256, ds2.readings_sha256)

    def test_database_rows_match_generated_records(self):
        cfg = small_gen()
        ds = generate_dataset(cfg)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "water_meters.db"
            write_database(ds, db_path)
            conn = connect(db_path, read_only=True)
            try:
                count = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
                self.assertEqual(count, cfg.n_rows)
                rows = conn.execute(
                    "SELECT household_code, meter_id, batch_no, reading, "
                    "inspection_result FROM readings ORDER BY id"
                ).fetchall()
                for row, record in zip(rows, ds.records):
                    self.assertEqual(row[0], record["household_code"])
                    self.assertEqual(row[1], record["meter_id"])
                    self.assertEqual(row[2], record["batch_no"])
                    self.assertAlmostEqual(row[3], record["reading"], places=6)
                    self.assertEqual(row[4], record["inspection_result"])
                qcount = conn.execute("SELECT COUNT(*) FROM query_specs").fetchone()[0]
                self.assertEqual(qcount, cfg.n_queries)
            finally:
                conn.close()


class TestCorrelation(unittest.TestCase):
    def test_pearson_known_relations(self):
        x = np.arange(100, dtype=float)
        self.assertAlmostEqual(pearson(x, 2 * x + 1), 1.0, places=10)
        self.assertAlmostEqual(pearson(x, np.zeros_like(x)), 0.0, places=10)

    def test_strong_skew_pair_detected_and_independent_pair_weak(self):
        with tempfile.TemporaryDirectory() as tmp:
            strong = generate_dataset(small_gen(seed=11, skew=1.0, n_rows=3000))
            db_strong = Path(tmp) / "strong.db"
            write_database(strong, db_strong)
            conn = connect(db_strong, read_only=True)
            try:
                corr = compute_correlation(conn, CorrelationConfig(strong_threshold=0.6))
                pair = next(
                    p for p in corr["pairs_ranked"]
                    if p["pair_id"] == "household_code__batch_no"
                )
                self.assertGreater(pair["coefficient"], 0.9)
                self.assertTrue(pair["strong"])
                strong_ids = [p["pair_id"] for p in corr["strong_pairs"]]
                self.assertIn("household_code__batch_no", strong_ids)
            finally:
                conn.close()

            weak = generate_dataset(
                small_gen(seed=12, skew=0.0, n_households=60, n_rows=6000)
            )
            db_weak = Path(tmp) / "weak.db"
            write_database(weak, db_weak)
            conn = connect(db_weak, read_only=True)
            try:
                corr = compute_correlation(conn, CorrelationConfig())
                pair = next(
                    p for p in corr["pairs_ranked"]
                    if p["pair_id"] == "household_code__batch_no"
                )
                self.assertLess(pair["coefficient"], 0.3)
            finally:
                conn.close()


class TestMultiColStats(unittest.TestCase):
    def _build_conn(self, tmp: Path, seed: int = 5) -> tuple:
        ds = generate_dataset(small_gen(seed=seed))
        db_path = tmp / "stats.db"
        write_database(ds, db_path)
        conn = connect(db_path)
        corr = compute_correlation(conn, CorrelationConfig())
        corr_value = next(
            p["coefficient"]
            for p in corr["pairs_ranked"]
            if p["pair_id"] == "household_code__batch_no"
        )
        hist = build_histograms(conn)
        return conn, ds, corr_value, hist

    def test_fine_monthly_stats_reproduce_hb_counts_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn, ds, corr_value, hist = self._build_conn(Path(tmp))
            try:
                fine = StatsProfile(
                    name="fine", numeric_bucket_count=12,
                    memory_budget_bytes=10_000_000,
                    rare_cell_count_threshold=0, merge_group_max_members=12,
                )
                stats = build_pair_stats(
                    conn, "household_code", "batch_no",
                    corr_value=corr_value, profile=fine, version=2, seed=7,
                )
                self.assertEqual(stats["approx_groups"], [])
                for query in ds.queries:
                    preds = {p["column"]: p for p in query["predicates"]}
                    result = evaluate_pair_range(
                        stats,
                        preds["household_code"]["value"],
                        preds["batch_no"]["lo"],
                        preds["batch_no"]["hi"],
                        histograms=hist,
                    )
                    self.assertLessEqual(
                        abs(result["pair_rows_est"] - query["embedded_hb_rows"]),
                        1e-6,
                        msg=query["query_id"],
                    )
            finally:
                conn.close()

    def test_budget_merge_is_reproducible_and_marks_approx(self):
        with tempfile.TemporaryDirectory() as tmp:
            conn, _ds, corr_value, _hist = self._build_conn(Path(tmp), seed=9)
            try:
                coarse = StatsProfile(
                    name="coarse-budget", numeric_bucket_count=4,
                    memory_budget_bytes=600, rare_cell_count_threshold=3,
                    merge_group_max_members=12,
                )
                stats_a = build_pair_stats(
                    conn, "household_code", "batch_no",
                    corr_value=corr_value, profile=coarse, version=1, seed=7,
                )
                stats_b = build_pair_stats(
                    conn, "household_code", "batch_no",
                    corr_value=corr_value, profile=coarse, version=1, seed=7,
                )
                self.assertGreater(len(stats_a["approx_groups"]), 0)
                self.assertEqual(
                    json.dumps(stats_a, sort_keys=True, ensure_ascii=False),
                    json.dumps(stats_b, sort_keys=True, ensure_ascii=False),
                )
                merged_keys = {
                    (m[0], m[1])
                    for group in stats_a["approx_groups"]
                    for m in group["members"]
                }
                exact_keys = {
                    (e[0], e[1]) for e in stats_a["joint_freq"]
                }
                self.assertTrue(merged_keys.isdisjoint(exact_keys))
                self.assertGreater(stats_a["memory"]["merged_cells"], 0)
            finally:
                conn.close()


class TestEndToEndPipeline(unittest.TestCase):
    def test_full_pipeline_converges_and_audit_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = PipelineConfig(root=Path(tmp), gen=small_gen(seed=21))
            summary = run_pipeline(cfg, regenerate=True)
            self.assertEqual(summary["audit"]["mismatch_count"], 0)
            self.assertTrue(summary["audit"]["all_match"])
            self.assertTrue(summary["embedded_truth_consistent_v1"])
            self.assertTrue(summary["embedded_truth_consistent_final"])
            self.assertTrue(
                summary["pair_convergence"]["all_pair_selectivity_exact_after_rebuild"]
            )
            self.assertEqual(
                summary["reconciliation_final_summary"]["partition_mismatch_count"], 0
            )
            self.assertGreater(
                summary["reconciliation_v1_summary"]["partition_mismatch_count"], 0
            )
            rebuilt_pairs = {r["pair_id"]: (r["version_before"], r["version_after"])
                             for r in summary["rebuilt"]}
            self.assertEqual(
                rebuilt_pairs["household_code__batch_no"], (1, 2)
            )
            retained = {r["pair_id"]: r["version"] for r in summary["retained"]}
            self.assertEqual(retained["household_code__meter_id"], 1)
            self.assertEqual(retained["meter_id__batch_no"], 1)
            self.assertIsNotNone(summary["convergence"]["first_recovered_query_id"])
            snap = json.loads(cfg.snapshot_path.read_text(encoding="utf-8"))
            changes = snap["snapshot_meta"]["version_changes_detected"]
            self.assertIn(
                ("household_code__batch_no", 1, 2),
                {(c["pair_id"], c["from_version"], c["to_version"]) for c in changes},
            )
            self.assertIn("stats_objects_v1", snap)
            leftovers = list(cfg.snapshot_dir.glob(".*.tmp"))
            self.assertEqual(leftovers, [])

    def test_audit_detects_tampered_main_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = PipelineConfig(root=root, gen=small_gen(seed=33))
            run_pipeline(cfg, regenerate=True)
            estimates_path = root / "output" / "estimates_final.json"
            payload = json.loads(estimates_path.read_text(encoding="utf-8"))
            payload["estimates"][0]["pair_selectivity"] += 0.5
            tampered = root / "output" / "estimates_tampered.json"
            atomic_write_json(tampered, payload)
            report_path = root / "output" / "audit_tampered.json"
            report = run_audit(
                stats_path=root / "output" / "stats_objects.json",
                queries_path=root / "output" / "queries.json",
                estimates_path=tampered,
                report_path=report_path,
                tol=1e-6,
            )
            self.assertGreaterEqual(report["mismatch_count"], 1)
            mismatch = report["mismatches"][0]
            self.assertTrue(mismatch["stats_object_id"])
            self.assertTrue(mismatch["predicate_combo"])


class TestSnapshotAtomicReplace(unittest.TestCase):
    def test_version_change_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "snap" / "snapshot.json"
            atomic_write_json(path, {"stats_objects": [{"pair_id": "p", "version": 1}]})
            info = write_snapshot(
                path, {"stats_objects": [{"pair_id": "p", "version": 2}]}
            )
            self.assertEqual(
                info["version_changes"],
                [{"pair_id": "p", "from_version": 1, "to_version": 2,
                  "stats_id": "ST-p-v2"}],
            )
            self.assertTrue(path.exists())
            self.assertEqual(list(Path(tmp).rglob(".*.tmp")), [])


class TestIndependentAuditFunction(unittest.TestCase):
    def test_independent_recompute_matches_fine_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = PipelineConfig(root=Path(tmp), gen=small_gen(seed=44))
            run_pipeline(cfg, regenerate=True)
            stats_payload = json.loads(
                (Path(tmp) / "output" / "stats_objects.json").read_text(encoding="utf-8")
            )
            stats = next(
                o for o in stats_payload["stats_objects"]
                if o["pair_id"] == "household_code__batch_no"
            )
            queries = json.loads(
                (Path(tmp) / "output" / "queries.json").read_text(encoding="utf-8")
            )
            for query in queries:
                preds = {p["column"]: p for p in query["predicates"]}
                result = independent_joint_selectivity(
                    stats,
                    preds["household_code"]["value"],
                    preds["batch_no"]["lo"],
                    preds["batch_no"]["hi"],
                )
                self.assertEqual(result["status"], "ok")
                self.assertAlmostEqual(
                    result["rows"], query["embedded_hb_rows"], places=6,
                    msg=query["query_id"],
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
