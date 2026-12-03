"""命令行入口：generate / run-sample / run / coverage / query / replay / verify。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Optional

from .config import DEFAULT_SEED, DRIFT_TOL_PX, PROJECT_ROOT
from .generator import generate_sample
from .metadata import load_index_csv
from .parser import parse_text_file
from .pipeline import run_pipeline
from .renderer import write_contact_sheet, write_replay_gif
from .storage import Storage
from .verify import run_acceptance


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    truth = generate_sample(args.seed, args.out, force_core=args.core)
    _print_json({
        "status": "ok",
        "seed": args.seed,
        "out": os.path.abspath(args.out),
        "steps": len(truth["steps"]),
        "total_frames": truth["total_frames"],
        "text": os.path.join(args.out, "process.txt"),
        "workpiece": os.path.join(args.out, "workpiece.png"),
        "truth": os.path.join(args.out, "truth.json"),
    })
    return 0


def _cmd_run_sample(args: argparse.Namespace) -> int:
    report = run_pipeline(
        sample_dir=args.sample, seed=args.seed, out_dir=args.out,
        db_path=args.db, sample_id=args.sample_id, drift_tol=args.tol, mode=args.mode,
    )
    _print_json(_cli_summary(report))
    return 0 if report["status"] == "ok" else 2


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_pipeline(
        text_path=args.text, workpiece_image=args.workpiece, tool_dir=args.tool_dir,
        seed=args.seed, out_dir=args.out, db_path=args.db, sample_id=args.sample_id,
        drift_tol=args.tol, mode=args.mode,
    )
    _print_json(_cli_summary(report))
    return 0 if report["status"] == "ok" else 2


def _cli_summary(report: dict[str, Any]) -> dict[str, Any]:
    if report["status"] != "ok":
        return {k: report.get(k) for k in ("status", "code", "out_dir", "issues", "gaps",
                                           "parse_report_path", "meta_gap_report_path", "db_written")}
    return {
        "status": report["status"],
        "sample_id": report["sample_id"],
        "seed": report["seed"],
        "steps": report["step_count"],
        "total_frames": report["total_frames"],
        "out_dir": report["out_dir"],
        "coverage": {
            "ok": report["coverage"]["ok"],
            "missing_steps": report["coverage"]["missing_steps"],
            "out_of_order_steps": report["coverage"]["out_of_order_steps"],
            "actual_interval_order": report["coverage"]["actual_interval_order"],
        },
        "drift_steps": [
            {"step_no": d["step_no"], "max_dev_px": d["max_dev_px"], "max_frame_no": d["max_frame_no"]}
            for d in report["evaluation"]["drift_steps"]
        ],
        "artifacts": report["artifacts"],
        "db_written": report["db_written"],
    }


def _cmd_coverage(args: argparse.Namespace) -> int:
    parsed = parse_text_file(args.text)
    if not parsed.ok:
        _print_json({"status": "parse_error", "code": "E_STEP_PARSE", "issues": parsed.issues})
        return 2
    rows = load_index_csv(args.index)
    from .coverage import coverage_from_index
    report = coverage_from_index(rows, parsed.steps)
    _print_json(report)
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    if not os.path.exists(args.db):
        print(f"数据库不存在: {args.db}", file=sys.stderr)
        return 4
    with Storage(args.db) as storage:
        record = storage.query_step(args.sample_id, args.step)
    if record is None:
        print(f"未找到 sample={args.sample_id} step={args.step}", file=sys.stderr)
        return 4
    _print_json(record)
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    if not os.path.exists(args.db):
        print(f"数据库不存在: {args.db}", file=sys.stderr)
        return 4
    with Storage(args.db) as storage:
        paths = storage.frame_paths_for_step(args.sample_id, args.step)
    if not paths:
        print(f"未找到 sample={args.sample_id} step={args.step} 的帧区间", file=sys.stderr)
        return 4
    out_dir = args.out or os.path.join(os.path.dirname(os.path.abspath(args.db)), "replay")
    gif_path = args.gif or os.path.join(out_dir, f"{args.sample_id}_step_{args.step:02d}.gif")
    sheet_path = os.path.join(out_dir, f"{args.sample_id}_step_{args.step:02d}_sheet.png")
    write_replay_gif(paths, gif_path)
    write_contact_sheet(paths, sheet_path)
    _print_json({"status": "ok", "step_no": args.step, "frame_count": len(paths),
                 "gif": os.path.abspath(gif_path), "contact_sheet": os.path.abspath(sheet_path),
                 "frames": [os.path.abspath(p) for p in paths]})
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    workspace = args.workspace or os.path.join(PROJECT_ROOT, "workspace", "acceptance")
    report = run_acceptance(workspace)
    return 0 if report["all_ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="woodcraft",
        description="木作工序轨迹约束演示系统：解析/标定/确定性生成/贴合评估/覆盖核对/SQLite 回看",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="按固定种子生成工序文本与轮廓图/真值")
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--core", action="store_true", help="只生成核心四道工序（情景夹具）")
    p_gen.set_defaults(func=_cmd_generate)

    p_run_s = sub.add_parser("run-sample", help="对生成器样本目录执行全流程")
    p_run_s.add_argument("--sample", required=True)
    p_run_s.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run_s.add_argument("--out", required=True)
    p_run_s.add_argument("--db", default=None)
    p_run_s.add_argument("--sample-id", default=None)
    p_run_s.add_argument("--tol", type=float, default=DRIFT_TOL_PX)
    p_run_s.add_argument("--mode", default="constrained", choices=["constrained", "legacy"])
    p_run_s.set_defaults(func=_cmd_run_sample)

    p_run = sub.add_parser("run", help="对任意文本+图像目录执行全流程")
    p_run.add_argument("--text", required=True)
    p_run.add_argument("--workpiece", required=True)
    p_run.add_argument("--tool-dir", required=True)
    p_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run.add_argument("--out", required=True)
    p_run.add_argument("--db", default=None)
    p_run.add_argument("--sample-id", default=None)
    p_run.add_argument("--tol", type=float, default=DRIFT_TOL_PX)
    p_run.add_argument("--mode", default="constrained", choices=["constrained", "legacy"])
    p_run.set_defaults(func=_cmd_run)

    p_cov = sub.add_parser("coverage", help="按帧索引与步骤表核对覆盖")
    p_cov.add_argument("--index", required=True, help="frame_index.csv")
    p_cov.add_argument("--text", required=True, help="工序文本")
    p_cov.set_defaults(func=_cmd_coverage)

    p_q = sub.add_parser("query", help="按步骤编号查询 SQLite 轨迹记录")
    p_q.add_argument("--db", required=True)
    p_q.add_argument("--sample-id", required=True)
    p_q.add_argument("--step", type=int, required=True)
    p_q.set_defaults(func=_cmd_query)

    p_rep = sub.add_parser("replay", help="重放某步帧区间（GIF + 联系表）")
    p_rep.add_argument("--db", required=True)
    p_rep.add_argument("--sample-id", required=True)
    p_rep.add_argument("--step", type=int, required=True)
    p_rep.add_argument("--out", default=None)
    p_rep.add_argument("--gif", default=None)
    p_rep.set_defaults(func=_cmd_replay)

    p_ver = sub.add_parser("verify", help="运行全部验收自检")
    p_ver.add_argument("--workspace", default=None,
                       help="验收产物目录（默认：项目目录下 workspace/acceptance）")
    p_ver.set_defaults(func=_cmd_verify)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
