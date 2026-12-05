"""端到端流水线：生成 -> 确定性校验 -> 提取/声源 -> 空间增益/PCM ->
分析/遮挡 -> 局部重算 -> 解析核对 -> 诊断 -> 验收与报告。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .acceptance import run_acceptance
from .analysis import (
    active_source_rows,
    azimuth_bin_distribution,
    detect_focus_jumps,
    pan_summary_rows,
    write_csv,
    write_json,
)
from .audio import read_wav_info, render_quad_pcm
from .config import DEFAULT_OUTPUT_ROOT, DEFAULT_SEED, Config
from .diagnostics import write_diagnostics
from .extraction import build_source_objects, extract_gesture_boxes
from .occlusion import compute_occlusion
from .recompute import run_recompute_checks
from .report import build_report, render_markdown, write_reports
from .samples import SampleBundle, generate_sample, load_sample, sha256_file, truth_dict, write_sample
from .spatial import compute_spatial
from .verify import check_azimuth_consistency, check_energy_conservation


@dataclass
class PipelineContext:
    out_root: Path
    cfg: Config
    sample: SampleBundle
    boxes: np.ndarray | None = None
    background: np.ndarray | None = None
    objects: list[dict[str, Any]] = field(default_factory=list)
    spatial: dict[str, Any] | None = None
    audio_info: dict[str, Any] | None = None
    wav_info: dict[str, Any] | None = None
    bins: dict[str, Any] | None = None
    jumps: list[dict[str, Any]] = field(default_factory=list)
    pan_rows: list[dict[str, Any]] = field(default_factory=list)
    active_rows: list[dict[str, Any]] = field(default_factory=list)
    occlusion: dict[str, Any] = field(default_factory=dict)
    recompute: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None
    determinism: dict[str, Any] | None = None
    acceptance: dict[str, Any] | None = None
    diagnostics: dict[str, Any] | None = None
    report: dict[str, Any] | None = None


def run_determinism_check(cfg: Config, sample_dir: Path, out_root: Path) -> dict[str, Any]:
    """用同一种子再生成一次，比较内存字节与落盘文件哈希。"""
    rerun = generate_sample(cfg, seed=cfg.seed)
    original = load_sample(sample_dir)

    in_memory_equal = (
        original.frames.tobytes() == rerun.frames.tobytes()
        and original.head.tobytes() == rerun.head.tobytes()
        and original.subtitle.tobytes() == rerun.subtitle.tobytes()
        and json.dumps(truth_dict(original), sort_keys=True, ensure_ascii=False).encode("utf-8")
        == json.dumps(truth_dict(rerun), sort_keys=True, ensure_ascii=False).encode("utf-8")
    )

    rerun_dir = out_root / "checks" / "determinism" / "rerun_sample"
    rerun_hashes = write_sample(rerun, rerun_dir)
    with open(sample_dir / "manifest.json", "r", encoding="utf-8") as handle:
        original_manifest = json.load(handle)
    original_hashes = original_manifest["files"]
    compared_files = ["frames.npy", "head_trajectory.npy", "subtitle_rects.npy", "truth.json"]
    hash_matches = {name: bool(original_hashes[name] == rerun_hashes[name]) for name in compared_files}
    byte_identical = bool(in_memory_equal and all(hash_matches.values()))

    result = {
        "format": "signmath-determinism/v1",
        "seed": cfg.seed,
        "byte_identical": byte_identical,
        "in_memory_bytes_equal": in_memory_equal,
        "compared_files": compared_files,
        "hash_matches": hash_matches,
        "original_hashes": original_hashes,
        "rerun_hashes": rerun_hashes,
        "rerun_sample_dir": str(rerun_dir),
        "note": "同一固定种子两次独立生成的帧像素、真值框、词汇/事件与轨迹逐字节一致。",
    }
    write_json(out_root / "checks" / "determinism.json", result)
    return result


def _write_gain_csv(ctx: PipelineContext) -> None:
    path = ctx.out_root / "audio" / "gain_curve.csv"
    fieldnames = [
        "frame", "time_s", "head_yaw_deg", "head_pitch_deg",
        "focus_object_id", "focus_label", "main_azimuth_deg",
        "centroid_azimuth_deg", "main_energy_share",
        "gain_FL", "gain_FR", "gain_RL", "gain_RR",
    ]
    rows = [{name: row.get(name, "") for name in fieldnames} for row in ctx.pan_rows]
    write_csv(path, fieldnames, rows)


def process_sample(sample: SampleBundle, out_root: Path | str,
                   sample_dir: Path | str | None = None,
                   run_determinism: bool = True) -> PipelineContext:
    """对已生成样本执行业务步骤 2–8 并写出全部产物。"""
    out_root = Path(out_root)
    sample_dir = Path(sample_dir) if sample_dir is not None else out_root / "sample"
    for subdir in ("sample", "audio", "analysis", "occlusion", "checks",
                   "diagnostics", "report"):
        (out_root / subdir).mkdir(parents=True, exist_ok=True)
    cfg = sample.cfg
    ctx = PipelineContext(out_root=out_root, cfg=cfg, sample=sample)

    if run_determinism:
        if not (sample_dir / "truth.json").exists():
            write_sample(sample, sample_dir)
        ctx.determinism = run_determinism_check(cfg, sample_dir, out_root)

    # 步骤 2：提取动作区域 + 建立声源对象（GT 不参与）
    ctx.boxes, ctx.background = extract_gesture_boxes(sample, cfg)
    ctx.objects = build_source_objects(sample, ctx.boxes, cfg)
    np.save(out_root / "analysis" / "background_estimate.npy", ctx.background, allow_pickle=False)
    write_json(out_root / "analysis" / "source_objects.json",
                {"format": "signmath-source-objects/v1", "objects": ctx.objects})

    # 步骤 3：空间增益与四声道整数 PCM
    ctx.spatial = compute_spatial(sample, ctx.objects, ctx.boxes, cfg)
    np.save(out_root / "audio" / "gain_curve.npy", ctx.spatial["channel_curve"], allow_pickle=False)
    np.save(out_root / "audio" / "source_gains.npy", ctx.spatial["gains"], allow_pickle=False)
    np.save(out_root / "audio" / "pan_gains.npy", ctx.spatial["pan"], allow_pickle=False)
    focus_curve = np.zeros((cfg.n_frames, cfg.n_channels), dtype=np.float64)
    for frame_index, focus_id in enumerate(ctx.spatial["focus_index"]):
        if int(focus_id) >= 0:
            focus_curve[frame_index] = ctx.spatial["gains"][frame_index, int(focus_id)]
    np.save(out_root / "audio" / "focus_gain_curve.npy", focus_curve, allow_pickle=False)
    wav_path = out_root / "audio" / "quad_4ch_s16le_44100.wav"
    ctx.audio_info = render_quad_pcm(sample, ctx.objects, ctx.spatial, cfg, wav_path)
    ctx.wav_info = read_wav_info(wav_path)
    ctx.audio_info["sha256"] = sha256_file(wav_path)
    write_json(out_root / "audio" / "audio_render_info.json", ctx.audio_info)

    # 步骤 4：方位分箱、跳变、主声像摘要
    ctx.bins = azimuth_bin_distribution(ctx.spatial, cfg)
    write_json(out_root / "analysis" / "azimuth_bin_distribution.json", ctx.bins)
    write_csv(
        out_root / "analysis" / "azimuth_bins.csv",
        ["bin_index", "az_left_deg", "az_right_deg", "az_center_deg",
         "energy", "energy_share", "source_frame_hits"],
        ctx.bins["rows"],
    )
    ctx.jumps = detect_focus_jumps(sample, ctx.objects, ctx.spatial, cfg)
    write_json(out_root / "analysis" / "focus_jumps.json",
                {"format": "signmath-jumps/v1", "jumps": ctx.jumps})
    write_csv(
        out_root / "analysis" / "focus_jumps.csv",
        ["jump_index", "frame", "time_s", "from_object_id", "from_label",
         "to_object_id", "to_label", "az_from_deg", "az_to_deg",
         "azimuth_delta_deg", "is_pan_jump", "threshold_deg"],
        ctx.jumps,
    )
    ctx.pan_rows = pan_summary_rows(sample, ctx.objects, ctx.spatial)
    _write_gain_csv(ctx)
    pan_fields = list(ctx.pan_rows[0].keys()) if ctx.pan_rows else []
    write_csv(out_root / "analysis" / "pan_summary.csv", pan_fields, ctx.pan_rows)
    ctx.active_rows = active_source_rows(sample, ctx.objects, ctx.boxes, ctx.spatial)
    active_fields = list(ctx.active_rows[0].keys()) if ctx.active_rows else []
    write_csv(out_root / "analysis" / "active_sources.csv", active_fields, ctx.active_rows)

    # 步骤 5：遮挡检测与标记
    ctx.occlusion = compute_occlusion(sample, ctx.boxes, ctx.objects, cfg)
    occ_fields = list(ctx.occlusion["rows"][0].keys()) if ctx.occlusion["rows"] else []
    write_csv(out_root / "occlusion" / "occlusion_per_frame.csv", occ_fields,
              ctx.occlusion["rows"])
    write_json(out_root / "occlusion" / "occlusion_marks.json",
                {"format": "signmath-occlusion-marks/v1", "marks": ctx.occlusion["marks"]})

    # 步骤 6：局部重算对照
    ctx.recompute = run_recompute_checks(sample, ctx.boxes, ctx.objects, ctx.spatial, cfg)
    write_json(out_root / "checks" / "recompute_timing.json", ctx.recompute["timing_shift"])
    write_json(out_root / "checks" / "recompute_head.json", ctx.recompute["head_orientation"])
    write_json(out_root / "checks" / "recompute_summary.json", ctx.recompute)

    # 步骤 7：解析核对与守恒
    azimuth_check = check_azimuth_consistency(sample, ctx.boxes, ctx.spatial, cfg)
    energy_check = check_energy_conservation(ctx.spatial, cfg)
    ctx.verification = {"azimuth": azimuth_check, "energy": energy_check}
    write_json(out_root / "checks" / "verification.json", ctx.verification)

    # 步骤 8：诊断标注与可视化
    ctx.diagnostics = write_diagnostics(
        sample, ctx.boxes, ctx.objects, ctx.spatial, ctx.occlusion, cfg,
        out_root / "diagnostics",
    )
    write_json(out_root / "diagnostics" / "diagnostics_index.json", ctx.diagnostics)

    # 验收
    ctx.acceptance = run_acceptance(ctx)
    write_json(out_root / "checks" / "acceptance.json", ctx.acceptance)

    # 报告与文件清单
    ctx.report = build_report(ctx, file_manifest={})
    json_path, md_path = write_reports(ctx.report, out_root / "report")
    manifest = build_file_manifest(out_root)
    write_json(out_root / "manifest.json", manifest)
    ctx.report["artifacts"] = manifest["files"]
    write_json(json_path, ctx.report)
    md_path.write_text(render_markdown(ctx.report), encoding="utf-8")
    return ctx


def build_file_manifest(out_root: Path | str) -> dict[str, Any]:
    out_root = Path(out_root)
    files: dict[str, str] = {}
    for path in sorted(out_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(out_root).as_posix()
        if rel == "manifest.json":
            continue
        files[rel] = sha256_file(path)
    return {"format": "signmath-output-manifest/v1", "file_count": len(files), "files": files}


def run_all(out_root: Path | str = DEFAULT_OUTPUT_ROOT, seed: int = DEFAULT_SEED) -> PipelineContext:
    """主入口：生成固定种子样本到 ``outputs/sample``，然后跑完整流水线。"""
    out_root = Path(out_root)
    cfg = Config(seed=seed)
    sample_dir = out_root / "sample"
    sample = generate_sample(cfg, seed=seed)
    write_sample(sample, sample_dir)
    ctx = process_sample(sample, out_root, sample_dir=sample_dir, run_determinism=True)
    return ctx


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="手语数学课时空间声像与遮挡诊断流水线")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT_ROOT), help="输出根目录")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")
    args = parser.parse_args(argv)
    ctx = run_all(args.out, args.seed)
    acceptance = ctx.acceptance or {}
    print("=" * 72)
    print("手语数学样本流水线完成")
    print(f"  输出目录: {Path(args.out).resolve()}")
    print(f"  种子: {args.seed} | 帧: {ctx.cfg.n_frames} | 声源对象: {len(ctx.objects)}")
    print(f"  跳变时刻: {len(ctx.jumps)} | 遮挡标记: {len(ctx.occlusion['marks'])}")
    print(f"  确定性逐字节一致: {ctx.determinism['byte_identical'] if ctx.determinism else 'N/A'}")
    print(f"  局部重算一致: {ctx.recompute['all_consistent']}")
    print(f"  守恒越界项: {ctx.verification['energy']['violation_count']}")
    print(f"  验收: {'PASS' if acceptance.get('passed') else 'FAIL'} "
          f"({acceptance.get('passed_count')}/{acceptance.get('check_count')})")
    for check in acceptance.get("checks", []):
        print(f"    [{'PASS' if check['passed'] else 'FAIL'}] {check['id']}")
    print(f"  报告: {Path(args.out).resolve() / 'report' / 'consistency_report.md'}")
    print("=" * 72)
    return 0 if acceptance.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
