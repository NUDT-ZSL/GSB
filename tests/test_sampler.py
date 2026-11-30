from __future__ import annotations

from sft_conflict.sampler import DynamicTaskSampler


def test_uniform_sampler_keeps_equal_weights():
    sampler = DynamicTaskSampler(["a", "b", "c"], uniform=True)
    losses = {"a": 1.0, "b": 2.0, "c": 3.0}
    pairs = {("a", "b"): 0.9, ("a", "c"): 0.9, ("b", "c"): 0.1}
    weights = sampler.update(0, losses, {"a": 0.9, "b": 0.5, "c": 0.5}, pair_conflict_values=pairs)
    assert weights == {"a": 1 / 3, "b": 1 / 3, "c": 1 / 3}


def test_persistent_conflict_downweights_and_shelves():
    sampler = DynamicTaskSampler(
        ["a", "b", "c"], conflict_threshold=0.5, patience=2, penalty_floor=0.4
    )
    losses = {"a": 1.0, "b": 1.0, "c": 1.0}
    pairs = {("a", "b"): 0.9, ("a", "c"): 0.1, ("b", "c"): 0.1}
    score = {"a": 0.9, "b": 0.9, "c": 0.1}
    sampler.update(1, losses, score, pair_conflict_values=pairs)
    sampler.update(2, losses, score, pair_conflict_values=pairs)
    second = sampler.update(3, losses, score, pair_conflict_values=pairs)
    assert sampler.states["a"].shelved and sampler.states["b"].shelved
    assert not sampler.states["c"].shelved
    assert second["a"] < second["c"] and second["b"] < second["c"]
    assert abs(sum(second.values()) - 1.0) < 1e-9


def test_shelved_samples_are_staged_for_curriculum():
    sampler = DynamicTaskSampler(
        ["a", "b"], conflict_threshold=0.5, patience=1, penalty_floor=0.4
    )
    pairs = {("a", "b"): 0.95}
    sampler.update(
        1,
        {"a": 1.0, "b": 1.0},
        {"a": 0.95, "b": 0.95},
        batch_sample_ids={"a": ["s1"], "b": ["s2"]},
        pair_conflict_values=pairs,
    )
    assert "s1" in sampler.shelved_sample_ids["a"]
    assert "s2" in sampler.shelved_sample_ids["b"]


def test_recovery_after_conflict_calms_down():
    sampler = DynamicTaskSampler(
        ["a", "b"], conflict_threshold=0.5, patience=1, restore_after=1, penalty_floor=0.4
    )
    hot = {("a", "b"): 0.9}
    cold = {("a", "b"): 0.1}
    score_hot = {"a": 0.9, "b": 0.9}
    score_cold = {"a": 0.1, "b": 0.1}
    sampler.update(1, {"a": 1.0, "b": 1.0}, score_hot, pair_conflict_values=hot)
    assert sampler.states["a"].shelved
    sampler.update(2, {"a": 1.0, "b": 1.0}, score_cold, pair_conflict_values=cold)
    assert not sampler.states["a"].shelved
