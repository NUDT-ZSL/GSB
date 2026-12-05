from __future__ import annotations

from typing import Any

from .generator import REPLAY_SCHEMA
from .util import digest, rounded
from .validation import validate_inputs


def _independent_compute_intervals(
    step: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, float], float]:
    cursor = 0.0
    intervals = []
    for layer in step["layers"]:
        duration = float(layer["backward_us"])
        start = cursor
        end = cursor + duration
        intervals.append(
            {
                "layer_id": layer["layer_id"],
                "start_us": rounded(start),
                "end_us": rounded(end),
                "backward_us": rounded(duration),
            }
        )
        cursor = end
    return intervals, {item["layer_id"]: item["end_us"] for item in intervals}, cursor


def verify_replay(
    events: dict[str, Any],
    replay: dict[str, Any],
    schemes: list[dict[str, Any]],
) -> dict[str, Any]:
    mismatches = []
    checks = 0
    if replay.get("schema") != REPLAY_SCHEMA:
        mismatches.append(
            {
                "kind": "schema",
                "expected": REPLAY_SCHEMA,
                "actual": replay.get("schema"),
            }
        )
    if digest(events) != replay.get("events_digest"):
        mismatches.append(
            {
                "kind": "events_digest",
                "expected": digest(events),
                "actual": replay.get("events_digest"),
            }
        )

    for scheme in schemes:
        validation = validate_inputs(events, scheme)
        if not validation.ok:
            mismatches.append(
                {
                    "kind": "scheme_validation",
                    "scheme_id": scheme.get("scheme_id"),
                    "errors": [issue.as_dict() for issue in validation.issues],
                }
            )
            continue
        scheme_id = validation.prepared.scheme_id
        scheme_replay = replay.get("bucket_readiness", {}).get(scheme_id)
        if scheme_replay is None:
            mismatches.append(
                {
                    "kind": "missing_scheme_replay",
                    "scheme_id": scheme_id,
                }
            )
            continue
        if digest(scheme) != scheme_replay.get("scheme_digest"):
            mismatches.append(
                {
                    "kind": "scheme_digest",
                    "scheme_id": scheme_id,
                    "expected": digest(scheme),
                    "actual": scheme_replay.get("scheme_digest"),
                }
            )
        replay_steps = {
            int(step["step"]): step for step in scheme_replay.get("steps", [])
        }
        for event_step in events["steps"]:
            step_number = int(event_step["step"])
            intervals, end_by_layer, compute_end = _independent_compute_intervals(
                event_step
            )
            expected_compute = replay.get("compute_steps", {}).get(str(step_number))
            checks += 1
            if expected_compute is None:
                mismatches.append(
                    {
                        "kind": "missing_step_replay",
                        "step": step_number,
                    }
                )
            else:
                if expected_compute.get("compute_intervals") != intervals:
                    mismatches.append(
                        {
                            "kind": "compute_intervals",
                            "step": step_number,
                            "expected": intervals,
                            "actual": expected_compute.get("compute_intervals"),
                        }
                    )
                if float(expected_compute.get("compute_end_us", -1)) != rounded(
                    compute_end
                ):
                    mismatches.append(
                        {
                            "kind": "compute_end_us",
                            "step": step_number,
                            "expected": rounded(compute_end),
                            "actual": expected_compute.get("compute_end_us"),
                        }
                    )
                if expected_compute.get("end_by_layer") != {
                    key: rounded(value) for key, value in end_by_layer.items()
                }:
                    mismatches.append(
                        {
                            "kind": "end_by_layer",
                            "step": step_number,
                            "expected": {
                                key: rounded(value)
                                for key, value in end_by_layer.items()
                            },
                            "actual": expected_compute.get("end_by_layer"),
                        }
                    )
            replay_step = replay_steps.get(step_number)
            checks += 1
            if replay_step is None:
                mismatches.append(
                    {
                        "kind": "missing_bucket_replay_step",
                        "scheme_id": scheme_id,
                        "step": step_number,
                    }
                )
                continue
            expected_ready = {}
            for bucket in scheme["buckets"]:
                known = [layer_id for layer_id in bucket["layers"] if layer_id in end_by_layer]
                expected_ready[str(bucket["bucket_id"])] = rounded(
                    max(end_by_layer[layer_id] for layer_id in known)
                )
            if replay_step.get("bucket_ready_at_us") != expected_ready:
                mismatches.append(
                    {
                        "kind": "bucket_ready_at_us",
                        "scheme_id": scheme_id,
                        "step": step_number,
                        "expected": expected_ready,
                        "actual": replay_step.get("bucket_ready_at_us"),
                    }
                )
    return {
        "ok": not mismatches,
        "checks": checks,
        "mismatches": mismatches,
    }

