from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from .domain import (
    DECISION_COMPLETE,
    DECISION_INTERRUPTED,
    DECISION_PENDING,
    DECISION_RESUMABLE,
    DEFAULT_CONFIG,
    REASON_FULLY_ACKNOWLEDGED,
    REASON_NEW_STREAM_DURING_VALIDATION,
    REASON_PASSED_RESUME,
    REASON_PENDING_VALIDATION,
    REASON_STREAM_STATE_NOT_ALLOWED,
    REASON_VALIDATION_FAILED,
    REASON_VALIDATION_TIMEOUT,
    deep_copy,
)
from .util import write_json, write_jsonl

DEFAULT_SEED = 20261207


ARTIFACT_SPECS = [
    {"artifact_id": "art-core", "name": "core-build.tar", "size_bytes": 96000, "shard_size_bytes": 16000},
    {"artifact_id": "art-model", "name": "model-weights.bin", "size_bytes": 120000, "shard_size_bytes": 20000},
    {"artifact_id": "art-image", "name": "runtime-image.oci", "size_bytes": 100000, "shard_size_bytes": 25000},
    {"artifact_id": "art-sdk", "name": "sdk-package.zip", "size_bytes": 72000, "shard_size_bytes": 12000},
]


def build_artifacts() -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    for spec in ARTIFACT_SPECS:
        shard_size = int(spec["shard_size_bytes"])
        size = int(spec["size_bytes"])
        shard_count = size // shard_size
        shards = []
        for index in range(shard_count):
            start = index * shard_size
            end = min(size, (index + 1) * shard_size)
            shards.append(
                {
                    "shard_id": f"{spec['artifact_id']}-shard-{index:03d}",
                    "index": index,
                    "start": start,
                    "end": end,
                    "length_bytes": end - start,
                }
            )
        artifacts.append(
            {
                "artifact_id": spec["artifact_id"],
                "name": spec["name"],
                "size_bytes": size,
                "shard_size_bytes": shard_size,
                "shards": shards,
            }
        )
    return artifacts


def path_record(local_ip: str, port: int, nic: str, path_id: str) -> dict[str, Any]:
    return {
        "path_id": path_id,
        "local_address": f"{local_ip}:{port}",
        "local_nic": nic,
        "remote_address": "203.0.113.10:443",
    }


