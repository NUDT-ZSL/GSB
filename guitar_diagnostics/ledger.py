"""Append-only diagnostic ledger, retrieval, aggregation and recommendations."""

from __future__ import annotations

import hashlib
import json
import csv
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .templates import canonical_json_bytes
from .workspace import Workspace


def diagnosis_key(record: dict[str, Any]) -> str:
    return "|".join(
        (
            str(record["luthier_id"]),
            str(record["round_id"]),
            str(record["recording_id"]),
            str(record["position"]),
        )
    )


def basis_hash(record: dict[str, Any]) -> str:
    basis = {
        "diagnosis_basis": record.get("diagnosis_basis", {}),
        "sample_rate": record.get("sample_rate"),
        "summary": {
            "phone_count": record.get("summary", {}).get("phone_count"),
            "judgeable_count": record.get("summary", {}).get("judgeable_count"),
            "undecidable_count": record.get("summary", {}).get("undecidable_count"),
        },
    }
    return hashlib.sha256(canonical_json_bytes(basis)).hexdigest()


def append_diagnosis(ws: Workspace, record: dict[str, Any]) -> dict[str, Any]:
    """Append a successful diagnosis and return the exact ledger event.

    Rejected validation and endpoint/alignment failures never reach this API.
    """

    if record.get("status") != "ok":
        raise ValueError(
            f"仅接受 status=ok 的诊断记录，拒绝写入 {record.get('status')!r}"
        )
    key = diagnosis_key(record)
    existing = read_ledger(ws.ledger_path)
    previous = [event for event in existing if event.get("diagnosis_key") == key]
    revision = max((int(event["revision"]) for event in previous), default=0) + 1
    previous_event = max(
        previous, key=lambda event: int(event["revision"]), default=None
    )
    current_basis = basis_hash(record)
    event_identity = {
        "diagnosis_key": key,
        "revision": revision,
        "basis_hash": current_basis,
    }
    record_id = hashlib.sha256(
        canonical_json_bytes(event_identity)
    ).hexdigest()[:24]
    event = {
        "schema_version": "1.0",
        "record_id": f"diag_{record_id}",
        "diagnosis_key": key,
        "revision": revision,
        "basis_hash": current_basis,
        "previous_record_id": (
            previous_event["record_id"] if previous_event is not None else None
        ),
        "is_rediagnosis": previous_event is not None,
        "status": "ok",
        "diagnosis": record,
    }
    ws.ledger_dir.mkdir(parents=True, exist_ok=True)
    with ws.ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                event,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )
    return event


def read_ledger(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"账本第 {line_number} 行 JSON 损坏: {exc}"
                ) from exc
            if not isinstance(event, dict):
                raise ValueError(f"账本第 {line_number} 行不是对象")
            events.append(event)
    return events


def latest_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for event in events:
        key = str(event.get("diagnosis_key"))
        if (
            key not in latest
            or int(event.get("revision", 0)) > int(latest[key].get("revision", 0))
        ):
            latest[key] = event
    return sorted(
        latest.values(),
        key=lambda event: (
            str(event["diagnosis"]["luthier_id"]),
            str(event["diagnosis"]["round_id"]),
            str(event["diagnosis"]["recording_id"]),
            str(event["diagnosis"]["position"]),
        ),
    )


def search_ledger(
    ws: Workspace,
    *,
    luthier_id: str | None = None,
    round_id: str | None = None,
    position: str | None = None,
    latest_only: bool = False,
) -> list[dict[str, Any]]:
    events = read_ledger(ws.ledger_path)
    if latest_only:
        events = latest_events(events)
    result: list[dict[str, Any]] = []
    for event in events:
        diagnosis = event.get("diagnosis", {})
        if luthier_id is not None and diagnosis.get("luthier_id") != luthier_id:
            continue
        if round_id is not None and diagnosis.get("round_id") != round_id:
            continue
        if position is not None and diagnosis.get("position") != position:
            continue
        result.append(event)
    return result


