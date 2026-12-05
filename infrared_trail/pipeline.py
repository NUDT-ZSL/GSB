"""端到端管线编排与受影响帧局部重算。

全量运行得到基线后，若某条轨迹某帧的核长度/正则参数被调整：
依据轨迹归属，把该帧及经由共享（交叉叠压）剪影质心受影响的后续帧
识别为受影响帧，仅重算这些帧的 PSF、恢复帧与清晰度分区，
再与全量重算结果逐像素比对，定位差异环节。
"""

from dataclasses import asdict

import numpy as np

from .config import CONFIG
from .deconv import restore_sequence
from .diagnostics import render_sequence
from .generator import generate_sample
from .metrics import (compare_centroids, digest_sample, mean_ssim,
                      pixel_diff_count)
from .psf import compare_psf, synthesize_psf
from .quality import assess_sequence
from .segments import segment_frames
from .tracker import build_tracks, compare_tracks


def run_full_pipeline(cfg=CONFIG):
    """执行一次完整管线并缓存全部中间产物。"""
    sample = generate_sample(cfg)
    segments, background, foregrounds = segment_frames(
        sample.observed, sample.noise_sigma)
    tracks = build_tracks(segments, cfg.n_frames)

    psf_by_track = {}
    for t in tracks:
        psf_by_track[t.track_id] = synthesize_psf(t, cfg.n_frames)

    restored, metas, residuals = restore_sequence(
        sample.observed, background, psf_by_track, sample.noise_sigma)
    quality = assess_sequence(restored, residuals, psf_by_track)
    diag_images, diag_records = render_sequence(
        restored, residuals, psf_by_track, quality)

    return {
        "sample": sample, "segments": segments, "background": background,
        "tracks": tracks, "psf": psf_by_track, "restored": restored,
        "metas": metas, "residuals": residuals, "quality": quality,
        "diag_images": diag_images, "diag_records": diag_records}


def affected_frames(track, adjust_frame, all_tracks):
    """识别受影响帧：调整帧 + 同轨迹后续帧 + 共享叠压质心的轨迹帧。"""
    own = {f for f in track.positions if f >= adjust_frame}
    shared = set()
    for other in all_tracks:
        if other.track_id == track.track_id:
            continue
        common = set(track.merged_frames) & set(other.merged_frames)
        for mf in common:
            if mf >= adjust_frame:
                shared |= {f for f in other.positions if f >= mf}
    return sorted(own | shared)


