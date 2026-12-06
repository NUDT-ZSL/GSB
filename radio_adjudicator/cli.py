"""命令行入口：generate / analyze / scan / confirm / acceptance / all / env-check。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .acceptance import run_acceptance
from .catalog import catalog_dir_for, confirm_segment
from .paths import REPO_ROOT
from .pipeline import run_and_persist
from .scan import run_scan
from .synthesize import generate_all

DEFAULT_GEN_CONFIG = str(REPO_ROOT / "config" / "generate_config.json")
DEFAULT_ANA_CONFIG = str(REPO_ROOT / "config" / "analysis_config.json")
DEFAULT_SCAN_GRID = str(REPO_ROOT / "config" / "scan_grid.json")
DEFAULT_REFS = str(REPO_ROOT / "references" / "morphology_refs.json")
DEFAULT_BATCH1 = str(REPO_ROOT / "data" / "batches" / "batch_night_001")
DEFAULT_BATCH2 = str(REPO_ROOT / "data" / "batches" / "batch_night_002")
DEFAULT_CATALOG = str(REPO_ROOT / "output" / "segment_catalog")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="radio_adjudicator",
        description="射电频谱候选信号离线裁定流水线（NumPy 本地实现，无外部数据/网络依赖）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("env-check", help="检查 Python 与 NumPy 运行环境")

    p_gen = sub.add_parser("generate", help="按固定种子配置生成合成批次与真值")
    p_gen.add_argument("--config", default=DEFAULT_GEN_CONFIG, help="生成配置 JSON 路径")
    p_gen.add_argument("--out", default=None, help="样本输出根目录（默认取配置 output_root）")

    p_ana = sub.add_parser("analyze", help="对单个批次运行基线/切分/特征/判定并写出产物")
    p_ana.add_argument("--batch", default=DEFAULT_BATCH1, help="批次目录（含 spectrum.npz/truth.json）")
    p_ana.add_argument("--config", default=DEFAULT_ANA_CONFIG, help="分析配置 JSON")
    p_ana.add_argument("--refs", default=DEFAULT_REFS, help="参考形态库 JSON")
    p_ana.add_argument("--out-root", default=None, help="产物根目录（默认 output/）")
    p_ana.add_argument("--catalog", default=DEFAULT_CATALOG, help="片段目录路径")
    p_ana.add_argument("--no-catalog", action="store_true", help="不读写片段目录/历史确认")

    p_scan = sub.add_parser("scan", help="门限网格扫描：重跑切分与二分并对照真值")
    p_scan.add_argument("--batch", default=DEFAULT_BATCH1, help="批次目录")
    p_scan.add_argument("--grid", default=DEFAULT_SCAN_GRID, help="扫描网格配置")
    p_scan.add_argument("--config", default=DEFAULT_ANA_CONFIG, help="分析配置（分类规则等）")
    p_scan.add_argument("--refs", default=DEFAULT_REFS, help="参考形态库 JSON")

    p_conf = sub.add_parser("confirm", help="在片段目录中人工确认某片段判定，供后续批次沿用")
    p_conf.add_argument("--segment-id", required=True, help="片段标识，如 SEG-AB12CD34EF56")
    p_conf.add_argument("--label", required=True, choices=["astro", "rfi"], help="确认的二分标签")
    p_conf.add_argument("--note", default="", help="确认备注")
    p_conf.add_argument("--by", default="researcher", help="确认人")
    p_conf.add_argument("--catalog", default=DEFAULT_CATALOG, help="片段目录路径")

    p_acc = sub.add_parser("acceptance", help="运行真值核对验收并生成验收报告")
    p_acc.add_argument("--no-scan", action="store_true", help="跳过门限扫描")

    sub.add_parser("all", help="一键执行：生成->分析->确认演示->复跑->第二批->扫描->验收")
    return parser


def cmd_env_check(_args: argparse.Namespace) -> int:
    import numpy as np

    print(f"python: {sys.version.split()[0]} @ {sys.executable}")
    print(f"numpy: {np.__version__} @ {np.__file__}")
    print(f"repo_root: {REPO_ROOT}")
    return 0


def cmd_generate(args: argparse.Namespace) -> int:
    generate_all(args.config, args.out)
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    bundle = run_and_persist(
        args.batch,
        ana_config_path=args.config,
        refs_path=args.refs,
        output_root=args.out_root,
        catalog_dir=None if args.no_catalog else args.catalog,
        use_catalog=not args.no_catalog,
        write=True,
    )
    print(f"[analyze] 复核清单（按可信度降序）:")
    for row in bundle["review_rows"]:
        flag = " ⚠矛盾" if row["has_contradiction"] else ""
        hist = " [历史确认]" if row["from_history"] else ""
        print(f"  #{row['rank']:02d} {row['segment_id']} {row['label_zh']} "
              f"conf={row['confidence']:.3f} {row['center_freq_mhz']:.1f}MHz "
              f"{row['duration_s']:.0f}s{flag}{hist}")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    run_scan(args.batch, grid_config_path=args.grid, ana_config_path=args.config, refs_path=args.refs)
    return 0


def cmd_confirm(args: argparse.Namespace) -> int:
    catalog = catalog_dir_for(REPO_ROOT, args.catalog)
    record = confirm_segment(catalog, args.segment_id, args.label, note=args.note, by=args.by)
    print(f"[confirm] {args.segment_id} 已确认标签={args.label}；片段目录={catalog}")
    print(f"[confirm] 后续同标识/同复现键片段重跑时将沿用该结论，并在复核清单标注历史确认。")
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    result = run_acceptance(REPO_ROOT, run_scan=not args.no_scan)
    return 0 if result["accepted"] else 1


def cmd_all(_args: argparse.Namespace) -> int:
    print("=== 1/7 生成固定种子样本批次 ===")
    generate_all(DEFAULT_GEN_CONFIG)

    print("=== 2/7 分析 batch_night_001（规则引擎首次裁定） ===")
    bundle1 = run_and_persist(DEFAULT_BATCH1, DEFAULT_ANA_CONFIG, DEFAULT_REFS)

    print("=== 3/7 研究员确认弱相邻强干扰对中的强 CW 干扰片段 ===")
    cw_seg = min(
        bundle1["segments"],
        key=lambda s: abs(s["features"]["values"]["center_freq_mhz"] - 1286.0),
    )
    print(f"[all] 选中确认片段: {cw_seg['segment_id']} "
          f"({cw_seg['features']['values']['center_freq_mhz']:.1f} MHz, "
          f"engine label={cw_seg['classification']['label']}, "
          f"conf={cw_seg['classification']['confidence']:.3f})")
    catalog = catalog_dir_for(REPO_ROOT, DEFAULT_CATALOG)
    confirm_segment(
        catalog,
        cw_seg["segment_id"],
        "rfi",
        note="全流程演示：确认与弱天体紧邻的强CW设备干扰",
        by="researcher",
    )

    print("=== 4/7 重跑 batch_night_001（按 segment_id 沿用已确认判定） ===")
    run_and_persist(DEFAULT_BATCH1, DEFAULT_ANA_CONFIG, DEFAULT_REFS)

    print("=== 5/7 分析 batch_night_002（复现干扰经 recurrence_key 继承确认） ===")
    run_and_persist(DEFAULT_BATCH2, DEFAULT_ANA_CONFIG, DEFAULT_REFS)

    print("=== 6/7 门限网格扫描评估 ===")
    run_scan(DEFAULT_BATCH1, DEFAULT_SCAN_GRID, DEFAULT_ANA_CONFIG, DEFAULT_REFS)

    print("=== 7/7 端到端验收 ===")
    result = run_acceptance(REPO_ROOT, run_scan=False)
    if not result["accepted"]:
        print("[all] 验收存在未通过项，见 output/acceptance/acceptance_report.md", file=sys.stderr)
        return 1
    print("[all] 全部流程完成。复核清单: output/batch_night_001/review_list.md")
    print("[all] 验收报告: output/acceptance/acceptance_report.md")
    print("[all] 扫描报告: output/scan/scan_report.md")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "env-check": cmd_env_check,
        "generate": cmd_generate,
        "analyze": cmd_analyze,
        "scan": cmd_scan,
        "confirm": cmd_confirm,
        "acceptance": cmd_acceptance,
        "all": cmd_all,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
