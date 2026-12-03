"""Multi-instance-learning page classifiers implemented in NumPy.

Each page is a bag of fixed-grid patch embeddings.  Per-class attention
weights aggregate patch logits into a page logit
``logit_c = sum_i alpha_{i,c} (w_c . x_i + b_c)`` with
``alpha = softmax(v_c . x + bv_c)``.  Training uses page-level weak labels
and class-balanced weighted BCE so imbalanced seal pages still learn both
classes.  A deterministic train/validation split with early stopping keeps
the patch-level discriminators from over-training into diffuse maps.

Heatmaps are obtained by exact back-propagation of the page logit to every
patch embedding and a Grad-CAM style gradient-weighted activation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config
from .features import StandardScaler

CLASSES = ("seal", "signature")


def sigmoid(x: np.ndarray | float) -> np.ndarray | float:
    if isinstance(x, np.ndarray):
        return 1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0)))
    return float(1.0 / (1.0 + np.exp(-np.clip(x, -40.0, 40.0))))


def _softmax(values: np.ndarray, axis: int = -1) -> np.ndarray:
    shifted = values - np.max(values, axis=axis, keepdims=True)
    exp = np.exp(shifted)
    return exp / np.sum(exp, axis=axis, keepdims=True)


def _batch_forward(x: np.ndarray, head: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized forward for stacked pages ``(P, N, D)``."""
    q = x @ head["v"] + head["bv"]
    attention = _softmax(q, axis=1)
    patch_logit = x @ head["w"] + head["b"]
    logit = (attention * patch_logit).sum(axis=1)
    return attention, patch_logit, logit


