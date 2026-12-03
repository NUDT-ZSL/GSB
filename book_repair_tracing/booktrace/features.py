from __future__ import annotations

import json
import math
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from sklearn.feature_selection import VarianceThreshold

from .config import FEATURE_SPECS, SPLIT_SEED, TARGET_PAGE_ID, FeatureSpec


def bin_edges(spec: FeatureSpec) -> np.ndarray:
    return np.linspace(spec.min_value, spec.max_value, spec.bin_count + 1, dtype=float)


def bin_index(value: float, spec: FeatureSpec) -> int:
    edges = bin_edges(spec)
    idx = int(np.digitize(float(value), edges, right=False) - 1)
    return max(0, min(spec.bin_count - 1, idx))


def interval_label(spec: FeatureSpec, index: int) -> list[float]:
    edges = bin_edges(spec)
    return [round(float(edges[index]), 6), round(float(edges[index + 1]), 6)]


def safe_name(text: str) -> str:
    return text.replace(".", "_").replace("-", "_")


class FeatureEncoder:
    """Equal-width bin one-hot encoder plus restricted texture×fiber crosses."""

    def __init__(self) -> None:
        self.specs = FEATURE_SPECS
        self.edges = {spec.key: bin_edges(spec) for spec in self.specs}
        self.candidate_columns: list[dict[str, Any]] = []
        self.kept_columns: list[dict[str, Any]] = []
        self.selected_indices: list[int] = []
        self.variance: np.ndarray | None = None
        self._column_index: dict[str, int] = {}

    def _candidate_specs(self) -> list[dict[str, Any]]:
        columns: list[dict[str, Any]] = []
        for spec in self.specs:
            for b in range(spec.bin_count):
                columns.append(
                    {
                        "column": f"bin__{safe_name(spec.key)}__b{b}",
                        "kind": "equal_width_bin_onehot",
                        "source_fields": [spec.key],
                        "field_cn": spec.cn_name,
                        "bin_index": b,
                        "interval": interval_label(spec, b),
                        "encoding_rule": (
                            f"1 when {interval_label(spec, b)[0]} <= {spec.key} "
                            f"< {interval_label(spec, b)[1]}; last bin includes upper bound"
                        ),
                    }
                )

        texture = next(spec for spec in self.specs if spec.key == "texture_roughness")
        fiber = next(spec for spec in self.specs if spec.key == "fiber_direction_deg")
        for tb in range(texture.bin_count):
            for fb in range(fiber.bin_count):
                columns.append(
                    {
                        "column": (
                            f"cross__{safe_name(texture.key)}__b{tb}"
                            f"__x__{safe_name(fiber.key)}__b{fb}"
                        ),
                        "kind": "restricted_texture_fiber_cross",
                        "source_fields": [texture.key, fiber.key],
                        "field_cn": f"{texture.cn_name}区间 × {fiber.cn_name}区间",
                        "texture_bin_index": tb,
                        "fiber_bin_index": fb,
                        "texture_interval": interval_label(texture, tb),
                        "fiber_interval": interval_label(fiber, fb),
                        "encoding_rule": (
                            "1 only when the page falls in both the selected texture bin "
                            "and selected fiber-direction bin"
                        ),
                    }
                )
        return columns

    def _raw_matrix(self, records: Iterable[dict[str, Any]]) -> tuple[np.ndarray, list[dict[str, Any]]]:
        records = list(records)
        columns = self._candidate_specs()
        matrix = np.zeros((len(records), len(columns)), dtype=float)

        for row, record in enumerate(records):
            features = record["features"]
            for col_idx, spec_meta in enumerate(columns):
                if spec_meta["kind"] == "equal_width_bin_onehot":
                    key = spec_meta["source_fields"][0]
                    spec = next(item for item in self.specs if item.key == key)
                    if bin_index(features[key], spec) == spec_meta["bin_index"]:
                        matrix[row, col_idx] = 1.0
                else:
                    t_key, f_key = spec_meta["source_fields"]
                    t_spec = next(item for item in self.specs if item.key == t_key)
                    f_spec = next(item for item in self.specs if item.key == f_key)
                    if (
                        bin_index(features[t_key], t_spec) == spec_meta["texture_bin_index"]
                        and bin_index(features[f_key], f_spec) == spec_meta["fiber_bin_index"]
                    ):
                        matrix[row, col_idx] = 1.0
        return matrix, columns

    def fit(self, records: Iterable[dict[str, Any]]) -> "FeatureEncoder":
        records = list(records)
        raw, self.candidate_columns = self._raw_matrix(records)
        selector = VarianceThreshold(threshold=0.0)
        selector.fit(raw)
        self.selected_indices = [int(i) for i in selector.get_support(indices=True)]
        self.variance = raw.var(axis=0, ddof=0)
        self.kept_columns = []
        self._column_index = {}
        for new_index, old_index in enumerate(self.selected_indices):
            meta = dict(self.candidate_columns[old_index])
            meta["column_index"] = new_index
            meta["variance"] = float(self.variance[old_index])
            meta["retained_by_variance_filter"] = True
            self.kept_columns.append(meta)
            self._column_index[meta["column"]] = new_index

        dropped = []
        for old_index, meta in enumerate(self.candidate_columns):
            if old_index not in self.selected_indices:
                dropped.append(
                    {
                        "column": meta["column"],
                        "reason": "zero variance in unified training pool",
                        "variance": float(self.variance[old_index]),
                    }
                )
        self.dropped_columns = dropped
        return self

    @property
    def feature_names(self) -> list[str]:
        return [col["column"] for col in self.kept_columns]

    @property
    def n_features(self) -> int:
        return len(self.kept_columns)

    def transform(self, records: Iterable[dict[str, Any]]) -> np.ndarray:
        raw, _ = self._raw_matrix(records)
        return raw[:, self.selected_indices]

    def transform_one(self, record: dict[str, Any]) -> np.ndarray:
        return self.transform([record])[0]

    def mapping_table(self) -> list[dict[str, Any]]:
        return self.kept_columns

    def to_manifest(self) -> dict[str, Any]:
        return {
            "seed_split": SPLIT_SEED,
            "binning": "equal-width bins over fixed physical feature ranges",
            "variance_filter": "sklearn.preprocessing.VarianceThreshold(threshold=0.0)",
            "cross_scope": "only texture_roughness bin x fiber_direction_deg bin",
            "n_candidate_columns": len(self.candidate_columns),
            "n_kept_columns": len(self.kept_columns),
            "columns": self.kept_columns,
            "dropped_columns": getattr(self, "dropped_columns", []),
        }


