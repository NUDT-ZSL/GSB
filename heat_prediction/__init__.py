"""Deterministic early-window topic heat prediction pipeline.

Modules:
    config      - fixed hyper-parameters and deterministic conventions
    data_gen    - synthetic propagation sequence generator with a known heat law
    dedup       - deterministic event de-duplication and time-window boundary rule
    features    - topic-level early-window feature builder
    encoding    - category alignment, one-hot and smoothed target encoding
    interactions - restricted pairwise cross-feature generation and selection
    models      - gradient boosted trees with manual early stopping and baselines
    intervals   - quantile-regression prediction intervals
    importance  - permutation importance and split-gain importance
    attribution - worst-error case attribution and batch stability checks
    pipeline    - end-to-end orchestration
"""

__all__ = [
    "config",
    "data_gen",
    "dedup",
    "features",
    "encoding",
    "interactions",
    "models",
    "intervals",
    "importance",
    "attribution",
    "pipeline",
]
