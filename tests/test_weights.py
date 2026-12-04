import numpy as np

from fusionlab.config import FusionConfig
from fusionlab.generator import generate_scene
from fusionlab.pyramid import build_pyramid
from fusionlab.weights import all_levels_contribution, compute_all_weights, contribution_stats


def test_contribution_stats_match_weight_sums():
    rng = np.random.default_rng(3)
    weight = rng.random((64, 64))
    stats = contribution_stats(weight)
    assert abs(stats["share_acoustic"] - weight.sum() / weight.size) < 1e-15
    assert abs(stats["share_acoustic"] + stats["share_visible"] - 1.0) < 1e-15
    assert stats["weight_sum_acoustic"] == float(weight.sum())
    assert stats["weight_sum_visible"] == float((1.0 - weight).sum())


def test_pipeline_weights_normalized_and_consistent():
    config = FusionConfig()
    scene = generate_scene(config.seed, config.size, config.pyramid_levels)
    vis_approx, _ = build_pyramid(scene.visible, config.pyramid_levels)
    int_approx, _ = build_pyramid(scene.acoustic_intensity, config.pyramid_levels)
    weights, _ = compute_all_weights(vis_approx, int_approx, config)
    assert len(weights) == config.pyramid_levels + 1
    for level, weight in enumerate(weights):
        assert weight.shape == vis_approx[level].shape
        assert weight.min() >= 0.0 and weight.max() <= 1.0
        rows = all_levels_contribution(weights)
        row = rows[level]
        assert row["share_vs_sum_err"] < 1e-12
        assert row["normalization_max_err"] < 1e-12


def test_weight_policy_prefers_acoustic_at_anomaly():
    """异常真值区域内声学权重应显著高于平坦背景，验证权重合理性。"""
    config = FusionConfig()
    scene = generate_scene(config.seed, config.size, config.pyramid_levels)
    vis_approx, _ = build_pyramid(scene.visible, config.pyramid_levels)
    int_approx, _ = build_pyramid(scene.acoustic_intensity, config.pyramid_levels)
    weights, _ = compute_all_weights(vis_approx, int_approx, config)
    anomaly_mean = weights[0][scene.anomaly_mask].mean()
    background = ~scene.edge_mask
    bg_mean = weights[0][background].mean()
    assert anomaly_mean > bg_mean + 0.1
