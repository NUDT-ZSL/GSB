"""端到端测试：覆盖固定种子复现、特征依据、零方差、GMM、过渡、
异常工序归因、独立参考复核与档案重读。"""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

import numpy as np

from wafer_gmm import reference as reference_mod
from wafer_gmm.attribution import (
    assign_wafers,
    identify_anomalies,
    summarize_processes,
)
from wafer_gmm.archive import load_archive, verify_archive
from wafer_gmm.config import Config, load_config
from wafer_gmm.features import build_feature_matrix, build_feature_names, feature_dimension
from wafer_gmm.gmm import select_components
from wafer_gmm.generator import generate_batch
from wafer_gmm.pipeline import (
    hidden_label_agreement,
    run_pipeline,
    transition_detection_report,
)
from wafer_gmm.scaling import Standardizer


def small_config(tmp_path) -> Config:
    cfg = copy.deepcopy(load_config("config/default_config.json").raw)
    cfg["generation"]["n_wafers"] = 60
    cfg["gmm"]["k_min"] = 2
    cfg["gmm"]["k_max"] = 3
    cfg["gmm"]["n_init"] = 2
    cfg["archive"]["dir"] = str(Path(tmp_path) / "archive")
    return Config(cfg, None)


class ReproducibilityTest(unittest.TestCase):
    def test_deterministic_generation(self):
        cfg = load_config("config/default_config.json")
        first = generate_batch(cfg)
        second = generate_batch(cfg)
        self.assertEqual(len(first), len(second))
        for a, b in zip(first, second):
            self.assertEqual(a.wafer_id, b.wafer_id)
            np.testing.assert_array_equal(a.coordinates, b.coordinates)
            self.assertEqual(a.point_labels, b.point_labels)
            self.assertEqual(a.defect_types, b.defect_types)
            self.assertEqual(a.process_steps, b.process_steps)
            self.assertEqual(a.hidden_pattern, b.hidden_pattern)

    def test_point_labels_match_patterns(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        valid = {"RANDOM", "RING", "EDGE", "CLUSTER"}
        for wafer in wafers:
            self.assertEqual(len(wafer.point_labels), wafer.coordinates.shape[0])
            if wafer.hidden_pattern == "TRANSITION":
                self.assertTrue(set(wafer.transition_components).issubset(valid))
                self.assertTrue(set(wafer.point_labels).issubset(valid))
            else:
                self.assertTrue(set(wafer.point_labels) == {wafer.hidden_pattern})


class FeatureTest(unittest.TestCase):
    def test_dimension_and_basis(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, names, bases = build_feature_matrix(cfg, wafers)
        n_sec = int(cfg.get("features", "n_sectors"))
        n_ring = int(cfg.get("features", "n_rings"))
        n_type = len(cfg.get("generation", "defect_types"))
        self.assertEqual(matrix.shape, (len(wafers), n_sec * n_ring + n_type))
        self.assertEqual(feature_dimension(cfg), n_sec * n_ring + n_type)
        self.assertEqual(names, build_feature_names(cfg))
        basis = bases[0]
        # 密度单元计数之和等于缺陷总数；类型比之和为 1。
        self.assertAlmostEqual(basis.cell_counts.sum(),
                               wafers[0].coordinates.shape[0], places=6)
        np.testing.assert_allclose(basis.type_ratios.sum(), 1.0, rtol=1e-12)
        np.testing.assert_allclose(basis.cell_densities,
                                   basis.cell_counts / basis.cell_areas)


class ScalingTest(unittest.TestCase):
    def test_constant_column_handling(self):
        cfg = load_config("config/default_config.json")
        rng = np.random.default_rng(0)
        x = rng.normal(size=(20, 5))
        x[:, 3] = 7.0  # 全样本常数列
        standardizer = Standardizer.fit(cfg, x)
        self.assertTrue(bool(standardizer.constant_mask[3]))
        z = standardizer.transform(x)
        self.assertTrue(np.all(np.isfinite(z)))
        # 常数列标准化后为 0，尺度使用稳定替代值。
        np.testing.assert_allclose(z[:, 3], 0.0, atol=1e-12)
        self.assertEqual(standardizer.scale[3],
                         float(cfg.get("scaling", "constant_scale")))

    def test_parameters_recomputable(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        std_a = Standardizer.fit(cfg, matrix)
        std_b = Standardizer.fit(cfg, matrix)
        np.testing.assert_array_equal(std_a.mean, std_b.mean)
        np.testing.assert_array_equal(std_a.scale, std_b.scale)


class GmmTest(unittest.TestCase):
    def test_selection_range_and_curve(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        ks = [row["k"] for row in selection.curve]
        self.assertEqual(ks, list(range(
            int(cfg.get("gmm", "k_min")), int(cfg.get("gmm", "k_max")) + 1)))
        self.assertIn(selection.selected_k, ks)
        model = selection.models[selection.selected_k]
        np.testing.assert_allclose(model.weights.sum(), 1.0, rtol=1e-9)
        for cov in model.covariances:
            np.testing.assert_allclose(cov, cov.T, atol=1e-9)
            self.assertGreater(np.linalg.slogdet(cov)[0], 0)

    def test_posterior_normalization_and_transition(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        model = selection.models[selection.selected_k]
        assignments = assign_wafers(
            model, z, [w.wafer_id for w in wafers], cfg)
        tol = float(cfg.get("gmm", "posterior_sum_tol"))
        for row in assignments:
            self.assertLessEqual(abs(sum(row["posterior"]) - 1.0), tol)
            self.assertGreaterEqual(row["posterior_gap"], 0.0)
            self.assertIn(row["is_transition"], (True, False))


class ReferenceTest(unittest.TestCase):
    def test_reference_matches_main(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        model = selection.models[selection.selected_k]
        report = reference_mod.cross_check(
            model, z, [w.wafer_id for w in wafers],
            cfg, int(cfg.get("master_seed")))
        self.assertTrue(report["consistent"], report["mismatches"])
        ref_selection = reference_mod.reference_select_k(
            z, cfg, int(cfg.get("master_seed")))
        self.assertEqual(ref_selection["selected_k"], selection.selected_k)

    def test_synthetic_single_and_transition(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        model = selection.models[selection.selected_k]
        pair = reference_mod.softest_boundary_pair(model)
        synthetic = reference_mod.make_synthetic_wafers(
            {f"c{pair[0]}": model.means[pair[0]],
             f"c{pair[1]}": model.means[pair[1]]},
            (f"c{pair[0]}", f"c{pair[1]}"), cfg,
            int(cfg.get("master_seed")),
            covariances={
                f"c{pair[0]}": model.covariances[pair[0]],
                f"c{pair[1]}": model.covariances[pair[1]],
            })
        main_p = model.predict_proba(synthetic["x"])
        ref_model = reference_mod.fit_reference_gmm(
            z, model.means.shape[0], cfg, int(cfg.get("master_seed")))
        ref_p = ref_model.predict_proba(synthetic["x"])
        np.testing.assert_allclose(main_p, ref_p, atol=1e-7, rtol=1e-7)
        kinds = np.asarray(synthetic["kinds"])
        self.assertIn("single", kinds)
        self.assertIn("transition", kinds)

    def test_cross_check_detects_mismatch(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        model = selection.models[selection.selected_k]
        perturbed = copy.deepcopy(model)
        perturbed.means[0] += 0.5
        report = reference_mod.cross_check(
            perturbed, z, [w.wafer_id for w in wafers],
            cfg, int(cfg.get("master_seed")))
        self.assertFalse(report["consistent"])
        self.assertTrue(len(report["mismatches"]) >= 1)
        self.assertIn(report["mismatches"][0]["dimension"],
                      {"weights", "means", "covariances", "posterior",
                       "assignment"})


class AttributionTest(unittest.TestCase):
    def test_anomaly_and_process_summary(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        model = selection.models[selection.selected_k]
        assignments = assign_wafers(
            model, z, [w.wafer_id for w in wafers], cfg)
        anomalies = identify_anomalies(assignments, model, cfg)
        summary = summarize_processes(wafers, assignments, anomalies, cfg)
        minor_threshold = float(
            cfg.get("attribution", "minor_component_weight"))
        for anomaly in anomalies:
            self.assertTrue(
                model.weights[anomaly["component"]] < minor_threshold
                or anomaly["is_transition"])
        kinds = {s["attribution_type"]
                 for s in summary["attribution_suggestions"]}
        self.assertTrue(kinds.issubset(
            {"single_process_concentrated", "multi_process_mixed"}))
        for row in summary["process_table"]:
            self.assertEqual(
                row["n_wafers"],
                sum(row["component_counts"].values()))


class HiddenLabelTest(unittest.TestCase):
    def test_agreement_is_high(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        assignments = assign_wafers(
            selection.models[selection.selected_k],
            z, [w.wafer_id for w in wafers], cfg)
        agreement = hidden_label_agreement(wafers, assignments)
        self.assertGreaterEqual(agreement["agreement_rate"], 0.85)

    def test_transition_detection_report(self):
        cfg = load_config("config/default_config.json")
        wafers = generate_batch(cfg)
        matrix, _, _ = build_feature_matrix(cfg, wafers)
        z = Standardizer.fit(cfg, matrix).transform(matrix)
        selection = select_components(z, cfg, int(cfg.get("master_seed")))
        assignments = assign_wafers(
            selection.models[selection.selected_k],
            z, [w.wafer_id for w in wafers], cfg)
        report = transition_detection_report(wafers, assignments)
        self.assertGreater(report["n_hidden_transition"], 0)
        self.assertEqual(
            report["true_positive"] + report["false_negative"],
            report["n_hidden_transition"])
        self.assertEqual(
            report["true_positive"] + report["false_positive"],
            report["n_flagged_transition"])


class ArchiveTest(unittest.TestCase):
    def test_roundtrip_recomputes_decisions(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            cfg = small_config(tmp)
            result = run_pipeline(cfg)
            arrays, payload = load_archive(result["archive_dir"])
            self.assertEqual(payload["component_selection"]["selected_k"],
                             result["selected_k"])
            self.assertEqual(arrays["gmm_means"].dtype, np.float64)
            report = verify_archive(result["archive_dir"], cfg)
            self.assertTrue(report["scaling_recomputed_match"])
            self.assertTrue(report["assignment_recomputed_match"])
            self.assertTrue(report["anomaly_flag_match"])
            self.assertIsNone(report["first_mismatch"])


if __name__ == "__main__":
    unittest.main()
