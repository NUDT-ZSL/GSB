from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier

from .features import FeatureSpace


@dataclass
class LabelModel:
    feature_space: FeatureSpace
    labels: list[str]
    classifier: OneVsRestClassifier | None
    training_samples: int
    constant_labels: dict[str, float]

    @classmethod
    def fit(
        cls,
        token_documents: Sequence[Sequence[dict]],
        label_sets: Sequence[set[str]],
        max_features: int | None = None,
        random_state: int = 42,
    ) -> "LabelModel":
        labels = sorted(set().union(*label_sets)) if label_sets else []
        if not labels:
            raise ValueError("training data contains no labels")
        space = FeatureSpace(max_features=max_features).fit(token_documents)
        matrix, _ = space.transform(token_documents)
        y = np.zeros((len(label_sets), len(labels)), dtype=np.int8)
        label_index = {label: index for index, label in enumerate(labels)}
        for row, label_set in enumerate(label_sets):
            for label in label_set:
                if label in label_index:
                    y[row, label_index[label]] = 1
        constant_labels: dict[str, float] = {}
        variable_indices = []
        for index, label in enumerate(labels):
            column = y[:, index]
            if int(column.min()) == int(column.max()):
                constant_labels[label] = float(column[0])
            else:
                variable_indices.append(index)
        variable_labels = [labels[index] for index in variable_indices]
        variable_y = y[:, variable_indices] if variable_indices else np.empty((len(label_sets), 0), dtype=np.int8)
        estimator = LogisticRegression(
            solver="liblinear",
            C=1.25,
            class_weight="balanced",
            max_iter=1000,
            random_state=random_state,
        )
        classifier = OneVsRestClassifier(estimator, n_jobs=1)
        if variable_indices:
            classifier.fit(matrix, variable_y)
        else:
            classifier = None
        return cls(
            feature_space=space,
            labels=labels,
            classifier=classifier,
            training_samples=len(token_documents),
            constant_labels=constant_labels,
        )

    def predict_probabilities(self, token_document: Sequence[dict]) -> tuple[dict[str, float], int]:
        matrix, unknown, unknown_count = self.feature_space.encode(token_document)
        probabilities = (
            self.classifier.predict_proba(matrix)[0]
            if self.classifier is not None
            else np.empty((0,), dtype=float)
        )
        variable_labels = [
            label for label in self.labels if label not in self.constant_labels
        ]
        return {
            label: (
                float(self.constant_labels[label])
                if label in self.constant_labels
                else float(probabilities[variable_labels.index(label)])
            )
            for label in self.labels
        }, unknown_count

    def predict_batch(
        self, token_documents: Sequence[Sequence[dict]]
    ) -> tuple[list[dict[str, float]], list[int]]:
        probabilities = []
        unknown_counts = []
        for tokens in token_documents:
            document_probabilities, unknown_count = self.predict_probabilities(tokens)
            probabilities.append(document_probabilities)
            unknown_counts.append(unknown_count)
        return probabilities, unknown_counts

    def metadata(self, unknown_examples: Sequence[Sequence[str]] | None = None) -> dict:
        examples = [item for group in (unknown_examples or []) for item in group]
        return {
            "feature_dimension": self.feature_space.dimension,
            "training_samples": self.training_samples,
            "label_count": len(self.labels),
            "labels": self.labels,
            "unknown_feature_index": self.feature_space.unknown_index,
            "unknown_feature_token": "<UNK>",
            "unknown_feature_occurrences": len(examples),
            "unknown_feature_examples": sorted(set(examples))[:12],
            "multi_label_strategy": "one-vs-rest logistic regression",
            "classifier": "LogisticRegression(liblinear, class_weight=balanced)",
        }


def threshold_labels(probabilities: dict[str, float], thresholds: dict[str, float], default: float = 0.5) -> list[str]:
    return sorted(
        label
        for label, probability in probabilities.items()
        if float(probability) >= float(thresholds.get(label, default))
    )
