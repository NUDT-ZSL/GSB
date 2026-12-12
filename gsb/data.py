from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import GraphConfig
from .model import Batch


@dataclass
class ComponentDataset:
    x: np.ndarray
    token_mask: np.ndarray
    view_mask: np.ndarray
    route_index: np.ndarray
    y: np.ndarray
    state: np.ndarray
    missing_geometry: np.ndarray
    missing_material: np.ndarray
    sample_id: np.ndarray

    def __len__(self) -> int:
        return int(self.y.shape[0])

    def take(self, indices: np.ndarray) -> "ComponentDataset":
        return ComponentDataset(
            x=self.x[indices],
            token_mask=self.token_mask[indices],
            view_mask=self.view_mask[indices],
            route_index=self.route_index[indices],
            y=self.y[indices],
            state=self.state[indices],
            missing_geometry=self.missing_geometry[indices],
            missing_material=self.missing_material[indices],
            sample_id=self.sample_id[indices],
        )

    def batch(self, indices: np.ndarray) -> Batch:
        return Batch(
            x=self.x[indices],
            token_mask=self.token_mask[indices],
            view_mask=self.view_mask[indices],
            route_index=self.route_index[indices],
            y=self.y[indices],
            state=self.state[indices],
            missing_geometry=self.missing_geometry[indices],
            missing_material=self.missing_material[indices],
            sample_id=self.sample_id[indices],
        )

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            x_tokens=self.x,
            token_mask=self.token_mask,
            view_mask=self.view_mask,
            route_index=self.route_index,
            y=self.y,
            state=self.state,
            missing_geometry=self.missing_geometry,
            missing_material=self.missing_material,
            sample_id=self.sample_id,
        )


DEFAULT_CLASS_PROBS = np.array(
    [0.40, 0.21, 0.15, 0.10, 0.07, 0.04, 0.02, 0.01], dtype=np.float64
)


def _allocate_counts(total: int, probabilities: np.ndarray) -> np.ndarray:
    probabilities = probabilities / probabilities.sum()
    raw = probabilities * total
    counts = np.floor(raw).astype(np.int64)
    remainder = total - int(counts.sum())
    order = np.argsort(-(raw - counts))
    counts[order[:remainder]] += 1
    return counts


