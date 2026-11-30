from __future__ import annotations

import json
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .audit import AuditEngine
from .models import STATE_DEFECT, KNOWN_STATES
from .normalization import canonicalize_axle, canonicalize_defect_type
from .parser import load_work_orders
from .rules import RuleTable, load_rule_table


class AnnotationError(ValueError):
    pass


def load_annotations(directory: str | Path) -> list[dict]:
    path = Path(directory)
    if not path.is_dir():
        raise AnnotationError(f"标注目录不存在：{path}")
    annotations = []
    for file in sorted(path.glob("*.json")):
        try:
            payload = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AnnotationError(f"{file}: 无法解析标注 JSON：{exc}") from exc
        if "work_order_id" not in payload:
            raise AnnotationError(f"{file}: 缺少 work_order_id")
        for index, defect in enumerate(payload.get("defects", []), start=1):
            missing = [
                field
                for field in ("type", "axle", "level", "time", "evidence")
                if field not in defect
            ]
            if missing:
                raise AnnotationError(
                    f"{file}: defects[{index}] 缺少字段：{'、'.join(missing)}"
                )
            if "dimensions_mm" not in defect and "dimensions" not in defect:
                raise AnnotationError(
                    f"{file}: defects[{index}] 缺少尺寸字段 dimensions_mm"
                )
        for index, state in enumerate(payload.get("states", []), start=1):
            if "state" not in state:
                raise AnnotationError(f"{file}: states[{index}] 缺少 state")
            if state["state"] not in KNOWN_STATES:
                raise AnnotationError(
                    f"{file}: states[{index}] 状态未知：{state['state']}"
                )
        annotations.append(payload)
    if not annotations:
        raise AnnotationError(f"标注目录中没有 JSON 文件：{path}")
    return annotations


def _predicted_work_order_states(work_order_result: dict) -> list[dict]:
    events = []
    for defect in work_order_result.get("defects", []):
        events.append(
            {
                "state": STATE_DEFECT,
                "time": (defect.get("time") or {}).get("date"),
                "evidence": defect["evidence"],
                "sequence": (defect.get("time") or {}).get("sequence", 0),
                "event_id": defect["event_id"],
            }
        )
    for action in work_order_result.get("actions", []):
        events.append(
            {
                "state": action["state"],
                "time": (action.get("time") or {}).get("date"),
                "evidence": action["evidence"],
                "sequence": (action.get("time") or {}).get("sequence", 0),
                "event_id": action["event_id"],
            }
        )
    return sorted(events, key=lambda event: (event["sequence"], event["event_id"]))


def _lcs_matches(expected: list[str], predicted: list[str]) -> list[tuple[int, int]]:
    matcher = SequenceMatcher(a=expected, b=predicted, autojunk=False)
    matches: list[tuple[int, int]] = []
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            matches.append((block.a + offset, block.b + offset))
    return matches


def _defect_key(defect: dict) -> tuple[str | None, str | None, int | None]:
    level = defect.get("level")
    try:
        level = int(level) if level is not None else None
    except (TypeError, ValueError):
        level = None
    return (
        canonicalize_defect_type(defect.get("type")),
        canonicalize_axle(defect.get("axle")),
        level,
    )


def _defect_payload(defect: dict) -> dict:
    return {
        "type": defect.get("type"),
        "axle": defect.get("axle"),
        "level": defect.get("level"),
        "dimensions_mm": defect.get("dimensions_mm")
        or defect.get("dimensions"),
        "time": defect.get("time"),
        "evidence": defect.get("evidence"),
    }


def _transition_key(item: dict) -> tuple[str, str, str, str]:
    return (
        item.get("wheel_id", ""),
        item.get("source", ""),
        item.get("target", ""),
        item.get("target_work_order_id") or item.get("work_order_id", ""),
    )


