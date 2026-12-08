#!/usr/bin/env python3
"""Shared deterministic scenario, binary protocol and receipt truth for Ice Workshop."""
from __future__ import annotations

import hashlib
import json
import random
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEED_DEFAULT = 20261209

MAGIC = b"ICE1"
FRAME_HEADER_SIZE = 16
MAX_BODY = 4096

MSG_HELLO = 1
MSG_REQUEST = 2
MSG_RESPONSE = 10
MSG_ERROR = 20

ROLE_LONG_OLD = 1
ROLE_IDLE_REUSE_OLD = 2
ROLE_NEW_DURING_SWITCH = 3
ROLE_LONG_NEW = 4

ROLE_NAMES = {
    ROLE_LONG_OLD: "long_existing",
    ROLE_IDLE_REUSE_OLD: "idle_reuse",
    ROLE_NEW_DURING_SWITCH: "new_during_switch",
    ROLE_LONG_NEW: "new_after_switch",
}
ROLE_SHORT = {
    ROLE_LONG_OLD: "OLD",
    ROLE_IDLE_REUSE_OLD: "REU",
    ROLE_NEW_DURING_SWITCH: "AUX",
    ROLE_LONG_NEW: "NEW",
}
CERT_OLD = 1
CERT_NEW = 2

TIMELINE = {
    "baseline_start_ms": 4000,
    "baseline_end_ms": 14000,
    "switch_start_ms": 15000,
    "switch_end_ms": 21000,
    "coexistence_end_ms": 21500,
    "new_connect_start_ms": 22500,
    "post_start_ms": 26000,
    "post_end_ms": 33000,
    "scenario_end_ms": 34000,
}
SWITCH_AT_S = TIMELINE["switch_start_ms"] / 1000.0


def rng_for(*parts: Any) -> random.Random:
    raw = "|".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def fnv1a64(data: bytes) -> int:
    value = 0xCBF29CE484222325
    prime = 0x100000001B3
    mask = 0xFFFFFFFFFFFFFFFF
    for byte in data:
        value ^= byte
        value = (value * prime) & mask
    return value


def fnv1a64_hex(data: bytes) -> str:
    return f"{fnv1a64(data):016x}"


def derive_light(params: dict[str, Any]) -> dict[str, int]:
    x32 = params["path_x_um"] & 0xFFFFFFFF
    y32 = params["path_y_um"] & 0xFFFFFFFF
    z32 = params["path_z_um"] & 0xFFFFFFFF
    red = (
        params["booth_id"] * 37
        + params["shape_id"] * 13
        + params["path_seq"] * 17
        + (params["cut_feed_um_s"] >> 8)
    ) & 0xFF
    green = (
        params["booth_id"] * 73
        + (params["cut_depth_um"] >> 8)
        + (x32 >> 8)
        + (y32 >> 16)
    ) & 0xFF
    blue = (
        params["shape_id"] * 19
        + params["path_seq"] * 23
        + (params["cut_feed_um_s"] >> 10)
        + (params["cut_depth_um"] >> 12)
        + (z32 >> 8)
    ) & 0xFF
    brightness = 40 + (
        params["booth_id"]
        + params["cut_feed_um_s"] // 1000
        + params["cut_depth_um"] // 1000
        + params["path_seq"]
    ) % 60
    return {
        "light_r": red,
        "light_g": green,
        "light_b": blue,
        "light_brightness_pct": brightness,
        "receipt_code": 200,
    }


def encode_frame(message_type: int, body: bytes, flags: int = 0) -> bytes:
    return MAGIC + struct.pack(">HHII", 1, message_type, flags, len(body)) + body


def encode_hello_body(booth_id: int, conn_id: str, role_code: int, seed: int) -> bytes:
    token = conn_id.encode("utf-8")
    return (
        struct.pack(">IH", booth_id, len(token))
        + token
        + struct.pack(">BI", role_code, seed)
    )


def encode_request_body(event: dict[str, Any]) -> bytes:
    conn_id = event["conn_id"].encode("utf-8")
    request_id = event["request_id"].encode("utf-8")
    return (
        struct.pack(">IH", event["booth_id"], len(conn_id))
        + conn_id
        + struct.pack(">H", len(request_id))
        + request_id
        + struct.pack(
            ">BIIIIiii",
            event["msg_type"],
            event["shape_id"],
            event["path_seq"],
            event["cut_feed_um_s"],
            event["cut_depth_um"],
            event["path_x_um"],
            event["path_y_um"],
            event["path_z_um"],
        )
    )


