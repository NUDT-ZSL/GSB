"""Core verification orchestration: interval matching + exact coverage."""

from __future__ import annotations

import re
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from typing import Any

import numpy as np

from . import GAP_CAUSE_LABELS
from .coverage import evaluate_position_coverage
from .intervals import VersionIndex, build_indexes, day_ordinal, ordinal_to_day
from .loader import SampleSet

CONSISTENT = "一致"
MISMATCH = "错版"
UNADJUDICATED = "无法裁定"
LABEL_SUPPORT = "支持"
LABEL_PARTIAL = "部分支持"
LABEL_UNSUPPORTED = "不支持"


def natural_doc_key(doc_id: str) -> list[Any]:
    parts = re.split(r"(\d+)", str(doc_id))
    return [int(part) if part.isdigit() else part for part in parts]


def interval_pair(ordinal_start: float, ordinal_end: float) -> list[str | None]:
    return [ordinal_to_day(ordinal_start), ordinal_to_day(ordinal_end)]


def intervals_disjoint_gap(a_start: float, a_end: float, b_start: float, b_end: float) -> dict[str, Any] | None:
    if max(a_start, b_start) < min(a_end, b_end):
        return None
    if a_end <= b_start:
        return {"conflict_start": ordinal_to_day(a_end), "conflict_end": ordinal_to_day(b_start),
                "gap_days": int(b_start - a_end)}
    return {"conflict_start": ordinal_to_day(b_end), "conflict_end": ordinal_to_day(a_start),
            "gap_days": int(a_start - b_end)}