def evaluate_annotations(
    work_order_dir: str | Path,
    annotation_dir: str | Path,
    rule_table: RuleTable | str | Path,
) -> dict:
    if not isinstance(rule_table, RuleTable):
        rule_table = load_rule_table(rule_table)
    work_orders = load_work_orders(work_order_dir)
    audit_result = AuditEngine(rule_table).audit(work_orders)
    annotations = load_annotations(annotation_dir)

    predicted_by_work_order = {
        item["work_order_id"]: item for item in audit_result["work_orders"]
    }
    annotation_ids = {item["work_order_id"] for item in annotations}
    missing_work_orders = sorted(
        set(predicted_by_work_order) - annotation_ids
    )

    predicted_transitions: list[dict] = []
    for wheel in audit_result["wheels"]:
        predicted_transitions.extend(wheel["transitions"])

    expected_transitions: list[dict] = []
    for annotation in annotations:
        for transition in annotation.get("transitions", []):
            item = dict(transition)
            item.setdefault("wheel_id", annotation.get("wheel_id"))
            item.setdefault("target_work_order_id", annotation["work_order_id"])
            expected_transitions.append(item)

    predicted_transition_map: dict[tuple[str, str, str, str], list[bool]] = defaultdict(list)
    for transition in predicted_transitions:
        predicted_transition_map[_transition_key(transition)].append(
            bool(transition["compliant"])
        )
    expected_transition_map: dict[tuple[str, str, str, str], list[bool]] = defaultdict(list)
    for transition in expected_transitions:
        expected_transition_map[_transition_key(transition)].append(
            bool(transition.get("compliant", transition.get("allowed", False)))
        )

    transition_correct = 0
    transition_details: list[dict] = []
    for key in sorted(set(predicted_transition_map) | set(expected_transition_map)):
        expected_values = expected_transition_map.get(key, [])
        predicted_values = predicted_transition_map.get(key, [])
        for index in range(max(len(expected_values), len(predicted_values))):
            expected_value = (
                expected_values[index] if index < len(expected_values) else None
            )
            predicted_value = (
                predicted_values[index] if index < len(predicted_values) else None
            )
            correct = expected_value is not None and predicted_value == expected_value
            if correct:
                transition_correct += 1
            if expected_value is None or predicted_value is None or not correct:
                transition_details.append(
                    {
                        "wheel_id": key[0],
                        "source": key[1],
                        "target": key[2],
                        "target_work_order_id": key[3],
                        "expected_compliant": expected_value,
                        "predicted_compliant": predicted_value,
                        "difference": (
                            "missing_prediction"
                            if predicted_value is None
                            else "unexpected_prediction"
                            if expected_value is None
                            else "judgement_mismatch"
                        ),
                    }
                )
    transition_total = sum(
        max(
            len(expected_transition_map.get(key, [])),
            len(predicted_transition_map.get(key, [])),
        )
        for key in set(expected_transition_map) | set(predicted_transition_map)
    )

    total_tp = total_fp = total_fn = 0
    total_state_matches = 0
    total_state_denominator = 0
    per_work_order: list[dict] = []

    for annotation in annotations:
        work_order_id = annotation["work_order_id"]
        actual = predicted_by_work_order.get(work_order_id, {})
        expected_defects = annotation.get("defects", [])
        predicted_defects = actual.get("defects", [])
        expected_counter = Counter(_defect_key(defect) for defect in expected_defects)
        predicted_counter = Counter(_defect_key(defect) for defect in predicted_defects)

        true_positive = sum((expected_counter & predicted_counter).values())
        false_positive = sum((predicted_counter - expected_counter).values())
        false_negative = sum((expected_counter - predicted_counter).values())
        total_tp += true_positive
        total_fp += false_positive
        total_fn += false_negative

        expected_positive = list((expected_counter - predicted_counter).elements())
        predicted_positive = list((predicted_counter - expected_counter).elements())
        expected_remaining = Counter(expected_positive)
        predicted_remaining = Counter(predicted_positive)
        false_negative_payloads = []
        for defect in expected_defects:
            key = _defect_key(defect)
            if expected_remaining[key] > 0:
                false_negative_payloads.append(_defect_payload(defect))
                expected_remaining[key] -= 1
        false_positive_payloads = []
        for defect in predicted_defects:
            key = _defect_key(defect)
            if predicted_remaining[key] > 0:
                false_positive_payloads.append(_defect_payload(defect))
                predicted_remaining[key] -= 1
        expected_states = [item["state"] for item in annotation.get("states", [])]
        predicted_states_payload = _predicted_work_order_states(actual)
        predicted_states = [item["state"] for item in predicted_states_payload]
        matches = _lcs_matches(expected_states, predicted_states)
        matched_expected = {expected_index for expected_index, _ in matches}
        matched_predicted = {predicted_index for _, predicted_index in matches}
        denominator = max(len(expected_states), len(predicted_states))
        state_matches = len(matches)
        total_state_matches += state_matches
        total_state_denominator += denominator
        state_accuracy = state_matches / denominator if denominator else 1.0
        state_diffs = {
            "expected_only": [
                expected_states[index]
                for index in range(len(expected_states))
                if index not in matched_expected
            ],
            "predicted_only": [
                predicted_states[index]
                for index in range(len(predicted_states))
                if index not in matched_predicted
            ],
        }

        work_order_transition_details = [
            detail
            for detail in transition_details
            if detail["target_work_order_id"] == work_order_id
            or any(
                transition.get("target_work_order_id") == work_order_id
                for transition in annotation.get("transitions", [])
            )
        ]
        per_work_order.append(
            {
                "work_order_id": work_order_id,
                "wheel_id": annotation.get("wheel_id"),
                "defect_metrics": {
                    "true_positive": true_positive,
                    "false_positive": false_positive,
                    "false_negative": false_negative,
                },
                "matched_defects": true_positive,
                "false_positive_defects": false_positive_payloads,
                "false_negative_defects": false_negative_payloads,
                "expected_defect_keys": [list(key) for key in expected_counter.elements()],
                "predicted_defect_keys": [list(key) for key in predicted_counter.elements()],
                "state_accuracy": state_accuracy,
                "state_differences": state_diffs,
                "expected_states": expected_states,
                "predicted_states": predicted_states,
                "transition_differences": work_order_transition_details,
            }
        )

    precision = total_tp / (total_tp + total_fp) if total_tp + total_fp else 0.0
    recall = total_tp / (total_tp + total_fn) if total_tp + total_fn else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    state_accuracy = (
        total_state_matches / total_state_denominator
        if total_state_denominator
        else 1.0
    )
    transition_accuracy = (
        transition_correct / transition_total if transition_total else 1.0
    )

    return {
        "baseline": {
            "defect_precision": round(precision, 6),
            "defect_recall": round(recall, 6),
            "defect_f1": round(f1, 6),
            "state_accuracy": round(state_accuracy, 6),
            "transition_accuracy": round(transition_accuracy, 6),
        },
        "counts": {
            "expected_defects": total_tp + total_fn,
            "predicted_defects": total_tp + total_fp,
            "true_positive": total_tp,
            "false_positive": total_fp,
            "false_negative": total_fn,
            "transition_expected": sum(
                len(values) for values in expected_transition_map.values()
            ),
            "transition_predicted": sum(
                len(values) for values in predicted_transition_map.values()
            ),
        },
        "missing_annotations_for_work_orders": missing_work_orders,
        "per_work_order": per_work_order,
        "transition_differences": transition_details,
        "audit_result": audit_result,
    }


