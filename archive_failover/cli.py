from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path
from typing import Any

from . import reporting
from .common import DEFAULT_DB_PATH, ArchiveFailoverError
from .planning import build_analysis
from .storage import get_run, list_runs, record_interaction, save_run
from .validation import load_bundle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 run_demo.py",
        description="公共档案馆三区检索故障切换容量核对交互演示（仅标准库）",
    )
    parser.add_argument("--scenario", "-s", help="故障情境 JSON 文件路径")
    parser.add_argument("--capacity", "-c", help="可选：覆盖情境引用的容量档案 JSON")
    parser.add_argument("--policy", "-p", help="可选：覆盖情境引用的决策阈值 JSON")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="SQLite 落盘路径")
    parser.add_argument("--safe-water", type=float, default=None, help="临时覆盖安全水位，例如 0.90")
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="加载并核算一次，输出完整报告后退出（适合验收脚本）",
    )
    parser.add_argument("--report-json", help="把本次最新核算结果写入指定 JSON 文件")
    parser.add_argument("--history", action="store_true", help="查询 SQLite 中的历史运行")
    parser.add_argument("--run-id", help="配合 --history 查询单个运行的完整记录")
    parser.add_argument("--event-key", help="配合 --history 按事件键过滤")
    parser.add_argument("--limit", type=int, default=10, help="历史列表条数")
    return parser


def _ask(prompt: str, default: str | None = None) -> str | None:
    try:
        answer = input(prompt)
    except EOFError:
        return None
    answer = answer.strip()
    if not answer and default is not None:
        return default
    return answer


def _write_report_json(result: dict[str, Any], report_path: str) -> None:
    Path(report_path).parent.mkdir(parents=True, exist_ok=True)
    Path(report_path).write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False, default=str),
        encoding="utf-8",
    )


def _cmd_history(args: argparse.Namespace) -> int:
    if args.run_id:
        run = get_run(args.db, args.run_id)
        if run is None:
            print(f"未找到运行记录: {args.run_id}")
            return 1
        print(json.dumps(run, ensure_ascii=False, indent=2, default=str))
        return 0

    rows = list_runs(args.db, event_key=args.event_key, limit=args.limit)
    if not rows:
        print(f"SQLite 中暂无运行记录: {args.db}")
        return 0
    print(f"最近 {len(rows)} 条运行记录（数据库：{args.db}）")
    for row in rows:
        comparison = row.get("comparison") or {}
        print(
            f"{row['created_at']} | {row['run_id']} | {row['scenario_id']} | "
            f"status={row['run_status']} | recommendation={row['recommendation_code']} | "
            f"repeat={comparison.get('status')} | prev={comparison.get('previous_run_id') or '-'}"
        )
    print("\n使用 --run-id <RUN_ID> 可查看完整决策、方案中间值与分步核对记录。")
    return 0


def _evaluate(
    bundle: dict[str, Any],
    args: argparse.Namespace,
    session_id: str,
    safe_water: float | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = build_analysis(bundle, safe_water)
    saved = save_run(args.db, result, session_id=session_id)
    if args.report_json:
        _write_report_json(result, args.report_json)
    return result, saved


def _print_initial_report(result: dict[str, Any], saved: dict[str, Any], db_path: str) -> None:
    if result.get("status") != "ok":
        reporting.print_rejection(result)
        reporting.print_run_saved(saved, db_path)
        return
    reporting.print_capacity_and_estimates(result)
    reporting.print_baseline(result)
    reporting.print_plan_comparison(result)
    reporting.print_recommendation(result)
    reporting.print_run_saved(saved, db_path)


def _show_history(db_path: str, limit: int = 10) -> None:
    rows = list_runs(db_path, limit=limit)
    if not rows:
        print("暂无历史记录。")
        return
    print(f"\n最近 {len(rows)} 条运行记录：")
    for row in rows:
        comparison = row.get("comparison") or {}
        print(
            f"  {row['run_id']} | {row['scenario_id']} | "
            f"rec={row['recommendation_code']} | repeat={comparison.get('status')}"
        )


def _interactive_loop(
    bundle: dict[str, Any], args: argparse.Namespace, session_id: str
) -> int:
    current_result, current_saved = _evaluate(bundle, args, session_id, args.safe_water)
    _print_initial_report(current_result, current_saved, args.db)

    if current_result.get("status") != "ok":
        print("\n不可用事件不提供切换菜单；可检查 JSON 后重新运行。")
        return 0

    if args.non_interactive:
        reporting.print_checklist(current_result)
        record_interaction(
            args.db, current_saved["run_id"], "non_interactive_adopt_recommendation", "true"
        )
        print(f"\n非交互模式完成，完整记录已写入 {args.db}；run_id={current_saved['run_id']}")
        return 0

    while True:
        print("\n请选择下一步：")
        print("  1) 采纳当前推荐并查看分步切换核对表（默认）")
        print("  2) 临时调整安全水位后重新核算并查看结论翻转")
        print("  3) 再次查看四类方案完整核算")
        print("  4) 查看最近 SQLite 历史决策")
        print("  5) 结束演示")
        choice = _ask("输入选项 [1]: ", "1")
        if choice is None:
            print("\n检测到输入结束，演示退出。")
            break
        choice = choice.lower()

        if choice in {"1", "y", "yes", "adopt"}:
            record_interaction(
                args.db, current_saved["run_id"], "adopt_recommendation", "yes"
            )
            reporting.print_checklist(current_result)
            print(
                f"\n已采纳 {current_result['recommendation']['selected_plan_code']}；"
                f"交互选择已追加到 {args.db}，run_id={current_saved['run_id']}"
            )
            print("可选择菜单 2 做安全水位敏感性核对，或选择 5 退出。")
            continue

        if choice == "2":
            current_water = current_result["policy"]["safe_load_ratio"]
            raw_value = _ask(
                f"请输入新的安全水位（当前 {current_water:.2f}，允许 (0,2]；输入 q 取消）: ",
            )
            if raw_value is None or raw_value.lower() in {"q", "quit", "cancel", "取消"}:
                print("已取消水位调整。")
                continue
            try:
                new_water = float(raw_value)
            except ValueError:
                print("水位必须是数字，请重新选择菜单 2。")
                continue
            if not 0 < new_water <= 2:
                print("水位必须位于 (0, 2] 区间，请重新选择菜单 2。")
                continue

            old_result = current_result
            try:
                new_result, new_saved = _evaluate(
                    bundle, args, session_id, new_water
                )
            except (ArchiveFailoverError, ValueError) as exc:
                print(f"重新核算失败：{exc}")
                continue

            reporting.print_flip_report(old_result, new_result)
            reporting.print_baseline(new_result)
            reporting.print_plan_comparison(new_result)
            reporting.print_recommendation(new_result)
            reporting.print_run_saved(new_saved, args.db)
            current_result = new_result
            current_saved = new_saved
            continue

        if choice == "3":
            reporting.print_plan_comparison(current_result)
            continue

        if choice == "4":
            _show_history(args.db, args.limit)
            continue

        if choice in {"5", "q", "quit", "exit"}:
            print("演示结束。所有核算记录均已按运行标识保存在 SQLite。")
            break

        print("无法识别的选项，请输入 1-5。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.history:
        return _cmd_history(args)

    if not args.scenario:
        parser.error("交互演示需要通过 --scenario/-s 指定故障情境 JSON 文件")

    session_id = f"cli-{uuid.uuid4().hex[:12]}"
    try:
        bundle = load_bundle(args.scenario, args.capacity, args.policy)
        return _interactive_loop(bundle, args, session_id)
    except (ArchiveFailoverError, ValueError, OSError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
