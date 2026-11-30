from __future__ import annotations

import copy
import random
from typing import Any


STATIONS = ["SHH", "NJB", "HZH", "JNS", "WUH", "CSQ", "GZQ", "CQH"]
TRAINS = ["G101", "G227", "D305", "K880", "Z19", "G702", "D921", "K152"]
EVENTS = ["ROUTE_SET", "TRACK_LOCK", "MAINTENANCE_ISOLATED", "SIGNAL_CHECK"]


def _business_body(
    batch_id: str,
    business_request_id: str,
    request_seq: int,
    rng: random.Random,
    kind: str,
) -> dict[str, Any]:
    station = rng.choice(STATIONS)
    train = rng.choice(TRAINS)
    return {
        "business_request_id": business_request_id,
        "request_seq": request_seq,
        "station_code": station,
        "train_no": train,
        "service_date": "2026-12-01",
        "maintenance": {
            "plan_id": f"PLAN-{batch_id}-{request_seq:06d}",
            "work_order": f"WO-{rng.randrange(10000, 99999)}",
            "maintenance_window": f"2026-12-01T{rng.randrange(0, 24):02d}:00/PT45M",
        },
        "dispatch": {
            "record_id": f"REC-{batch_id}-{request_seq:06d}",
            "event_code": rng.choice(EVENTS),
            "detail": f"{kind}:{station}:{train}:{rng.randrange(1, 1000)}",
        },
    }


def _headers(
    stress_config: dict[str, Any],
    batch_id: str,
    request_seq: int,
    business_request_id: str,
    instance_id: str,
    *,
    stress: bool,
    malformed: bool = False,
    expected: bool = True,
) -> dict[str, str]:
    headers = {
        stress_config["header_batch"]: batch_id,
        stress_config["header_seq"]: str(request_seq),
        stress_config["header_business_id"]: business_request_id,
        "X-Instance-Id": instance_id,
    }
    if stress:
        headers[stress_config["header_load_test"]] = "1"
        headers[stress_config["header_expected"]] = "1"
    else:
        headers[stress_config["header_expected"]] = "1" if expected else "0"
    if malformed:
        headers[stress_config["header_id"]] = (
            f"{stress_config['id_prefix']}-{batch_id}-{request_seq:06d}-DEADBEEFDEADBEEFDEAD"
        )
    return headers


def generate_sample_stream(
    app_config: dict[str, Any],
    *,
    batch_id: str | None = None,
    count: int | None = None,
    seed: int | None = None,
    inject_fault: bool = False,
    inject_malformed: bool = False,
    include_replays: bool = True,
) -> dict[str, Any]:
    samples_config = app_config["samples"]
    stress_config = app_config["stress"]
    batch_id = batch_id or str(samples_config["default_batch_id"])
    count = int(count if count is not None else samples_config["default_count"])
    seed = int(seed if seed is not None else samples_config["seed"])
    if count < 1:
        raise ValueError("count 必须大于等于 1")
    rng = random.Random(seed)

    production_ratio = float(samples_config.get("production_ratio", 0.2))
    replay_ratio = float(samples_config.get("replay_ratio", 0.08))
    malformed_ratio = float(samples_config.get("malformed_ratio", 0.04))
    production_count = int(round(count * production_ratio))
    malformed_count = (
        max(1, int(round(count * malformed_ratio)))
        if count >= 10 and inject_malformed
        else 0
    )
    replay_count = int(round(count * replay_ratio)) if count >= 10 and include_replays else 0
    stress_count = max(1, count - production_count - malformed_count)

    original_entries: list[dict[str, Any]] = []
    stress_entries: list[dict[str, Any]] = []
    for index in range(stress_count):
        request_seq = index + 1
        business_request_id = f"BIZ-{batch_id}-{request_seq:06d}"
        instance_id = f"{batch_id}-i{index + 1:06d}"
        body = _business_body(
            batch_id, business_request_id, request_seq, rng, "stress"
        )
        if inject_fault and index == stress_count // 2:
            body["_faults"] = {"drop_stress_id_at": "maintenance"}
        entry = {
            "kind": "stress",
            "instance_id": instance_id,
            "request_seq": request_seq,
            "business_request_id": business_request_id,
            "headers": _headers(
                stress_config,
                batch_id,
                request_seq,
                business_request_id,
                instance_id,
                stress=True,
            ),
            "body": body,
        }
        original_entries.append(entry)
        stress_entries.append(entry)

    for index in range(production_count):
        request_seq = stress_count + index + 1
        business_request_id = f"BIZ-PROD-{batch_id}-{request_seq:06d}"
        instance_id = f"{batch_id}-p{index + 1:06d}"
        body = _business_body(
            batch_id, business_request_id, request_seq, rng, "production"
        )
        original_entries.append(
            {
                "kind": "production",
                "instance_id": instance_id,
                "request_seq": request_seq,
                "business_request_id": business_request_id,
                "headers": _headers(
                    stress_config,
                    batch_id,
                    request_seq,
                    business_request_id,
                    instance_id,
                    stress=False,
                    expected=False,
                ),
                "body": body,
            }
        )

    for index in range(malformed_count):
        request_seq = stress_count + production_count + index + 1
        business_request_id = f"BIZ-BAD-{batch_id}-{request_seq:06d}"
        instance_id = f"{batch_id}-b{index + 1:06d}"
        body = _business_body(
            batch_id, business_request_id, request_seq, rng, "malformed"
        )
        original_entries.append(
            {
                "kind": "malformed",
                "instance_id": instance_id,
                "request_seq": request_seq,
                "business_request_id": business_request_id,
                "headers": _headers(
                    stress_config,
                    batch_id,
                    request_seq,
                    business_request_id,
                    instance_id,
                    stress=False,
                    malformed=True,
                    expected=True,
                ),
                "body": body,
            }
        )

    rng.shuffle(original_entries)
    entries = list(original_entries)
    replay_candidates = [entry for entry in stress_entries if "_faults" not in entry["body"]]
    for index in range(min(replay_count, len(replay_candidates))):
        source = replay_candidates[index]
        replay = copy.deepcopy(source)
        replay["kind"] = "replay"
        replay["replay_of"] = source["instance_id"]
        replay["instance_id"] = f"{batch_id}-r{index + 1:06d}"
        replay["headers"]["X-Instance-Id"] = replay["instance_id"]
        entries.append(replay)

    return {
        "batch_id": batch_id,
        "seed": seed,
        "count": len(entries),
        "base_count": count,
        "inject_fault": inject_fault,
        "inject_malformed": inject_malformed,
        "include_replays": include_replays,
        "stress_requests": sum(1 for entry in entries if entry["kind"] in {"stress", "replay"}),
        "production_requests": sum(1 for entry in entries if entry["kind"] == "production"),
        "malformed_requests": sum(1 for entry in entries if entry["kind"] == "malformed"),
        "replay_requests": sum(1 for entry in entries if entry["kind"] == "replay"),
        "requests": entries,
    }
