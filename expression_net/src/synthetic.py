"""Deterministic synthetic speech-emotion -> expression-parameter dataset.

Everything is derived from a single seeded numpy Generator so the produced
paired samples are identical across runs and machines (no network needed).
"""

import numpy as np

from .utils import write_json


INTENSITY_BANDS = {
    "calm": (0.05, 0.30),
    "neutral": (0.30, 0.60),
    "intense": (0.60, 0.90),
    "peak": (0.90, 1.25),
}


def _sigmoid(value):
    return 1.0 / (1.0 + np.exp(-np.clip(value, -50.0, 50.0)))


class SyntheticExpressionDataset:
    """Build a fixed-regression mapping from emotion features to expression params."""

    def __init__(self, cfg):
        self.cfg = cfg
        rng = np.random.default_rng(cfg["seed"])
        n_features = cfg["n_features"]
        n_expr = cfg["n_expr"]

        # Fixed "ground truth" generative weights, produced from the seed.
        self.weight = rng.normal(0.0, 0.9, size=(n_features, n_expr))
        self.bias = rng.normal(0.0, 0.15, size=(n_expr,))
        self.feature_scale = rng.uniform(0.6, 1.6, size=(n_features,))
        self.rng = rng

    def _sample_emotion(self, count, intensity_range):
        """Emotion feature vector: directional sign x intensity x fixed scale."""
        rng = np.random.default_rng(self.rng.integers(0, 2**31 - 1))
        low, high = intensity_range
        intensity = rng.uniform(low, high, size=(count, 1))
        direction = rng.normal(0.0, 1.0, size=(count, self.cfg["n_features"]))
        direction /= np.linalg.norm(direction, axis=1, keepdims=True) + 1e-12
        features = direction * intensity * self.feature_scale
        noise = rng.normal(0.0, 0.03, size=features.shape)
        return features + noise

    def _expression_target(self, features):
        """Deterministic paired ground truth expression parameters in (-1, 1)."""
        linear = features @ self.weight + self.bias
        target = np.tanh(0.8 * linear)
        # A small smooth nonlinear coupling so the network actually has to learn.
        target = 0.85 * target + 0.15 * np.tanh(features[:, : target.shape[1]] ** 2 * 0.5)
        return target.astype(np.float64)

    def _build_split(self, count, bands, inject_extreme):
        rng = np.random.default_rng(self.rng.integers(0, 2**31 - 1))
        per_band = max(1, count // len(bands))
        feature_chunks = []
        band_labels = []
        for band in bands:
            chunk = self._sample_emotion(per_band, INTENSITY_BANDS[band])
            feature_chunks.append(chunk)
            band_labels.extend([band] * per_band)
        remainder = count - per_band * len(bands)
        if remainder > 0:
            chunk = self._sample_emotion(remainder, INTENSITY_BANDS["neutral"])
            feature_chunks.append(chunk)
            band_labels.extend(["neutral"] * remainder)
        features = np.concatenate(feature_chunks, axis=0)[:count]
        band_labels = band_labels[:count]

        extreme_flags = ["normal"] * count
        if inject_extreme and count > 0:
            n_ext = min(self.cfg.get("n_extreme", count // 4), count)
            ext_idx = rng.choice(count, size=n_ext, replace=False)
            kinds = ["large_positive", "large_negative", "tiny_variance", "mixed_extreme"]
            for pos, idx in enumerate(ext_idx):
                kind = kinds[pos % len(kinds)]
                extreme_flags[idx] = kind
                if kind == "large_positive":
                    features[idx] = rng.uniform(40.0, 80.0, size=features.shape[1])
                elif kind == "large_negative":
                    features[idx] = rng.uniform(-80.0, -40.0, size=features.shape[1])
                elif kind == "tiny_variance":
                    base = rng.uniform(-2.0, 2.0)
                    features[idx] = base + rng.normal(0.0, 1e-7, size=features.shape[1])
                else:
                    signs = rng.choice([-1.0, 1.0], size=features.shape[1])
                    features[idx] = signs * rng.uniform(30.0, 70.0, size=features.shape[1])

        targets = self._expression_target(features)
        return {
            "features": features.astype(np.float64),
            "targets": targets,
            "intensity_band": band_labels,
            "extreme_flag": extreme_flags,
        }

    def build(self):
        cfg = self.cfg
        train = self._build_split(
            cfg["n_train"], list(INTENSITY_BANDS.keys()), inject_extreme=True
        )
        val = self._build_split(
            cfg["n_val"], ["calm", "neutral", "intense"], inject_extreme=False
        )
        extreme = self._build_split(
            cfg["n_extreme"], ["neutral"], inject_extreme=True
        )
        return {"train": train, "val": val, "extreme": extreme, "meta": self.meta()}

    def meta(self):
        return {
            "seed": self.cfg["seed"],
            "n_features": self.cfg["n_features"],
            "n_expr": self.cfg["n_expr"],
            "intensity_bands": INTENSITY_BANDS,
            "generative_weight_shape": list(self.weight.shape),
        }


def save_dataset(dataset, out_dir):
    np.savez(
        out_dir + "/dataset.npz",
        train_features=dataset["train"]["features"],
        train_targets=dataset["train"]["targets"],
        val_features=dataset["val"]["features"],
        val_targets=dataset["val"]["targets"],
        extreme_features=dataset["extreme"]["features"],
        extreme_targets=dataset["extreme"]["targets"],
    )
    summary = {
        "meta": dataset["meta"],
        "train_count": dataset["train"]["features"].shape[0],
        "val_count": dataset["val"]["features"].shape[0],
        "extreme_count": dataset["extreme"]["features"].shape[0],
        "train_extreme_kinds": sorted(set(dataset["train"]["extreme_flag"])),
        "train_bands": sorted(set(dataset["train"]["intensity_band"])),
        "feature_global_min": float(np.min(dataset["train"]["features"])),
        "feature_global_max": float(np.max(dataset["train"]["features"])),
        "target_global_min": float(np.min(dataset["train"]["targets"])),
        "target_global_max": float(np.max(dataset["train"]["targets"])),
    }
    write_json(out_dir + "/dataset_summary.json", summary)
    return summary
