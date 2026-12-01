"""冲突重估消解与待人工确认清单生成（需求 6）。

对每条冲突尝试“仅调整一个来源的偏差并重判”：候选偏移必须落在该来源
锚点证据区间内（含锚点候选值与区间整数网格），调整后全图重判且不引入
新冲突，才判定为 ``RESOLVED_BY_REESTIMATE`` 并记录重估证据。

无法通过任一单来源偏差调整消解的冲突（约束环、锚点不足、同源不变量、
调整区间不足以消除倒挂）进入 ``MANUAL_REVIEW``，并给出候选解释与各自
所需的额外证据。
"""

from __future__ import annotations
import copy
from typing import Any, Dict, List, Optional, Tuple

from .pipeline import analyze

MAX_GRID_SPAN = 20000


MANUAL_CANDIDATES = {
    "SAME_SOURCE": [
        {"code": "REGISTRATION_TIMESTAMP_ERROR",
         "explanation": "开始与完成由同一终端/同一恒定时钟登记，常数偏移不改变同源先后，"
                        "倒挂更可能来自某条时刻录入错误或重复登记覆盖。",
         "needed_evidence": ["班组纸质作业单/签字记录", "终端操作日志与录入人核实",
                             "同作业对象的其他终端登记"]},
        {"code": "EVENT_MISATTRIBUTION",
         "explanation": "事件可能被登记到错误的作业对象或错误终端，导致归并后的相位代表时刻错位。",
         "needed_evidence": ["航班作业对象与别名映射表", "终端归属/领用台账",
                             "现场班组长确认"]},
    ],
    "CROSS_EDGE": [
        {"code": "REGISTRATION_TIMESTAMP_ERROR",
         "explanation": "某班组终端的一条边界时刻存在录入错误（秒级以上），超出锚点证据可解释范围。",
         "needed_evidence": ["该班组原始作业单据", "终端本地操作日志", "当事人/班组长核实"]},
        {"code": "CLOCK_JUMP_AFTER_ANCHORS",
         "explanation": "来源时钟可能在班次锚点之后发生跳变或持续漂移，使锚点估计区间无法覆盖事件时刻。",
         "needed_evidence": ["该终端班次内对时/NTP 日志", "补充同班次锚点事件",
                             "终端时钟配置与重启记录"]},
        {"code": "REAL_SEQUENCE_VIOLATION",
         "explanation": "作业现场可能确实未按 SOP 先后执行（如牵引早于配餐撤车），属于真实因果违规。",
         "needed_evidence": ["现场调度记录/对讲机录音", "机位监控或车辆轨迹复核",
                             "运行指挥部门确认"]},
    ],
    "UNCALIBRATED": [
        {"code": "INSUFFICIENT_ANCHORS",
         "explanation": "该来源同班锚点观测少于标定下限，按规则不得强行给出偏差，时刻无法归一核对。",
         "needed_evidence": ["补采该来源同班次至少 3 个共同锚点事件", "基准终端对时记录"]},
        {"code": "SOURCE_IDENTITY_MISSING",
         "explanation": "记录缺少来源时钟标识或来源未登记，无法确定时钟偏差归属。",
         "needed_evidence": ["终端标识与时钟台账", "来源补登记及历史偏差记录"]},
    ],
    "CYCLE": [
        {"code": "CONSTRAINT_DECLARATION_CONFLICT",
         "explanation": "作业约束声明本身互相矛盾（如航班级追加声明与 SOP 形成闭环），偏序不可满足。",
         "needed_evidence": ["SOP 作业标准与约束声明审批记录", "当班调度发布的临时约束",
                             "规则维护方确认"]},
        {"code": "ALIAS_OR_MERGE_ERROR",
         "explanation": "别名解析或对象归并可能把不同逻辑作业节点错误合并/连边，制造了假环。",
         "needed_evidence": ["作业对象别名表", "航班作业单与对象归属核对",
                             "重复/拆分登记原始记录"]},
    ],
}


