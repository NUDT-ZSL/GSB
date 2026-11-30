#!/usr/bin/env python3
"""End-to-end dense attention operator demo.

Runs fixed-seed synthetic sequences covering:
  * non-divisible tail blocks,
  * explicitly fully masked query rows,
  * near-overflow/large-amplitude scores that defeat a naive unshifted exp,
  * both causal-masked and fully dense attention semantics.

Writes a structured JSON report containing attention outputs, per-row
logsumexp, boundary statistics, error reports and chunk-size comparisons.
"""

import json
from pathlib import Path

import numpy as np

from attention_ops import (
    AttentionConfig,
    attention_forward,
    generate_sequence,
    naive_attention,
    validate_inputs,
)
from attention_ops.metrics import compare_outputs, run_chunk_sweep
from attention_ops.reportio import to_jsonable


SEED = 20261201
SEQ_LEN = 257
KEY_DIM = 32
VALUE_DIM = 24
PRIMARY_CHUNK = 64
SWEEP_CHUNKS = [16, 32, 37, 64, 128, 256, 257]
DENSE_SEQ_LEN = 97
DENSE_CHUNK = 32
DENSE_SWEEP_CHUNKS = [16, 32, 50, 97]
REPORT_PATH = Path("artifacts/attention_report.json")


def _overflow_demonstration(query, key, scale):
    """Document that unshifted exponentiation overflows while shifted exp does not."""
    raw_scores = np.matmul(query.astype(np.float64), key.astype(np.float64).T) * scale
    max_raw = float(raw_scores.max())
    min_raw = float(raw_scores.min())
    with np.errstate(over="ignore"):
        unshifted_exp = np.exp(raw_scores)
        shifted_exp = np.exp(raw_scores - max_raw)
    return {
        "max_raw_score": max_raw,
        "min_raw_score": min_raw,
        "float64_exp_overflow_threshold": float(np.log(np.finfo(np.float64).max)),
        "unshifted_exp_contains_inf": bool(np.isinf(unshifted_exp).any()),
        "unshifted_exp_inf_count": int(np.isinf(unshifted_exp).sum()),
        "shifted_exp_all_finite": bool(np.isfinite(shifted_exp).all()),
        "shifted_exp_max": float(shifted_exp.max()),
        "conclusion": (
            "A direct exp of raw scores overflows; row-max subtraction keeps "
            "both the naive and chunked stable paths finite."
        ),
    }


def _build_case(
    name,
    seq_len,
    key_dim,
    value_dim,
    causal,
    chunk_size,
    sweep_chunks,
    extra_masked_rows,
):
    query, key, value, valid_mask, generation = generate_sequence(
        seq_len=seq_len,
        key_dim=key_dim,
        value_dim=value_dim,
        seed=SEED,
        large_amplitude=True,
        causal=causal,
        extra_masked_rows=extra_masked_rows,
    )
    scale = 1.0 / np.sqrt(np.float64(key_dim))

    config = AttentionConfig(
        dtype_name="float64",
        chunk_size=chunk_size,
        causal=causal,
        scale=float(scale),
    )
    chunk_result = attention_forward(
        query, key, value, config, valid_mask=valid_mask
    )
    if not chunk_result["ok"]:
        raise RuntimeError(f"Chunked attention failed for {name}: {chunk_result}")

    reference = naive_attention(
        query,
        key,
        value,
        causal=causal,
        valid_mask=valid_mask,
        scale=float(scale),
    )
    error_report = compare_outputs(chunk_result, reference, "float64")
    sweep = run_chunk_sweep(
        query,
        key,
        value,
        sweep_chunks,
        reference=reference,
        causal=causal,
        valid_mask=valid_mask,
        scale=float(scale),
        repeats=5,
    )

    return {
        "case_name": name,
        "semantics": "causal_masked_attention" if causal else "fully_dense_attention",
        "input_generation": generation,
        "input_shapes": {
            "query": list(query.shape),
            "key": list(key.shape),
            "value": list(value.shape),
            "valid_mask": list(valid_mask.shape),
        },
        "overflow_check": _overflow_demonstration(query, key, float(scale)),
        "chunked_path": {
            "precision": chunk_result["precision"],
            "chunk_size": chunk_result["chunk_size"],
            "causal": chunk_result["causal"],
            "explicit_mask_used": chunk_result["boundary_stats"]["explicit_mask_used"],
            "boundary_stats": chunk_result["boundary_stats"],
            "block_accounting": chunk_result["block_accounting"],
        },
        "reference_path": {
            "precision": reference["precision"],
            "chunk_size": reference["chunk_size"],
            "causal": reference["causal"],
            "explicit_mask_used": reference["explicit_mask_used"],
            "full_score_matrix_materialized": True,
            "full_score_matrix_elements": reference["full_score_matrix_elements"],
        },
        "attention_output": chunk_result["output_float64"],
        "reference_attention_output": reference["output"],
        "logsumexp": chunk_result["logsumexp"],
        "reference_logsumexp": reference["logsumexp"],
        "all_masked_rows": chunk_result["all_masked_rows"],
        "error_report": error_report,
        "chunk_comparison": sweep,
    }