class MILClassifier:
    """Two independent attention-MIL binary discriminators."""

    def __init__(
        self,
        scaler: StandardScaler,
        params: dict[str, dict[str, np.ndarray]],
        *,
        config_fingerprint: str = "",
        feature_fingerprint: str = "",
        train_info: dict[str, Any] | None = None,
    ) -> None:
        self.scaler = scaler
        self.params = params
        self.config_fingerprint = config_fingerprint
        self.feature_fingerprint = feature_fingerprint
        self.train_info = train_info or {}

    # ------------------------------------------------------------------ fit
    @classmethod
    def train(
        cls,
        raw_pages: list[np.ndarray],
        labels: dict[str, np.ndarray | list[int]],
        config: Config,
        *,
        seed: int = 1234,
        epochs: int | None = None,
        log_every: int = 40,
        val_fraction: float = 0.18,
        patience: int = 45,
        min_epochs: int = 50,
    ) -> "MILClassifier":
        if not raw_pages:
            raise ValueError("need at least one training page")
        feature_dim = int(raw_pages[0].shape[1])
        if any(x.shape[1] != feature_dim for x in raw_pages):
            raise ValueError("inconsistent patch embedding dimensions")

        scaler = StandardScaler().fit(np.concatenate(raw_pages, axis=0))
        x_all = np.stack([scaler.transform(x) for x in raw_pages]).astype(np.float32)
        page_count = x_all.shape[0]
        epochs = config.train_epochs if epochs is None else int(epochs)

        split_rng = np.random.default_rng(seed ^ 0x9E3779B9)
        permutation = split_rng.permutation(page_count)
        n_val = max(4, int(round(page_count * val_fraction))) if page_count >= 12 else max(1, page_count // 5)
        val_idx = permutation[:n_val]
        train_idx = permutation[n_val:]
        x_train = x_all[train_idx]
        x_val = x_all[val_idx]

        scale = 1.0 / np.sqrt(feature_dim)
        params: dict[str, dict[str, np.ndarray]] = {}
        train_info: dict[str, Any] = {
            "epochs_requested": epochs,
            "learning_rate": config.learning_rate,
            "l2_weight": config.l2_weight,
            "page_count": page_count,
            "train_pages": int(len(train_idx)),
            "validation_pages": int(len(val_idx)),
            "feature_dim": feature_dim,
            "classes": {},
        }

        for class_index, class_name in enumerate(CLASSES):
            y_all = np.asarray(labels[class_name], dtype=np.float32).reshape(-1)
            if y_all.shape[0] != page_count:
                raise ValueError(f"label count mismatch for {class_name}")
            y_train = y_all[train_idx]
            y_val = y_all[val_idx]

            n_pos = float(y_train.sum())
            n_neg = float(len(y_train) - n_pos)
            weight_pos = len(y_train) / (2.0 * max(n_pos, 1.0))
            weight_neg = len(y_train) / (2.0 * max(n_neg, 1.0))
            sample_weight = np.where(y_train > 0.5, weight_pos, weight_neg).astype(np.float32)

            head_rng = np.random.default_rng(seed + 17 + 1009 * class_index)
            head = {
                "w": head_rng.normal(0.0, scale, feature_dim).astype(np.float32),
                "b": np.zeros(1, dtype=np.float32),
                "v": head_rng.normal(0.0, scale, feature_dim).astype(np.float32),
                "bv": np.zeros(1, dtype=np.float32),
            }
            moments: dict[str, dict[str, np.ndarray]] = {
                name: {"m": np.zeros_like(param), "v": np.zeros_like(param)}
                for name, param in head.items()
            }

            history: list[dict[str, float]] = []
            lr = config.learning_rate
            b1, b2, eps = 0.9, 0.999, 1e-8
            best_val_loss = float("inf")
            best_epoch = 0
            best_params: dict[str, np.ndarray] | None = None
            stale = 0

            for step in range(1, epochs + 1):
                attention, patch_logit, logit = _batch_forward(x_train, head)
                prob = sigmoid(logit).astype(np.float32)

                bce = np.logaddexp(0.0, logit) - y_train * logit
                loss = float(np.mean(sample_weight * bce))
                grad_logit = (sample_weight * (prob - y_train)) / len(y_train)

                grad_w = (
                    np.einsum("pn,pnd->d", grad_logit[:, None] * attention, x_train)
                    + config.l2_weight * head["w"]
                ).astype(np.float32)
                grad_b = np.array([float(grad_logit.sum())], dtype=np.float32)
                grad_q = (
                    grad_logit[:, None]
                    * attention
                    * (patch_logit - logit[:, None])
                )
                grad_v = (
                    np.einsum("pn,pnd->d", grad_q, x_train)
                    + config.l2_weight * head["v"]
                ).astype(np.float32)
                grad_bv = np.array([float(grad_q.sum())], dtype=np.float32)

                grads = {"w": grad_w, "b": grad_b, "v": grad_v, "bv": grad_bv}
                for name, grad in grads.items():
                    state = moments[name]
                    state["m"] = b1 * state["m"] + (1.0 - b1) * grad
                    state["v"] = b2 * state["v"] + (1.0 - b2) * grad * grad
                    m_hat = state["m"] / (1.0 - b1**step)
                    v_hat = state["v"] / (1.0 - b2**step)
                    head[name] = (
                        head[name] - lr * m_hat / (np.sqrt(v_hat) + eps)
                    ).astype(np.float32)

                _, _, val_logit = _batch_forward(x_val, head)
                val_bce = np.logaddexp(0.0, val_logit) - y_val * val_logit
                val_loss = float(np.mean(val_bce))
                val_prob = sigmoid(val_logit)
                val_acc = float(np.mean((val_prob >= config.decision_threshold) == y_val))

                if step % log_every == 0 or step == 1:
                    train_acc = float(
                        np.mean((prob >= config.decision_threshold) == y_train)
                    )
                    history.append({
                        "epoch": step, "loss": loss, "val_loss": val_loss,
                        "train_accuracy": train_acc, "val_accuracy": val_acc,
                    })

                if step >= min_epochs and val_loss < best_val_loss - 1e-4:
                    best_val_loss = val_loss
                    best_epoch = step
                    best_params = {name: param.copy() for name, param in head.items()}
                    stale = 0
                elif step >= min_epochs:
                    stale += 1
                    if stale >= patience:
                        break

            if best_params is not None:
                head = best_params

            _, _, final_train_logit = _batch_forward(x_train, head)
            final_train_prob = sigmoid(final_train_logit).astype(np.float32)
            train_acc = float(
                np.mean((final_train_prob >= config.decision_threshold) == y_train)
            )
            _, _, final_val_logit = _batch_forward(x_val, head)
            final_val_prob = sigmoid(final_val_logit).astype(np.float32)
            val_acc = float(
                np.mean((final_val_prob >= config.decision_threshold) == y_val)
            )

            params[class_name] = head
            train_info["classes"][class_name] = {
                "positive_pages_train": int(n_pos),
                "negative_pages_train": int(n_neg),
                "class_weight_positive": float(weight_pos),
                "class_weight_negative": float(weight_neg),
                "best_epoch": int(best_epoch or epochs),
                "best_validation_loss": round(best_val_loss, 6),
                "train_accuracy": train_acc,
                "validation_accuracy": val_acc,
                "labels": [int(v) for v in y_all],
                "history": history,
            }

        return cls(
            scaler,
            params,
            config_fingerprint=config.detection_fingerprint(),
            feature_fingerprint=config.feature_fingerprint(),
            train_info=train_info,
        )

    # ------------------------------------------------------------- inference
    def _forward(
        self, raw_features: np.ndarray, class_name: str
    ) -> dict[str, Any]:
        x = self.scaler.transform(np.asarray(raw_features, dtype=np.float32))
        head = self.params[class_name]
        attention, patch_logit, logit = _batch_forward(x[None, ...], head)
        attention = attention[0]
        patch_logit = patch_logit[0]
        logit = float(logit[0])
        return {
            "x_std": x,
            "attention": attention,
            "patch_logit": patch_logit,
            "logit": logit,
            "probability": float(sigmoid(logit)),
        }

    def predict_proba(self, raw_features: np.ndarray, class_name: str) -> float:
        return float(self._forward(raw_features, class_name)["probability"])

    def page_probabilities(self, raw_features: np.ndarray) -> dict[str, float]:
        return {c: self.predict_proba(raw_features, c) for c in CLASSES}

    def class_activation_heatmap(
        self, raw_features: np.ndarray, class_name: str
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Gradient-backprop class activation heat per grid patch.

        Exact backward pass of the bag logit w.r.t. every patch embedding:
        ``dL/dx_n = A_n w + A_n (S_n - L) v``.  The primary heat is the
        ReLU gradient-times-activation attribution
        ``H_n = ReLU(sum_d (dL/dx_{n,d}) * x_{n,d})`` -- a sparse,
        block-selective class activation that keeps peaks on the actual
        structure.  A Grad-CAM style map
        ``ReLU(sum_d mean_n(dL/dx_{n,d}) * x_{n,d})`` is also returned in
        ``info["cam"]`` for diagnostics.  The pipeline smooths and
        normalizes the heat before dual-threshold segmentation.
        """
        forward = self._forward(raw_features, class_name)
        x_std = forward["x_std"]
        attention = forward["attention"]
        patch_logit = forward["patch_logit"]
        logit = forward["logit"]
        head = self.params[class_name]

        grad_x = (
            attention[:, None] * head["w"][None, :]
            + attention[:, None]
            * (patch_logit - logit)[:, None]
            * head["v"][None, :]
        )
        channel_weights = grad_x.mean(axis=0)
        heat = np.maximum(0.0, x_std @ channel_weights).astype(np.float32)
        saliency = np.maximum(
            0.0, np.sum(grad_x * x_std, axis=1)
        ).astype(np.float32)
        info = {
            "logit": logit,
            "probability": forward["probability"],
            "activation_peak": float(saliency.max()) if saliency.size else 0.0,
            "cam": heat,
            "saliency_peak": float(saliency.max()) if saliency.size else 0.0,
            "saliency": saliency,
            "patch_logit": patch_logit,
            "attention": attention,
            "gradient_norm": float(np.linalg.norm(grad_x)),
        }
        return saliency, info

    # ------------------------------------------------------------ persistence
    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        arrays: dict[str, np.ndarray] = {
            "scaler_mean": self.scaler.mean,
            "scaler_std": self.scaler.std,
            "feature_dim": np.asarray([self.scaler.mean.shape[0]], dtype=np.int64),
            "config_fingerprint": np.asarray([self.config_fingerprint]),
            "feature_fingerprint": np.asarray([self.feature_fingerprint]),
            "train_info_json": np.asarray([json.dumps(self.train_info, ensure_ascii=False)]),
        }
        for class_name in CLASSES:
            for name, param in self.params[class_name].items():
                arrays[f"{class_name}_{name}"] = np.asarray(param, dtype=np.float32)
        np.savez(path, **arrays)
        return path

    @classmethod
    def load(cls, path: str | Path) -> "MILClassifier":
        path = Path(path)
        with np.load(path, allow_pickle=False) as data:
            scaler = StandardScaler.from_arrays(data["scaler_mean"], data["scaler_std"])
            params: dict[str, dict[str, np.ndarray]] = {}
            for class_name in CLASSES:
                params[class_name] = {
                    name: data[f"{class_name}_{name}"].astype(np.float32)
                    for name in ("w", "b", "v", "bv")
                }
            train_info = json.loads(str(data["train_info_json"][0]))
            config_fp = str(data["config_fingerprint"][0])
            feature_fp = str(data["feature_fingerprint"][0])
        return cls(
            scaler,
            params,
            config_fingerprint=config_fp,
            feature_fingerprint=feature_fp,
            train_info=train_info,
        )