class DatasetBuilder:
    def __init__(self, seed: int, config: dict[str, Any] | None = None):
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.config = deep_copy(config or DEFAULT_CONFIG)
        self.artifacts = build_artifacts()
        self.connections: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.streams: list[dict[str, Any]] = []
        self.validations: list[dict[str, Any]] = []
        self.truth_streams: list[dict[str, Any]] = []
        self.truth_connections: list[dict[str, Any]] = []
        self.migration_counts: dict[str, int] = {}

    def path(self, local_ip: str, base_port: int, nic: str, path_id: str) -> dict[str, Any]:
        return path_record(local_ip, base_port + self.rng.randrange(0, 16), nic, path_id)

    def connection(self, connection_id: str, initial_path: dict[str, Any]) -> None:
        session_parameters = {
            "http3_version": "3",
            "session_ticket": f"ticket-{self.seed:08x}-{connection_id}",
            "created_logical_time_ms": 0,
            "migration_session_preservation": "required",
            "settings": {
                "max_field_section_size": 16384,
                "initial_max_data": 1048576,
                "initial_max_stream_data_bidi_local": 262144,
                "initial_max_stream_data_bidi_remote": 262144,
            },
        }
        self.connections.append(
            {
                "connection_id": connection_id,
                "declared_time_ms": 0,
                "initial_path": initial_path,
                "session_parameters": session_parameters,
            }
        )
        self.migration_counts[connection_id] = 0

    def progress(
        self,
        connection_id: str,
        stream_id: str,
        logical_time: int,
        sent_bytes: int,
        acked_bytes: int,
    ) -> None:
        self.events.append(
            {
                "event_id": f"evt-progress-{stream_id}-{logical_time}",
                "type": "stream_progress",
                "logical_time_ms": logical_time,
                "connection_id": connection_id,
                "stream_id": stream_id,
                "sent_bytes": sent_bytes,
                "acked_bytes": acked_bytes,
            }
        )

    def change(
        self,
        connection_id: str,
        seq: int,
        logical_time: int,
        cause: str,
        old_path: dict[str, Any],
        new_path: dict[str, Any],
        *,
        validation_outcome: str | None = None,
        response_time: int | None = None,
        validation_timeout_ms: int = 1200,
    ) -> str:
        change_id = f"chg-{connection_id}-{seq:03d}"
        self.events.append(
            {
                "event_id": f"evt-{change_id}",
                "type": "address_change",
                "logical_time_ms": logical_time,
                "connection_id": connection_id,
                "sequence": seq,
                "change_id": change_id,
                "cause": cause,
                "old_path": deep_copy(old_path),
                "new_path": deep_copy(new_path),
            }
        )
        self.migration_counts[connection_id] = self.migration_counts.get(connection_id, 0) + 1
        if validation_outcome is not None:
            self.validation(
                connection_id=connection_id,
                change_id=change_id,
                seq=seq,
                challenge_time=logical_time,
                timeout_ms=validation_timeout_ms,
                outcome=validation_outcome,
                response_time=response_time,
                new_path=new_path,
            )
        return f"mig-{connection_id}-{seq:03d}"

    def validation(
        self,
        *,
        connection_id: str,
        change_id: str,
        seq: int,
        challenge_time: int,
        timeout_ms: int,
        outcome: str,
        response_time: int | None,
        new_path: dict[str, Any],
    ) -> None:
        validation_id = f"val-{connection_id}-{seq:03d}"
        challenge_id = f"chal-{connection_id}-{seq:03d}"
        token = f"token-{change_id}"
        sample: dict[str, Any] = {
            "validation_id": validation_id,
            "connection_id": connection_id,
            "change_id": change_id,
            "challenge_id": challenge_id,
            "challenge_token": token,
            "challenge_time_ms": challenge_time,
            "timeout_ms": timeout_ms,
            "sample_time_ms": (response_time or challenge_time + timeout_ms),
        }
        if outcome == "valid":
            actual_response_time = response_time if response_time is not None else challenge_time + 80
            sample.update(
                {
                    "response_time_ms": actual_response_time,
                    "reported_verdict": "valid",
                    "challenge_echo": token,
                    "response_path": deep_copy(new_path),
                    "rtt_ms": actual_response_time - challenge_time,
                }
            )
        elif outcome == "invalid":
            actual_response_time = response_time if response_time is not None else challenge_time + 90
            sample.update(
                {
                    "response_time_ms": actual_response_time,
                    "reported_verdict": "invalid",
                    "challenge_echo": "unexpected-echo",
                    "response_path": deep_copy(new_path),
                    "rtt_ms": actual_response_time - challenge_time,
                    "failure_code": "challenge_echo_mismatch",
                }
            )
        elif outcome == "timeout":
            sample.update(
                {
                    "response_time_ms": None,
                    "reported_verdict": "timeout",
                    "observed_at_ms": challenge_time + timeout_ms,
                    "error_code": "response_timeout",
                }
            )
        elif outcome == "pending":
            sample.update(
                {
                    "response_time_ms": None,
                    "reported_verdict": "pending",
                    "observed_at_ms": challenge_time + 50,
                    "status_note": "challenge issued before logical horizon",
                }
            )
        else:
            raise ValueError(f"unknown validation outcome: {outcome}")
        self.validations.append(sample)

    def stream(
        self,
        connection_id: str,
        stream_id: str,
        artifact_id: str,
        shard_index: int,
        *,
        state: str = "active",
        sent_bytes: int = 0,
        acked_bytes: int = 0,
        opened_at_ms: int = 0,
        expected_decision: str,
        expected_reason_code: str,
        expected_resume_offset_bytes: int | None = None,
        expected_interruption_reason: str | None = None,
    ) -> None:
        shard_id = f"{artifact_id}-shard-{shard_index:03d}"
        self.streams.append(
            {
                "stream_id": stream_id,
                "connection_id": connection_id,
                "artifact_id": artifact_id,
                "shard_id": shard_id,
                "shard_index": shard_index,
                "state": state,
                "sent_bytes": sent_bytes,
                "acked_bytes": acked_bytes,
                "opened_at_ms": opened_at_ms,
            }
        )
        self.truth_streams.append(
            {
                "stream_id": stream_id,
                "connection_id": connection_id,
                "artifact_id": artifact_id,
                "shard_index": shard_index,
                "expected_decision": expected_decision,
                "expected_reason_code": expected_reason_code,
                "expected_resume_offset_bytes": expected_resume_offset_bytes,
                "expected_interruption_reason": expected_interruption_reason,
            }
        )

    def truth_connection(self, connection_id: str, final_status: str) -> None:
        self.truth_connections.append(
            {
                "connection_id": connection_id,
                "migration_count": self.migration_counts.get(connection_id, 0),
                "final_validation_status": final_status,
            }
        )

    def dataset(self, *, case_id: str | None = None, category: str | None = None) -> dict[str, Any]:
        expected: dict[str, Any] = {"schema_version": 1, "seed": self.seed, "generator": "deterministic-scenario-v1"}
        if case_id is not None:
            expected.update({"case_id": case_id, "category": category, "expected_streams": self.truth_streams})
        else:
            expected.update({"connections": self.truth_connections, "streams": self.truth_streams})
        return {
            "config": self.config,
            "artifacts": self.artifacts,
            "connections": self.connections,
            "events": self.events,
            "streams": self.streams,
            "validations": self.validations,
            "expected": expected,
        }


