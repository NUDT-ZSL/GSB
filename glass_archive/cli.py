from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .engine import Workbench, _source_key, make_report
from .storage import ArchiveStore
from .textutil import normalize_surface


ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def _default(path: str) -> str:
    return str(DATA / path)


def _add_analysis_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--records", default=_default("repair_records.jsonl"), help="修复记录文件")
    parser.add_argument("--drawings", default=_default("drawing_notes.jsonl"), help="图样说明文件")
    parser.add_argument("--dictionary", default=_default("abbreviations.json"), help="缩略语词典")
    parser.add_argument("--catalog", default=_default("glaze_catalog.json"), help="釉色与色片编号目录")
    parser.add_argument(
        "--annotations",
        default=_default("annotated_expansions.jsonl"),
        help="人工标注展开样本；不存在时自动跳过核对",
    )
    parser.add_argument("--db", default=_default("archive.sqlite3"), help="SQLite 决策库")
    parser.add_argument(
        "--record-id",
        "--record-ids",
        "--id",
        "-r",
        dest="record_ids",
        action="append",
        default=[],
        metavar="ID",
        help="只处理指定记录编号；可重复，也可用逗号分隔多个编号",
    )
    parser.add_argument(
        "--min-margin",
        "--threshold",
        "--min-score-gap",
        type=float,
        default=0.8,
        help="首选与次选得分差的最低置信阈值（默认 0.8）",
    )
    parser.add_argument(
        "--context-window",
        type=int,
        default=12,
        help="上下文词窗半径（词数，默认 12）",
    )
    parser.add_argument(
        "--no-auto-confirm",
        action="store_true",
        help="不把高置信结果自动写入已确认库，只输出结果",
    )
    parser.add_argument("--format", choices=("json", "text"), default="json")
    parser.add_argument("--output", help="把完整报告写入指定文件")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="archive_workbench.py",
        description="彩色玻璃修复档案缩略语展开、依据核对与规范化回填工作台",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    analyze = subparsers.add_parser(
        "analyze", aliases=["normalize", "process"], help="执行完整分析、回填及标注核对"
    )
    _add_analysis_arguments(analyze)

    validate = subparsers.add_parser(
        "validate", aliases=["check-annotations"], help="以人工标注样本核对选定展开式"
    )
    _add_analysis_arguments(validate)
    validate.set_defaults(annotations_required=True)

    confirm = subparsers.add_parser("confirm", help="人工确认低置信候选并写入 SQLite")
    confirm.add_argument("--db", default=_default("archive.sqlite3"))
    confirm.add_argument("--record-id", required=True)
    confirm.add_argument("--abbreviation", required=True, help="缩写写法或规范缩写")
    confirm.add_argument("--expansion", required=True, help="人工确认的规范全称")
    confirm.add_argument("--source", help="限定来源，如 repair 或 drawing")
    confirm.add_argument("--occurrence-index", type=int, help="限定该缩写在本来源中的出现序号")
    confirm.add_argument(
        "--all-occurrences",
        action="store_true",
        help="确认该记录中匹配的多个出现位置（默认只处理一个）",
    )

    queue = subparsers.add_parser("queue", help="查看低置信人工确认队列")
    queue.add_argument("--db", default=_default("archive.sqlite3"))
    queue.add_argument("--record-id")
    queue.add_argument("--format", choices=("json", "text"), default="json")
    queue.add_argument("--output")

    confirmations = subparsers.add_parser("confirmations", help="查看 SQLite 已确认展开式")
    confirmations.add_argument("--db", default=_default("archive.sqlite3"))
    confirmations.add_argument("--record-id")
    confirmations.add_argument("--format", choices=("json", "text"), default="json")
    confirmations.add_argument("--output")

    return parser


def _expand_record_ids(values: Sequence[str]) -> List[str]:
    result: List[str] = []
    for value in values:
        for part in str(value).replace("，", ",").split(","):
            part = part.strip()
            if part and part not in result:
                result.append(part)
    return result


