"""命令行入口：plan / commit / resume / recheck。"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import planner, recheck
from .statedb import StateDB

E_INPUT = "E_INPUT"
E_STATE = "E_STATE"


class InputError(Exception):
    pass


def emit_error(code, message):
    sys.stderr.write(json.dumps({"error": code, "message": message},
                                ensure_ascii=False) + "\n")


def load_json(path, label):
    if not path:
        raise InputError("缺少参数: %s" % label)
    if not os.path.isfile(path):
        raise InputError("文件不存在: %s" % path)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError("无法读取 %s: %s" % (path, exc))


def parse_budget(raw):
    if raw is None:
        raise InputError("缺少参数: --budget")
    try:
        budget = int(raw)
    except (TypeError, ValueError):
        raise InputError("预算参数不是整数: %r" % (raw,))
    if budget <= 0:
        raise InputError("预算参数必须为正整数字节数")
    return budget


def require(value, label):
    if value is None:
        raise InputError("缺少参数: %s" % label)
    return value


def write_json(path, payload):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def merge_events(base, extra):
    merged = {ev["seq"]: ev for ev in base.get("events", [])}
    for event in (extra or {}).get("events", []):
        merged.setdefault(event["seq"], event)
    return [merged[key] for key in sorted(merged)]


def cmd_plan(args):
    ledger = load_json(args.ledger, "--ledger")
    copies = load_json(args.copies, "--copies")
    events = load_json(args.events, "--events")
    budget = parse_budget(args.budget)
    outdir = args.outdir or "out"
    db_path = args.db or os.path.join(outdir, "state.db")
    result = planner.run_pipeline(ledger, copies, events, budget)
    write_json(os.path.join(outdir, "classification.json"), result["classification"])
    write_json(os.path.join(outdir, "intervals.json"), result["intervals"])
    write_json(os.path.join(outdir, "batches.json"), result["batches"])
    write_json(os.path.join(outdir, "gaps.json"), result["gaps"])
    db = StateDB(db_path)
    db.reset_plan(result["batches"]["batches"], result["intervals"]["intervals"],
                  events.get("events", []))
    db.close()
    print(json.dumps({"status": "ok", "command": "plan", "outdir": outdir,
                      "batches": len(result["batches"]["batches"]),
                      "intervals": len(result["intervals"]["intervals"]),
                      "gaps": result["gaps"]["summary"]["count"]},
                     ensure_ascii=False))
    return 0


def cmd_commit(args):
    db_path = require(args.db, "--db")
    if not os.path.isfile(db_path):
        raise InputError("文件不存在: %s" % db_path)
    batch = require(args.batch, "--batch")
    db = StateDB(db_path)
    updated = db.commit_batch(batch)
    status = db.batch_status()
    db.close()
    if updated == 0:
        emit_error(E_STATE, "批次不存在或已提交: %s" % batch)
        return 3
    print(json.dumps({"status": "ok", "command": "commit", "batch": batch,
                      "batches": status}, ensure_ascii=False))
    return 0


def cmd_resume(args):
    ledger = load_json(args.ledger, "--ledger")
    copies = load_json(args.copies, "--copies")
    events = load_json(args.events, "--events")
    budget = parse_budget(args.budget)
    db_path = require(args.db, "--db")
    if not os.path.isfile(db_path):
        raise InputError("文件不存在: %s" % db_path)
    outdir = args.outdir or "out"
    extra = load_json(args.new_events, "--new-events") if args.new_events else None
    all_events = merge_events(events, extra)
    db = StateDB(db_path)
    committed = db.committed_photos()
    isolated = db.isolated_copy_set()
    known_keys = db.interval_keys()
    result = planner.run_pipeline(
        ledger, copies, {"events": all_events}, budget,
        excluded_photos=committed, isolated_copies=isolated,
        batch_seq_start=db.max_batch_seq() + 1)

    def key_of(interval):
        return (interval["media_id"], interval["copy_index_start"],
                interval["copy_index_end"])

    new_intervals = [iv for iv in result["intervals"]["intervals"]
                     if key_of(iv) not in known_keys]
    already = [iv for iv in result["intervals"]["intervals"]
               if key_of(iv) in known_keys]
    db.add_intervals(new_intervals)
    db.replace_pending_batches(result["batches"]["batches"])
    db.record_events(all_events)
    db.close()
    payload = {
        "budget_bytes": budget,
        "sort_rule": planner.SORT_RULE,
        "resumed": True,
        "excluded_committed_photos": sorted(committed),
        "new_intervals": new_intervals,
        "already_isolated_intervals": already,
        "batches": result["batches"]["batches"],
        "gaps": result["gaps"],
    }
    write_json(os.path.join(outdir, "remaining_batches.json"), payload)
    print(json.dumps({"status": "ok", "command": "resume",
                      "remaining_batches": len(payload["batches"]),
                      "new_intervals": len(new_intervals),
                      "excluded_committed": len(committed)},
                     ensure_ascii=False))
    return 0


def cmd_recheck(args):
    ledger = load_json(args.ledger, "--ledger")
    copies = load_json(args.copies, "--copies")
    events = load_json(args.events, "--events")
    outdir = args.outdir or "out"
    base_events = events.get("events", [])
    checks = {}
    consistent = True
    main_diffs = []
    class_path = os.path.join(outdir, "classification.json")
    gaps_path = os.path.join(outdir, "gaps.json")
    if os.path.isfile(class_path) and os.path.isfile(gaps_path):
        with open(class_path, encoding="utf-8") as fh:
            main_class = json.load(fh)
        with open(gaps_path, encoding="utf-8") as fh:
            main_gaps = json.load(fh)
        main_snap = {
            "tiers": {p["photo_id"]: p["tier"] for p in main_class["photos"]},
            "gaps": {g["photo_id"]: g["reason"] for g in main_gaps["gaps"]},
        }
        independent = recheck.full_recompute(ledger, copies, base_events)
        main_diffs = recheck.diff_snapshots(main_snap, independent)
    checks["main_vs_recheck"] = {"differences": main_diffs}
    consistent = consistent and not main_diffs
    if args.new_events:
        extra = load_json(args.new_events, "--new-events")
        combined = merge_events(events, extra)
        full = recheck.full_recompute(ledger, copies, combined)
        state = recheck.init_state(ledger, copies)
        recheck.apply_events(state, base_events)
        recheck.apply_events(state, extra.get("events", []))
        incremental = recheck.snapshot(state)
        inc_diffs = recheck.diff_snapshots(incremental, full)
        checks["incremental_vs_full"] = {"differences": inc_diffs}
        consistent = consistent and not inc_diffs
    report = {"consistent": consistent, "checks": checks}
    write_json(os.path.join(outdir, "recheck_report.json"), report)
    print(json.dumps({"status": "ok", "command": "recheck",
                      "consistent": consistent}, ensure_ascii=False))
    return 0 if consistent else 4


def build_parser():
    parser = argparse.ArgumentParser(prog="recovery",
                                     description="摄影档案馆副本恢复规划工具")
    sub = parser.add_subparsers(dest="command")

    def add_common(p):
        p.add_argument("--ledger")
        p.add_argument("--copies")
        p.add_argument("--events")
        p.add_argument("--budget")
        p.add_argument("--outdir")
        p.add_argument("--db")

    p_plan = sub.add_parser("plan", help="全量规划并写出四份 JSON 结果")
    add_common(p_plan)
    p_plan.set_defaults(func=cmd_plan)

    p_commit = sub.add_parser("commit", help="按批次提交执行进度")
    p_commit.add_argument("--db")
    p_commit.add_argument("--batch", type=int)
    p_commit.set_defaults(func=cmd_commit)

    p_resume = sub.add_parser("resume", help="中断续做并重算剩余计划")
    add_common(p_resume)
    p_resume.add_argument("--new-events")
    p_resume.set_defaults(func=cmd_resume)

    p_recheck = sub.add_parser("recheck", help="独立复算并输出比对报告")
    p_recheck.add_argument("--ledger")
    p_recheck.add_argument("--copies")
    p_recheck.add_argument("--events")
    p_recheck.add_argument("--new-events")
    p_recheck.add_argument("--outdir")
    p_recheck.set_defaults(func=cmd_recheck)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        emit_error(E_INPUT, "缺少子命令: plan|commit|resume|recheck")
        return 2
    try:
        return func(args)
    except InputError as exc:
        emit_error(E_INPUT, str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
