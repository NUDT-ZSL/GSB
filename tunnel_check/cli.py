"""命令行入口：generate / evaluate / report / history，全程离线。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import db as db_mod
from . import report as report_mod
from .config import Config
from .generator import generate
from .pipeline import run_evaluation


def _cmd_generate(args) -> int:
    cfg = Config.load(args.config) if args.config else Config()
    if args.seed is not None:
        cfg.seed = args.seed
    info = generate(args.out, cfg)
    print(f"样本已生成: {info['out_dir']}（{info['terminals']} 台终端，配置哈希 {cfg.hash()}）")
    return 0


def _cmd_evaluate(args) -> int:
    result = run_evaluation(args.samples, args.db, args.shift_id, args.shift_time)
    conn = db_mod.connect(args.db)
    run_data = db_mod.load_run(conn, result["run_id"])
    conn.close()
    report_text = report_mod.build_report(run_data, result["config"])
    review_text = report_mod.build_review_list(run_data)
    out_dir = Path(args.report_dir or args.samples)
    report_path = out_dir / f"report_{args.shift_id}.txt"
    review_path = out_dir / f"review_{args.shift_id}.txt"
    report_path.write_text(report_text, encoding="utf-8")
    review_path.write_text(review_text, encoding="utf-8")
    print(report_text)
    print(f"报告已写入: {report_path}")
    print(f"待复核清单: {review_path}")
    print(f"run_id={result['run_id']} 已写入 {args.db}")
    return 0


def _cmd_report(args) -> int:
    conn = db_mod.connect(args.db)
    run_id = args.run_id or db_mod.latest_run_id(conn)
    run_data = db_mod.load_run(conn, run_id)
    cfg = Config.from_dict(json.loads(run_data["run"][4]))
    conn.close()
    print(report_mod.build_report(run_data, cfg))
    return 0


def _cmd_history(args) -> int:
    conn = db_mod.connect(args.db)
    hist = db_mod.history(conn, args.terminal)
    conn.close()
    print(f"终端 {args.terminal} 历次评估趋势:")
    run_map = {r[0]: r for r in hist["runs"]}
    for run_id, conclusion, conf, action in hist["attribution"]:
        run = run_map[run_id]
        print(f"  run{run_id} 班次{run[1]} ({run[2]}): {conclusion} 置信{conf:.2f} -> {action}")
    for run_id, band_idx, snr, thd, clip, before, after in hist["metrics"]:
        print(f"  run{run_id} 频带{band_idx}: SNR={snr:.2f}dB THD={thd:.3f} "
              f"削波={clip:.5f} 响应 {before:.2f}->{after:.2f}dB")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tunnel_check",
                                     description="隧道声学自检终端质量评估（离线）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成自检样本")
    p_gen.add_argument("--out", required=True, help="样本输出目录")
    p_gen.add_argument("--config", help="配置 JSON（缺省用内置默认）")
    p_gen.add_argument("--seed", type=int, help="覆盖随机种子")
    p_gen.set_defaults(func=_cmd_generate)

    p_eval = sub.add_parser("evaluate", help="评估样本目录并写入 SQLite")
    p_eval.add_argument("--samples", required=True, help="样本目录")
    p_eval.add_argument("--db", required=True, help="SQLite 数据库路径")
    p_eval.add_argument("--shift-id", required=True, help="班次标识")
    p_eval.add_argument("--shift-time", required=True, help="班次时间（写入报告）")
    p_eval.add_argument("--report-dir", help="报告输出目录（缺省为样本目录）")
    p_eval.set_defaults(func=_cmd_evaluate)

    p_rep = sub.add_parser("report", help="按 run 重出报告")
    p_rep.add_argument("--db", required=True)
    p_rep.add_argument("--run-id", type=int, help="缺省取最新 run")
    p_rep.set_defaults(func=_cmd_report)

    p_his = sub.add_parser("history", help="查看单终端历次指标与归因趋势")
    p_his.add_argument("--db", required=True)
    p_his.add_argument("--terminal", required=True)
    p_his.set_defaults(func=_cmd_history)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
