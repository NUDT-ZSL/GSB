"""Command line interface for the offline terminology archive tool."""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

from .pipeline import run_process
from .resources import DEFAULT_DATA_DIR
from .storage import connect, database_stats, list_confirmations, list_reviews, confirm_review


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mortise_archive",
        description="离线解析榫卯工序记录，完成分词、依存、义项消歧、归档与复核持久化。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    process_parser = subparsers.add_parser("process", help="处理指定记录目录并生成全部归档产物")
    process_parser.add_argument("record_dir", help="工序记录 TXT 所在目录，例如 data/records")
    process_parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="JSON/词典数据目录")
    process_parser.add_argument("--output-dir", default="output", help="报告与归档输出目录（默认 ./output）")
    process_parser.add_argument("--db", default="mortise_archive.db", help="SQLite 数据库路径（默认当前目录）")
    process_parser.add_argument(
        "--gap-threshold",
        type=float,
        default=1.0,
        help="多义项得分差低于该阈值时进入低置信复核（默认 1.0）",
    )
    process_parser.add_argument("--json", action="store_true", help="输出机器可读摘要 JSON")

    confirm_parser = subparsers.add_parser("confirm", help="确认一条复核项的正确义项并写入留痕")
    confirm_parser.add_argument("review_uid", help="review_queue 中的 review_uid（也可使用 occurrence_uid）")
    confirm_parser.add_argument("--sense", required=True, help="教师确认的义项编号，例如 pao-prep-flat")
    confirm_parser.add_argument("--db", default="mortise_archive.db", help="SQLite 数据库路径")
    confirm_parser.add_argument("--by", default="teacher", help="确认教师标识")
    confirm_parser.add_argument("--note", default=None, help="确认备注")
    confirm_parser.add_argument("--json", action="store_true", help="输出 JSON")

    reviews_parser = subparsers.add_parser("reviews", help="列出 SQLite 中的复核清单")
    reviews_parser.add_argument("--db", default="mortise_archive.db")
    reviews_parser.add_argument("--status", default="open", choices=["open", "confirmed", "all"])
    reviews_parser.add_argument("--json", action="store_true")

    confirmations_parser = subparsers.add_parser("confirmations", help="列出每次教师确认的操作留痕")
    confirmations_parser.add_argument("--db", default="mortise_archive.db")
    confirmations_parser.add_argument("--json", action="store_true")

    stats_parser = subparsers.add_parser("stats", help="查看数据库与最近一次质量统计")
    stats_parser.add_argument("--db", default="mortise_archive.db")
    stats_parser.add_argument("--output-dir", default="output")
    stats_parser.add_argument("--json", action="store_true")

    search_parser = subparsers.add_parser("search", help="检索 SQLite 中的有序归档步骤")
    search_parser.add_argument("--db", default="mortise_archive.db")
    search_parser.add_argument("--term", help="术语名，例如 刨")
    search_parser.add_argument("--matched-text", help="匹配原文片段，例如 刨平")
    search_parser.add_argument("--process", help="工序名，例如 备料/成型")
    search_parser.add_argument("--sense", help="义项编号，例如 pao-prep-flat")
    search_parser.add_argument("--record", help="记录编号，例如 ZM-2026-001")
    search_parser.add_argument("--decision-source", choices=["rule_score", "teacher_confirmed"], help="决策来源")
    search_parser.add_argument("--limit", type=int, default=100)
    search_parser.add_argument("--json", action="store_true")

    return parser


def _print_json(payload: dict | list) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _process_command(args: argparse.Namespace) -> int:
    result = run_process(
        record_dir=args.record_dir,
        data_dir=args.data_dir,
        output_dir=args.output_dir,
        db_path=args.db,
        gap_threshold=args.gap_threshold,
    )
    evaluation = result["evaluation"]
    rule_stats = evaluation["rule_based"]
    correction = evaluation["low_confidence_annotation_correction"]

    if args.json:
        _print_json(
            {
                key: value
                for key, value in result.items()
                if key not in {"evaluation", "archive", "open_reviews"}
            }
        )
        return 0

    print("榫卯工序归档处理完成")
    print(f"- 运行编号: {result['run_id']}")
    print(f"- 记录数: {result['record_count']}；术语候选: {result['candidate_count']}")
    print(f"- 归档步骤: {result['archive_step_count']}；当前待复核: {result['open_review_count']}（原始低置信 {result['review_count']}）")
    print(f"- 依赖校验错误: {len(result['dependency_errors'])}")
    print(f"- 输出目录: {Path(args.output_dir).resolve()}")
    print(f"- SQLite: {result['db_path']}")
    print(
        "- 人工样本: "
        f"总数 {evaluation['sample_total']}，规则自动判定 {rule_stats['decided_samples']} 条，"
        f"正确 {rule_stats['correct_samples']} 条，选择准确率 {_percent(rule_stats['selection_accuracy'])}，"
        f"误选 {rule_stats['wrong_samples']} 条"
    )
    print(
        "- 低置信样本纠正: "
        f"{correction['corrected_by_annotations']}/{correction['annotated_low_confidence_items']}，"
        f"纠正比例 {_percent(correction['correction_rate'])}"
    )
    if result["open_reviews"]:
        print("- 待复核 UID（可用 confirm 命令确认）:")
        for review in result["open_reviews"][:10]:
            gap = review.get("score_gap")
            gap_text = "缺失" if gap is None else str(gap)
            print(
                f"  * {review['review_uid']} | {review['record_id']} S{review['sentence_index']} "
                f"| {review['term']}「{review['matched_text']}」| 差距 {gap_text}"
            )
        if len(result["open_reviews"]) > 10:
            print(f"  ... 其余 {len(result['open_reviews']) - 10} 条见 review_queue.csv/json")
    print("- 后续确认示例: python3 mortise_archive.py confirm <review_uid> --sense <sense_id>")
    return 0


