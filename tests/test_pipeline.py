"""端到端与异常路径测试（仅依赖标准库 + numpy + scikit-learn）。"""

from __future__ import annotations

import io
import json
import pathlib
import contextlib
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from orchard_maturity import cli
from orchard_maturity.acceptance import run_acceptance, spearman_correlation
from orchard_maturity.config import default_config, validate_config
from orchard_maturity.data import (
    GeneratedSample,
    prepare_dataset,
    preprocess_sample,
    generate_sample,
)
from orchard_maturity.decisions import evaluate_chunk
from orchard_maturity.errors import (
    AllRowsIllegalError,
    EmptyAdjacencyGraphError,
    EmptyFeatureColumnError,
    InvalidConvergenceThresholdError,
)
from orchard_maturity.experiment import run_experiment
from orchard_maturity.graph import build_symmetric_knn_graph, restarted_propagation
from orchard_maturity.pipeline import execute_pipeline
from orchard_maturity.storage import ResultStore, load_artifact


def small_config(tmp: pathlib.Path, **overrides) -> dict:
    cfg = default_config()
    cfg["generator"].update({"n_chunks": 260, "illegal_rows": 8, "missing_rate": 0.02})
    cfg["experiment"].update({"seed_ratios": [0.05, 0.1], "prop_rounds": [3, 15]})
    cfg["output"]["results_dir"] = str(tmp / "results")
    cfg.update(overrides)
    validate_config(cfg)
    return cfg


class TestDataPreparation(unittest.TestCase):
    def test_generator_shapes_and_truth(self):
        cfg = small_config(pathlib.Path(tempfile.mkdtemp()))
        sample = generate_sample(cfg)
        self.assertEqual(sample.raw_features.shape, (260, 5))
        self.assertEqual(len(sample.chunk_ids), 260)
        self.assertEqual(len(set(sample.chunk_ids)), 260)
        self.assertTrue(set(np.unique(sample.labels)).issubset({0, 1, 2}))
        self.assertTrue(np.all((sample.ripeness >= 0) & (sample.ripeness <= 1)))
        self.assertGreater(len(sample.missing_cells), 0)
        self.assertEqual(len(sample.injected_illegal), 8)

    def test_median_fill_and_illegal_removal(self):
        cfg = default_config()
        columns = list(cfg["features"]["columns"])
        sample = GeneratedSample(
            chunk_ids=["C000001", "C000002", "C000003"],
            raw_features=np.array([
                [1.0, 2.0, 0.0, 0.50, 0.50],
                [np.nan, 3.0, 0.1, 0.60, 0.60],
                [2.0, 4.0, 0.2, 0.70, 1.70],
            ]),
            labels=np.array([0, 1, 2]),
            ripeness=np.array([0.1, 0.5, 0.9]),
            feature_columns=columns,
            generator_seed=1,
            class_names=list(cfg["generator"]["class_names"]),
            class_names_cn=list(cfg["generator"]["class_names_cn"]),
            thresholds=[0.34, 0.68],
        )
        cleaned = preprocess_sample(sample, cfg)
        self.assertEqual(cleaned.n_samples, 2)
        self.assertEqual(cleaned.chunk_ids, ["C000001", "C000002"])
        self.assertTrue(np.all(np.isfinite(cleaned.features)))
        self.assertAlmostEqual(cleaned.features[1, 0], 1.5)
        self.assertEqual(len(cleaned.removed_rows), 1)
        self.assertEqual(cleaned.removed_rows[0]["chunk_id"], "C000003")
        self.assertEqual(cleaned.removed_rows[0]["violations"][0]["column"], "size_quantile")

    def test_empty_feature_column_raises_with_column_key(self):
        cfg = default_config()
        columns = list(cfg["features"]["columns"])
        raw = np.full((4, 5), 0.5)
        raw[:, 0] = np.nan
        sample = GeneratedSample(
            chunk_ids=["C1", "C2", "C3", "C4"], raw_features=raw,
            labels=np.array([0, 1, 2, 0]), ripeness=np.array([0.1, 0.5, 0.9, 0.2]),
            feature_columns=columns, generator_seed=1,
            class_names=list(cfg["generator"]["class_names"]),
            class_names_cn=list(cfg["generator"]["class_names_cn"]),
            thresholds=[0.34, 0.68],
        )
        with self.assertRaises(EmptyFeatureColumnError) as ctx:
            preprocess_sample(sample, cfg)
        self.assertEqual(ctx.exception.exit_code, 4)
        self.assertEqual(ctx.exception.biz_code, 1003)
        self.assertIn("color_moment_1", ctx.exception.message)
        self.assertEqual(ctx.exception.details["config_key"], "features.columns[0]")

    def test_all_rows_illegal_raises_with_chunk_ids(self):
        cfg = default_config()
        columns = list(cfg["features"]["columns"])
        raw = np.full((3, 5), 0.5)
        raw[:, 4] = 9.9
        sample = GeneratedSample(
            chunk_ids=["CBAD1", "CBAD2", "CBAD3"], raw_features=raw,
            labels=np.array([0, 1, 2]), ripeness=np.array([0.1, 0.5, 0.9]),
            feature_columns=columns, generator_seed=1,
            class_names=list(cfg["generator"]["class_names"]),
            class_names_cn=list(cfg["generator"]["class_names_cn"]),
            thresholds=[0.34, 0.68],
        )
        with self.assertRaises(AllRowsIllegalError) as ctx:
            preprocess_sample(sample, cfg)
        self.assertEqual(ctx.exception.exit_code, 5)
        self.assertEqual(ctx.exception.biz_code, 1004)
        self.assertEqual(set(ctx.exception.details["chunk_ids"]), {"CBAD1", "CBAD2", "CBAD3"})


