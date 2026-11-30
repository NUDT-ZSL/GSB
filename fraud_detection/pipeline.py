"""Core graph analytics pipeline for synthetic vehicle-insurance claims."""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable

import networkx as nx
import numpy as np
from networkx.algorithms.community import louvain_communities

from .synthetic import DataPaths


RELATION_BASE_WEIGHTS: dict[str, float] = {
    "owner": 0.45,
    "driver": 0.50,
    "repair": 0.90,
    "treatment": 0.65,
    "survey": 0.80,
}

COUNT_SCALE_BANDS: list[tuple[int, float]] = [
    (1, 0.55),
    (3, 0.72),
    (7, 0.88),
    (15, 1.00),
    (10**9, 0.82),
]

AMOUNT_SCALE_BANDS: list[tuple[float, float]] = [
    (50_000.0, 0.70),
    (200_000.0, 0.82),
    (500_000.0, 0.95),
    (1_000_000.0, 1.05),
    (float("inf"), 1.00),
]

DEFAULT_PARAMETERS: dict[str, Any] = {
    "seed": 20261130,
    "restart_probability": 0.15,
    "propagation_damping": 0.85,
    "hop_decay": 0.82,
    "convergence_threshold": 1e-10,
    "max_iterations": 100,
    "top_k_paths": 5,
    "max_explanation_hops": 7,
    "community_resolution": 1.0,
    "community_min_cases": 2,
    "community_mean_score_multiplier": 1.25,
    "community_truth_overlap": 0.50,
    "score_decimals": 6,
    "path_decimals": 8,
    "decomposition_tolerance": 1e-6,
}


def _round(value: float, digits: int) -> float:
    return float(f"{float(value):.{digits}f}")