def _stratified_indices(labels: np.ndarray, num_classes: int, val_fraction: float, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    train_parts: list[np.ndarray] = []
    val_parts: list[np.ndarray] = []
    for cls in range(num_classes):
        idx = np.flatnonzero(labels == cls)
        rng.shuffle(idx)
        n_val = max(1, int(round(idx.size * val_fraction)))
        val_parts.append(idx[:n_val])
        train_parts.append(idx[n_val:])
    train = np.concatenate(train_parts)
    val = np.concatenate(val_parts)
    rng.shuffle(train)
    rng.shuffle(val)
    return train, val


def make_synthetic_dataset(
    graph: GraphConfig,
    total_samples: int = 30_000,
    val_fraction: float = 0.2,
    seed: int = 7,
    class_probs: np.ndarray | None = None,
) -> tuple[ComponentDataset, ComponentDataset, dict[str, Any]]:
    """Create a reproducible local stand-in for a field feature export.

    Each component is represented by material-tagged token views. The label is
    the dominant recyclable material; route indices describe per-token material
    evidence rather than being the component label themselves.
    """
    if total_samples < graph.num_classes * 10:
        raise ValueError("total_samples is too small for stratified classes")
    if class_probs is None:
        if graph.num_classes == len(DEFAULT_CLASS_PROBS):
            class_probs = DEFAULT_CLASS_PROBS
        else:
            class_probs = np.ones(graph.num_classes, dtype=np.float64)
    class_probs = np.asarray(class_probs, dtype=np.float64)
    if class_probs.shape != (graph.num_classes,):
        raise ValueError("class_probs must have one entry per class")
    class_probs = class_probs / class_probs.sum()

    rng = np.random.default_rng(seed)
    counts = _allocate_counts(total_samples, class_probs)
    labels = np.repeat(np.arange(graph.num_classes, dtype=np.int64), counts)
    rng.shuffle(labels)
    train_idx, val_idx = _stratified_indices(labels, graph.num_classes, val_fraction, rng)

    # Class prototypes are deliberately shared by train and validation; sample
    # noise and missing views still make this a real held-out task.
    class_means = rng.standard_normal((graph.num_classes, graph.input_dim))
    class_means /= np.sqrt(graph.input_dim)
    class_means *= 2.55
    route_means = rng.standard_normal((graph.num_routes, graph.input_dim))
    route_means *= 0.34
    damage_means = rng.standard_normal((4, graph.input_dim)) * 0.20

    def build(indices: np.ndarray) -> ComponentDataset:
        n = indices.size
        x = np.zeros(
            (n, graph.tokens, graph.views, graph.input_dim), dtype=np.float32
        )
        token_mask = np.ones((n, graph.tokens), dtype=np.uint8)
        view_mask = np.ones((n, graph.tokens, graph.views), dtype=np.uint8)
        route_index = np.zeros((n, graph.tokens), dtype=np.int16)
        y = labels[indices].astype(np.int16)
        state = rng.integers(0, 4, size=n, dtype=np.int16)
        missing_geometry = np.zeros(n, dtype=np.uint8)
        missing_material = np.zeros(n, dtype=np.uint8)

        for row in range(n):
            cls = int(y[row])
            # A component has at least one token with the dominant material.
            for token in range(graph.tokens):
                if token == 0:
                    route = cls
                else:
                    if rng.random() < 0.52:
                        route = cls
                    else:
                        route = int(rng.choice(graph.num_classes, p=class_probs))
                route_index[row, token] = route

            # Missing material metadata is represented by -1, not by a fake row.
            drop_material = rng.random(graph.tokens) < 0.012
            route_index[row, drop_material] = -1
            if not np.any(route_index[row] == cls):
                token_mask[row] = 0
                first = 0
                token_mask[row, first] = 1
                route_index[row, first] = cls
            missing_material[row] = int(drop_material.any())

            drop_tokens = rng.random(graph.tokens) < 0.050
            token_mask[row, drop_tokens] = 0
            token_mask[row, 0] = 1

            geom_drop = rng.random() < 0.090
            missing_geometry[row] = int(geom_drop)
            sample_shift = rng.standard_normal(graph.input_dim) * 0.28
            for token in range(graph.tokens):
                route = int(route_index[row, token])
                if route < 0 or not token_mask[row, token]:
                    continue
                signal = class_means[cls] + route_means[route] + sample_shift
                noise = rng.standard_normal((graph.views, graph.input_dim)) * 0.62
                token_values = signal[None, :] + damage_means[state[row]][None, :] + noise
                token_values[1] += 0.10 * rng.standard_normal(graph.input_dim)
                if geom_drop:
                    token_values[1] = 0.0
                    view_mask[row, token, 1] = 0
                x[row, token] = token_values.astype(np.float32)

            # Occasionally only geometry metadata is missing for one token.
            if not geom_drop and rng.random() < 0.035:
                bad_token = int(rng.integers(0, graph.tokens))
                if token_mask[row, bad_token]:
                    x[row, bad_token, 1] = 0.0
                    view_mask[row, bad_token, 1] = 0
                    missing_geometry[row] = 1

        return ComponentDataset(
            x=x,
            token_mask=token_mask,
            view_mask=view_mask,
            route_index=route_index,
            y=y,
            state=state,
            missing_geometry=missing_geometry,
            missing_material=missing_material,
            sample_id=indices.astype(np.int64),
        )

    train = build(train_idx)
    val = build(val_idx)
    stats = {
        "total_samples": int(total_samples),
        "train_samples": int(len(train)),
        "val_samples": int(len(val)),
        "class_probs": class_probs.tolist(),
        "train_class_counts": np.bincount(train.y, minlength=graph.num_classes).tolist(),
        "val_class_counts": np.bincount(val.y, minlength=graph.num_classes).tolist(),
        "route_class_counts": np.bincount(
            train.route_index[train.route_index >= 0].ravel(), minlength=graph.num_routes
        ).tolist(),
        "missing_geometry_train": int(train.missing_geometry.sum()),
        "missing_material_train": int(train.missing_material.sum()),
        "smallest_class_ratio": float(class_probs.max() / class_probs.min()),
    }
    return train, val, stats


def _infer_graph_from_x(x: np.ndarray, fallback: GraphConfig) -> GraphConfig:
    if x.ndim == 4:
        return GraphConfig(
            tokens=x.shape[1],
            views=x.shape[2],
            input_dim=x.shape[3],
            hidden_dim=fallback.hidden_dim,
            num_routes=fallback.num_routes,
            num_classes=fallback.num_classes,
            norm_chunk=fallback.norm_chunk,
            eps=fallback.eps,
            dtype=fallback.dtype,
        )
    return fallback


def tokenize_flat_features(
    x: np.ndarray, graph: GraphConfig
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tokenize a flat feature table without using labels or route indices."""
    x = np.asarray(x, dtype=np.float32)
    if x.ndim != 2:
        raise ValueError("flat feature input must have shape [N, F]")
    target = graph.tokens * graph.views * graph.input_dim
    if x.shape[1] > target:
        x = x[:, :target]
    elif x.shape[1] < target:
        x = np.pad(x, ((0, 0), (0, target - x.shape[1])))
    tokens = x.reshape(x.shape[0], graph.tokens, graph.views, graph.input_dim)
    view_mask = np.ones(tokens.shape[:3], dtype=np.uint8)
    token_mask = np.ones(tokens.shape[:2], dtype=np.uint8)
    return tokens, token_mask, view_mask


def load_dataset_npz(
    path: str | Path, graph: GraphConfig
) -> tuple[ComponentDataset, GraphConfig, dict[str, Any]]:
    path = Path(path)
    with np.load(path, allow_pickle=False) as data:
        keys = set(data.files)
        metadata: dict[str, Any] = {}
        if "graph_config" in keys:
            raw = data["graph_config"]
            if raw.shape == ():
                metadata = json.loads(str(raw.item()))
        if "class_names" in keys:
            metadata["class_names"] = [str(value) for value in np.asarray(data["class_names"]).tolist()]
        if metadata:
            graph = GraphConfig.from_mapping(metadata)

        if "x_tokens" in keys:
            x = np.asarray(data["x_tokens"], dtype=np.float32)
            graph = _infer_graph_from_x(x, graph)
        elif "x" in keys:
            raw_x = np.asarray(data["x"], dtype=np.float32)
            if raw_x.ndim == 4:
                x = raw_x
                graph = _infer_graph_from_x(x, graph)
            else:
                x, default_token_mask, default_view_mask = tokenize_flat_features(raw_x, graph)
        else:
            raise ValueError(f"{path} must contain 'x_tokens' or 'x'")

        n = x.shape[0]
        y = np.asarray(data["y"] if "y" in keys else data["label"], dtype=np.int16)
        if y.shape != (n,):
            raise ValueError("y must have shape [N]")
        if y.size and (int(y.min()) < 0 or int(y.max()) >= graph.num_classes):
            raise ValueError(
                f"labels must be in [0,{graph.num_classes}), got [{int(y.min())},{int(y.max())}]"
            )

        if "token_mask" in keys:
            token_mask = np.asarray(data["token_mask"], dtype=np.uint8)
        else:
            token_mask = np.ones((n, graph.tokens), dtype=np.uint8)
        if "view_mask" in keys:
            view_mask = np.asarray(data["view_mask"], dtype=np.uint8)
        else:
            view_mask = np.ones((n, graph.tokens, graph.views), dtype=np.uint8)
        if view_mask.shape != (n, graph.tokens, graph.views):
            raise ValueError(
                f"view_mask must have shape {(n, graph.tokens, graph.views)}, got {view_mask.shape}"
            )
        if token_mask.shape != (n, graph.tokens):
            raise ValueError(
                f"token_mask must have shape {(n, graph.tokens)}, got {token_mask.shape}"
            )

        if "route_index" in keys:
            route_raw = np.asarray(data["route_index"])
        elif "material_index" in keys:
            route_raw = np.asarray(data["material_index"])
        else:
            route_raw = np.zeros((n, graph.tokens), dtype=np.int16)
        if route_raw.ndim == 1:
            route_raw = np.repeat(route_raw[:, None], graph.tokens, axis=1)
        route_index = route_raw.astype(np.int16, copy=False)
        if route_index.shape != (n, graph.tokens):
            raise ValueError(
                f"route_index must have shape {(n, graph.tokens)}, got {route_index.shape}"
            )
        invalid_route = route_index >= graph.num_routes
        if invalid_route.any():
            route_index = route_index.copy()
            route_index[invalid_route] = -1
            metadata["out_of_range_routes_marked_missing"] = int(invalid_route.sum())
        nonfinite = ~np.isfinite(x)
        if nonfinite.any():
            x = np.where(nonfinite, 0.0, x)
            bad_views = nonfinite.any(axis=3)
            view_mask = view_mask.copy()
            view_mask[bad_views] = 0
            metadata["nonfinite_view_values_masked"] = int(bad_views.sum())

        state = np.asarray(data["state"], dtype=np.int16) if "state" in keys else np.zeros(n, dtype=np.int16)
        if "missing_geometry" in keys:
            missing_geometry = np.asarray(data["missing_geometry"], dtype=np.uint8)
        else:
            missing_geometry = ((view_mask.sum(axis=2) < graph.views).any(axis=1)).astype(np.uint8)
        if "missing_material" in keys:
            missing_material = np.asarray(data["missing_material"], dtype=np.uint8)
        else:
            missing_material = (route_index < 0).any(axis=1).astype(np.uint8)
        if "sample_id" in keys:
            sample_id = np.asarray(data["sample_id"], dtype=np.int64)
        else:
            sample_id = np.arange(n, dtype=np.int64)

    dataset = ComponentDataset(
        x=x,
        token_mask=token_mask,
        view_mask=view_mask,
        route_index=route_index,
        y=y,
        state=state,
        missing_geometry=missing_geometry,
        missing_material=missing_material,
        sample_id=sample_id,
    )
    return dataset, graph, metadata


def split_dataset(
    dataset: ComponentDataset,
    graph: GraphConfig,
    val_fraction: float,
    seed: int,
) -> tuple[ComponentDataset, ComponentDataset]:
    rng = np.random.default_rng(seed)
    train_idx, val_idx = _stratified_indices(dataset.y, graph.num_classes, val_fraction, rng)
    return dataset.take(train_idx), dataset.take(val_idx)
