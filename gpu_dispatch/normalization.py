"""Input loading, duplicate merging, validation, slack and feasibility."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from . import BUSINESS_CODE_NO_FIT, BUSINESS_CODE_REQUEST
from .config import MODEL_CATALOG
from .errors import SchedulerInputError


def load_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_bundle(input_dir: Path | str) -> dict[str, Any]:
    directory = Path(input_dir)
    try:
        requests_raw = load_json(directory / "requests_raw.json")
        instances = load_json(directory / "instances.json")
        catalog = load_json(directory / "model_catalog.json")
    except FileNotFoundError as exc:
        raise SchedulerInputError(
            f"Missing generated input under {directory}; run `python3 run.py generate` first."
        ) from exc
    if not isinstance(requests_raw, list):
        raise SchedulerInputError("requests_raw.json must contain a JSON list")
    if not isinstance(instances, list):
        raise SchedulerInputError("instances.json must contain a JSON list")
    return normalize_bundle(requests_raw, instances, catalog)


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def merge_raw_requests(
    requests_raw: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge duplicate IDs and return merged records plus parse diagnostics."""
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    structural_diagnostics: list[dict[str, Any]] = []

    for raw_index, raw in enumerate(requests_raw):
        if not isinstance(raw, dict) or "request_id" not in raw:
            structural_diagnostics.append(
                {
                    "request_id": f"RAW-{raw_index:04d}",
                    "code": BUSINESS_CODE_REQUEST,
                    "reason": "missing_request_id_or_record_not_object",
                    "raw_index": raw_index,
                }
            )
            continue
        request_id = str(raw["request_id"])
        if request_id not in groups:
            groups[request_id] = {
                "request_id": request_id,
                "records": [],
                "source_rows": [],
            }
            order.append(request_id)
        groups[request_id]["records"].append(raw)
        groups[request_id]["source_rows"].append(raw_index)

    merged: list[dict[str, Any]] = []
    for request_id in order:
        group = groups[request_id]
        records = group["records"]
        try:
            arrival = min(int(record["arrival"]) for record in records)
            deadline = min(int(record["deadline"]) for record in records)
        except (KeyError, TypeError, ValueError):
            structural_diagnostics.append(
                {
                    "request_id": request_id,
                    "code": BUSINESS_CODE_REQUEST,
                    "reason": "arrival_or_deadline_not_integer",
                    "source_rows": group["source_rows"],
                }
            )
            continue
        first = records[0]
        merged.append(
            {
                "request_id": request_id,
                "model_type": first.get("model_type"),
                "arrival": arrival,
                "compute": first.get("compute"),
                "deadline": deadline,
                "preemptible": first.get("preemptible"),
                "duplicate_count": len(records),
                "source_rows": group["source_rows"],
            }
        )
    return merged, structural_diagnostics