def _validation_demo():
    base_q = np.zeros((4, 8), dtype=np.float64)
    base_k = np.zeros((5, 8), dtype=np.float64)
    base_v = np.zeros((5, 6), dtype=np.float64)
    config = {"dtype": "float64", "chunk_size": 2, "causal": True}
    cases = []

    bad_kv = validate_inputs(
        base_q, base_k, np.zeros((6, 6), dtype=np.float64), config
    )
    bad_qk = validate_inputs(
        base_q, np.zeros((5, 7), dtype=np.float64), base_v, config
    )
    bad_shape = validate_inputs(
        np.zeros(8, dtype=np.float64), base_k, base_v, config
    )
    bad_precision = validate_inputs(
        base_q, base_k, base_v, {"dtype": "bfloat16", "chunk_size": 2}
    )
    bad_chunk = validate_inputs(
        base_q, base_k, base_v, {"dtype": "float64", "chunk_size": 0}
    )
    for label, result in (
        ("kv_row_mismatch", bad_kv),
        ("qk_dim_mismatch", bad_qk),
        ("non_2d_query", bad_shape),
        ("unsupported_precision", bad_precision),
        ("invalid_chunk_size", bad_chunk),
    ):
        cases.append({"case": label, "result": result})
    return cases


def main():
    causal_case = _build_case(
        name="causal_with_tail_allmasked_and_overflow",
        seq_len=SEQ_LEN,
        key_dim=KEY_DIM,
        value_dim=VALUE_DIM,
        causal=True,
        chunk_size=PRIMARY_CHUNK,
        sweep_chunks=SWEEP_CHUNKS,
        extra_masked_rows=3,
    )
    dense_case = _build_case(
        name="dense_with_tail_and_overflow",
        seq_len=DENSE_SEQ_LEN,
        key_dim=KEY_DIM,
        value_dim=VALUE_DIM,
        causal=False,
        chunk_size=DENSE_CHUNK,
        sweep_chunks=DENSE_SWEEP_CHUNKS,
        extra_masked_rows=2,
    )

    report = {
        "report_name": "dense_attention_chunked_forward_report",
        "seed": SEED,
        "numpy_version": np.__version__,
        "logsumexp_json_convention": {
            "null_means": "-Infinity for a fully masked query row",
            "finite_values_are_natural_log_values": True,
        },
        "acceptance": {
            "float64_output_tolerance": 1e-10,
            "causal_case_passed": causal_case["error_report"]["all_elements_within_tolerance"],
            "dense_case_passed": dense_case["error_report"]["all_elements_within_tolerance"],
            "causal_logsumexp_neg_infinity_match": causal_case["error_report"][
                "logsumexp_neg_infinity_match"
            ],
            "dense_logsumexp_neg_infinity_match": dense_case["error_report"][
                "logsumexp_neg_infinity_match"
            ],
        },
        "validation_error_demo": _validation_demo(),
        "cases": [causal_case, dense_case],
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with REPORT_PATH.open("w", encoding="utf-8") as handle:
        json.dump(to_jsonable(report), handle, indent=2, allow_nan=False)

    print(f"Wrote structured report: {REPORT_PATH}")
    for case in report["cases"]:
        error = case["error_report"]
        boundary = case["chunked_path"]["boundary_stats"]
        print(
            f"[{case['semantics']}] N={case['input_shapes']['query'][0]} "
            f"chunk={case['chunked_path']['chunk_size']} "
            f"max_abs_err={error['max_abs_error']:.3e} "
            f"max_rel_err={error['max_relative_error']:.3e} "
            f"all_masked={boundary['all_masked_row_count']} "
            f"tail={boundary['tail_block_columns']} "
            f"recommended_chunk={case['chunk_comparison']['recommended_chunk_size']}"
        )


if __name__ == "__main__":
    main()