def _percent(value: float | None) -> str:
    return "N/A" if value is None else f"{value * 100:.1f}%"


def _confirm_command(args: argparse.Namespace) -> int:
    connection = connect(args.db)
    try:
        confirmation = confirm_review(
            connection,
            review_uid=args.review_uid,
            sense_id=args.sense,
            confirmed_by=args.by,
            note=args.note,
        )
    except (KeyError, ValueError) as error:
        print(f"确认失败: {error}", file=sys.stderr)
        return 2
    finally:
        connection.close()
    if args.json:
        _print_json(confirmation)
    else:
        print(
            f"已确认 {confirmation['term']} -> {confirmation['sense_id']}；"
            f"留痕编号 {confirmation['confirmation_id']}；下次 process 将沿用。"
        )
    return 0


def _reviews_command(args: argparse.Namespace) -> int:
    connection = connect(args.db)
    try:
        reviews = list_reviews(connection, args.status)
    finally:
        connection.close()
    if args.json:
        _print_json(reviews)
        return 0
    print(f"复核清单（status={args.status}）：{len(reviews)} 条")
    for item in reviews:
        gap = item.get("score_gap")
        gap_text = "缺失" if gap is None else str(gap)
        print(
            f"- {item['review_uid']} | {item['record_id']} S{item['sentence_index']} | "
            f"{item['term']}「{item['matched_text']}」| 工序={item.get('process_name') or '未归属'} | "
            f"差距={gap_text} | 状态={item['status']}"
        )
    return 0


def _confirmations_command(args: argparse.Namespace) -> int:
    connection = connect(args.db)
    try:
        entries = list_confirmations(connection)
    finally:
        connection.close()
    if args.json:
        _print_json(entries)
        return 0
    print(f"确认留痕：{len(entries)} 条")
    for entry in entries:
        print(
            f"- #{entry['confirmation_id']} {entry['created_at']} {entry['confirmed_by']} "
            f"{entry['term']} -> {entry['sense_id']}（review={entry['review_uid']}）"
        )
    return 0


def _stats_command(args: argparse.Namespace) -> int:
    connection = connect(args.db)
    try:
        stats = database_stats(connection)
    finally:
        connection.close()
    quality_path = Path(args.output_dir) / "quality_stats.json"
    quality = None
    if quality_path.exists():
        quality = json.loads(quality_path.read_text(encoding="utf-8"))
    payload = {"database": stats, "latest_quality": quality}
    if args.json:
        _print_json(payload)
        return 0
    print("SQLite 统计")
    for key, value in stats.items():
        print(f"- {key}: {value}")
    if quality:
        print("最近质量统计")
        print(f"- 规则选择准确率: {_percent(quality['rule_based']['selection_accuracy'])}")
        print(
            f"- 低置信标注纠正率: {_percent(quality['low_confidence_annotation_correction']['correction_rate'])}"
        )
        print(f"- 误选术语数: {len(quality['wrong_selections'])}")
    else:
        print(f"未找到质量文件: {quality_path}")
    return 0


def _search_command(args: argparse.Namespace) -> int:
    connection = connect(args.db)
    try:
        clauses = []
        params: list[str | int] = []
        if args.term:
            clauses.append("term = ?")
            params.append(args.term)
        if args.matched_text:
            clauses.append("matched_text LIKE ?")
            params.append(f"%{args.matched_text}%")
        if args.process:
            clauses.append("process_name = ?")
            params.append(args.process)
        if args.sense:
            clauses.append("sense_id = ?")
            params.append(args.sense)
        if args.record:
            clauses.append("record_id = ?")
            params.append(args.record)
        if args.decision_source:
            clauses.append("decision_source = ?")
            params.append(args.decision_source)
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        limit = -1 if args.limit <= 0 else args.limit
        rows = connection.execute(
            f"""
            SELECT step_id, occurrence_uid, record_id, sequence, process_id, process_name,
                   term_id, term, matched_text, sense_id, sense_label, decision_source,
                   sentence_index, start_offset, end_offset, original_sentence, backfilled_sentence
            FROM archive_steps{where_sql}
            ORDER BY record_id, sequence, sentence_index, start_offset
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
        results = [dict(row) for row in rows]
    finally:
        connection.close()

    if args.json:
        _print_json({"count": len(results), "steps": results})
        return 0
    print(f"归档检索结果：{len(results)} 步")
    for step in results:
        print(
            f"- {step['record_id']}#{step['sequence']:02d} [{step['process_name']}] "
            f"{step['term']}「{step['matched_text']}」-> {step['sense_id']}（{step['sense_label']}）"
            f" [{step['decision_source']}]"
        )
        print(f"  原文: {step['original_sentence']}")
        print(f"  回填: {step['backfilled_sentence']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "process":
        return _process_command(args)
    if args.command == "confirm":
        return _confirm_command(args)
    if args.command == "reviews":
        return _reviews_command(args)
    if args.command == "confirmations":
        return _confirmations_command(args)
    if args.command == "stats":
        return _stats_command(args)
    if args.command == "search":
        return _search_command(args)
    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
