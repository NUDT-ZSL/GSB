"""按固定种子确定性生成全套离线输入。

同一种子 + 同一事件数量，无论运行多少次、在何目录，生成的事件序列、映射表、
健康表逐字节相同（CLI 再负责写入文件并计算哈希）。
"""

from __future__ import annotations

import hashlib
import random
from typing import Any

from . import SCHEMA_VERSION
from .tls_codec import (
    EXT_SERVER_NAME,
    build_client_hello,
    locate_extensions,
    patch_u16,
    u16,
)

TIME_UNIT = "ms"

BACKEND_SPECS: list[dict[str, Any]] = [
    {"backend_id": "BE-HULL-ULTRA", "name": "船体超声检测汇聚后端", "weight": 5},
    {"backend_id": "BE-HULL-IMAGE", "name": "船体图像检测汇聚后端", "weight": 4},
    {"backend_id": "BE-CONSOLIDATE", "name": "检测资料综合后端", "weight": 3},
    {"backend_id": "BE-ARCHIVE", "name": "归档检索后端", "weight": 2},
    {"backend_id": "BE-STANDBY", "name": "冷备接入后端", "weight": 1},
]

# (SNI, 主映射后端, 流量权重)
CURRENT_SERVICES: list[tuple[str, str, int]] = [
    ("ultra.hull.dockyard.local", "BE-HULL-ULTRA", 5),
    ("keel.ultra.dockyard.local", "BE-HULL-ULTRA", 3),
    ("image.hull.dockyard.local", "BE-HULL-IMAGE", 4),
    ("weld.image.dockyard.local", "BE-HULL-IMAGE", 3),
    ("docs.manifest.dockyard.local", "BE-CONSOLIDATE", 3),
    ("records.archive.dockyard.local", "BE-ARCHIVE", 2),
    ("ingest.standby.dockyard.local", "BE-STANDBY", 2),
]

# 已登记但在事件时间窗内没有任何“启用且在有效期”证书的服务
CERT_GAP_SERVICES: list[tuple[str, str, str]] = [
    ("legacy.scan.dockyard.local", "BE-CONSOLIDATE", "expired_plus_disabled_plus_future"),
    ("night.batch.dockyard.local", "BE-STANDBY", "all_disabled"),
]

UNREGISTERED_NAMES: list[str] = [
    "rover-07.field.dockyard.local",
    "sensor.temp.dockyard.local",
    "new.terminal.dockyard.local",
    "unknown.sonar.dockyard.local",
    "portable.xray.dockyard.local",
]

INVALID_DOMAINS: list[str] = [
    "bad..domain.dock.local",
    "-leading.dock.local",
    "trailing-.dock.local",
    "under_score.dock.local",
    "a" * 64 + ".dock.local",
    "space name.dock.local",
]

# 畸形构造循环：前三项即覆盖任务要求的三类核心失败
MALFORMED_KINDS: tuple[str, ...] = (
    "sni_absent",
    "ext_length_patch",
    "bad_domain",
    "ext_total_patch",
    "sni_empty_list",
    "truncated",
)

OUTAGE_CAUSES = ("power-flap", "network-jitter", "backend-restart", "disk-busy")


