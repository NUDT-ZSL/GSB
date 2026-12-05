from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config, data_dir_for, output_dir_for
from .determinism import run_determinism_check
from .ensure import ensure_dataset
from .generate import generate_dataset
from .incremental import run_revision_workflow
from .io_utils import write_json
from .pipeline import run_full_pipeline
from .verify import build_acceptance_report


def _load_cfg(args: argparse.Namespace):
    return load_config(args.config)


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    out = args.out or str(data_dir_for(cfg))
    manifest = generate_dataset(args.config, out, args.seed)
    print(f"[generate] 种子={manifest['seed']} 机位={len(manifest['cameras'])} 文件={len(manifest['files'])} -> {out}")
    for cam in manifest["cameras"]:
        print(
            f"  - {cam['camera_id']} {cam['name']}: 起录真值 {cam['start_offset_ms_truth']}ms "
            f"帧={cam['frame_count']} 节拍={cam['beat_count']} 音频样本={cam['audio_samples']}"
        )
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    data_dir = data_dir_for(cfg, args.data)
    out_dir = output_dir_for(cfg, args.out)
    ensure_dataset(data_dir, args.config)
    bundle = run_full_pipeline(data_dir, out_dir)
    analysis = bundle["analysis"]
    print(f"[run] 素材目录 {data_dir} -> 报告目录 {out_dir}")
    print(f"[run] 偏移: " + ", ".join(
        f"{r['camera_id']}={r['estimated_offset_ms']}ms({r['direction']})"
        for r in analysis["offset_table"]["cameras"]
    ))
    print(f"[run] 切换清单 {len(analysis['switch_plan']['switch_list'])} 条; "
          f"贪心核对={analysis['switch_plan']['independent_greedy']['comparison']['verdict']}; "
          f"遮挡冲突 {analysis['conflict_list']['conflict_count']} 条; "
          f"动作映射最大跨机位差 {analysis['action_alignment']['max_cross_camera_spread_ms']}ms")
    for path in bundle["paths"].values():
        print(f"  wrote {path}")
    return 0


