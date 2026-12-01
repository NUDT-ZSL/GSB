"""Run report persistence, history snapshots and failure diagnosis."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def write_json(path: str | Path, payload: Any) -> None:
    destination = Path(path)
    _atomic_write_text(
        destination,
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_history(output_dir: str | Path) -> list[dict[str, Any]]:
    path = Path(output_dir) / "history.jsonl"
    if not path.exists():
        return []
    snapshots: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            snapshots.append(json.loads(line))
    return snapshots


def _history_snapshot(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": report["run_id"],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "run_kind": report.get("run_kind", "full"),
        "seed": report.get("seed"),
        "scenario": report.get("scenario"),
        "config": report["config"],
        "passed": report["passed"],
        "throughput": report["throughput"],
        "budget": report["budget"],
        "partitions": [
            {
                "partition_id": item["partition_id"],
                "data_signature": item["stats"]["data_signature"],
                "record_count": item["record_count"],
                "decision": {
                    "algorithm": item["decision"]["algorithm"],
                    "block_size": item["decision"]["block_size"],
                    "budget_plan_status": item["decision"][
                        "budget_plan_status"
                    ],
                },
                "execution": {
                    "compression_ratio": item["execution"][
                        "compression_ratio"
                    ],
                    "codec_cpu_ms": item["execution"]["codec_cpu_ms"],
                    "raw_bytes": item["execution"]["raw_bytes"],
                    "compressed_bytes": item["execution"][
                        "compressed_bytes"
                    ],
                },
                "features": {
                    "duplicate_key_ratio": item["stats"][
                        "duplicate_key_ratio"
                    ],
                    "repeated_payload_ratio": item["stats"][
                        "repeated_payload_ratio"
                    ],
                    "resend_count": item["stats"]["resend_count"],
                    "missing_counts": item["stats"]["missing_counts"],
                    "metrics": item["stats"]["metrics"],
                },
                "status": item["status"],
                "reasons": item["reasons"],
            }
            for item in report["partitions"]
        ],
    }


def diagnose_report(
    report: dict[str, Any], history: list[dict[str, Any]]
) -> dict[str, Any]:
    previous_by_partition: dict[str, dict[str, Any]] = {}
    for snapshot in history:
        for partition in snapshot.get("partitions", []):
            previous_by_partition[partition["partition_id"]] = {
                **partition,
                "run_id": snapshot.get("run_id"),
                "config": snapshot.get("config", {}),
            }

    diagnoses: list[dict[str, Any]] = []
    for item in report["partitions"]:
        partition_id = item["partition_id"]
        previous = previous_by_partition.get(partition_id)
        current_signature = item["stats"]["data_signature"]
        current_decision = item["decision"]
        diagnosis: dict[str, Any] = {
            "partition_id": partition_id,
            "status": item["status"],
            "current_data_signature": current_signature,
            "current_algorithm": current_decision["algorithm"],
            "current_compression_ratio": item["execution"]["compression_ratio"],
        }
        if previous is None:
            diagnosis["cause"] = "insufficient_history"
            diagnosis["action"] = (
                "run the same input again or inspect the persisted decision basis"
            )
        else:
            diagnosis["previous_run_id"] = previous.get("run_id")
            diagnosis["previous_data_signature"] = previous.get(
                "data_signature"
            )
            diagnosis["previous_algorithm"] = previous.get("decision", {}).get(
                "algorithm"
            )
            diagnosis["previous_compression_ratio"] = previous.get(
                "execution", {}
            ).get("compression_ratio")
            previous_features = previous.get("features", {})
            current_features = item["stats"]
            diagnosis["feature_deltas"] = {
                "duplicate_key_ratio": (
                    current_features["duplicate_key_ratio"]
                    - previous_features.get("duplicate_key_ratio", 0.0)
                ),
                "repeated_payload_ratio": (
                    current_features["repeated_payload_ratio"]
                    - previous_features.get("repeated_payload_ratio", 0.0)
                ),
                "resend_count": (
                    current_features["resend_count"]
                    - previous_features.get("resend_count", 0)
                ),
            }
            if item["status"] == "ok":
                diagnosis["cause"] = "healthy"
                diagnosis["action"] = "no action required"
            elif current_signature != previous.get("data_signature"):
                diagnosis["cause"] = "data_characteristics_changed"
                diagnosis["action"] = (
                    "review the changed numeric distribution, duplication and "
                    "missing-value feature deltas before blaming the algorithm"
                )
            elif (
                current_decision["algorithm"]
                != previous.get("decision", {}).get("algorithm")
                or current_decision["block_size"]
                != previous.get("decision", {}).get("block_size")
                or report["config"]
                != previous.get("config", {})
            ):
                diagnosis["cause"] = "algorithm_selection_or_budget_changed"
                diagnosis["action"] = (
                    "compare candidate estimates and CPU budget margins in "
                    "decisions.csv/run_report.json"
                )
            else:
                previous_status = previous.get("status")
                if previous_status == "ok":
                    diagnosis["cause"] = "runtime_or_budget_pressure"
                else:
                    diagnosis["cause"] = "algorithm_selection_under_budget"
                diagnosis["action"] = (
                    "inspect candidate estimates, actual codec CPU and bandwidth; "
                    "consider a different candidate set or CPU allocation"
                )
        diagnoses.append(diagnosis)

    changed = [
        item
        for item in diagnoses
        if item["cause"] == "data_characteristics_changed"
    ]
    return {
        "available_history_runs": len(history),
        "partitions": diagnoses,
        "data_feature_changes": changed,
        "interpretation": (
            "A failing partition with a changed data_signature indicates data "
            "feature drift; an unchanged signature with changed decision/config "
            "points to algorithm or budget selection."
        ),
    }


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fields})
    os.replace(temporary, path)


def persist_run(
    report: dict[str, Any],
    output_dir: str | Path,
    *,
    diagnose: bool = True,
) -> dict[str, Any]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    history = read_history(destination) if diagnose else []
    if diagnose:
        report["diagnosis"] = diagnose_report(report, history)
    write_json(destination / "run_report.json", report)
    write_json(destination / "runs" / f"{report['run_id']}.json", report)

    partition_rows = []
    decision_rows = []
    aggregate_rows = []
    for item in report["partitions"]:
        stats = item["stats"]
        execution = item["execution"]
        decision = item["decision"]
        partition_rows.append(
            {
                "partition_id": item["partition_id"],
                "pool_id": item["pool_id"],
                "window_start": item["window_start"],
                "record_count": item["record_count"],
                "resend_count": stats["resend_count"],
                "duplicate_key_ratio": stats["duplicate_key_ratio"],
                "repeated_payload_ratio": stats["repeated_payload_ratio"],
                "raw_bytes": execution["raw_bytes"],
                "compressed_bytes": execution["compressed_bytes"],
                "compression_ratio": execution["compression_ratio"],
                "codec_cpu_ms": execution["codec_cpu_ms"],
                "throughput_records_per_second": execution[
                    "throughput_records_per_second"
                ],
                "effective_throughput_records_per_second": execution[
                    "effective_throughput_records_per_second"
                ],
                "transfer_ms_estimated": execution["transfer_ms_estimated"],
                "payload_verified": execution["payload_verified"],
                "algorithm": decision["algorithm"],
                "block_size": decision["block_size"],
                "budget_plan_status": decision["budget_plan_status"],
                "data_signature": stats["data_signature"],
                "status": item["status"],
                "reasons": ";".join(item["reasons"]),
            }
        )
        decision_rows.append(
            {
                "partition_id": item["partition_id"],
                "algorithm": decision["algorithm"],
                "block_size": decision["block_size"],
                "sample_rows": decision["selected_estimate"]["sample_rows"],
                "sample_raw_bytes": decision["selected_estimate"][
                    "sample_raw_bytes"
                ],
                "estimated_compression_ratio": decision["selected_estimate"][
                    "compression_ratio"
                ],
                "estimated_cpu_ms": decision["selected_estimate"][
                    "estimated_cpu_ms"
                ],
                "estimated_transfer_ms": decision["selected_estimate"][
                    "transfer_ms"
                ],
                "cpu_budget_share_ms": decision["cpu_budget_share_ms"],
                "global_budget_before_ms": decision["global_budget_before_ms"],
                "global_budget_after_ms": decision["global_budget_after_ms"],
                "budget_mode": decision["budget_mode"],
                "budget_plan_status": decision["budget_plan_status"],
                "ratio_target_met": decision["ratio_target_met"],
                "selection_reason": decision["selection_reason"],
                "data_signature": stats["data_signature"],
            }
        )
    for row in report["aggregates"]:
        aggregate_rows.append(
            {
                "query_id": row["query_id"],
                "pool_id": row["pool_id"],
                "window_start": row["window_start"],
                "window_end": row["window_end"],
                "record_count": row["record_count"],
                "raw_record_count": row["raw_record_count"],
                "resend_selected_count": row["resend_selected_count"],
                "dissolved_oxygen_mean": row["metrics"]["dissolved_oxygen"][
                    "mean"
                ],
                "dissolved_oxygen_min": row["metrics"]["dissolved_oxygen"][
                    "min"
                ],
                "dissolved_oxygen_max": row["metrics"]["dissolved_oxygen"][
                    "max"
                ],
                "temperature_mean": row["metrics"]["temperature"]["mean"],
                "temperature_min": row["metrics"]["temperature"]["min"],
                "temperature_max": row["metrics"]["temperature"]["max"],
                "ph_mean": row["metrics"]["ph"]["mean"],
                "ph_min": row["metrics"]["ph"]["min"],
                "ph_max": row["metrics"]["ph"]["max"],
            }
        )
    _write_csv(
        destination / "partition_metrics.csv",
        partition_rows,
        list(partition_rows[0]) if partition_rows else ["partition_id"],
    )
    _write_csv(
        destination / "decisions.csv",
        decision_rows,
        list(decision_rows[0]) if decision_rows else ["partition_id"],
    )
    _write_csv(
        destination / "aggregates.csv",
        aggregate_rows,
        list(aggregate_rows[0]) if aggregate_rows else ["query_id"],
    )
    write_json(destination / "consistency.json", report["consistency"])

    snapshot = _history_snapshot(report)
    with (destination / "history.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(snapshot, ensure_ascii=False, allow_nan=False) + "\n"
        )
    write_json(
        destination / "latest_summary.json",
        {
            "run_id": report["run_id"],
            "passed": report["passed"],
            "throughput": report["throughput"],
            "budget": report["budget"],
            "consistency": {
                "passed": report["consistency"]["passed"],
                "mismatch_count": report["consistency"]["mismatch_count"],
            },
            "diagnosis": report.get("diagnosis"),
        },
    )
    return report