def build_timeline(versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    ordered = sorted(
        versions,
        key=lambda record: (
            natural_doc_key(record["doc_id"]),
            day_ordinal(record["effective_from"]) or 0,
            str(record["version_no"]),
        ),
    )
    for record in ordered:
        end_value = record.get("effective_to")
        rows.append(
            {
                "doc_id": record["doc_id"],
                "doc_type": record.get("doc_type"),
                "title": record.get("title", ""),
                "version_no": record["version_no"],
                "version_label": record.get("version_label", ""),
                "effective_from": record["effective_from"],
                "effective_to": end_value,
                "interval": [record["effective_from"], end_value],
                "open_ended": end_value in (None, ""),
                "clause_count": len(record.get("provisions") or []),
            }
        )
    return rows


def evaluate_relation(relation: dict[str, Any], indexes: dict[str, VersionIndex]) -> dict[str, Any]:
    rel_id = str(relation["rel_id"])
    src_id = str(relation["citing_doc_id"])
    dst_id = str(relation["cited_doc_id"])
    citation_time = str(relation["citation_time"])
    src_index = indexes.get(src_id)
    dst_index = indexes.get(dst_id)

    src_interval: tuple[float, float] | None = None
    src_version_no: str | None = None
    src_basis = ""
    explicit_version = relation.get("citing_version")
    if explicit_version and src_index is not None:
        explicit_interval = src_index.interval_of(str(explicit_version))
        if explicit_interval is not None:
            src_interval = explicit_interval
            src_version_no = str(explicit_version)
            src_basis = f"关系记录显式指定引用方版本 {src_id}/{explicit_version} 的生效区间"
    if src_interval is None and src_index is not None:
        src_match = src_index.match(citation_time)
        if src_match is not None:
            src_version_no = str(src_match["version_no"])
            src_interval = src_index.interval_of(src_version_no)
            src_basis = (
                f"引用时刻 {citation_time} 半开命中引用方 {src_id}/{src_version_no} "
                f"区间 {interval_pair(*src_interval)}"
            )

    candidates: list[dict[str, Any]] = []
    connectable = False
    conflict: dict[str, Any] | None = None
    failure_reason = ""
    if dst_index is None:
        failure_reason = f"被引文献编号 {dst_id} 在版本登记库中不存在"
    elif src_interval is None:
        failure_reason = f"引用方 {src_id} 在引用时刻 {citation_time} 无任何生效版本区间"
    else:
        overlap_mask = dst_index.overlap_mask(src_interval[0], src_interval[1])
        for position, version in enumerate(dst_index.versions):
            overlaps = bool(overlap_mask[position])
            connectable = connectable or overlaps
            candidates.append(
                {
                    "cited_version": dst_index.version_nos[position],
                    "interval": interval_pair(dst_index.starts[position], dst_index.ends[position]),
                    "overlaps_citing_interval": overlaps,
                }
            )
        if not connectable:
            conflict = dst_index.nearest_gap(src_interval[0], src_interval[1])
            failure_reason = (
                f"引用方区间 {interval_pair(*src_interval)} 与被引 {dst_id} 的全部候选版本区间均不相交"
            )

    return {
        "rel_id": rel_id,
        "citing_doc_id": src_id,
        "cited_doc_id": dst_id,
        "relation_kind": relation.get("relation_kind", ""),
        "citation_time": citation_time,
        "citing_version": src_version_no,
        "citing_interval": interval_pair(*src_interval) if src_interval else None,
        "citing_interval_basis": src_basis,
        "cited_doc_exists": dst_index is not None,
        "cited_candidate_intervals": candidates,
        "connectable": connectable,
        "conflict": conflict,
        "conflict_start": conflict["conflict_start"] if conflict else None,
        "conflict_end": conflict["conflict_end"] if conflict else None,
        "failure_reason": failure_reason,
        "note": relation.get("note", ""),
    }


def build_adjacency(relations: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    adjacency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for relation in relations:
        adjacency[str(relation["citing_doc_id"])].append(relation)
    for node_relations in adjacency.values():
        node_relations.sort(key=lambda rel: (str(rel["rel_id"]), str(rel["cited_doc_id"])))
    return dict(adjacency)


def find_chain_path(
    adjacency: dict[str, list[dict[str, Any]]], target_doc_id: str, cited_doc_id: str
) -> list[dict[str, Any]] | None:
    if target_doc_id == cited_doc_id:
        return []
    previous: dict[str, tuple[str | None, dict[str, Any] | None]] = {target_doc_id: (None, None)}
    queue = deque([target_doc_id])
    while queue:
        node = queue.popleft()
        for relation in adjacency.get(node, []):
            next_node = str(relation["cited_doc_id"])
            if next_node in previous:
                continue
            previous[next_node] = (node, relation)
            if next_node == cited_doc_id:
                path: list[dict[str, Any]] = []
                cursor = cited_doc_id
                while cursor != target_doc_id:
                    parent, edge = previous[cursor]
                    assert edge is not None and parent is not None
                    path.append(edge)
                    cursor = parent
                path.reverse()
                return path
            queue.append(next_node)
    return None


def _hit_basis(time_value: str, index: VersionIndex, matched_version: dict[str, Any]) -> str:
    ordinal = day_ordinal(time_value)
    mask = index.containment_mask(ordinal)
    hit_count = int(mask.sum())
    version_no = str(matched_version["version_no"])
    interval = index.interval_of(version_no)
    return (
        f"半开区间匹配（NumPy 掩码 start<=t<end）：引用时刻 {time_value} 在 {index.doc_id} 的 "
        f"{len(index.versions)} 个版本中命中 {hit_count} 个，裁定 {index.doc_id}/{version_no}，"
        f"区间 {interval_pair(*interval)}"
    )


def trace_hops(
    path: list[dict[str, Any]],
    indexes: dict[str, VersionIndex],
    relation_checks: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    hops: list[dict[str, Any]] = []
    hard_breaks: list[dict[str, Any]] = []
    for order, relation in enumerate(path, start=1):
        rel_id = str(relation["rel_id"])
        time_value = str(relation["citation_time"])
        from_id = str(relation["citing_doc_id"])
        to_id = str(relation["cited_doc_id"])
        cited_index = indexes.get(to_id)
        citing_index = indexes.get(from_id)
        matched = cited_index.match(time_value) if cited_index is not None else None
        citing_matched = citing_index.match(time_value) if citing_index is not None else None

        anomaly_flag = "none"
        anomaly_reason = ""
        if cited_index is None:
            anomaly_flag = "cited_doc_missing"
            anomaly_reason = f"被引文献 {to_id} 不在版本登记库中"
            hard_breaks.append({"hop_order": order, "rel_id": rel_id, "reason": anomaly_reason})
        elif matched is None:
            anomaly_flag = "outside_all_intervals"
            intervals_text = "；".join(
                f"{number}{interval_pair(cited_index.starts[i], cited_index.ends[i])}"
                for i, number in enumerate(cited_index.version_nos)
            )
            anomaly_reason = (
                f"引用时刻 {time_value} 落在 {to_id} 任何版本半开区间之外"
                f"（候选区间：{intervals_text}）"
            )
            hard_breaks.append({"hop_order": order, "rel_id": rel_id, "reason": anomaly_reason})
        else:
            pairs = cited_index.switch_pairs_at(time_value)
            if pairs:
                anomaly_flag = "boundary_switch_point"
                pair_text = "；".join(
                    f"{pair['ending_version']} 失效 / {pair['starting_version']} 生效" for pair in pairs
                )
                anomaly_reason = (
                    f"引用时刻 {time_value} 落在 {to_id} 相邻版本切换点（{pair_text}）；"
                    f"按半开区间 [from,to) 切换日归入新版 {matched['version_no']}，该跳标记为边界异常"
                )

        matched_interval = None
        hit_basis = ""
        if matched is not None and cited_index is not None:
            matched_interval = interval_pair(*cited_index.interval_of(str(matched["version_no"])))
            hit_basis = _hit_basis(time_value, cited_index, matched)

        check = relation_checks.get(rel_id, {})
        hops.append(
            {
                "hop_order": order,
                "rel_id": rel_id,
                "from_doc_id": from_id,
                "to_doc_id": to_id,
                "relation_time": time_value,
                "citing_version_at_time": str(citing_matched["version_no"]) if citing_matched else None,
                "matched_version": str(matched["version_no"]) if matched else None,
                "matched_interval": matched_interval,
                "hit_basis": hit_basis,
                "anomaly_flag": anomaly_flag,
                "anomaly_reason": anomaly_reason,
                "edge_connectable": check.get("connectable"),
                "edge_conflict_start": check.get("conflict_start"),
                "edge_conflict_end": check.get("conflict_end"),
            }
        )
    return hops, hard_breaks


def _version_interval_text(index: VersionIndex | None, version_no: str | None) -> str:
    if index is None or not version_no:
        return "区间未知"
    interval = index.interval_of(version_no)
    return "区间 " + str(interval_pair(*interval)) if interval else "版本未登记区间"


def _make_suggestion(
    citation: dict[str, Any],
    kind: str,
    action: str,
    target_version: str | None,
    index: VersionIndex | None,
    basis: str,
    requires_reword: bool,
) -> dict[str, Any]:
    interval = index.interval_of(target_version) if index is not None and target_version else None
    return {
        "citation_id": str(citation["citation_id"]),
        "answer_id": str(citation.get("answer_id", "")),
        "doc_id": str(citation["doc_id"]),
        "kind": kind,
        "action": action,
        "target_version": target_version,
        "interval_start": interval_pair(*interval)[0] if interval else None,
        "interval_end": interval_pair(*interval)[1] if interval else None,
        "hit_basis": basis,
        "requires_reword": requires_reword,
    }


def adjudicate_citation(
    citation: dict[str, Any],
    answer: dict[str, Any] | None,
    indexes: dict[str, VersionIndex],
    adjacency: dict[str, list[dict[str, Any]]],
    relation_checks: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    citation_id = str(citation["citation_id"])
    doc_id = str(citation["doc_id"])
    target_doc_id = str(citation["target_doc_id"])
    answer_version = str(citation["answer_version"])
    cited_position = citation.get("cited_position")
    claim = str(citation.get("claim", ""))
    t_ref = str(citation.get("citation_time") or (answer or {}).get("answer_time") or "")
    doc_index = indexes.get(doc_id)
    target_index = indexes.get(target_doc_id)

    verdict: dict[str, Any] = {
        "citation_id": citation_id,
        "answer_id": str(citation.get("answer_id", "")),
        "target_doc_id": target_doc_id,
        "doc_id": doc_id,
        "answer_version": answer_version,
        "cited_position": cited_position,
        "citation_time": t_ref,
        "claim": claim,
        "scenario_tags": citation.get("scenario_tags", []),
        "adjudication_status": "ruled",
        "gap_cause": None,
        "gap_cause_label": None,
        "first_break_record_id": None,
        "first_break_rel_id": None,
        "path_rel_ids": [],
        "hops": [],
        "hard_breaks": [],
        "adjudicated_version": None,
        "adjudicated_interval": None,
        "ruling_basis": "",
        "chain_terminal_version": None,
        "chain_ruling_version": None,
        "chain_drift": False,
        "consistency": UNADJUDICATED,
        "version_mismatch": False,
        "mismatch_reason": "",
        "interval_unconnectable": False,
        "unconnectable_evidence": [],
        "classification_priority_note": "",
        "support": None,
        "suggestion": None,
    }

    if doc_index is None:
        verdict["adjudication_status"] = "gap"
        verdict["gap_cause"] = "doc_not_found"
        verdict["gap_cause_label"] = GAP_CAUSE_LABELS["doc_not_found"]
        verdict["first_break_record_id"] = citation_id
        verdict["consistency"] = UNADJUDICATED
        verdict["support"] = evaluate_position_coverage(None, cited_position, claim).to_dict()
        verdict["support"]["support_reason"] = (
            f"回答给出的文献编号 {doc_id} 在版本登记库中不存在，无法定位版本与条款正文；"
            "按不支持留痕"
        )
        verdict["suggestion"] = _make_suggestion(
            citation, "fix_doc_id",
            f"核对引证 {citation_id} 给出的文献编号 {doc_id}：该编号在版本登记库中不存在，"
            "需更正为库内真实文献编号后再走版本裁定",
            None, None, f"文献存在性检查：{doc_id} 无任何版本登记记录", True,
        )
        return verdict

    path = find_chain_path(adjacency, target_doc_id, doc_id)
    if path is None:
        verdict["adjudication_status"] = "gap"
        verdict["gap_cause"] = "chain_time_broken"
        verdict["gap_cause_label"] = GAP_CAUSE_LABELS["chain_time_broken"]
        verdict["first_break_record_id"] = citation_id
        verdict["consistency"] = UNADJUDICATED
        verdict["support"] = evaluate_position_coverage(None, cited_position, claim).to_dict()
        verdict["support"]["support_reason"] = (
            f"从目标裁判文书 {target_doc_id} 到被引条文 {doc_id} 不存在可逐跳衔接的引用关系路径，"
            "引用链断裂，无法裁定版本"
        )
        verdict["suggestion"] = _make_suggestion(
            citation, "fix_chain",
            f"补登或更正 {target_doc_id} → {doc_id} 的引用关系记录，使引用链可逐跳裁定",
            None, None, f"链式路径查找：{target_doc_id} 不可达 {doc_id}", True,
        )
        return verdict

    hops, hard_breaks = trace_hops(path, indexes, relation_checks)
    verdict["path_rel_ids"] = [hop["rel_id"] for hop in hops]
    verdict["hops"] = hops
    verdict["hard_breaks"] = hard_breaks
    if hops:
        verdict["chain_terminal_version"] = hops[-1]["matched_version"]
        verdict["chain_ruling_version"] = verdict["chain_terminal_version"]

    anchor_flags = _anchor_interval_flags(citation, doc_index, target_index, t_ref, answer_version, hops, relation_checks)
    verdict["unconnectable_evidence"] = anchor_flags
    verdict["interval_unconnectable"] = bool(anchor_flags)

    if hard_breaks:
        first_break = hard_breaks[0]
        verdict["adjudication_status"] = "gap"
        verdict["gap_cause"] = "chain_time_broken"
        verdict["gap_cause_label"] = GAP_CAUSE_LABELS["chain_time_broken"]
        verdict["first_break_record_id"] = first_break["rel_id"]
        verdict["first_break_rel_id"] = first_break["rel_id"]
        verdict["consistency"] = UNADJUDICATED
        continuation = "后续跳仍已逐跳输出，未静默跳过；" if len(hops) > first_break["hop_order"] else ""
        verdict["support"] = evaluate_position_coverage(None, cited_position, claim).to_dict()
        verdict["support"]["support_reason"] = (
            f"引用链在第 {first_break['hop_order']} 跳 {first_break['rel_id']} 时间断裂"
            f"（{first_break['reason']}），无法形成链上裁定版本。{continuation}正文覆盖核对"
            "缺少所选版本，按不支持留痕"
        )
        verdict["suggestion"] = _make_suggestion(
            citation, "fix_chain",
            f"修复引用链时间断裂：优先处理首个断点关系 {first_break['rel_id']}，"
            "补登被引节点在引用时刻缺失的版本区间或更正引用时刻，然后重新逐跳裁定",
            None, None,
            f"首断点 {first_break['rel_id']}：{first_break['reason']}", True,
        )
        return verdict

    ruling = doc_index.match(t_ref)
    if ruling is None:
        verdict["adjudication_status"] = "gap"
        verdict["gap_cause"] = "no_version_at_time"
        verdict["gap_cause_label"] = GAP_CAUSE_LABELS["no_version_at_time"]
        verdict["first_break_record_id"] = citation_id
        verdict["consistency"] = UNADJUDICATED
        gap = doc_index.containing_gap(t_ref)
        verdict["support"] = evaluate_position_coverage(ruling, cited_position, claim).to_dict()
        verdict["support"]["support_reason"] = (
            f"引证时刻 {t_ref} 落在 {doc_id} 任何版本区间之外，无版本可用于正文覆盖核对，"
            "归入不支持"
            + (
                f"；所在登记缺口端点 {gap['gap_start']} ~ {gap['gap_end']}"
                if gap and (gap.get("gap_start") or gap.get("gap_end"))
                else ""
            )
        )
        verdict["suggestion"] = _make_suggestion(
            citation, "repair_version_gap",
            f"补登 {doc_id} 在 {t_ref} 前后的版本登记区间，或将该引证时刻调整到已有版本覆盖的区间后重新核验",
            verdict["chain_terminal_version"], doc_index,
            f"链上终跳历史裁定 {verdict['chain_terminal_version']}；引证时刻 {t_ref} 无版本区间命中",
            True,
        )
        return verdict

    adjudicated_version = str(ruling["version_no"])
    adj_interval = doc_index.interval_of(adjudicated_version)
    verdict["adjudicated_version"] = adjudicated_version
    verdict["adjudicated_interval"] = interval_pair(*adj_interval)
    verdict["ruling_basis"] = _hit_basis(t_ref, doc_index, ruling)
    verdict["chain_drift"] = (
        verdict["chain_terminal_version"] is not None
        and verdict["chain_terminal_version"] != adjudicated_version
    )

    coverage = evaluate_position_coverage(ruling, cited_position, claim)
    verdict["support"] = coverage.to_dict()
    label = coverage.label

    answer_version_record = next(
        (item for item in doc_index.versions if str(item["version_no"]) == answer_version), None
    )
    if answer_version == adjudicated_version:
        verdict["consistency"] = CONSISTENT
        verdict["mismatch_reason"] = ""
    else:
        verdict["consistency"] = MISMATCH
        verdict["version_mismatch"] = True
        answer_interval_text = _version_interval_text(doc_index, answer_version)
        reason_parts = [
            f"回答标注版本 {doc_id}/{answer_version}，{answer_interval_text}；"
            f"引证时刻 {t_ref} 的半开区间裁定结果为 {doc_id}/{adjudicated_version} "
            f"{interval_pair(*adj_interval)}（{verdict['ruling_basis']}），故不采用回答给出的版本"
        ]
        if verdict["chain_drift"]:
            last_hop = hops[-1]
            reason_parts.append(
                f"引用链终跳 {last_hop['rel_id']} 于 {last_hop['relation_time']} 历史裁定 "
                f"{doc_id}/{verdict['chain_terminal_version']}（{last_hop['hit_basis']}），"
                "该旧版区间在引证时刻前已被新版切换替代，链式引用把失效表述带入了当前答复"
            )
        if verdict["interval_unconnectable"]:
            reason_parts.append(
                "同时存在区间不可衔接标记（见 unconnectable_evidence）；按规则版本错配结论优先，"
                "不可衔接标记保留不掩盖"
            )
            verdict["classification_priority_note"] = (
                "版本错配与区间不可衔接同时成立：头部结论裁定为“错版”（版本错配优先），"
                "区间不可衔接标记与冲突端点一并保留"
            )
        verdict["mismatch_reason"] = "；".join(reason_parts)

    verdict["suggestion"] = _build_ruled_suggestion(
        citation, verdict, doc_index, ruling, label, coverage
    )
    return verdict


def _anchor_interval_flags(
    citation: dict[str, Any],
    doc_index: VersionIndex,
    target_index: VersionIndex | None,
    t_ref: str,
    answer_version: str,
    hops: list[dict[str, Any]],
    relation_checks: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    answer_interval = doc_index.interval_of(answer_version)
    root_match = target_index.match(t_ref) if target_index is not None else None
    root_interval = (
        target_index.interval_of(str(root_match["version_no"])) if root_match is not None else None
    )
    if answer_interval and root_interval:
        gap = intervals_disjoint_gap(*answer_interval, *root_interval)
        if gap is not None:
            flags.append(
                {
                    "type": "answer_version_interval_vs_target_effective_interval",
                    "answer_version": answer_version,
                    "answer_interval": interval_pair(*answer_interval),
                    "target_doc_id": citation["target_doc_id"],
                    "target_version": str(root_match["version_no"]) if root_match else None,
                    "target_interval": interval_pair(*root_interval),
                    "conflict_start": gap["conflict_start"],
                    "conflict_end": gap["conflict_end"],
                    "detail": "回答所标版本区间与目标裁判文书在引证时刻的生效区间不相交",
                }
            )
    for hop in hops:
        if hop["anomaly_flag"] in ("outside_all_intervals", "cited_doc_missing"):
            flags.append(
                {
                    "type": "chain_hop_temporal_break",
                    "rel_id": hop["rel_id"],
                    "hop_order": hop["hop_order"],
                    "cited_doc_id": hop["to_doc_id"],
                    "relation_time": hop["relation_time"],
                    "conflict_start": hop["edge_conflict_start"],
                    "conflict_end": hop["edge_conflict_end"],
                    "detail": hop["anomaly_reason"],
                }
            )
        check = relation_checks.get(hop["rel_id"])
        if check is not None and not check["connectable"]:
            flags.append(
                {
                    "type": "chain_relation_unconnectable",
                    "rel_id": hop["rel_id"],
                    "citing_doc_id": hop["from_doc_id"],
                    "cited_doc_id": hop["to_doc_id"],
                    "citing_interval": check["citing_interval"],
                    "cited_candidate_intervals": check["cited_candidate_intervals"],
                    "conflict_start": check["conflict_start"],
                    "conflict_end": check["conflict_end"],
                    "detail": check["failure_reason"],
                }
            )
    return flags


def _build_ruled_suggestion(
    citation: dict[str, Any],
    verdict: dict[str, Any],
    doc_index: VersionIndex,
    ruling: dict[str, Any],
    label: str,
    coverage: Any,
) -> dict[str, Any]:
    citation_id = str(citation["citation_id"])
    adjudicated_version = verdict["adjudicated_version"]
    basis = verdict["ruling_basis"]
    position = citation.get("cited_position")
    if verdict["version_mismatch"]:
        if label == LABEL_SUPPORT:
            return _make_suggestion(
                citation, "version_replace",
                f"将引证 {citation_id} 的版本号由 {verdict['answer_version']} 改换为裁定版本 "
                f"{adjudicated_version}；该版本被引位置条款对主张构成精确覆盖（{label}）",
                adjudicated_version, doc_index, basis, False,
            )
        if label == LABEL_PARTIAL:
            return _make_suggestion(
                citation, "version_replace",
                f"先将引证 {citation_id} 由 {verdict['answer_version']} 改换为 {adjudicated_version}，"
                "同时按覆盖证据删减/改写主张中未被精确覆盖的单元（裁定版本仅部分支持原主张）",
                adjudicated_version, doc_index,
                basis + "；" + coverage.reason, True,
            )
        if "越界" in coverage.reason:
            return _make_suggestion(
                citation, "fix_position",
                f"版本应改换为 {adjudicated_version}，但被引位置“{position}”越界；"
                f"请改引有效位置（{'、'.join(coverage.available_positions)}）后重新核对",
                adjudicated_version, doc_index, basis, True,
            )
        if "正文为空" in coverage.reason:
            return _make_suggestion(
                citation, "repair_text",
                f"版本应改换为 {adjudicated_version}，但该版本 {position} 正文为空；"
                "需先补录正文，不得只替换版本号",
                adjudicated_version, doc_index, basis, True,
            )
        return _make_suggestion(
            citation, "reword_required",
            f"即使将版本由 {verdict['answer_version']} 改换为裁定版本 {adjudicated_version}，"
            "其条款正文仍不能精确覆盖原主张（不支持）；建议标为“需改换表述”，"
            "重写回答主张或改引真正支撑的条款，不得只替换版本号",
            adjudicated_version, doc_index, basis + "；" + coverage.reason, True,
        )
    if label == LABEL_SUPPORT:
        return None
    if label == LABEL_PARTIAL:
        return _make_suggestion(
            citation, "claim_trim",
            f"版本 {adjudicated_version} 裁定正确，但条款仅部分覆盖主张；"
            "建议将主张收缩到覆盖证据片段之内，或补充对应依据后再答复",
            adjudicated_version, doc_index, basis + "；" + coverage.reason, True,
        )
    if "越界" in coverage.reason:
        return _make_suggestion(
            citation, "fix_position",
            f"被引位置“{position}”在 {adjudicated_version} 中越界；"
            f"建议改引有效位置（{'、'.join(coverage.available_positions)}）并重新核对覆盖",
            adjudicated_version, doc_index, basis, True,
        )
    if "正文为空" in coverage.reason:
        return _make_suggestion(
            citation, "repair_text",
            f"裁定版本 {adjudicated_version} 的被引位置 {position} 正文为空；"
            "建议补录条款正文后重新核验，当前答复不得援引该位置主张支持",
            adjudicated_version, doc_index, basis, True,
        )
    return _make_suggestion(
        citation, "reword_required",
        f"裁定版本 {adjudicated_version} 的条款正文对原主张为不支持（无精确字符覆盖）；"
        "建议改换回答表述或改引支撑条款，并保留本版本依据，不得仅替换版本号",
        adjudicated_version, doc_index, basis + "；" + coverage.reason, True,
    )


def build_gap_diagnostics(verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    gap_verdicts = [item for item in verdicts if item["adjudication_status"] == "gap"]
    counts = {cause: 0 for cause in GAP_CAUSE_LABELS}
    items = []
    first_break: dict[str, Any] = {}
    for verdict in verdicts:
        cause = verdict["gap_cause"]
        if cause is None:
            continue
        counts[cause] += 1
        item = {
            "citation_id": verdict["citation_id"],
            "doc_id": verdict["doc_id"],
            "target_doc_id": verdict["target_doc_id"],
            "cause": cause,
            "cause_label": verdict["gap_cause_label"],
            "first_break_record_id": verdict["first_break_record_id"],
            "first_break_rel_id": verdict["first_break_rel_id"],
            "detail": verdict["support"]["support_reason"],
        }
        items.append(item)
        if cause not in first_break:
            first_break[cause] = {
                "cause": cause,
                "cause_label": verdict["gap_cause_label"],
                "first_break_record_id": verdict["first_break_record_id"],
                "first_break_rel_id": verdict["first_break_rel_id"],
                "citation_id": verdict["citation_id"],
            }
    return {"counts": counts, "items": items, "first_break": first_break}


def run_verification(sample: SampleSet) -> dict[str, Any]:
    indexes = build_indexes(sample.versions)
    relation_checks_list = [evaluate_relation(rel, indexes) for rel in sample.relations]
    relation_checks = {item["rel_id"]: item for item in relation_checks_list}
    adjacency = build_adjacency(sample.relations)
    answers = sample.answer_by_id()

    timeline = build_timeline(sample.versions)
    unconnectable = [item for item in relation_checks_list if not item["connectable"]]

    verdicts = []
    chain_hops = []
    for citation in sample.citations:
        answer = answers.get(str(citation.get("answer_id", "")))
        verdict = adjudicate_citation(citation, answer, indexes, adjacency, relation_checks)
        verdicts.append(verdict)
        chain_hops.append(
            {
                "citation_id": verdict["citation_id"],
                "answer_id": verdict["answer_id"],
                "target_doc_id": verdict["target_doc_id"],
                "doc_id": verdict["doc_id"],
                "path_rel_ids": verdict["path_rel_ids"],
                "hops": verdict["hops"],
                "hard_breaks": verdict["hard_breaks"],
            }
        )

    suggestions = [v["suggestion"] for v in verdicts if v.get("suggestion")]
    gaps = build_gap_diagnostics(verdicts)
    scenario_coverage = _scenario_coverage(sample.citations)

    ruled = [v for v in verdicts if v["adjudication_status"] == "ruled"]
    summary_counts = {
        "citations_total": len(verdicts),
        "ruled": len(ruled),
        "gaps": len(verdicts) - len(ruled),
        "consistency_一致": sum(1 for v in ruled if v["consistency"] == CONSISTENT),
        "consistency_错版": sum(1 for v in ruled if v["consistency"] == MISMATCH),
        "support_支持": sum(1 for v in verdicts if v["support"] and v["support"]["support_label"] == LABEL_SUPPORT),
        "support_部分支持": sum(1 for v in verdicts if v["support"] and v["support"]["support_label"] == LABEL_PARTIAL),
        "support_不支持": sum(1 for v in verdicts if v["support"] and v["support"]["support_label"] == LABEL_UNSUPPORTED),
        "anomaly_hops": sum(
            1 for chain in chain_hops for hop in chain["hops"] if hop["anomaly_flag"] != "none"
        ),
        "unconnectable_relations": len(unconnectable),
        "suggestions": len(suggestions),
    }

    return {
        "schema": "legal-verify/verification-result/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "samples_dir": str(sample.samples_dir),
        "timeline": timeline,
        "relation_checks": relation_checks_list,
        "unconnectable_relations": unconnectable,
        "chain_hops": chain_hops,
        "citation_verdicts": verdicts,
        "revision_suggestions": suggestions,
        "gap_diagnostics": gaps,
        "scenario_coverage": scenario_coverage,
        "summary_counts": summary_counts,
    }


def _scenario_coverage(citations: list[dict[str, Any]]) -> dict[str, Any]:
    mapping = {
        "multiple_revisions": "多次修订（同一文献三版以上区间）",
        "chain_same_name": "链式同名条文（裁判文书链穿越同名条文历次印次）",
        "cross_effective_interval": "跨生效区间引用（引用时刻跨越版本区间/缺口）",
        "partial_support": "仅部分支持（精确覆盖部分主张单元）",
    }
    coverage: dict[str, Any] = {}
    for tag, description in mapping.items():
        ids = [str(c["citation_id"]) for c in citations if tag in (c.get("scenario_tags") or [])]
        coverage[tag] = {"description": description, "citation_ids": ids, "covered": bool(ids)}
    extra = sorted({tag for c in citations for tag in (c.get("scenario_tags") or [])} - set(mapping))
    coverage["other_tags"] = extra
    return coverage


def verdict_by_citation(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["citation_id"]): item for item in result["citation_verdicts"]}


def numpy_available() -> bool:
    return bool(np.__version__)
