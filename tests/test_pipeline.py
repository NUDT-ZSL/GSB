"""发酵选样组件端到端验收测试（标准库 unittest + NumPy）。"""

import json
import os
import shutil
import tempfile
import unittest

import numpy as np

from ferment_sampler.config import Config
from ferment_sampler.data import (build_sample_pool, parse_curve,
                                  feature_matrix, minmax_normalize)
from ferment_sampler.generate import generate_dataset
from ferment_sampler.selector import ActiveSelector
from ferment_sampler.similarity import SimilarityIndex


class FermentSamplerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ferment_test_")
        self.config = Config()
        self.manifest = generate_dataset(self.tmp, self.config, force=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_deterministic_split_and_pool_overview(self):
        again = generate_dataset(self.tmp, self.config, force=True)
        self.assertEqual(
            [r["batch_id"] for r in self.manifest["records"]],
            [r["batch_id"] for r in again["records"]])
        pool = build_sample_pool(self.tmp, self.config)
        self.assertEqual(len(pool["labeled_ids"]), self.config.n_labeled)
        self.assertEqual(len(pool["heldout_ids"]), self.config.n_heldout)
        self.assertEqual(len(pool["candidate_ids"]), self.config.n_candidates)
        grade_counts = np.bincount(
            list(pool["labeled_ratings"].values())
            + list(pool["heldout_ratings"].values()), minlength=3)
        self.assertTrue(np.all(grade_counts == self.config.n_labeled // 3
                               + self.config.n_heldout // 3))
        point_counts = [s.n_raw_points for s in pool["samples"].values()]
        self.assertGreaterEqual(min(point_counts), 18)

    def test_02_invalid_curves_are_non_queryable(self):
        for bid in self.manifest["invalid_ids"]:
            sample = parse_curve(
                os.path.join(self.tmp, "curves", f"{bid}.txt"), self.config)
            self.assertFalse(sample.queryable)
            self.assertTrue(sample.invalid_reasons)
        pool = build_sample_pool(self.tmp, self.config)
        scored = ActiveSelector(self.tmp, self.config, run_name="t")
        state = scored.run()
        listed = {x["batch_id"]
                  for r in state["rounds"] for x in r["non_queryable"]}
        self.assertEqual(set(self.manifest["invalid_ids"]), listed)
        chosen = {b for r in state["rounds"]
                  for b in r["selected_batch_ids"]}
        self.assertFalse(chosen & set(self.manifest["invalid_ids"]))

    def test_03_top_scores_hit_true_hard_batches(self):
        selector = ActiveSelector(self.tmp, self.config, run_name="hit")
        state = selector.run()
        hard_candidates = {
            r["batch_id"] for r in self.manifest["records"]
            if r["marker"] == "hard" and r["role"] == "candidate"}
        first_round = state["rounds"][0]
        ranked = sorted(first_round["scoring"],
                        key=lambda s: -s["penalized_score"])
        top_k = {s["batch_id"] for s in ranked[: self.config.batch_size]}
        self.assertTrue(top_k <= hard_candidates)
        # 第一轮清单的两个分量必须各自落于 [0,1] 且同时存在。
        for item in first_round["selection"]:
            self.assertGreaterEqual(item["entropy_component"], 0.0)
            self.assertGreaterEqual(item["disagreement_component"], 0.0)
            self.assertLessEqual(item["entropy_component"], 1.0)

    def test_04_probabilities_and_components_listed(self):
        selector = ActiveSelector(self.tmp, self.config, run_name="prob")
        state = selector.run()
        for record in state["rounds"]:
            for item in record["scoring"]:
                self.assertEqual(len(item["probabilities"]), 3)
                self.assertAlmostEqual(sum(item["probabilities"]), 1.0,
                                       places=5)
                expected = (self.config.entropy_weight
                            * item["entropy_component"]
                            + self.config.disagreement_weight
                            * item["disagreement_component"]) \
                    / (self.config.entropy_weight
                       + self.config.disagreement_weight)
                self.assertAlmostEqual(item["raw_score"],
                                       round(expected, 6), places=5)

    def test_05_duplicate_groups_downweighted_and_not_reselected(self):
        long_config = Config(accuracy_target=0.999)
        selector = ActiveSelector(self.tmp, long_config, run_name="dup")
        state = selector.run()
        all_downweighted = [(r["round"], dw)
                            for r in state["rounds"]
                            for dw in r["downweights"]]
        self.assertTrue(all_downweighted)
        for _, dw in all_downweighted:
            self.assertGreater(dw["penalty"], 0.0)
            self.assertTrue(dw["references"])
            for ref in dw["references"]:
                self.assertLess(ref["distance"],
                                long_config.similarity_threshold)
        selected = [b for r in state["rounds"]
                    for b in r["selected_batch_ids"]]
        self.assertEqual(len(selected), len(set(selected)))
        for members in self.manifest["duplicate_clusters"].values():
            self.assertLessEqual(
                len(set(members) & set(selected)), 1,
                f"同群 {members} 出现重复入选")

    def test_06_similarity_index_uses_minmax_distance(self):
        pool = build_sample_pool(self.tmp, self.config)
        ids = [b for b in sorted(pool["samples"])
               if pool["samples"][b].queryable][:20]
        features = feature_matrix(pool["samples"], ids, self.config)
        index = SimilarityIndex(ids, features, self.config)
        normalized = minmax_normalize(features)
        i, j = 0, 1
        expected = float(np.linalg.norm(normalized[i] - normalized[j]))
        self.assertAlmostEqual(index.distance(ids[i], ids[j]),
                               expected, places=6)

    def test_07_stagnation_detection_strict_negative(self):
        strict = Config(strict_negative_stop=True)
        selector = ActiveSelector(self.tmp, strict, run_name="strict")
        state = selector.run()
        negatives = [r for r in state["rounds"]
                     if r["uncertainty_reduction"] is not None
                     and r["uncertainty_reduction"] < 0]
        if negatives:
            self.assertTrue(negatives[-1]["stagnation"])
            self.assertEqual(state["stop_reason"], "采集停滞")

    def test_08_accuracy_curve_and_stop_conditions(self):
        selector = ActiveSelector(self.tmp, self.config, run_name="stop")
        state = selector.run()
        self.assertEqual(len(state["accuracy_curve"]), state["stop_round"])
        self.assertEqual(len(state["uncertainty_curve"]), state["stop_round"])
        last = state["accuracy_curve"][-1]
        if state["stop_reason"] == "准确率达到门槛":
            self.assertGreaterEqual(last, self.config.accuracy_target)
        self.assertIn(state["stop_reason"], {
            "准确率达到门槛", "标注预算耗尽", "采集停滞",
            "达到最大轮次", "候选池已空（剩余批次均不可查询）"})

    def test_09_resume_gives_identical_result(self):
        long_config = Config(accuracy_target=0.999)
        full_selector = ActiveSelector(self.tmp, long_config, run_name="full")
        full_state = full_selector.run()

        snap_path = os.path.join(self.tmp, "runs", "partial", "state.json")
        os.makedirs(os.path.dirname(snap_path), exist_ok=True)
        with open(full_selector.state_path, encoding="utf-8") as fh:
            snap = json.load(fh)
        snap["rounds"] = full_state["rounds"][:2]
        snap["revealed_labels"] = {
            x["batch_id"]: x["revealed_grade"]
            for r in full_state["rounds"][:2]
            for x in r["selection"]}
        with open(snap_path, "w", encoding="utf-8") as fh:
            json.dump(snap, fh, ensure_ascii=False)

        resumed = ActiveSelector(self.tmp, long_config,
                                 run_name="partial").run()
        for a, b in zip(resumed["rounds"], full_state["rounds"]):
            self.assertEqual(a["uncertainty_total"], b["uncertainty_total"])
            self.assertEqual(a["heldout_accuracy"], b["heldout_accuracy"])
            self.assertEqual(
                [x["batch_id"] for x in a["selection"]],
                [x["batch_id"] for x in b["selection"]])
            self.assertEqual(a["downweights"], b["downweights"])
        self.assertEqual(resumed["stop_reason"], full_state["stop_reason"])

    def test_10_rerun_reads_record_without_consuming_budget(self):
        selector = ActiveSelector(self.tmp, self.config, run_name="idempotent")
        first = selector.run()
        second = ActiveSelector(self.tmp, self.config,
                                run_name="idempotent").run()
        self.assertEqual(first["stop_round"], second["stop_round"])
        self.assertEqual(first["stop_reason"], second["stop_reason"])
        self.assertEqual(first["accuracy_curve"], second["accuracy_curve"])


if __name__ == "__main__":
    unittest.main()
