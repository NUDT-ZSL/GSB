"""端到端裁决管线与报告组装。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .advice import build_adjudicated_rows, build_advice_items
from .conflicts import build_conflict_analysis, detect_precedence_cycles
from .dependency import ServiceDependencyGraph
from .loader import (
    extract_change_records,
    load_json,
    load_window_dir,
    normalize_changes,
    parse_window,
)
from .models import Batch, WindowSpec
from .models import ConflictType
from .ordering import order_batch_members, verify_plan
from .resources import ResourceRegistry
from .solver import solve_batches, split_ordered_for_capacity

REPORT_VERSION = "1.0"


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def batch_uid(member_ids: list[str]) -> str:
    return "B-" + hashlib.sha1(
        "|".join(sorted(member_ids)).encode("utf-8")).hexdigest()[:12]


def input_fingerprint_from_dir(directory: Path) -> str:
    parts = []
    for name in ("window.json", "changes.json", "dependencies.json", "resources.json"):
        path = directory / name
        if path.exists():
            parts.append(name + ":" + path.read_bytes().hex())
    return sha256_text("\n".join(parts))


def adjudicate_docs(
    window_doc: dict[str, Any],
    changes_doc: Any,
    dependencies_doc: dict[str, Any],
    resources_doc: dict[str, Any],
    input_fingerprint: str | None = None,
) -> "AdjudicationResult":
    """对内存中的四份输入文档执行完整裁决（增量/全量共用同一内核）。"""
    window = parse_window(window_doc)
    service_graph = ServiceDependencyGraph(dependencies_doc)
    resource_registry = ResourceRegistry(resources_doc)
    records = extract_change_records(changes_doc)
    changes, invalid = normalize_changes(records, window, service_graph)
    loaded = {
        "dir": None,
        "window": window,
        "window_doc": window_doc,
        "changes_doc": changes_doc,
        "records": records,
        "dependencies_doc": dependencies_doc,
        "resources_doc": resources_doc,
        "service_graph": service_graph,
        "resource_registry": resource_registry,
        "changes": changes,
        "invalid": invalid,
    }
    return adjudicate_loaded(loaded, input_fingerprint=input_fingerprint)


def adjudicate_dir(window_dir: str | Path) -> "AdjudicationResult":
    directory = Path(window_dir)
    loaded = load_window_dir(directory)
    fingerprint = input_fingerprint_from_dir(directory)
    return adjudicate_loaded(loaded, input_fingerprint=fingerprint)


class AdjudicationResult:
    def __init__(self, loaded: dict[str, Any], input_fingerprint: str | None = None):
        self.loaded = loaded
        self.window: WindowSpec = loaded["window"]
        self.changes = loaded["changes"]
        self.invalid = loaded["invalid"]
        self.service_graph = loaded["service_graph"]
        self.resource_registry = loaded["resource_registry"]
        self.input_fingerprint = input_fingerprint or sha256_text(
            canonical_json(loaded.get("records", [])))

        self.changes_by_id = {c.change_id: c for c in self.changes}
        self.analysis = build_conflict_analysis(
            self.changes, self.window, self.service_graph, self.resource_registry)

        # 偏序环检测：环节点不参与批次求解，转入处置建议
        cycle_lists = detect_precedence_cycles(
            [c.change_id for c in self.changes], self.analysis.preds, self.analysis.succs)
        self.cycle_nodes: set[str] = set()
        self.cycle_by_node: dict[str, list[str]] = {}
        for cycle in cycle_lists:
            for node in cycle[:-1] if cycle and cycle[-1] == cycle[0] else cycle:
                self.cycle_nodes.add(node)
                self.cycle_by_node.setdefault(node, cycle)

        self.unplaced: dict[str, dict[str, Any]] = {}
        for node in sorted(self.cycle_nodes):
            self.unplaced[node] = {
                "reason_code": "precedence_cycle",
                "reason": "变更依赖/显式先后声明形成偏序环",
                "cycle": self.cycle_by_node[node],
            }

        self.solve = solve_batches(self.changes, self.analysis, self.cycle_nodes)

        # 求解器赋值编号可能不连续，按序重编号为 1..m
        raw_values = sorted(set(self.solve.assignments.values()))
        renumber = {old: new for new, old in enumerate(raw_values, start=1)}
        groups: dict[int, list[str]] = {new: [] for new in range(1, len(raw_values) + 1)}
        for cid, old_idx in self.solve.assignments.items():
            groups[renumber[old_idx]].append(cid)
        for idx in groups:
            groups[idx].sort(key=lambda cid: (
                self.changes_by_id[cid].planned_start_minute
                if self.changes_by_id[cid].planned_start_minute is not None else 10**9,
                cid))

        # 批内排序 + 容量切分 -> 最终批次
        self.batches: list[Batch] = []
        self.order_notes: list[dict[str, Any]] = []
        for group_index in sorted(groups):
            member_ids = groups[group_index]
            ordered_ids, order_notes = order_batch_members(
                member_ids, self.changes_by_id, self.analysis)
            self.order_notes.extend(order_notes)
            segments, overlong, split_trace = split_ordered_for_capacity(
                ordered_ids, self.changes_by_id, self.window)
            for cid in overlong:
                duration = self.changes_by_id[cid].duration_minutes or 0
                self.unplaced[cid] = {
                    "reason_code": "duration_exceeds_window",
                    "reason": f"变更时长 {duration} 分钟超过窗口长度 {self.window.minutes} 分钟",
                    "duration_minutes": duration,
                    "window_minutes": self.window.minutes,
                }
            for seg_index, segment in enumerate(segments):
                if not segment:
                    continue
                duration_sum = sum(self.changes_by_id[c].duration_minutes or 0
                                   for c in segment)
                span = max(self.changes_by_id[c].duration_minutes or 0 for c in segment)
                batch_index = len(self.batches) + 1
                notes: list[str] = []
                split_here = [t for t in split_trace
                              if t.get("new_segment_start") == segment[0]]
                is_split = len(segments) > 1
                if is_split:
                    notes.append(
                        f"容量切分：原求解批次 {group_index} 因串行累计时长超 "
                        f"{self.window.minutes} 分钟被拆为 {len(segments)} 个批次")
                    if split_here:
                        notes.append(json.dumps(split_here[0], ensure_ascii=False))
                for note_group in order_notes:
                    for note in note_group.get("notes", []):
                        notes.append(note.get("message", str(note)))
                self.batches.append(Batch(
                    batch_uid=batch_uid(segment),
                    batch_index=batch_index,
                    change_ids=list(segment),
                    ordered_change_ids=list(segment),
                    duration_minutes=duration_sum,
                    span_minutes=span,
                    capacity_ok=duration_sum <= self.window.minutes,
                    capacity_split=is_split,
                    notes=notes,
                ))

        self.placed_ids = {cid for b in self.batches for cid in b.change_ids}
        self.verification = verify_plan(
            self.batches, self.changes_by_id, self.analysis,
            self.window.minutes, self.placed_ids)

        self.advice = build_advice_items(
            self.changes_by_id, self.analysis, self.unplaced, self.window.minutes)
        advice_by_change = {item.change_id: item for item in self.advice}
        batch_index_by_change: dict[str, int] = {}
        intra_position_by_change: dict[str, int] = {}
        for batch in self.batches:
            for pos, cid in enumerate(batch.ordered_change_ids, start=1):
                batch_index_by_change[cid] = batch.batch_index
                intra_position_by_change[cid] = pos
        self.adjudicated_rows = build_adjudicated_rows(
            self.changes, batch_index_by_change, intra_position_by_change, advice_by_change)
        self.batch_index_by_change = batch_index_by_change
        self.intra_position_by_change = intra_position_by_change

        self.result_fingerprint = sha256_text(canonical_json(self.report_core()))

    # ---- 报告 ----
    def summary(self) -> dict[str, Any]:
        type_counts = {t.value: 0 for t in ConflictType}
        for pair in self.analysis.pairs:
            for t in pair.conflict_types:
                type_counts[t] = type_counts.get(t, 0) + 1
        primary_counts: dict[str, int] = {}
        for pair in self.analysis.pairs:
            primary_counts[pair.primary_type] = primary_counts.get(pair.primary_type, 0) + 1
        return {
            "window_id": self.window.window_id,
            "window_minutes": self.window.minutes,
            "applications_total": len(self.changes) + len(self.invalid),
            "valid_changes": len(self.changes),
            "invalid_applications": len(self.invalid),
            "conflict_pairs": len(self.analysis.pairs),
            "conflict_type_edge_counts": type_counts,
            "primary_type_counts": primary_counts,
            "connected_components": len(self.analysis.components),
            "precedence_edges": len(self.analysis.precedence_edges),
            "dependency_cycles": self.service_graph.cycles,
            "precedence_cycle_nodes": sorted(self.cycle_nodes),
            "min_conflict_batches_proven": self.solve.min_conflict_batches,
            "ordered_min_batches": self.solve.ordered_min_batches,
            "solve_optimal_proven": self.solve.optimal_proven,
            "planned_batches": len(self.batches),
            "scheduled_changes": len(self.placed_ids),
            "unscheduled_changes": len(self.advice),
            "order_verification_ok": self.verification.ok,
            "verification_violations": len(self.verification.violations),
        }

    def report_core(self) -> dict[str, Any]:
        """参与指纹的确定性核心内容（不含运行时间戳）。"""
        return {
            "report_version": REPORT_VERSION,
            "window": {
                "window_id": self.window.window_id,
                "start_iso": self.window.start_iso,
                "minutes": self.window.minutes,
                "rules": self.window.rules,
                "source": self.window.source,
            },
            "normalized_changes": [c.to_dict() for c in sorted(
                self.changes, key=lambda c: c.change_id)],
            "invalid_applications": [i.to_dict() for i in self.invalid],
            "conflict_analysis": self.analysis.to_dict(),
            "batch_solve": self.solve.to_dict(),
            "batches": [b.to_dict() for b in self.batches],
            "order_verification": self.verification.to_dict(),
            "advice": [a.to_dict() for a in self.advice],
            "adjudicated_changes": self.adjudicated_rows,
            "unplaced": self.unplaced,
            "summary": self.summary(),
        }

    def to_report_dict(self) -> dict[str, Any]:
        report = self.report_core()
        report["input_fingerprint"] = self.input_fingerprint
        report["result_fingerprint"] = self.result_fingerprint
        report["dependency_registry"] = self.service_graph.to_dict()
        report["resource_registry"] = self.resource_registry.to_dict()
        return report


def write_report(result: AdjudicationResult, out_path: str | Path) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result.to_report_dict(), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return path


def adjudicate_loaded(loaded: dict[str, Any],
                      input_fingerprint: str | None = None) -> AdjudicationResult:
    """由 load_window_dir/adjudicate_docs 组装的 loaded 字典执行裁决。"""
    return AdjudicationResult(loaded, input_fingerprint=input_fingerprint)
