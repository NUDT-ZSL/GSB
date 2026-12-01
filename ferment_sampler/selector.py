"""主动选样轮次引擎：训练、评分、降权、选样、停止判定与记录复读。"""

import json
import os

import numpy as np

from .config import Config
from .data import (build_sample_pool, feature_matrix,
                   fit_standardizer, apply_standardizer)
from .model import (SoftmaxClassifier, stratified_folds,
                    normalized_entropy, average_total_variation,
                    composite_score)
from .similarity import SimilarityIndex


def _read_truth_grades(workdir: str) -> dict[str, str]:
    grades: dict[str, str] = {}
    with open(os.path.join(workdir, "truth.csv"), encoding="utf-8") as fh:
        lines = [line.strip().split(",") for line in fh
                 if line.strip() and not line.startswith("batch_id")]
    for parts in lines:
        grades[parts[0]] = parts[1]
    return grades


class ActiveSelector:
    def __init__(self, workdir: str, config: Config, run_name: str = "default"):
        self.workdir = workdir
        self.config = config
        self.run_dir = os.path.join(workdir, "runs", run_name)
        os.makedirs(self.run_dir, exist_ok=True)
        self.state_path = os.path.join(self.run_dir, "state.json")
        self.pool = build_sample_pool(workdir, config)
        self.samples = self.pool["samples"]
        self.truth_grade = _read_truth_grades(workdir)
        self._build_frozen_index()

    def _build_frozen_index(self) -> None:
        """在初始池上冻结相似群（含已评定批次），保证跨轮判定一致。"""
        queryable_all = [bid for bid, s in self.samples.items() if s.queryable]
        features = feature_matrix(self.samples, queryable_all, self.config)
        self.similarity = SimilarityIndex(queryable_all, features, self.config)

    def _model_inputs(self, train_ids: list[str], labels: dict[str, int]):
        x_train = feature_matrix(self.samples, train_ids, self.config)
        mean, scale = fit_standardizer(x_train)
        return apply_standardizer(x_train, mean, scale), mean, scale

    def _score_candidates(self, train_ids, labels, queryable_candidates,
                          labeled_set, score_history):
        x_train, mean, scale = self._model_inputs(train_ids, labels)
        y_train = np.array([labels[bid] for bid in train_ids])

        full_model = SoftmaxClassifier(self.config).fit(x_train, y_train)
        x_cand = apply_standardizer(
            feature_matrix(self.samples, queryable_candidates, self.config),
            mean, scale)

        full_probs = full_model.predict_proba(x_cand)
        entropy = normalized_entropy(full_probs)

        fold_probs = []
        folds = stratified_folds(y_train, self.config.n_folds, self.config.seed)
        for val_idx in folds:
            train_idx = np.setdiff1d(np.arange(len(train_ids)), val_idx)
            fold_model = SoftmaxClassifier(self.config).fit(
                x_train[train_idx], y_train[train_idx])
            fold_probs.append(fold_model.predict_proba(x_cand))
        disagreement = average_total_variation(np.stack(fold_probs, axis=0))
        scores = composite_score(entropy, disagreement, self.config)

        scored = []
        for pos, bid in enumerate(queryable_candidates):
            penalty_record = self.similarity.apply_penalty(
                bid, float(scores[pos]), labeled_set, score_history,
                self.config)
            penalty_record.update({
                "entropy_component": round(float(entropy[pos]), 6),
                "disagreement_component": round(float(disagreement[pos]), 6),
                "probabilities": [round(float(p), 6) for p in full_probs[pos]],
            })
            scored.append(penalty_record)
            score_history[bid] = float(scores[pos])
        return full_model, mean, scale, scored

    def _heldout_accuracy(self, train_ids, labels) -> float:
        x_train, mean, scale = self._model_inputs(train_ids, labels)
        y_train = np.array([labels[bid] for bid in train_ids])
        model = SoftmaxClassifier(self.config).fit(x_train, y_train)
        heldout_ids = self.pool["heldout_ids"]
        x_hold = apply_standardizer(
            feature_matrix(self.samples, heldout_ids, self.config), mean, scale)
        y_hold = np.array([self.pool["heldout_ratings"][bid]
                           for bid in heldout_ids])
        return model.score(x_hold, y_hold)

    def run(self, max_new_rounds: int | None = None) -> dict:
        state = self._load_state()
        labels = dict(self.pool["labeled_ratings"])
        # 留出批次仅用于评估，不进入训练集，也不并入标签字典。

        if state is not None:
            for bid, grade_name in state["revealed_labels"].items():
                from .generate import GRADE_NAMES
                labels[bid] = GRADE_NAMES.index(grade_name)
            round_records = state["rounds"]
        else:
            round_records = []

        selected_all = {bid for rec in round_records
                        for bid in rec["selected_batch_ids"]}
        score_history: dict[str, float] = {}
        # 按轮次顺序重放全部历史评分，完整重建每个批次最近一次原始分，
        # 保证中断续跑时冗余惩罚与一次跑完完全一致。
        for rec in sorted(round_records, key=lambda r: r["round"]):
            for item in rec["scoring"]:
                score_history[item["batch_id"]] = item["raw_score"]

        remaining_budget = (self.config.annotation_budget
                            - sum(len(r["selected_batch_ids"])
                                  for r in round_records))
        previous_uncertainty = (round_records[-1]["uncertainty_total"]
                                if round_records else None)
        no_improve_streak = sum(1 for rec in round_records[-2:]
                                if rec.get("no_substantive_drop"))
        # 续跑时若上轮记录已标记停滞/达标/预算用尽，则只复读不再消耗预算。
        terminated = bool(round_records and (
            round_records[-1].get("stagnation")
            or round_records[-1]["heldout_accuracy"] >= self.config.accuracy_target
            or remaining_budget <= 0
            or len(round_records) >= self.config.max_rounds))

        rounds_done = len(round_records)
        new_round_limit = max_new_rounds if max_new_rounds is not None \
            else self.config.max_rounds
        stop_reason = self._resume_stop_reason(round_records, remaining_budget,
                                               terminated)

        while (not terminated and rounds_done < new_round_limit
               and remaining_budget > 0):
            candidate_ids = [bid for bid in self.pool["candidate_ids"]
                             if bid not in selected_all]
            queryable = [bid for bid in candidate_ids
                         if self.samples[bid].queryable]
            non_queryable = [bid for bid in candidate_ids
                             if not self.samples[bid].queryable]
            if not queryable:
                stop_reason = "候选池已空（剩余批次均不可查询）"
                break

            # 训练集顺序必须确定：初始已评定批次排序后拼接已入选批次，
            # 否则集合迭代顺序差异会让确定性梯度下降产生不同折模型。
            train_ids = sorted(
                bid for bid in self.pool["labeled_ids"]
                if bid not in self.pool["heldout_ids"])
            train_ids += sorted(bid for bid in selected_all)
            labeled_set = set(train_ids)

            full_model, mean, scale, scored = self._score_candidates(
                train_ids, labels, queryable, labeled_set, score_history)
            heldout_acc = self._heldout_accuracy(train_ids, labels)

            uncertainty = float(np.mean([s["raw_score"] for s in scored]))
            if previous_uncertainty is None:
                reduction = None
                no_drop = False
            else:
                reduction = (previous_uncertainty - uncertainty) \
                    / previous_uncertainty if previous_uncertainty > 1e-12 else 0.0
                # 负缩减或正向缩减低于门槛都计一次“无实质下降”，
                # 连续两轮才升级为采集停滞；负缩减另打标记。
                no_drop = reduction < self.config.stagnation_epsilon
            if no_drop:
                no_improve_streak += 1
            else:
                no_improve_streak = 0

            take = min(self.config.batch_size, remaining_budget, len(queryable))
            ordered = sorted(
                scored,
                key=lambda s: (-s["penalized_score"], s["batch_id"]))
            chosen = ordered[:take]
            chosen_ids = [s["batch_id"] for s in chosen]

            from .generate import GRADE_NAMES
            round_record = {
                "round": rounds_done + 1,
                "selected_batch_ids": chosen_ids,
                "selection": [{
                    "batch_id": s["batch_id"],
                    "composite_score": s["penalized_score"],
                    "entropy_component": s["entropy_component"],
                    "disagreement_component": s["disagreement_component"],
                    "penalty": s["penalty"],
                    "revealed_grade": self.truth_grade[s["batch_id"]],
                } for s in chosen],
                "scoring": scored,
                "downweights": [{
                    "batch_id": s["batch_id"],
                    "penalty": s["penalty"],
                    "group_id": s["group_id"],
                    "references": s["references"],
                } for s in scored if s["downweighted"]],
                "non_queryable": [{
                    "batch_id": bid,
                    "reasons": self.samples[bid].invalid_reasons,
                } for bid in non_queryable],
                "uncertainty_total": round(uncertainty, 6),
                "uncertainty_reduction": (None if reduction is None
                                          else round(reduction, 6)),
                "negative_reduction": bool(reduction is not None
                                           and reduction < 0),
                "no_substantive_drop": bool(no_drop),
                "stagnation": bool(
                    (reduction is not None and reduction < 0
                     and self.config.strict_negative_stop)
                    or no_improve_streak >= 2),
                "heldout_accuracy": round(heldout_acc, 6),
                "remaining_budget_after": remaining_budget - take,
            }
            round_records.append(round_record)

            for bid in chosen_ids:
                selected_all.add(bid)
                labels[bid] = GRADE_NAMES.index(self.truth_grade[bid])
            remaining_budget -= take
            previous_uncertainty = uncertainty
            rounds_done += 1

            if heldout_acc >= self.config.accuracy_target:
                stop_reason = "准确率达到门槛"
                terminated = True
            elif remaining_budget <= 0:
                stop_reason = "标注预算耗尽"
                terminated = True
            elif round_record["stagnation"]:
                stop_reason = "采集停滞"
                terminated = True
            elif rounds_done >= self.config.max_rounds:
                stop_reason = "达到最大轮次"
                terminated = True
            else:
                continue
            break

        summary = self._finalize(round_records, labels, stop_reason)
        self._save_state(round_records, labels, summary)
        return summary

    def _finalize(self, round_records, labels, stop_reason) -> dict:
        accuracy_curve = [r["heldout_accuracy"] for r in round_records]
        uncertainty_curve = [r["uncertainty_total"] for r in round_records]
        reduction_curve = [r["uncertainty_reduction"] for r in round_records]
        return {
            "stop_round": len(round_records),
            "stop_reason": stop_reason,
            "final_heldout_accuracy": accuracy_curve[-1] if accuracy_curve else None,
            "accuracy_curve": accuracy_curve,
            "uncertainty_curve": uncertainty_curve,
            "uncertainty_reduction_curve": reduction_curve,
            "rounds": round_records,
        }

    def _resume_stop_reason(self, round_records, remaining_budget,
                            terminated) -> str:
        """续跑时依据末轮记录重建停止原因，避免覆盖历史结论。"""
        if not round_records:
            return "无可查询候选"
        last = round_records[-1]
        if last["heldout_accuracy"] >= self.config.accuracy_target:
            return "准确率达到门槛"
        if last.get("stagnation"):
            return "采集停滞"
        if remaining_budget <= 0:
            return "标注预算耗尽"
        if len(round_records) >= self.config.max_rounds:
            return "达到最大轮次"
        return "继续未完成轮次" if not terminated else "已完成"

    def _save_state(self, round_records, labels, summary) -> None:
        from .generate import GRADE_NAMES
        state = {
            "config": self.config.to_dict(),
            "revealed_labels": {bid: GRADE_NAMES[g]
                                for bid, g in labels.items()
                                if bid not in self.pool["labeled_ratings"]
                                and bid not in self.pool["heldout_ratings"]},
            "rounds": round_records,
            "summary": {k: v for k, v in summary.items() if k != "rounds"},
        }
        with open(self.state_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)

    def _load_state(self, verify_config: bool = True) -> dict | None:
        if not os.path.exists(self.state_path):
            return None
        with open(self.state_path, encoding="utf-8") as fh:
            state = json.load(fh)
        if verify_config and state.get("config") != self.config.to_dict():
            raise ValueError(
                "已有运行记录的配置与当前配置不一致，请使用新的 --run-name")
        return state

    def replay_check(self, verify_config: bool = True) -> dict:
        """复读已有记录，返回最终摘要（不重新计算轮次）。"""
        state = self._load_state(verify_config=verify_config)
        if state is None:
            raise FileNotFoundError(self.state_path)
        return state["summary"]
