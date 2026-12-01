#!/usr/bin/env python3
"""分子性质预测共享 GPU 归因内核 —— 命令行入口（仅标准库）。

用法：
    python3 main.py                 # 等同 run：固定种子生成、归因、落库、重载校验
    python3 main.py run [--seed N] [--db PATH] [--out DIR]
    python3 main.py selftest        # 人工构造真值验收（三区间/显存边界/突增窗/证据/重载）
    python3 main.py request REQ-000001 [--db data/attribution.db]
    python3 main.py model MODEL-BETA [--db data/attribution.db]
    python3 main.py checksum [--db data/attribution.db]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from attribution.generator import DEFAULT_SEED  # noqa: E402
from attribution.kernel import canonical_checksum  # noqa: E402
from attribution.pipeline import DEFAULT_DB, DEFAULT_OUT, run_pipeline  # noqa: E402
from attribution import storage  # noqa: E402


def _print_run_summary(result: dict) -> None:
    bundle = result["bundle"]
    rc = result["reload_check"]
    counts = bundle["counts"]
    print("=" * 72)
    print("共享 GPU 分子推理归因内核运行完成")
    print("=" * 72)
    print(f"种子 seed={bundle['seed']}  请求={counts['requests']}  "
          f"时间片={counts['time_slices']}  模型={counts['models']}  设备={counts['devices']}")
    print(f"区间分解={counts['decompositions']}  不一致请求={counts['inconsistent_requests']}  "
          f"显存边界标记={counts['memory_markers']}  通信热点={counts['comm_hotspots']}  "
          f"建议={counts['recommendations']}")
    print("-" * 72)
    print("模型瓶颈 Top（排队+通信 ms）：")
    for row in bundle["model_summary"][:5]:
        flag = "★" if row["bottleneck"] else " "
        mem = row["mem_boundary"] if row["mem_boundary"] != "WITHIN" else "-"
        print(f"  {flag} {row['rank']}. {row['model_id']:<16} qc={row['queue_comm_ms']:>7} "
              f"total={row['total_three_segment_ms']:>7} mem={mem:<15}")
    print("设备瓶颈排序（三段合计 ms）：")
    for row in bundle["device_summary"]:
        flag = "★" if row["bottleneck"] else " "
        print(f"  {flag} {row['rank']}. {row['device_id']:<10} total={row['total_three_segment_ms']:>7} "
              f"q={row['queue_ms']:>7} c={row['compute_ms']:>6} comm={row['comm_ms']:>7}")
    print("-" * 72)
    print("显存边界标记：")
    for marker in bundle["memory_markers"]:
        print(f"  - {marker['model_id']} @ {marker['over_time_ms']}ms "
              f"{marker['boundary']} peak={marker['peak_mb']} quota={marker['quota_mb']} "
              f"overage={marker['overage_mb']:+d}MB evidence={marker['evidence_ref']}")
    print("通信突增热点：")
    for hot in bundle["comm_hotspots"]:
        print(f"  - {hot['window_id']} ratio={hot['ratio']} "
              f"({hot['prev_traffic_mb']}->{hot['traffic_mb']}MB) "
              f"models={','.join(hot['associated_model_ids'])}")
    print("-" * 72)
    print("建议：")
    for rec in bundle["recommendations"]:
        target = f" -> {rec['target_device_id']}" if rec.get("target_device_id") else ""
        pct = f" 配额-{rec['suggested_reduction_pct']}%" if rec.get("suggested_reduction_pct") else ""
        print(f"  [{rec['rec_seq']:>2}] {rec['rec_id']} {rec['action']} "
              f"{rec['subject_id']}{target}{pct}")
    cov = bundle["coverage"]
    print("-" * 72)
    print(f"覆盖核对：complete={cov['complete']}  遗漏模型={cov['missing_model_ids']}  "
          f"遗漏设备={cov['missing_device_ids']}")
    print(f"摘要校验值：{rc['first_checksum']}")
    print(f"重载逐字节一致：{rc['canonical_bytes_identical']} "
          f"(checksum_match={rc['checksum_match']})")
    print("-" * 72)
    print(f"SQLite 数据库：{result['db_path']}")
    print(f"报告目录：{result['out_dir']}")
    print(f"  - attribution_report.md / attribution_report.json")
    print(f"  - canonical_bundle.json / summary_checksum.txt")
    print(f"  - reload_verification.json / canonical_bundle.reloaded.json")
    print(f"  - seed_dataset.json（固定种子输入快照）")
    print("回查示例：python3 main.py request REQ-000001；python3 main.py model MODEL-BETA")


def cmd_run(args: argparse.Namespace) -> int:
    result = run_pipeline(seed=args.seed, db_path=args.db, out_dir=args.out)
    _print_run_summary(result)
    rc = result["reload_check"]
    if not result["bundle"]["coverage"]["complete"] or not rc["canonical_bytes_identical"]:
        print("ERROR: 覆盖核对或重载一致性校验未通过。", file=sys.stderr)
        return 2
    return 0


def cmd_selftest(_args: argparse.Namespace) -> int:
    import selftest
    return selftest.main()


def cmd_request(args: argparse.Namespace) -> int:
    detail = storage.get_request_detail(args.db, args.request_id)
    if detail is None:
        print(f"未找到请求标识：{args.request_id}（db={args.db}）", file=sys.stderr)
        return 1
    print(json.dumps(detail, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_model(args: argparse.Namespace) -> int:
    detail = storage.get_model_detail(args.db, args.model_id)
    if detail is None:
        print(f"未找到模型标识：{args.model_id}（db={args.db}）", file=sys.stderr)
        return 1
    print(json.dumps(detail, ensure_ascii=False, indent=2, default=str))
    return 0


def cmd_checksum(args: argparse.Namespace) -> int:
    bundle = storage.load_bundle(args.db)
    print(canonical_checksum(bundle))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py", description="共享 GPU 分子性质预测归因内核（Python 标准库）")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="生成固定种子数据并执行归因、持久化与重载校验")
    p_run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_run.add_argument("--db", default=str(DEFAULT_DB))
    p_run.add_argument("--out", default=str(DEFAULT_OUT))
    p_run.set_defaults(func=cmd_run)

    p_selftest = sub.add_parser("selftest", help="运行人工构造真值验收测试")
    p_selftest.set_defaults(func=cmd_selftest)

    p_request = sub.add_parser("request", help="按请求标识回查区间分解与证据行")
    p_request.add_argument("request_id")
    p_request.add_argument("--db", default=str(DEFAULT_DB))
    p_request.set_defaults(func=cmd_request)

    p_model = sub.add_parser("model", help="按模型标识回查区间分解与证据行")
    p_model.add_argument("model_id")
    p_model.add_argument("--db", default=str(DEFAULT_DB))
    p_model.set_defaults(func=cmd_model)

    p_checksum = sub.add_parser("checksum", help="从 SQLite 重载结果束并输出摘要校验值")
    p_checksum.add_argument("--db", default=str(DEFAULT_DB))
    p_checksum.set_defaults(func=cmd_checksum)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        return cmd_run(argparse.Namespace(seed=DEFAULT_SEED, db=str(DEFAULT_DB), out=str(DEFAULT_OUT)))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
