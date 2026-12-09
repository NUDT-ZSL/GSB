"""Reproducible datasets and processing configurations."""

from __future__ import annotations

from .config import MASTER_SEED, CorpusSpec, RunConfig


MAIN_SPEC = CorpusSpec(
    name="main",
    seed=MASTER_SEED,
    n_batches=18,
    min_batch_size=20,
    max_batch_size=70,
    min_valid_length=9,
    max_valid_length=52,
    short_ratio=0.22,
    short_max_length=4,
    pad_width=64,
    candidate_min=1,
    candidate_max=4,
)

STRESS_SPEC = CorpusSpec(
    name="stress",
    seed=MASTER_SEED + 11,
    n_batches=24,
    min_batch_size=21,
    max_batch_size=35,
    min_valid_length=7,
    max_valid_length=44,
    short_ratio=0.82,
    short_max_length=4,
    all_short_max_length=4,
    pad_width=128,
    candidate_min=1,
    candidate_max=4,
    duplicate_ratio=0.36,
)

PERF_SPEC = CorpusSpec(
    name="perf",
    seed=MASTER_SEED + 21,
    n_batches=32,
    fixed_batch_size=192,
    min_valid_length=8,
    max_valid_length=64,
    short_ratio=0.60,
    short_max_length=5,
    pad_width=128,
    candidate_min=1,
    candidate_max=4,
    duplicate_ratio=0.20,
)

EDGE_SPECS = (
    CorpusSpec(
        name="edge_empty",
        seed=MASTER_SEED + 31,
        n_batches=5,
        fixed_batch_size=0,
        pad_width=32,
    ),
    CorpusSpec(
        name="edge_single",
        seed=MASTER_SEED + 32,
        n_batches=1,
        fixed_batch_size=1,
        min_valid_length=1,
        max_valid_length=1,
        fixed_valid_length=1,
        pad_width=32,
    ),
    CorpusSpec(
        name="edge_equal",
        seed=MASTER_SEED + 33,
        n_batches=4,
        fixed_batch_size=11,
        fixed_valid_length=19,
        pad_width=32,
    ),
    CorpusSpec(
        name="edge_short",
        seed=MASTER_SEED + 34,
        n_batches=7,
        fixed_batch_size=13,
        min_valid_length=1,
        max_valid_length=3,
        all_short_max_length=3,
        pad_width=128,
    ),
    CorpusSpec(
        name="edge_subbatch",
        seed=MASTER_SEED + 35,
        n_batches=2,
        fixed_batch_size=3,
        min_valid_length=3,
        max_valid_length=11,
        pad_width=32,
    ),
    CorpusSpec(
        name="edge_more_batches",
        seed=MASTER_SEED + 36,
        n_batches=24,
        min_batch_size=0,
        max_batch_size=1,
        forced_empty_batches=tuple(range(0, 24, 2)),
        min_valid_length=2,
        max_valid_length=8,
        pad_width=32,
    ),
    CorpusSpec(
        name="edge_mixed",
        seed=MASTER_SEED + 37,
        n_batches=6,
        min_batch_size=2,
        max_batch_size=9,
        forced_empty_batches=(1,),
        forced_singleton_batches=(3,),
        min_valid_length=1,
        max_valid_length=17,
        short_ratio=0.55,
        short_max_length=3,
        pad_width=64,
    ),
)

BASE_SPECS = (MAIN_SPEC, STRESS_SPEC, PERF_SPEC)
ALL_SPECS = BASE_SPECS + EDGE_SPECS


DELIVERY_PLAN_OPTIONS = (
    {"seed": MASTER_SEED, "shuffle": True, "duplicate_ratio": 0.18, "name": "shuffled"},
    {"seed": MASTER_SEED + 1, "shuffle": True, "duplicate_ratio": 0.36, "name": "duplicate_heavy"},
    {"seed": MASTER_SEED + 2, "shuffle": False, "duplicate_ratio": 0.05, "name": "mostly_ordered"},
)


MATRIX_CONFIGS = tuple(
    RunConfig(
        name=f"B{B}_W{W}",
        microbatch_size=B,
        window_microbatches=W,
        delivery_seed=MASTER_SEED,
    )
    for B in (1, 2, 4)
    for W in (1, 2, 4)
)

DELIVERY_CONFIGS = tuple(
    RunConfig(
        name=f"delivery_{option['name']}",
        microbatch_size=2,
        window_microbatches=3,
        delivery_seed=int(option["seed"]),
    )
    for option in DELIVERY_PLAN_OPTIONS
)
