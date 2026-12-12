"""命令行入口：generate / simulate / audit / verify / query / bench。"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time

from .adjudicator import run_audit, run_simulation
from .db import open_db
from .generate import ScenarioConfig, generate_scenario
from .model import F_DB, F_VERDICT
from .verify import verify_run


def _peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF)
    # Linux ru_maxrss 单位为 KiB
    return usage.ru_maxrss / 1024.0


def cmd_generate(args) -> None:
    cfg = ScenarioConfig(
        n_messages=args.messages,
        n_groups=args.groups,
        slots=args.slots,
        seed=args.seed,
        burst_fraction=0.6 if args.burst else None,
        burst_multiplier=args.burst_multiplier,
        fail_rate=args.fail_rate,
        preempt_prob=args.preempt_prob,
        n_quota_events=args.quota_events,
        heavy_group=args.heavy_group,
    )
    config = generate_scenario(args.in_dir, cfg)
    print(json.dumps({"generated": args.in_dir, "config": config},
                     ensure_ascii=False, indent=2))


def _record_perf(out_dir: str, elapsed: float, peak_mib: float, label: str) -> dict:
    if elapsed <= 240 and peak_mib <= 768:
        if peak_mib <= 384:
            tier = "TIER_1_384M_240S" if elapsed <= 240 else "FAIL"
        else:
            tier = "TIER_2_768M_160S" if elapsed <= 160 else "FAIL"
    else:
        tier = "FAIL"
    perf = {
        "label": label,
        "elapsed_seconds": round(elapsed, 3),
        "peak_rss_mib": round(peak_mib, 2),
        "resource_tier": tier,
        "within_combined_limit": tier != "FAIL",
    }
    db_path = f"{out_dir}/{F_DB}"
    if os.path.exists(db_path):
        conn = open_db(db_path)
        conn.executemany(
            "INSERT OR REPLACE INTO run_metrics(metric, value) VALUES (?,?)",
            [(k, str(v)) for k, v in perf.items()],
        )
        conn.commit()
        conn.close()
    return perf


def cmd_simulate(args) -> None:
    start = time.perf_counter()
    verdict = run_simulation(args.in_dir, args.out_dir)
    elapsed = time.perf_counter() - start
    perf = _record_perf(args.out_dir, elapsed, _peak_rss_mib(), "simulate")
    verdict["performance"] = perf
    with open(f"{args.out_dir}/{F_VERDICT}", "w") as fh:
        json.dump(verdict, fh, indent=2, ensure_ascii=False)
    print(json.dumps(verdict, ensure_ascii=False, indent=2))


def cmd_audit(args) -> None:
    start = time.perf_counter()
    verdict = run_audit(args.in_dir, args.out_dir)
    elapsed = time.perf_counter() - start
    perf = _record_perf(args.out_dir, elapsed, _peak_rss_mib(), "audit")
    verdict["performance"] = perf
    with open(f"{args.out_dir}/{F_VERDICT}", "w") as fh:
        json.dump(verdict, fh, indent=2, ensure_ascii=False)
    print(json.dumps(verdict, ensure_ascii=False, indent=2))


def cmd_verify(args) -> None:
    result = verify_run(args.in_dir, args.out_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result["passed"]:
        sys.exit(2)


def cmd_query(args) -> None:
    """只读按组/按消息回查，不触碰任何债务账目。"""
    conn = open_db(f"{args.out_dir}/{F_DB}")
    payload: dict = {}
    if args.message_id:
        trace = conn.execute(
            "SELECT * FROM message_trace WHERE message_id=?",
            (args.message_id,),
        ).fetchone()
        if trace is None:
            raise SystemExit(f"未找到消息 {args.message_id}")
        payload["message_trace"] = dict(trace)
        payload["preemptions"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM preemptions WHERE victim_id=? OR preemptor_id=?",
                (args.message_id, args.message_id),
            )
        ]
        payload["dispatch"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM dispatch_seq WHERE message_id=? ORDER BY tick, seq_in_tick",
                (args.message_id,),
            )
        ]
    else:
        gid = args.group_id
        payload["summary"] = dict(conn.execute(
            "SELECT * FROM group_summary WHERE group_id=?", (gid,)
        ).fetchone())
        payload["delivery_window"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM dispatch_seq WHERE group_id=?"
                " ORDER BY tick, seq_in_tick LIMIT ? OFFSET ?",
                (gid, args.limit, args.offset),
            )
        ]
        payload["debt_window"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM debt_ledger WHERE group_id=?"
                " ORDER BY ledger_id LIMIT ? OFFSET ?",
                (gid, args.limit, args.offset),
            )
        ]
        payload["preemptions"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM preemptions p WHERE p.victim_id IN"
                " (SELECT message_id FROM message_trace WHERE group_id=?)"
                " ORDER BY p.tick LIMIT ? OFFSET ?",
                (gid, args.limit, args.offset),
            )
        ]
        payload["backlog_latest"] = [
            dict(row) for row in conn.execute(
                "SELECT * FROM backlog_snapshot WHERE group_id=?"
                " ORDER BY tick DESC LIMIT 5",
                (gid,),
            )
        ]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    conn.close()


def cmd_bench(args) -> None:
    """端到端资源测量：生成 -> 模拟 -> 独立核验，落在两档组合界限内。"""
    from .generate import ScenarioConfig as SC

    os.makedirs(args.work_dir, exist_ok=True)
    in_dir = f"{args.work_dir}/input"
    out_dir = f"{args.work_dir}/output"
    cfg = SC(
        n_messages=args.messages,
        n_groups=args.groups,
        slots=args.slots,
        seed=args.seed,
        burst_fraction=0.6 if args.burst else None,
        burst_multiplier=args.burst_multiplier,
    )
    t0 = time.perf_counter()
    generate_scenario(in_dir, cfg)
    verdict = run_simulation(in_dir, out_dir)
    verification = verify_run(in_dir, out_dir)
    elapsed = time.perf_counter() - t0
    perf = _record_perf(out_dir, elapsed, _peak_rss_mib(), "bench")
    report = {
        "performance": perf,
        "verdict_passed": verdict["passed"],
        "independent_verification_passed": verification["passed"],
    }
    with open(f"{out_dir}/{F_VERDICT}", "r+") as fh:
        full = json.load(fh)
        full["bench"] = report
        fh.seek(0)
        fh.truncate()
        json.dump(full, fh, indent=2, ensure_ascii=False)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not (verdict["passed"] and verification["passed"] and perf["within_combined_limit"]):
        sys.exit(2)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bus-adjudicator",
                                     description="本地事件总线分发裁决内核")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成业务输入文件")
    p_gen.add_argument("--in-dir", required=True)
    p_gen.add_argument("--messages", type=int, default=100_000)
    p_gen.add_argument("--groups", type=int, default=8)
    p_gen.add_argument("--slots", type=int, default=16)
    p_gen.add_argument("--seed", type=int, default=20261212)
    p_gen.add_argument("--burst", action="store_true")
    p_gen.add_argument("--burst-multiplier", type=int, default=4)
    p_gen.add_argument("--fail-rate", type=float, default=0.01)
    p_gen.add_argument("--preempt-prob", type=float, default=0.8)
    p_gen.add_argument("--quota-events", type=int, default=2)
    p_gen.add_argument("--heavy-group", type=int, default=None)
    p_gen.set_defaults(func=cmd_generate)

    for name, func in (("simulate", cmd_simulate), ("audit", cmd_audit)):
        p = sub.add_parser(name, help=f"{name} 工作流")
        p.add_argument("--in-dir", required=True)
        p.add_argument("--out-dir", required=True)
        p.set_defaults(func=func)

    p_ver = sub.add_parser("verify", help="独立重算核验")
    p_ver.add_argument("--in-dir", required=True)
    p_ver.add_argument("--out-dir", required=True)
    p_ver.set_defaults(func=cmd_verify)

    p_q = sub.add_parser("query", help="只读按组/按消息回查")
    p_q.add_argument("--out-dir", required=True)
    p_q.add_argument("--group-id", type=int, default=None)
    p_q.add_argument("--message-id", default=None)
    p_q.add_argument("--limit", type=int, default=50)
    p_q.add_argument("--offset", type=int, default=0)
    p_q.set_defaults(func=cmd_query)

    p_b = sub.add_parser("bench", help="端到端资源测量")
    p_b.add_argument("--work-dir", required=True)
    p_b.add_argument("--messages", type=int, default=200_000)
    p_b.add_argument("--groups", type=int, default=12)
    p_b.add_argument("--slots", type=int, default=24)
    p_b.add_argument("--seed", type=int, default=20261212)
    p_b.add_argument("--burst", action="store_true")
    p_b.add_argument("--burst-multiplier", type=int, default=4)
    p_b.set_defaults(func=cmd_bench)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
