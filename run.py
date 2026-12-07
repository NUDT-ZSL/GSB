#!/usr/bin/env python3
"""cavlab 本地命令行入口。

用法：
    python run.py generate   # 生成固定种子的波形/模板/验收样本
    python run.py analyze    # 装载校验 + 频谱/频带/细化/匹配 + 持久化与版本发布
    python run.py view       # 查看逐测点频带能量与形态匹配输出
    python run.py history    # 查看同一测点工况的历史版本
    python run.py readback   # 回读结果文件并重算频带序列做一致性核对
    python run.py verify     # 运行验收账目（解析DFT/容差/退化分支/回读）
    python run.py all        # 依次执行 generate -> analyze -> readback -> verify
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cavlab.config import load_config, resolve_path
from cavlab.generate import generate_all
from cavlab.match import load_templates
from cavlab.pipeline import (
    analyze_waveforms,
    find_run_dir,
    load_latest_field_result,
    persist_run,
    publish_key_versions,
    readback_run,
)
from cavlab.render import (
    anomaly_rows,
    format_table,
    loading_rows,
    match_rows,
    ratio_matrix_rows,
    refine_rows,
    sequence_rows,
)
from cavlab.verify import print_acceptance_report, run_acceptance


def cmd_generate(cfg: dict, args: argparse.Namespace) -> int:
    bundle = generate_all(cfg)
    field = bundle["field_manifest"]
    verify = bundle["verify_manifest"]
    print("生成完成（固定种子 {}）：".format(cfg["seed"]))
    print(f"  模板文件   : {resolve_path(cfg, 'templates')}")
    print(f"  工况标签   : {resolve_path(cfg, 'labels')}")
    print(f"  字段波形   : {resolve_path(cfg, 'waveforms')}  共 {field['record_count']} 个 NPZ")
    anomaly_count = sum(1 for record in field["records"] if str(record.get("kind", "")).startswith("anomaly:"))
    print(f"  其中异常样本: {anomaly_count} 个文件（含 5 类校验故障）")
    print(f"  验收样本   : {resolve_path(cfg, 'verify_waveforms')}  {len(verify['cases'])} 个案例 + DFT 探针")
    print(f"  清单真值   : {resolve_path(cfg, 'manifest')}")
    print(f"  验收清单   : {resolve_path(cfg, 'verify_manifest')}")
    return 0


def cmd_analyze(cfg: dict, args: argparse.Namespace) -> int:
    templates = load_templates(resolve_path(cfg, "templates"))
    wave_dir = resolve_path(cfg, "waveforms")
    print(f"[1/3] 装载与校验波形目录: {wave_dir}")
    analysis = analyze_waveforms(wave_dir, cfg, templates)
    loading = analysis["loading"]
    print(f"      文件 {loading['total_files']}：通过 {loading['ok_files']}，异常 {loading['rejected_files']}")
    for anomaly in loading["anomalies"]:
        print(f"      - 异常 {anomaly['point_id']} / {anomaly['condition_name']} / "
              f"ch{anomaly['channel_id']} {Path(anomaly['file']).name} "
              f"原因码 {','.join(anomaly['reason_codes'])}")

    results_root = resolve_path(cfg, "results")
    print("[2/3] 频谱/频带能量/主频细化/形态匹配计算完成，写入运行目录 …")
    run_id, run_dir = persist_run(
        analysis, cfg,
        runs_dir=results_root / "runs",
        registry_path=results_root / "registry.json",
        pointer_path=results_root / "latest_run.json",
        kind="field",
    )
    print(f"      run_id = {run_id}")
    print(f"      结果目录: {run_dir}")
    print(f"      报表    : {run_dir / 'report.txt'}")
    print(f"      CSV 表  : loading_table.csv / anomalies.csv / band_energy_sequence.csv / "
          f"band_ratio_matrix.csv / refine_table.csv / match_ranking.csv")

    print("[3/3] 发布测点-工况版本（不覆盖历史）…")
    index = publish_key_versions(analysis, cfg, run_id, run_dir)
    key_count = len(analysis["keys"])
    print(f"      key_index: {results_root / 'key_index.json'}（共 {len(index['keys'])} 个测点-工况键，本次 {key_count} 个）")

    undetermined = [key for key in analysis["keys"] if key["match"]["decision"] == cfg["match"]["undetermined_label"]]
    matched = [key for key in analysis["keys"] if key["match"]["status"] == "MATCHED"]
    print(f"\n匹配汇总：已判定形态 {len(matched)} 个键，无法判定 {len(undetermined)} 个键")
    for key in analysis["keys"]:
        match = key["match"]
        score = match.get("best_score")
        print(f"  {key['key_id']:<28} 细化主频 {key['main_freq_refined_hz']:9.3f} Hz  "
              f"判定 {match['decision']:<16} 最高分 {'-' if score is None else f'{score:.4f}'}")
    print("\n下一步：python run.py view 查看明细；python run.py readback 核对回读一致性；python run.py verify 运行验收。")
    return 0


def _filter_keys(keys: list[dict], point: str | None, condition: str | None) -> list[dict]:
    result = keys
    if point:
        result = [key for key in result if key["point_id"] == point]
    if condition:
        result = [key for key in result if key["condition_code"] == condition or key["condition_name"] == condition]
    return result


def cmd_view(cfg: dict, args: argparse.Namespace) -> int:
    if args.section == "all" and not args.run and not args.point and not args.condition:
        data = load_latest_field_result(cfg)
        report_path = Path(data["run_dir"]) / "report.txt"
        print(report_path.read_text(encoding="utf-8"))
        print(f"[完整报表文件] {report_path}")
        return 0

    data = load_latest_field_result(cfg, args.run)
    loading = data["loading"]
    keys = _filter_keys(data["keys"], args.point, args.condition)
    if not keys:
        print("没有匹配过滤条件的测点-工况结果。可用 `python run.py history` 查看键。")
        return 1

    section = args.section
    print(f"运行 {data['meta']['run_id']}（{data['meta']['created_at_utc']}）  目录: {data['run_dir']}")
    if section in ("all", "load"):
        loading_view = loading
        if args.point or args.condition:
            filtered_rows = [
                row for row in loading["rows"]
                if (not args.point or row["point_id"] == args.point)
                and (not args.condition or row["condition_code"] == args.condition
                     or row["condition_name"] == args.condition)
            ]
            loading_view = dict(loading)
            loading_view["rows"] = filtered_rows
            loading_view["anomalies"] = [row for row in loading["anomalies"] if row in filtered_rows]
            loading_view["point_load_table"] = [
                entry for entry in loading["point_load_table"]
                if (not args.point or entry["point_id"] == args.point)
            ]
        print("\n[逐测点装载汇总表]")
        from cavlab.render import point_load_rows
        print(format_table(["测点", "测点名称", "文件数", "通过", "异常", "通道编号", "工况数", "原因码"],
                           point_load_rows(loading_view)))
        print("\n[逐波形文件装载明细]")
        print(format_table(["测点", "工况", "通道", "文件", "采样率", "样点数", "状态", "原因码"],
                           loading_rows(loading_view)))
        if loading["anomalies"]:
            print("\n[异常波形]")
            print(format_table(["测点", "测点名称", "工况名称", "记录组", "通道", "文件", "原因码", "说明"],
                               anomaly_rows(loading_view)))
    if section in ("all", "bands"):
        headers = ["测点", "工况"] + [band["band_id"] for band in data["templates"]["bands"]] + ["细化主频", "判定"]
        print("\n[频带能量占比矩阵]（SILENT 为静默门限约定标记）")
        print(format_table(headers, ratio_matrix_rows(keys)))
        print("\n[频带能量序列长表]")
        print(format_table(["测点", "工况", "频带", "频带名称", "能量", "占比"], sequence_rows(keys)))
    if section in ("all", "refine"):
        print("\n[主频细化与边界能量]")
        print(format_table(
            ["测点", "工况", "通道", "粗主频", "补零峰", "细化主频", "校正差", "对补零残差",
             "补零倍", "窗系数", "相位差", "最近边界", "边界能量"],
            refine_rows(keys)))
    if section in ("all", "match"):
        print("\n[形态匹配排序与理由频带]")
        print(format_table(["测点", "工况", "最终判定", "排序", "模板", "形态/等级", "得分", "余弦", "理由频带"],
                           match_rows(keys)))
        for key in keys:
            match = key["match"]
            if match["decision"] == cfg["match"]["undetermined_label"]:
                print(f"  ⚠ {key['key_id']}: {match.get('reason_code')} —— {match['decision_name']}")
            else:
                print(f"  ✔ {key['key_id']}: {match['decision']}（{match.get('decision_name')}）"
                      f" 入选理由频带: {','.join(match.get('selected_reason_band_ids', []))}")
    print(f"\nCSV 明细见: {Path(data['run_dir'])}")
    return 0


def cmd_history(cfg: dict, args: argparse.Namespace) -> int:
    index_path = resolve_path(cfg, "results") / "key_index.json"
    if not index_path.exists():
        print("尚无版本索引，请先执行 `python run.py analyze`。")
        return 1
    index = json.loads(index_path.read_text(encoding="utf-8"))
    rows = []
    for slug in sorted(index["keys"]):
        if args.point and not slug.startswith(args.point + "__"):
            continue
        if args.condition and args.condition not in slug:
            continue
        for entry in index["keys"][slug]:
            rows.append([slug, entry["version"], entry["run_id"], entry["created_at_utc"],
                         entry["decision"], f"{entry['best_score']:.4f}" if entry["best_score"] is not None else "-",
                         Path(entry["dir"]).relative_to(cfg["_root"])])
    if not rows:
        print("没有匹配的版本记录。")
        return 0
    print(format_table(["测点__工况", "版本", "运行ID", "发布时间(UTC)", "判定", "最高分", "版本目录"], rows))
    return 0


def cmd_readback(cfg: dict, args: argparse.Namespace) -> int:
    results_root = resolve_path(cfg, "results")
    if args.acceptance:
        if args.run:
            run_dir = results_root / "acceptance" / "runs" / args.run
        else:
            pointer = results_root / "acceptance" / "latest_acceptance.json"
            run_dir = Path(json.loads(pointer.read_text(encoding="utf-8"))["run_dir"])
    else:
        run_dir = find_run_dir(cfg, args.run, kind="field")
    print(f"回读运行目录: {run_dir}")
    report = readback_run(run_dir, cfg)
    out_dir = results_root / "readback"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{run_dir.name}_readback.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rows = [[check["record_id"], check["point_id"], check["condition_code"], check["channel_id"],
             f"{check['energy_max_abs_diff']:.2e}", f"{check['ratio_max_abs_diff']:.2e}",
             "PASS" if check["passed"] else "FAIL"] for check in report["segment_checks"]]
    print(format_table(["记录", "测点", "工况", "通道", "能量最大差", "占比最大差", "结论"], rows,
                       aligns=["left", "left", "left", "right", "right", "right", "center"]))
    print(f"\n段数 {report['segment_count']}，键数 {report['key_count']}；"
          f"最大占比重算差 {report['max_ratio_abs_diff']:.3e}，键级 {report['key_max_ratio_abs_diff']:.3e}")
    print(f"回读账目: {out_path}")
    if report["all_passed"]:
        print("回读一致性核对通过：频带能量序列与首次运行逐字段一致 ✔")
        return 0
    print("回读一致性核对失败 ✘")
    return 1


def cmd_verify(cfg: dict, args: argparse.Namespace) -> int:
    report = run_acceptance(cfg)
    print_acceptance_report(report)
    return 0 if report["all_passed"] else 1


def cmd_all(cfg: dict, args: argparse.Namespace) -> int:
    rc = cmd_generate(cfg, args)
    if rc != 0:
        return rc
    rc = cmd_analyze(cfg, args)
    if rc != 0:
        return rc
    rc = cmd_readback(cfg, argparse.Namespace(run=None, acceptance=False))
    if rc != 0:
        return rc
    return cmd_verify(cfg, args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run.py", description="水轮机空蚀振动频带分析与形态匹配工具")
    parser.add_argument("--config", default=None, help="运行配置路径（默认 configs/runtime.json）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="生成可复现波形、模板与验收样本")
    sub.add_parser("analyze", help="执行校验、FFT、频带统计、细化与匹配并持久化")

    view = sub.add_parser("view", help="查看装载表/频带序列/细化/匹配输出")
    view.add_argument("--run", default=None, help="指定 run_id（默认最新运行）")
    view.add_argument("--point", default=None, help="按测点编号过滤，如 P01")
    view.add_argument("--condition", default=None, help="按工况代码或名称过滤，如 C1_INCIPIENT")
    view.add_argument("--section", choices=["all", "load", "bands", "refine", "match"], default="all")

    history = sub.add_parser("history", help="查看测点-工况结果版本历史")
    history.add_argument("--point", default=None)
    history.add_argument("--condition", default=None)

    readback = sub.add_parser("readback", help="回读结果并重算频带序列核对一致性")
    readback.add_argument("--run", default=None, help="指定 run_id")
    readback.add_argument("--acceptance", action="store_true", help="回读验收运行目录")

    sub.add_parser("verify", help="运行验收核对账目")
    sub.add_parser("all", help="生成→分析→回读→验收 全流程")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    handlers = {
        "generate": cmd_generate,
        "analyze": cmd_analyze,
        "view": cmd_view,
        "history": cmd_history,
        "readback": cmd_readback,
        "verify": cmd_verify,
        "all": cmd_all,
    }
    return handlers[args.command](cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