def cmd_revise(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    data_dir = data_dir_for(cfg, args.data)
    out_dir = output_dir_for(cfg, args.out)
    ensure_dataset(data_dir, args.config)
    from .dataset import load_dataset
    from .pipeline import analyze_dataset

    dataset = load_dataset(data_dir)
    base = analyze_dataset(dataset)
    demo = cfg.get("revision_demo", {})
    camera_id = args.camera or demo.get("camera_id", "cam_C")
    revised = args.offset if args.offset is not None else int(demo["revised_start_offset_ms"])
    report = run_revision_workflow(
        dataset, base, camera_id, int(revised), reason=args.reason or demo.get("reason"),
        out_path=out_dir / "incremental_report.json",
    )
    print(f"[revise] {camera_id} 起录修订为 {revised}ms (delta={report['revision']['delta_ms']})")
    print(f"[revise] 闭包片段: segments={report['closure']['segment_ids']} "
          f"switches={report['closure']['switch_ids']} conflicts={report['closure']['conflict_ids']}")
    print(f"[revise] {report['consistency_conclusion']}")
    print(f"[revise] 局部重算单元 {report['recompute_execution']['local_recomputed_units_count']} / "
          f"总单元 {report['recompute_execution']['total_unit_count']}")
    return 0 if report["local_vs_full_comparison"]["all_fragments_match"] else 2


def cmd_verify(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    data_dir = data_dir_for(cfg, args.data)
    out_dir = output_dir_for(cfg, args.out)
    ensure_dataset(data_dir, args.config)
    from .verify import run_acceptance_pipeline

    report = run_acceptance_pipeline(str(data_dir), str(out_dir))
    print(f"[verify] 验收检查 {report['passed_count']}/{report['check_count']} 通过")
    for check in report["checks"]:
        flag = "PASS" if check["passed"] else "FAIL"
        print(f"  [{flag}] {check['check_id']} :: {check['name']}")
    if not report["all_passed"]:
        print(f"[verify] 失败项: {report['failed_check_ids']}")
        return 1
    print("[verify] 全部验收项通过 ✓")
    return 0


def cmd_determinism(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    out_dir = output_dir_for(cfg, args.out)
    report = run_determinism_check(args.config, out_dir)
    print(f"[determinism] 生成可重复={report['generation_reproducibility']['all_files_byte_identical']} "
          f"({report['generation_reproducibility']['file_count_a']} 文件字节一致)")
    print(f"[determinism] 分析双跑逐项相同={report['pipeline_reproducibility']['all_reports_item_identical']}")
    print(f"[determinism] 总体稳定={report['overall_stable']} -> {out_dir / 'determinism_report.json'}")
    return 0 if report["overall_stable"] else 1


def cmd_serve(args: argparse.Namespace) -> int:
    from .api import create_app

    cfg = _load_cfg(args)
    data_dir = data_dir_for(cfg, args.data)
    ensure_dataset(data_dir, args.config)
    app = create_app(data_dir)
    print(f"[serve] Flask 诊断服务启动: http://{args.host}:{args.port}  (素材目录 {data_dir})")
    print("[serve] 健康检查: curl http://127.0.0.1:%d/api/health" % args.port)
    app.run(host=args.host, port=args.port, threaded=True, debug=False)
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    data_dir = data_dir_for(cfg)
    out_dir = output_dir_for(cfg)
    print("== 1/5 生成固定种子素材 ==")
    generate_dataset(args.config, data_dir)
    print("== 2/5 全量分析并写报告 ==")
    bundle = run_full_pipeline(data_dir, out_dir)
    analysis = bundle["analysis"]
    print(f"偏移: " + ", ".join(
        f"{r['camera_id']}={r['estimated_offset_ms']}ms" for r in analysis["offset_table"]["cameras"]
    ))
    print(f"切换 {len(analysis['switch_plan']['switch_list'])} 条; 冲突 {analysis['conflict_list']['conflict_count']} 条")
    print("== 3/5 起录修订与增量闭包重算 ==")
    demo = cfg.get("revision_demo", {})
    incremental = run_revision_workflow(
        bundle["dataset"],
        analysis,
        demo["camera_id"],
        int(demo["revised_start_offset_ms"]),
        reason=demo.get("reason"),
        out_path=out_dir / "incremental_report.json",
    )
    print(incremental["consistency_conclusion"])
    print("== 4/5 真值验收 ==")
    acceptance = build_acceptance_report(bundle["dataset"], analysis, incremental)
    write_json(out_dir / "acceptance_report.json", acceptance)
    print(f"验收 {acceptance['passed_count']}/{acceptance['check_count']} 通过; all_passed={acceptance['all_passed']}")
    print("== 5/5 双跑确定性核对 ==")
    determinism = run_determinism_check(args.config, out_dir)
    print(f"确定性 overall_stable={determinism['overall_stable']}")
    if not acceptance["all_passed"] or not determinism["overall_stable"]:
        print("存在未通过项，请查看 output/ 下报告")
        return 1
    print("全部流程完成且通过。启动服务: python -m dance_workbench.cli serve")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dance_workbench", description="群舞多机位排练复盘工作台")
    parser.add_argument("--config", default=None, help="配置 JSON 路径（默认 configs/rehearsal.json）")
    parser.add_argument("--data", default=None, help="素材目录覆盖")
    parser.add_argument("--out", default=None, help="报告输出目录覆盖")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成素材")
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.set_defaults(func=cmd_generate)

    p_run = sub.add_parser("run", help="运行全量分析并写 JSON 报告")
    p_run.set_defaults(func=cmd_run)

    p_rev = sub.add_parser("revise", help="修订某机位起录时刻并做闭包局部重算")
    p_rev.add_argument("--camera", default=None)
    p_rev.add_argument("--offset", type=int, default=None, help="修订后的相对参考机位偏移(ms)")
    p_rev.add_argument("--reason", default=None)
    p_rev.set_defaults(func=cmd_revise)

    p_ver = sub.add_parser("verify", help="对照内嵌真值运行验收")
    p_ver.set_defaults(func=cmd_verify)

    p_det = sub.add_parser("determinism", help="同配置双跑稳定性核对")
    p_det.set_defaults(func=cmd_determinism)

    p_serve = sub.add_parser("serve", help="启动 Flask 诊断服务")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.set_defaults(func=cmd_serve)

    p_all = sub.add_parser("all", help="生成+分析+修订+验收+确定性 一键流水线")
    p_all.set_defaults(func=cmd_all)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