def _candidate_offsets(bias_record: Dict[str, Any], delta_rows: List[Dict[str, Any]]) -> List[int]:
    cur = bias_record.get("offset_ms")
    candidates = set()
    if isinstance(cur, int):
        candidates.add(cur)
    interval = bias_record.get("evidence_interval_ms")
    anchor_deltas = [r["delta_ms"] for r in delta_rows]
    candidates.update(anchor_deltas)
    if isinstance(interval, list) and len(interval) == 2 and interval[0] is not None:
        lo, hi = int(interval[0]), int(interval[1])
        if 0 <= hi - lo <= MAX_GRID_SPAN:
            candidates.update(range(lo, hi + 1))
    ordered = sorted(candidates, key=lambda v: (abs(v - (cur if isinstance(cur, int) else v)), v))
    return ordered


def _rep_source(conflict: Dict[str, Any], side_index: int) -> Optional[str]:
    chain = conflict.get("evidence_chain", {}).get("normalized_times", [])
    if len(chain) <= side_index:
        return None
    milestone = chain[side_index]
    rep_uid = milestone.get("rep_event_uid")
    for member in milestone.get("members", []):
        if member["event_uid"] == rep_uid and member.get("source_id"):
            return member["source_id"]
    sources = milestone.get("source_ids", [])
    return sources[0] if sources else None


def _try_resolve_conflict(conflict: Dict[str, Any], events, catalog, decls,
                          effective_bias: Dict[str, Dict[str, Any]], delta_rows,
                          current_ids: set) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """返回 (resolution 或 None, 尝试记录列表)。"""
    attempts: List[Dict[str, Any]] = []
    if conflict["class"] != "TIME_INVERSION":
        return None, attempts

    source_a = _rep_source(conflict, 0)
    source_b = _rep_source(conflict, 1)
    candidate_sources = []
    for sid in (source_a, source_b):
        if sid and sid not in candidate_sources:
            candidate_sources.append(sid)

    if conflict.get("same_source_invariant") and len(candidate_sources) == 1:
        attempts.append({"source_id": candidate_sources[0], "skipped": "SAME_SOURCE_ORDER_INVARIANT",
                         "candidates_tried": 0, "feasible": False})
        return None, attempts

    target_id = conflict["conflict_id"]
    for sid in candidate_sources:
        record = effective_bias.get(sid)
        if not record or record.get("status") != "CALIBRATED" or not isinstance(
                record.get("offset_ms"), int):
            attempts.append({"source_id": sid, "skipped": "SOURCE_NOT_CALIBRATED",
                             "candidates_tried": 0, "feasible": False})
            continue
        before = int(record["offset_ms"])
        candidates = _candidate_offsets(record, delta_rows.get(sid, []))
        tried = 0
        for candidate in candidates:
            tried += 1
            if candidate == before:
                continue
            trial_bias = copy.deepcopy(effective_bias)
            trial_bias[sid]["offset_ms"] = candidate
            trial_bundle = analyze(events, catalog, decls, trial_bias, delta_rows)
            trial_ids = {c["conflict_id"] for c in trial_bundle["judgment"]["conflicts"]}
            target_gone = target_id not in trial_ids
            no_new = trial_ids <= current_ids
            edge_status = None
            for ev in trial_bundle["judgment"]["edge_evaluations"]:
                if ev["edge_id"] == conflict.get("edge_id"):
                    edge_status = ev["time_status"]
            if target_gone and no_new and edge_status in ("OK", "TIED"):
                resolution = {
                    "resolution_id": "RS-" + target_id.replace("CF-", ""),
                    "conflict_id": target_id,
                    "flight_no": conflict["flight_no"],
                    "title": conflict["title"],
                    "source_id": sid,
                    "offset_before_ms": before,
                    "offset_after_ms": candidate,
                    "adjustment_ms": candidate - before,
                    "candidate_basis": "ANCHOR_INTERVAL_REESTIMATE",
                    "anchor_interval_ms": record.get("evidence_interval_ms"),
                    "anchor_ids": record.get("anchor_ids", []),
                    "rejected_outliers": record.get("rejected_outliers", []),
                    "rejudged_edge_status": edge_status,
                    "candidates_tried": tried,
                }
                attempts.append({"source_id": sid, "candidates_tried": tried,
                                 "chosen_offset_ms": candidate, "feasible": True})
                return resolution, attempts
        attempts.append({"source_id": sid, "candidates_tried": tried, "feasible": False,
                         "range_ms": record.get("evidence_interval_ms")})
    return None, attempts


