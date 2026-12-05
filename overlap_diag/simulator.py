from __future__ import annotations

from typing import Any

from .errors import BusinessError
from .util import as_float, as_int, rounded
from .validation import PreparedInputs, NormalizedStep


STARTUP_OVERHEAD = "startup_overhead"
BANDWIDTH_INSUFFICIENT = "bandwidth_insufficient"
BUCKET_NOT_READY = "bucket_not_ready"
WAIT_CLASSES = (BUCKET_NOT_READY, STARTUP_OVERHEAD, BANDWIDTH_INSUFFICIENT)

WAIT_LABELS = {
    BUCKET_NOT_READY: "bucket_not_ready",
    STARTUP_OVERHEAD: "startup_overhead",
    BANDWIDTH_INSUFFICIENT: "bandwidth_insufficient",
}


def _intersection_length(
    start_a: float,
    end_a: float,
    start_b: float,
    end_b: float,
) -> float:
    return max(0.0, min(end_a, end_b) - max(start_a, start_b))


def _merge_intervals(
    intervals: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item["start_us"], item["end_us"]))
    merged = [dict(ordered[0])]
    for interval in ordered[1:]:
        if interval["start_us"] <= merged[-1]["end_us"] + 1e-9:
            merged[-1]["end_us"] = max(merged[-1]["end_us"], interval["end_us"])
        else:
            merged.append(dict(interval))
    return [
        {
            **item,
            "duration_us": rounded(float(item["end_us"]) - float(item["start_us"])),
            "start_us": rounded(item["start_us"]),
            "end_us": rounded(item["end_us"]),
        }
        for item in merged
    ]


def _parse_incidents(
    incidents: Any,
    *,
    scenario: str,
    steps: set[int],
) -> list[dict[str, Any]]:
    if incidents is None:
        return []
    if not isinstance(incidents, list):
        raise BusinessError("E_INVALID_NUMBER", "incidents must be a list")
    parsed: list[dict[str, Any]] = []
    for index, incident in enumerate(incidents):
        if not isinstance(incident, dict):
            raise BusinessError(
                "E_INVALID_NUMBER",
                f"incident {index} must be an object",
                details={"scenario": scenario},
            )
        step_number = incident.get("step")
        if step_number is not None:
            step_number = as_int(step_number, f"incidents[{index}].step")
            if step_number not in steps:
                continue
        kind = incident.get("kind")
        if kind not in {"bandwidth_drop", "startup_spike", "bandwidth_set", "startup_set"}:
            raise BusinessError(
                "E_INVALID_NUMBER",
                f"incident {index} has unsupported kind: {kind}",
                details={"scenario": scenario, "kind": kind},
            )
        factor = incident.get("factor", 1.0)
        value_us = incident.get("value_us")
        if kind in {"bandwidth_drop", "startup_spike"}:
            factor = as_float(factor, f"incidents[{index}].factor")
            if factor <= 0:
                raise BusinessError(
                    "E_INVALID_NUMBER",
                    f"incident {index} factor must be positive",
                    details={"scenario": scenario, "factor": factor},
                )
        if kind in {"bandwidth_set", "startup_set"}:
            if value_us is None:
                raise BusinessError(
                    "E_INVALID_NUMBER",
                    f"incident {index} requires value_us",
                    details={"scenario": scenario},
                )
            value_us = as_float(value_us, f"incidents[{index}].value_us")
            if value_us < 0:
                raise BusinessError(
                    "E_INVALID_NUMBER",
                    f"incident {index} value_us must be non-negative",
                    details={"scenario": scenario},
                )
        parsed.append(
            {
                "step": step_number,
                "kind": kind,
                "factor": factor,
                "value_us": value_us,
                "note": incident.get("note"),
            }
        )
    return parsed


