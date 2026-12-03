"""梯度提升树集成分类器（多个固定种子 GBDT 平均概率）与留出集指标。"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import classification_report, confusion_matrix

from .config import class_codes, class_name_map


class GBDTEnsemble:
    """梯度提升树集成：3 棵（组）固定种子 GBDT 的预测概率取平均。

    每个成员本身就是“提升树集成”；外层再做固定种子集成，
    保证训练与反事实概率在同一批样本上逐字段可复现。
    """

    def __init__(self, model_config: Dict[str, Any]):
        gcfg = model_config["gbdt"]
        self.master_seed = int(model_config["master_seed"])
        self.class_codes = class_codes(model_config)
        self.name_map = class_name_map(model_config)
        offsets = list(gcfg.get("ensemble_seed_offsets", [0]))
        self.members: List[GradientBoostingClassifier] = []
        for offset in offsets:
            self.members.append(
                GradientBoostingClassifier(
                    n_estimators=int(gcfg["n_estimators"]),
                    max_depth=int(gcfg["max_depth"]),
                    learning_rate=float(gcfg["learning_rate"]),
                    min_samples_leaf=int(gcfg["min_samples_leaf"]),
                    subsample=float(gcfg["subsample"]),
                    random_state=self.master_seed + int(offset),
                )
            )
        self.classes_: np.ndarray | None = None

    def fit(self, x_matrix: np.ndarray, y_labels: Sequence[str]) -> "GBDTEnsemble":
        code_to_index = {code: index for index, code in enumerate(self.class_codes)}
        y_index = np.array([code_to_index[label] for label in y_labels], dtype=int)
        for member in self.members:
            member.fit(x_matrix, y_index)
        self.classes_ = np.asarray(self.members[0].classes_, dtype=int)
        return self

    def predict_proba(self, x_matrix: np.ndarray) -> np.ndarray:
        """返回 shape=(n_samples, n_classes) 的平均概率，列顺序与 self.class_codes 对齐。"""
        if self.classes_ is None:
            raise RuntimeError("模型尚未训练")
        stacked = []
        for member in self.members:
            member_proba = member.predict_proba(x_matrix)
            aligned = np.zeros((x_matrix.shape[0], len(self.class_codes)), dtype=float)
            for column, class_index in enumerate(member.classes_):
                target_column = int(np.where(self.classes_ == class_index)[0][0])
                aligned[:, target_column] = member_proba[:, column]
            stacked.append(aligned)
        return np.mean(stacked, axis=0)

    def predict_labels(self, x_matrix: np.ndarray) -> List[str]:
        proba = self.predict_proba(x_matrix)
        indices = np.argmax(proba, axis=1)
        return [self.class_codes[int(i)] for i in indices]

    def member_seeds(self) -> List[int]:
        return [int(member.random_state) for member in self.members]


def compute_metrics(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    model_config: Dict[str, Any],
) -> Dict[str, Any]:
    codes = class_codes(model_config)
    name_map = class_name_map(model_config)
    matrix = confusion_matrix(y_true, y_pred, labels=codes)
    report = classification_report(
        y_true,
        y_pred,
        labels=codes,
        output_dict=True,
        zero_division=0,
    )
    per_class: Dict[str, Any] = {}
    for code in codes:
        entry = report.get(code, {})
        per_class[code] = {
            "name_zh": name_map[code],
            "precision": round(float(entry.get("precision", 0.0)), 6),
            "recall": round(float(entry.get("recall", 0.0)), 6),
            "f1": round(float(entry.get("f1-score", 0.0)), 6),
            "support": int(entry.get("support", 0)),
        }
    correct = sum(int(a == b) for a, b in zip(y_true, y_pred))
    return {
        "class_order": [{"code": code, "name_zh": name_map[code]} for code in codes],
        "accuracy": round(correct / max(len(y_true), 1), 6),
        "correct": correct,
        "total": len(y_true),
        "confusion_matrix": {
            "labels": codes,
            "labels_zh": [name_map[code] for code in codes],
            "rows_true": codes,
            "columns_pred": codes,
            "matrix": matrix.astype(int).tolist(),
            "matrix_zh": [
                {"true_class": codes[i], "true_class_zh": name_map[codes[i]],
                 "counts": matrix[i].astype(int).tolist()}
                for i in range(len(codes))
            ],
        },
        "per_class": per_class,
    }