def resolve_all(events: List[Dict[str, Any]], catalog: Dict[str, Any],
                decls: List[Dict[str, Any]], bias_records: Dict[str, Dict[str, Any]],
                delta_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None
                ) -> Dict[str, Any]:
    delta_rows = delta_rows or {}
    effective = copy.deepcopy(bias_records)
    for sid, record in effective.items():
        record.setdefault("robust_offset_ms", record.get("offset_ms"))

    first_bundle = analyze(events, catalog, decls, effective, delta_rows)
    original_conflicts = {c["conflict_id"]: c for c in first_bundle["judgment"]["conflicts"]}

    resolutions: List[Dict[str, Any]] = []
    attempt_log: Dict[str, List[Dict[str, Any]]] = {}
    resolved_ids: set = set()

    for _iteration in range(8):
        bundle = analyze(events, catalog, decls, effective, delta_rows)
        current_ids = {c["conflict_id"] for c in bundle["judgment"]["conflicts"]}
        applied_any = False
        for conflict in list(bundle["judgment"]["conflicts"]):
            if conflict["conflict_id"] in resolved_ids:
                continue
            resolution, attempts = _try_resolve_conflict(
                conflict, events, catalog, decls, effective, delta_rows, current_ids)
            attempt_log[conflict["conflict_id"]] = attempts
            if resolution:
                sid = resolution["source_id"]
                effective[sid]["offset_ms"] = resolution["offset_after_ms"]
                effective[sid]["reestimated"] = {
                    "from_ms": resolution["offset_before_ms"],
                    "to_ms": resolution["offset_after_ms"],
                    "resolution_id": resolution["resolution_id"],
                    "basis": resolution["candidate_basis"],
                }
                resolutions.append(resolution)
                resolved_ids.add(conflict["conflict_id"])
                applied_any = True
                break  # 应用一个单来源调整后全图重判
        if not applied_any:
            break

    final_bundle = analyze(events, catalog, decls, effective, delta_rows)
    final_conflicts = final_bundle["judgment"]["conflicts"]

    manual_items: List[Dict[str, Any]] = []
    for conflict in final_conflicts:
        cid = conflict["conflict_id"]
        if cid in resolved_ids:
            continue
        if conflict["class"] == "PARTIAL_ORDER_CONFLICT":
            candidate_key = "CYCLE"
        elif conflict["class"] == "EVIDENCE_GAP":
            candidate_key = "UNCALIBRATED"
        elif conflict.get("same_source_invariant"):
            candidate_key = "SAME_SOURCE"
        else:
            candidate_key = "CROSS_EDGE"
        manual_items.append({
            "manual_id": "MAN-" + cid.replace("CF-", ""),
            "conflict_id": cid,
            "class": conflict["class"],
            "kind": conflict.get("kind"),
            "flight_no": conflict.get("flight_no"),
            "title": conflict["title"],
            "evidence_chain": conflict["evidence_chain"],
            "resolution_attempts": attempt_log.get(cid, []),
            "candidate_explanations": MANUAL_CANDIDATES[candidate_key],
            "status": "PENDING_HUMAN_CONFIRMATION",
        })

    resolved_items = []
    for resolution in resolutions:
        original = original_conflicts.get(resolution["conflict_id"], {})
        resolved_items.append({
            **resolution,
            "original_conflict_title": original.get("title"),
            "original_class": original.get("class"),
            "flight_no": resolution.get("flight_no") or original.get("flight_no"),
            "post_rejudge": "CONSISTENT",
        })

    reestimate_report = []
    for cid, original in original_conflicts.items():
        is_resolved = cid in resolved_ids
        reestimate_report.append({
            "conflict_id": cid,
            "flight_no": original.get("flight_no"),
            "class": original["class"],
            "kind": original.get("kind"),
            "resolvable_by_single_source_reestimation": is_resolved,
            "disposition": "RESOLVED_BY_REESTIMATE" if is_resolved else "MANUAL_REVIEW",
            "attempts": attempt_log.get(cid, []),
            "resolution": next((r for r in resolved_items
                                 if r["conflict_id"] == cid), None),
        })
    reestimate_report.sort(key=lambda r: r["conflict_id"])

    return {
        "bias_records": effective,
        "bundle": final_bundle,
        "resolved": resolved_items,
        "manual": manual_items,
        "reestimate_report": reestimate_report,
        "original_conflicts": list(original_conflicts.values()),
    }
