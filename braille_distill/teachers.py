"""Teacher adapter evaluation, routed ensembles and temperature soft labels."""

from __future__ import annotations

import numpy as np

from .model import forward_logits, softmax
from .vocab import DOMAINS


def adapter_probabilities(
    contexts: np.ndarray,
    base,
    adapter: dict,
    temperature: float = 1.0,
    domain_ids: np.ndarray | None = None,
) -> np.ndarray:
    """Return one adapter's softmax distribution on a batch."""
    logits, _ = forward_logits(
        contexts, base, adapter=adapter, domain_ids=domain_ids
    )
    return softmax(logits, temperature=temperature)


def all_teacher_probabilities(
    contexts: np.ndarray,
    base,
    adapters: dict,
    temperature: float,
    domain_ids: np.ndarray | None = None,
) -> dict[str, np.ndarray]:
    """Compute probability distributions for all three adapters."""
    return {
        domain: adapter_probabilities(
            contexts,
            base,
            adapters[domain],
            temperature,
            domain_ids=domain_ids,
        )
        for domain in DOMAINS
    }


def normalize_routing_weights(routing: dict) -> dict[str, float]:
    """Validate and normalize per-domain routing weights for one domain."""
    values = {domain: float(routing[domain]) for domain in DOMAINS}
    if any(value < 0.0 for value in values.values()):
        raise ValueError("routing weights must be non-negative")
    total = sum(values.values())
    if total <= 0.0:
        raise ValueError("routing weights must have a positive sum")
    return {domain: value / total for domain, value in values.items()}


def ensemble_soft_labels(
    teacher_probs: dict[str, np.ndarray], routing: dict
) -> np.ndarray:
    """Weight teacher distributions with normalized domain routing weights.

    ``teacher_probs[domain]`` already contains temperature-scaled probabilities.
    Routing defaults emphasize the domain that owns each sample group but keeps
    cross-domain interference visible, reproducing the merge conflict described
    in the editorial scenario.
    """
    weights = normalize_routing_weights(routing)
    batch_shape = next(iter(teacher_probs.values())).shape
    mixed = np.zeros(batch_shape, dtype=np.float64)
    for domain in DOMAINS:
        mixed += weights[domain] * teacher_probs[domain]
    # Guard against tiny numerical drift before taking logs later.
    return np.clip(mixed, 1e-12, 1.0)


def entropy_nats(probabilities: np.ndarray) -> np.ndarray:
    """Compute Shannon entropy in nats over the last axis."""
    probabilities = np.asarray(probabilities, dtype=np.float64)
    return -np.sum(probabilities * np.log(np.clip(probabilities, 1e-12, 1.0)), axis=-1)


def temperature_entropy_check(
    contexts: np.ndarray,
    base,
    adapters: dict,
    routing: dict,
    temperatures: list[float],
    domain_ids: np.ndarray | None = None,
    tolerance: float = 1e-9,
) -> dict:
    """Check that ensemble soft-label entropy is non-decreasing in temperature.

    Each individual teacher distribution is computed at every temperature and
    then mixed through the same routing weights.  The property must hold for the
    mean entropy and, up to floating-point ``tolerance``, every sample.
    """
    ordered = sorted(float(temperature) for temperature in temperatures)
    rows = []
    previous_entropy = None
    monotone_mean = True
    monotone_per_sample = True
    for temperature in ordered:
        probs = all_teacher_probabilities(
            contexts, base, adapters, temperature, domain_ids=domain_ids
        )
        soft = ensemble_soft_labels(probs, routing)
        per_sample = entropy_nats(soft)
        mean_entropy = float(np.mean(per_sample))
        if previous_entropy is not None:
            if mean_entropy + tolerance < previous_entropy["mean_entropy"]:
                monotone_mean = False
            if np.any(per_sample + tolerance < previous_entropy["per_sample"]):
                monotone_per_sample = False
        rows.append(
            {
                "temperature": temperature,
                "mean_entropy_nats": mean_entropy,
                "min_entropy_nats": float(np.min(per_sample)),
                "max_entropy_nats": float(np.max(per_sample)),
            }
        )
        previous_entropy = {"mean_entropy": mean_entropy, "per_sample": per_sample}
    return {
        "temperatures": ordered,
        "rows": rows,
        "monotone_non_decreasing": bool(monotone_mean and monotone_per_sample),
        "monotone_mean": bool(monotone_mean),
        "monotone_per_sample": bool(monotone_per_sample),
        "tolerance": tolerance,
    }


def build_ensemble_training_targets(
    arrays: dict,
    base,
    adapters: dict,
    routing_config: dict,
    temperature: float,
) -> dict:
    """Build per-domain and combined routed soft labels for student training."""
    per_domain_soft = {}
    combined_soft = []
    for domain in DOMAINS:
        domain_arrays = arrays["per_domain"][domain]
        domain_index = DOMAINS.index(domain)
        domain_ids = np.full(
            domain_arrays["contexts"].shape[0], domain_index, dtype=np.int64
        )
        teacher_probs = all_teacher_probabilities(
            domain_arrays["contexts"],
            base,
            adapters,
            temperature,
            domain_ids=domain_ids,
        )
        routing = routing_config[domain]
        soft = ensemble_soft_labels(teacher_probs, routing)
        per_domain_soft[domain] = soft
        combined_soft.append(soft)
    return {
        "per_domain": per_domain_soft,
        "soft_labels": np.concatenate(combined_soft, axis=0),
        "temperature": float(temperature),
        "routing": {
            domain: normalize_routing_weights(routing_config[domain])
            for domain in DOMAINS
        },
    }


__all__ = [
    "adapter_probabilities",
    "all_teacher_probabilities",
    "normalize_routing_weights",
    "ensemble_soft_labels",
    "entropy_nats",
    "temperature_entropy_check",
    "build_ensemble_training_targets",
]
