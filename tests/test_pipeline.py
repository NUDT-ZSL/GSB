"""关键正确性测试：数据确定性、BPTT 梯度、恢复等价、审计与修订回看。"""

from __future__ import annotations

import math

import numpy as np
import pytest

from orchard_phenology.config import CONFIG
from orchard_phenology.dataset import build_dataset, save_dataset, load_dataset
from orchard_phenology.engine import (
    build_initial_params,
    make_checkpoint_at,
    run_epoch,
)
from orchard_phenology.metrics import (
    audit_accounting,
    audit_params,
    weighted_statistics,
    compare_statistics,
    weighted_statistics_from_account,
)
from orchard_phenology.model import (
    gradients_single,
    flatten_params,
    _forward_single,
)
from orchard_phenology.naive_resume import run_epoch_naive
from orchard_phenology.persistence import (
    lookup_plot_week,
    mark_plot_revision,
    save_run_artifacts,
)
from orchard_phenology.runner import _merge_signature, evaluate_combo


@pytest.fixture(scope="module")
def ds():
    return build_dataset()


@pytest.fixture(scope="module")
def params(ds):
    return build_initial_params(ds)


def test_dataset_is_deterministic_and_complete(ds):
    again = build_dataset()
    np.testing.assert_array_equal(ds.sample_ids, again.sample_ids)
    np.testing.assert_array_equal(ds.labels, again.labels)
    np.testing.assert_array_equal(ds.inputs, again.inputs)
    for tier in CONFIG.tiers:
        np.testing.assert_array_equal(
            ds.weights[tier.name], again.weights[tier.name]
        )
        for shard in CONFIG.shards:
            order = ds.shard_orders[(tier.name, shard.name)]
            assert sorted(order.tolist()) == list(range(order.shape[0]))
    # 补齐段与有效观测并存
    assert ds.valid_masks.min() == 0.0 and ds.valid_masks.max() == 1.0
    # 偏斜档位稀有权重占比必须超过 60%
    assert ds.rare_weight_share("skewed") > CONFIG.dataset.skew_min_rare_share


def test_dataset_roundtrip(tmp_path, ds):
    save_dataset(ds, tmp_path / "ds")
    loaded = load_dataset(tmp_path / "ds")
    np.testing.assert_array_equal(loaded.inputs, ds.inputs)
    assert loaded.data_version == ds.data_version
    assert loaded.rare_weight_share("skewed") == ds.rare_weight_share("skewed")


def test_bptt_gradients_match_numerical(ds, params):
    sample = 0
    seq, mask = ds.inputs[sample], ds.valid_masks[sample]
    label = int(ds.labels[sample])
    analytic = gradients_single(seq, mask, label, params)
    eps = 1e-6
    # 单一随机流贯穿所有张量，避免不同张量重复抽到同一扁平索引而错位比较
    rng = np.random.default_rng(20261209)

    def numerical_loss(work_params):
        # 固定平移的 log-sum-exp，避免 max() 钳制在扰动下切换分段，
        # 与 loss_single 在数学上等价但对有限差分处处光滑。
        logits, _, _ = _forward_single(seq, mask, work_params)
        shifted = logits - 100.0
        return float(-shifted[label] + np.log(np.exp(shifted).sum()))

    for key in ("W_x", "W_h", "b_h", "W_y", "b_y"):
        grad = analytic[key]
        # 每个参数张量抽查若干标量做有限差分，避免用例过慢
        idxs = rng.integers(0, grad.size, size=min(6, grad.size))
        for flat_idx in idxs:
            coord = np.unravel_index(flat_idx, grad.shape)
            original = params[key][coord]
            params[key][coord] = original + eps
            plus = numerical_loss(params)
            params[key][coord] = original - eps
            minus = numerical_loss(params)
            params[key][coord] = original
            numerical = (plus - minus) / (2 * eps)
            assert math.isfinite(numerical)
            assert abs(numerical - grad[coord]) < 1e-5


