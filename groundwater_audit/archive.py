"""Bounded, comparison-aware quarterly result archiving."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any


DEFAULT_RETENTION_LIMIT = 32


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def conclusion_digest(result: dict) -> str:
    """Digest only deterministic decision-bearing fields."""

    payload = {
        "schema_version": result.get("schema_version"),
        "input_canonical_sha256": result.get("input", {}).get("canonical_sha256"),
        "target_quarter": result.get("input", {}).get("target_quarter"),
        "overall": {
            key: result.get("overall", {}).get(key)
            for key in ("point_estimate", "interval_95", "historical_baseline")
        },
        "strata": [
            {
                key: row.get(key)
                for key in (
                    "stratum",
                    "population_size",
                    "sample_size",
                    "successes_observed",
                    "point_estimate",
                    "interval_95",
                    "evidence_categories",
                    "drift",
                )
            }
            for row in result.get("strata", [])
        ],
        "drift": result.get("drift"),
        "attribution": result.get("attribution"),
        "validation": {
            "reference_status": result.get("validation", {}).get("reference_status"),
            "all_gates_pass": result.get("validation", {}).get("all_gates_pass"),
        },
        "recommendation": result.get("recommendation"),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def bounded_summary(result: dict, digest: str) -> dict:
    """Small summary suitable for long-term retention."""

    validation = result.get("validation", {})
    return {
        "conclusion_digest": digest,
        "input_canonical_sha256": result.get("input", {}).get("canonical_sha256"),
        "input_raw_sha256": result.get("input", {}).get("raw_sha256"),
        "target_quarter": result.get("input", {}).get("target_quarter"),
        "input_summary": {
            key: result.get("input", {}).get(key)
            for key in (
                "canonical_rows",
                "quarter_count",
                "stratum_count",
                "sampled_wells_target",
                "observed_exceedances_target",
                "full_inspection_quarters",
            )
        },
        "overall": {
            key: result.get("overall", {}).get(key)
            for key in (
                "point_estimate",
                "interval_95",
                "historical_baseline",
                "observed_sampled_rate",
            )
        },
        "strata": [
            {
                key: row.get(key)
                for key in (
                    "stratum",
                    "population_size",
                    "sample_size",
                    "successes_observed",
                    "point_estimate",
                    "interval_95",
                    "evidence_categories",
                    "zero_events",
                    "single_well",
                    "uncertainty_share",
                    "weighted_event_share",
                    "weighted_shift_share",
                    "drift",
                )
            }
            for row in result.get("strata", [])
        ],
        "drift": result.get("drift"),
        "attribution": result.get("attribution"),
        "validation": {
            key: validation.get(key)
            for key in ("reference_status", "all_gates_pass", "limits")
        },
        "recommendation": result.get("recommendation"),
    }


def _safe_quarter_name(quarter: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", quarter)
    return safe or "quarter"


def _atomic_json_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def archive_result(
    result: dict,
    archive_dir: str | Path,
    *,
    retention_limit: int = DEFAULT_RETENTION_LIMIT,
) -> dict:
    """Store one bounded summary and compare with all prior conclusions."""

    directory = Path(archive_dir)
    quarter = str(result.get("input", {}).get("target_quarter") or "unknown")
    digest = conclusion_digest(result)
    input_sha = result.get("input", {}).get("canonical_sha256")
    path = directory / f"{_safe_quarter_name(quarter)}.json"
    manifest_path = directory / "manifest.json"

    payload = {"quarter": quarter, "retention_limit": retention_limit, "records": []}
    if path.exists():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {"quarter": quarter, "retention_limit": retention_limit, "records": []}

    records = payload.get("records", [])
    input_matches = [
        record
        for record in records
        if record.get("input_canonical_sha256") == input_sha
    ]
    prior_run_found = bool(input_matches)
    consistent = None
    if input_matches:
        consistent = any(
            record.get("conclusion_digest") == digest for record in input_matches
        )

    matched_record = next(
        (
            record
            for record in input_matches
            if record.get("conclusion_digest") == digest
        ),
        None,
    )
    run_number = sum(int(record.get("seen_count", 1)) for record in records) + 1
    if matched_record is not None:
        matched_record["seen_count"] = int(matched_record.get("seen_count", 1)) + 1
        matched_record["last_run_number"] = run_number
        action = "recognized_identical_conclusion"
        record_id = matched_record.get("record_id")
    else:
        record_id = f"{quarter}-{len(records) + 1}-{digest[:12]}"
        records.append(
            {
                "record_id": record_id,
                "conclusion_digest": digest,
                "input_canonical_sha256": input_sha,
                "first_run_number": run_number,
                "last_run_number": run_number,
                "seen_count": 1,
                "summary": bounded_summary(result, digest),
            }
        )
        action = (
            "preserved_inconsistent_conclusion"
            if prior_run_found and consistent is False
            else "new_conclusion"
        )

    pruned: list[dict] = []
    if len(records) > retention_limit:
        ordered = sorted(
            records,
            key=lambda record: (
                int(record.get("last_run_number", 0)),
                record.get("record_id", ""),
            ),
        )
        keep = ordered[-retention_limit:]
        pruned = ordered[: len(ordered) - retention_limit]
        records = keep
        payload["pruned_records"] = payload.get("pruned_records", []) + [
            {
                "record_id": item.get("record_id"),
                "conclusion_digest": item.get("conclusion_digest"),
                "first_run_number": item.get("first_run_number"),
                "last_run_number": item.get("last_run_number"),
                "note": "retention limit reached; identifiers retained in this manifest",
            }
            for item in pruned
        ]
        _atomic_json_write(directory / "pruned_records.json", payload["pruned_records"])

    payload.update(
        {
            "quarter": quarter,
            "retention_limit": retention_limit,
            "records": records,
            "distinct_conclusions": len(records),
        }
    )
    _atomic_json_write(path, payload)

    manifest = {"quarters": {}, "retention_limit": retention_limit}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    manifest["retention_limit"] = retention_limit
    manifest.setdefault("quarters", {})[quarter] = {
        "file": path.name,
        "distinct_conclusions": len(records),
        "record_ids": [record.get("record_id") for record in records],
    }
    manifest["bounded_retention"] = True
    _atomic_json_write(manifest_path, manifest)

    return {
        "enabled": True,
        "archive_file": str(path),
        "record_id": record_id,
        "prior_run_found": bool(prior_run_found),
        "conclusion_consistent_with_prior": consistent,
        "action": action,
        "distinct_conclusions_retained": len(records),
        "retention_limit": int(retention_limit),
        "pruned_records": len(pruned),
    }

