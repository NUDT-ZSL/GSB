#!/usr/bin/env python3
"""战斗音乐多轨循环重映射 —— 本机可反复运行的程序入口。

用法（在仓库根目录）::

    python main.py generate              # 用固定种子生成整数 PCM 样本与注入标记
    python main.py run                   # 全流程处理（复用内容缓存，写处理记录轮次）
    python main.py run --full            # 忽略缓存全部重算
    python main.py verify                # 运行全部验收检查（含局部/全量逐采样对照）
    python main.py compare DIR_A DIR_B   # 对比两个输出目录的循环采样
    python main.py all                   # 生成样本 + 处理 + 验收（默认动作）

也可使用 WSL 虚拟环境：``bash setup_env.sh && .venv/bin/python main.py all``。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from loopkit.config_util import load_config, repo_root
from loopkit.generate import generate_samples
from loopkit.pipeline import run_pipeline
from loopkit.verify import compare_output_dirs, run_acceptance


def _print_run_summary(result: dict) -> None:
    snap = result["snapshot"]
    print("=" * 72)
    print("处理完成")
    print("=" * 72)
    print(f"循环长度: {snap['loop_length_samples']} 采样 = {snap['loop_length_seconds']:.3f} s；"
          f"混合峰值 {snap['loop_mix_peak']:.4f}；总线安全增益 {snap['master_safety_gain']:.5f}")
    print("\n逐段拍长 / 伸缩 / 增益:")
    for sec in snap["sections"]:
        print(
            f"  {sec['id']} ({sec['label']}): 估计拍长 {sec['estimated_beat_seconds']:.6f}s "
            f"[注入 {sec['injected_beat_seconds']:.6f}, 误差 {sec['beat_error_rel']:.2e}] "
            f"α={sec['stretch_alpha']:.6f} 长度 {sec['remapped_length_samples']} "
            f"增益 {sec['gain']:.5f} 限幅窗 {sec['limiter_activation_count']}"
        )
    sine = snap["sine_check"]
    print(
        f"\n正弦校验: f0 真值 {sine['frequency_hz']:.2f} Hz -> 伸缩后实测 {sine['f0_output_hz']:.4f} Hz，"
        f"相对偏差 {sine['f0_deviation_rel']:.3e}（{'PASS' if sine['within_tolerance'] else 'FAIL'}）"
    )
    print("\n接合相位 / 淡化:")
    for joint in snap["joints"]:
        ph = joint["phase"]
        print(
            f"  {joint['id']} {joint['from_section']}->{joint['to_section']} @ {joint['fade_start_sample']}: "
            f"Δφ={ph['phase_diff_samples']:+.2f} 采样 (真值期望 {ph.get('groundtruth_scaled_diff_samples')}) "
            f"公共偏移 {ph['common_fragment_offset_samples']:+d} / 贝斯偏移 {ph['applied_bass_offset_samples']:+d} "
            f"修正后残差 {ph['post_correction_residual_samples']:.2f} "
            f"淡化 F={joint['fade_length_samples']} 权重和误差 {joint['weight_sum_max_error']:.2e}"
        )
    residuals = snap["residuals"]
    print(f"\n残差清单: {len(residuals)} 条")
    for item in residuals:
        print(f"  - {item['joint_id']} 位置 {item['seam_sample']} 片段 {item['segment_ids']} -> {item['cause_label']}")
    stats = snap["cache_stats"]
    print(f"\n缓存: 命中 {stats['hits']}，重算 {stats['misses']}；重算单元: {', '.join(stats['recomputed_units']) or '无'}")
    print(f"产物目录: {snap['outputs']['output_dir']}")
    record = Path(snap["config_path"]).resolve().parent / "records" / "processing_record.json"
    if record.exists():
        print(f"处理记录: {record}（可读版 {record.with_suffix('.md')}）")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="战斗音乐多轨循环重映射处理程序")
    parser.add_argument("--root", default=None, help="仓库根目录（默认脚本所在目录）")
    sub = parser.add_subparsers(dest="cmd")

    p_generate = sub.add_parser("generate", help="生成固定种子 PCM 样本")
    p_generate.add_argument("--config", default="config.json")

    p_run = sub.add_parser("run", help="运行处理管线并写入一轮记录")
    p_run.add_argument("--config", default="config.json")
    p_run.add_argument("--note", default="", help="本轮备注（写入处理记录）")
    p_run.add_argument("--full", action="store_true", help="忽略缓存，全部单元重算")
    p_run.add_argument("--output-dir", default=None)
    p_run.add_argument("--cache-dir", default=None)

    p_verify = sub.add_parser("verify", help="运行验收检查（含增量逐采样对照）")
    p_verify.add_argument("--config", default="config.json")

    p_compare = sub.add_parser("compare", help="对比两个输出目录的循环采样")
    p_compare.add_argument("dir_a")
    p_compare.add_argument("dir_b")

    p_all = sub.add_parser("all", help="生成样本 + 处理 + 验收")
    p_all.add_argument("--config", default="config.json")

    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else repo_root()
    cmd = args.cmd or "all"

    if cmd == "generate":
        cfg = load_config(root, args.config)
        markers = generate_samples(root, cfg)
        print(f"[generate] 完成：{len(markers['sections'])} 段落，样本与标记位于 {root / 'samples'}")
        return 0

    if cmd == "run":
        cfg = load_config(root, args.config)
        result = run_pipeline(
            cfg,
            output_dir=args.output_dir,
            cache_dir=args.cache_dir,
            use_cache=True,
            force_recompute=bool(args.full),
            write_record=True,
            record_note=args.note,
        )
        _print_run_summary(result)
        return 0

    if cmd == "verify":
        report = run_acceptance(root, args.config)
        return 0 if report["passed"] else 1

    if cmd == "compare":
        result = compare_output_dirs(args.dir_a, args.dir_b)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["equal"] else 1

    if cmd == "all":
        config_path = getattr(args, "config", "config.json")
        cfg = load_config(root, config_path)
        print("[all] 1/3 生成固定种子样本 ...")
        generate_samples(root, cfg)
        print("[all] 2/3 运行处理管线 ...")
        result = run_pipeline(cfg, use_cache=True, write_record=True, record_note="main.py all 一键运行")
        _print_run_summary(result)
        print("[all] 3/3 运行验收检查 ...")
        report = run_acceptance(root, config_path)
        return 0 if report["passed"] else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