def normalize_bundle(
    requests_raw: list[dict[str, Any]],
    instances_raw: list[dict[str, Any]],
    catalog: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    catalog = catalog or {key: dict(value) for key, value in MODEL_CATALOG.items()}
    instances = _normalize_instances(instances_raw)
    instance_ids = [instance["instance_id"] for instance in instances]

    merged, diagnostics = merge_raw_requests(requests_raw)
    valid_requests: list[dict[str, Any]] = []

    for record in merged:
        request_id = record["request_id"]
        model_type = record["model_type"]
        reasons: list[str] = []

        profile = catalog.get(str(model_type)) if model_type is not None else None
        if profile is None:
            reasons.append("UNKNOWN_MODEL_TYPE")

        compute = record["compute"]
        if not _is_positive_int(compute):
            reasons.append("COMPUTE_MUST_BE_POSITIVE_INTEGER")

        arrival = record["arrival"]
        deadline = record["deadline"]
        if not _is_nonnegative_int(arrival):
            reasons.append("ARRIVAL_MUST_BE_NON_NEGATIVE_INTEGER")
        if not _is_nonnegative_int(deadline):
            reasons.append("DEADLINE_MUST_BE_NON_NEGATIVE_INTEGER")
        elif _is_nonnegative_int(arrival) and deadline < arrival:
            reasons.append("DEADLINE_BEFORE_ARRIVAL")

        if reasons:
            diagnostics.append(
                {
                    "request_id": request_id,
                    "code": BUSINESS_CODE_REQUEST,
                    "reasons": reasons,
                    "raw_model_type": model_type,
                    "arrival": arrival,
                    "compute": compute,
                    "deadline": deadline,
                    "source_rows": record["source_rows"],
                }
            )
            continue

        assert profile is not None and _is_positive_int(compute)
        memory_coefficient = int(profile["memory_coefficient"])
        memory_required = memory_coefficient * compute
        slack = deadline - arrival - compute
        preemptible = record["preemptible"]
        if preemptible is None:
            preemptible = bool(profile.get("preemptible", True))
        else:
            preemptible = bool(preemptible)

        valid_requests.append(
            {
                "request_id": request_id,
                "model_type": str(model_type),
                "model_label": str(profile.get("label", str(model_type))),
                "model_version": str(profile["model_version"]),
                "memory_coefficient": memory_coefficient,
                "arrival": int(arrival),
                "compute": int(compute),
                "deadline": int(deadline),
                "slack": int(slack),
                "memory_required": int(memory_required),
                "preemptible": bool(preemptible),
                "duplicate_count": int(record["duplicate_count"]),
                "source_rows": record["source_rows"],
            }
        )

    # The explicit Python key implements the required stable tie rules and is
    # the NumPy integer vector below backs all slack accounting.
    valid_requests.sort(
        key=lambda request: (
            int(request["slack"]),
            int(request["deadline"]),
            request["request_id"],
        )
    )
    for order, request in enumerate(valid_requests, start=1):
        request["slack_order"] = order

    arrival_array = np.asarray([request["arrival"] for request in valid_requests], dtype=np.int64)
    deadline_array = np.asarray([request["deadline"] for request in valid_requests], dtype=np.int64)
    compute_array = np.asarray([request["compute"] for request in valid_requests], dtype=np.int64)
    slack_vector = deadline_array - arrival_array - compute_array

    feasibility, no_fit = build_feasibility(valid_requests, instances)

    return {
        "catalog": catalog,
        "instances": instances,
        "instance_ids": instance_ids,
        "requests": valid_requests,
        "diagnostics": diagnostics,
        "feasibility": feasibility,
        "no_fit": no_fit,
        "raw_count": len(requests_raw),
        "merged_count": len(merged),
        "valid_count": len(valid_requests),
        "slack_vector": [int(value) for value in slack_vector],
    }


def _normalize_instances(instances_raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
    instances: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in instances_raw:
        if not isinstance(raw, dict):
            raise SchedulerInputError("Each instance must be an object")
        instance_id = str(raw["instance_id"])
        if instance_id in seen:
            raise SchedulerInputError(f"Duplicate instance_id: {instance_id}")
        seen.add(instance_id)
        memory_capacity = raw["memory_capacity"]
        compute_capacity = raw["compute_capacity"]
        if not _is_positive_int(memory_capacity) or not _is_positive_int(compute_capacity):
            raise SchedulerInputError(f"Instance {instance_id} capacities must be positive integers")
        versions = raw.get("resident_versions", [])
        if not isinstance(versions, list) or not all(isinstance(version, str) for version in versions):
            raise SchedulerInputError(f"Instance {instance_id} resident_versions must be a string list")
        instances.append(
            {
                "instance_id": instance_id,
                "memory_capacity": int(memory_capacity),
                "compute_capacity": int(compute_capacity),
                "resident_versions": list(versions),
                "role": str(raw.get("role", "")),
            }
        )
    instances.sort(key=lambda instance: instance["instance_id"])
    return instances


def build_feasibility(
    requests: list[dict[str, Any]],
    instances: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    matches: list[dict[str, Any]] = []
    no_fit: list[dict[str, Any]] = []

    for request in requests:
        compatible_version_instances: list[dict[str, Any]] = []
        feasible_instances: list[str] = []

        for instance in instances:
            version_ok = request["model_version"] in instance["resident_versions"]
            memory_ok = request["memory_required"] <= instance["memory_capacity"]
            if version_ok:
                compatible_version_instances.append(instance)
            if version_ok and memory_ok:
                feasible_instances.append(instance["instance_id"])

            if version_ok and memory_ok:
                reason = "OK"
            elif not version_ok:
                reason = "MODEL_VERSION_NOT_RESIDENT"
            else:
                reason = "MEMORY_CAPACITY_EXCEEDED"

            matches.append(
                {
                    "request_id": request["request_id"],
                    "instance_id": instance["instance_id"],
                    "feasible": bool(version_ok and memory_ok),
                    "reason": reason,
                    "model_version": request["model_version"],
                    "memory_required": request["memory_required"],
                    "memory_capacity": instance["memory_capacity"],
                    "compute_capacity": instance["compute_capacity"],
                    "version_resident": bool(version_ok),
                    "memory_fits_static_capacity": bool(memory_ok),
                }
            )

        if not feasible_instances:
            if not compatible_version_instances:
                no_fit.append(
                    {
                        "request_id": request["request_id"],
                        "code": BUSINESS_CODE_NO_FIT,
                        "category": "INSTANCE_SHORTAGE",
                        "evidence_code": "NO_RESIDENT_INSTANCE",
                        "evidence": (
                            f"No instance declares model version {request['model_version']} "
                            f"for model_type {request['model_type']}"
                        ),
                        "model_version": request["model_version"],
                        "memory_required": request["memory_required"],
                        "candidate_instance_ids": [],
                    }
                )
            else:
                largest_memory = max(instance["memory_capacity"] for instance in compatible_version_instances)
                no_fit.append(
                    {
                        "request_id": request["request_id"],
                        "code": BUSINESS_CODE_NO_FIT,
                        "category": "MEMORY_SHORTAGE",
                        "evidence_code": "ALL_VERSION_COMPATIBLE_INSTANCES_MEMORY_INSUFFICIENT",
                        "evidence": (
                            f"Required memory {request['memory_required']} GB exceeds every "
                            f"version-compatible instance; largest capacity is {largest_memory} GB"
                        ),
                        "model_version": request["model_version"],
                        "memory_required": request["memory_required"],
                        "largest_compatible_memory": int(largest_memory),
                        "candidate_instance_ids": [
                            instance["instance_id"] for instance in compatible_version_instances
                        ],
                    }
                )
        else:
            request["feasible_instance_ids"] = feasible_instances

    return matches, no_fit