class TestGraphAndPropagation(unittest.TestCase):
    def test_graph_and_convergence(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = small_config(pathlib.Path(tmp))
            cleaned = prepare_dataset(cfg)
            graph = build_symmetric_knn_graph(
                cleaned.features, cleaned.chunk_ids, cfg["graph"]
            )
            self.assertGreater(graph.undirected_edge_count, 0)
            row_sums = np.asarray(graph.transition.sum(axis=1)).ravel()
            np.testing.assert_allclose(row_sums, 1.0, atol=1e-9)

            from orchard_maturity.data import select_seed_indices
            seed_idx = select_seed_indices(cleaned.labels, cfg)
            prop = restarted_propagation(
                seed_idx, cleaned.labels[seed_idx], 3,
                cleaned.chunk_ids, graph, cfg["propagation"],
            )
            self.assertTrue(prop.converged)
            self.assertIsNotNone(prop.convergence_round)
            self.assertEqual(prop.unconverged_chunk_ids, [])
            np.testing.assert_allclose(prop.probabilities.sum(axis=1), 1.0, atol=1e-9)
            self.assertLess(prop.residuals[-1]["max_abs_change"], cfg["propagation"]["tol"])
            rho = spearman_correlation(cleaned.ripeness, prop.expected_class_index)
            self.assertGreater(rho, 0.8)

    def test_empty_graph_zero_rows(self):
        cfg = default_config()
        with self.assertRaises(EmptyAdjacencyGraphError) as ctx:
            build_symmetric_knn_graph(np.zeros((0, 5)), [], cfg["graph"])
        self.assertEqual(ctx.exception.exit_code, 6)
        self.assertEqual(ctx.exception.biz_code, 1005)

    def test_empty_graph_single_node(self):
        cfg = default_config()
        with self.assertRaises(EmptyAdjacencyGraphError):
            build_symmetric_knn_graph(np.array([[0.1, 0.2, 0.3, 0.4, 0.5]]),
                                      ["ONLY"], cfg["graph"])

    def test_invalid_tol_validation(self):
        cfg = default_config()
        cfg["propagation"]["tol"] = 0
        with self.assertRaises(InvalidConvergenceThresholdError) as ctx:
            validate_config(cfg)
        self.assertEqual(ctx.exception.exit_code, 3)
        self.assertEqual(ctx.exception.details["config_key"], "propagation.tol")


class TestDecisionRules(unittest.TestCase):
    def _cfg(self):
        return default_config()

    def test_accept_record_contains_required_fields(self):
        cfg = self._cfg()
        rec = evaluate_chunk(
            chunk_index=0, chunk_id="C000001",
            prop_proba=np.array([0.86, 0.10, 0.04]),
            clf_proba=np.array([0.84, 0.11, 0.05]),
            cfg=cfg, round_no=1,
        )
        for key in ("chunk_id", "pseudo_label", "confidence", "disagreement", "rule"):
            self.assertIn(key, rec)
        self.assertEqual(rec["decision"], "accept")
        self.assertEqual(rec["pseudo_label"], 0)
        self.assertIn("ACCEPT", rec["rule"])
        self.assertEqual(rec["rule"], "ACCEPT_BOUNDARY_STRICT_CONF_AND_AGREEMENT")

    def test_low_confidence_rejects(self):
        cfg = self._cfg()
        rec = evaluate_chunk(
            chunk_index=1, chunk_id="C000002",
            prop_proba=np.array([0.40, 0.38, 0.22]),
            clf_proba=np.array([0.42, 0.36, 0.22]),
            cfg=cfg, round_no=2,
        )
        self.assertEqual(rec["decision"], "reject")
        self.assertIsNone(rec["pseudo_label"])
        self.assertIn("REJECT", rec["rule"])

    def test_boundary_strict_threshold_blocks_margin_025(self):
        cfg = self._cfg()
        self.assertEqual(cfg["pseudo"]["boundary_conf_min"], 0.7)
        rec = evaluate_chunk(
            chunk_index=2, chunk_id="C000003",
            prop_proba=np.array([0.60, 0.35, 0.05]),
            clf_proba=np.array([0.61, 0.34, 0.05]),
            cfg=cfg, round_no=1,
        )
        self.assertTrue(rec["ordinal_boundary_candidate"])
        self.assertEqual(rec["effective_conf_min"], 0.7)
        self.assertEqual(rec["decision"], "reject")
        self.assertEqual(rec["rule"], "REJECT_BOUNDARY_LOW_PROP_CONFIDENCE")

    def test_high_margin_boundary_passes_strict_rule(self):
        cfg = self._cfg()
        rec = evaluate_chunk(
            chunk_index=3, chunk_id="C000004",
            prop_proba=np.array([0.90, 0.06, 0.04]),
            clf_proba=np.array([0.89, 0.07, 0.04]),
            cfg=cfg, round_no=1,
        )
        self.assertEqual(rec["decision"], "accept")
        self.assertEqual(rec["rule"], "ACCEPT_BOUNDARY_STRICT_CONF_AND_AGREEMENT")


class TestPipelineAndCLI(unittest.TestCase):
    def test_pipeline_writes_all_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            cfg = small_config(tmp_path)
            cleaned = prepare_dataset(cfg)
            run_dir = tmp_path / "run"
            outcome = execute_pipeline(cleaned, cfg, artifact_dir=run_dir, run_id="test_run")
            expected = [
                "run_manifest.json", "adoption_round_1.json", "adoption_round_2.json",
                "adoption_round_3.json", "propagation_residuals.json", "predictions.json",
                "review_priority.json", "summary.json", "classifier_final.json",
                "classifier_seed.json", "pseudo_labels.json", "features.npz",
                "removed_rows.json", "data_preprocess.json",
                "classifier_round_1.json", "classifier_round_2.json",
                "classifier_round_3.json",
            ]
            for name in expected:
                self.assertTrue((run_dir / name).exists(), f"缺少产物 {name}")
            self.assertEqual(len(outcome.predictions), cleaned.n_samples)
            counts = {c["class"]: c["count"] for c in outcome.summary["class_counts"]}
            self.assertEqual(sum(counts.values()), cleaned.n_samples)
            for item in outcome.summary["class_counts"]:
                ci = item["ci"]
                self.assertLessEqual(ci["ci_low"], ci["proportion"] + 1e-9)
                self.assertLessEqual(ci["proportion"], ci["ci_high"] + 1e-9)
            ranks = [item["review_priority_rank"] for item in outcome.review_items]
            self.assertEqual(ranks, list(range(1, len(ranks) + 1)))
            round1 = json.loads((run_dir / "adoption_round_1.json").read_text(encoding="utf-8"))
            record = round1["accepted"][0] if round1["accepted"] else round1["rejected"][0]
            self.assertIn("seed_classifier_disagreement", record)

    def test_unreliable_class_flag_when_count_below_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            cfg = small_config(tmp_path)
            cfg["final"]["min_class_count"] = 100000
            cleaned = prepare_dataset(cfg)
            outcome = execute_pipeline(cleaned, cfg, artifact_dir=tmp_path / "run_unreliable")
            self.assertTrue(outcome.summary["unreliable_classes"])
            for item in outcome.summary["class_counts"]:
                self.assertFalse(item["reliable"])
                self.assertIn("最小统计样本阈值", item["unreliable_reason"])

    def test_cli_run_query_and_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            cfg = small_config(tmp_path)
            config_path = tmp_path / "cfg.json"
            config_path.write_text(json.dumps(cfg), encoding="utf-8")
            stderr = io.StringIO()
            stdout = io.StringIO()
            with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
                rc = cli.main(["run", "--config", str(config_path)])
            self.assertEqual(rc, 0, stderr.getvalue())
            run_payload = json.loads(stdout.getvalue())
            run_id = run_payload["run_id"]

            stdout2 = io.StringIO()
            with contextlib.redirect_stdout(stdout2):
                rc_q = cli.main([
                    "query", "--results-dir", str(tmp_path / "results"),
                    "--run-id", run_id, "--round", "1", "--artifact", "adoption",
                ])
            self.assertEqual(rc_q, 0)
            queried = json.loads(stdout2.getvalue())
            self.assertEqual(queried["data"]["round"], 1)
            self.assertIn("accepted", queried["data"])
            self.assertIn("rejected", queried["data"])

            stdout3 = io.StringIO()
            with contextlib.redirect_stdout(stdout3):
                rc_l = cli.main(["list-runs", "--results-dir", str(tmp_path / "results")])
            self.assertEqual(rc_l, 0)
            listing = json.loads(stdout3.getvalue())
            self.assertGreaterEqual(listing["count"], 1)

    def test_cli_invalid_tol_returns_exit_3_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = pathlib.Path(tmp) / "bad.json"
            config_path.write_text(json.dumps({"propagation": {"tol": -1}}), encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                rc = cli.main(["run", "--config", str(config_path)])
            self.assertEqual(rc, 3)
            payload = json.loads(stderr.getvalue())
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error"]["code"], "INVALID_CONVERGENCE_THRESHOLD")
            self.assertEqual(payload["error"]["business_code"], 1002)
            self.assertEqual(payload["error"]["details"]["config_key"], "propagation.tol")

    def test_cli_missing_config_returns_exit_2(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            rc = cli.main(["run", "--config", "/nonexistent/orchard_cfg.json"])
        self.assertEqual(rc, 2)
        payload = json.loads(stderr.getvalue())
        self.assertEqual(payload["error"]["code"], "INVALID_CONFIG")

    def test_query_missing_target_returns_exit_9(self):
        with tempfile.TemporaryDirectory() as tmp:
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                rc = cli.main([
                    "query", "--results-dir", tmp,
                    "--seed-ratio", "0.999", "--prop-rounds", "1",
                ])
            self.assertEqual(rc, 9)
            payload = json.loads(stderr.getvalue())
            self.assertEqual(payload["error"]["code"], "QUERY_TARGET_NOT_FOUND")


class TestExperiment(unittest.TestCase):
    def test_experiment_matrix_and_query_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            cfg = small_config(tmp_path)
            store = ResultStore(tmp_path / "results")
            matrix = run_experiment(cfg, store)
            self.assertEqual(len(matrix["configs"]), 4)
            for row in matrix["configs"]:
                for key in ("baseline_seed_only_accuracy", "pseudo_augmented_accuracy",
                            "accuracy_gain", "accepted_pseudo_total", "pseudo_hurts",
                            "seed_ratio", "prop_rounds"):
                    self.assertIn(key, row)
                self.assertIsInstance(row["pseudo_hurts"], bool)
            self.assertTrue((pathlib.Path(matrix["configs"][0]["artifact_dir"]) / "metrics.json").exists())

            records = store.find_records(seed_ratio=0.05, prop_rounds=3)
            self.assertTrue(records)
            record, run_dir = store.resolve_run_dir(seed_ratio=0.05, prop_rounds=3)
            metrics = load_artifact(run_dir, "metrics")
            self.assertIn("accuracy_gain", metrics)


class TestAcceptance(unittest.TestCase):
    def test_acceptance_report_all_pass_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = default_config()
            store = ResultStore(pathlib.Path(tmp) / "results")
            report = run_acceptance(cfg, store)
            self.assertTrue(report["all_passed"], json.dumps(report["failed_checks"], ensure_ascii=False))
            names = {c["check"] for c in report["checks"]}
            self.assertIn("propagation_score_rank_vs_truth", names)
            self.assertIn("pseudo_label_precision_vs_truth", names)
            self.assertIn("boundary_samples_low_confidence_rejection", names)
            self.assertIn("pseudo_label_gain_over_seed_baseline", names)
            report_path = store.acceptance_dir / "acceptance_report.json"
            self.assertTrue(report_path.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
