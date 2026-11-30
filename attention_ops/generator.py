"""Fixed-seed synthetic Q/K/V generator.

No external dataset or service is used. A NumPy default_rng with an explicit
seed makes every matrix reproducible. Optional large-amplitude entries create
raw attention scores far above exp(709.78), so a naive exp on the unshifted
scores would overflow while the online stable path remains finite.
"""

import numpy as np


def generate_sequence(
    seq_len=257,
    key_dim=32,
    value_dim=24,
    seed=20261201,
    large_amplitude=True,
    causal=True,
    extra_masked_rows=3,
):
    """Generate Q, K, V plus an explicit validity mask and generation metadata."""
    rng = np.random.default_rng(seed)

    query = rng.normal(loc=0.0, scale=1.0, size=(seq_len, key_dim)).astype(np.float64)
    key = rng.normal(loc=0.0, scale=1.0, size=(seq_len, key_dim)).astype(np.float64)
    value = rng.normal(loc=0.0, scale=1.0, size=(seq_len, value_dim)).astype(np.float64)

    metadata = {
        "seed": int(seed),
        "seq_len": int(seq_len),
        "key_dim": int(key_dim),
        "value_dim": int(value_dim),
        "causal_requested": bool(causal),
        "large_amplitude": bool(large_amplitude),
        "extra_masked_rows": int(extra_masked_rows),
    }

    if large_amplitude:
        # Broad amplitude boost makes typical dot products large enough to
        # exceed the float64 exp overflow threshold after softmax scaling.
        query *= 8.0
        key *= 8.0

        # Deterministic high-scoring matched pair (row 3, key 3): well aligned
        # unit vectors with a large norm produce a very large positive score.
        direction = rng.normal(size=key_dim)
        direction /= np.linalg.norm(direction)
        query[3] = direction * 90.0
        key[3] = direction * 90.0

        # Deterministic very negative score pair (row 7, key 5) to exercise
        # the far-negative branch without affecting positive maxima.
        opposite = rng.normal(size=key_dim)
        opposite /= np.linalg.norm(opposite)
        query[7] = opposite * 88.0
        key[5] = -opposite * 88.0
        metadata["large_pairs"] = {
            "positive_pair": {"query_row": 3, "key_row": 3},
            "negative_pair": {"query_row": 7, "key_row": 5},
        }

    # Base causal validity: key position must not exceed the query position.
    query_index = np.arange(seq_len)[:, None]
    key_index = np.arange(seq_len)[None, :]
    valid_mask = key_index <= query_index if causal else np.ones(
        (seq_len, seq_len), dtype=bool
    )

    # Append fully masked query rows. They are valid tensor rows but every key
    # is invalid for them, deterministically covering the all-masked boundary.
    if extra_masked_rows > 0:
        start = seq_len - extra_masked_rows
        valid_mask[start:, :] = False
        metadata["fully_masked_rows"] = [int(i) for i in range(start, seq_len)]
    else:
        metadata["fully_masked_rows"] = []

    metadata["mask_source"] = (
        "causal_mask_plus_explicit_allmasked_rows"
        if causal
        else "explicit_allmasked_rows_only"
    )
    return query, key, value, valid_mask, metadata
