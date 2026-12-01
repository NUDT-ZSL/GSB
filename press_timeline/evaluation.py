"""Gold-sample evaluation and self-check report rendering."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

from .errors import GoldFormatError


def load_gold(path: str | Path) -> dict[str, Any]:
    gold_path = Path(path)
    if not gold_path.exists():
        raise GoldFormatError(f"金标样本不存在：{gold_path}")
    payload = json.loads(gold_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict) and isinstance(payload.get("gold"), dict):
        payload = payload["gold"]
    if not isinstance(payload, dict):
        raise GoldFormatError("金标样本顶层必须是 JSON 对象")
    if "time_expressions" not in payload and "merge_pairs" not in payload:
        raise GoldFormatError("金标样本至少需要 time_expressions 或 merge_pairs")
    payload.setdefault("time_expressions", [])
    payload.setdefault("merge_pairs", [])
    return payload


def pair_key(block_a: str, block_b: str) -> str:
    return "|".join(sorted([block_a, block_b]))


def _coordinate_for_block(source_by_block: dict[str, dict[str, Any]],
                          block_id: str) -> dict[str, Any]:
    source = source_by_block.get(block_id, {})
    return {
        "source_file": source.get("source_file"),
        "block_id": block_id,
        "section": source.get("section"),
        "page": source.get("page"),
        "column": source.get("column"),
        "position": source.get("position"),
        "bbox": source.get("bbox"),
        "header_line": source.get("header_line"),
    }


def evaluate_gold(
    gold: dict[str, Any],
    time_records: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    source_by_block: dict[str, dict[str, Any]],
    default_tolerance_days: int = 0,
) -> dict[str, Any]:
    used_time_ids: set[str] = set()
    detection_failures: list[dict[str, Any]] = []
    matched_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []

    for gold_item in gold.get("time_expressions", []):
        block_id = gold_item["block_id"]
        surface = gold_item["surface"]
        candidates = sorted(
            (
                record for record in time_records
                if record["block_id"] == block_id and record["surface"] == surface
            ),
            key=lambda record: record["char_start"],
        )
        chosen: dict[str, Any] | None = None
        occurrence = gold_item.get("occurrence")
        if occurrence is not None:
            available = [record for record in candidates if record["time_id"] not in used_time_ids]
            try:
                occurrence_index = int(occurrence) - 1
                if 0 <= occurrence_index < len(candidates):
                    candidate = candidates[occurrence_index]
                    if candidate["time_id"] not in used_time_ids:
                        chosen = candidate
                    else:
                        chosen = next(
                            (record for record in available if record["time_id"] != candidate["time_id"]),
                            None,
                        )
            except (IndexError, ValueError, TypeError):
                chosen = None
        else:
            chosen = next(
                (record for record in candidates if record["time_id"] not in used_time_ids),
                None,
            )

        if chosen is None:
            detection_failures.append(
                {
                    "gold_id": gold_item.get("gold_id"),
                    "kind": "time_detection_miss",
                    "expected_surface": surface,
                    "block_id": block_id,
                    "expected_time_type": gold_item.get("time_type"),
                    "source_coordinates": _coordinate_for_block(source_by_block, block_id),
                    "reason": "识别结果中没有同新闻块、同原文且未被其他金标占用的时间说法",
                }
            )
            continue

        used_time_ids.add(chosen["time_id"])
        matched_pairs.append((gold_item, chosen))

    false_positive_times = [
        {
            "time_id": record["time_id"],
            "surface": record["surface"],
            "block_id": record["block_id"],
            "source_coordinates": record.get("source_coordinates"),
            "reason": "金标未标注该时间说法；若为正确边界外表达，应补入金标",
        }
        for record in time_records
        if record["time_id"] not in used_time_ids
    ]

    tp = len(matched_pairs)
    fp = len(false_positive_times)
    fn = len(detection_failures)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    normalization_failures: list[dict[str, Any]] = []
    converted_gold_total = 0
    converted_gold_correct = 0
    status_gold_total = 0
    status_gold_correct = 0

    for gold_item, prediction in matched_pairs:
        expected_status = gold_item.get("expected_status", "converted")
        tolerance = int(gold_item.get("tolerance_days", default_tolerance_days) or 0)
        status_gold_total += 1

        if expected_status == "converted":
            converted_gold_total += 1
            date_ok = False
            endpoint_delta = None
            if prediction.get("conversion_status") == "converted" and prediction.get("date_start") and prediction.get("date_end"):
                try:
                    expected_start = date.fromisoformat(gold_item["expected_start"])
                    expected_end = date.fromisoformat(gold_item["expected_end"])
                    actual_start = date.fromisoformat(prediction["date_start"])
                    actual_end = date.fromisoformat(prediction["date_end"])
                    start_delta = abs((actual_start - expected_start).days)
                    end_delta = abs((actual_end - expected_end).days)
                    endpoint_delta = {"start_days": start_delta, "end_days": end_delta}
                    date_ok = start_delta <= tolerance and end_delta <= tolerance
                except (KeyError, ValueError) as exc:
                    date_ok = False
                    endpoint_delta = {"parse_error": str(exc)}
            if date_ok:
                converted_gold_correct += 1
                status_gold_correct += 1
            else:
                normalization_failures.append(
                    {
                        "gold_id": gold_item.get("gold_id"),
                        "kind": "normalization_mismatch",
                        "surface": prediction["surface"],
                        "block_id": prediction["block_id"],
                        "expected": {
                            "status": expected_status,
                            "date_start": gold_item.get("expected_start"),
                            "date_end": gold_item.get("expected_end"),
                            "tolerance_days": tolerance,
                        },
                        "actual": {
                            "status": prediction.get("conversion_status"),
                            "date_start": prediction.get("date_start"),
                            "date_end": prediction.get("date_end"),
                            "endpoint_delta_days": endpoint_delta,
                            "reason": prediction.get("conversion_reason"),
                        },
                        "source_coordinates": prediction.get("source_coordinates"),
                        "reason": "归一区间端点未同时落在金标允许容差内，或该条未成功换算",
                    }
                )
        else:
            expected_pattern = gold_item.get("expected_pattern_id")
            status_ok = prediction.get("conversion_status") == "unconverted"
            if expected_pattern and prediction.get("pattern_id") != expected_pattern:
                status_ok = False
            if status_ok:
                status_gold_correct += 1
            else:
                normalization_failures.append(
                    {
                        "gold_id": gold_item.get("gold_id"),
                        "kind": "unconverted_status_mismatch",
                        "surface": prediction["surface"],
                        "block_id": prediction["block_id"],
                        "expected": {"status": expected_status, "pattern_id": expected_pattern},
                        "actual": {
                            "status": prediction.get("conversion_status"),
                            "pattern_id": prediction.get("pattern_id"),
                            "reason": prediction.get("conversion_reason"),
                        },
                        "source_coordinates": prediction.get("source_coordinates"),
                        "reason": "金标要求保留为未解析，但程序将其换算或识别模式不一致",
                    }
                )

    decision_map = {decision["pair_key"]: decision for decision in decisions}
    merge_results: list[dict[str, Any]] = []
    merge_errors: list[dict[str, Any]] = []
    merge_correct = 0
    for gold_pair in gold.get("merge_pairs", []):
        key = pair_key(gold_pair["a_block_id"], gold_pair["b_block_id"])
        decision = decision_map.get(key)
        actual = decision["decision"] if decision else "missing_pair_decision"
        expected = gold_pair["expected_decision"]
        correct = actual == expected
        if correct:
            merge_correct += 1
        row = {
            "gold_id": gold_pair.get("gold_id"),
            "pair_key": key,
            "a_block_id": gold_pair["a_block_id"],
            "b_block_id": gold_pair["b_block_id"],
            "expected_decision": expected,
            "actual_decision": actual,
            "correct": correct,
            "expected_reason": gold_pair.get("reason"),
            "actual_evidence": decision.get("similarity_evidence") if decision else [],
            "conflict_points": decision.get("conflict_points") if decision else [],
            "source_coordinates": {
                "a": _coordinate_for_block(source_by_block, gold_pair["a_block_id"]),
                "b": _coordinate_for_block(source_by_block, gold_pair["b_block_id"]),
            },
        }
        merge_results.append(row)
        if not correct:
            merge_errors.append(
                {
                    "gold_id": gold_pair.get("gold_id"),
                    "kind": "merge_decision_error",
                    "pair_key": key,
                    "expected_decision": expected,
                    "actual_decision": actual,
                    "reason": gold_pair.get("reason") or "人工合并判定与工作台不一致",
                    "actual_conflict_points": row["conflict_points"],
                    "actual_evidence": row["actual_evidence"],
                    "source_coordinates": row["source_coordinates"],
                }
            )

    merge_total = len(gold.get("merge_pairs", []))
    return {
        "time_recognition": {
            "gold_count": len(gold.get("time_expressions", [])),
            "prediction_count": len(time_records),
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
        },
        "normalization": {
            "converted_gold_count": converted_gold_total,
            "converted_correct": converted_gold_correct,
            "date_accuracy": round(converted_gold_correct / converted_gold_total, 4) if converted_gold_total else None,
            "status_gold_count": status_gold_total,
            "status_correct": status_gold_correct,
            "status_accuracy": round(status_gold_correct / status_gold_total, 4) if status_gold_total else None,
            "default_tolerance_days": default_tolerance_days,
        },
        "merge_judgement": {
            "gold_pair_count": merge_total,
            "correct": merge_correct,
            "accuracy": round(merge_correct / merge_total, 4) if merge_total else None,
            "results": merge_results,
        },
        "detection_failures": detection_failures,
        "false_positive_time_expressions": false_positive_times,
        "normalization_failures": normalization_failures,
        "merge_errors": merge_errors,
    }


def _md_escape(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ")


def render_self_check_markdown(report: dict[str, Any]) -> str:
    recognition = report["time_recognition"]
    normalization = report["normalization"]
    merge = report["merge_judgement"]
    lines = [
        "# 自检报告",
        "",
        "## 指标总览",
        "",
        "| 项目 | 样本数 | 正确数 | 精确率/准确率 | 召回率 | F1 |",
        "|---|---:|---:|---:|---:|---:|",
        f"| 时间表达识别 | 金标 {recognition['gold_count']} / 预测 {recognition['prediction_count']} | TP {recognition['true_positive']} | "
        f"P {recognition['precision']:.4f} | R {recognition['recall']:.4f} | F1 {recognition['f1']:.4f} |",
        f"| 归一日期容差核对 | 应换算 {normalization['converted_gold_count']} | {normalization['converted_correct']} | "
        f"{normalization['date_accuracy'] if normalization['date_accuracy'] is not None else 'N/A'} | - | - |",
        f"| 跨期合并判定 | 金标对 {merge['gold_pair_count']} | {merge['correct']} | "
        f"{merge['accuracy'] if merge['accuracy'] is not None else 'N/A'} | - | - |",
        "",
        f"默认日期容差：{normalization['default_tolerance_days']} 天；端点均需在容差内。",
        "",
        "## 识别失败的时间说法",
        "",
    ]
    if report.get("detection_failures"):
        lines.extend(["| 金标 | 块 | 原文 | 来源坐标 | 原因 |", "|---|---|---|---|---|"])
        for item in report["detection_failures"]:
            coord = item["source_coordinates"]
            location = f"{coord.get('source_file')}:{coord.get('header_line') or ''} {coord.get('section')} {coord.get('page')}版{coord.get('column')}栏"
            lines.append(
                f"| `{item.get('gold_id')}` | `{item['block_id']}` | {_md_escape(item['expected_surface'])} | {_md_escape(location)} | {_md_escape(item['reason'])} |"
            )
    else:
        lines.append("无遗漏金标时间说法。")

    lines.extend(["", "## 归一失败或状态不一致", ""])
    if report.get("normalization_failures"):
        lines.extend(["| 金标 | 原文 | 块 | 期望 | 实际 | 原因 |", "|---|---|---|---|---|---|"])
        for item in report["normalization_failures"]:
            expected = item.get("expected", {})
            actual = item.get("actual", {})
            lines.append(
                f"| `{item.get('gold_id')}` | {_md_escape(item.get('surface'))} | `{item.get('block_id')}` | "
                f"{_md_escape(expected.get('date_start') or expected.get('status'))}~{_md_escape(expected.get('date_end') or '')} | "
                f"{_md_escape(actual.get('date_start') or actual.get('status'))}~{_md_escape(actual.get('date_end') or '')} | "
                f"{_md_escape(item.get('reason'))} |"
            )
    else:
        lines.append("无归一失败项。")

    lines.extend(["", "## 合并错误报道", ""])
    if report.get("merge_errors"):
        lines.extend(["| 金标 | 报道对 | 期望 | 实际 | 判定原因/冲突 |", "|---|---|---|---|---|"])
        for item in report["merge_errors"]:
            conflict = "；".join(item.get("actual_conflict_points") or []) or "；".join(item.get("actual_evidence") or [])
            lines.append(
                f"| `{item.get('gold_id')}` | `{item['pair_key']}` | {item['expected_decision']} | "
                f"{item['actual_decision']} | {_md_escape(item.get('reason'))} {_md_escape(conflict)} |"
            )
    else:
        lines.append("金标合并对全部判定正确。")

    lines.extend(["", "## 未解析时间说法（程序输出）", ""])
    unresolved = report.get("unresolved_time_expressions", [])
    if unresolved:
        lines.extend(["| 时间ID | 块 | 原文 | 类型 | 原因 | 坐标 |", "|---|---|---|---|---|---|"])
        for item in unresolved:
            coord = item.get("source_coordinates", {})
            line = item.get("source_file_line") or item.get("source_line") or coord.get("header_line")
            column = item.get("source_file_column") or item.get("source_column")
            location = f"{coord.get('source_file')}:{line}"
            if column is not None:
                location += f":{column}"
            lines.append(
                f"| `{item['time_id']}` | `{item['block_id']}` | {_md_escape(item['surface'])} | "
                f"{item.get('pattern_id')} | {_md_escape(item.get('conversion_reason'))} | {_md_escape(location)} |"
            )
    else:
        lines.append("无未解析时间说法。")

    lines.extend(["", "## 歧义报道清单", ""])
    ambiguous = report.get("ambiguous_reports", [])
    if ambiguous:
        for pair in ambiguous:
            lines.append(
                f"- `{pair['a_block_id']}` ↔ `{pair['b_block_id']}`："
                + "；".join(pair.get("conflict_points") or pair.get("similarity_evidence", []))
            )
    else:
        lines.append("无歧义报道对。")

    replay = report.get("replay_verification")
    if replay:
        lines.extend(["", "## 持久化重读校验", ""])
        lines.append(
            f"- 图谱版本：`{replay.get('format')}` / `{replay.get('schema_version')}`"
        )
        lines.append(f"- 逐字段深比较一致：`{replay.get('roundtrip_exact')}`")
        lines.append(f"- 规范指纹：`{replay.get('fingerprint')}`")
    return "\n".join(lines) + "\n"