def evaluation_to_markdown(evaluation: dict) -> str:
    baseline = evaluation["baseline"]
    counts = evaluation["counts"]
    lines = [
        "# 轮对检修抽取与状态判定评估",
        "",
        "## 汇总指标",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
        f"| 缺陷事件精确率 | {baseline['defect_precision']:.4f} |",
        f"| 缺陷事件召回率 | {baseline['defect_recall']:.4f} |",
        f"| 缺陷事件 F1 | {baseline['defect_f1']:.4f} |",
        f"| 状态判定准确率 | {baseline['state_accuracy']:.4f} |",
        f"| 状态转移判定准确率 | {baseline['transition_accuracy']:.4f} |",
        "",
        (
            f"缺陷事件：TP={counts['true_positive']}，FP={counts['false_positive']}，"
            f"FN={counts['false_negative']}。"
        ),
        "",
        "## 逐工单差异",
        "",
    ]
    for item in evaluation["per_work_order"]:
        lines.extend(
            [
                f"### {item['work_order_id']} / {item['wheel_id'] or '轮对未知'}",
                "",
                (
                    f"- 缺陷事件：TP={item['defect_metrics']['true_positive']}，"
                    f"FP={item['defect_metrics']['false_positive']}，"
                    f"FN={item['defect_metrics']['false_negative']}"
                ),
                f"- 状态判定准确率：{item['state_accuracy']:.4f}",
            ]
        )
        if item["false_positive_defects"]:
            lines.append(
                "- 多抽缺陷：" + json.dumps(
                    item["false_positive_defects"], ensure_ascii=False
                )
            )
        if item["false_negative_defects"]:
            lines.append(
                "- 漏抽缺陷：" + json.dumps(
                    item["false_negative_defects"], ensure_ascii=False
                )
            )
        if (
            item["state_differences"]["expected_only"]
            or item["state_differences"]["predicted_only"]
        ):
            lines.append(
                "- 状态差异：期望独有 "
                + json.dumps(
                    item["state_differences"]["expected_only"], ensure_ascii=False
                )
                + "；预测独有 "
                + json.dumps(
                    item["state_differences"]["predicted_only"], ensure_ascii=False
                )
            )
        if item["transition_differences"]:
            lines.append(
                "- 状态转移差异："
                + json.dumps(item["transition_differences"], ensure_ascii=False)
            )
        if not (
            item["false_positive_defects"]
            or item["false_negative_defects"]
            or item["state_differences"]["expected_only"]
            or item["state_differences"]["predicted_only"]
            or item["transition_differences"]
        ):
            lines.append("- 无差异。")
        lines.append("")
    return "\n".join(lines)
