#!/usr/bin/env python3
"""井下摄像/换热录播冻结帧巡检程序入口。

首次运行即在样本输出目录写出固定种子的演示帧序列、逐帧整数签名、
差分能量、冻结区间、真值对照、局部重算对照与快照文件；全程离线可重复。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

from freeze_inspector import (
    SequenceConfig,
    SnapshotError,
    compare_recompute,
    detect,
    diff_energy,
    evaluate_intervals,
    full_recompute,
    generate_sequence,
    load_snapshot,
    partial_recompute,
    signatures_for_frames,
    write_snapshot,
)
from freeze_inspector.snapshot import build_snapshot_payload
from freeze_inspector.timeline import render_timeline


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_signatures(path: Path, generated: GeneratedSequence, signatures) -> None:
    header = ["frame_id", "timestamp_ms", "signature_length"] + [
        f"cell_{index}" for index in range(signatures.shape[1])
    ]
    rows = []
    for index, frame_id in enumerate(generated.frame_ids):
        row = {
            "frame_id": frame_id,
            "timestamp_ms": generated.timestamps_ms[index],
            "signature_length": signatures.shape[1],
        }
        row.update(
            {
                f"cell_{cell}": int(signatures[index, cell])
                for cell in range(signatures.shape[1])
            }
        )
        rows.append(row)
    _write_csv(path, header, rows)


def _write_intervals_csv(path: Path, intervals: list[dict]) -> None:
    fieldnames = [
        "start_frame",
        "end_frame",
        "duration_frames",
        "start_timestamp_ms",
        "end_timestamp_ms",
        "cause",
        "cause_label",
        "classification_basis",
    ]
    rows = [{key: interval.get(key) for key in fieldnames} for interval in intervals]
    _write_csv(path, fieldnames, rows)


def _write_truth_csv(path: Path, truth: list[dict]) -> None:
    _write_csv(
        path,
        ["start_frame", "end_frame", "duration_frames", "cause", "source"],
        truth,
    )


def _determinism_check(cfg: SequenceConfig) -> dict:
    """同一配置生成两次，逐帧逐元素核对，并核对签名可重复性。"""
    first = generate_sequence(cfg)
    second = generate_sequence(cfg)
    frames_equal = bool(np.array_equal(first.frames, second.frames))
    truth_equal = first.truth_intervals == second.truth_intervals
    static_equal = first.static_frames == second.static_frames
    sig_first = signatures_for_frames(first.frames, cfg)
    sig_second = signatures_for_frames(second.frames, cfg)
    signature_equal = bool(np.array_equal(sig_first, sig_second))
    fixed_length = len({sig.shape[1] for sig in (sig_first, sig_second)}) == 1
    return {
        "frames_identical": frames_equal,
        "truth_identical": truth_equal,
        "static_annotation_identical": static_equal,
        "signatures_identical": signature_equal,
        "fixed_signature_length": fixed_length,
        "signature_length": int(sig_first.shape[1]),
        "passed": all(
            (frames_equal, truth_equal, static_equal, signature_equal, fixed_length)
        ),
    }


def _snapshot_roundtrip(cfg, detection_result, generated: GeneratedSequence, out_dir: Path) -> dict:
    snapshot_path = out_dir / "snapshot.json"
    payload = build_snapshot_payload(
        cfg,
        detection_result,
        generated.frame_ids,
        generated.timestamps_ms,
        extra={"note": "固定种子演示序列巡检快照"},
    )
    write_snapshot(snapshot_path, payload)
    loaded = load_snapshot(
        snapshot_path,
        expected_sequence_version=cfg.sequence_version,
        expected_coverage_start=generated.frame_ids[0],
        expected_coverage_end=generated.frame_ids[-1],
        expected_frame_count=len(generated.frame_ids),
    )
    version_rejected = False
    try:
        load_snapshot(
            snapshot_path,
            expected_sequence_version="v9-stale",
            expected_coverage_start=generated.frame_ids[0],
            expected_coverage_end=generated.frame_ids[-1],
            expected_frame_count=len(generated.frame_ids),
        )
    except SnapshotError as exc:
        version_rejected = True
        version_reason = str(exc)
    coverage_rejected = False
    try:
        load_snapshot(
            snapshot_path,
            expected_sequence_version=cfg.sequence_version,
            expected_coverage_start=generated.frame_ids[0] + 1,
            expected_coverage_end=generated.frame_ids[-1],
            expected_frame_count=len(generated.frame_ids),
        )
    except SnapshotError as exc:
        coverage_rejected = True
        coverage_reason = str(exc)
    return {
        "snapshot_path": snapshot_path.name,
        "sequence_version": loaded["sequence_version"],
        "frame_coverage": loaded["frame_coverage"],
        "stale_version_rejected": version_rejected,
        "stale_version_reason": version_reason,
        "stale_coverage_rejected": coverage_rejected,
        "stale_coverage_reason": coverage_reason,
    }


def _tampered_recompute_check(cfg, generated, base_signatures, out_dir: Path) -> dict:
    """故意让局部结果携带过期签名，验证对照器能报出首个不一致帧与字段。"""
    start, end = 18, 26
    partial = partial_recompute(
        cfg,
        generated.frames,
        base_signatures,
        start,
        end,
        replacement_seed=cfg.seed + 777,
    )
    full = full_recompute(cfg, partial["frames"])
    healthy = compare_recompute(partial, full)

    stale = {
        **partial,
        "signatures": partial["signatures"].copy(),
        "recomputed_signature_frames": list(partial["recomputed_signature_frames"]),
    }
    # 模拟沿用了过期结果：把替换段中央一帧的签名回退成旧签名。
    tampered_frame = (start + end) // 2
    stale["signatures"][tampered_frame] = base_signatures[tampered_frame]
    stale_result = detect(cfg, stale["frames"], signatures=stale["signatures"])
    stale["result"] = stale_result
    broken = compare_recompute(stale, full)
    report = {
        "replaced_range": [start, end],
        "healthy_consistent": healthy.consistent,
        "healthy_first_mismatch": healthy.first_mismatch,
        "tampered_frame": tampered_frame,
        "tampered_consistent": broken.consistent,
        "tampered_first_mismatch": broken.first_mismatch,
        "tampered_signature_mismatch_frames": broken.signature_mismatch_frames,
    }
    with (out_dir / "recompute_comparison.json").open(
        "w", encoding="utf-8"
    ) as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    return report


def _parse_freeze_segments(raw: list[str]) -> tuple[tuple[int, int, str], ...]:
    """解析 --freeze 锚:长度[:link|gap_link] 参数。"""
    segments: list[tuple[int, int, str]] = []
    for item in raw:
        parts = item.split(":")
        if len(parts) not in (2, 3):
            raise argparse.ArgumentTypeError(
                f"--freeze 参数格式应为 锚帧:长度[:link|gap_link]，收到 {item!r}"
            )
        anchor, length = int(parts[0]), int(parts[1])
        kind = parts[2] if len(parts) == 3 else "link"
        if kind not in ("link", "gap_link") or length < 1:
            raise argparse.ArgumentTypeError(f"非法 --freeze 参数: {item!r}")
        segments.append((anchor, length, kind))
    return tuple(sorted(segments))


def _parse_static_segments(raw: list[str]) -> tuple[tuple[int, int], ...]:
    """解析 --static 起始帧:长度 参数。"""
    segments: list[tuple[int, int]] = []
    for item in raw:
        parts = item.split(":")
        if len(parts) != 2:
            raise argparse.ArgumentTypeError(
                f"--static 参数格式应为 起始帧:长度，收到 {item!r}"
            )
        start, length = int(parts[0]), int(parts[1])
        if length < 1:
            raise argparse.ArgumentTypeError(f"非法 --static 参数: {item!r}")
        segments.append((start, length))
    return tuple(sorted(segments))


def build_config(args: argparse.Namespace) -> SequenceConfig:
    kwargs = dict(
        sequence_name=args.sequence_name,
        sequence_version=args.sequence_version,
        scene=args.scene,
        frame_count=args.frame_count,
        seed=args.seed,
        noise_amplitude=args.noise_amplitude,
        diff_threshold=args.diff_threshold,
    )
    if args.freeze:
        kwargs["freeze_segments"] = _parse_freeze_segments(args.freeze)
    if args.static:
        kwargs["static_segments"] = _parse_static_segments(args.static)
    return SequenceConfig(**kwargs)


def run(args: argparse.Namespace) -> int:
    cfg = build_config(args)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 7. 固定种子生成器：帧、时间戳、真值与真实静止标注。
    generated = generate_sequence(cfg)
    np.savez_compressed(
        out_dir / "demo_frames.npz",
        frames=generated.frames,
        frame_ids=np.asarray(generated.frame_ids, dtype=np.int64),
        timestamps_ms=np.asarray(generated.timestamps_ms, dtype=np.int64),
    )
    _write_truth_csv(out_dir / "ground_truth_intervals.csv", generated.truth_intervals)
    with (out_dir / "ground_truth.json").open("w", encoding="utf-8") as handle:
        json.dump(
            {
                "truth_intervals": generated.truth_intervals,
                "static_frames": generated.static_frames,
                "timestamps_ms": generated.timestamps_ms,
            },
            handle,
            ensure_ascii=False,
            indent=2,
        )

    # 1. 逐帧固定长度整数签名。
    signatures = signatures_for_frames(generated.frames, cfg)
    _write_signatures(out_dir / "frame_signatures.csv", generated, signatures)

    # 2. 逐帧差分能量，首帧与间断处显式不可比。
    records = diff_energy(
        signatures,
        generated.frame_ids,
        generated.timestamps_ms,
        cfg.frame_interval_ms,
    )
    _write_csv(
        out_dir / "frame_diff_energy.csv",
        [
            "frame_id",
            "timestamp_ms",
            "previous_frame_id",
            "comparable",
            "energy",
            "reason",
        ],
        records,
    )

    # 3/4. 区间聚合、间断截断与成因判定。
    detection = detect(cfg, generated.frames, signatures=signatures)
    _write_intervals_csv(out_dir / "freeze_intervals.csv", detection.intervals)

    # 5. 与注入真值逐区间对照。
    evaluation = evaluate_intervals(detection.intervals, generated.truth_intervals)
    with (out_dir / "evaluation_report.json").open(
        "w", encoding="utf-8"
    ) as handle:
        json.dump(evaluation, handle, ensure_ascii=False, indent=2)

    # 6. 局部重算 vs 全量重算（含一次故意过期结果的反向验证）。
    recompute_report = _tampered_recompute_check(
        cfg, generated, signatures, out_dir
    )

    # 可重复性校验。
    determinism = _determinism_check(cfg)

    # 8. 快照与版本/覆盖范围守卫。
    snapshot_report = _snapshot_roundtrip(cfg, detection, generated, out_dir)

    timeline_text = render_timeline(
        detection.intervals, detection.frame_records, cfg.frame_interval_ms
    )
    (out_dir / "timeline.txt").write_text(timeline_text + "\n", encoding="utf-8")

    summary = {
        "sequence_name": cfg.sequence_name,
        "sequence_version": cfg.sequence_version,
        "frame_count": cfg.frame_count,
        "signature_length": int(signatures.shape[1]),
        "incomparable_frames": [
            record["frame_id"]
            for record in records
            if not record["comparable"]
        ],
        "detected_interval_count": len(detection.intervals),
        "evaluation": evaluation,
        "determinism_check": determinism,
        "snapshot_check": snapshot_report,
        "recompute_check": recompute_report,
        "outputs": sorted(path.name for path in out_dir.iterdir() if path.is_file()),
    }
    with (out_dir / "run_summary.json").open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)

    print(timeline_text)
    print()
    print("真值对照：", json.dumps(evaluation, ensure_ascii=False))
    print()
    print("可重复性检查：", json.dumps(determinism, ensure_ascii=False))
    print("快照守卫：", json.dumps(snapshot_report, ensure_ascii=False))
    print("重算对照：", json.dumps(recompute_report, ensure_ascii=False))
    print(f"\n全部样本输出已写入: {out_dir.resolve()}")
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="固定种子演示序列的冻结帧巡检与成因标注程序"
    )
    parser.add_argument("--output-dir", default="sample_output", help="样本输出目录")
    parser.add_argument("--sequence-name", default="demo_sequence_v1")
    parser.add_argument("--sequence-version", default="v1")
    parser.add_argument(
        "--scene",
        choices=("borehole", "heatexchanger"),
        default="borehole",
        help="演示场景：井下井筒或换热流程",
    )
    parser.add_argument("--frame-count", type=int, default=96)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument(
        "--noise-amplitude",
        type=int,
        default=2,
        help="轻噪声幅度（整数，叠加 ±amplitude 的均匀噪声）",
    )
    parser.add_argument("--diff-threshold", type=int, default=100)
    parser.add_argument(
        "--freeze",
        action="append",
        default=[],
        metavar="锚帧:长度[:link|gap_link]",
        help="注入链路冻结区间，可重复传入；例如 24:2 或 36:9:gap_link",
    )
    parser.add_argument(
        "--static",
        action="append",
        default=[],
        metavar="起始帧:长度",
        help="注入真实静止镜头段，可重复传入；例如 50:8",
    )
    return parser.parse_args()


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except (ValueError, argparse.ArgumentTypeError) as exc:
        print(f"参数或配置错误: {exc}", file=sys.stderr)
        raise SystemExit(2)
