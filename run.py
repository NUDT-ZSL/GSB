#!/usr/bin/env python3
"""渡轮靠泊组件启用顺序诊断系统 —— 程序入口（仅标准库）。

用法：
    python3 run.py                 # 在当前仓库执行一轮完整流水线
    python3 run.py run --seed 20261205 --root .
    python3 run.py verify          # 两次隔离运行比对产物哈希 + 同根两轮版本差异 + 验收测试
    python3 run.py test            # 运行 unittest 验收测试
"""

import argparse
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from ferrydiag.model import CORE_ARTIFACTS, ENTITY_VIEW_DIR  # noqa: E402
from ferrydiag.pipeline import run_pipeline  # noqa: E402
from ferrydiag.generate import DEFAULT_SEED  # noqa: E402


def _print_summary(result):
    print("=" * 72)
    print(f"渡轮组件诊断流水线完成：轮次 {result['round_id']}（种子 {result['seed']}）")
    print("-" * 72)
    print(f"实体 {result['entity_count']} | 组件 {result['component_count']} | "
          f"依赖边 {result['edge_count']}（缺失前置 {result['missing_count']}，"
          f"循环 {result['cycle_count']}）")
    print(f"E_CONFLICT 裁决记录 {result['conflict_count']} 条 | "
          f"悬空来源链 {result['dangling_count']} 条")
    print(f"增量 vs 全量逐实体比对：{'一致' if result['compare_consistent'] else '不一致'}")
    if result["first_mismatch"]:
        print(f"首个差异：{json.dumps(result['first_mismatch'], ensure_ascii=False)}")
    if result["version_diff"]["status"] == "no_previous":
        print("版本比对：首轮，已建立本轮快照基准")
    else:
        print(f"版本比对：{result['version_diff']['previous_round']} -> "
              f"{result['round_id']}，序列变化实体："
              f"{result['changed_entities'] or '无（重复运行结果相同）'}")
    print("-" * 72)
    print(f"快照轮次目录：{result['round_dir']}")
    print(f"诊断报告：    {result['report_path']}")
    print(f"逐实体视图：  {result['entity_view_dir']}")
    print(f"样本文件：    {result['sample_path']}")
    print("=" * 72)


def cmd_run(args):
    result = run_pipeline(root=args.root or ROOT, seed=args.seed)
    _print_summary(result)
    return 0 if result["compare_consistent"] else 2


def _artifact_hashes(root, seed):
    root = Path(root)
    rounds = sorted((root / "snapshots" / "rounds").glob("round_*"))
    round_dir = rounds[-1]
    hashes = {}
    for rel in CORE_ARTIFACTS:
        hashes[rel] = hashlib.sha256((round_dir / rel).read_bytes()).hexdigest()
    view_dir = round_dir / ENTITY_VIEW_DIR
    for path in sorted(view_dir.glob("*.md")):
        hashes[f"{ENTITY_VIEW_DIR}/{path.name}"] = hashlib.sha256(
            path.read_bytes()
        ).hexdigest()
    sample_data = root / "data" / f"sample_seed_{seed}.json"
    if sample_data.exists():
        hashes["data/sample.json"] = hashlib.sha256(sample_data.read_bytes()).hexdigest()
    return hashes, round_dir


def cmd_verify(args):
    seed = args.seed
    failures = []

    with tempfile.TemporaryDirectory(prefix="ferry-verify-") as tmp:
        tmp = Path(tmp)
        root_a = tmp / "run_a"
        root_b = tmp / "run_b"
        print(f"[verify] 隔离运行 A：{root_a}")
        res_a = run_pipeline(root=root_a, seed=seed)
        print(f"[verify] 隔离运行 B：{root_b}")
        res_b = run_pipeline(root=root_b, seed=seed)

        hashes_a, _dir_a = _artifact_hashes(root_a, seed)
        hashes_b, _dir_b = _artifact_hashes(root_b, seed)
        if set(hashes_a) != set(hashes_b):
            failures.append(f"产物文件集合不一致: {set(hashes_a) ^ set(hashes_b)}")
        diffs = [rel for rel in sorted(set(hashes_a) & set(hashes_b))
                 if hashes_a[rel] != hashes_b[rel]]
        if diffs:
            failures.append(f"重复运行产物哈希不一致: {diffs}")
        else:
            print(f"[verify] 两次隔离运行的 {len(hashes_a)} 个核心产物哈希完全一致 ✅")

        if not res_a["compare_consistent"] or not res_b["compare_consistent"]:
            failures.append("增量重算与全量重算不一致")
        else:
            print("[verify] 增量重算与全量重算逐实体逐时刻一致 ✅")

        # 同一根目录连续两轮：版本差异应为“无实体序列变化”
        print("[verify] 同根目录执行第二轮，校验版本基准与变化识别 ...")
        res_c = run_pipeline(root=root_a, seed=seed)
        if res_c["round_id"] != "round_0002":
            failures.append(f"同根第二轮轮次号异常: {res_c['round_id']}")
        if res_c["version_diff"]["changed"] or res_c["changed_entities"]:
            failures.append(
                f"同种子重复运行不应出现序列变化，实际变化: {res_c['changed_entities']}"
            )
        else:
            print("[verify] 同种子第二轮相对第一轮：版本已识别但实体序列零变化 ✅")

        # 不同种子应产生不同样本（确认种子确实驱动生成）
        root_d = tmp / "run_d"
        res_d = run_pipeline(root=root_d, seed=seed + 1)
        if res_d["content_sha256"] == res_a["content_sha256"]:
            failures.append("不同种子产生了相同内容指纹")
        else:
            print("[verify] 不同种子产生不同样本与快照 ✅")

    print("[verify] 运行 unittest 验收测试 ...")
    test_result = _run_unittest()
    if not test_result.wasSuccessful():
        failures.append("验收测试未全部通过")

    if failures:
        print("\n[verify] 发现问题：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("\n[verify] 全部核对通过：重复运行结果相同、增量一致、验收测试通过。")
    return 0


def _run_unittest():
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern="test_*.py",
                            top_level_dir=str(ROOT))
    runner = unittest.TextTestRunner(verbosity=2)
    return runner.run(suite)


def cmd_test(args):
    result = _run_unittest()
    return 0 if result.wasSuccessful() else 1


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if not argv or argv[0] not in ("run", "verify", "test", "-h", "--help"):
        argv = ["run"] + list(argv)

    parser = argparse.ArgumentParser(
        prog="run.py",
        description="渡轮靠泊组件依赖/互斥/潮位诊断系统（纯标准库）",
    )
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="执行一轮完整流水线（默认）")
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--root", default=str(ROOT),
                            help="输出根目录，默认为程序所在仓库目录")
    run_parser.set_defaults(func=cmd_run)

    verify_parser = sub.add_parser("verify", help="重复运行哈希核对并运行验收测试")
    verify_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify_parser.set_defaults(func=cmd_verify)

    test_parser = sub.add_parser("test", help="运行 unittest 验收测试")
    test_parser.set_defaults(func=cmd_test)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