def resolve_hardware(
    events: dict[str, Any],
    *,
    scenario: str,
    extra_incidents: list[dict[str, Any]] | None = None,
) -> dict[int, dict[str, float]]:
    raw_hardware = events.get("hardware")
    if not isinstance(raw_hardware, dict):
        raise BusinessError("E_EVENT_SCHEMA", "events.hardware must be an object")
    bandwidth_gbps = as_float(
        raw_hardware.get("bandwidth_gbps"), "hardware.bandwidth_gbps"
    )
    startup_us = as_float(
        raw_hardware.get("allreduce_startup_us"),
        "hardware.allreduce_startup_us",
    )
    bytes_per_element = as_int(
        raw_hardware.get("bytes_per_element"), "hardware.bytes_per_element"
    )
    if bandwidth_gbps <= 0 or startup_us < 0 or bytes_per_element <= 0:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "hardware bandwidth/bytes must be positive and startup must be non-negative",
        )

    step_numbers = {
        as_int(step.get("step"), "steps.step")
        for step in events.get("steps", [])
        if isinstance(step, dict)
    }
    scenarios = {
        "baseline",
        "incidents",
        "injected",
    }
    if scenario not in scenarios:
        raise BusinessError(
            "E_INVALID_NUMBER",
            f"unsupported scenario: {scenario}",
            details={"supported": sorted(scenarios)},
        )

    incident_list: list[dict[str, Any]] = []
    if scenario == "incidents":
        incident_list.extend(
            _parse_incidents(
                events.get("incidents", []), scenario=scenario, steps=step_numbers
            )
        )
    if scenario == "injected":
        incident_list.extend(
            _parse_incidents(extra_incidents or [], scenario=scenario, steps=step_numbers)
        )

    result = {}
    for step_number in sorted(step_numbers):
        cfg = {
            "bandwidth_gbps": bandwidth_gbps,
            "allreduce_startup_us": startup_us,
            "bytes_per_element": float(bytes_per_element),
            "source": scenario,
        }
        applied = []
        for incident in incident_list:
            if incident["step"] is not None and incident["step"] != step_number:
                continue
            kind = incident["kind"]
            if kind == "bandwidth_drop":
                cfg["bandwidth_gbps"] *= incident["factor"]
            elif kind == "bandwidth_set":
                cfg["bandwidth_gbps"] = incident["value_us"]
            elif kind == "startup_spike":
                cfg["allreduce_startup_us"] *= incident["factor"]
            elif kind == "startup_set":
                cfg["allreduce_startup_us"] = incident["value_us"]
            applied.append(
                {
                    "kind": kind,
                    "factor": incident["factor"],
                    "value_us": incident["value_us"],
                    "note": incident["note"],
                }
            )
        if cfg["bandwidth_gbps"] <= 0 or cfg["allreduce_startup_us"] < 0:
            raise BusinessError(
                "E_INVALID_NUMBER",
                f"incidents made step {step_number} hardware invalid",
                affected_steps=[step_number],
            )
        cfg["bandwidth_bytes_per_us"] = cfg["bandwidth_gbps"] * 125.0
        cfg["applied_incidents"] = applied
        result[step_number] = cfg
    return result


def _wait_record(
    step_number: int,
    bucket_id: int,
    phase: str,
    start_us: float,
    end_us: float,
    wait_class: str,
    reason: str,
    **extra: Any,
) -> dict[str, Any]:
    record = {
        "step": step_number,
        "bucket_id": bucket_id,
        "phase": phase,
        "start_us": rounded(start_us),
        "end_us": rounded(end_us),
        "duration_us": rounded(end_us - start_us),
        "class": wait_class,
        "reason": reason,
    }
    record.update({key: rounded(value) for key, value in extra.items() if isinstance(value, float)})
    record.update({key: value for key, value in extra.items() if not isinstance(value, float)})
    return record


