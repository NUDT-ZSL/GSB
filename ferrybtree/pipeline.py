"""端到端管线：样本解析 -> 逐操作驱动 -> 校验/参考比对 -> JSON 持久化。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from .btree import BPlusTree, BTreeConfig
from .compare import compare_query_results, compare_structures
from .generator import DEFAULT_SEED, generate_samples
from .model import TicketEvent, parse_event_file
from .reference import ReferenceBTree
from .sqlite_store import TicketLibrary


ARTIFACTS = [
    "error_report.json",
    "operation_trace.jsonl",
    "tree_snapshots.json",
    "structural_events.json",
    "validation_report.json",
    "reference_comparison.json",
    "run_summary.json",
    "tree_structure_final.txt",
]


class PipelineStopped(Exception):
    """结构校验失败时用于中止序列（理论上正确内核不会触发）。"""


def _json_dump(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


def _compact_validation(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": report["ok"],
        "violation_count": report["violation_count"],
        "abnormal_nodes": report["abnormal_nodes"],
        "height": report["height"],
        "leaf_count": report["leaf_count"],
        "page_count": report["page_count"],
        "key_count": report["key_count"],
    }


def run_pipeline(
    workspace: str | Path,
    seed: int = DEFAULT_SEED,
    config: BTreeConfig | None = None,
    out_dirname: str = "output",
    generate: bool = True,
    echo: Callable[[str], None] | None = print,
) -> dict[str, Any]:
    """运行完整的固定种子场景，返回运行摘要并把产物写入 ``<workspace>/<out_dirname>``。"""

    workspace = Path(workspace)
    config = config or BTreeConfig()
    out_dir = workspace / out_dirname
    out_dir.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        if echo is not None:
            echo(message)

    sample_paths = None
    if generate or not (workspace / "samples" / "ticket_events.jsonl").exists():
        sample_paths = generate_samples(workspace, seed)
    events_path = workspace / "samples" / "ticket_events.jsonl"
    script_path = workspace / "samples" / "operation_script.json"

    # 干净重建产物目录中的已知文件，避免上一次运行残留。
    for name in ARTIFACTS + ["ticket_library.db"]:
        target = out_dir / name
        if target.exists():
            target.unlink()
        for sidecar in out_dir.glob(name + "-*"):
            sidecar.unlink()

    parsed = parse_event_file(events_path)
    error_report = {
        "seed": seed,
        "source_file": "samples/ticket_events.jsonl",
        "line_count": parsed["line_count"],
        "accepted_count": parsed["accepted_count"],
        "error_count": parsed["error_count"],
        "errors": parsed["errors"],
        "accepted_records": [event.to_dict() for event in parsed["records"]],
    }
    _json_dump(out_dir / "error_report.json", error_report)
    log(
        f"[parse] 物理行 {parsed['line_count']}，接受 {parsed['accepted_count']} 条，"
        f"结构化错误 {parsed['error_count']} 条"
    )
    for error in parsed["errors"]:
        log(f"  [error] 行 {error['line_no']} {error['code']}: {error['message']}")

    library = TicketLibrary(out_dir / "ticket_library.db")
    main_tree = BPlusTree(config)
    ref_tree = ReferenceBTree(BTreeConfig(
        leaf_capacity=config.leaf_capacity,
        internal_capacity=config.internal_capacity,
        fill_factor=config.fill_factor,
        id_prefix="R",
    ))
    serial_index: dict[str, tuple[str, int]] = {}

    trace: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    structural_events: list[dict[str, Any]] = []
    validation_ops: list[dict[str, Any]] = []
    comparison_ops: list[dict[str, Any]] = []

    op_seq = 0
    stop_info: dict[str, Any] | None = None
    first_mismatch: dict[str, Any] | None = None
    query_summaries: list[dict[str, Any]] = []

    def execute_op(
        kind: str,
        phase: str,
        request: dict[str, Any],
        op_events: list[dict[str, Any]],
        query_main: dict[str, Any] | None = None,
        query_ref: dict[str, Any] | None = None,
        delete_info: dict[str, Any] | None = None,
    ) -> bool:
        nonlocal op_seq, stop_info, first_mismatch
        op_seq += 1
        seq = op_seq

        for event in op_events:
            event["op_seq"] = seq
            structural_events.append(event)

        validation = main_tree.validate()
        validation_ops.append({"op_seq": seq, "kind": kind, "phase": phase, **_compact_validation(validation)})

        structure_compare = compare_structures(main_tree, ref_tree)
        compare_entry: dict[str, Any] = {
            "op_seq": seq,
            "kind": kind,
            "phase": phase,
            "structure_equal": structure_compare["equal"],
            "height_main": main_tree.height(),
            "height_reference": ref_tree.height(),
            "leaf_count_main": sum(1 for _ in main_tree.iter_leaf_chain()),
            "leaf_count_reference": len(ref_tree.chain_leaves()),
            "differences": structure_compare["differences"] if not structure_compare["equal"] else [],
        }
        query_compare = None
        if query_main is not None and query_ref is not None:
            query_compare = compare_query_results(query_main, query_ref)
            compare_entry["query_equal"] = query_compare["equal"]
            compare_entry["query_differences"] = query_compare["differences"]
            query_summaries.append(
                {
                    "op_seq": seq,
                    "label": request.get("label"),
                    "voyage": request.get("voyage"),
                    "range": [request.get("time_from"), request.get("time_to")],
                    "start_leaf": query_main["start_leaf"],
                    "end_leaf": query_main["end_leaf"],
                    "visit_sequence": query_main["visit_sequence"],
                    "hit_count": query_main["hit_count"],
                    "ref_hit_count": query_ref["hit_serials"].__len__(),
                    "query_equal": query_compare["equal"],
                }
            )
        comparison_ops.append(compare_entry)

        snapshot = main_tree.snapshot()
        snapshots.append({"op_seq": seq, "kind": kind, "phase": phase, "snapshot": snapshot})

        trace_entry: dict[str, Any] = {
            "op_seq": seq,
            "kind": kind,
            "phase": phase,
            "request": request,
            "structural_events": op_events,
            "validation": {
                "ok": validation["ok"],
                "violation_count": validation["violation_count"],
                "violations": validation["violations"],
                "abnormal_nodes": validation["abnormal_nodes"],
                "summary": _compact_validation(validation),
            },
            "reference_check": {
                "structure_equal": structure_compare["equal"],
                "query_equal": query_compare["equal"] if query_compare else None,
                "differences": structure_compare["differences"],
                "query_differences": query_compare["differences"] if query_compare else [],
            },
            "snapshot_ref": f"tree_snapshots.json#snapshots[{seq - 1}]",
        }
        if delete_info is not None:
            trace_entry["delete_result"] = delete_info
        if query_main is not None:
            trace_entry["query_result"] = query_main
        trace.append(trace_entry)

        event_kinds = [event.get("event") for event in op_events]
        log(
            f"[op {seq:03d}] {kind:<11} {phase:<18} events={event_kinds} "
            f"validation={'OK' if validation['ok'] else 'FAIL'} "
            f"ref={'OK' if structure_compare['equal'] and (query_compare is None or query_compare['equal']) else 'DIFF'}"
            + (
                f" hits={query_main['hit_count']} pages={'->'.join(query_main['visit_sequence'])}"
                if query_main is not None
                else ""
            )
        )

        if not validation["ok"]:
            stop_info = {
                "first_failed_op_seq": seq,
                "kind": kind,
                "phase": phase,
                "abnormal_nodes": validation["abnormal_nodes"],
                "violations": validation["violations"],
            }
            log(
                f"[STOP] 操作 {seq} 后结构校验非空，停止推进序列；异常节点："
                f"{validation['abnormal_nodes']}"
            )
            return False

        if not structure_compare["equal"] or (
            query_compare is not None and not query_compare["equal"]
        ):
            mismatch = {
                "first_mismatch_op_seq": seq,
                "kind": kind,
                "phase": phase,
                "structure_differences": structure_compare["differences"],
                "query_differences": query_compare["differences"] if query_compare else [],
            }
            first_mismatch = mismatch
            log(f"[STOP] 操作 {seq} 与独立参考实现不一致：{mismatch}")
            return False
        return True

    # ---- 初始批：解析后的有效记录按原始行序逐条插入 -----------------------
    for event in parsed["records"]:
        key = event.key
        op_events = main_tree.insert(key, event.serial)
        library.insert_event(event, op_seq + 1)  # op_seq 在 execute_op 内自增，先占号
        ref_tree.insert(key, event.serial)
        serial_index[event.serial] = key
        ok = execute_op(
            "insert",
            "initial_batch",
            {
                "serial": event.serial,
                "line_no": event.line_no,
                "voyage_id": event.voyage_id,
                "logic_time": event.logic_time,
                "key": [event.voyage_id, event.logic_time],
                "source": "samples/ticket_events.jsonl",
            },
            op_events,
        )
        if not ok:
            break

    # ---- 脚本段：补传插入 / 撤回删除 / 范围查询 ---------------------------
    script_payload = json.loads(script_path.read_text(encoding="utf-8"))
    planned_steps = script_payload["steps"]
    executed_script_steps = 0
    if stop_info is None and first_mismatch is None:
        for step in planned_steps:
            op_kind = step["op"]
            phase = step.get("phase", op_kind)
            if op_kind == "insert":
                record = step["record"]
                event = TicketEvent(
                    serial=str(record["serial"]),
                    voyage_id=str(record["voyage_id"]),
                    dock_id=str(record.get("dock_id", "UNKNOWN_DOCK")),
                    logic_time=int(record["logic_time"]),
                    ticket_type=str(record.get("ticket_type", "UNKNOWN_TYPE")),
                    status=str(record.get("status", "UNKNOWN_STATUS")),
                )
                op_events = main_tree.insert(event.key, event.serial)
                library.insert_record_dict(record, op_seq + 1)
                ref_tree.insert(event.key, event.serial)
                serial_index[event.serial] = event.key
                ok = execute_op(
                    "insert",
                    phase,
                    {"serial": event.serial, "key": [event.voyage_id, event.logic_time],
                     "record": record},
                    op_events,
                )
            elif op_kind == "delete":
                serial = step["serial"]
                key = serial_index.get(serial)
                if key is None:
                    raise KeyError(f"撤回流水号 {serial} 不在当前索引中")
                delete_result = main_tree.delete(key)
                if not delete_result["found"]:
                    raise RuntimeError(f"主树删除未命中 {serial} / {key}")
                ref_found = ref_tree.delete(key)
                if not ref_found:
                    raise RuntimeError(f"参考树删除未命中 {serial} / {key}")
                library.mark_withdrawn(serial, op_seq + 1)
                op_events = delete_result["events"]
                ok = execute_op(
                    "delete",
                    phase,
                    {"serial": serial, "key": [key[0], key[1]], "reason": step.get("reason")},
                    op_events,
                    delete_info={
                        "removed_key": delete_result["key"],
                        "removed_serial": delete_result["removed_serial"],
                        "leaf_page": delete_result["leaf_page"],
                        "tree_path": delete_result["tree_path"],
                        "library_status_after": "WITHDRAWN",
                    },
                )
            elif op_kind == "range_query":
                voyage = step["voyage"]
                time_from = int(step["time_from"])
                time_to = int(step["time_to"])
                query_main = main_tree.range_query(voyage, time_from, time_to)
                for hit in query_main["hits"]:
                    hit["table_lookup"] = library.table_lookup_path(
                        hit["serial"], hit["tree_path"], hit["leaf_page"]
                    )
                query_ref = ref_tree.range_query(voyage, time_from, time_to)
                ok = execute_op(
                    "range_query",
                    phase,
                    {
                        "voyage": voyage,
                        "time_from": time_from,
                        "time_to": time_to,
                        "label": step.get("label"),
                    },
                    [],
                    query_main=query_main,
                    query_ref=query_ref,
                )
            else:
                raise ValueError(f"未知脚本操作类型：{op_kind}")
            executed_script_steps += 1
            if not ok:
                break

    final_validation = main_tree.validate()
    final_compare = compare_structures(main_tree, ref_tree)

    event_type_counts: dict[str, int] = {}
    for event in structural_events:
        event_type_counts[event["event"]] = event_type_counts.get(event["event"], 0) + 1

    all_validation_passed = stop_info is None and final_validation["ok"]
    all_reference_equal = first_mismatch is None and final_compare["equal"]

    validation_report = {
        "seed": seed,
        "all_operations_valid": all_validation_passed,
        "first_failure": stop_info,
        "operation_reports": validation_ops,
        "final_report": {
            key: value
            for key, value in final_validation.items()
            if key not in ("violations", "dfs_leaf_order")
        },
        "final_violations": final_validation["violations"],
    }
    _json_dump(out_dir / "validation_report.json", validation_report)

    reference_report = {
        "seed": seed,
        "independent_implementation": "ferrybtree.reference.ReferenceBTree（独立节点/流程，同策略参数）",
        "all_operations_equal": all_reference_equal,
        "first_mismatch": first_mismatch,
        "per_operation": comparison_ops,
        "final_main_fingerprint": compare_structures(main_tree, ref_tree)["main_fingerprint"],
        "final_reference_fingerprint": final_compare["reference_fingerprint"],
    }
    _json_dump(out_dir / "reference_comparison.json", reference_report)

    _json_dump(out_dir / "structural_events.json", {
        "seed": seed,
        "event_count": len(structural_events),
        "event_type_counts": event_type_counts,
        "events": structural_events,
    })
    _json_dump(out_dir / "tree_snapshots.json", {
        "seed": seed,
        "config": config.to_dict(),
        "snapshot_count": len(snapshots),
        "snapshots": snapshots,
    })
    with (out_dir / "operation_trace.jsonl").open("w", encoding="utf-8") as handle:
        for entry in trace:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    tree_text = main_tree.ascii_tree()
    (out_dir / "tree_structure_final.txt").write_text(tree_text + "\n", encoding="utf-8")

    summary = {
        "seed": seed,
        "config": config.to_dict(),
        "out_dirname": out_dirname,
        "sample_files": {
            "events": "samples/ticket_events.jsonl",
            "script": "samples/operation_script.json",
            "meta": "samples/generation_meta.json",
        },
        "input": {
            "physical_lines": parsed["line_count"],
            "accepted_records": parsed["accepted_count"],
            "error_records": parsed["error_count"],
            "error_codes": _count_codes(parsed["errors"]),
        },
        "operations": {
            "total_executed": op_seq,
            "planned_script_steps": len(planned_steps),
            "executed_script_steps": executed_script_steps,
            "trace_entries": len(trace),
        },
        "tree": {
            "root": main_tree.root,
            "height": main_tree.height(),
            "page_count": len(main_tree._reachable_pages()),
            "leaf_count": sum(1 for _ in main_tree.iter_leaf_chain()),
            "key_count": main_tree.total_keys,
            "split_events": main_tree.split_count,
            "borrow_events": main_tree.borrow_count,
            "merge_events": main_tree.merge_count,
            "root_collapse_events": main_tree.root_collapse_count,
            "structural_event_counts": event_type_counts,
        },
        "validation": {
            "all_passed": all_validation_passed,
            "first_failure_op_seq": stop_info["first_failed_op_seq"] if stop_info else None,
            "abnormal_nodes": stop_info["abnormal_nodes"] if stop_info else [],
            "final_violation_count": final_validation["violation_count"],
        },
        "reference": {
            "all_equal": all_reference_equal,
            "first_mismatch_op_seq": first_mismatch["first_mismatch_op_seq"] if first_mismatch else None,
        },
        "queries": query_summaries,
        "artifacts": ARTIFACTS + ["ticket_library.db"],
        "status": (
            "STOPPED_VALIDATION_FAILURE"
            if stop_info
            else "STOPPED_REFERENCE_MISMATCH"
            if first_mismatch
            else "COMPLETED"
        ),
    }
    _json_dump(out_dir / "run_summary.json", summary)

    report_text = render_text_report(summary, error_report, validation_report, reference_report)
    (out_dir / "report.txt").write_text(report_text, encoding="utf-8")

    library.close()
    return summary


def _count_codes(errors: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for error in errors:
        counts[error["code"]] = counts.get(error["code"], 0) + 1
    return counts


def render_text_report(
    summary: dict[str, Any],
    error_report: dict[str, Any],
    validation_report: dict[str, Any],
    reference_report: dict[str, Any],
) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("渡轮验票 B+Tree 离线索引内核 — 运行报告")
    lines.append("=" * 72)
    lines.append(f"固定种子: {summary['seed']}    状态: {summary['status']}")
    lines.append(f"配置: {json.dumps(summary['config'], ensure_ascii=False)}")
    lines.append("")
    lines.append("[1] 输入解析与错误清单")
    lines.append(
        f"  物理行 {summary['input']['physical_lines']} / 接受 "
        f"{summary['input']['accepted_records']} / 错误 {summary['input']['error_records']}"
    )
    lines.append(f"  错误码分布: {json.dumps(summary['input']['error_codes'], ensure_ascii=False)}")
    for error in error_report["errors"]:
        lines.append(f"  - 行 {error['line_no']} {error['code']}: {error['message']}")
    lines.append("")
    lines.append("[2] 操作与结构变更")
    ops = summary["operations"]
    lines.append(
        f"  执行操作 {ops['total_executed']} 个；脚本步骤 "
        f"{ops['executed_script_steps']}/{ops['planned_script_steps']}"
    )
    tree = summary["tree"]
    lines.append(
        f"  树高 {tree['height']}，存活页 {tree['page_count']}，叶页 {tree['leaf_count']}，"
        f"键数 {tree['key_count']}"
    )
    lines.append(
        f"  分裂计数 split={tree['split_events']} borrow={tree['borrow_events']} "
        f"merge={tree['merge_events']} root_collapse={tree['root_collapse_events']}"
    )
    lines.append(f"  结构事件分布: {json.dumps(tree['structural_event_counts'], ensure_ascii=False)}")
    lines.append("")
    lines.append("[3] 逐操作结构校验")
    lines.append(f"  全部操作校验通过: {summary['validation']['all_passed']}")
    if summary["validation"]["first_failure_op_seq"]:
        lines.append(
            f"  首个失败操作: {summary['validation']['first_failure_op_seq']}，"
            f"异常节点: {summary['validation']['abnormal_nodes']}"
        )
    lines.append("")
    lines.append("[4] 独立参考 B+Tree 逐操作比对")
    lines.append(f"  全部操作结构/查询一致: {summary['reference']['all_equal']}")
    if summary["reference"]["first_mismatch_op_seq"]:
        lines.append(f"  首个不一致操作: {summary['reference']['first_mismatch_op_seq']}")
    lines.append("")
    lines.append("[5] 范围查询路径摘要")
    for query in summary["queries"]:
        lines.append(
            f"  op {query['op_seq']:03d} {query['voyage']} [{query['range'][0]},{query['range'][1]}] "
            f"hits={query['hit_count']} start={query['start_leaf']} end={query['end_leaf']} "
            f"pages={','.join(query['visit_sequence'])} ref_equal={query['query_equal']}"
        )
    lines.append("")
    lines.append("[6] 产物")
    for name in summary["artifacts"]:
        lines.append(f"  output/{name}")
    lines.append("=" * 72)
    return "\n".join(lines) + "\n"
