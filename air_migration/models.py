from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .config import HEAVY, LABELS
from .metrics import classification_metrics
from .preprocess import Preprocessor


def stratified_split_indices(
    y: np.ndarray,
    test_fraction: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    y_arr = np.asarray(y, dtype=int)
    train_parts: list[np.ndarray] = []
    test_parts: list[np.ndarray] = []
    for code in np.unique(y_arr):
        positions = np.flatnonzero(y_arr == code)
        rng.shuffle(positions)
        n_test = int(round(len(positions) * test_fraction))
        n_test = max(1, min(len(positions) - 1, n_test)) if len(positions) > 1 else 0
        test_parts.append(positions[:n_test])
        train_parts.append(positions[n_test:])
    train = np.concatenate(train_parts) if train_parts else np.arange(len(y_arr))
    test = np.concatenate(test_parts) if test_parts else np.empty(0, dtype=int)
    rng.shuffle(train)
    rng.shuffle(test)
    return train, test


def stratified_fold_indices(y: np.ndarray, n_splits: int, seed: int) -> list[tuple[np.ndarray, np.ndarray]]:
    rng = np.random.default_rng(seed)
    folds: list[list[np.ndarray]] = [[] for _ in range(n_splits)]
    for code in np.unique(y):
        positions = np.flatnonzero(np.asarray(y) == code)
        rng.shuffle(positions)
        for index, position in enumerate(positions):
            folds[index % n_splits].append(int(position))
    all_indices = np.arange(len(y))
    result = []
    for fold_index in range(n_splits):
        validation = np.asarray(sorted(folds[fold_index]), dtype=int)
        train = np.setdiff1d(all_indices, validation)
        result.append((train, validation))
    return result


class LogisticClassifier:
    def __init__(
        self,
        n_features: int,
        n_classes: int = len(LABELS),
        l2: float = 1.5e-3,
        learning_rate: float = 0.18,
        epochs: int = 220,
        seed: int = 20261212,
        heavy_boost: float = 1.25,
        class_weights: Sequence[float] | None = None,
    ) -> None:
        self.n_features = int(n_features)
        self.n_classes = int(n_classes)
        self.l2 = float(l2)
        self.learning_rate = float(learning_rate)
        self.epochs = int(epochs)
        self.seed = int(seed)
        self.heavy_boost = float(heavy_boost)
        self.class_weights = np.asarray(class_weights if class_weights is not None else np.ones(n_classes), dtype=np.float64)
        self.W: np.ndarray | None = None
        self.b: np.ndarray | None = None

    def _sample_weights(self, y: np.ndarray) -> np.ndarray:
        counts = np.bincount(np.asarray(y, dtype=int), minlength=self.n_classes).astype(np.float64)
        balanced = len(y) / np.maximum(self.n_classes * counts, 1.0)
        weights = balanced * self.class_weights
        weights[HEAVY] *= self.heavy_boost
        return weights[np.asarray(y, dtype=int)]

    def fit(self, X: np.ndarray, y: np.ndarray, sample_weight: np.ndarray | None = None) -> "LogisticClassifier":
        X_arr = np.asarray(X, dtype=np.float64)
        y_arr = np.asarray(y, dtype=int)
        if X_arr.shape[1] != self.n_features:
            raise ValueError(f"Expected {self.n_features} features, got {X_arr.shape[1]}")
        n_samples = X_arr.shape[0]
        rng = np.random.default_rng(self.seed)
        self.W = np.zeros((self.n_features, self.n_classes), dtype=np.float64)
        self.b = np.zeros(self.n_classes, dtype=np.float64)
        weights = self._sample_weights(y_arr) if sample_weight is None else np.asarray(sample_weight, dtype=np.float64)
        weight_sum = float(weights.sum()) or 1.0

        m_w = np.zeros_like(self.W)
        v_w = np.zeros_like(self.W)
        m_b = np.zeros_like(self.b)
        v_b = np.zeros_like(self.b)
        beta1, beta2, eps = 0.9, 0.999, 1e-8

        for epoch in range(self.epochs):
            order = rng.permutation(n_samples) if n_samples > 8192 else np.arange(n_samples)
            for start in range(0, n_samples, 8192):
                batch = order[start : start + 8192]
                X_batch = X_arr[batch]
                y_batch = y_arr[batch]
                w_batch = weights[batch]
                logits = X_batch @ self.W + self.b
                logits -= np.max(logits, axis=1, keepdims=True)
                probabilities = np.exp(logits)
                probabilities /= np.sum(probabilities, axis=1, keepdims=True)
                one_hot = np.zeros_like(probabilities)
                one_hot[np.arange(len(y_batch)), y_batch] = 1.0
                error = (probabilities - one_hot) * w_batch[:, None] / weight_sum * n_samples / len(batch)
                grad_w = X_batch.T @ error + self.l2 * self.W
                grad_b = error.sum(axis=0)
                t = epoch * (n_samples // 8192 + 1) + start // 8192 + 1
                m_w = beta1 * m_w + (1.0 - beta1) * grad_w
                v_w = beta2 * v_w + (1.0 - beta2) * (grad_w**2)
                m_b = beta1 * m_b + (1.0 - beta1) * grad_b
                v_b = beta2 * v_b + (1.0 - beta2) * (grad_b**2)
                m_w_hat = m_w / (1.0 - beta1**t)
                v_w_hat = v_w / (1.0 - beta2**t)
                m_b_hat = m_b / (1.0 - beta1**t)
                v_b_hat = v_b / (1.0 - beta2**t)
                self.W -= self.learning_rate * m_w_hat / (np.sqrt(v_w_hat) + eps)
                self.b -= self.learning_rate * m_b_hat / (np.sqrt(v_b_hat) + eps)
        return self

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        if self.W is None or self.b is None:
            raise RuntimeError("Model is not fitted")
        logits = np.asarray(X, dtype=np.float64) @ self.W + self.b
        logits -= np.max(logits, axis=1, keepdims=True)
        probabilities = np.exp(logits)
        return probabilities / np.sum(probabilities, axis=1, keepdims=True)

    def predict(self, X: np.ndarray, heavy_threshold: float | None = None) -> np.ndarray:
        probabilities = self.predict_proba(X)
        predictions = np.argmax(probabilities, axis=1)
        if heavy_threshold is not None:
            predictions[probabilities[:, HEAVY] >= heavy_threshold] = HEAVY
        return predictions

    def to_state(self) -> dict[str, Any]:
        return {
            "W": self.W,
            "b": self.b,
            "n_features": self.n_features,
            "n_classes": self.n_classes,
            "l2": self.l2,
            "learning_rate": self.learning_rate,
            "epochs": self.epochs,
            "seed": self.seed,
            "heavy_boost": self.heavy_boost,
            "class_weights": self.class_weights,
        }

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "LogisticClassifier":
        model = cls(
            n_features=int(state["n_features"]),
            n_classes=int(state.get("n_classes", len(LABELS))),
            l2=float(state.get("l2", 1.5e-3)),
            learning_rate=float(state.get("learning_rate", 0.18)),
            epochs=int(state.get("epochs", 220)),
            seed=int(state.get("seed", 20261212)),
            heavy_boost=float(state.get("heavy_boost", 1.25)),
            class_weights=state.get("class_weights"),
        )
        model.W = np.asarray(state["W"], dtype=np.float64)
        model.b = np.asarray(state["b"], dtype=np.float64)
        return model


@dataclass
class ModelBundle:
    model: LogisticClassifier
    preprocessor: Preprocessor
    feature_columns: list[str]
    metadata: dict[str, Any]

    def predict(self, X_raw: np.ndarray, heavy_threshold: float | None = None) -> np.ndarray:
        transformed = self.preprocessor.transform(X_raw)
        threshold = self.metadata.get("heavy_threshold") if heavy_threshold is None else heavy_threshold
        return self.model.predict(transformed, heavy_threshold=threshold)

    def predict_proba(self, X_raw: np.ndarray) -> np.ndarray:
        return self.model.predict_proba(self.preprocessor.transform(X_raw))

    def evaluate(self, X_raw: np.ndarray, y: np.ndarray, heavy_threshold: float | None = None) -> dict[str, Any]:
        predictions = self.predict(X_raw, heavy_threshold)
        return classification_metrics(y, predictions)

    def save(self, directory: Path | str) -> None:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path / "model.npz", W=self.model.W, b=self.model.b)
        self.preprocessor.save_json(path / "preprocessor.json")
        metadata = dict(self.metadata)
        metadata["feature_columns"] = list(self.feature_columns)
        (path / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path | str) -> "ModelBundle":
        path = Path(directory)
        state = np.load(path / "model.npz", allow_pickle=False)
        metadata = json.loads((path / "metadata.json").read_text(encoding="utf-8"))
        preprocessor = Preprocessor.load_json(path / "preprocessor.json")
        model = LogisticClassifier.from_state(
            {
                "W": state["W"],
                "b": state["b"],
                "n_features": preprocessor.output_width,
                "n_classes": len(metadata.get("labels", LABELS)),
                "heavy_boost": metadata.get("heavy_boost", 1.25),
                "l2": metadata.get("l2", 1.5e-3),
                "learning_rate": metadata.get("learning_rate", 0.18),
                "epochs": metadata.get("epochs", 220),
                "seed": metadata.get("seed", 20261212),
                "class_weights": metadata.get("class_weights"),
            }
        )
        return cls(model=model, preprocessor=preprocessor, feature_columns=list(metadata["feature_columns"]), metadata=metadata)


def train_bundle(
    X_raw: np.ndarray,
    y: np.ndarray,
    feature_columns: Sequence[str],
    *,
    seed: int = 20261212,
    epochs: int = 220,
    heavy_boost: float = 1.25,
    l2: float = 1.5e-3,
    learning_rate: float = 0.18,
    heavy_threshold: float | None = 0.40,
    metadata_extra: dict[str, Any] | None = None,
) -> ModelBundle:
    preprocessor = Preprocessor(feature_names=list(feature_columns)).fit(X_raw)
    X_train = preprocessor.transform(X_raw)
    model = LogisticClassifier(
        n_features=preprocessor.output_width,
        epochs=epochs,
        seed=seed,
        heavy_boost=heavy_boost,
        l2=l2,
        learning_rate=learning_rate,
    ).fit(X_train, y)
    metadata: dict[str, Any] = {
        "model_family": "numpy_weighted_softmax_logistic",
        "labels": list(LABELS),
        "heavy_threshold": heavy_threshold,
        "heavy_boost": heavy_boost,
        "l2": l2,
        "learning_rate": learning_rate,
        "epochs": epochs,
        "seed": seed,
        "preprocessing": "median_imputation_median_center_std_scale_missing_indicators",
    }
    if metadata_extra:
        metadata.update(metadata_extra)
    return ModelBundle(model=model, preprocessor=preprocessor, feature_columns=list(feature_columns), metadata=metadata)


def tune_threshold_oof(
    X_raw: np.ndarray,
    y: np.ndarray,
    feature_columns: Sequence[str],
    *,
    seed: int = 20261212,
    n_splits: int = 5,
    epochs: int = 160,
    heavy_boost: float = 1.35,
) -> tuple[float, dict[str, Any]]:
    y_arr = np.asarray(y, dtype=int)
    oof_probability = np.zeros((len(y_arr), len(LABELS)), dtype=np.float64)
    folds = stratified_fold_indices(y_arr, min(n_splits, max(2, int(np.bincount(y_arr, minlength=3).min()))), seed)
    for fold_seed, (train_index, validation_index) in enumerate(folds):
        preprocessor = Preprocessor(feature_names=list(feature_columns)).fit(X_raw[train_index])
        model = LogisticClassifier(
            n_features=preprocessor.output_width,
            epochs=epochs,
            seed=seed + fold_seed,
            heavy_boost=heavy_boost,
        ).fit(preprocessor.transform(X_raw[train_index]), y_arr[train_index])
        oof_probability[validation_index] = model.predict_proba(preprocessor.transform(X_raw[validation_index]))

    best_threshold = 0.40
    best_score = -1.0
    best_metrics: dict[str, Any] = {}
    for threshold in np.arange(0.22, 0.61, 0.025):
        predictions = np.argmax(oof_probability, axis=1)
        predictions[oof_probability[:, HEAVY] >= threshold] = HEAVY
        metrics = classification_metrics(y_arr, predictions)
        feasible = metrics["heavy_recall"] >= 0.78 and metrics["macro_f1"] >= 0.72 and metrics["min_class_recall"] >= 0.55
        score = metrics["macro_f1"] + (0.05 if feasible else 0.0) + metrics["heavy_recall"] * 0.01
        if score > best_score:
            best_score = score
            best_threshold = float(round(threshold, 3))
            best_metrics = metrics
    return best_threshold, {"oof_metrics_at_threshold": best_metrics, "oof_probability": oof_probability}
