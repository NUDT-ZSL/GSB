"""Command-line entry points for local search, reports, and the workbench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .analysis import budget_scan, repeatability_check
from .engine import MAX_BUDGET, SearchConfig, run_search
from .models import InputError, load_game
from .report import build_report, write_json


def _add_search_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("game", help="棋局 JSON 文件")
    parser.add_argument("--budget", type=int, default=256, help="总模拟预算")
    parser.add_argument("--max-children", type=int, default=4, help="单节点扩展上限")
    parser.add_argument("--seed", type=int, default=20261201, help="固定随机种子")
    parser.add_argument("--c-puct", type=float, default=1.35, help="探索常数")
    parser.add_argument(
        "--noise", type=float, default=0.06, help="确定性模拟噪声幅度"
    )


def _print_ranking(result: dict) -> None:
    print(f"棋局: {result['game']['game_id']}  {result['game']['title']}")
    config = result["config"]
    print(
        f"预算: {config['budget']}  完成: "
        f"{result['summary']['completed_simulations']}  "
        f"扩展上限: {config['max_children']}  种子: {config['seed']}"
    )
    print("-" * 82)
    print(
        f"{'排名':<4} {'着法':<12} {'访问':>6} {'胜率':>9} "
        f"{'先验':>8} {'综合':>9}  状态"
    )
    for item in result["ranking"]:
        win_rate = "-" if item["win_rate"] is None else f"{item['win_rate']:.5f}"
        print(
            f"{item['rank']:<4} {item['move']:<12} {item['visits']:>6} "
            f"{win_rate:>9} {item['prior']:>8.4f} "
            f"{item['composite_score']:>9.5f}  {item['status_text']}"
        )
    print("-" * 82)
    evidence = result["recommendation_evidence"]
    print(evidence["summary"])
    pv = result["main_variation"]
    line = " -> ".join(
        f"{step['move']}[{step['visits']}, {step['win_rate']:.3f}]"
        if step["win_rate"] is not None
        else f"{step['move']}[0]"
        for step in pv["steps"]
    )
    print(f"主要变例: {line or '(空)'}  停止原因: {pv['stop_reason']}")
    print(
        f"账目: {result['ledger']['completion_equation']}；"
        f"平局裁决 {result['ledger']['tie_break_events']} 次，"
        f"扩展截断 {result['ledger']['truncated_expansions']} 次，"
        f"预算不足分支 {result['ledger']['budget_insufficient_branches']} 个"
    )


def command_search(args: argparse.Namespace) -> int:
    game = load_game(args.game)
    config = SearchConfig(
        budget=args.budget,
        max_children=args.max_children,
        seed=args.seed,
        c_puct=args.c_puct,
        rollout_noise=args.noise,
    )
    result = run_search(game, config)
    _print_ranking(result)
    if args.out:
        output = write_json(args.out, result)
        print(f"搜索结果已写入: {output}")
    return 0


def _parse_budgets(value: str) -> list[int]:
    budgets: list[int] = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        budget = int(part)
        if not 0 <= budget <= MAX_BUDGET:
            raise argparse.ArgumentTypeError(
                f"预算 {budget} 超出 [0, {MAX_BUDGET}]"
            )
        budgets.append(budget)
    if not budgets:
        raise argparse.ArgumentTypeError("至少提供一个预算")
    return sorted(set(budgets))


def command_report(args: argparse.Namespace) -> int:
    game = load_game(args.game)
    config = SearchConfig(
        budget=args.budget,
        max_children=args.max_children,
        seed=args.seed,
        c_puct=args.c_puct,
        rollout_noise=args.noise,
    )
    result = run_search(game, config)
    repeatability = repeatability_check(game, config, repeats=args.repeats)
    scan = budget_scan(game, config, args.budgets, refine=args.refine)
    analysis = {"repeatability": repeatability, "budget_scan": scan}
    report = build_report(game, result, review_analysis=analysis)
    output = write_json(args.report_out, report)
    _print_ranking(result)
    print(
        f"固定种子重复: {'逐位一致' if repeatability['strict_bitwise_equal'] else '不一致'}"
        f"；预算阈值变化 {len(scan['transitions'])} 处"
    )
    print(f"评估报告已写入: {output}")
    return 0


def command_validate(args: argparse.Namespace) -> int:
    game = load_game(args.game)
    print(
        json.dumps(
            {
                "ok": True,
                "game_id": game.game_id,
                "title": game.title,
                "candidate_count": len(game.candidates),
                "candidate_priors": {
                    candidate.move: round(candidate.prior, 12)
                    for candidate in game.candidates
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def command_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(host=args.host, port=args.port, samples_dir=args.samples_dir)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcts-review",
        description="本地可复盘的确定性 MCTS 工作台",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    search_parser = subparsers.add_parser("search", help="执行一次搜索并输出证据")
    _add_search_arguments(search_parser)
    search_parser.add_argument("--out", help="将完整搜索结果写入 JSON")
    search_parser.set_defaults(func=command_search)

    report_parser = subparsers.add_parser(
        "report", help="执行搜索、重复性/预算分析并写评估报告"
    )
    _add_search_arguments(report_parser)
    report_parser.add_argument(
        "--budgets",
        type=_parse_budgets,
        default=_parse_budgets("16,32,64,128,256"),
        help="逗号分隔预算，例如 16,32,64,128,256",
    )
    report_parser.add_argument("--repeats", type=int, default=3, help="重复搜索次数")
    report_parser.add_argument(
        "--refine",
        action="store_true",
        help="预算跨度≤512时逐单位扫描，给出精确阈值",
    )
    report_parser.add_argument(
        "--report-out",
        default="artifacts/search-report.json",
        help="报告输出路径",
    )
    report_parser.set_defaults(func=command_report)

    validate_parser = subparsers.add_parser("validate", help="校验棋局输入")
    validate_parser.add_argument("game", help="棋局 JSON 文件")
    validate_parser.set_defaults(func=command_validate)

    serve_parser = subparsers.add_parser("serve", help="启动本地交互式工作台")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument(
        "--samples-dir",
        default=str(Path(__file__).resolve().parent.parent / "samples"),
        help="样本 JSON 目录",
    )
    serve_parser.set_defaults(func=command_serve)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (InputError, ValueError, RuntimeError, BrokenPipeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