def seed_to_int(seed: str | int) -> int:
    if isinstance(seed, int):
        return seed & 0xFFFFFFFFFFFFFFFF
    digest = hashlib.sha256(str(seed).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def fingerprint_for(seed: str, service: str, batch: str) -> str:
    digest = hashlib.sha256(f"{seed}|{service}|{batch}".encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _hold_ms(rng: random.Random) -> int:
    bucket = rng.random()
    if bucket < 0.68:
        return rng.randint(35, 120)
    if bucket < 0.90:
        return rng.randint(121, 300)
    return rng.randint(301, 620)


def _allocate_counts(n: int) -> tuple[int, int, int, int]:
    n_malformed = round(n * 0.16)
    n_unregistered = round(n * 0.10)
    n_cert_gap = round(n * 0.10)
    while n_malformed + n_unregistered + n_cert_gap > n:
        if n_malformed >= n_unregistered and n_malformed >= n_cert_gap and n_malformed > 0:
            n_malformed -= 1
        elif n_unregistered >= n_cert_gap and n_unregistered > 0:
            n_unregistered -= 1
        elif n_cert_gap > 0:
            n_cert_gap -= 1
        else:
            break
    n_valid = n - n_malformed - n_unregistered - n_cert_gap
    return n_valid, n_cert_gap, n_unregistered, n_malformed


def _build_malformed_hello(rng: random.Random, kind: str, mal_index: int) -> bytes:
    if kind == "sni_absent":
        return build_client_hello(
            sni=None,
            alpn=("h2", "http/1.1"),
            supported_versions=(0x0303, 0x0304),
            random_bytes=rng.randbytes(32),
        )
    if kind == "sni_empty_list":
        empty_sni_ext = u16(EXT_SERVER_NAME) + u16(2) + b"\x00\x00"
        return build_client_hello(
            sni=None,
            alpn=("http/1.1",),
            supported_versions=(0x0303,),
            random_bytes=rng.randbytes(32),
            extra_extensions=(empty_sni_ext,),
        )
    if kind == "bad_domain":
        bad_name = INVALID_DOMAINS[mal_index % len(INVALID_DOMAINS)]
        return build_client_hello(
            sni=bad_name,
            alpn=("h2",),
            supported_versions=(0x0303, 0x0304),
            random_bytes=rng.randbytes(32),
        )
    if kind in ("ext_length_patch", "ext_total_patch"):
        raw = build_client_hello(
            sni="edge.malformed.dockyard.local",
            alpn=("h2", "http/1.1"),
            supported_versions=(0x0303, 0x0304),
            random_bytes=rng.randbytes(32),
        )
        locations = locate_extensions(raw)
        if kind == "ext_length_patch":
            location = locations[EXT_SERVER_NAME]
            # 直接把 SNI 扩展长度字段改成超出扩展区剩余的大值，
            # 使解析器在该长度字段处确定性报 EXTENSION_LENGTH_MISMATCH。
            return patch_u16(raw, location["len_off"], min(0xFFFF, location["length"] + 256))
        ext_len_off = next(iter(locations.values()))["ext_total_len_off"]
        total_len = int.from_bytes(raw[ext_len_off:ext_len_off + 2], "big")
        return patch_u16(raw, ext_len_off, total_len + 16)
    if kind == "truncated":
        raw = build_client_hello(
            sni="truncated.hello.dockyard.local",
            alpn=("h2",),
            supported_versions=(0x0303, 0x0304),
            random_bytes=rng.randbytes(32),
        )
        return raw[: max(18, len(raw) // 2)]
    raise ValueError(f"未知畸形类型: {kind}")


def build_mapping(seed_str: str, t_max: int) -> dict[str, Any]:
    services: list[dict[str, Any]] = []

    def cert(cert_id: str, batch: str, not_before: int, not_after: int, enabled: bool) -> dict[str, Any]:
        return {
            "cert_id": cert_id,
            "issuer_batch": batch,
            "fingerprint": fingerprint_for(seed_str, cert_id, batch),
            "not_before_t": int(not_before),
            "not_after_t": int(not_after),
            "enabled": bool(enabled),
        }

    for index, (service, backend_id, _weight) in enumerate(CURRENT_SERVICES, start=1):
        boundary = int(t_max * 0.40)
        services.append(
            {
                "service": service,
                "backend_id": backend_id,
                "certificates": [
                    cert(f"CERT-S{index:02d}-A", f"{service}/batch-2023A", 0, boundary, True),
                    cert(f"CERT-S{index:02d}-B", f"{service}/batch-2024B", boundary, t_max * 10 + 100_000, True),
                    cert(f"CERT-S{index:02d}-C", f"{service}/batch-2025C-pending", int(t_max * 0.85), t_max * 10 + 100_000, False),
                ],
            }
        )

    services.append(
        {
            "service": CERT_GAP_SERVICES[0][0],
            "backend_id": CERT_GAP_SERVICES[0][1],
            "certificates": [
                cert("CERT-GAP1-A", "legacy.scan/batch-2022", 0, int(t_max * 0.25), True),
                cert("CERT-GAP1-B", "legacy.scan/batch-2024-revoked", int(t_max * 0.50), t_max * 10, False),
                cert("CERT-GAP1-C", "legacy.scan/batch-2026-future", int(t_max * 2.0), t_max * 10, True),
            ],
        }
    )
    services.append(
        {
            "service": CERT_GAP_SERVICES[1][0],
            "backend_id": CERT_GAP_SERVICES[1][1],
            "certificates": [
                cert("CERT-GAP2-A", "night.batch/batch-2024-disabled", 0, t_max * 10, False),
                cert("CERT-GAP2-B", "night.batch/batch-2023-expired", 0, int(t_max * 0.2), True),
            ],
        }
    )

    return {
        "schema": SCHEMA_VERSION,
        "seed": seed_str,
        "time_unit": TIME_UNIT,
        "cert_selection_rule": "enabled == true 且 not_before_t <= t < not_after_t；命中多条时按 not_before_t 最新、指纹字典序取唯一",
        "services": services,
    }


def build_health(seed_str: str, rng: random.Random, horizon_t: int, slot_count: int) -> dict[str, Any]:
    t_max = horizon_t
    outage_count = 3 if slot_count >= 40 else 2
    chosen = ["BE-HULL-ULTRA", "BE-HULL-IMAGE"]
    remaining = [spec["backend_id"] for spec in BACKEND_SPECS if spec["backend_id"] not in chosen]
    extra = rng.sample(remaining, k=max(0, outage_count - len(chosen)))
    chosen.extend(extra)

    outages: list[dict[str, Any]] = []
    for index, backend_id in enumerate(chosen):
        start_t = rng.randint(max(60, int(t_max * 0.18)), max(120, int(t_max * 0.72)))
        duration = rng.randint(max(80, int(t_max * 0.06)), max(160, int(t_max * 0.16)))
        end_t = min(int(t_max * 1.2), start_t + duration)
        outages.append(
            {
                "outage_id": f"OUT-{index + 1:02d}",
                "backend_id": backend_id,
                "start_t": int(start_t),
                "end_t": int(end_t),
                "cause": OUTAGE_CAUSES[index % len(OUTAGE_CAUSES)],
            }
        )
    outages.sort(key=lambda item: (item["start_t"], item["outage_id"]))
    for index, outage in enumerate(outages, start=1):
        outage["outage_id"] = f"OUT-{index:02d}"

    return {
        "schema": SCHEMA_VERSION,
        "seed": seed_str,
        "time_unit": TIME_UNIT,
        "failover_rule": "瞬断时刻把受影响请求按健康后端 weight 做确定性加权选择（sha256 定点抽样）",
        "backends": [dict(spec) for spec in BACKEND_SPECS],
        "outages": outages,
    }


def generate_inputs(seed: str | int, event_count: int) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    """生成 (事件序列, 映射表, 健康表)。事件序列已按 (arrival_t, conn_id) 排序。"""
    seed_str = str(seed)
    n = int(event_count)
    if n < 1:
        raise ValueError("event_count 必须 >= 1")

    rng = random.Random(seed_to_int(seed_str))

    # 高峰形态：少量逻辑时刻承载突发簇，簇大小随机（含 7~9 条同刻到达），
    # 簇间偶尔出现长低谷，从而压出连接池并发上限与等待队列。
    num_slots = max(10, int(round(n * rng.uniform(0.26, 0.42))))
    slot_times: list[int] = []
    current_time = rng.randint(0, 20)
    for _ in range(num_slots):
        slot_times.append(current_time)
        if rng.random() < 0.16:
            current_time += rng.randint(260, 680)
        else:
            current_time += rng.randint(22, 160)

    burst_sizes = [rng.choice((1, 1, 2, 2, 3, 4, 5, 7, 9)) for _ in range(num_slots)]
    slot_assignment: list[int] = []
    for slot_index, burst_size in enumerate(burst_sizes):
        slot_assignment.extend([slot_index] * burst_size)
    if len(slot_assignment) < n:
        slot_assignment.extend(index % num_slots for index in range(n - len(slot_assignment)))
    else:
        slot_assignment = slot_assignment[:n]
    horizon_t = max(slot_times[slot_assignment[index]] for index in range(n))

    n_valid, n_cert_gap, n_unregistered, n_malformed = _allocate_counts(n)
    tags = (
        ["valid"] * n_valid
        + ["cert_gap"] * n_cert_gap
        + ["unregistered"] * n_unregistered
        + ["malformed"] * n_malformed
    )
    rng.shuffle(tags)

    service_choices = [item[0] for item in CURRENT_SERVICES]
    service_weights = [item[2] for item in CURRENT_SERVICES]
    alpn_choices = (["h2", "http/1.1"], ["h2"], ["http/1.1"])
    alpn_weights = (6, 3, 2)
    gap_names = [item[0] for item in CERT_GAP_SERVICES]

    events: list[dict[str, Any]] = []
    malformed_index = 0
    for index, tag in enumerate(tags):
        conn_id = index + 1
        arrival_t = slot_times[slot_assignment[index]]
        hold_ms = _hold_ms(rng)

        if tag == "valid":
            service = rng.choices(service_choices, weights=service_weights, k=1)[0]
            alpn = rng.choices(alpn_choices, weights=alpn_weights, k=1)[0]
            versions = (0x0303, 0x0304) if rng.random() < 0.82 else (0x0303,)
            raw_hello = build_client_hello(
                sni=service,
                alpn=alpn,
                supported_versions=versions,
                random_bytes=rng.randbytes(32),
            )
        elif tag == "cert_gap":
            service = rng.choice(gap_names)
            raw_hello = build_client_hello(
                sni=service,
                alpn=("h2", "http/1.1"),
                supported_versions=(0x0303, 0x0304),
                random_bytes=rng.randbytes(32),
            )
        elif tag == "unregistered":
            service = rng.choice(UNREGISTERED_NAMES)
            raw_hello = build_client_hello(
                sni=service,
                alpn=("h2",),
                supported_versions=(0x0303, 0x0304),
                random_bytes=rng.randbytes(32),
            )
        else:
            kind = MALFORMED_KINDS[malformed_index % len(MALFORMED_KINDS)]
            raw_hello = _build_malformed_hello(rng, kind, malformed_index)
            malformed_index += 1

        events.append(
            {
                "conn_id": conn_id,
                "arrival_t": int(arrival_t),
                "clienthello_hex": raw_hello.hex(),
                "upstream_hold_ms": int(hold_ms),
            }
        )

    events.sort(key=lambda event: (event["arrival_t"], event["conn_id"]))
    mapping = build_mapping(seed_str, horizon_t)
    health = build_health(seed_str, rng, horizon_t, num_slots)
    return events, mapping, health