def local_recompute_check(base, track_id, adjust_frame,
                          length_scale=1.18, lambda_scale=1.25):
    """模拟一次核长度/正则调整，比较局部重算与全量重算。"""
    cfg = base["sample"].config
    track = next(t for t in base["tracks"] if t.track_id == track_id)

    def build_adjusted():
        psf = {}
        for t in base["tracks"]:
            psf[t.track_id] = synthesize_psf(t, cfg.n_frames)
        if adjust_frame in psf[track_id]:
            item = psf[track_id][adjust_frame]
            # 用调整后的长度重建核（方向保持）
            angle = item["angle"]
            new_len = item["length"] * length_scale
            delta = np.array([np.cos(angle), np.sin(angle)]) * new_len
            from .psf import line_kernel_from_delta
            item["kernel"] = line_kernel_from_delta(delta)
            item["length"] = new_len
        return psf

    # 全量重算（调整后所有帧）
    psf_adj = build_adjusted()
    full_restored, full_metas, full_res = restore_sequence(
        base["sample"].observed, base["background"], psf_adj,
        base["sample"].noise_sigma)
    full_quality = assess_sequence(full_restored, full_res, psf_adj)

    # 局部重算：仅受影响帧
    frames = affected_frames(track, adjust_frame, base["tracks"])
    local_restored, local_metas, local_res = restore_sequence(
        base["sample"].observed, base["background"], psf_adj,
        base["sample"].noise_sigma, frames=frames,
        base_restored=base["restored"], base_residuals=base["residuals"])
    local_quality = assess_sequence(local_restored, local_res, psf_adj,
                                    frames=frames)

    # 逐像素比对（未受影响帧应完全不变）
    diff_restored = pixel_diff_count(full_restored, local_restored)
    diff_residual = pixel_diff_count(full_res, local_res)
    unaffected = [f for f in range(cfg.n_frames) if f not in frames]
    untouched_diff = sum(
        pixel_diff_count(full_restored[f:f + 1], local_restored[f:f + 1])
        for f in unaffected)

    quality_mismatch = []
    for f in frames:
        for a, b in zip(full_quality[f], local_quality[f]):
            if a.cause != b.cause or a.ok != b.ok:
                quality_mismatch.append(f)
                break

    # PSF 环节差异（仅调整帧应存在）
    psf_diff_frames = []
    for tid, m in psf_adj.items():
        base_map = base["psf"][tid]
        for f, item in m.items():
            if f in base_map and (
                    item["kernel"].shape != base_map[f]["kernel"].shape or
                    abs(item["length"] - base_map[f]["length"]) > 1e-9 or
                    abs(float(item["kernel"].sum()) -
                        float(base_map[f]["kernel"].sum())) > 1e-9):
                psf_diff_frames.append((tid, f))

    stage = []
    if psf_diff_frames:
        stage.append("point_spread_function")
    if diff_restored:
        stage.append("restored_frame")
    if quality_mismatch:
        stage.append("quality_partition")

    return {
        "adjusted_track": track_id, "adjusted_frame": adjust_frame,
        "affected_frames": frames, "unaffected_frames": unaffected,
        "pixel_consistent": diff_restored == 0 and diff_residual == 0,
        "restored_pixel_diff": diff_restored,
        "residual_pixel_diff": diff_residual,
        "untouched_frame_diff": untouched_diff,
        "quality_partition_mismatch_frames": quality_mismatch,
        "psf_changed": psf_diff_frames,
        "differing_stages": stage,
        "lambda_scale": lambda_scale}


def acceptance_report(cfg=CONFIG):
    """汇总所有验收核对项。"""
    base = run_full_pipeline(cfg)
    sample = base["sample"]
    centroid_report = compare_centroids(base["segments"], sample)
    track_report = compare_tracks(base["tracks"], sample)
    psf_report = compare_psf(base["psf"], sample)

    ssim_restored = mean_ssim(base["restored"], sample.sharp)
    ssim_observed = mean_ssim(sample.observed, sample.sharp)

    # 确定性：重复生成并比对摘要
    sample2 = generate_sample(cfg)
    deterministic = digest_sample(sample) == digest_sample(sample2)
    byte_identical = np.array_equal(sample.observed, sample2.observed) and \
        all(np.array_equal(a.positions, b.positions)
            for a, b in zip(sample.tracks, sample2.tracks))

    # 交叉样本必须是两条轨迹
    n_tracks = len(base["tracks"])
    crossing_ok = n_tracks == 2 and len(sample.merged_frames) > 0

    # 局部重算一致性
    target_track = base["tracks"][0].track_id
    adj_frame = max(0, sample.merged_frames[0] - 1) if sample.merged_frames \
        else 2
    recompute = local_recompute_check(base, target_track, adj_frame)

    diag_ok = all(r["all_pass"] for r in base["diag_records"])

    return {
        "base": base,
        "centroid": centroid_report,
        "tracks": track_report,
        "psf": psf_report,
        "ssim": {"restored": ssim_restored, "observed": ssim_observed,
                 "improved": ssim_restored > ssim_observed},
        "deterministic": {"digest_equal": deterministic,
                          "byte_identical": byte_identical},
        "crossing": {"n_tracks": n_tracks,
                     "merged_frames": sample.merged_frames, "ok": crossing_ok},
        "recompute": recompute,
        "diagnostics_pass": diag_ok}