def _simulate_step(
    prepared: PreparedInputs,
    step: NormalizedStep,
    hardware: dict[str, float],
    *,
    startup_share_threshold: float,
) -> dict[str, Any]:
    layer_by_id = {layer.layer_id: layer for layer in step.layers}
    ready_by_bucket: dict[int, float] = {}
    elements_by_bucket: dict[int, int] = {}
    for bucket in prepared.buckets:
        ready_by_bucket[bucket.bucket_id] = max(
            layer_by_id[layer_id].end_us for layer_id in bucket.layers
        )
        elements_by_bucket[bucket.bucket_id] = sum(
            layer_by_id[layer_id].grad_elements for layer_id in bucket.layers
        )

    startup_us = float(hardware["allreduce_startup_us"])
    bytes_per_element = float(hardware["bytes_per_element"])
    bandwidth_bytes_per_us = float(hardware["bandwidth_bytes_per_us"])

    ordered_buckets = sorted(
        prepared.buckets, key=lambda bucket: (ready_by_bucket[bucket.bucket_id], bucket.bucket_id)
    )
    jobs: list[dict[str, Any]] = []
    wait_records: list[dict[str, Any]] = []
    comm_free = 0.0
    previous_bucket_id: int | None = None
    for bucket in ordered_buckets:
        bucket_id = bucket.bucket_id
        ready_us = ready_by_bucket[bucket_id]
        start_us = max(comm_free, ready_us)
        if previous_bucket_id is not None and start_us > comm_free + 1e-9:
            wait_records.append(
                _wait_record(
                    step.number,
                    bucket_id,
                    "comm_stream_idle",
                    comm_free,
                    start_us,
                    BUCKET_NOT_READY,
                    (
                        f"bucket {bucket_id} was not ready; prior communication "
                        f"finished at {rounded(comm_free)}, bucket ready at {rounded(ready_us)}"
                    ),
                    ready_at_us=ready_us,
                )
            )

        elements = elements_by_bucket[bucket_id]
        transfer_us = elements * bytes_per_element / bandwidth_bytes_per_us
        duration_us = startup_us + transfer_us
        end_us = start_us + duration_us
        overlap_intervals = []
        for layer in step.layers:
            overlap_start = max(start_us, layer.start_us)
            overlap_end = min(end_us, layer.end_us)
            if overlap_end > overlap_start + 1e-9:
                overlap_intervals.append(
                    {
                        "start_us": overlap_start,
                        "end_us": overlap_end,
                        "layer_id": layer.layer_id,
                    }
                )
        overlap_us = sum(
            _intersection_length(
                start_us, end_us, layer.start_us, layer.end_us
            )
            for layer in step.layers
        )
        startup_share = startup_us / duration_us if duration_us > 0 else 0.0
        jobs.append(
            {
                "bucket_id": bucket_id,
                "layers": list(bucket.layers),
                "grad_elements": elements,
                "ready_at_us": rounded(ready_us),
                "start_us": rounded(start_us),
                "end_us": rounded(end_us),
                "duration_us": rounded(duration_us),
                "startup_us": rounded(startup_us),
                "transfer_us": rounded(transfer_us),
                "startup_share": round(startup_share, 6),
                "overlap_us": rounded(overlap_us),
                "overlap_intervals": _merge_intervals(overlap_intervals),
                "premature_start": start_us + 1e-9 < ready_us,
                "_start": start_us,
                "_end": end_us,
                "_overlap": overlap_us,
            }
        )
        previous_bucket_id = bucket_id
        comm_free = end_us

    compute_end_us = step.compute_end_us
    comm_start_us = jobs[0]["_start"] if jobs else compute_end_us
    comm_end_us = jobs[-1]["_end"] if jobs else compute_end_us
    tail_start_us = min(max(compute_end_us, comm_start_us), comm_end_us)
    covered_tail = 0.0
    for job in jobs:
        wait_start = max(job["_start"], compute_end_us)
        wait_end = job["_end"]
        if wait_end <= wait_start:
            continue
        covered_tail += wait_end - wait_start
        wait_class = (
            STARTUP_OVERHEAD
            if job["startup_share"] >= startup_share_threshold
            else BANDWIDTH_INSUFFICIENT
        )
        wait_records.append(
            _wait_record(
                step.number,
                job["bucket_id"],
                "gpu_tail_wait",
                wait_start,
                wait_end,
                wait_class,
                (
                    f"backward compute ended at {rounded(compute_end_us)} while "
                    f"bucket {job['bucket_id']} all-reduce continued; "
                    f"startup share {job['startup_share']:.3f}"
                ),
                startup_share=job["startup_share"],
            )
        )

    # In the FIFO/readiness-gated model there should be no uncovered tail. Keep
    # an explicit guard so a malformed schedule can never disappear silently.
    gpu_tail_wait_us = max(0.0, comm_end_us - compute_end_us)
    if gpu_tail_wait_us > covered_tail + 1e-6:
        wait_records.append(
            _wait_record(
                step.number,
                jobs[-1]["bucket_id"] if jobs else 0,
                "uncovered_tail_wait",
                compute_end_us + covered_tail,
                comm_end_us,
                BUCKET_NOT_READY,
                "communication tail was not covered by a scheduled bucket",
            )
        )

    batches: list[dict[str, Any]] = []
    for job in jobs:
        if not batches or job["_start"] > batches[-1]["_end"] + 1e-9:
            batches.append(
                {
                    "batch_id": len(batches) + 1,
                    "buckets": [job["bucket_id"]],
                    "start_us": rounded(job["_start"]),
                    "end_us": rounded(job["_end"]),
                    "_start": job["_start"],
                    "_end": job["_end"],
                }
            )
        else:
            batches[-1]["buckets"].append(job["bucket_id"])
            batches[-1]["_end"] = job["_end"]
            batches[-1]["end_us"] = rounded(job["_end"])

    comm_busy_us = sum(job["_end"] - job["_start"] for job in jobs)
    overlap_us = sum(job["_overlap"] for job in jobs)
    comm_idle_wait_us = sum(
        record["duration_us"]
        for record in wait_records
        if record["phase"] == "comm_stream_idle"
    )
    wait_by_class = {name: 0.0 for name in WAIT_CLASSES}
    for record in wait_records:
        wait_by_class[record["class"]] += float(record["duration_us"])

    wait_by_bucket: dict[int, dict[str, float]] = {}
    for record in wait_records:
        bucket_wait = wait_by_bucket.setdefault(
            int(record["bucket_id"]), {name: 0.0 for name in WAIT_CLASSES}
        )
        bucket_wait[record["class"]] += float(record["duration_us"])

    bucket_rows = []
    for job in jobs:
        bucket_wait = wait_by_bucket.get(
            job["bucket_id"], {name: 0.0 for name in WAIT_CLASSES}
        )
        dominant_wait_class = "none"
        dominant_wait_us = 0.0
        for wait_class in WAIT_CLASSES:
            if bucket_wait[wait_class] > dominant_wait_us:
                dominant_wait_us = bucket_wait[wait_class]
                dominant_wait_class = wait_class
        bucket_rows.append(
            {
                "bucket_id": job["bucket_id"],
                "layers": job["layers"],
                "grad_elements": job["grad_elements"],
                "ready_at_us": job["ready_at_us"],
                "comm_start_us": job["start_us"],
                "comm_end_us": job["end_us"],
                "duration_us": job["duration_us"],
                "startup_us": job["startup_us"],
                "transfer_us": job["transfer_us"],
                "startup_share": job["startup_share"],
                "overlap_us": job["overlap_us"],
                "overlap_intervals": job["overlap_intervals"],
                "premature_start": job["premature_start"],
                "wait_by_class_us": {
                    name: rounded(value) for name, value in bucket_wait.items()
                },
                "dominant_wait_class": dominant_wait_class,
            }
        )

    for job in jobs:
        job.pop("_start", None)
        job.pop("_end", None)
        job.pop("_overlap", None)
    for batch in batches:
        batch.pop("_start", None)
        batch.pop("_end", None)

    step_us = max(compute_end_us, comm_end_us)
    overlap_ratio = overlap_us / comm_busy_us if comm_busy_us > 0 else 0.0
    covered_ratio = overlap_us / step.compute_end_us if step.compute_end_us > 0 else 0.0
    return {
        "step": step.number,
        "compute_start_us": 0.0,
        "compute_end_us": rounded(step.compute_end_us),
        "comm_start_us": rounded(comm_start_us),
        "comm_end_us": rounded(comm_end_us),
        "step_us": rounded(step_us),
        "compute_us": rounded(step.compute_end_us),
        "communication_busy_us": rounded(comm_busy_us),
        "communication_span_us": rounded(comm_end_us - comm_start_us),
        "overlap_us": rounded(overlap_us),
        "overlap_intervals": _merge_intervals(
            [
                interval
                for job in jobs
                for interval in job.get("overlap_intervals", [])
            ]
        ),
        "overlap_ratio": round(overlap_ratio, 6),
        "compute_covered_ratio": round(covered_ratio, 6),
        "gpu_tail_wait_us": rounded(gpu_tail_wait_us),
        "comm_idle_wait_us": rounded(comm_idle_wait_us),
        "communication_wait_us": rounded(gpu_tail_wait_us + comm_idle_wait_us),
        "wait_by_class_us": {
            name: rounded(value) for name, value in wait_by_class.items()
        },
        "hardware": {
            key: value
            for key, value in hardware.items()
            if key not in {"bytes_per_element", "bandwidth_bytes_per_us"}
        },
        "compute_intervals": [
            {
                "layer_id": layer.layer_id,
                "start_us": rounded(layer.start_us),
                "end_us": rounded(layer.end_us),
                "backward_us": rounded(layer.backward_us),
            }
            for layer in step.layers
        ],
        "bucket_ready_at_us": {
            str(bucket_id): rounded(ready_by_bucket[bucket_id])
            for bucket_id in sorted(ready_by_bucket)
        },
        "jobs": bucket_rows,
        "communication_intervals": [
            {
                "bucket_id": job["bucket_id"],
                "start_us": job["comm_start_us"],
                "end_us": job["comm_end_us"],
            }
            for job in bucket_rows
        ],
        "communication_batches": batches,
        "wait_records": wait_records,
    }


