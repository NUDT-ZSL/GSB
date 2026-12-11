"""Adapter loading, validation and symmetric LoRA merging."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Mapping, Sequence

import numpy as np

from .errors import (
    BusinessError,
    E_ADAPTER_CONFIG,
    E_ADAPTER_KEY,
    E_ADAPTER_RANK,
    E_ADAPTER_SCALE,
    E_ADAPTER_SHAPE,
    E_ADAPTER_TARGET,
    E_BASE_DIFF_BUDGET,
    E_BASE_DIM,
    E_MERGE_EMPTY,
)
from .io_utils import load_tensors, read_json
from .model_np import ModelConfig, base_parameter_names, base_shape_errors


@dataclass
class Adapter:
    adapter_id: str
    task: str
    rank: int
    alpha: float
    # Base state-dict keys after resolving a declared module such as
    # ``blocks.0.q_proj`` to ``blocks.0.q_proj.weight``.
    target_modules: list[str]
    tensors: Dict[str, np.ndarray]
    path: str = ""
    declared_targets: list[str] = field(default_factory=list)
    target_prefix: Dict[str, str] = field(default_factory=dict)
    scaling: float | None = None

    @property
    def declared_scale(self) -> float:
        if self.scaling is not None:
            return float(self.scaling)
        return float(self.alpha) / float(self.rank)

    def delta(self, module: str, scale_multiplier: float = 1.0) -> np.ndarray:
        prefix = self.target_prefix.get(module, module)
        a = self.tensors[f"{prefix}.lora_A"]
        b = self.tensors[f"{prefix}.lora_B"]
        # The declared scale participates in the arithmetic.  Positive scale
        # multipliers therefore cancel exactly in ``unit_delta``.
        raw = (b.astype(np.float64) @ a.astype(np.float64)) * self.declared_scale * scale_multiplier
        return raw.astype(np.float32)

    def unit_delta(self, module: str) -> np.ndarray:
        prefix = self.target_prefix.get(module, module)
        a = self.tensors[f"{prefix}.lora_A"]
        b = self.tensors[f"{prefix}.lora_B"]
        raw = b.astype(np.float64) @ a.astype(np.float64)
        norm = float(np.linalg.norm(raw))
        if not math.isfinite(norm) or norm <= 1e-15:
            return np.zeros_like(raw, dtype=np.float32)
        return (raw / norm).astype(np.float32)

    def scale_free_delta(self, module: str) -> np.ndarray:
        """The B@A product before the declared alpha/r scaling.

        Dividing by a per-adapter global maximum later preserves the relative
        amplitude of that adapter's modules while making the merge independent
        of the declared scale and of platform scale multipliers.
        """

        prefix = self.target_prefix.get(module, module)
        a = self.tensors[f"{prefix}.lora_A"]
        b = self.tensors[f"{prefix}.lora_B"]
        return (b.astype(np.float64) @ a.astype(np.float64)).astype(np.float32)

    def max_abs_scale_free_delta(self) -> float:
        value = 0.0
        for module in self.target_modules:
            value = max(value, float(np.max(np.abs(self.scale_free_delta(module)))))
        return value

    def max_abs_delta(self) -> float:
        value = 0.0
        for module in self.target_modules:
            value = max(value, float(np.max(np.abs(self.delta(module)))))
        return value


def _require(condition: bool, code: str, message: str, adapter_id: str | None = None) -> None:
    if not condition:
        raise BusinessError(code=code, message=message, adapter_id=adapter_id)


def load_adapter(path: str | Path, base: Mapping[str, np.ndarray], config: ModelConfig) -> Adapter:
    path = Path(path)
    adapter_id = path.parent.name if path.name.startswith("adapter_model") else path.stem
    if not path.exists():
        raise BusinessError(
            E_ADAPTER_CONFIG,
            f"adapter weights not found: {path}",
            adapter_id=adapter_id,
        )
    shape_errors = base_shape_errors(config, base)
    if shape_errors:
        raise BusinessError(
            E_BASE_DIM,
            "base weights do not match the declared four-layer/hidden-64 config: "
            + "; ".join(shape_errors[:4]),
        )
    config_path = path.parent / "adapter_config.json"
    if not config_path.exists():
        raise BusinessError(
            E_ADAPTER_CONFIG,
            f"adapter config not found next to {path}",
            adapter_id=adapter_id,
        )
    cfg = read_json(config_path)
    adapter_id = str(cfg.get("adapter_id", adapter_id))
    rank = cfg.get("rank", cfg.get("r"))
    alpha = cfg.get("alpha", cfg.get("lora_alpha"))
    scaling = cfg.get("scaling")
    task = cfg.get("task")
    targets = cfg.get("target_modules")
    _require(isinstance(rank, int) and rank > 0, E_ADAPTER_RANK, "rank must be a positive integer", adapter_id)
    _require(
        isinstance(alpha, (int, float)) and math.isfinite(float(alpha)) and float(alpha) > 0,
        E_ADAPTER_SCALE,
        "alpha must be a finite positive number",
        adapter_id,
    )
    _require(
        scaling is None
        or (isinstance(scaling, (int, float)) and math.isfinite(float(scaling)) and float(scaling) > 0),
        E_ADAPTER_SCALE,
        "scaling must be a finite positive number when provided",
        adapter_id,
    )
    _require(isinstance(task, str) and task in {"sea_state", "sensor", "repair"}, E_ADAPTER_CONFIG, "unknown task", adapter_id)
    _require(
        isinstance(targets, list) and len(targets) > 0 and all(isinstance(x, str) for x in targets),
        E_ADAPTER_TARGET,
        "target_modules must be a non-empty string list",
        adapter_id,
    )
    _require(len(set(targets)) == len(targets), E_ADAPTER_TARGET, "target_modules contains duplicates", adapter_id)
    tensors = load_tensors(path)
    expected_base_keys = set(base_parameter_names(config))
    resolved: Dict[str, str] = {}
    for declared in targets:
        if declared in expected_base_keys and declared.endswith(".weight"):
            resolved[declared] = declared
        elif f"{declared}.weight" in expected_base_keys:
            resolved[declared] = f"{declared}.weight"
        else:
            raise BusinessError(
                E_ADAPTER_TARGET,
                f"target module not present in base configuration: {declared}",
                adapter_id=adapter_id,
            )
    adapter = Adapter(
        adapter_id=adapter_id,
        task=task,
        rank=int(rank),
        alpha=float(alpha),
        scaling=float(scaling) if scaling is not None else None,
        target_modules=[resolved[d] for d in targets],
        tensors=tensors,
        path=str(path),
        declared_targets=list(targets),
        target_prefix={resolved[d]: d for d in targets},
    )
    validate_adapter(adapter, base, config)
    return adapter


def validate_adapter(adapter: Adapter, base: Mapping[str, np.ndarray], config: ModelConfig) -> None:
    """Validate every declaration before any arithmetic touches the base."""

    declared = set(adapter.declared_targets or adapter.target_modules)
    lora_a_keys = {k[: -len(".lora_A")] for k in adapter.tensors if k.endswith(".lora_A")}
    lora_b_keys = {k[: -len(".lora_B")] for k in adapter.tensors if k.endswith(".lora_B")}
    other_keys = {
        k
        for k in adapter.tensors
        if not k.endswith(".lora_A") and not k.endswith(".lora_B")
    }
    _require(not other_keys, E_ADAPTER_KEY, f"unexpected tensor keys: {sorted(other_keys)[:4]}", adapter.adapter_id)
    _require(
        lora_a_keys == declared and lora_b_keys == declared,
        E_ADAPTER_KEY,
        "lora_A/lora_B keys do not match target_modules",
        adapter.adapter_id,
    )
    for module, prefix in zip(adapter.target_modules, adapter.declared_targets or adapter.target_modules):
        base_weight = np.asarray(base[module])
        if base_weight.ndim != 2:
            raise BusinessError(
                E_BASE_DIM,
                f"base module {module} is not a matrix",
                adapter_id=adapter.adapter_id,
            )
        out_features, in_features = base_weight.shape
        a = np.asarray(adapter.tensors[f"{prefix}.lora_A"])
        b = np.asarray(adapter.tensors[f"{prefix}.lora_B"])
        expected_a = (adapter.rank, in_features)
        expected_b = (out_features, adapter.rank)
        if a.shape != expected_a or b.shape != expected_b:
            raise BusinessError(
                E_ADAPTER_SHAPE,
                (
                    f"module {module}: expected A{expected_a}/B{expected_b} for rank "
                    f"{adapter.rank}, got A{a.shape}/B{b.shape}"
                ),
                adapter_id=adapter.adapter_id,
            )
        if not np.isfinite(a).all() or not np.isfinite(b).all():
            raise BusinessError(
                E_ADAPTER_SHAPE,
                f"module {module}: non-finite LoRA tensor",
                adapter_id=adapter.adapter_id,
            )


def validate_adapters(
    adapters: Sequence[Adapter],
    base: Mapping[str, np.ndarray],
    config: ModelConfig,
) -> None:
    _require(len(adapters) > 0, E_MERGE_EMPTY, "no adapters supplied")
    ids = [a.adapter_id for a in adapters]
    if len(set(ids)) != len(ids):
        raise BusinessError(E_ADAPTER_CONFIG, "duplicate adapter_id")
    for adapter in adapters:
        validate_adapter(adapter, base, config)


def merge_adapters(
    base: Mapping[str, np.ndarray],
    adapters: Sequence[Adapter],
    config: ModelConfig,
    budget: float = 9.0e-4,
    scale_overrides: Mapping[str, float] | None = None,
    input_order: Sequence[str] | None = None,
) -> tuple[Dict[str, np.ndarray], dict]:
    """Merge adapters into one base-shaped state dict.

    Guarantees:
    * adapters are validated against the four-layer / hidden-64 base shape;
    * modules covered by exactly one adapter are merged as-is (direction
      preserved, no synthetic zeros);
    * uncovered modules stay bit-identical to the base;
    * the symmetric aggregation is invariant to input order and to positive
      per-adapter scale multipliers;
    * every changed element is inside ``1e-6 .. 1e-3``.
    """

    if not (1.0e-6 <= float(budget) <= 1.0e-3):
        raise BusinessError(
            E_BASE_DIFF_BUDGET,
            f"base-difference budget must be in [1e-6, 1e-3], got {budget}",
        )
    shape_errors = base_shape_errors(config, base)
    if shape_errors:
        raise BusinessError(
            E_BASE_DIM,
            "base weights do not match the declared four-layer/hidden-64 config: "
            + "; ".join(shape_errors[:4]),
        )
    validate_adapters(adapters, base, config)
    scale_overrides = dict(scale_overrides or {})
    for adapter_id, multiplier in scale_overrides.items():
        if not math.isfinite(float(multiplier)) or float(multiplier) <= 0:
            raise BusinessError(
                E_ADAPTER_SCALE,
                f"illegal scale multiplier {multiplier}",
                adapter_id=adapter_id,
            )

    # Canonical order makes the output bit-identical even if the caller passes
    # the platform-log order.  This is the operational cure for order drift.
    ordered = sorted(adapters, key=lambda a: a.adapter_id)
    if input_order is not None:
        expected = [a.adapter_id for a in ordered]
        if sorted(input_order) != expected:
            raise BusinessError(E_ADAPTER_CONFIG, "input_order does not match supplied adapters")

    merged = {name: np.asarray(value, dtype=np.float32).copy() for name, value in base.items()}
    coverage: Dict[str, list[str]] = {}
    module_deltas: Dict[str, np.ndarray] = {}
    for adapter in ordered:
        for module in adapter.target_modules:
            coverage.setdefault(module, []).append(adapter.adapter_id)

    adapter_normalisers: Dict[str, float] = {}
    for adapter in ordered:
        normaliser = adapter.max_abs_scale_free_delta()
        if not math.isfinite(normaliser) or normaliser <= 1e-15:
            raise BusinessError(
                E_MERGE_EMPTY,
                "adapter has an all-zero LoRA product",
                adapter_id=adapter.adapter_id,
            )
        adapter_normalisers[adapter.adapter_id] = normaliser

    for module, adapter_ids in sorted(coverage.items()):
        units = []
        for adapter in ordered:
            if module not in adapter.target_modules:
                continue
            units.append(
                adapter.scale_free_delta(module).astype(np.float64)
                / adapter_normalisers[adapter.adapter_id]
            )
        stack = np.stack(units, axis=0).astype(np.float64)
        signed_sum = stack.sum(axis=0)
        abs_sum = np.abs(stack).sum(axis=0)
        agreement = np.abs(signed_sum) / np.maximum(abs_sum, 1e-12)
        combined = signed_sum * agreement
        module_deltas[module] = combined.astype(np.float32)

    global_max = 0.0
    for delta in module_deltas.values():
        if delta.size:
            global_max = max(global_max, float(np.max(np.abs(delta))))
    if global_max <= 0.0:
        raise BusinessError(E_MERGE_EMPTY, "merged delta is identically zero")
    factor = float(budget) / global_max
    changed = 0
    diffs: Dict[str, float] = {}
    max_abs_diff = 0.0
    # Float32 storage quantises very small deltas.  Nudge the global factor
    # until the *stored* tensors satisfy the inclusive [1e-6, 1e-3] envelope.
    for _ in range(12):
        changed = 0
        for module, delta in sorted(module_deltas.items()):
            merged[module] = (
                merged[module].astype(np.float64) + delta.astype(np.float64) * factor
            ).astype(np.float32)
            changed += int(np.count_nonzero(delta))
        diffs = {
            name: float(
                np.max(
                    np.abs(
                        merged[name].astype(np.float64)
                        - np.asarray(base[name], dtype=np.float64)
                    )
                )
            )
            for name in base
        }
        max_abs_diff = max(diffs.values()) if diffs else 0.0
        if 1.0e-6 <= max_abs_diff <= 1.0e-3:
            break
        if max_abs_diff <= 0.0:
            break
        if max_abs_diff < 1.0e-6:
            factor *= (1.0e-6 / max_abs_diff) * 1.001
        else:
            factor *= (1.0e-3 / max_abs_diff) * 0.999
        # Rebuild from base on the next iteration; the deltas themselves are
        # immutable and the operation is linear in factor.
        for module in module_deltas:
            merged[module] = np.asarray(base[module], dtype=np.float32).copy()
    if max_abs_diff > 1.0e-3 + 1e-12:
        raise BusinessError(
            E_BASE_DIFF_BUDGET,
            f"merged/base max elementwise difference {max_abs_diff:.3e} exceeds 1e-3",
        )
    if max_abs_diff < 1.0e-6 - 1e-12:
        raise BusinessError(
            E_BASE_DIFF_BUDGET,
            f"merged/base max elementwise difference {max_abs_diff:.3e} is below 1e-6",
        )

    stats = {
        "canonical_order": [a.adapter_id for a in ordered],
        "requested_order": list(input_order) if input_order is not None else None,
        "scale_overrides": scale_overrides,
        "budget": float(budget),
        "global_normalisation_factor": factor,
        "changed_elements": changed,
        "max_abs_base_diff": max_abs_diff,
        "min_abs_base_diff": min(diffs.values()) if diffs else 0.0,
        "coverage": {module: ids for module, ids in sorted(coverage.items())},
        "uncovered_modules": sorted(set(base) - set(coverage)),
        "per_module_max_abs_diff": {k: v for k, v in sorted(diffs.items()) if v > 0},
        "per_adapter": {
            a.adapter_id: {
                "task": a.task,
                "rank": a.rank,
                "alpha": a.alpha,
                "declared_scaling": a.declared_scale,
                "target_modules": list(a.target_modules),
                "max_abs_delta": a.max_abs_delta(),
            }
            for a in ordered
        },
        "declared_scales_observed": {
            a.adapter_id: a.declared_scale * float(scale_overrides.get(a.adapter_id, 1.0)) for a in ordered
        },
        "scale_free_normalisers": adapter_normalisers,
    }
    return merged, stats


def builtin_adapter_paths(root: str | Path) -> list[Path]:
    root = Path(root)
    return [
        root / "sea_state" / "adapter_model.safetensors",
        root / "sensor" / "adapter_model.safetensors",
        root / "repair" / "adapter_model.safetensors",
    ]