@pytest.mark.parametrize("tier", [t.name for t in CONFIG.tiers])
@pytest.mark.parametrize("shard", [s.name for s in CONFIG.shards])
@pytest.mark.parametrize("cp", [c for c in CONFIG.checkpoints])
def test_resume_matches_continuous(ds, params, tier, shard, cp, tmp_path):
    checkpoint = make_checkpoint_at(
        ds, tier, shard, params, cp.offset, cp.name, tmp_path
    )
    reference, resumed, verdict, _ = evaluate_combo(
        ds, params, tier, shard, checkpoint
    )
    assert verdict.passed, verdict.failures
    accounting = audit_accounting(ds, tier, resumed)
    assert not accounting.double_counted and not accounting.never_counted
    assert accounting.match_ratio >= ds.cfg.accounting_min_ratio
    param_audit = audit_params(reference.params, resumed.params, ds.cfg)
    assert param_audit.within_ratio >= ds.cfg.param_min_ratio
    np.testing.assert_array_equal(
        flatten_params(reference.params), flatten_params(resumed.params)
    )
    assert len(reference.updates) == len(resumed.updates)
    assert reference.tail_sample_count == resumed.tail_sample_count
    assert _merge_signature(reference) == _merge_signature(resumed)


def test_skewed_high_weight_and_weighted_stats(ds, params, tmp_path):
    checkpoint = make_checkpoint_at(
        ds, "skewed", "interleave", params, 300, "cp", tmp_path
    )
    reference, resumed, verdict, _ = evaluate_combo(
        ds, params, "skewed", "interleave", checkpoint
    )
    accounting = audit_accounting(ds, "skewed", resumed)
    assert accounting.high_weight_mismatches == []
    ref_stats = weighted_statistics(ds, "skewed")
    got_stats = weighted_statistics_from_account(
        ds, "skewed", resumed.account_counts
    )
    diffs = compare_statistics(ref_stats, got_stats)
    assert max(diffs.values()) <= ds.cfg.weighted_stat_tol
    assert verdict.passed


def test_partial_window_no_loss_or_duplication(ds, params, tmp_path):
    checkpoint = make_checkpoint_at(
        ds, "skewed", "block_shuffle", params, 700, "cp", tmp_path
    )
    assert checkpoint.partial_window
    reference = run_epoch(ds, "skewed", "block_shuffle", params)
    resumed = run_epoch(ds, "skewed", "block_shuffle", params, resume=checkpoint)
    assert reference.tail_sample_count == resumed.tail_sample_count
    assert len(reference.updates) == len(resumed.updates)
    accounting = audit_accounting(ds, "skewed", resumed)
    assert accounting.counted_total == accounting.declared_total


def test_naive_faults_are_detected(ds, params, tmp_path):
    checkpoint = make_checkpoint_at(
        ds, "skewed", "interleave", params, 300, "cp", tmp_path
    )
    dropped = run_epoch_naive(ds, "skewed", "interleave", checkpoint, duplicate=False)
    duplicated = run_epoch_naive(ds, "skewed", "interleave", checkpoint, duplicate=True)
    assert audit_accounting(ds, "skewed", dropped).never_counted
    assert audit_accounting(ds, "skewed", duplicated).double_counted
    ref_stats = weighted_statistics(ds, "skewed")
    bad_stats = weighted_statistics_from_account(
        ds, "skewed", duplicated.account_counts
    )
    assert max(compare_statistics(ref_stats, bad_stats).values()) > ds.cfg.weighted_stat_tol


def test_revision_is_flagged_not_silently_reused(ds, params, tmp_path):
    checkpoint = make_checkpoint_at(
        ds, "skewed", "interleave", params, 300, "cp", tmp_path / "cp"
    )
    reference = run_epoch(ds, "skewed", "interleave", params)
    resumed = run_epoch(ds, "skewed", "interleave", params, resume=checkpoint)
    accounting = audit_accounting(ds, "skewed", resumed)
    param_audit = audit_params(reference.params, resumed.params, ds.cfg)
    save_run_artifacts(
        tmp_path / "runs", ds, "combo", reference, resumed,
        accounting, param_audit, {}, {"partial_window": True},
    )
    plot_id = int(ds.plot_ids[0])
    before = lookup_plot_week(tmp_path / "runs", ds, "combo", plot_id)
    assert before["needs_recheck"] is False and before["records"]
    mark_plot_revision(ds, plot_id)
    after = lookup_plot_week(tmp_path / "runs", ds, "combo", plot_id)
    assert after["needs_recheck"] is True
    assert "重核" in after["recheck_reason"]
