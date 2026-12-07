"""分阶段编排：解析 -> 依赖图 -> 环检测 -> 调度 -> 诊断 -> 合并 -> 提升 -> 续算核对。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict
from typing import Dict, List, Optional, Set

from .checkpoint import CheckpointStore
from .diagnosis import diagnose, trace_root_causes
from .graph import build_graph, cyclic_batches, detect_cycles
from .merger import merge_artifacts
from .parser import load_manifests, load_rules
from .promotion import adjudicate_promotions
from .scheduler import SchedulerState, pending_batches, run_scheduler


def _cycle_dicts(cycles) -> List[dict]:
    return [
        {
            "component": list(cycle.component),
            "artifacts": list(cycle.artifacts),
            "self_loop": cycle.self_loop,
            "entries": list(cycle.entries),
        }
        for cycle in cycles
    ]


def _root_cause_dicts(causes) -> List[dict]:
    return [asdict(cause) for cause in causes]


def _promotion_dicts(verdicts) -> List[dict]:
    return [asdict(verdict) for verdict in verdicts]


def _merged_dicts(artifacts) -> List[dict]:
    return [asdict(artifact) for artifact in artifacts]


def build_report(
    graph,
    cycles,
    cyclic_set: Set[str],
    state: SchedulerState,
    diagnosis_report: Dict[str, dict],
    root_causes,
    merged_artifacts,
    verdicts,
    pending: List[str],
    rules_config: dict,
    resume: Optional[dict] = None,
) -> dict:
    """汇总全部业务要求对应的可 JSON 化裁决报告。"""
    return {
        "dependency_graph": graph.as_dict(),
        "cycle_detection": {
            "cyclic_batches": sorted(cyclic_set),
            "cycles": _cycle_dicts(cycles),
        },
        "readiness": diagnosis_report,
        "root_causes": _root_cause_dicts(root_causes),
        "merge_schedule": {
            "clock": state.clock,
            "rounds": [asdict(choice) for choice in state.choices],
            "merged_order": list(state.merged),
            "pending_batches": pending,
        },
        "unified_artifacts": _merged_dicts(merged_artifacts),
        "promotion_ledger": _promotion_dicts(verdicts),
        "rules_applied": rules_config,
        "resume_check": resume,
    }


def run_pipeline(
    input_dir: str,
    rules_dir: str,
    db_path: str,
    stop_after: Optional[int] = None,
    fresh: bool = False,
) -> dict:
    """执行一次完整（或中断后续算）裁决流水线。

    ``fresh=True`` 清空既有检查点从零开始；``stop_after`` 限制本轮新增的
    合并轮数，制造中断样本；再次调用且 ``fresh=False`` 时从检查点续算。
    """
    rules_config = load_rules(rules_dir)
    weights = rules_config.get("score_weights", {})
    manifests, duplicates, parse_errors = load_manifests(input_dir)
    graph = build_graph(manifests, duplicates, parse_errors)
    cycles = detect_cycles(graph)
    cyclic_set = cyclic_batches(cycles)

    with CheckpointStore(db_path) as store:
        if fresh:
            store.reset()
        store.mark_phase("graph_confirmed")
        store.save_graph(graph, cyclic_set)
        store.save_cycles(_cycle_dicts(cycles))

        restored = None if fresh else store.load_scheduler()
        if restored is None:
            state = SchedulerState()
        else:
            # 复制恢复状态，避免 run_scheduler 原地推进后丢失续算起点信息。
            state = SchedulerState(
                clock=restored.clock,
                round_index=restored.round_index,
                merged=list(restored.merged),
                completion_time=dict(restored.completion_time),
                first_ready_round=dict(restored.first_ready_round),
                choices=list(restored.choices),
            )
            resume_baseline = SchedulerState(
                clock=restored.clock,
                round_index=restored.round_index,
                merged=list(restored.merged),
                completion_time=dict(restored.completion_time),
                first_ready_round=dict(restored.first_ready_round),
                choices=list(restored.choices),
            )
        if restored is None:
            resume_baseline = None

        run_scheduler(
            graph,
            cyclic_set,
            weights=weights,
            state=state,
            stop_after=stop_after,
            on_round=lambda current: store.save_scheduler(
                current, pending_batches(graph, current, cyclic_set)
            ),
        )
        pending = pending_batches(graph, state, cyclic_set)
        store.mark_phase("merge_complete")
        store.save_scheduler(state, pending)

        diagnosis_report = diagnose(graph, cyclic_set, state.merged_set)
        root_causes = trace_root_causes(
            graph, diagnosis_report, cyclic_set, state.merged_set
        )
        store.mark_phase("diagnosis_complete")
        store.save_diagnosis(diagnosis_report, root_causes)

        merged_artifacts = merge_artifacts(graph, state.merged)
        verdicts = adjudicate_promotions(
            graph, merged_artifacts, state.merged_set, rules_config
        )
        store.mark_phase("promotion_complete")
        store.save_promotions(verdicts)

        resume_info: Optional[dict] = None
        unfinished = bool(pending_batches(graph, resume_baseline, cyclic_set)) if resume_baseline else False
        if resume_baseline is not None and unfinished:
            # 仅当检查点处于未完成状态时才属于真正的断点续算；
            # 已完整收敛的检查点再次启动等价于全量重放，不写续算元数据。
            resume_info = {
                "resumed_from_round": resume_baseline.round_index,
                "resumed_merged": list(resume_baseline.merged),
                "resumed_clock": resume_baseline.clock,
                "final_round": state.round_index,
                "final_clock": state.clock,
            }

    return build_report(
        graph,
        cycles,
        cyclic_set,
        state,
        diagnosis_report,
        root_causes,
        merged_artifacts,
        verdicts,
        pending,
        rules_config,
        resume=resume_info,
    )


def consistency_check(full_report: dict, resumed_report: dict) -> dict:
    """逐字段核对全量重跑与断点续算报告的一致性。"""
    comparable_keys = [
        "dependency_graph",
        "cycle_detection",
        "readiness",
        "root_causes",
        "merge_schedule",
        "unified_artifacts",
        "promotion_ledger",
    ]
    mismatches: List[dict] = []
    for key in comparable_keys:
        if full_report.get(key) != resumed_report.get(key):
            mismatches.append({"section": key, "full": full_report.get(key), "resumed": resumed_report.get(key)})
    result = {
        "identical": not mismatches,
        "compared_sections": comparable_keys,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "resume_meta": resumed_report.get("resume_check"),
    }
    return result


def write_report(report: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