def parse_request_body(body: bytes) -> tuple[dict[str, Any], int]:
    if len(body) < 6:
        raise ValueError("request body too short")
    booth_id = struct.unpack_from(">I", body, 0)[0]
    conn_len = struct.unpack_from(">H", body, 4)[0]
    pos = 6
    if conn_len == 0 or pos + conn_len + 2 > len(body):
        raise ValueError("bad connection id length")
    conn_id = body[pos : pos + conn_len].decode("utf-8")
    pos += conn_len
    request_len = struct.unpack_from(">H", body, pos)[0]
    pos += 2
    if request_len == 0 or pos + request_len + 29 > len(body):
        raise ValueError("bad request id length")
    request_id = body[pos : pos + request_len].decode("utf-8")
    pos += request_len
    values = struct.unpack_from(">BIIIIiii", body, pos)
    pos += struct.calcsize(">BIIIIiii")
    fields = {
        "booth_id": booth_id,
        "conn_id": conn_id,
        "request_id": request_id,
        "msg_type": values[0],
        "shape_id": values[1],
        "path_seq": values[2],
        "cut_feed_um_s": values[3],
        "cut_depth_um": values[4],
        "path_x_um": values[5],
        "path_y_um": values[6],
        "path_z_um": values[7],
    }
    return fields, pos


def parse_response_body(body: bytes) -> dict[str, Any]:
    request, consumed = parse_request_body(body)
    tail = body[consumed:]
    if len(tail) != 17:
        raise ValueError(f"bad response tail length {len(tail)}")
    status, red, green, blue, brightness, receipt_code, checksum = struct.unpack_from(
        ">BBBBBIQ", tail, 0
    )
    request.update(
        {
            "status": status,
            "light_r": red,
            "light_g": green,
            "light_b": blue,
            "light_brightness_pct": brightness,
            "receipt_code": receipt_code,
            "checksum": checksum,
        }
    )
    return request


