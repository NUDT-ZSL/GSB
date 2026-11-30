#!/usr/bin/env python3
"""Lightweight acceptance tests for the chunked attention operator."""

import numpy as np

from attention_ops import (
    AttentionConfig,
    attention_forward,
    generate_sequence,
    naive_attention,
    validate_inputs,
)
from attention_ops.metrics import compare_outputs


def test_causal_tail_allmasked_overflow_matches_naive():
    query, key, value, mask, _ = generate_sequence(
        seq_len=257,
        key_dim=32,
        value_dim=24,
        seed=20261201,
        large_amplitude=True,
        causal=True,
        extra_masked_rows=3,
    )
    chunk = attention_forward(
        query,
        key,
        value,
        AttentionConfig(dtype_name="float64", chunk_size=64, causal=True),
        valid_mask=mask,
    )
    reference = naive_attention(
        query, key, value, causal=True, valid_mask=mask
    )
    errors = compare_outputs(chunk, reference, "float64")

    assert errors["all_elements_within_tolerance"]
    assert errors["logsumexp_neg_infinity_match"]
    assert chunk["boundary_stats"]["tail_block_present"]
    assert chunk["boundary_stats"]["tail_block_columns"] == 1
    assert chunk["all_masked_rows"] == [254, 255, 256]
    for row in chunk["all_masked_rows"]:
        assert np.all(chunk["output"][row] == 0.0)
        assert np.isneginf(chunk["logsumexp"][row])

    raw = np.matmul(query, key.T) / np.sqrt(32.0)
    with np.errstate(over="ignore"):
        assert np.isinf(np.exp(raw)).any()
        assert np.isfinite(np.exp(raw - raw.max())).all()


def test_dense_mode_has_distinct_semantics():
    query, key, value, mask, _ = generate_sequence(
        seq_len=48,
        key_dim=8,
        value_dim=8,
        seed=13,
        large_amplitude=False,
        causal=False,
        extra_masked_rows=0,
    )
    chunk = attention_forward(
        query,
        key,
        value,
        AttentionConfig(dtype_name="float64", chunk_size=20, causal=False),
        valid_mask=mask,
    )
    reference = naive_attention(
        query, key, value, causal=False, valid_mask=mask
    )
    assert np.allclose(chunk["output"], reference["output"], atol=1e-12)
    assert chunk["causal"] is False
    assert chunk["boundary_stats"]["tail_block_columns"] == 8
    assert chunk["boundary_stats"]["all_masked_row_count"] == 0


def test_validation_errors_short_circuit():
    config = {"dtype": "float64", "chunk_size": 4}
    kv_error = validate_inputs(
        np.zeros((3, 4)), np.zeros((5, 4)), np.zeros((6, 2)), config
    )
    assert kv_error["ok"] is False and kv_error["error_code"] == 1002

    qk_error = validate_inputs(
        np.zeros((3, 4)), np.zeros((5, 7)), np.zeros((5, 2)), config
    )
    assert qk_error["ok"] is False and qk_error["error_code"] == 1003

    shape_error = validate_inputs(
        np.zeros(8), np.zeros((5, 8)), np.zeros((5, 2)), config
    )
    assert shape_error["ok"] is False and shape_error["error_code"] == 1001

    forward_error = attention_forward(
        np.zeros((3, 4)), np.zeros((5, 4)), np.zeros((6, 2)),
        AttentionConfig(),
    )
    assert forward_error["ok"] is False


def test_explicit_all_masked_row_without_causal_mask():
    rng = np.random.default_rng(21)
    query = rng.normal(size=(10, 8))
    key = rng.normal(size=(15, 8))
    value = rng.normal(size=(15, 5))
    mask = np.ones((10, 15), dtype=bool)
    mask[2, :] = False
    chunk = attention_forward(
        query,
        key,
        value,
        AttentionConfig(dtype_name="float64", chunk_size=6, causal=False),
        valid_mask=mask,
    )
    reference = naive_attention(
        query, key, value, causal=False, valid_mask=mask
    )
    assert chunk["all_masked_rows"] == [2]
    assert np.all(chunk["output"][2] == 0.0)
    assert np.isneginf(chunk["logsumexp"][2])
    assert np.allclose(
        np.delete(chunk["output"], 2, axis=0),
        np.delete(reference["output"], 2, axis=0),
        atol=1e-12,
    )


if __name__ == "__main__":
    test_causal_tail_allmasked_overflow_matches_naive()
    test_dense_mode_has_distinct_semantics()
    test_validation_errors_short_circuit()
    test_explicit_all_masked_row_without_causal_mask()
    print("All attention operator tests passed.")
