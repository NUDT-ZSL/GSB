from __future__ import annotations

import numpy as np

from pollen_batch.chunking import (
    effective_chunk_size,
    estimate_peak_memory,
    select_chunk_size,
)
from pollen_batch.models import RunConfig, SampleRecord


def sample(length: int, *, sample_id: str = "sample") -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id,
        length=length,
        counts=np.zeros(length, dtype=np.float64),
        valid=np.ones(length, dtype=np.bool_),
        source_index=0,
        array_key="s00",
    )


def test_selection_uses_actual_length_and_never_oversizes_short_sample() -> None:
    record = sample(37)
    config = RunConfig(
        chunk_sizes=(64, 128, 1024),
        memory_budgets_bytes=(1_000_000,),
        segment_width=11,
        fixed_overhead_bytes=1000,
    )
    selection = select_chunk_size(record, config, 1_000_000)
    assert selection.status == "processed"
    assert selection.chunk_size == 37
    assert selection.candidate_chunk_size == 64
    assert selection.clamped_to_length is True
    assert selection.memory_estimate.peak_bytes <= 1_000_000
    assert effective_chunk_size(1024, 37) == 37


def test_largest_legal_candidate_wins_when_budget_is_ample() -> None:
    record = sample(5000)
    config = RunConfig(
        chunk_sizes=(64, 128, 512, 1024, 4096),
        memory_budgets_bytes=(1_000_000,),
        segment_width=100,
        fixed_overhead_bytes=1000,
    )
    selection = select_chunk_size(record, config, 1_000_000)
    assert selection.chunk_size == 4096
    assert selection.reason_code == "LARGEST_ELIGIBLE_CANDIDATE_WITHIN_BUDGET"
    assert selection.memory_estimate.within_budget is True


def test_lower_budget_reduces_chunk_and_infeasible_is_reported() -> None:
    record = sample(90000)
    config = RunConfig(
        chunk_sizes=(64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384, 32768, 65536),
        memory_budgets_bytes=(8_388_608, 2_097_152, 1_835_008, 1_572_864),
        segment_width=217,
        fixed_overhead_bytes=65536,
    )
    selections = [
        select_chunk_size(record, config, budget)
        for budget in config.memory_budgets_bytes
    ]
    assert selections[0].chunk_size == 65536
    assert selections[1].chunk_size == 32768
    assert selections[2].chunk_size == 16384
    assert selections[3].status == "infeasible"
    assert selections[3].reason_code == "MEMORY_BUDGET_INFEASIBLE"
    for selection in selections[:3]:
        assert selection.memory_estimate.peak_bytes <= selection.budget_bytes


def test_peak_memory_model_is_monotonic_in_chunk_size() -> None:
    small = estimate_peak_memory(1000, 64, 100, 1000)
    large = estimate_peak_memory(1000, 512, 100, 1000)
    assert small.peak_bytes < large.peak_bytes
    assert (large.peak_bytes - small.peak_bytes) == (512 - 64) * 8


def test_zero_length_sample_needs_no_block() -> None:
    record = sample(0)
    config = RunConfig(
        chunk_sizes=(64, 512),
        memory_budgets_bytes=(1000,),
        segment_width=10,
        fixed_overhead_bytes=100,
    )
    selection = select_chunk_size(record, config, 1000)
    assert selection.status == "processed"
    assert selection.chunk_size == 0
    assert selection.reason_code == "ZERO_LENGTH_NO_CHUNK"