def build_main_dataset(seed: int) -> dict[str, Any]:
    builder = DatasetBuilder(seed)

    c1_initial = builder.path("10.0.0.11", 41001, "eth0", "path-conn-0001-0")
    c1_new = builder.path("10.10.0.11", 41101, "eth1", "path-conn-0001-1")
    builder.connection("conn-0001", c1_initial)
    builder.change("conn-0001", 1, 1200, "nic_switch", c1_initial, c1_new, validation_outcome="valid", response_time=1320)
    builder.stream("conn-0001", "str-1001", "art-core", 0, sent_bytes=15000, acked_bytes=9876, opened_at_ms=200,
                  expected_decision=DECISION_RESUMABLE, expected_reason_code=REASON_PASSED_RESUME,
                  expected_resume_offset_bytes=9876)
    builder.stream("conn-0001", "str-1003", "art-core", 1, state="half_closed_client", sent_bytes=16000,
                  acked_bytes=16000, opened_at_ms=240, expected_decision=DECISION_COMPLETE,
                  expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.stream("conn-0001", "str-1005", "art-model", 0, state="reset", sent_bytes=12000, acked_bytes=4096,
                  opened_at_ms=300, expected_decision=DECISION_INTERRUPTED,
                  expected_reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                  expected_interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED)
    builder.truth_connection("conn-0001", "passed")

    c2_initial = builder.path("10.0.0.12", 41002, "eth0", "path-conn-0002-0")
    c2_new = builder.path("172.16.4.12", 41202, "eth0", "path-conn-0002-1")
    builder.connection("conn-0002", c2_initial)
    builder.change("conn-0002", 1, 1000, "nat_rebind", c2_initial, c2_new, validation_outcome="timeout")
    builder.stream("conn-0002", "str-2001", "art-model", 1, sent_bytes=20000, acked_bytes=20000, opened_at_ms=100,
                  expected_decision=DECISION_COMPLETE, expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.stream("conn-0002", "str-2003", "art-image", 0, sent_bytes=21000, acked_bytes=13500, opened_at_ms=150,
                  expected_decision=DECISION_INTERRUPTED, expected_reason_code=REASON_VALIDATION_TIMEOUT,
                  expected_interruption_reason=REASON_VALIDATION_TIMEOUT)
    builder.stream("conn-0002", "str-2005", "art-sdk", 0, sent_bytes=8000, acked_bytes=0, opened_at_ms=180,
                  expected_decision=DECISION_INTERRUPTED, expected_reason_code=REASON_VALIDATION_TIMEOUT,
                  expected_interruption_reason=REASON_VALIDATION_TIMEOUT)
    builder.truth_connection("conn-0002", "timeout")

    c3_initial = builder.path("10.0.0.13", 41003, "eth0", "path-conn-0003-0")
    c3_first = builder.path("10.20.0.13", 41303, "eth1", "path-conn-0003-1")
    c3_second = builder.path("192.168.10.13", 41403, "eth1", "path-conn-0003-2")
    builder.connection("conn-0003", c3_initial)
    builder.change("conn-0003", 1, 1500, "nic_switch", c3_initial, c3_first, validation_outcome="valid", response_time=1600)
    builder.change("conn-0003", 2, 4200, "nat_rebind", c3_first, c3_second, validation_outcome="valid", response_time=4350)
    builder.progress("conn-0003", "str-3001", 800, 6000, 2500)
    builder.progress("conn-0003", "str-3001", 1400, 10000, 5200)
    builder.progress("conn-0003", "str-3001", 3000, 14000, 8900)
    builder.progress("conn-0003", "str-3001", 4100, 15000, 10400)
    builder.progress("conn-0003", "str-3001", 5000, 16000, 11234)
    builder.stream("conn-0003", "str-3001", "art-core", 2, sent_bytes=16000, acked_bytes=11234, opened_at_ms=200,
                  expected_decision=DECISION_RESUMABLE, expected_reason_code=REASON_PASSED_RESUME,
                  expected_resume_offset_bytes=11234)
    builder.stream("conn-0003", "str-3003", "art-core", 3, state="half_closed_client", sent_bytes=16000,
                  acked_bytes=16000, opened_at_ms=220, expected_decision=DECISION_COMPLETE,
                  expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.stream("conn-0003", "str-3005", "art-model", 2, sent_bytes=15000, acked_bytes=7777, opened_at_ms=260,
                  expected_decision=DECISION_RESUMABLE, expected_reason_code=REASON_PASSED_RESUME,
                  expected_resume_offset_bytes=7777)
    builder.truth_connection("conn-0003", "passed")

    c4_initial = builder.path("10.0.0.14", 41004, "eth0", "path-conn-0004-0")
    c4_new = builder.path("10.30.0.14", 41504, "eth2", "path-conn-0004-1")
    builder.connection("conn-0004", c4_initial)
    builder.change("conn-0004", 1, 2500, "nic_switch", c4_initial, c4_new, validation_outcome="invalid", response_time=2600)
    builder.stream("conn-0004", "str-4001", "art-image", 1, sent_bytes=18000, acked_bytes=9000, opened_at_ms=300,
                  expected_decision=DECISION_INTERRUPTED, expected_reason_code=REASON_VALIDATION_FAILED,
                  expected_interruption_reason=REASON_VALIDATION_FAILED)
    builder.stream("conn-0004", "str-4003", "art-sdk", 1, sent_bytes=12000, acked_bytes=12000, opened_at_ms=350,
                  expected_decision=DECISION_COMPLETE, expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.stream("conn-0004", "str-4005", "art-sdk", 2, state="reset", sent_bytes=12000, acked_bytes=2000,
                  opened_at_ms=400, expected_decision=DECISION_INTERRUPTED,
                  expected_reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                  expected_interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED)
    builder.truth_connection("conn-0004", "failed")

    c5_initial = builder.path("10.0.0.15", 41005, "eth0", "path-conn-0005-0")
    c5_new = builder.path("10.40.0.15", 41605, "eth1", "path-conn-0005-1")
    builder.connection("conn-0005", c5_initial)
    builder.change("conn-0005", 1, 2000, "nic_switch", c5_initial, c5_new, validation_outcome="valid", response_time=2080)
    builder.stream("conn-0005", "str-5001", "art-image", 2, sent_bytes=16000, acked_bytes=12000, opened_at_ms=100,
                  expected_decision=DECISION_RESUMABLE, expected_reason_code=REASON_PASSED_RESUME,
                  expected_resume_offset_bytes=12000)
    builder.stream("conn-0005", "str-5003", "art-image", 3, sent_bytes=0, acked_bytes=0, opened_at_ms=2040,
                  expected_decision=DECISION_INTERRUPTED, expected_reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                  expected_interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED)
    builder.stream("conn-0005", "str-5005", "art-sdk", 3, state="half_closed_client", sent_bytes=12000,
                  acked_bytes=12000, opened_at_ms=120, expected_decision=DECISION_COMPLETE,
                  expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.truth_connection("conn-0005", "passed")

    c6_initial = builder.path("10.0.0.16", 41006, "eth0", "path-conn-0006-0")
    builder.connection("conn-0006", c6_initial)
    builder.stream("conn-0006", "str-6001", "art-model", 3, sent_bytes=9000, acked_bytes=3333, opened_at_ms=100,
                  expected_decision=DECISION_RESUMABLE, expected_reason_code="initial_path_ready",
                  expected_resume_offset_bytes=3333)
    builder.stream("conn-0006", "str-6003", "art-core", 4, state="half_closed_client", sent_bytes=16000,
                  acked_bytes=16000, opened_at_ms=120, expected_decision=DECISION_COMPLETE,
                  expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    builder.truth_connection("conn-0006", "initial_path")

    return builder.dataset()


def build_manual_cases(seed: int) -> list[dict[str, Any]]:
    pass_builder = DatasetBuilder(seed + 101)
    pass_initial = pass_builder.path("10.90.0.1", 42001, "eth0", "manual-pass-0")
    pass_new = pass_builder.path("10.91.0.1", 42101, "eth1", "manual-pass-1")
    pass_builder.connection("conn-manual-pass", pass_initial)
    pass_builder.change("conn-manual-pass", 1, 1200, "nic_switch", pass_initial, pass_new,
                        validation_outcome="valid", response_time=1300)
    pass_builder.stream("conn-manual-pass", "str-mp-1", "art-core", 0, sent_bytes=8000, acked_bytes=4242,
                        opened_at_ms=100, expected_decision=DECISION_RESUMABLE,
                        expected_reason_code=REASON_PASSED_RESUME, expected_resume_offset_bytes=4242)
    pass_case = pass_builder.dataset(case_id="manual-pass", category="validation_passed_resumable")

    timeout_builder = DatasetBuilder(seed + 202)
    timeout_initial = timeout_builder.path("10.92.0.1", 42201, "eth0", "manual-timeout-0")
    timeout_new = timeout_builder.path("10.93.0.1", 42301, "eth0", "manual-timeout-1")
    timeout_builder.connection("conn-manual-timeout-complete", timeout_initial)
    timeout_builder.change("conn-manual-timeout-complete", 1, 1000, "nat_rebind", timeout_initial, timeout_new,
                           validation_outcome="timeout")
    timeout_builder.stream("conn-manual-timeout-complete", "str-mtc-1", "art-core", 1,
                           state="active", sent_bytes=16000, acked_bytes=16000, opened_at_ms=100,
                           expected_decision=DECISION_COMPLETE, expected_reason_code=REASON_FULLY_ACKNOWLEDGED)
    timeout_case = timeout_builder.dataset(
        case_id="manual-timeout-complete", category="validation_timeout_but_shard_complete"
    )

    pending_builder = DatasetBuilder(seed + 303)
    pending_initial = pending_builder.path("10.94.0.1", 42401, "eth0", "manual-pending-0")
    pending_new = pending_builder.path("10.95.0.1", 42501, "eth1", "manual-pending-1")
    pending_builder.connection("conn-manual-validating-new", pending_initial)
    pending_builder.change("conn-manual-validating-new", 1, 6000, "nic_switch", pending_initial, pending_new,
                           validation_outcome="pending", validation_timeout_ms=1200)
    pending_builder.stream("conn-manual-validating-new", "str-mvn-existing", "art-core", 2,
                           sent_bytes=8000, acked_bytes=3000, opened_at_ms=100,
                           expected_decision=DECISION_PENDING, expected_reason_code=REASON_PENDING_VALIDATION)
    pending_builder.stream("conn-manual-validating-new", "str-mvn-new", "art-core", 3,
                           sent_bytes=0, acked_bytes=0, opened_at_ms=6500,
                           expected_decision=DECISION_INTERRUPTED,
                           expected_reason_code=REASON_STREAM_STATE_NOT_ALLOWED,
                           expected_interruption_reason=REASON_STREAM_STATE_NOT_ALLOWED)
    pending_case = pending_builder.dataset(
        case_id="manual-validating-new", category="validating_attempt_new_stream"
    )

    return [pass_case, timeout_case, pending_case]


def write_dataset(root: str | Path, dataset: dict[str, Any], seed: int, shuffle_events: bool = False) -> Path:
    output = Path(root)
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "config.json", dataset["config"])
    write_json(output / "artifacts.json", {"artifacts": dataset["artifacts"]})
    write_json(output / "connections.json", {"connections": dataset["connections"]})
    write_json(output / "streams.json", {"streams": dataset["streams"]})
    write_json(output / "validations.json", {"validations": dataset["validations"]})
    write_json(output / "expected.json", dataset["expected"])
    events = sorted(
        dataset["events"],
        key=lambda event: (
            int(event.get("logical_time_ms", event.get("logical_time", 0))),
            0 if event["type"] == "address_change" else 1,
            int(event.get("sequence", 0)),
            event["connection_id"],
            event.get("change_id") or event.get("event_id") or "",
        ),
    )
    if shuffle_events:
        shuffle_rng = random.Random(seed ^ 0x5A17E2D)
        shuffle_rng.shuffle(events)
    write_jsonl(output / "events.jsonl", events)
    return output


def generate_bundle(output_dir: str | Path, seed: int = DEFAULT_SEED, shuffle_events: bool = False) -> dict[str, Any]:
    output = Path(output_dir)
    main_dataset = build_main_dataset(seed)
    main_path = write_dataset(output, main_dataset, seed, shuffle_events=shuffle_events)
    manual_paths: list[Path] = []
    for index, case in enumerate(build_manual_cases(seed)):
        case_id = case["expected"]["case_id"]
        manual_paths.append(write_dataset(output / "manual_cases" / case_id, case, seed + index + 1))
    return {
        "output_dir": str(main_path),
        "seed": seed,
        "shuffle_events": shuffle_events,
        "manual_case_dirs": [str(path) for path in manual_paths],
    }
