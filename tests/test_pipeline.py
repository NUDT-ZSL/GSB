"""验收测试：覆盖样本生成、轨迹、PSF、去卷积、分区、局部重算与诊断。"""

import numpy as np
import pytest

from infrared_trail.config import THRESH
from infrared_trail.deconv import restore_sequence
from infrared_trail.diagnostics import render_sequence
from infrared_trail.generator import generate_sample
from infrared_trail.metrics import (compare_centroids, digest_sample,
                                    mean_ssim, pixel_diff_count, ssim)
from infrared_trail.pipeline import (acceptance_report, affected_frames,
                                     local_recompute_check, run_full_pipeline)
from infrared_trail.psf import compare_psf, synthesize_psf
from infrared_trail.quality import assess_sequence
from infrared_trail.segments import label_components, segment_frames
from infrared_trail.tracker import build_tracks, compare_tracks


@pytest.fixture(scope="module")
def base():
    return run_full_pipeline()


def test_generator_deterministic_byte_identical():
    # 要求 7：同配置重复生成，帧与真值逐字节一致
    s1, s2 = generate_sample(), generate_sample()
    assert digest_sample(s1) == digest_sample(s2)
    assert np.array_equal(s1.observed, s2.observed)
    assert np.array_equal(s1.sharp, s2.sharp)
    for a, b in zip(s1.tracks, s2.tracks):
        assert np.array_equal(a.positions, b.positions)
        assert np.array_equal(a.psf_angles, b.psf_angles)
        assert np.array_equal(a.psf_lengths, b.psf_lengths)


def test_generator_contains_required_artifacts():
    s = generate_sample()
    assert s.observed.ndim == 3
    assert len(s.tracks) == 2
    assert len(s.merged_frames) >= 1
    assert len(s.clutter) >= 1
    for t in s.tracks:
        assert len(t.psf_kernels) == s.config.n_frames
        for k in t.psf_kernels:
            assert pytest.approx(float(k.sum()), abs=1e-12) == 1.0


def test_connected_components_basic():
    mask = np.zeros((10, 10), dtype=bool)
    mask[1:3, 1:3] = True
    mask[7:9, 7:9] = True
    lab, ids = label_components(mask)
    assert len(ids) == 2


def test_centroid_accuracy_and_clutter_removal(base):
    # 要求 1：质心偏差在容差内，孤立亮斑被剔除
    sample = base["sample"]
    report = compare_centroids(base["segments"], sample)
    assert report["max_err"] <= THRESH.centroid_tol
    assert report["violations"] == []
    # 每帧只剩动物剪影（叠压帧 1 个，其余 2 个）
    for f, segs in enumerate(base["segments"]):
        assert 1 <= len(segs) <= 2


def test_two_tracks_not_merged_at_crossing(base):
    # 要求 2：交叉样本必须判为两条轨迹
    reports = compare_tracks(base["tracks"], base["sample"])
    assert len(base["tracks"]) == 2
    assert len(reports) == 2
    for r in reports:
        assert r["n_frames"] >= base["sample"].config.n_frames - 1
        assert r["max_err"] <= THRESH.track_tol
        assert r["violations"] == []
    merged = set(base["sample"].merged_frames)
    assert merged and merged.issubset(set(base["tracks"][0].merged_frames))


def test_psf_angle_length_within_tolerance(base):
    # 要求 3：核方向角与长度偏差在容差内
    reports = compare_psf(base["psf"], base["sample"])
    assert len(reports) == 2
    for r in reports:
        assert r["max_angle_err"] <= THRESH.kernel_angle_tol_deg
        assert r["max_len_err"] <= THRESH.kernel_len_tol
        assert r["violations"] == []


def test_deconv_metadata_and_ssim_improvement(base):
    # 要求 4：恢复帧 SSIM 优于未处理帧，且元数据完整
    sample = base["sample"]
    assert mean_ssim(base["restored"], sample.sharp) > \
           mean_ssim(sample.observed, sample.sharp)
    for f, metas in base["metas"].items():
        assert metas
        for m in metas:
            assert m.iterations > 0
            assert m.residual_energy >= 0
            assert m.lambda_reg > 0
            assert m.stop_reason


def test_quality_partition_has_both_residual_causes(base):
    # 要求 5：残留区域可区分核估计偏差与噪声放大
    causes = {b.cause for blocks in base["quality"].values() for b in blocks}
    assert "kernel_bias" in causes
    assert "noise_amplification" in causes
    for blocks in base["quality"].values():
        for b in blocks:
            if not b.ok and b.cause != "background":
                assert b.bbox[2] > b.bbox[0]
                assert b.sharpness >= 0


def test_affected_frames_propagation(base):
    # 要求 6：受影响帧包含调整帧、同轨迹后续帧与共享叠压帧
    sample = base["sample"]
    track = base["tracks"][0]
    adj = sample.merged_frames[0]
    frames = affected_frames(track, adj, base["tracks"])
    assert adj in frames
    assert sample.config.n_frames - 1 in frames
    # 另一轨迹在共享叠压帧之后的帧也应受影响
    other = base["tracks"][1]
    shared_after = [f for f in other.positions
                    if f >= adj and f in other.merged_frames or f > adj]
    assert any(f in frames for f in shared_after)


def test_local_recompute_matches_full_recompute(base):
    # 要求 6：局部重算与全量重算逐像素一致
    sample = base["sample"]
    adj = sample.merged_frames[0]
    result = local_recompute_check(base, base["tracks"][0].track_id, adj)
    assert result["pixel_consistent"]
    assert result["restored_pixel_diff"] == 0
    assert result["residual_pixel_diff"] == 0
    assert result["untouched_frame_diff"] == 0
    assert "point_spread_function" in result["differing_stages"]


def test_diagnostic_self_check_passes(base):
    # 要求 8：诊断视图标注与核/分区结论一致
    images, records = render_sequence(
        base["restored"], base["residuals"], base["psf"], base["quality"])
    assert len(images) == base["sample"].config.n_frames
    assert all(r["all_pass"] for r in records)
    assert all(not r["mismatches"] for r in records)


def test_acceptance_report_overall():
    report = acceptance_report()
    assert report["deterministic"]["byte_identical"]
    assert report["crossing"]["ok"]
    assert report["ssim"]["improved"]
    assert report["recompute"]["pixel_consistent"]
    assert report["diagnostics_pass"]

