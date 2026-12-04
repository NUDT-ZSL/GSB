"""Deterministic LoRA adapter library for the three braille rule domains.

Adapters are constructed without any pretrained download: the rule-generated
hard labels define target logits for the frozen base model, and the required
weight deltas are fitted by truncated SVD into LoRA ``A`` / ``B`` matrices.
Truncation leaves a small, reproducible residual so the teachers are strong but
not perfectly identical to the symbolic rules.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .data import windows_for
from .model import (
    BaseModel,
    adapter_effective_weights,
    embed_contexts,
    forward_logits,
)
from .vocab import DOMAINS, DOMAIN_NAMES

TARGET_MODULES = ("W1", "W2")


def _fit_lora_for_matrix(
    delta: np.ndarray, rank: int, alpha: float
) -> tuple[np.ndarray, np.ndarray]:
    """Factor ``delta(in_features, out_features)`` for the LoRA convention.

    The stored effective update is ``(alpha / rank) * A^T @ B^T`` where
    ``A`` has shape ``(rank, in_features)`` and ``B`` has shape
    ``(out_features, rank)``.  Truncated SVD gives the two factors below so
    that ``A^T @ B^T`` reconstructs the dense delta.
    """
    in_features, out_features = delta.shape
    effective_rank = int(min(rank, in_features, out_features))
    u, singular, vt = np.linalg.svd(delta, full_matrices=False)
    u_r = u[:, :effective_rank]  # (in, r)
    vt_r = vt[:effective_rank, :]  # (r, out)
    sqrt_s = np.sqrt(singular[:effective_rank])
    # delta ~= (u_r sqrt_s)(sqrt_s vt_r); storing A = sqrt_s U^T and
    # B = V sqrt_s makes A^T B^T equal the truncated SVD reconstruction.
    A = np.diag(sqrt_s) @ u_r.T  # (r, in)
    B = vt_r.T * sqrt_s[None, :]  # (out, r)
    scale = effective_rank / alpha
    return A * scale, B


def _fit_module(delta: np.ndarray, requested_rank: int, alpha: float, shape: list[int]):
    """Fit LoRA factors and report the rank actually achievable."""
    effective_rank = int(min(requested_rank, delta.shape[0], delta.shape[1]))
    A, B = _fit_lora_for_matrix(delta, rank=requested_rank, alpha=alpha)
    return A, B, effective_rank


def _target_logits(
    base_logits: np.ndarray, labels: np.ndarray, margin: float
) -> np.ndarray:
    """Build rule-aligned teacher targets with a fixed correct-class margin."""
    targets = np.array(base_logits, dtype=np.float64, copy=True)
    batch = targets.shape[0]
    rows = np.arange(batch)
    target_scores = base_logits[rows, labels] + margin
    # Suppress the highest competing class slightly so the margin is decisive.
    masked = base_logits.copy()
    masked[rows, labels] = -np.inf
    competitor = np.max(masked, axis=1)
    target_scores = np.maximum(target_scores, competitor + 0.5)
    targets[rows, labels] = target_scores
    return targets


def build_adapter(
    domain: str,
    split: dict,
    base: BaseModel,
    rank: int,
    alpha: float,
    margin: float = 2.0,
) -> dict:
    """Fit one deterministic LoRA adapter on a domain's rule-labeled split."""
    if domain not in DOMAINS:
        raise ValueError(f"unknown domain {domain!r}")
    contexts, labels, _, domain_ids = windows_for(split["records"], domain)
    x = embed_contexts(contexts, base, domain_ids=domain_ids)  # (N, input_dim)
    base_logits, pre = forward_logits(contexts, base, domain_ids=domain_ids)
    hidden = np.tanh(pre)  # (N, hidden)

    desired_logits = _target_logits(base_logits, labels, margin)
    desired_logit_delta = desired_logits - base_logits

    # Solve hidden @ delta2 = desired delta in least squares, then low-rank fit.
    delta2_hat, *_ = np.linalg.lstsq(hidden, desired_logit_delta, rcond=None)
    A2, B2, rank2 = _fit_module(
        delta2_hat, requested_rank=rank, alpha=alpha,
        shape=[base.hidden_dim, base.vocab_size],
    )

    # W1 supplies the hidden-state change supporting the fitted output delta:
    # project the desired logit delta back through the output projection, then
    # linearize the tanh activation around its current pre-activation state.
    hidden_shift = (desired_logit_delta @ np.linalg.pinv(delta2_hat)) * 0.25
    linearized = hidden_shift / np.maximum(1.0 - pre**2, 0.05)
    delta1_hat, *_ = np.linalg.lstsq(x, linearized, rcond=None)
    A1, B1, rank1 = _fit_module(
        delta1_hat, requested_rank=rank, alpha=alpha,
        shape=[base.input_dim, base.hidden_dim],
    )
    A1, B1 = np.asarray(A1, dtype=np.float64), np.asarray(B1, dtype=np.float64)
    A2, B2 = np.asarray(A2, dtype=np.float64), np.asarray(B2, dtype=np.float64)

    adapter = {
        "schema_version": 1,
        "adapter_id": f"lora-{domain}",
        "domain": domain,
        "domain_name": DOMAIN_NAMES[domain],
        "rank": int(min(rank1, rank2)),
        "alpha": float(alpha),
        "target_modules": list(TARGET_MODULES),
        "construction": {
            "method": "deterministic_svd_rule_fit",
            "margin": float(margin),
            "base_seed": int(base.seed),
            "split_seed": int(split["spec"]["seed"]),
            "training_positions": int(contexts.shape[0]),
        },
        "modules": {
            "W1": {
                "A": A1.tolist(),
                "B": B1.tolist(),
                "rank": int(rank1),
                "alpha": float(alpha),
                "shape": [base.input_dim, base.hidden_dim],
            },
            "W2": {
                "A": A2.tolist(),
                "B": B2.tolist(),
                "rank": int(rank2),
                "alpha": float(alpha),
                "shape": [base.hidden_dim, base.vocab_size],
            },
        },
    }
    return adapter