def _run_analysis(args: argparse.Namespace) -> int:
    annotations_required = bool(getattr(args, "annotations_required", False))
    if annotations_required and (
        not args.annotations or not os.path.exists(args.annotations)
    ):
        print("错误：validate 需要存在的 --annotations 人工标注文件。", file=sys.stderr)
        return 2

    record_ids = _expand_record_ids(args.record_ids)
    workbench = Workbench(
        dictionary_path=args.dictionary,
        catalog_path=args.catalog,
        records_path=args.records,
        drawings_path=args.drawings,
        db_path=args.db,
        annotations_path=args.annotations if os.path.exists(args.annotations) else None,
        record_ids=record_ids,
        min_margin=args.min_margin,
        context_window=args.context_window,
        auto_confirm=not args.no_auto_confirm,
    )
    try:
        bundle = workbench.analyze()
        report = make_report(
            bundle,
            {
                "records": args.records,
                "drawings": args.drawings,
                "dictionary": args.dictionary,
                "catalog": args.catalog,
                "annotations": args.annotations if os.path.exists(args.annotations) else None,
                "record_ids": record_ids,
                "min_margin": args.min_margin,
                "context_window": args.context_window,
                "auto_confirm": not args.no_auto_confirm,
            },
            args.db,
        )
        _emit(report, args.format, args.output)
        return 0
    finally:
        workbench.close()


def _run_confirm(args: argparse.Namespace) -> int:
    store = ArchiveStore(args.db)
    try:
        abbreviation_norm = normalize_surface(args.abbreviation)
        source_key = _source_key(args.source) if args.source else None
        queue_items = store.list_low_confidence(args.record_id)
        matching = []
        for item in queue_items:
            if (
                normalize_surface(item["abbreviation_norm"]) != abbreviation_norm
                and normalize_surface(item["surface_form"]) != abbreviation_norm
            ):
                continue
            if source_key is not None and _source_key(item["source"]) != source_key:
                continue
            if (
                args.occurrence_index is not None
                and int(item["occurrence_index"]) != int(args.occurrence_index)
            ):
                continue
            matching.append(item)
        if not args.all_occurrences and args.occurrence_index is None and len(matching) > 1:
            matching = matching[:1]

        confirmations: List[Dict[str, Any]] = []
        if matching:
            for item in matching:
                evidence = item.get("evidence_json") or {}
                evidence["manual_confirmation"] = {
                    "confirmed_expansion": args.expansion,
                    "source": "archive_worker",
                }
                saved = store.save_confirmation(
                    item["record_id"],
                    item["source"],
                    item["abbreviation_norm"],
                    item["surface_form"],
                    int(item["occurrence_index"]),
                    item.get("context_signature", ""),
                    args.expansion,
                    normalize_compare_for_store(args.expansion),
                    "",
                    float(item.get("selected_score") or 0.0),
                    float(item.get("margin") or 0.0),
                    evidence,
                    origin="manual",
                    overwrite=True,
                )
                store.delete_low_confidence(
                    item["record_id"],
                    item["source"],
                    item["abbreviation_norm"],
                    int(item["occurrence_index"]),
                )
                confirmations.append(saved)
        else:
            occurrence = int(args.occurrence_index or 0)
            source = args.source or "repair"
            saved = store.save_confirmation(
                args.record_id,
                source,
                abbreviation_norm,
                args.abbreviation,
                occurrence,
                "",
                args.expansion,
                normalize_compare_for_store(args.expansion),
                "",
                0.0,
                0.0,
                {"manual_confirmation": {"confirmed_expansion": args.expansion}},
                origin="manual",
                overwrite=True,
            )
            confirmations.append(saved)
        print(json.dumps({"confirmed": confirmations}, ensure_ascii=False, indent=2))
        return 0
    finally:
        store.close()


def normalize_compare_for_store(value: str) -> str:
    from .textutil import normalize_compare

    return normalize_compare(value)