def simulate(
    prepared: PreparedInputs,
    *,
    scenario: str = "baseline",
    extra_incidents: list[dict[str, Any]] | None = None,
    startup_share_threshold: float = 0.35,
    validated_input: bool = True,
) -> dict[str, Any]:
    if not validated_input:
        # Callers normally pass a PreparedInputs from validate_inputs. This
        # parameter exists to make that contract explicit at integration sites.
        raise ValueError("simulate requires validated PreparedInputs")
    if not 0 <= startup_share_threshold <= 1:
        raise BusinessError(
            "E_INVALID_NUMBER",
            "startup_share_threshold must be between 0 and 1",
        )
    hardware_by_step = resolve_hardware(
        prepared.events,
        scenario=scenario,
        extra_incidents=extra_incidents,
    )
    steps = [
        _simulate_step(
            prepared,
            step,
            hardware_by_step[step.number],
            startup_share_threshold=startup_share_threshold,
        )
        for step in prepared.steps
    ]
    compute_total = sum(step["compute_us"] for step in steps)
    communication_busy = sum(step["communication_busy_us"] for step in steps)
    overlap_total = sum(step["overlap_us"] for step in steps)
    gpu_wait_total = sum(step["gpu_tail_wait_us"] for step in steps)
    comm_idle_total = sum(step["comm_idle_wait_us"] for step in steps)
    wait_by_class = {name: 0.0 for name in WAIT_CLASSES}
    for step in steps:
        for name, value in step["wait_by_class_us"].items():
            wait_by_class[name] += value
    total_step_us = sum(step["step_us"] for step in steps)
    overlap_ratio = overlap_total / communication_busy if communication_busy > 0 else 0.0
    dominant_wait_class = max(
        WAIT_CLASSES, key=lambda name: wait_by_class[name], default="none"
    )
    if wait_by_class.get(dominant_wait_class, 0.0) == 0:
        dominant_wait_class = "none"

    return {
        "ok": True,
        "scheme_id": prepared.scheme_id,
        "scenario": scenario,
        "startup_share_threshold": startup_share_threshold,
        "events_digest": prepared.events_digest,
        "scheme_digest": prepared.scheme_digest,
        "model_layers": len(prepared.model_layers),
        "total_parameters": prepared.total_parameters,
        "bucket_count": len(prepared.buckets),
        "steps": steps,
        "summary": {
            "step_count": len(steps),
            "compute_total_us": rounded(compute_total),
            "communication_busy_us": rounded(communication_busy),
            "overlap_us": rounded(overlap_total),
            "gpu_tail_wait_us": rounded(gpu_wait_total),
            "comm_idle_wait_us": rounded(comm_idle_total),
            "communication_wait_us": rounded(gpu_wait_total + comm_idle_total),
            "step_total_us": rounded(total_step_us),
            "avg_step_us": rounded(total_step_us / len(steps) if steps else 0.0),
            "overlap_ratio": round(overlap_ratio, 6),
            "time_weighted_overlap_ratio": round(
                overlap_total / total_step_us if total_step_us > 0 else 0.0,
                6,
            ),
            "communication_batches": sum(
                len(step["communication_batches"]) for step in steps
            ),
            "communication_launches": sum(len(step["jobs"]) for step in steps),
            "wait_by_class_us": {
                name: rounded(value) for name, value in wait_by_class.items()
            },
            "dominant_wait_class": dominant_wait_class,
        },
        "hardware_by_step": {
            str(step_number): {
                key: (
                    round(value, 6) if isinstance(value, float) else value
                )
                for key, value in cfg.items()
            }
            for step_number, cfg in hardware_by_step.items()
        },
    }

