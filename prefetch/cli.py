"""命令行入口：generate / run / verify / ledger / selftest。"""

from __future__ import annotations

import argparse
import sys
import unittest
from pathlib import Path
from typing import List, Optional

from .config import REPO_ROOT, discover_config
from .generate_samples import generate_from_config_path
from .pipeline import execute_run, ledger_show, ledger_versions, verify_existing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="林区点云冠层扫描模型参数分片：清单解析、依赖排序、预取时刻推进、"
        "摘要校验、中断续传、跨卷回退、完整性凭证与持久化账目（纯标准库）。",
    )
    parser.add_argument("--config", help="seed_config.json 路径（默认 samples/seed_config.json）")
    parser.add_argument("--regen", action="store_true", help="执行 run 时先按固定种子重新生成全部样本")
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="生成（如缺样本）并执行完整夜间预取流水线")
    run_parser.add_argument("--config", help="seed_config.json 路径（默认 samples/seed_config.json）")
    run_parser.add_argument("--regen", action="store_true", help="先按固定种子重新生成全部样本")

    gen_parser = sub.add_parser("generate", help="按固定种子重新生成样本清单/卷声明/注入事件/真值")
    gen_parser.add_argument("--config", help="seed_config.json 路径")

    verify_parser = sub.add_parser("verify", help="从凭证与账目独立重算校验，不重新仿真")
    verify_parser.add_argument("--config", help="seed_config.json 路径")

    ledger_parser = sub.add_parser("ledger", help="回看持久化账目")
    ledger_sub = ledger_parser.add_subparsers(dest="ledger_command")
    ledger_sub.add_parser("versions", help="列出所有参数版本账目")
    show_parser = ledger_sub.add_parser("show", help="按版本回看分片就绪/失败时刻")
    show_parser.add_argument("--version", help="参数版本（默认配置中的版本）")
    show_parser.add_argument("--shard", help="分片标识；给出时输出该分片完整账目记录")
    show_parser.add_argument("--config", help="seed_config.json 路径")

    sub.add_parser("selftest", help="运行 tests/ 下的标准库 unittest 验收测试")
    return parser


def _run_selftest() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(REPO_ROOT / "tests"), pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"

    if command == "run":
        ctx = execute_run(
            config_path=getattr(args, "config", None),
            regenerate=getattr(args, "regen", False),
        )
        print(ctx["report_text"])
        acceptance = ctx["acceptance"]
        print(f"[run] 产物目录: {ctx['bundle'].output_dir}")
        print(f"[run] 账目文件: {ctx['bundle'].ledger_path}")
        print(
            f"[run] 验收 {acceptance['passed_count']}/{acceptance['check_count']} 通过；"
            f"凭证就绪 {ctx['credential']['ready_count']} 分片；"
            f"摘要 {ctx['credential']['digest_summary'][:16]}…"
        )
        return 0 if acceptance["overall_pass"] else 2

    if command == "generate":
        config_path = discover_config(getattr(args, "config", None))
        info = generate_from_config_path(config_path)
        print(f"[generate] seed={info['seed']} version={info['param_version']}")
        print(f"[generate] 样本目录: {info['sample_dir']}")
        print(f"[generate] 唯一次序: {' -> '.join(info['order'])}")
        print(f"[generate] 中断: {info['interrupt']}")
        print(f"[generate] 注入角色: {info['truth']['injection_roles']}")
        for path in info["files"]:
            print(f"[generate] 写入 {Path(path).relative_to(REPO_ROOT)}")
        return 0

    if command == "verify":
        verification = verify_existing(getattr(args, "config", None))
        cred = verification["credential_recompute"]
        ledger_check = verification["ledger_check"]
        print("=== 凭证独立重算校验 ===")
        print(f"凭证重算结论: {'OK' if cred['ok'] else 'FAIL'}")
        print(f"摘要匹配: {cred['summary_match']}")
        print(f"就绪集合一致: {cred['ready_set_map_consistent']}；未就绪集合一致: {cred['not_ready_set_consistent']}")
        for check in cred["per_shard_checks"]:
            if not check.get("ok"):
                print(f"  分片 {check['shard_id']} 异常: {check.get('problem') or '摘要/大小不符'}")
        print("=== 账目一致性 ===")
        print(f"账目存在: {ledger_check.get('ledger_present')}；记录分片 {ledger_check.get('shard_record_count')} 条；"
              f"事件 {ledger_check.get('event_log_count')} 条；一致={ledger_check.get('consistent')}")
        if ledger_check.get("problems"):
            for problem in ledger_check["problems"]:
                print(f"  账目问题: {problem}")
        print(f"历史验收总体通过: {verification.get('historical_acceptance_pass')}")
        print(f"详细结果: out/<version>/verification.json")
        return 0 if verification["ok"] and ledger_check.get("consistent", True) else 2

    if command == "ledger":
        if args.ledger_command == "versions":
            print(ledger_versions(getattr(args, "config", None)))
            return 0
        if args.ledger_command == "show":
            print(ledger_show(getattr(args, "config", None), args.version, args.shard))
            return 0
        parser.print_help()
        return 1

    if command == "selftest":
        return _run_selftest()

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