def stratified_group_split(
    records: list[dict[str, Any]],
    test_size: float = 0.25,
    seed: int = SPLIT_SEED,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Assign whole source groups to holdout while minimizing label-distribution drift.

    The fixture is small enough to enumerate every source-group subset.  The target
    diagnostic source is forced into holdout, while sources carrying constructed
    removal/version-difference cases are protected on the training side.  Tie
    breaking is lexicographic and therefore independent of wall-clock or RNG state.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        groups.setdefault(record["source_id"], []).append(record)
    group_ids = sorted(groups)
    total = len(records)
    target_record = next(
        (record for record in records if record["page_id"] == TARGET_PAGE_ID),
        None,
    )
    target_source = target_record["source_id"] if target_record else group_ids[0]

    protected_sources: set[str] = set()
    for record in records:
        roles = record.get("roles", {})
        protected_role_keys = {
            "constructed_single_removal_flip",
            "removed_in_v2",
            "added_in_v2",
            "training_background",
        }
        if any(roles.get(key) for key in protected_role_keys):
            protected_sources.add(record["source_id"])

    global_counts = label_counts(records)
    class_order = sorted(global_counts)
    target_holdout_size = round(total * test_size)
    min_holdout_size = max(8, math.ceil(total * test_size * 0.75))
    max_holdout_size = min(total - 1, math.floor(total * test_size * 1.30))

    def evaluate_holdout(selected: set[str]) -> tuple[float, int, dict[str, int]]:
        holdout = [record for source_id in selected for record in groups[source_id]]
        counts = label_counts(holdout)
        size = len(holdout)
        stratification_loss = sum(
            abs(counts.get(label, 0) - size * global_counts.get(label, 0) / total)
            for label in class_order
        )
        missing_classes = sum(1 for label in class_order if counts.get(label, 0) == 0)
        size_penalty = abs(size - target_holdout_size) * 0.2
        score = stratification_loss + size_penalty + missing_classes * 10.0
        return score, size, counts

    best: tuple[float, int, tuple[str, ...], dict[str, int]] | None = None
    if len(group_ids) <= 20:
        for mask in range(1 << len(group_ids)):
            selected = {group_ids[i] for i in range(len(group_ids)) if mask & (1 << i)}
            if target_source not in selected or selected & protected_sources:
                continue
            score, size, counts = evaluate_holdout(selected)
            if not (min_holdout_size <= size <= max_holdout_size):
                continue
            key = (score, abs(size - target_holdout_size), tuple(sorted(selected)))
            if best is None or key < best[:3]:
                best = (*key, counts)  # type: ignore[assignment]
    else:
        rng = np.random.default_rng(seed)
        candidate_order = list(group_ids)
        for _ in range(2000):
            rng.shuffle(candidate_order)
            selected = {target_source}
            for source_id in candidate_order:
                if source_id == target_source or source_id in protected_sources:
                    continue
                trial = set(selected)
                trial.add(source_id)
                _, size, _ = evaluate_holdout(trial)
                if size <= max_holdout_size:
                    selected = trial
            score, size, counts = evaluate_holdout(selected)
            key = (score, abs(size - target_holdout_size), tuple(sorted(selected)))
            if best is None or key < best[:3]:
                best = (*key, counts)  # type: ignore[assignment]

    if best is None:
        raise RuntimeError("Unable to construct a grouped stratified split")
    _, _, selected_tuple, holdout_counts = best
    holdout_sources = set(selected_tuple)

    holdout_records = [
        record
        for source_id in sorted(holdout_sources)
        for record in groups[source_id]
    ]
    train_records = [
        record
        for source_id in group_ids
        if source_id not in holdout_sources
        for record in groups[source_id]
    ]
    group_assignment = {source_id: ("holdout" if source_id in holdout_sources else "train") for source_id in group_ids}

    report = {
        "method": "deterministic whole-source-group stratified allocation",
        "search": "enumerate all source-group subsets" if len(group_ids) <= 20 else "seeded greedy search",
        "seed": seed,
        "test_size": test_size,
        "objective": "minimize label-count L1 drift plus missing-class and holdout-size penalties",
        "target_source_forced_holdout": target_source,
        "protected_train_source_ids": sorted(protected_sources),
        "selected_holdout_source_ids": list(selected_tuple),
        "group_assignment": group_assignment,
        "train_count": len(train_records),
        "holdout_count": len(holdout_records),
        "train_label_counts": label_counts(train_records),
        "holdout_label_counts": holdout_counts,
    }
    return train_records, holdout_records, report


def label_counts(records: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in records:
        counts[record["label"]] = counts.get(record["label"], 0) + 1
    return dict(sorted(counts.items()))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False, default=_json_default)
        handle.write("\n")


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, default=_json_default) + "\n")


def _json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
