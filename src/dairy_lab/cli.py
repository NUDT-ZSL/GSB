"""dairy-lab 命令行：生成样本 / 运行批次 / 重建报告 / SQLite 回看 / 验收自检。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .errors import DairyLabError
from .synthetic import generate_batch
from .storage import list_batches, query_batch

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = REPO_ROOT / "configs" / "samples"
DEFAULT_DATA_ROOT = REPO_ROOT / "data" / "batches"
DEFAULT_PIPELINE_CONFIG = REPO_ROOT / "configs" / "pipeline.json"
DEFAULT_OUTPUT_ROOT = REPO_ROOT / "output"
DEFAULT_DB = DEFAULT_OUTPUT_ROOT / "lab_analysis.db"


def _add_common_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config", default=str(DEFAULT_PIPELINE_CONFIG),
                        help="流水线判定参数配置（默认 configs/pipeline.json）")
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT),
                        help="结果输出根目录（默认 output/）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 数据库路径")
    parser.add_argument("--no-db", action="store_true", help="不写入 SQLite")
    parser.add_argument("--no-report", action="store_true", help="不生成诊断 HTML")
    parser.add_argument("-v", "--verbose", action="store_true", help="打印进度")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dairy-lab",
        description="乳品液相检测曲线离线分离、谱峰读数与重测判定工具",
    )
    parser.add_argument("--version", action="version", version=f"dairy-lab {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按批次配置生成合成样本")
    p_gen.add_argument("-c", "--config", required=True, help="批次配置 JSON 路径")
    p_gen.add_argument("--data-root", default=str(DEFAULT_DATA_ROOT),
                       help="批次数据根目录（生成 <data-root>/<batch_id>）")

    p_gen_all = sub.add_parser("generate-all", help="生成配置目录下全部样本批次")
    p_gen_all.add_argument("--configs-dir", default=str(DEFAULT_CONFIG_DIR))
    p_gen_all.add_argument("--data-root", default=str(DEFAULT_DATA_ROOT))

    p_run = sub.add_parser("run", help="运行单个批次（按批次号或目录）")
    target = p_run.add_mutually_exclusive_group(required=True)
    target.add_argument("-b", "--batch", help="批次号（配合 --data-root 定位）")
    target.add_argument("-d", "--batch-dir", help="批次目录路径")
    p_run.add_argument("--data-root", default=str(DEFAULT_DATA_ROOT),
                       help="按批次号查找时的数据根目录")
    _add_common_run_args(p_run)

    p_run_all = sub.add_parser("run-all", help="运行数据根目录下全部含 batch.json 的批次")
    p_run_all.add_argument("--data-root", default=str(DEFAULT_DATA_ROOT))
    _add_common_run_args(p_run_all)

    p_report = sub.add_parser("report", help="从 results.json 重建诊断 HTML")
    p_report.add_argument("-b", "--batch", required=True)
    p_report.add_argument("--results", default=None, help="results.json 路径（默认 output/batches/<b>/results.json）")

    p_query = sub.add_parser("query", help="按批次号回看 SQLite 中的读数与重测理由")
    p_query.add_argument("-b", "--batch", required=True)
    p_query.add_argument("--db", default=str(DEFAULT_DB))
    p_query.add_argument("--all-runs", action="store_true", help="显示全部历史运行")
    p_query.add_argument("--json", action="store_true", help="以 JSON 输出")

    p_list = sub.add_parser("list", help="列出数据库中的批次")
    p_list.add_argument("--db", default=str(DEFAULT_DB))

    p_verify = sub.add_parser("verify", help="运行验收自检（真值核对/错误码/字节一致性）")
    p_verify.add_argument("--workdir", default=str(REPO_ROOT / "verify_work"))
    p_verify.add_argument("--keep", action="store_true", help="保留工作目录（默认保留）")

    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    root = generate_batch(args.config, args.data_root)
    print(f"已生成批次目录: {root}")
    return 0


def _cmd_generate_all(args: argparse.Namespace) -> int:
    configs = sorted(Path(args.configs_dir).glob("*.json"))
    if not configs:
        raise DairyLabError(f"配置目录下没有 JSON 配置: {args.configs_dir}")
    for config_path in configs:
        root = generate_batch(config_path, args.data_root)
        print(f"已生成 {config_path.name} -> {root}")
    return 0


def _run_one(batch_dir: Path, args: argparse.Namespace) -> int:
    from .pipeline import run_batch

    result = run_batch(
        batch_dir,
        pipeline_config_path=args.config,
        output_root=args.output_root,
        db_path=args.db,
        persist_db=not args.no_db,
        render_report=not args.no_report,
        verbose=args.verbose,
        progress=print if args.verbose else None,
    )
    retest = [ch for ch, c in result["channels"].items() if c["quality"]["needs_retest"]]
    print(f"批次 {result['batch_id']} 完成: 通道 {len(result['channels'])} 个, "
          f"需重测 {len(retest)} 个 {retest}")
    print(f"诊断视图: {Path(result['artifact_paths']['diagnostic_html'])}")
    if result.get("run_id"):
        print(f"SQLite run_id: {result['run_id']}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    if args.batch_dir:
        batch_dir = Path(args.batch_dir)
    else:
        batch_dir = Path(args.data_root) / args.batch
    return _run_one(batch_dir, args)


def _cmd_run_all(args: argparse.Namespace) -> int:
    root = Path(args.data_root)
    batch_dirs = sorted(p.parent for p in root.rglob("batch.json"))
    if not batch_dirs:
        raise DairyLabError(f"数据根目录下未找到批次（batch.json）: {root}")
    failures = 0
    for batch_dir in batch_dirs:
        try:
            _run_one(batch_dir, args)
        except DairyLabError as exc:
            failures += 1
            print(f"[ERROR] {batch_dir}: {exc}", file=sys.stderr)
    if failures:
        print(f"{failures} 个批次运行失败", file=sys.stderr)
        return 2
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    from .report import render_html

    results_path = Path(args.results) if args.results else (
        DEFAULT_OUTPUT_ROOT / "batches" / args.batch / "results.json")
    with open(results_path, "r", encoding="utf-8") as handle:
        result = json.load(handle)
    html_path = results_path.parent / "diagnostic.html"
    html_path.write_text(render_html(result), encoding="utf-8")
    print(f"诊断视图已重建: {html_path}")
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    data = query_batch(args.db, args.batch, all_runs=args.all_runs)
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return 0
    if not data["runs"]:
        print(f"数据库 {args.db} 中没有批次 {args.batch} 的运行记录")
        return 0
    for run in data["runs"]:
        print("=" * 78)
        print(f"批次 {run['batch_id']}  run_id={run['run_id']}")
        print(f"时间(UTC) {run['run_timestamp_utc']}  配置版本 {run['config_version']}  "
              f"工具 {run['tool_version']}  状态 {run['status']}")
        print("-" * 78)
        print("掩码摘要:")
        for m in run["mask_summary"]:
            print(f"  {m['channel']}: 干扰能量占比 {m['interference_energy_ratio']:.3f} "
                  f"掩码均值 {m['mask_mean']:.3f} 谱基 {m['noise_rank']}+{m['signal_rank']} "
                  f"帧格 {m['n_frames']}x{m['n_freq_bins']} NMF迭代 {m['nmf_iterations']}")
        print("分离后逐峰参数:")
        for p in run["peaks_post"]:
            res = f"Rs={p['resolution_prev']:.3f}" if p["resolution_prev"] is not None else "Rs=—"
            print(f"  {p['channel']} #{p['peak_index']:>2} t={p['time_s']:7.3f}s "
                  f"h={p['height']:7.4f} 谷宽={p['width_valley_s']:6.3f}s "
                  f"FWHM={p['width_fwhm_s'] if p['width_fwhm_s'] is not None else '—'} "
                  f"{res} 置信={p['confidence']:.2f}")
        print("异常声事件:")
        if not run["events"]:
            print("  （无）")
        for e in run["events"]:
            print(f"  {e['channel']} #{e['event_index']} {e['start_s']:7.3f}-{e['end_s']:7.3f}s "
                  f"帧 {e['start_frame']}-{e['end_frame']} 时长 {e['duration_s']:.2f}s "
                  f"触发类型={e['trigger_type']}")
        print("重测建议:")
        for r in run["retest"]:
            verdict = "需重测" if r["needs_retest"] else "通过"
            print(f"  {r['channel']}: {verdict} | SNR {r['snr_pre_db']:.1f}→"
                  f"{r['snr_post_db']:.1f} dB (Δ{r['snr_gain_db']:+.1f})")
            if r["reason_details"]:
                for reason in r["reason_details"].split(" | "):
                    print(f"      - {reason}")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    batches = list_batches(args.db)
    if not batches:
        print(f"数据库 {args.db} 中暂无批次记录")
        return 0
    for row in batches:
        print(f"{row['batch_id']:<18} 运行 {row['run_count']} 次  最近 {row['last_run']}  "
              f"需重测通道累计 {row['retest_channels']}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .verify import run_acceptance

    return run_acceptance(workdir=Path(args.workdir))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": _cmd_generate,
        "generate-all": _cmd_generate_all,
        "run": _cmd_run,
        "run-all": _cmd_run_all,
        "report": _cmd_report,
        "query": _cmd_query,
        "list": _cmd_list,
        "verify": _cmd_verify,
    }
    try:
        return handlers[args.command](args)
    except DairyLabError as exc:
        print(str(exc), file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
