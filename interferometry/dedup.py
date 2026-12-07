from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable

from .constants import STAGE_CODES
from .util import parse_datetime, round_float, sha256_json


@dataclass
class DedupResult:
    samples: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    selected_records: dict[str, dict[str, Any]]

    @property
    def sample_ids(self) -> set[str]:
        return {sample["sample_id"] for sample in self.samples}


def _record_order(record: dict[str, Any]) -> tuple[str, str, int]:
    return (
        str(record["measured_at"]),
        str(record["measurement_id"]),
        int(record.get("sequence_no", 0)),
    )


def _decision(
    record: dict[str, Any],
    decision: str,
    reason: str,
    *,
    retained_measurement_id: str = "",
    duplicate_of: str = "",
    final_retained_measurement_id: str = "",
) -> dict[str, Any]:
    return {
        "decision_id": f"DEC-{record['measurement_id']}",
        "workpiece_id": record["workpiece_id"],
        "process_stage": record["process_stage"],
        "measurement_id": record["measurement_id"],
        "measured_at": record["measured_at"],
        "status": record["status"],
        "phase_signature": record["phase_signature"],
        "fringe_density": round_float(float(record["fringe_density"]), 10),
        "decision": decision,
        "retained_measurement_id": retained_measurement_id,
        "duplicate_of": duplicate_of,
        "final_retained_measurement_id": final_retained_measurement_id,
        "reason": reason,
        "record_purpose": record.get("record_purpose", ""),
    }


def build_normalized_samples(records: Iterable[dict[str, Any]]) -> DedupResult:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[(record["workpiece_id"], record["process_stage"])].append(record)

    samples: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    selected_records: dict[str, dict[str, Any]] = {}

    for key in sorted(grouped):
        workpiece_id, process_stage = key
        stage_records = sorted(grouped[key], key=_record_order)
        valid_records = [record for record in stage_records if record["status"] == "valid"]
        if not valid_records:
            raise ValueError(f"no valid measurement for {key}")

        for record in stage_records:
            if record["status"] != "valid":
                decisions.append(
                    _decision(
                        record,
                        "EXCLUDE_VOIDED",
                        "measurement is voided and cannot seed a training sample"
                        + (f": {record['void_reason']}" if record.get("void_reason") else ""),
                    )
                )

        by_signature: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for record in valid_records:
            by_signature[record["phase_signature"]].append(record)

        signature_candidates: list[dict[str, Any]] = []
        duplicate_decisions: list[dict[str, Any]] = []
        for signature, signature_records in by_signature.items():
            signature_records.sort(key=_record_order)
            first = signature_records[0]
            signature_candidates.append(first)
            for duplicate in signature_records[1:]:
                duplicate_decision = _decision(
                    duplicate,
                    "EXCLUDE_SAME_SIGNATURE_DUPLICATE",
                    "phase sequence and fringe density exactly match the first valid "
                    f"measurement {first['measurement_id']}; later duplicate is not a new sample",
                    retained_measurement_id=first["measurement_id"],
                    duplicate_of=first["measurement_id"],
                )
                duplicate_decisions.append(duplicate_decision)
                decisions.append(duplicate_decision)

        signature_candidates.sort(key=_record_order)
        final_record = signature_candidates[-1]
        for duplicate_decision in duplicate_decisions:
            duplicate_decision["final_retained_measurement_id"] = final_record["measurement_id"]
        for candidate in signature_candidates[:-1]:
            decisions.append(
                _decision(
                    candidate,
                    "EXCLUDE_SUPERSEDED_BY_LATER_MEASUREMENT",
                    "a later valid re-measurement with a different phase/density signature "
                    f"({final_record['measurement_id']}) supersedes this older measurement",
                    retained_measurement_id=final_record["measurement_id"],
                    final_retained_measurement_id=final_record["measurement_id"],
                )
            )

        duplicate_count = len(by_signature[final_record["phase_signature"]]) - 1
        decisions.append(
            _decision(
                final_record,
                "KEEP_FIRST_VALID",
                "first valid record for its exact phase/density signature and final valid "
                "measurement for this workpiece/process stage",
                retained_measurement_id=final_record["measurement_id"],
                final_retained_measurement_id=final_record["measurement_id"],
            )
        )

        sample_id = f"SMP-{workpiece_id}-{STAGE_CODES[process_stage]}"
        sample = {
            "sample_id": sample_id,
            "workpiece_id": workpiece_id,
            "process_stage": process_stage,
            "measurement_id": final_record["measurement_id"],
            "measurement_at": final_record["measured_at"],
            "label": int(final_record["label"]),
            "label_measured_at": final_record["label_measured_at"],
            "phase_signature": final_record["phase_signature"],
            "fringe_density": round_float(float(final_record["fringe_density"]), 10),
            "phase_point_count": len(final_record["phase_sequence"]),
            "sequence_no": int(final_record["sequence_no"]),
            "exact_duplicate_suffix_count": duplicate_count,
            "measurement_status": final_record["status"],
            "label_after_snapshot": parse_datetime(final_record["label_measured_at"])
            > parse_datetime(final_record["measured_at"]),
        }
        samples.append(sample)
        selected_records[sample_id] = final_record

    samples.sort(key=lambda row: (row["workpiece_id"], row["process_stage"]))
    decisions.sort(
        key=lambda row: (
            row["workpiece_id"],
            row["process_stage"],
            row["measured_at"],
            row["measurement_id"],
        )
    )
    return DedupResult(samples=samples, decisions=decisions, selected_records=selected_records)


def dedup_summary(decisions: Iterable[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for decision in decisions:
        counts[decision["decision"]] += 1
    return dict(sorted(counts.items()))


def decision_set_hash(decisions: Iterable[dict[str, Any]]) -> str:
    rows = sorted(decisions, key=lambda row: row["decision_id"])
    return sha256_json(rows)