def _run_queue(args: argparse.Namespace) -> int:
    store = ArchiveStore(args.db)
    try:
        items = store.list_low_confidence(args.record_id)
    finally:
        store.close()
    payload = {
        "count": len(items),
        "items": [
            {
                "record_id": item["record_id"],
                "source": item["source"],
                "abbreviation": item["abbreviation_norm"],
                "surface_form": item["surface_form"],
                "occurrence_index": item["occurrence_index"],
                "context_snippet": item["context_snippet"],
                "selected_expansion": item["selected_expansion"],
                "selected_score": item["selected_score"],
                "score_gap": item["margin"],
                "reasons": item["reasons_json"],
                "alternatives": item["alternatives_json"],
                "evidence": item["evidence_json"],
            }
            for item in items
        ],
    }
    _emit(payload, args.format, args.output)
    return 0


def _run_confirmations(args: argparse.Namespace) -> int:
    store = ArchiveStore(args.db)
    try:
        items = store.list_confirmations(args.record_id)
    finally:
        store.close()
    _emit({"count": len(items), "items": items}, args.format, args.output)
    return 0


def _emit(payload: Dict[str, Any], output_format: str, output_path: Optional[str]) -> None:
    if output_format == "json":
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        text = _format_text(payload)
    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(text + "\n", encoding="utf-8")
        print(f"已写入：{output_path}")
    else:
        print(text)


def _format_text(payload: Dict[str, Any]) -> str:
    if "summary" in payload:
        summary = payload["summary"]
        lines = [
            "彩色玻璃修复缩略语工作台",
            (
                f"记录 {summary['record_count']} 个，候选 {summary['candidate_count']} 个；"
                f"高置信 {summary['high_confidence_count']} 个，"
                f"低置信 {summary['low_confidence_count']} 个，"
                f"未登录 {summary['unregistered_candidate_count']} 个。"
            ),
            f"规范化替换 {summary['replacement_count']} 处，沿用已确认 {summary['confirmed_reused_count']} 处。",
        ]
        for item in payload.get("low_confidence", []):
            reasons = "、".join(item.get("reasons", []))
            lines.append(
                f"[低置信] {item.get('record_id')} {item.get('surface_form')} "
                f"首选={item.get('selected_expansion')} 差={item.get('score_gap')} 原因={reasons}"
            )
            lines.append(f"  语境：{item.get('context_snippet', '')}")
        check = payload.get("annotation_check")
        if check:
            lines.append(
                f"[标注核对] 一致 {check['consistent_count']}/{check['total_annotations']}，"
                f"不一致 {check['inconsistent_count']}，缺失 {check['missing_count']}。"
            )
            for mismatch in check.get("mismatches", []):
                lines.append(
                    f"  - {mismatch.get('record_id')} {mismatch.get('abbreviation')} "
                    f"正确={mismatch.get('correct_expansion')} "
                    f"选定={mismatch.get('selected_expansion')} "
                    f"得分={mismatch.get('score')}"
                )
        return "\n".join(lines)

    if "items" in payload and "count" in payload:
        lines = [f"共 {payload['count']} 条。"]
        for item in payload["items"]:
            if "abbreviation" in item:
                lines.append(
                    f"- {item.get('record_id')} / {item.get('source')} / "
                    f"{item.get('abbreviation')} / 出现序号={item.get('occurrence_index')} / "
                    f"首选={item.get('selected_expansion')} / 差={item.get('score_gap')}"
                )
                lines.append(f"  {item.get('context_snippet', '')}")
            else:
                lines.append(
                    f"- {item.get('record_id')} / {item.get('source')} / "
                    f"{item.get('abbreviation_norm')} -> {item.get('expansion')} "
                    f"({item.get('confirmation_origin')})"
                )
        return "\n".join(lines)
    return json.dumps(payload, ensure_ascii=False, indent=2)


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0].startswith("-") and raw_args[0] not in ("--help", "--version"):
        raw_args.insert(0, "analyze")
    if not raw_args:
        raw_args = ["analyze"]
    parser = build_parser()
    args = parser.parse_args(raw_args)
    try:
        if args.command in ("analyze", "normalize", "process", "validate", "check-annotations"):
            return _run_analysis(args)
        if args.command == "confirm":
            return _run_confirm(args)
        if args.command == "queue":
            return _run_queue(args)
        if args.command == "confirmations":
            return _run_confirmations(args)
        parser.print_help()
        return 1
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