def recv_exact(sock: Any, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionError("connection closed before frame completed")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_frame(sock: Any) -> tuple[int, bytes]:
    header = recv_exact(sock, FRAME_HEADER_SIZE)
    magic, version, message_type, _flags, body_len = struct.unpack(">4sHHII", header)
    if magic != MAGIC or version != 1 or body_len > MAX_BODY:
        raise ProtocolError("invalid frame header")
    body = recv_exact(sock, body_len) if body_len else b""
    return message_type, body


class ProtocolError(ValueError):
    pass


@dataclass(frozen=True)
class ConnectionSpec:
    conn_id: str
    booth_id: int
    role_code: int
    category: str
    expected_cert_generation: int
    connect_at_ms: int
    close_at_ms: int
    events: tuple[dict[str, Any], ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "conn_id": self.conn_id,
            "booth_id": self.booth_id,
            "role_code": self.role_code,
            "role": ROLE_NAMES[self.role_code],
            "category": self.category,
            "expected_cert_generation": self.expected_cert_generation,
            "connect_at_ms": self.connect_at_ms,
            "close_at_ms": self.close_at_ms,
            "event_count": len(self.events),
            "events": list(self.events),
        }


def _make_event(
    *,
    booth_id: int,
    conn_id: str,
    role_code: int,
    sequence: int,
    at_ms: int,
    window: str,
    msg_type: int,
    rng: random.Random,
) -> dict[str, Any]:
    shape_id = 1000 + booth_id * 13 + (sequence % 997)
    event = {
        "request_id": f"REQ-{booth_id:04d}-{ROLE_SHORT[role_code]}-{sequence:06d}",
        "booth_id": booth_id,
        "conn_id": conn_id,
        "role_code": role_code,
        "at_ms": at_ms,
        "window": window,
        "msg_type": msg_type,
        "shape_id": shape_id,
        "path_seq": sequence,
        "cut_feed_um_s": 12000 + rng.randrange(0, 28001),
        "cut_depth_um": 2000 + rng.randrange(0, 23001),
        "path_x_um": rng.randrange(-500000, 500001),
        "path_y_um": rng.randrange(-500000, 500001),
        "path_z_um": rng.randrange(-500000, 500001),
    }
    event["expected_receipt"] = derive_light(event)
    event["request_checksum_hex"] = fnv1a64_hex(encode_request_body(event))
    return event


def build_scenario(clients: int, seed: int = SEED_DEFAULT) -> dict[str, Any]:
    if clients < 1:
        raise ValueError("clients must be positive")
    timeline = dict(TIMELINE)
    migration_span_ms = 1500 if clients <= 400 else 3000
    timeline["migration_span_ms"] = migration_span_ms
    reuse_count = min(clients, 24 + clients // 100)
    aux_count = min(clients, 40 + clients // 20)

    reuse_rng = rng_for(seed, "selection", "reuse", clients)
    aux_rng = rng_for(seed, "selection", "aux", clients)
    reuse_booths = set(reuse_rng.sample(range(1, clients + 1), reuse_count))
    aux_booths = set(aux_rng.sample(range(1, clients + 1), aux_count))

    connections: list[ConnectionSpec] = []
    for booth_id in range(1, clients + 1):
        booth_rng = rng_for(seed, "booth", booth_id)
        old_conn = f"C-B{booth_id:04d}-POLD"
        new_conn = f"C-B{booth_id:04d}-PNEW"
        old_connect = 200 + booth_rng.randrange(0, 1800)
        frame_phase = booth_rng.randrange(0, 1000)
        command_phase = 1000 + booth_rng.randrange(0, 1000)

        old_events: list[dict[str, Any]] = []
        old_seq = 1
        for k in range(4, 14):
            old_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=old_conn,
                    role_code=ROLE_LONG_OLD,
                    sequence=old_seq,
                    at_ms=frame_phase + 1000 * k,
                    window="baseline",
                    msg_type=1,
                    rng=booth_rng,
                )
            )
            old_seq += 1
        for k in range(2, 7):
            old_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=old_conn,
                    role_code=ROLE_LONG_OLD,
                    sequence=old_seq,
                    at_ms=command_phase + 2000 * k,
                    window="baseline",
                    msg_type=2,
                    rng=booth_rng,
                )
            )
            old_seq += 1
        switch_command_phase = booth_rng.randrange(0, 1000)
        for j in range(6):
            old_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=old_conn,
                    role_code=ROLE_LONG_OLD,
                    sequence=old_seq,
                    at_ms=timeline["switch_start_ms"] + frame_phase + j * 1000,
                    window="switch",
                    msg_type=1,
                    rng=booth_rng,
                )
            )
            old_seq += 1
        for j in range(3):
            old_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=old_conn,
                    role_code=ROLE_LONG_OLD,
                    sequence=old_seq,
                    at_ms=timeline["switch_start_ms"] + switch_command_phase + j * 2000,
                    window="switch",
                    msg_type=2,
                    rng=booth_rng,
                )
            )
            old_seq += 1
        old_events.sort(key=lambda event: (event["at_ms"], event["request_id"]))
        connections.append(
            ConnectionSpec(
                conn_id=old_conn,
                booth_id=booth_id,
                role_code=ROLE_LONG_OLD,
                category="existing_long",
                expected_cert_generation=CERT_OLD,
                connect_at_ms=old_connect,
                close_at_ms=timeline["coexistence_end_ms"],
                events=tuple(old_events),
            )
        )

        new_rng = rng_for(seed, "new", booth_id)
        new_connect = timeline["new_connect_start_ms"] + new_rng.randrange(0, migration_span_ms)
        new_frame_phase = new_rng.randrange(0, 1000)
        new_command_phase = new_rng.randrange(0, 1000)
        new_events: list[dict[str, Any]] = []
        new_seq = 1
        for j in range(7):
            new_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=new_conn,
                    role_code=ROLE_LONG_NEW,
                    sequence=new_seq,
                    at_ms=timeline["post_start_ms"] + new_frame_phase + j * 1000,
                    window="post",
                    msg_type=1,
                    rng=new_rng,
                )
            )
            new_seq += 1
        for j in range(4):
            new_events.append(
                _make_event(
                    booth_id=booth_id,
                    conn_id=new_conn,
                    role_code=ROLE_LONG_NEW,
                    sequence=new_seq,
                    at_ms=timeline["post_start_ms"] + new_command_phase + j * 2000,
                    window="post",
                    msg_type=2,
                    rng=new_rng,
                )
            )
            new_seq += 1
        new_events.sort(key=lambda event: (event["at_ms"], event["request_id"]))
        connections.append(
            ConnectionSpec(
                conn_id=new_conn,
                booth_id=booth_id,
                role_code=ROLE_LONG_NEW,
                category="post_switch_new",
                expected_cert_generation=CERT_NEW,
                connect_at_ms=new_connect,
                close_at_ms=timeline["post_end_ms"] + 500,
                events=tuple(new_events),
            )
        )

        if booth_id in reuse_booths:
            reuse_rng_booth = rng_for(seed, "reuse", booth_id)
            reuse_conn = f"C-B{booth_id:04d}-REUSE"
            reuse_connect = 800 + reuse_rng_booth.randrange(0, 400)
            reuse_phase_ms = reuse_rng_booth.randrange(0, 200)
            reuse_events = [
                _make_event(
                    booth_id=booth_id,
                    conn_id=reuse_conn,
                    role_code=ROLE_IDLE_REUSE_OLD,
                    sequence=1,
                    at_ms=1500,
                    window="pre_baseline",
                    msg_type=1,
                    rng=reuse_rng_booth,
                ),
                _make_event(
                    booth_id=booth_id,
                    conn_id=reuse_conn,
                    role_code=ROLE_IDLE_REUSE_OLD,
                    sequence=2,
                    at_ms=2300,
                    window="pre_baseline",
                    msg_type=2,
                    rng=reuse_rng_booth,
                ),
            ]
            for j in range(12):
                reuse_events.append(
                    _make_event(
                        booth_id=booth_id,
                        conn_id=reuse_conn,
                        role_code=ROLE_IDLE_REUSE_OLD,
                        sequence=j + 3,
                        at_ms=16000 + reuse_phase_ms + j * 400,
                        window="switch",
                        msg_type=1 if j % 2 == 0 else 2,
                        rng=reuse_rng_booth,
                    )
                )
            connections.append(
                ConnectionSpec(
                    conn_id=reuse_conn,
                    booth_id=booth_id,
                    role_code=ROLE_IDLE_REUSE_OLD,
                    category="idle_reuse",
                    expected_cert_generation=CERT_OLD,
                    connect_at_ms=reuse_connect,
                    close_at_ms=timeline["coexistence_end_ms"],
                    events=tuple(sorted(reuse_events, key=lambda e: e["at_ms"])),
                )
            )

        if booth_id in aux_booths:
            aux_rng_booth = rng_for(seed, "aux", booth_id)
            aux_conn = f"C-B{booth_id:04d}-AUX"
            aux_connect = 16000 + aux_rng_booth.randrange(0, 800)
            aux_phase_ms = aux_rng_booth.randrange(0, 100)
            aux_events = []
            for j in range(11):
                aux_events.append(
                    _make_event(
                        booth_id=booth_id,
                        conn_id=aux_conn,
                        role_code=ROLE_NEW_DURING_SWITCH,
                        sequence=j + 1,
                        at_ms=17000 + aux_phase_ms + j * 350,
                        window="switch",
                        msg_type=1 if j % 2 == 0 else 2,
                        rng=aux_rng_booth,
                    )
                )
            connections.append(
                ConnectionSpec(
                    conn_id=aux_conn,
                    booth_id=booth_id,
                    role_code=ROLE_NEW_DURING_SWITCH,
                    category="new_during_switch",
                    expected_cert_generation=CERT_NEW,
                    connect_at_ms=aux_connect,
                    close_at_ms=timeline["post_end_ms"] + 500,
                    events=tuple(aux_events),
                )
            )

    request_count = sum(len(conn.events) for conn in connections)
    frame_count = sum(
        1 for conn in connections for event in conn.events if event["msg_type"] == 1
    )
    command_count = request_count - frame_count
    return {
        "schema": "ice-workshop-deterministic-scenario-v1",
        "seed": seed,
        "clients": clients,
        "scenario_id": f"c{clients}-seed{seed}",
        "timeline_ms": timeline,
        "selection": {
            "reuse_booths": sorted(reuse_booths),
            "new_during_switch_booths": sorted(aux_booths),
            "reuse_count": reuse_count,
            "new_during_switch_count": aux_count,
        },
        "connection_count": len(connections),
        "request_count": request_count,
        "frame_count": frame_count,
        "command_count": command_count,
        "connections": connections,
    }


def scenario_to_json(scenario: dict[str, Any]) -> dict[str, Any]:
    result = dict(scenario)
    result["connections"] = [
        connection.to_json() if isinstance(connection, ConnectionSpec) else connection
        for connection in scenario["connections"]
    ]
    return result


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def load_cert_manifest(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def expected_fingerprint(manifest: dict[str, Any], generation: int) -> str:
    label = "old" if generation == CERT_OLD else "new"
    return manifest["materials"][label]["fingerprint_sha256"].lower()


def percentile(sorted_values: list[float], percent: float) -> float:
    if not sorted_values:
        return 0.0
    values = sorted(sorted_values)
    if len(values) == 1:
        return float(values[0])
    position = (len(values) - 1) * percent
    lower = int(position)
    upper = min(lower + 1, len(values) - 1)
    fraction = position - lower
    return values[lower] * (1.0 - fraction) + values[upper] * fraction


def ensure_dir(path: str | Path) -> Path:
    result = Path(path)
    result.mkdir(parents=True, exist_ok=True)
    return result
