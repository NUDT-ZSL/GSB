# 命令行入口：init-rules / generate / review / diff / verify。
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

from . import generator, store
from .pipeline import review_solution
from .rules import load_rule_tables, write_default_rules


def _cmd_init_rules(args: argparse.Namespace) -> int:
    write_default_rules(args.dir)
    print(f"规则表已写入 {args.dir}")
    return 0


def _parse_inject(pairs: list[str]) -> dict[int, list[str]]:
    inject: dict[int, list[str]] = {}
    for pair in pairs:
        kind, _, idx = pair.partition(":")
        if not idx:
            raise SystemExit(f"--inject 参数格式应为 kind:index，收到 {pair}")
        inject.setdefault(int(idx), []).append(kind)
    return inject


def _cmd_generate(args: argparse.Namespace) -> int:
    inject = _parse_inject(args.inject or [])
    samples = generator.generate_samples(args.seed, args.count, inject)
    generator.write_samples(samples, args.out)
    print(f"已生成 {len(samples)} 份样本（种子 {args.seed}）→ {args.out}")
    for sample in samples:
        tag = ",".join(sample.mutations) if sample.mutations else "clean"
        print(f"  {sample.solution_id} [{sample.kind}] {tag}")
    return 0


def _load_sample(samples_dir: str, solution_id: str) -> tuple[str, str, dict | None]:
    base = os.path.join(samples_dir, solution_id)
    with open(base + ".problem.txt", "r", encoding="utf-8") as fh:
        problem = fh.read()
    with open(base + ".solution.txt", "r", encoding="utf-8") as fh:
        solution = fh.read()
    truth = None
    if os.path.exists(base + ".truth.json"):
        with open(base + ".truth.json", "r", encoding="utf-8") as fh:
            truth = json.load(fh)
    return problem, solution, truth


def _sample_ids(samples_dir: str) -> list[str]:
    ids = []
    for path in sorted(glob.glob(os.path.join(samples_dir, "*.solution.txt"))):
        ids.append(os.path.basename(path)[: -len(".solution.txt")])
    return ids


def _cmd_review(args: argparse.Namespace) -> int:
    rules = load_rule_tables(args.rules)
    ids = [args.solution] if args.solution else _sample_ids(args.samples)
    if not ids:
        print("样本目录中没有解答样本", file=sys.stderr)
        return 1
    for solution_id in ids:
        problem, solution, _ = _load_sample(args.samples, solution_id)
        result = review_solution(problem, solution, rules)
        round_no = store.save_record(args.store, solution_id, result)
        n_conflicts = len(result["conflicts"])
        n_reviews = len(result["review_items"])
        print(f"{solution_id} 第{round_no}轮：步骤 {len(result['step_events'])} 个，"
              f"冲突 {n_conflicts} 条，复核 {n_reviews} 条")
        for conflict in result["conflicts"]:
            print(f"  [冲突] 步骤{conflict['step_index']} {conflict['category']}: {conflict['detail']}")
        for item in result["review_items"]:
            print(f"  [复核] {item['item_id']} 步骤{item['step_index']} "
                  f"{item['reason_code']}: {item['detail']}")
    return 0


def _cmd_diff(args: argparse.Namespace) -> int:
    report = store.diff_rounds(args.store, args.solution)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if "error" not in report else 1


def _event_key(event: dict) -> tuple:
    return (event["step_index"], event["step_type"], tuple(event["referenced_steps"]))


def _conflict_key(conflict: dict) -> tuple:
    return (conflict["step_index"], conflict["category"], conflict.get("rule_id", ""))


def _review_key(item: dict) -> tuple:
    return (item["step_index"], item["reason_code"])


def _cmd_verify(args: argparse.Namespace) -> int:
    rules = load_rule_tables(args.rules)
    ids = _sample_ids(args.samples)
    if not ids:
        print("样本目录中没有解答样本", file=sys.stderr)
        return 1
    total = 0
    failed = 0
    for solution_id in ids:
        problem, solution, truth_doc = _load_sample(args.samples, solution_id)
        if truth_doc is None:
            continue
        total += 1
        result = review_solution(problem, solution, rules)
        truth = truth_doc["truth"]
        got_events = sorted(_event_key(e) for e in result["step_events"])
        want_events = sorted(
            (e["step_index"], e["step_type"], tuple(e["referenced_steps"]))
            for e in truth["step_events"]
        )
        got_conflicts = sorted(_conflict_key(c) for c in result["conflicts"])
        want_conflicts = sorted(
            (c["step_index"], c["category"], c.get("rule_id", ""))
            for c in truth["conflicts"]
        )
        got_reviews = sorted(_review_key(i) for i in result["review_items"])
        want_reviews = sorted(
            (i["step_index"], i["reason_code"]) for i in truth["review_items"]
        )
        problems = []
        if got_events != want_events:
            problems.append(f"步骤事件不一致: got={got_events} want={want_events}")
        if got_conflicts != want_conflicts:
            problems.append(f"冲突不一致: got={got_conflicts} want={want_conflicts}")
        if got_reviews != want_reviews:
            problems.append(f"复核项不一致: got={got_reviews} want={want_reviews}")
        if problems:
            failed += 1
            print(f"[FAIL] {solution_id}")
            for p in problems:
                print(f"  {p}")
        else:
            print(f"[OK]   {solution_id}")
    print(f"核对完成：{total - failed}/{total} 份样本与真值一致")
    return 1 if failed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="solution-reviewer", description="数学解答复核工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init-rules", help="写入默认规则表")
    p.add_argument("--dir", default="rules")
    p.set_defaults(func=_cmd_init_rules)

    p = sub.add_parser("generate", help="生成确定性样本与真值")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--count", type=int, default=6)
    p.add_argument("--out", default="samples")
    p.add_argument("--inject", action="append",
                   help="注入退化样本，格式 kind:index（0基），可多次给出；"
                        f"kind ∈ {generator.MUTATION_KINDS}")
    p.set_defaults(func=_cmd_generate)

    p = sub.add_parser("review", help="审阅样本并持久化记录")
    p.add_argument("--samples", default="samples")
    p.add_argument("--store", default="data/store")
    p.add_argument("--rules", default="rules")
    p.add_argument("--solution", default=None)
    p.set_defaults(func=_cmd_review)

    p = sub.add_parser("diff", help="对照同一解答最近两轮记录")
    p.add_argument("--store", default="data/store")
    p.add_argument("--solution", required=True)
    p.set_defaults(func=_cmd_diff)

    p = sub.add_parser("verify", help="按真值核对事件抽取与冲突判定")
    p.add_argument("--samples", default="samples")
    p.add_argument("--rules", default="rules")
    p.set_defaults(func=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