def _json_safe(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_bool(value: str) -> bool:
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _case_node(case_id: str) -> str:
    return f"case:{case_id}"


def _participant_node(participant_id: str) -> str:
    return f"participant:{participant_id}"


def _normalise_name(value: str) -> str:
    return " ".join(str(value).strip().split()).casefold()


def _count_scale(case_count: int) -> float:
    for upper_bound, scale in COUNT_SCALE_BANDS:
        if case_count <= upper_bound:
            return scale
    return COUNT_SCALE_BANDS[-1][1]


def _amount_scale(total_amount: float) -> float:
    for upper_bound, scale in AMOUNT_SCALE_BANDS:
        if total_amount <= upper_bound:
            return scale
    return AMOUNT_SCALE_BANDS[-1][1]


@dataclass
class GraphBundle:
    graph: nx.DiGraph
    projection: nx.Graph
    cases: dict[str, dict[str, Any]]
    case_order: list[str]
    participant_nodes: dict[str, dict[str, Any]]
    pair_data: dict[tuple[str, str], dict[str, Any]]
    participant_scales: dict[str, dict[str, Any]]
    case_to_participant: dict[tuple[str, str], dict[str, Any]]
    participant_to_case: dict[tuple[str, str], dict[str, Any]]
    adjacency: dict[str, list[tuple[str, float, dict[str, Any]]]]
    reverse_adjacency: dict[str, list[tuple[str, float, dict[str, Any]]]]
    projection_weights: dict[tuple[str, str], dict[str, Any]]
    participant_cases: dict[str, list[str]]
    stats: dict[str, Any]
    dedup: dict[str, Any]


def _read_csv(
    path: Path,
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        rows = [(index, row) for index, row in enumerate(reader, start=2)]
    return header, rows


def _error(
    errors: list[dict[str, Any]],
    source_file: str,
    row_number: int,
    category: str,
    message: str,
    *,
    case_id: str | None = None,
    participant_id: str | None = None,
    label_id: str | None = None,
) -> None:
    errors.append(
        {
            "source_file": source_file,
            "row_number": int(row_number),
            "category": category,
            "message": message,
            "case_id": case_id,
            "participant_id": participant_id,
            "label_id": label_id,
            "action": "skipped",
        }
    )


def _load_cases(
    path: Path, errors: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    _, rows = _read_csv(path)
    cases: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    required = {
        "case_id",
        "accident_date",
        "report_date",
        "accident_type",
        "claim_amount",
        "region",
        "policy_age_days",
        "injury_flag",
        "claim_count_12m",
    }
    for row_number, row in rows:
        case_id = (row.get("case_id") or "").strip()
        if not case_id:
            _error(errors, "cases.csv", row_number, "missing_case_id", "案件编号为空")
            continue
        missing = sorted(field for field in required if field not in row)
        if missing:
            _error(
                errors,
                "cases.csv",
                row_number,
                "missing_case_field",
                f"案件字段缺失: {','.join(missing)}",
                case_id=case_id,
            )
            continue
        if case_id in cases:
            _error(
                errors,
                "cases.csv",
                row_number,
                "duplicate_case_id",
                "案件编号重复，保留首次出现记录",
                case_id=case_id,
            )
            continue
        try:
            accident_date = date.fromisoformat(row["accident_date"].strip())
            report_date = date.fromisoformat(row["report_date"].strip())
            claim_amount = float(row["claim_amount"])
            if not math.isfinite(claim_amount) or claim_amount <= 0:
                raise ValueError("claim_amount must be a positive finite number")
            policy_age_days = int(float(row["policy_age_days"]))
            claim_count_12m = int(float(row["claim_count_12m"]))
            if report_date < accident_date:
                raise ValueError("report_date precedes accident_date")
        except (TypeError, ValueError) as exc:
            _error(
                errors,
                "cases.csv",
                row_number,
                "invalid_case_record",
                str(exc),
                case_id=case_id,
            )
            continue
        cases[case_id] = {
            "case_id": case_id,
            "accident_date": accident_date.isoformat(),
            "report_date": report_date.isoformat(),
            "accident_type": row["accident_type"].strip(),
            "claim_amount": claim_amount,
            "region": row["region"].strip(),
            "policy_age_days": policy_age_days,
            "injury_flag": _parse_bool(row["injury_flag"]),
            "claim_count_12m": claim_count_12m,
            "report_delay_days": (report_date - accident_date).days,
            "source_row": row_number,
        }
        order.append(case_id)
    return cases, order


def _load_participants(
    path: Path, errors: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    _, rows = _read_csv(path)
    participants: dict[str, dict[str, Any]] = {}
    for row_number, row in rows:
        participant_id = (row.get("participant_id") or "").strip()
        if not participant_id:
            _error(
                errors,
                "participants.csv",
                row_number,
                "missing_participant_id",
                "参与方编号为空",
            )
            continue
        if participant_id in participants:
            _error(
                errors,
                "participants.csv",
                row_number,
                "duplicate_participant_id",
                "原始参与方编号重复，保留首次出现记录",
                participant_id=participant_id,
            )
            continue
        entity_type = (row.get("entity_type") or "").strip()
        name = (row.get("name") or "").strip()
        id_tail = (row.get("id_tail") or "").strip()
        if not entity_type or not name or not id_tail:
            _error(
                errors,
                "participants.csv",
                row_number,
                "invalid_participant_record",
                "参与方类型、名称或证件尾号为空",
                participant_id=participant_id,
            )
            continue
        participants[participant_id] = {
            "participant_id": participant_id,
            "entity_type": entity_type,
            "name": name,
            "id_tail": id_tail,
            "region": (row.get("region") or "").strip(),
            "source_row": row_number,
        }
    return participants


def _load_relations(
    path: Path,
    cases: dict[str, dict[str, Any]],
    participants: dict[str, dict[str, Any]],
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    _, rows = _read_csv(path)
    relations: list[dict[str, Any]] = []
    seen_relation_ids: set[str] = set()
    for row_number, row in rows:
        relation_id = (row.get("relation_id") or "").strip()
        case_id = (row.get("case_id") or "").strip()
        participant_id = (row.get("participant_id") or "").strip()
        relation_type = (row.get("relation_type") or "").strip()
        relation_source = (row.get("relation_source") or "").strip()
        if not relation_id:
            _error(
                errors,
                "relations.csv",
                row_number,
                "missing_relation_id",
                "关系编号为空",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        if relation_id in seen_relation_ids:
            _error(
                errors,
                "relations.csv",
                row_number,
                "duplicate_relation_id",
                "关系编号重复，跳过该条",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        seen_relation_ids.add(relation_id)
        if case_id not in cases:
            _error(
                errors,
                "relations.csv",
                row_number,
                "relation_unknown_case",
                "关系引用了不存在的案件",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        if participant_id not in participants:
            _error(
                errors,
                "relations.csv",
                row_number,
                "relation_unknown_participant",
                "关系引用了不存在的参与方",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        if relation_type not in RELATION_BASE_WEIGHTS:
            _error(
                errors,
                "relations.csv",
                row_number,
                "unknown_relation_type",
                f"未知关系类型: {relation_type}",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        try:
            amount = float(row.get("amount", ""))
            if not math.isfinite(amount) or amount <= 0:
                raise ValueError("amount must be a positive finite number")
        except (TypeError, ValueError) as exc:
            _error(
                errors,
                "relations.csv",
                row_number,
                "invalid_relation_amount",
                f"关系金额非法: {exc}",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        try:
            relation_date = date.fromisoformat((row.get("relation_date") or "").strip())
        except (TypeError, ValueError) as exc:
            _error(
                errors,
                "relations.csv",
                row_number,
                "invalid_relation_date",
                f"关系日期非法: {exc}",
                case_id=case_id,
                participant_id=participant_id,
            )
            continue
        relations.append(
            {
                "relation_id": relation_id,
                "case_id": case_id,
                "participant_id": participant_id,
                "relation_type": relation_type,
                "relation_source": relation_source or "未标注",
                "amount": amount,
                "relation_date": relation_date.isoformat(),
                "source_row": row_number,
            }
        )
    return relations


def _load_labels(
    path: Path,
    cases: dict[str, dict[str, Any]],
    participants: dict[str, dict[str, Any]],
    errors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    _, rows = _read_csv(path)
    labels: list[dict[str, Any]] = []
    for row_number, row in rows:
        label_id = (row.get("label_id") or "").strip()
        subject_type = (row.get("subject_type") or "").strip().lower()
        subject_id = (row.get("subject_id") or "").strip()
        raw_label = (row.get("label") or "").strip()
        if subject_type not in {"case", "participant"}:
            _error(
                errors,
                "fraud_labels.csv",
                row_number,
                "invalid_label_subject_type",
                f"未知标签主体类型: {subject_type}",
                label_id=label_id,
            )
            continue
        if subject_type == "case" and subject_id not in cases:
            _error(
                errors,
                "fraud_labels.csv",
                row_number,
                "label_unknown_case",
                "欺诈标签指向的案件不在案件表",
                case_id=subject_id,
                label_id=label_id,
            )
            continue
        if subject_type == "participant" and subject_id not in participants:
            _error(
                errors,
                "fraud_labels.csv",
                row_number,
                "label_unknown_participant",
                "欺诈标签指向的参与方不在参与方表",
                participant_id=subject_id,
                label_id=label_id,
            )
            continue
        try:
            label_value = int(float(raw_label))
            if label_value not in {0, 1}:
                raise ValueError("label must be 0 or 1")
        except (TypeError, ValueError) as exc:
            _error(
                errors,
                "fraud_labels.csv",
                row_number,
                "invalid_label_value",
                f"欺诈标签值非法: {exc}",
                case_id=subject_id if subject_type == "case" else None,
                participant_id=subject_id if subject_type == "participant" else None,
                label_id=label_id,
            )
            continue
        labels.append(
            {
                "label_id": label_id,
                "subject_type": subject_type,
                "subject_id": subject_id,
                "label": label_value,
                "ring_id": (row.get("ring_id") or "").strip(),
                "label_source": (row.get("label_source") or "").strip(),
                "label_date": (row.get("label_date") or "").strip(),
                "source_row": row_number,
            }
        )
    return labels


def _deduplicate_participants(
    participants: dict[str, dict[str, Any]]
) -> tuple[dict[str, dict[str, Any]], dict[str, str], dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for participant in participants.values():
        key = (
            _normalise_name(participant["name"]),
            participant["id_tail"].strip().upper(),
        )
        groups[key].append(participant)

    participant_nodes: dict[str, dict[str, Any]] = {}
    raw_to_canonical: dict[str, str] = {}
    merged_groups: list[dict[str, Any]] = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda item: item["participant_id"])
        canonical_id = group[0]["participant_id"]
        raw_ids = [item["participant_id"] for item in group]
        for raw_id in raw_ids:
            raw_to_canonical[raw_id] = canonical_id
        entity_types = sorted({item["entity_type"] for item in group})
        if len(entity_types) == 1:
            node_type = entity_types[0]
        elif set(entity_types).issubset({"owner", "driver"}):
            node_type = "person"
        else:
            node_type = "mixed"
        participant_nodes[canonical_id] = {
            "participant_id": canonical_id,
            "entity_type": node_type,
            "entity_types": entity_types,
            "name": group[0]["name"],
            "id_tail": group[0]["id_tail"],
            "region": group[0]["region"],
            "raw_ids": raw_ids,
            "merged": len(group) > 1,
        }
        if len(group) > 1:
            merged_groups.append(
                {
                    "canonical_id": canonical_id,
                    "merged_raw_ids": raw_ids,
                    "name": group[0]["name"],
                    "id_tail": group[0]["id_tail"],
                    "entity_types": entity_types,
                    "reason": "same_normalised_name_and_id_tail",
                }
            )
    dedup_log = {
        "participant_records_in": len(participants),
        "participant_nodes_out": len(participant_nodes),
        "participants_merged_away": len(participants) - len(participant_nodes),
        "merged_groups": merged_groups,
    }
    return participant_nodes, raw_to_canonical, dedup_log


def _deduplicate_relations(
    relations: list[dict[str, Any]], raw_to_canonical: dict[str, str]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    canonical_relations: list[dict[str, Any]] = []
    for relation in relations:
        canonical_participant = raw_to_canonical[relation["participant_id"]]
        normalised = dict(relation)
        normalised["canonical_participant_id"] = canonical_participant
        canonical_relations.append(normalised)
        key = (relation["case_id"], canonical_participant, relation["relation_type"])
        groups[key].append(normalised)

    deduplicated: list[dict[str, Any]] = []
    merged_relations: list[dict[str, Any]] = []
    for key in sorted(groups):
        group = sorted(groups[key], key=lambda item: (item["source_row"], item["relation_id"]))
        first = dict(group[0])
        sources = sorted({item["relation_source"] for item in group})
        raw_ids = sorted({item["participant_id"] for item in group})
        relation_ids = sorted(item["relation_id"] for item in group)
        first["relation_sources"] = sources
        first["relation_source"] = " | ".join(sources)
        first["raw_participant_ids"] = raw_ids
        first["relation_ids"] = relation_ids
        first["duplicate_count"] = len(group)
        deduplicated.append(first)
        if len(group) > 1:
            merged_relations.append(
                {
                    "case_id": first["case_id"],
                    "canonical_participant_id": first["canonical_participant_id"],
                    "relation_type": first["relation_type"],
                    "kept_relation_id": first["relation_id"],
                    "dropped_relation_ids": relation_ids[1:],
                    "preserved_relation_sources": sources,
                    "reason": "same_case_participant_relation_type",
                }
            )

    dedup_log = {
        "relation_records_in": len(relations),
        "relation_records_out": len(deduplicated),
        "relations_merged_away": len(relations) - len(deduplicated),
        "merged_relation_groups": merged_relations,
    }
    return deduplicated, dedup_log


def _build_graph(
    cases: dict[str, dict[str, Any]],
    case_order: list[str],
    participant_nodes: dict[str, dict[str, Any]],
    relations: list[dict[str, Any]],
) -> GraphBundle:
    pair_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for relation in relations:
        pair_groups[
            (relation["case_id"], relation["canonical_participant_id"])
        ].append(relation)

    pair_data: dict[tuple[str, str], dict[str, Any]] = {}
    participant_cases: dict[str, set[str]] = defaultdict(set)
    for key in sorted(pair_groups):
        group = sorted(pair_groups[key], key=lambda item: item["relation_id"])
        relation_types = sorted({item["relation_type"] for item in group})
        primary_type = sorted(
            relation_types,
            key=lambda value: (-RELATION_BASE_WEIGHTS[value], value),
        )[0]
        sources = sorted({source for item in group for source in item["relation_sources"]})
        relation_ids = sorted(
            relation_id for item in group for relation_id in item["relation_ids"]
        )
        pair_data[key] = {
            "case_id": key[0],
            "participant_id": key[1],
            "base_weight": RELATION_BASE_WEIGHTS[primary_type],
            "relation_types": relation_types,
            "primary_relation_type": primary_type,
            "relation_sources": sources,
            "relation_ids": relation_ids,
            "relation_record_count": sum(item["duplicate_count"] for item in group),
        }
        participant_cases[key[1]].add(key[0])

    participant_scales: dict[str, dict[str, Any]] = {}
    for participant_id, linked_cases in participant_cases.items():
        linked_sorted = sorted(linked_cases)
        total_amount = sum(cases[case_id]["claim_amount"] for case_id in linked_sorted)
        count_scale = _count_scale(len(linked_sorted))
        amount_scale = _amount_scale(total_amount)
        participant_scales[participant_id] = {
            "linked_case_count": len(linked_sorted),
            "linked_cases": linked_sorted,
            "total_case_amount": total_amount,
            "count_scale": count_scale,
            "amount_scale": amount_scale,
            "combined_scale": count_scale * amount_scale,
        }

    case_base_sums: dict[str, float] = defaultdict(float)
    for (case_id, participant_id), pair in pair_data.items():
        case_base_sums[case_id] += pair["base_weight"]

    participant_raw_sums: dict[str, float] = defaultdict(float)
    for (case_id, participant_id), pair in pair_data.items():
        scale = participant_scales[participant_id]["combined_scale"]
        raw_weight = min(1.0, pair["base_weight"] * scale)
        participant_raw_sums[participant_id] += raw_weight

    case_to_participant: dict[tuple[str, str], dict[str, Any]] = {}
    participant_to_case: dict[tuple[str, str], dict[str, Any]] = {}
    for key in sorted(pair_data):
        case_id, participant_id = key
        pair = pair_data[key]
        scale_data = participant_scales[participant_id]
        scaled_weight = min(1.0, pair["base_weight"] * scale_data["combined_scale"])
        case_probability = pair["base_weight"] / case_base_sums[case_id]
        participant_probability = scaled_weight / participant_raw_sums[participant_id]
        case_to_participant[key] = {
            "case_id": case_id,
            "participant_id": participant_id,
            "probability": case_probability,
            "base_weight": pair["base_weight"],
            "relation_types": pair["relation_types"],
            "relation_sources": pair["relation_sources"],
        }
        participant_to_case[(participant_id, case_id)] = {
            "participant_id": participant_id,
            "case_id": case_id,
            "probability": participant_probability,
            "scaled_weight": scaled_weight,
            "base_weight": pair["base_weight"],
            "count_scale": scale_data["count_scale"],
            "amount_scale": scale_data["amount_scale"],
            "linked_case_count": scale_data["linked_case_count"],
            "relation_types": pair["relation_types"],
            "relation_sources": pair["relation_sources"],
        }

    graph = nx.DiGraph()
    for case_id in case_order:
        graph.add_node(_case_node(case_id), node_type="case", raw_id=case_id)
    for participant_id in sorted(participant_nodes):
        node = participant_nodes[participant_id]
        graph.add_node(
            _participant_node(participant_id),
            node_type=node["entity_type"],
            raw_id=participant_id,
            name=node["name"],
        )
    adjacency: dict[str, list[tuple[str, float, dict[str, Any]]]] = defaultdict(list)
    reverse_adjacency: dict[str, list[tuple[str, float, dict[str, Any]]]] = defaultdict(list)
    for (case_id, participant_id) in sorted(case_to_participant):
        case_edge = case_to_participant[(case_id, participant_id)]
        participant_edge = participant_to_case[(participant_id, case_id)]
        case_node = _case_node(case_id)
        participant_node = _participant_node(participant_id)
        graph.add_edge(
            case_node,
            participant_node,
            direction="case_to_participant",
            probability=case_edge["probability"],
            raw_weight=case_edge["base_weight"],
            relation_types=case_edge["relation_types"],
            relation_sources=case_edge["relation_sources"],
        )
        graph.add_edge(
            participant_node,
            case_node,
            direction="participant_to_case",
            probability=participant_edge["probability"],
            raw_weight=participant_edge["scaled_weight"],
            relation_types=participant_edge["relation_types"],
            relation_sources=participant_edge["relation_sources"],
        )
        adjacency[case_node].append(
            (
                participant_node,
                case_edge["probability"],
                {
                    "direction": "case_to_participant",
                    "base_weight": case_edge["base_weight"],
                    "relation_types": case_edge["relation_types"],
                },
            )
        )
        adjacency[participant_node].append(
            (
                case_node,
                participant_edge["probability"],
                {
                    "direction": "participant_to_case",
                    "base_weight": participant_edge["base_weight"],
                    "scaled_weight": participant_edge["scaled_weight"],
                    "count_scale": participant_edge["count_scale"],
                    "amount_scale": participant_edge["amount_scale"],
                    "relation_types": participant_edge["relation_types"],
                },
            )
        )
        reverse_adjacency[participant_node].append(
            (
                case_node,
                case_edge["probability"],
                {
                    "direction": "case_to_participant",
                    "base_weight": case_edge["base_weight"],
                    "relation_types": case_edge["relation_types"],
                },
            )
        )
        reverse_adjacency[case_node].append(
            (
                participant_node,
                participant_edge["probability"],
                {
                    "direction": "participant_to_case",
                    "base_weight": participant_edge["base_weight"],
                    "scaled_weight": participant_edge["scaled_weight"],
                    "count_scale": participant_edge["count_scale"],
                    "amount_scale": participant_edge["amount_scale"],
                    "relation_types": participant_edge["relation_types"],
                },
            )
        )
    for node in adjacency:
        adjacency[node].sort(key=lambda item: item[0])
    for node in reverse_adjacency:
        reverse_adjacency[node].sort(key=lambda item: item[0])

    projection_weights: dict[tuple[str, str], dict[str, Any]] = {}
    for participant_id, linked_set in participant_cases.items():
        linked = sorted(linked_set)
        if len(linked) < 2:
            continue
        scale = participant_scales[participant_id]["combined_scale"]
        for first, second in itertools.combinations(linked, 2):
            pair_key = (first, second) if first < second else (second, first)
            base_first = pair_data[(first, participant_id)]["base_weight"]
            base_second = pair_data[(second, participant_id)]["base_weight"]
            contribution = min(base_first, base_second) * scale
            entry = projection_weights.setdefault(
                pair_key,
                {"weight": 0.0, "shared_participants": []},
            )
            entry["weight"] += contribution
            entry["shared_participants"].append(participant_id)
    for entry in projection_weights.values():
        entry["shared_participants"].sort()

    projection = nx.Graph()
    for case_id in case_order:
        projection.add_node(_case_node(case_id), raw_id=case_id)
    for (first, second) in sorted(projection_weights):
        entry = projection_weights[(first, second)]
        projection.add_edge(
            _case_node(first),
            _case_node(second),
            weight=entry["weight"],
            shared_participants=entry["shared_participants"],
        )

    node_type_counts: dict[str, int] = defaultdict(int)
    for _, attrs in sorted(graph.nodes(data=True)):
        node_type_counts[attrs["node_type"]] += 1
    stats = {
        "node_count": graph.number_of_nodes(),
        "edge_count": graph.number_of_edges(),
        "case_node_count": len(cases),
        "participant_node_count": len(participant_nodes),
        "node_counts_by_type": dict(sorted(node_type_counts.items())),
        "directed_edge_count": graph.number_of_edges(),
        "undirected_relation_edge_count": len(pair_data),
        "projected_case_edge_count": projection.number_of_edges(),
        "case_to_participant_edge_count": len(case_to_participant),
        "participant_to_case_edge_count": len(participant_to_case),
    }
    return GraphBundle(
        graph=graph,
        projection=projection,
        cases=cases,
        case_order=case_order,
        participant_nodes=participant_nodes,
        pair_data=pair_data,
        participant_scales=participant_scales,
        case_to_participant=case_to_participant,
        participant_to_case=participant_to_case,
        adjacency=dict(adjacency),
        reverse_adjacency=dict(reverse_adjacency),
        projection_weights=projection_weights,
        participant_cases={
            participant_id: sorted(case_ids)
            for participant_id, case_ids in sorted(participant_cases.items())
        },
        stats=stats,
        dedup={},
    )


def _run_max_label_propagation(
    bundle: GraphBundle,
    seed_participant_ids: list[str],
    parameters: dict[str, Any],
) -> dict[str, Any]:
    alpha = float(parameters["restart_probability"])
    damping = float(parameters["propagation_damping"])
    hop_decay = float(parameters["hop_decay"])
    threshold = float(parameters["convergence_threshold"])
    max_iterations = int(parameters["max_iterations"])
    edge_factor = damping * hop_decay

    scores: dict[str, float] = {}
    for case_id in bundle.case_order:
        scores[_case_node(case_id)] = 0.0
    for participant_id in sorted(bundle.participant_nodes):
        scores[_participant_node(participant_id)] = 0.0
    seed_nodes = {_participant_node(participant_id) for participant_id in seed_participant_ids}

    residuals: list[float] = []
    converged = False
    for iteration in range(1, max_iterations + 1):
        previous_case_scores = {
            case_id: scores[_case_node(case_id)] for case_id in bundle.case_order
        }
        new_scores = dict(scores)

        for participant_id in sorted(bundle.participant_nodes):
            participant_node = _participant_node(participant_id)
            propagated = 0.0
            for case_node, probability, _ in bundle.reverse_adjacency.get(participant_node, []):
                candidate = scores[case_node] * probability * edge_factor
                if candidate > propagated:
                    propagated = candidate
            restart = alpha if participant_node in seed_nodes else 0.0
            new_scores[participant_node] = max(
                scores[participant_node],
                restart,
                propagated,
            )

        for case_id in bundle.case_order:
            case_node = _case_node(case_id)
            propagated = 0.0
            for participant_node, probability, _ in bundle.reverse_adjacency.get(case_node, []):
                candidate = new_scores[participant_node] * probability * edge_factor
                if candidate > propagated:
                    propagated = candidate
            new_scores[case_node] = max(scores[case_node], propagated)
        scores = new_scores

        residual = max(
            (
                abs(scores[_case_node(case_id)] - previous_case_scores[case_id])
                for case_id in bundle.case_order
            ),
            default=0.0,
        )
        residuals.append(residual)
        if residual < threshold:
            converged = True
            break

    case_scores_raw = {
        case_id: scores[_case_node(case_id)] for case_id in bundle.case_order
    }
    max_raw = max(case_scores_raw.values(), default=0.0)
    normalization_factor = max_raw if max_raw > 0 else 1.0
    case_scores = {
        case_id: case_scores_raw[case_id] / normalization_factor
        for case_id in bundle.case_order
    }
    warning = None
    if not converged:
        warning = (
            f"标签传播在最大轮数 {max_iterations} 内未收敛，"
            "已使用最后一轮结果继续，未静默终止。"
        )
    return {
        "algorithm": "max_merged_restart_label_propagation",
        "seed_scope": "participant_fraud_labels_only",
        "seed_participant_ids": sorted(seed_participant_ids),
        "seed_count": len(seed_participant_ids),
        "restart_probability": alpha,
        "propagation_damping": damping,
        "hop_decay": hop_decay,
        "convergence_threshold": threshold,
        "max_iterations": max_iterations,
        "converged": converged,
        "convergence_rounds": len(residuals),
        "residuals": [_round(value, 12) for value in residuals],
        "warning": warning,
        "merge_policy": "decay_then_max",
        "normalization_factor": normalization_factor,
        "case_scores_raw": case_scores_raw,
        "case_scores_normalized": case_scores,
    }


def _score_case_rules(case: dict[str, Any]) -> tuple[float, list[dict[str, Any]]]:
    hits: list[dict[str, Any]] = []
    amount = float(case["claim_amount"])
    if amount >= 50_000:
        hits.append(
            {
                "rule_id": "R_AMOUNT_50K",
                "description": "单案赔付金额不低于5万元",
                "points": 0.30,
            }
        )
    elif amount >= 30_000:
        hits.append(
            {
                "rule_id": "R_AMOUNT_30K",
                "description": "单案赔付金额不低于3万元",
                "points": 0.18,
            }
        )
    if case["injury_flag"]:
        hits.append(
            {
                "rule_id": "R_INJURY",
                "description": "案件含人伤",
                "points": 0.15,
            }
        )
    if case["accident_type"] == "hit_run":
        hits.append(
            {
                "rule_id": "R_HIT_RUN",
                "description": "事故类型为肇事逃逸",
                "points": 0.20,
            }
        )
    if case["accident_type"] == "rollover":
        hits.append(
            {
                "rule_id": "R_ROLLOVER",
                "description": "事故类型为翻车",
                "points": 0.12,
            }
        )
    if int(case["report_delay_days"]) >= 3:
        hits.append(
            {
                "rule_id": "R_REPORT_DELAY",
                "description": "报案延迟不少于3天",
                "points": 0.12,
            }
        )
    if int(case["claim_count_12m"]) >= 3:
        hits.append(
            {
                "rule_id": "R_REPEAT_CLAIM",
                "description": "近12个月出险次数不少于3次",
                "points": 0.08,
            }
        )
    if int(case["policy_age_days"]) <= 90:
        hits.append(
            {
                "rule_id": "R_NEW_POLICY",
                "description": "保单生效不超过90天",
                "points": 0.05,
            }
        )
    raw_score = sum(float(hit["points"]) for hit in hits)
    final_score = min(1.0, raw_score)
    if raw_score > 1.0:
        hits.append(
            {
                "rule_id": "R_SCORE_CAP",
                "description": "规则分封顶调整",
                "points": _round(1.0 - raw_score, 4),
            }
        )
    return final_score, hits


def _candidate_paths_for_case(
    target_case_id: str,
    seed_participant_nodes: set[str],
    reverse_adjacency: dict[str, list[tuple[str, float, dict[str, Any]]]],
    parameters: dict[str, Any],
) -> list[dict[str, Any]]:
    alpha = float(parameters["restart_probability"])
    damping = float(parameters["propagation_damping"])
    hop_decay = float(parameters["hop_decay"])
    max_hops = int(parameters["max_explanation_hops"])
    top_k = int(parameters["top_k_paths"])
    edge_factor = damping * hop_decay
    candidates: list[dict[str, Any]] = []

    def dfs(
        node: str,
        reverse_nodes: list[str],
        reverse_edges: list[dict[str, Any]],
        factor_product: float,
    ) -> None:
        hops = len(reverse_edges)
        if hops > max_hops:
            return
        if node in seed_participant_nodes and hops > 0 and hops % 2 == 1:
            path_nodes = list(reversed(reverse_nodes))
            edge_records = list(reversed(reverse_edges))
            raw_score = alpha * factor_product
            if raw_score >= 1e-14:
                edge_weights = [edge["probability"] for edge in edge_records]
                intermediate_cases = [
                    item.split(":", 1)[1]
                    for item in path_nodes[1:-1]
                    if item.startswith("case:")
                ]
                candidates.append(
                    {
                        "path_nodes_raw": path_nodes,
                        "seed_participant_node": path_nodes[0],
                        "target_case_node": path_nodes[-1],
                        "intermediate_case_ids": intermediate_cases,
                        "hop_count": hops,
                        "edge_records": edge_records,
                        "edge_weight_product": math.prod(edge_weights),
                        "hop_decay_product": hop_decay**hops,
                        "damping_product": damping**hops,
                        "raw_decayed_score": raw_score,
                    }
                )
            return
        if hops >= max_hops:
            return
        for next_node, probability, edge_meta in reverse_adjacency.get(node, []):
            if next_node in reverse_nodes:
                continue
            next_factor = factor_product * edge_factor * probability
            if alpha * next_factor < 1e-14:
                continue
            reverse_edges.append(
                {
                    "from_node": next_node,
                    "to_node": node,
                    "probability": probability,
                    "base_weight": edge_meta.get("base_weight"),
                    "direction": edge_meta["direction"],
                    "relation_types": edge_meta["relation_types"],
                }
            )
            reverse_nodes.append(next_node)
            dfs(next_node, reverse_nodes, reverse_edges, next_factor)
            reverse_nodes.pop()
            reverse_edges.pop()

    target_node = _case_node(target_case_id)
    dfs(target_node, [target_node], [], 1.0)
    candidates.sort(
        key=lambda item: (
            -item["raw_decayed_score"],
            item["hop_count"],
            tuple(item["path_nodes_raw"]),
        )
    )
    return candidates[:top_k]


def _build_case_explanations(
    bundle: GraphBundle,
    seed_participant_ids: list[str],
    propagation: dict[str, Any],
    parameters: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    seed_nodes = {_participant_node(participant_id) for participant_id in seed_participant_ids}
    raw_scores = propagation["case_scores_raw"]
    normalized_scores = propagation["case_scores_normalized"]
    normalization_factor = float(propagation["normalization_factor"])
    path_decimals = int(parameters["path_decimals"])
    score_decimals = int(parameters["score_decimals"])
    warnings: list[str] = []
    explanations: list[dict[str, Any]] = []

    for case_id in bundle.case_order:
        case = bundle.cases[case_id]
        rule_score, rule_hits = _score_case_rules(case)
        raw_final = float(raw_scores[case_id])
        normalized_final = float(normalized_scores[case_id])
        candidates = _candidate_paths_for_case(
            case_id,
            seed_nodes,
            bundle.reverse_adjacency,
            parameters,
        )

        max_path_raw = max(
            (float(candidate["raw_decayed_score"]) for candidate in candidates),
            default=0.0,
        )
        if raw_final > 0 and max_path_raw + 1e-12 < raw_final:
            warnings.append(
                f"{case_id}: 传播终值 {raw_final:.12g} 高于前K路径最大值 "
                f"{max_path_raw:.12g}，路径导出可能未覆盖更长路径。"
            )

        winner_tolerance = max(1e-12, max_path_raw * 1e-9)
        winner_indexes = [
            index
            for index, candidate in enumerate(candidates)
            if max_path_raw - float(candidate["raw_decayed_score"]) <= winner_tolerance
        ]
        contributions = [0.0 for _ in candidates]
        if winner_indexes and max_path_raw > 0:
            share = normalized_final / len(winner_indexes)
            for index in winner_indexes:
                contributions[index] = share
            rounded = [_round(value, path_decimals) for value in contributions]
            rounded_total = _round(normalized_final, path_decimals)
            residual = rounded_total - sum(rounded)
            rounded[winner_indexes[0]] = _round(
                rounded[winner_indexes[0]] + residual,
                path_decimals,
            )
            contributions = rounded

        top_paths: list[dict[str, Any]] = []
        for index, candidate in enumerate(candidates):
            seed_node = candidate["seed_participant_node"]
            seed_id = seed_node.split(":", 1)[1]
            seed_meta = bundle.participant_nodes.get(seed_id, {})
            path_case_ids = [
                node.split(":", 1)[1]
                for node in candidate["path_nodes_raw"]
                if node.startswith("case:")
            ]
            edge_records = []
            for edge in candidate["edge_records"]:
                edge_records.append(
                    {
                        "from": edge["from_node"].split(":", 1)[1],
                        "from_type": (
                            "case"
                            if edge["from_node"].startswith("case:")
                            else "participant"
                        ),
                        "to": edge["to_node"].split(":", 1)[1],
                        "to_type": (
                            "case"
                            if edge["to_node"].startswith("case:")
                            else "participant"
                        ),
                        "direction": edge["direction"],
                        "probability": _round(edge["probability"], path_decimals),
                        "base_weight": _round(edge["base_weight"], path_decimals),
                        "relation_types": edge["relation_types"],
                    }
                )
            winner = index in winner_indexes
            top_paths.append(
                {
                    "rank": index + 1,
                    "seed_participant_id": seed_id,
                    "seed_participant_name": seed_meta.get("name", ""),
                    "seed_participant_type": seed_meta.get("entity_type", ""),
                    "intermediate_case_ids": candidate["intermediate_case_ids"],
                    "target_case_id": case_id,
                    "path_case_ids": path_case_ids,
                    "path_nodes": [
                        {
                            "node_id": node.split(":", 1)[1],
                            "node_type": "case" if node.startswith("case:") else "participant",
                        }
                        for node in candidate["path_nodes_raw"]
                    ],
                    "hop_count": candidate["hop_count"],
                    "edges": edge_records,
                    "edge_weight_product": _round(
                        candidate["edge_weight_product"], path_decimals
                    ),
                    "hop_decay_product": _round(
                        candidate["hop_decay_product"], path_decimals
                    ),
                    "damping_product": _round(
                        candidate["damping_product"], path_decimals
                    ),
                    "raw_decayed_score": _round(
                        candidate["raw_decayed_score"], path_decimals
                    ),
                    "contribution": _round(contributions[index], path_decimals),
                    "attribution_status": (
                        "max_merge_winner" if winner else "supporting_path_not_selected_by_max"
                    ),
                    "attribution_note": (
                        "最大合并规则下承载最终风险；同分路径按份数均分。"
                        if winner
                        else "证据路径有效，但未改变最大值，贡献记0以避免重复计分。"
                    ),
                }
            )

        contribution_sum_raw = sum(float(path["contribution"]) for path in top_paths)
        contribution_sum = _round(contribution_sum_raw, path_decimals)
        risk_score = _round(normalized_final, score_decimals)
        tolerance = float(parameters["decomposition_tolerance"])
        within_tolerance = abs(contribution_sum - risk_score) <= tolerance
        if not within_tolerance:
            warnings.append(
                f"{case_id}: 分数分解之和 {contribution_sum} 与终值 {risk_score} "
                f"超出容差 {tolerance}。"
            )
        explanations.append(
            {
                "case_id": case_id,
                "risk_score": risk_score,
                "risk_score_display": f"{risk_score:.{score_decimals}f}",
                "raw_risk_score": _round(raw_final, path_decimals),
                "normalized_risk_score_unrounded": normalized_final,
                "normalization_factor": _round(normalization_factor, 12),
                "rule_score": _round(rule_score, score_decimals),
                "rule_score_display": f"{rule_score:.{score_decimals}f}",
                "rule_hits": rule_hits,
                "score_decomposition": {
                    "method": (
                        "max_merged_path_attribution: 先按衰减后路径最大值合并，"
                        "再对胜出路径做不可重复分配"
                    ),
                    "top_k": len(top_paths),
                    "path_contributions_sum": contribution_sum,
                    "final_risk_score": risk_score,
                    "absolute_difference": _round(abs(contribution_sum - risk_score), 12),
                    "tolerance": tolerance,
                    "within_tolerance": within_tolerance,
                    "max_merged_raw_path_score": _round(max_path_raw, path_decimals),
                    "raw_final_score": _round(raw_final, path_decimals),
                    "top_k_raw_scores_sum": _round(
                        sum(float(path["raw_decayed_score"]) for path in top_paths),
                        path_decimals,
                    ),
                    "anti_inflation_note": (
                        "原始路径分值不直接相加；只有最大合并后的胜出路径获得归因贡献。"
                    ),
                },
                "top_paths": top_paths,
            }
        )
    return explanations, warnings


def _community_fallback(projection: nx.Graph) -> list[set[str]]:
    """Deterministic weighted label propagation used if Louvain is unavailable."""

    labels = {node: node for node in sorted(projection.nodes)}
    for _ in range(100):
        changed = False
        for node in sorted(projection.nodes):
            scores: dict[str, float] = defaultdict(float)
            for neighbor in sorted(projection.neighbors(node)):
                weight = float(projection[node][neighbor].get("weight", 1.0))
                scores[labels[neighbor]] += weight
            if not scores:
                continue
            best_label = sorted(scores, key=lambda label: (-scores[label], label))[0]
            if best_label != labels[node]:
                labels[node] = best_label
                changed = True
        if not changed:
            break
    groups: dict[str, set[str]] = defaultdict(set)
    for node, label in labels.items():
        groups[label].add(node)
    return sorted(groups.values(), key=lambda group: (-len(group), min(group)))


def _detect_gangs(
    bundle: GraphBundle,
    normalized_scores: dict[str, float],
    parameters: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    globals_mean = (
        sum(normalized_scores[case_id] for case_id in bundle.case_order)
        / len(bundle.case_order)
        if bundle.case_order
        else 0.0
    )
    resolution = float(parameters["community_resolution"])
    min_cases = int(parameters["community_min_cases"])
    multiplier = float(parameters["community_mean_score_multiplier"])
    try:
        communities = list(
            louvain_communities(
                bundle.projection,
                weight="weight",
                resolution=resolution,
                seed=int(parameters["seed"]),
            )
        )
        algorithm = "weighted_louvain_communities"
    except (ImportError, ModuleNotFoundError):
        communities = _community_fallback(bundle.projection)
        algorithm = "deterministic_weighted_label_propagation_fallback"
    communities = sorted(
        communities,
        key=lambda group: (-len(group), tuple(sorted(group))),
    )

    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for community in communities:
        member_nodes = sorted(community)
        member_cases = [
            node.split(":", 1)[1]
            for node in member_nodes
            if node.startswith("case:")
            and node.split(":", 1)[1] in bundle.cases
        ]
        if len(member_cases) < min_cases:
            rejected.append(
                {
                    "member_case_ids": member_cases,
                    "reason": "member_count_below_minimum",
                    "mean_risk_score": _round(
                        sum(normalized_scores[case_id] for case_id in member_cases)
                        / len(member_cases),
                        8,
                    )
                    if member_cases
                    else 0.0,
                }
            )
            continue
        mean_score = sum(normalized_scores[case_id] for case_id in member_cases) / len(
            member_cases
        )
        threshold = globals_mean * multiplier
        if mean_score <= threshold:
            rejected.append(
                {
                    "member_case_ids": member_cases,
                    "reason": "mean_risk_not_above_global_threshold",
                    "mean_risk_score": _round(mean_score, 8),
                    "required_mean_risk_score": _round(threshold, 8),
                }
            )
            continue

        internal_edges: list[dict[str, Any]] = []
        member_set = set(member_cases)
        for first, second in itertools.combinations(member_cases, 2):
            if second in member_set and first in member_set:
                entry = bundle.projection_weights.get((first, second))
                if entry:
                    internal_edges.append(entry)
        total_weight = sum(float(entry["weight"]) for entry in internal_edges)
        possible_pairs = len(member_cases) * (len(member_cases) - 1) / 2
        average_weight = total_weight / possible_pairs if possible_pairs else 0.0
        density = len(internal_edges) / possible_pairs if possible_pairs else 0.0

        participant_support: list[dict[str, Any]] = []
        for participant_id in sorted(bundle.participant_nodes):
            linked = [
                case_id
                for case_id in bundle.participant_cases.get(participant_id, [])
                if case_id in member_set
            ]
            if len(linked) < 2:
                continue
            support_weight = sum(
                float(bundle.participant_to_case[(participant_id, case_id)]["scaled_weight"])
                for case_id in linked
            )
            participant_meta = bundle.participant_nodes[participant_id]
            participant_support.append(
                {
                    "participant_id": participant_id,
                    "name": participant_meta["name"],
                    "entity_type": participant_meta["entity_type"],
                    "linked_member_case_count": len(linked),
                    "linked_member_case_ids": sorted(linked),
                    "support_weight": _round(support_weight, 8),
                }
            )
        participant_support.sort(
            key=lambda item: (
                -item["linked_member_case_count"],
                -item["support_weight"],
                item["participant_id"],
            )
        )
        accepted.append(
            {
                "member_case_ids": sorted(member_cases),
                "member_count": len(member_cases),
                "mean_risk_score": _round(mean_score, 8),
                "global_mean_risk_score": _round(globals_mean, 8),
                "score_multiple_of_global_mean": _round(
                    mean_score / globals_mean if globals_mean > 0 else 0.0,
                    6,
                ),
                "required_score_multiple": multiplier,
                "internal_association_strength": {
                    "total_projected_weight": _round(total_weight, 8),
                    "average_case_pair_weight": _round(average_weight, 8),
                    "density": _round(density, 6),
                    "internal_case_pair_count": len(internal_edges),
                    "possible_case_pair_count": int(possible_pairs),
                },
                "core_participants": participant_support[:8],
            }
        )

    accepted.sort(
        key=lambda group: (
            -group["member_count"],
            -group["mean_risk_score"],
            tuple(group["member_case_ids"]),
        )
    )
    for index, group in enumerate(accepted, start=1):
        group["gang_id"] = f"G{index:03d}"
    metadata = {
        "algorithm": algorithm,
        "resolution": resolution,
        "min_cases": min_cases,
        "mean_score_multiplier": multiplier,
        "global_mean_risk_score": _round(globals_mean, 8),
        "candidate_community_count": len(communities),
        "accepted_gang_count": len(accepted),
        "rejected_communities": rejected,
    }
    return accepted, metadata


def _build_truth(
    labels: list[dict[str, Any]], raw_to_canonical: dict[str, str]
) -> tuple[set[str], dict[str, list[str]], set[str]]:
    fraud_cases: set[str] = set()
    rings: dict[str, set[str]] = defaultdict(set)
    seed_participants: set[str] = set()
    for label in labels:
        if int(label["label"]) != 1:
            continue
        if label["subject_type"] == "case":
            fraud_cases.add(label["subject_id"])
            if label["ring_id"]:
                rings[label["ring_id"]].add(label["subject_id"])
        elif label["subject_type"] == "participant":
            seed_participants.add(raw_to_canonical[label["subject_id"]])
    return (
        fraud_cases,
        {ring_id: sorted(case_ids) for ring_id, case_ids in sorted(rings.items())},
        seed_participants,
    )


def _ranking_items(
    bundle: GraphBundle,
    scores: dict[str, float],
    rule_scores: dict[str, float],
    score_decimals: int,
    source: str,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for case_id in bundle.case_order:
        case = bundle.cases[case_id]
        score = _round(scores[case_id], score_decimals)
        items.append(
            {
                "case_id": case_id,
                "score": score,
                "score_display": f"{score:.{score_decimals}f}",
                "rule_score": _round(rule_scores[case_id], score_decimals),
                "claim_amount": _round(case["claim_amount"], 2),
                "accident_type": case["accident_type"],
                "region": case["region"],
                "ranking_source": source,
            }
        )
    if source == "propagation":
        items.sort(
            key=lambda item: (
                -item["score"],
                -item["rule_score"],
                item["case_id"],
            )
        )
    else:
        items.sort(
            key=lambda item: (
                -item["score"],
                -item["claim_amount"],
                item["case_id"],
            )
        )
    for rank, item in enumerate(items, start=1):
        item["rank"] = rank
    return items


def _precision_at_k(ranking: list[dict[str, Any]], truth: set[str], k: int) -> float:
    top_k = ranking[:k]
    if not top_k:
        return 0.0
    return sum(1 for item in top_k if item["case_id"] in truth) / len(top_k)


def _gang_recall(
    gangs: list[dict[str, Any]],
    true_rings: dict[str, list[str]],
    overlap_threshold: float,
) -> tuple[float, float, list[dict[str, Any]]]:
    if not true_rings:
        return 0.0, 0.0, []
    detected = [set(group["member_case_ids"]) for group in gangs]
    ring_results: list[dict[str, Any]] = []
    hit_count = 0
    covered_cases: set[str] = set()
    all_true_cases: set[str] = set()
    for ring_id, ring_cases in sorted(true_rings.items()):
        ring_set = set(ring_cases)
        all_true_cases.update(ring_set)
        best_overlap: set[str] = set()
        best_gang_id: str | None = None
        for group in gangs:
            overlap = ring_set.intersection(group["member_case_ids"])
            if len(overlap) > len(best_overlap):
                best_overlap = overlap
                best_gang_id = group["gang_id"]
        ratio = len(best_overlap) / len(ring_set) if ring_set else 0.0
        hit = ratio >= overlap_threshold
        if hit:
            hit_count += 1
        covered_cases.update(best_overlap)
        ring_results.append(
            {
                "ring_id": ring_id,
                "true_case_count": len(ring_set),
                "matched_gang_id": best_gang_id,
                "overlap_case_count": len(best_overlap),
                "overlap_ratio": _round(ratio, 6),
                "hit": hit,
            }
        )
    group_recall = hit_count / len(true_rings)
    case_coverage = (
        len(covered_cases) / len(all_true_cases) if all_true_cases else 0.0
    )
    return group_recall, case_coverage, ring_results


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        _json_safe(payload),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def analyze(
    input_dir: Path,
    output_dir: Path,
    *,
    parameters: dict[str, Any] | None = None,
    write_split_outputs: bool = True,
) -> tuple[dict[str, Any], int]:
    """Run the complete analysis and write deterministic JSON reports."""

    params = dict(DEFAULT_PARAMETERS)
    if parameters:
        params.update(parameters)
    paths = DataPaths.from_dir(input_dir)
    missing = [str(path) for path in paths.as_dict().values() if not Path(path).exists()]
    if missing:
        raise FileNotFoundError(f"缺少输入文件: {', '.join(missing)}")

    errors: list[dict[str, Any]] = []
    cases, case_order = _load_cases(paths.cases, errors)
    raw_participants = _load_participants(paths.participants, errors)
    valid_relations = _load_relations(paths.relations, cases, raw_participants, errors)
    valid_labels = _load_labels(paths.labels, cases, raw_participants, errors)
    participant_nodes, raw_to_canonical, participant_dedup = _deduplicate_participants(
        raw_participants
    )
    deduplicated_relations, relation_dedup = _deduplicate_relations(
        valid_relations, raw_to_canonical
    )
    bundle = _build_graph(
        cases,
        case_order,
        participant_nodes,
        deduplicated_relations,
    )
    bundle.dedup = {
        **participant_dedup,
        **relation_dedup,
    }

    fraud_cases, true_rings, seed_participants = _build_truth(
        valid_labels, raw_to_canonical
    )
    propagation = _run_max_label_propagation(
        bundle, sorted(seed_participants), params
    )
    explanations, explanation_warnings = _build_case_explanations(
        bundle, sorted(seed_participants), propagation, params
    )
    gangs, gang_metadata = _detect_gangs(
        bundle,
        propagation["case_scores_normalized"],
        params,
    )

    rule_scores: dict[str, float] = {}
    rule_hits_by_case: dict[str, list[dict[str, Any]]] = {}
    for case_id in case_order:
        score, hits = _score_case_rules(cases[case_id])
        rule_scores[case_id] = score
        rule_hits_by_case[case_id] = hits

    propagation_ranking = _ranking_items(
        bundle,
        propagation["case_scores_normalized"],
        rule_scores,
        int(params["score_decimals"]),
        "propagation",
    )
    baseline_ranking = _ranking_items(
        bundle,
        rule_scores,
        rule_scores,
        int(params["score_decimals"]),
        "single_case_rules",
    )
    precision_10_model = _precision_at_k(propagation_ranking, fraud_cases, 10)
    precision_20_model = _precision_at_k(propagation_ranking, fraud_cases, 20)
    precision_10_base = _precision_at_k(baseline_ranking, fraud_cases, 10)
    precision_20_base = _precision_at_k(baseline_ranking, fraud_cases, 20)
    gang_recall_model, gang_case_coverage_model, ring_results = _gang_recall(
        gangs,
        true_rings,
        float(params["community_truth_overlap"]),
    )
    gang_recall_base = 0.0
    gang_case_coverage_base = 0.0
    model_not_worse = (
        precision_10_model >= precision_10_base
        and precision_20_model >= precision_20_base
    )
    fallback_applied = not model_not_worse
    if fallback_applied:
        fallback_reason = (
            "传播模型未能同时在 Precision@10 与 Precision@20 上不劣于单案规则基线；"
            "最终可疑清单回退到基线排序，两套完整排序均保留。"
        )
        final_ranking = baseline_ranking
        final_ranking_source = "single_case_rule_fallback"
    else:
        fallback_reason = None
        final_ranking = propagation_ranking
        final_ranking_source = "propagation"

    comparison_table = [
        {
            "metric": "Precision@10",
            "baseline": _round(precision_10_base, 6),
            "propagation": _round(precision_10_model, 6),
            "delta": _round(precision_10_model - precision_10_base, 6),
        },
        {
            "metric": "Precision@20",
            "baseline": _round(precision_20_base, 6),
            "propagation": _round(precision_20_model, 6),
            "delta": _round(precision_20_model - precision_20_base, 6),
        },
        {
            "metric": "GangRecall",
            "baseline": _round(gang_recall_base, 6),
            "propagation": _round(gang_recall_model, 6),
            "delta": _round(gang_recall_model - gang_recall_base, 6),
        },
    ]

    error_items = sorted(
        errors,
        key=lambda item: (
            item["source_file"],
            item["row_number"],
            item["category"],
            item.get("case_id") or "",
            item.get("participant_id") or "",
        ),
    )
    for index, item in enumerate(error_items, start=1):
        item["error_id"] = f"ERR-{index:04d}"
    errors_by_category: dict[str, int] = defaultdict(int)
    for item in error_items:
        errors_by_category[item["category"]] += 1

    explanation_by_case = {item["case_id"]: item for item in explanations}
    suspect_items: list[dict[str, Any]] = []
    for item in final_ranking:
        case_id = item["case_id"]
        explanation = explanation_by_case[case_id]
        suspect_items.append(
            {
                **item,
                "top_seed_participant_id": (
                    explanation["top_paths"][0]["seed_participant_id"]
                    if explanation["top_paths"]
                    else None
                ),
                "top_path_hops": (
                    explanation["top_paths"][0]["hop_count"]
                    if explanation["top_paths"]
                    else None
                ),
                "rule_hits": explanation["rule_hits"],
            }
        )

    input_hashes = {
        name: _sha256(Path(path))
        for name, path in sorted(paths.as_dict().items())
    }
    manifest_path = input_dir / "manifest.json"
    input_manifest = None
    if manifest_path.exists():
        try:
            input_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            input_manifest = None

    linked_relation_counts: dict[str, int] = defaultdict(int)
    for relation in valid_relations:
        linked_relation_counts[relation["case_id"]] += 1
    skipped_by_source: dict[str, int] = defaultdict(int)
    for item in error_items:
        skipped_by_source[item["source_file"]] += 1
    raw_case_rows = len(cases) + skipped_by_source.get("cases.csv", 0)
    raw_participant_rows = len(raw_participants) + skipped_by_source.get(
        "participants.csv", 0
    )
    raw_relation_rows = len(valid_relations) + skipped_by_source.get(
        "relations.csv", 0
    )
    raw_label_rows = len(valid_labels) + skipped_by_source.get(
        "fraud_labels.csv", 0
    )
    loaded_entry_count = (
        len(cases) + len(raw_participants) + len(valid_relations) + len(valid_labels)
    )
    raw_entry_count = (
        raw_case_rows
        + raw_participant_rows
        + raw_relation_rows
        + raw_label_rows
    )
    case_ledger = [
        {
            "case_id": case_id,
            "status": "analyzed",
            "source_row": cases[case_id]["source_row"],
            "valid_relation_rows": linked_relation_counts.get(case_id, 0),
            "deduplicated_relation_edges": sum(
                1
                for key in bundle.case_to_participant
                if key[0] == case_id
            ),
            "has_positive_case_label": case_id in fraud_cases,
        }
        for case_id in case_order
    ]
    warnings: list[str] = []
    if propagation["warning"]:
        warnings.append(propagation["warning"])
    warnings.extend(explanation_warnings)
    status = "partial_success" if error_items else "success"
    exit_code = 2 if error_items else 0

    graph_policy = {
        "relation_base_weights": RELATION_BASE_WEIGHTS,
        "participant_count_scale_bands": [
            {"max_case_count": max_count, "scale": scale}
            for max_count, scale in COUNT_SCALE_BANDS
        ],
        "participant_amount_scale_bands": [
            {
                "max_total_case_amount": (
                    None if math.isinf(max_amount) else max_amount
                ),
                "scale": scale,
            }
            for max_amount, scale in AMOUNT_SCALE_BANDS
        ],
        "case_to_participant_probability": "relation_base_weight / case_base_weight_sum",
        "participant_to_case_probability": (
            "scaled_weight / participant_scaled_weight_sum; "
            "scaled_weight=min(1, base_weight*count_scale*amount_scale)"
        ),
        "hop_decay": params["hop_decay"],
        "merge_policy": "decay_then_max",
    }
    report: dict[str, Any] = {
        "schema_version": "1.0",
        "run": {
            "command_entry": "fraud_graph_analyzer.py",
            "parameters": params,
            "status": status,
            "exit_code": exit_code,
            "warnings": warnings,
            "fallback_applied": fallback_applied,
        },
        "input": {
            "files": paths.as_dict(),
            "file_sha256": input_hashes,
            "manifest": input_manifest,
            "case_rows_loaded": len(cases),
            "participant_rows_loaded": len(raw_participants),
            "relation_rows_loaded": len(valid_relations),
            "label_rows_loaded": len(valid_labels),
        },
        "graph": {
            **bundle.stats,
            "policy": graph_policy,
            "dedup": bundle.dedup,
            "participants": [
                {
                    "participant_id": participant_id,
                    "entity_type": participant_nodes[participant_id]["entity_type"],
                    "entity_types": participant_nodes[participant_id]["entity_types"],
                    "name": participant_nodes[participant_id]["name"],
                    "id_tail": participant_nodes[participant_id]["id_tail"],
                    "linked_case_count": bundle.participant_scales.get(
                        participant_id, {}
                    ).get("linked_case_count", 0),
                    "merged": participant_nodes[participant_id]["merged"],
                    "raw_ids": participant_nodes[participant_id]["raw_ids"],
                }
                for participant_id in sorted(participant_nodes)
            ],
        },
        "propagation": {
            **propagation,
            "case_scores_raw": {
                case_id: _round(propagation["case_scores_raw"][case_id], 12)
                for case_id in case_order
            },
            "case_scores_normalized": {
                case_id: _round(
                    propagation["case_scores_normalized"][case_id],
                    int(params["score_decimals"]),
                )
                for case_id in case_order
            },
        },
        "suspect_ranking": suspect_items,
        "gangs": {
            **gang_metadata,
            "groups": gangs,
        },
        "case_explanations": explanations,
        "evaluation": {
            "evaluation_set": {
                "total_cases": len(case_order),
                "labeled_fraud_cases": sorted(fraud_cases),
                "labeled_fraud_case_count": len(fraud_cases),
                "true_rings": true_rings,
                "seed_participant_ids": sorted(seed_participants),
            },
            "metric_definitions": {
                "Precision@k": "top-k 排序中历史欺诈案件占比",
                "GangRecall": "被检出团伙覆盖至少50%成员案件的真实欺诈团伙占比",
                "GangCaseCoverage": "真实欺诈案件中落入任一检出团伙的比例",
                "baseline_gang_recall": (
                    "单案规则基线不具备跨案团伙划分能力，团伙召回率记为0"
                ),
            },
            "comparison_table": comparison_table,
            "gang_case_coverage": {
                "baseline": gang_case_coverage_base,
                "propagation": _round(gang_case_coverage_model, 6),
            },
            "ring_evaluation": ring_results,
            "model_not_worse_on_precision": model_not_worse,
            "fallback_applied": fallback_applied,
            "fallback_reason": fallback_reason,
            "final_ranking_source": final_ranking_source,
            "baseline_ranking": baseline_ranking,
            "propagation_ranking": propagation_ranking,
        },
        "errors": {
            "count": len(error_items),
            "by_category": dict(sorted(errors_by_category.items())),
            "items": error_items,
        },
        "case_accounting": {
            "raw_case_rows": raw_case_rows,
            "valid_case_rows": len(cases),
            "skipped_case_rows": skipped_by_source.get("cases.csv", 0),
            "analyzed_case_count": len(case_order),
            "skipped_relation_rows": skipped_by_source.get("relations.csv", 0),
            "skipped_participant_rows": skipped_by_source.get(
                "participants.csv", 0
            ),
            "skipped_label_rows": skipped_by_source.get("fraud_labels.csv", 0),
            "raw_entry_count": raw_entry_count,
            "loaded_entry_count": loaded_entry_count,
            "skipped_entry_count": len(error_items),
            "skipped_entry_ids": [item["error_id"] for item in error_items],
            "skipped_by_source": dict(sorted(skipped_by_source.items())),
            "reconciled": raw_entry_count
            == loaded_entry_count + len(error_items)
            and raw_case_rows == len(case_order) + skipped_by_source.get("cases.csv", 0),
            "case_ledger": case_ledger,
        },
    }

    _write_json(output_dir / "fraud_analysis_report.json", report)
    if write_split_outputs:
        _write_json(
            output_dir / "suspicious_cases.json",
            {
                "schema_version": "1.0",
                "ranking_source": final_ranking_source,
                "score_format": f"0.{'0' * int(params['score_decimals'])}",
                "items": suspect_items,
            },
        )
        _write_json(
            output_dir / "fraud_gangs.json",
            {
                "schema_version": "1.0",
                **gang_metadata,
                "groups": gangs,
            },
        )
        _write_json(
            output_dir / "case_explanations.json",
            {
                "schema_version": "1.0",
                "score_format": f"0.{'0' * int(params['score_decimals'])}",
                "cases": explanations,
            },
        )
        _write_json(
            output_dir / "baseline_comparison.json",
            {
                "schema_version": "1.0",
                **report["evaluation"],
            },
        )
    return report, exit_code


def prepare_inputs(input_dir: Path, seed: int) -> dict[str, Any]:
    from .synthetic import generate_synthetic_data

    return generate_synthetic_data(input_dir, seed)
