"""命令行入口：load / analyze / plan / execute / replay / verify / ledger / run。"""

import argparse
import json

from . import analyze as analyze_mod
from . import db as dbmod
from . import execute as execute_mod
from . import ingest
from . import ledger as ledger_mod
from . import plan as plan_mod
from . import verify as verify_mod


def _execute(conn, crash_after):
    try:
        execute_mod.execute(conn, crash_after=crash_after)
        return 0
    except execute_mod.SimulatedCrash as exc:
        print(f"[故障] 模拟中途失败: {exc}")
        print("[故障] 请运行 replay 子命令重放回收日志以收敛状态")
        return 2


def _ledger(conn, out_path):
    ledger = ledger_mod.build_ledger(conn)
    ledger_mod.print_ledger(ledger)
    path = out_path or "ledger.json"
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(ledger, fh, ensure_ascii=False, indent=2)
    print(f"[账目] 已写出 {path}")
    return 0 if ledger["independent_recompute"]["status"] == "PASS" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="reclaim",
        description="精简配置卷空间回收内核（本地可反复运行，仅依赖标准库）")
    parser.add_argument("--db", default="reclaim.db", help="SQLite 状态库路径")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_load = sub.add_parser("load", help="载入卷声明/块映射/快照引用/回收配置 JSON")
    p_load.add_argument("inputs", nargs="+")
    sub.add_parser("analyze", help="块分类、引用计数与空间指标分析")
    sub.add_parser("plan", help="生成分批回收计划")
    p_exec = sub.add_parser("execute", help="执行回收计划")
    p_exec.add_argument("--crash-after", type=int, default=None,
                        help="在第 N 批完成后模拟中途失败")
    sub.add_parser("replay", help="重放回收日志，收敛到一致状态")
    sub.add_parser("verify", help="逐块核验回收前后内容摘要")
    p_ledger = sub.add_parser("ledger", help="输出空间回收账目")
    p_ledger.add_argument("--out", default=None, help="账目 JSON 输出路径")
    p_run = sub.add_parser("run", help="analyze -> plan -> execute -> verify -> ledger")
    p_run.add_argument("--crash-after", type=int, default=None,
                       help="执行阶段模拟中途失败，随后自动重放")
    p_run.add_argument("--ledger-out", default=None, help="账目 JSON 输出路径")
    args = parser.parse_args(argv)

    conn = dbmod.connect(args.db)
    dbmod.init_schema(conn)

    if args.cmd == "load":
        for path in args.inputs:
            diagnostics = ingest.load_file(conn, path)
            print(f"[载入] {path}: {len(diagnostics)} 条诊断")
            for diag in diagnostics:
                print(f"  [{diag['severity']}] {diag['volume_id']}"
                      f" {diag['code']}: {diag['detail']}")
        return 0
    if args.cmd == "analyze":
        analyze_mod.analyze(conn)
        return 0
    if args.cmd == "plan":
        plan_mod.make_plan(conn)
        return 0
    if args.cmd == "execute":
        return _execute(conn, args.crash_after)
    if args.cmd == "replay":
        return 1 if execute_mod.replay(conn) else 0
    if args.cmd == "verify":
        return 0 if verify_mod.verify(conn) else 1
    if args.cmd == "ledger":
        return _ledger(conn, args.out)
    if args.cmd == "run":
        analyze_mod.analyze(conn)
        plan_mod.make_plan(conn)
        if _execute(conn, args.crash_after) != 0:
            print("[运行] 检测到模拟故障，开始重放回收日志")
            if execute_mod.replay(conn):
                return 1
        ok = verify_mod.verify(conn)
        rc = _ledger(conn, args.ledger_out)
        return 0 if ok and rc == 0 else 1
    return 2