def build_all_adapters(
    splits: dict, base: BaseModel, adapter_config: dict
) -> dict[str, dict]:
    """Construct one adapter per domain from the deterministic training splits."""
    default_rank = int(adapter_config["rank"])
    default_alpha = float(adapter_config["alpha"])
    overrides = adapter_config.get("per_domain", {})
    adapters = {}
    for domain in DOMAINS:
        domain_cfg = overrides.get(domain, {})
        rank = int(domain_cfg.get("rank", default_rank))
        alpha = float(domain_cfg.get("alpha", default_alpha))
        margin = float(domain_cfg.get("margin", adapter_config.get("margin", 2.0)))
        adapters[domain] = build_adapter(
            domain=domain,
            split=splits["train"][domain],
            base=base,
            rank=rank,
            alpha=alpha,
            margin=margin,
        )
    return adapters


def save_adapter(adapter: dict, path: str | Path) -> Path:
    """Persist an adapter dictionary as deterministic JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(adapter, handle, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def load_adapter(path: str | Path) -> dict:
    """Load and validate one adapter JSON file."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"adapter file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        adapter = json.load(handle)
    validate_adapter(adapter)
    return adapter


def validate_adapter(adapter: dict) -> None:
    """Validate the required LoRA metadata and module shapes of an adapter."""
    required = ("adapter_id", "domain", "rank", "alpha", "target_modules", "modules")
    missing = [key for key in required if key not in adapter]
    if missing:
        raise ValueError(f"adapter missing fields {missing}")
    if adapter["domain"] not in DOMAINS:
        raise ValueError(f"adapter has unknown domain {adapter['domain']!r}")
    modules = adapter["modules"]
    if list(modules.keys()) != list(TARGET_MODULES):
        raise ValueError(f"adapter modules must be {TARGET_MODULES}")
    for module in TARGET_MODULES:
        entry = modules[module]
        A = np.asarray(entry["A"], dtype=np.float64)
        B = np.asarray(entry["B"], dtype=np.float64)
        module_rank = int(entry["rank"])
        if A.shape[0] != module_rank or B.shape[1] != module_rank:
            raise ValueError(f"adapter {adapter['adapter_id']} rank mismatch")
        # A^T(in, rank) @ B^T(rank, out) shares the rank axis.
        if A.T.shape[1] != B.T.shape[0] or A.shape[0] != module_rank:
            raise ValueError(f"adapter {adapter['adapter_id']} A/B shape mismatch")
        entry["A"] = A
        entry["B"] = B


def load_adapter_library(directory: str | Path) -> dict[str, dict]:
    """Load the three domain adapters from the repository adapter library."""
    directory = Path(directory)
    adapters = {}
    for domain in DOMAINS:
        path = directory / f"lora-{domain}.json"
        adapters[domain] = load_adapter(path)
    return adapters


def adapter_front_weights(adapter: dict, base: BaseModel) -> tuple[np.ndarray, np.ndarray]:
    """Public wrapper returning effective adapter weights for evaluation."""
    return adapter_effective_weights(adapter, base)


__all__ = [
    "TARGET_MODULES",
    "build_adapter",
    "build_all_adapters",
    "save_adapter",
    "load_adapter",
    "load_adapter_library",
    "validate_adapter",
]
