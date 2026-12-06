"""人工构造样本（页满 / 低填充 / 跨页查询 / 精确借用合并）的执行与核对。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .btree import BPlusTree, BTreeConfig
from .compare import compare_structures
from .reference import ReferenceBTree


def _key_from_json(value: list[Any]) -> tuple[str, int]:
    return (str(value[0]), int(value[1]))


def _event_matches(event: dict[str, Any], expected: dict[str, Any]) -> bool:
    for key, wanted in expected.items():
        if key not in event:
            return False
        actual = event[key]
        if isinstance(wanted, dict):
            if not isinstance(actual, dict) or not _subset_match(actual, wanted):
                return False
        elif isinstance(wanted, list):
            if actual != wanted:
                return False
        else:
            if actual != wanted:
                return False
    return True


def _subset_match(actual: dict[str, Any], wanted: dict[str, Any]) -> bool:
    return all(key in actual and actual[key] == value for key, value in wanted.items())


def _check_step_expect(
    step_expect: dict[str, Any],
    main_tree: BPlusTree,
    step_events: list[dict[str, Any]],
    query_result: dict[str, Any] | None,
) -> list[str]:
    failures: list[str] = []

    if "event_types" in step_expect:
        actual_types = {event.get("event") for event in step_events}
        for wanted_type in step_expect["event_types"]:
            if wanted_type not in actual_types:
                failures.append(f"步骤期望事件 {wanted_type}，实际事件 {sorted(t for t in actual_types if t)}")

    if "height" in step_expect and main_tree.height() != step_expect["height"]:
        failures.append(
            f"期望树高 {step_expect['height']}，实际 {main_tree.height()}"
        )

    if "root" in step_expect and main_tree.root != step_expect["root"]:
        failures.append(f"期望根页 {step_expect['root']}，实际 {main_tree.root}")

    if "leaf_pages" in step_expect:
        actual_pages = [page.key_json() for page in main_tree.iter_leaf_chain()]
        if actual_pages != step_expect["leaf_pages"]:
            failures.append(
                f"叶页键集合不符：\n  期望={step_expect['leaf_pages']}\n  实际={actual_pages}"
            )

    if query_result is not None:
        if "expect_hit_serials" in step_expect:
            actual_serials = [hit["serial"] for hit in query_result["hits"]]
            if actual_serials != step_expect["expect_hit_serials"]:
                failures.append(
                    f"查询命中流水号不符：期望 {step_expect['expect_hit_serials']}，"
                    f"实际 {actual_serials}"
                )
        if "expect_hit_keys" in step_expect:
            actual_keys = [hit["key"] for hit in query_result["hits"]]
            if actual_keys != step_expect["expect_hit_keys"]:
                failures.append(
                    f"查询命中键不符：期望 {step_expect['expect_hit_keys']}，实际 {actual_keys}"
                )
        for field in ("start_leaf", "end_leaf", "stop_reason"):
            if f"expect_{field}" in step_expect:
                wanted = step_expect[f"expect_{field}"]
                if query_result[field] != wanted:
                    failures.append(
                        f"查询 {field} 期望 {wanted}，实际 {query_result[field]}"
                    )
        if "expect_visit_sequence" in step_expect:
            if query_result["visit_sequence"] != step_expect["expect_visit_sequence"]:
                failures.append(
                    f"逐页访问序列不符：期望 {step_expect['expect_visit_sequence']}，"
                    f"实际 {query_result['visit_sequence']}"
                )
        if "expect_min_visited_pages" in step_expect:
            if len(query_result["visit_sequence"]) < step_expect["expect_min_visited_pages"]:
                failures.append(
                    f"访问页数 {len(query_result['visit_sequence'])} 少于期望下限 "
                    f"{step_expect['expect_min_visited_pages']}"
                )
    return failures


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    case_id = case["case_id"]
    config_kwargs = dict(case.get("config", {}))
    config = BTreeConfig(**config_kwargs)
    ref_config = BTreeConfig(
        leaf_capacity=config.leaf_capacity,
        internal_capacity=config.internal_capacity,
        fill_factor=config.fill_factor,
        id_prefix="R",
    )
    main_tree = BPlusTree(config)
    ref_tree = ReferenceBTree(ref_config)
    oracle: dict[tuple[str, int], str] = {}
    all_events: list[dict[str, Any]] = []
    check_messages: list[str] = []
    passed = True

    def fail(message: str) -> None:
        nonlocal passed
        passed = False
        check_messages.append(f"FAIL: {message}")

    for step_index, step in enumerate(case.get("steps", []), start=1):
        op = step["op"]
        step_events: list[dict[str, Any]] = []
        query_result = None

        if op == "insert":
            key = _key_from_json(step["key"])
            serial = str(step["serial"])
            step_events = main_tree.insert(key, serial)
            ref_tree.insert(key, serial)
            oracle[key] = serial
        elif op == "delete":
            key = _key_from_json(step["key"])
            result = main_tree.delete(key)
            if not result["found"]:
                fail(f"case {case_id} step {step_index}: 删除未命中 {key}")
            step_events = result["events"]
            if not ref_tree.delete(key):
                fail(f"case {case_id} step {step_index}: 参考树删除未命中 {key}")
            oracle.pop(key, None)
        elif op == "query":
            query_result = main_tree.range_query(
                str(step["voyage"]), int(step["time_from"]), int(step["time_to"])
            )
            ref_query = ref_tree.range_query(
                str(step["voyage"]), int(step["time_from"]), int(step["time_to"])
            )
            expected_hits = [
                (key, serial)
                for key, serial in sorted(oracle.items())
                if (str(step["voyage"]), int(step["time_from"]))
                <= key
                <= (str(step["voyage"]), int(step["time_to"]))
            ]
            actual_hits = [(tuple(hit["key"]), hit["serial"]) for hit in query_result["hits"]]
            if actual_hits != expected_hits:
                fail(
                    f"case {case_id} step {step_index}: 查询与朴素有序字典预言机不一致："
                    f"期望 {expected_hits}，实际 {actual_hits}"
                )
            if [hit["serial"] for hit in query_result["hits"]] != ref_query["hit_serials"]:
                fail(f"case {case_id} step {step_index}: 与参考树查询结果集不一致")
        else:
            fail(f"case {case_id} step {step_index}: 未知操作 {op}")

        all_events.extend(step_events)

        validation = main_tree.validate()
        if not validation["ok"]:
            fail(
                f"case {case_id} step {step_index}: 结构校验失败 "
                f"{[v['violation_type'] for v in validation['violations']]}"
            )

        structure_compare = compare_structures(main_tree, ref_tree)
        if not structure_compare["equal"]:
            fail(
                f"case {case_id} step {step_index}: 与参考树结构不一致 "
                f"{structure_compare['differences'][:2]}"
            )

        step_expect = step.get("expect")
        if step_expect:
            for message in _check_step_expect(step_expect, main_tree, step_events, query_result):
                fail(f"case {case_id} step {step_index}: {message}")

    expect = case.get("expect", {})
    counts: dict[str, int] = {}
    for event in all_events:
        counts[event["event"]] = counts.get(event["event"], 0) + 1

    for event_type in expect.get("must_include_events", []):
        if counts.get(event_type, 0) == 0:
            fail(f"case {case_id}: 缺少必需分支事件 {event_type}（实际计数 {counts}）")

    for event_type, minimum in expect.get("min_event_counts", {}).items():
        if counts.get(event_type, 0) < int(minimum):
            fail(
                f"case {case_id}: 事件 {event_type} 计数 {counts.get(event_type, 0)} "
                f"少于要求 {minimum}"
            )

    for assertion in expect.get("event_assertions", []):
        event_type = assertion.get("event")
        matched = [
            event
            for event in all_events
            if event.get("event") == event_type
            and _event_matches(event, {k: v for k, v in assertion.items() if k != "event"})
        ]
        if not matched:
            fail(f"case {case_id}: 未找到满足字段断言的 {event_type} 事件：{assertion}")

    if "final_height" in expect and main_tree.height() != expect["final_height"]:
        fail(f"case {case_id}: 最终树高期望 {expect['final_height']}，实际 {main_tree.height()}")
    if "final_key_count" in expect and main_tree.total_keys != expect["final_key_count"]:
        fail(
            f"case {case_id}: 最终键数期望 {expect['final_key_count']}，"
            f"实际 {main_tree.total_keys}"
        )
    final_validation = main_tree.validate()
    if not final_validation["ok"]:
        fail(f"case {case_id}: 最终校验未通过")

    return {
        "case_id": case_id,
        "title": case.get("title", ""),
        "passed": passed,
        "messages": check_messages,
        "event_counts": counts,
        "event_count": len(all_events),
        "final_height": main_tree.height(),
        "final_root": main_tree.root,
        "final_key_count": main_tree.total_keys,
        "final_leaf_chain": [page.pid for page in main_tree.iter_leaf_chain()],
        "events": all_events,
    }


def run_manual_suite(workspace: str | Path, report_path: str | Path | None = None) -> dict[str, Any]:
    workspace = Path(workspace)
    manual_dir = workspace / "samples" / "manual"
    cases: list[dict[str, Any]] = []
    for path in sorted(manual_dir.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict) and "cases" in payload:
            for case in payload["cases"]:
                case.setdefault("source_file", path.name)
                cases.append(case)
        elif isinstance(payload, list):
            for case in payload:
                case.setdefault("source_file", path.name)
                cases.append(case)
        else:
            payload.setdefault("source_file", path.name)
            cases.append(payload)

    results = [run_case(case) for case in cases]
    report = {
        "suite": "manual_branch_samples",
        "case_count": len(results),
        "all_passed": all(result["passed"] for result in results),
        "cases": results,
    }
    if report_path is not None:
        report_path = Path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
    return report