def aggregate_diagnoses(
    events: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Aggregate latest events per luthier and globally.

    The caller should pass ``latest_events``.  Each phone occurrence contributes
    once; rediagnosed revisions of the same recording are not accumulated.
    """

    by_scope: dict[str, dict[str, dict[str, Any]]] = {
        "__global__": defaultdict(dict),
    }
    for event in events:
        diagnosis = event["diagnosis"]
        luthier_id = str(diagnosis["luthier_id"])
        luthier_pairs = by_scope.setdefault(luthier_id, defaultdict(dict))
        for phone in diagnosis.get("phones", []):
            pair_id = phone["pair_id"]
            for scope, container in (
                ("__global__", by_scope["__global__"]),
                (luthier_id, luthier_pairs),
            ):
                stats = container.setdefault(
                    pair_id,
                    _empty_pair_stats(phone, scope, luthier_id),
                )
                _accumulate_phone(stats, phone)
    result: dict[str, list[dict[str, Any]]] = {}
    for scope, pairs in by_scope.items():
        scored: list[dict[str, Any]] = []
        for pair_id, stats in pairs.items():
            finalize_pair_stats(stats)
            scored.append(stats)
        scored.sort(
            key=lambda item: (
                0 if item["calibration_status"] == "calibrated" else 1,
                -float(item["priority_score"]),
                -int(item["confusion_frequency"]),
                float(item["average_distinguishing_margin"]),
                item["pair_id"],
            )
        )
        result[scope] = scored
    return result


def _empty_pair_stats(
    phone: dict[str, Any], scope: str, luthier_id: str
) -> dict[str, Any]:
    return {
        "scope": scope,
        "luthier_id": luthier_id,
        "pair_id": phone["pair_id"],
        "category_id": phone["category_id"],
        "category": phone["category"],
        "occurrences": 0,
        "judgeable_count": 0,
        "undecidable_count": 0,
        "confusion_frequency": 0,
        "non_confusion_count": 0,
        "calibrated_occurrences": 0,
        "uncalibrated_occurrences": 0,
        "manual_confusion_count": 0,
        "margin_values_judgeable": [],
        "margin_values_all": [],
        "recording_keys": set(),
    }


def _accumulate_phone(stats: dict[str, Any], phone: dict[str, Any]) -> None:
    stats["occurrences"] += 1
    decision = phone.get("decision", {})
    margin = float(decision.get("minimum_distinguishing_margin", 0.0))
    stats["margin_values_all"].append(margin)
    annotation = phone.get("annotation", {})
    if annotation.get("status") == "calibrated":
        stats["calibrated_occurrences"] += 1
        if annotation.get("manual_confusion") is True:
            stats["manual_confusion_count"] += 1
    else:
        stats["uncalibrated_occurrences"] += 1
    if decision.get("status") == "judgeable":
        stats["judgeable_count"] += 1
        stats["margin_values_judgeable"].append(margin)
        if decision.get("is_confusion") is True:
            stats["confusion_frequency"] += 1
        else:
            stats["non_confusion_count"] += 1
    else:
        stats["undecidable_count"] += 1


def finalize_pair_stats(stats: dict[str, Any]) -> None:
    judgeable_margins = stats.pop("margin_values_judgeable")
    all_margins = stats.pop("margin_values_all")
    stats.pop("recording_keys", None)
    stats["average_distinguishing_margin"] = (
        round(float(sum(judgeable_margins) / len(judgeable_margins)), 8)
        if judgeable_margins
        else None
    )
    stats["average_margin_including_undecidable"] = (
        round(float(sum(all_margins) / len(all_margins)), 8)
        if all_margins
        else None
    )
    stats["minimum_distinguishing_margin"] = (
        round(float(min(judgeable_margins)), 8) if judgeable_margins else None
    )
    stats["confusion_rate"] = (
        round(stats["confusion_frequency"] / stats["judgeable_count"], 8)
        if stats["judgeable_count"]
        else None
    )
    stats["rejection_rate"] = (
        round(stats["undecidable_count"] / stats["occurrences"], 8)
        if stats["occurrences"]
        else None
    )
    if stats["uncalibrated_occurrences"] == 0:
        calibration_status = "calibrated"
    elif stats["calibrated_occurrences"] == 0:
        calibration_status = "uncalibrated"
    else:
        calibration_status = "partially_uncalibrated"
    stats["calibration_status"] = calibration_status
    average_margin = stats["average_distinguishing_margin"]
    margin_factor = (
        max(0.05, 1.0 - float(average_margin))
        if average_margin is not None
        else 0.05
    )
    stats["priority_score"] = round(
        float(stats["confusion_frequency"]) * margin_factor, 8
    )
    stats["sort_basis"] = {
        "formula": "priority_score = confusion_frequency * max(0.05, 1 - avg_margin)",
        "confusion_frequency": stats["confusion_frequency"],
        "average_distinguishing_margin": average_margin,
        "margin_factor": round(margin_factor, 8),
        "priority_score": stats["priority_score"],
        "tie_breakers": [
            "calibrated pair first",
            "higher confusion_frequency",
            "lower average_distinguishing_margin",
            "lexical pair_id",
        ],
    }


def build_recommendations(
    ws: Workspace, *, persist: bool = True
) -> dict[str, Any]:
    events = latest_events(read_ledger(ws.ledger_path))
    aggregates = aggregate_diagnoses(events)
    scope_groups: dict[str, list[dict[str, Any]]] = {}
    for scope, pairs in sorted(aggregates.items()):
        ranked: list[dict[str, Any]] = []
        for rank, pair in enumerate(pairs, start=1):
            eligible = pair["calibration_status"] == "calibrated"
            row = dict(pair)
            row["rank"] = rank
            row["ranking_eligible"] = eligible
            if eligible:
                row["recommendation"] = (
                    f"优先重练 {pair['category']}（{pair['pair_id']}）："
                    f"可判定混淆 {pair['confusion_frequency']} 次，"
                    f"平均区分裕度 {pair['average_distinguishing_margin']:.3f}"
                )
            else:
                row["recommendation"] = (
                    f"{pair['category']}（{pair['pair_id']}）诊断已汇总，"
                    "但人工听辨标注不完整，暂列为未校准，不据此下结论"
                )
            ranked.append(row)
        scope_groups[scope] = ranked
    value = {
        "schema_version": "1.0",
        "ledger_event_count": len(read_ledger(ws.ledger_path)),
        "latest_event_count": len(events),
        "ranking_formula": (
            "校准完整的音素对优先；其后按 "
            "confusion_frequency * max(0.05, 1 - average_margin) 降序"
        ),
        "scopes": scope_groups,
    }
    if persist:
        ws.ledger_dir.mkdir(parents=True, exist_ok=True)
        ws.recommendations_path.write_bytes(canonical_json_bytes(value))
        csv_path = ws.recommendations_path.with_suffix(".csv")
        columns = [
            "scope",
            "rank",
            "luthier_id",
            "pair_id",
            "category",
            "occurrences",
            "judgeable_count",
            "undecidable_count",
            "confusion_frequency",
            "average_distinguishing_margin",
            "priority_score",
            "calibration_status",
            "ranking_eligible",
            "recommendation",
        ]
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            for scope, rows in scope_groups.items():
                for row in rows:
                    writer.writerow(
                        {
                            **{column: row.get(column) for column in columns},
                            "scope": scope,
                        }
                    )
    return value


def read_recommendations(ws: Workspace) -> dict[str, Any]:
    with ws.recommendations_path.open("r", encoding="utf-8") as handle:
        return json.load(handle)

