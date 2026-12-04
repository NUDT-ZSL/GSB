"""命令行入口：

    python -m orevision.cli generate [--config config/default.json]
    python -m orevision.cli batch    [--config ...] [--dataset sample|faulty|all]
    python -m orevision.cli event    [--config ...] [--event events/....json]
    python -m orevision.cli verify   [--config ...] [--no-event]
    python -m orevision.cli gui      [--config ...] [--smoke]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Config


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=None, help="配置 JSON 路径（默认 config/default.json）")


def cmd_generate(args: argparse.Namespace) -> int:
    from .synth import generate_all
    cfg = Config.load(args.config)
    paths = generate_all(cfg)
    print("[generate] 固定种子数据集已生成:")
    for name, path in paths.items():
        if name in ("sample_meta", "faulty_meta"):
            continue
        meta = paths.get(f"{name}_meta")
        n_frames = len(meta["frames"]) if meta else "?"
        print(f"  - {name}: {path}  ({n_frames} 个清单帧, seed={cfg.get('seed')})")
    return 0


def _run_batch_one(cfg: Config, dataset: str) -> int:
    from .pipeline import run_dataset
    if dataset == "sample":
        data_dir = cfg.resolve_path("sample_data")
        out_dir = cfg.resolve_path("sample_out")
    elif dataset == "faulty":
        data_dir = cfg.resolve_path("faulty_data")
        out_dir = cfg.resolve_path("faulty_out")
    else:
        raise ValueError(dataset)
    print(f"[batch] dataset={dataset} data={data_dir} out={out_dir}")
    result = run_dataset(data_dir, out_dir, cfg)
    s = result.summary
    print(f"[batch] 清单帧={s['frames_total_manifest']} 合法处理={s['frames_processed']} "
          f"输入错误={s['input_errors']} 不合格帧={s['failed_frames']} "
          f"(重拍 {s['reshoot_frames']} / 重标定 {s['recalibrate_frames']})")
    print(f"[batch] 报告目录: {out_dir / 'reports'}")
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    cfg = Config.load(args.config)
    datasets = ["sample", "faulty"] if args.dataset == "all" else [args.dataset]
    for dataset in datasets:
        _run_batch_one(cfg, dataset)
    return 0


def cmd_event(args: argparse.Namespace) -> int:
    from .events import run_event_recompute
    cfg = Config.load(args.config)
    event_path = Path(args.event) if args.event else cfg.resolve_path("event_file")
    report = run_event_recompute(cfg, event_path)
    print(f"[event] event={report['event_id']} camera={report['target_camera']}")
    print(f"[event] 局部重算帧={report['local_frames']} 全量帧={report['full_frames']} "
          f"比对帧={report['compared_frames']}")
    print(f"[event] 逐像素完全一致={report['all_local_full_pixel_identical']} "
          f"max_abs_diff={report['max_abs_diff_overall']:.3e} "
          f"diff_pixels={report['total_diff_pixels']}")
    print(f"[event] 差异清单: {cfg.resolve_path('event_out') / 'recompute_diff.json'}")
    return 0 if report["all_local_full_pixel_identical"] else 2


def cmd_verify(args: argparse.Namespace) -> int:
    from .acceptance import evaluate_acceptance
    cfg = Config.load(args.config)
    report = evaluate_acceptance(cfg, run_event=not args.no_event)
    print("\n===== 验收核对 =====")
    for check in report["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        print(f"[{mark}] {check['name']}")
        detail = check["detail"]
        for key, value in detail.items():
            if key in ("n_corner_frame_regions", "frames_compared", "dark_particles",
                       "center_particles", "compared_frames"):
                continue
            if isinstance(value, (dict, list)):
                continue
            print(f"        {key} = {value}")
    out_path = cfg.resolve_path("sample_out") / "reports" / "acceptance_report.json"
    print(f"\n验收报告: {out_path}")
    print(f"总体结论: {'ACCEPTED' if report['acceptance_passed'] else 'NOT_ACCEPTED'}")
    return 0 if report["acceptance_passed"] else 1


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import launch_gui
    cfg = Config.load(args.config)
    return launch_gui(cfg, smoke=args.smoke, dataset=args.dataset)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orevision",
        description="矿石分选灰度帧：暗角平场 + 照度多项式补偿 + 边缘残差量化 + 分区报告")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子样本数据集")
    _add_config_argument(p_gen)
    p_gen.set_defaults(func=cmd_generate)

    p_batch = sub.add_parser("batch", help="无界面批处理")
    _add_config_argument(p_batch)
    p_batch.add_argument("--dataset", choices=["sample", "faulty", "all"], default="sample")
    p_batch.set_defaults(func=cmd_batch)

    p_event = sub.add_parser("event", help="暗角参数变更：局部 vs 全量重算比对")
    _add_config_argument(p_event)
    p_event.add_argument("--event", default=None, help="事件 JSON 路径")
    p_event.set_defaults(func=cmd_event)

    p_verify = sub.add_parser("verify", help="运行验收指标核对")
    _add_config_argument(p_verify)
    p_verify.add_argument("--no-event", action="store_true", help="不触发事件重算（复用已有结果）")
    p_verify.set_defaults(func=cmd_verify)

    p_gui = sub.add_parser("gui", help="启动 Tkinter 交互界面")
    _add_config_argument(p_gui)
    p_gui.add_argument("--smoke", action="store_true", help="自检：构建界面后自动退出")
    p_gui.add_argument("--dataset", choices=["sample", "faulty"], default="sample")
    p_gui.set_defaults(func=cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"E_FATAL 文件不存在: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:  # noqa: BLE001 - 顶层 CLI 兜底
        print(f"E_FATAL {type(exc).__name__}: {exc}", file=sys.stderr)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
