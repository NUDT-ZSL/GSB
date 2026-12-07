"""按固定种子生成发布工程。

同一份 seed 与 params 组合重复调用 :func:`generate_project` 必须逐字段一致。
生成器只产出“观测数据”（事件、缓存、连接池快照、请求、排空参数），
不写入任何裁决结论；矛盾终端也以普通观测字段呈现，由裁决内核识别。
"""

from __future__ import annotations

import copy
from typing import Any

from .rng import FixedRNG

DEFAULT_PARAMS: dict[str, Any] = {
    "domain": "gateway.internal",
    "snapshot_time": 100,
    "cutover_time": 200,
    "request_start": 150,
    "old_ttl": 120,
    "new_ttl": 300,
    "terminal_count": 12,
    "requests_per_terminal": 4,
    "arrival_span": 200,
    "idle_timeout": 150,
    "max_idle_hold": 60,
    "drain_step": 20,
    "drain_timeout": 80,
    "rollback_stranded_ratio": 0.20,
    "rollback_max_unfinished": 10,
}


def _default_backends(domain: str) -> list[dict]:
    return [
        {"backend_id": "ob-1", "version": "old", "ip": "10.0.0.11", "protocol": "TCP", "weight": 60},
        {"backend_id": "ob-2", "version": "old", "ip": "10.0.0.12", "protocol": "TCP", "weight": 40},
        {"backend_id": "nb-1", "version": "new", "ip": "10.0.1.11", "protocol": "QUIC", "weight": 50},
        {"backend_id": "nb-2", "version": "new", "ip": "10.0.1.12", "protocol": "QUIC", "weight": 50},
    ]


def _weight_schedule(old_backend_ids: list[str], base_weights: list[int]) -> list[dict]:
    decay = [
        (1.00, 1.00),
        (0.75, 0.75),
        (0.50, 0.50),
        (0.25, 0.25),
        (0.08, 0.07),
        (0.00, 0.00),
    ]
    schedule = []
    for step, ratios in enumerate(decay):
        weights = {
            backend_id: max(0, round(base * ratio))
            for backend_id, base, ratio in zip(old_backend_ids, base_weights, ratios)
        }
        schedule.append({"step": step, "weights": weights})
    return schedule


def generate_project(seed: int = 42, params: dict[str, Any] | None = None) -> dict:
    """根据种子与参数生成完整发布工程（纯函数，结果可 JSON 序列化）。"""
    merged = copy.deepcopy(DEFAULT_PARAMS)
    if params:
        merged.update(params)
    p = merged
    snapshot_time = int(p["snapshot_time"])
    cutover_time = int(p["cutover_time"])
    request_start = int(p["request_start"])
    domain = p["domain"]

    backends = _default_backends(domain)
    old_backends = [b for b in backends if b["version"] == "old"]
    new_backends = [b for b in backends if b["version"] == "new"]
    old_ids = [b["backend_id"] for b in old_backends]
    new_ids = [b["backend_id"] for b in new_backends]

    events = [
        {
            "event_id": "evt-old",
            "time": 0,
            "domain": domain,
            "version": "old",
            "ttl": int(p["old_ttl"]),
            "backend_ids": old_ids,
        },
        {
            "event_id": "evt-new",
            "time": cutover_time,
            "domain": domain,
            "version": "new",
            "ttl": int(p["new_ttl"]),
            "backend_ids": new_ids,
        },
    ]

    terminals: list[dict] = []
    terminal_protocol_hint: dict[str, str] = {}
    requests: list[dict] = []
    count = int(p["terminal_count"])
    for index in range(1, count + 1):
        tid = f"t-{index:02d}"
        rng = FixedRNG(seed, stream=f"terminal:{tid}")
        # 末尾三个终端固定承担缺失、矛盾、过期三类异常场景。
        role = "normal"
        if index == count - 2:
            role = "missing"
        elif index == count - 1:
            role = "contradiction"
        elif index == count:
            role = "expired"

        if role == "missing":
            terminal = {
                "terminal_id": tid,
                "cache_status": "missing",
                "last_resolve_time": None,
                "effective_time": None,
                "cached_ttl": None,
                "cached_version": None,
                "pool": [],
            }
            terminal_protocol_hint[tid] = "new"
            terminals.append(terminal)
            continue

        if role == "expired":
            last_resolve = snapshot_time - int(p["old_ttl"]) - rng.randint(5, 20)
            cached_version = "old"
            cache_status = "expired"
        elif role == "contradiction":
            # 观测上像“新鲜”缓存，但在新版本事件发布之前就缓存了 new 版本 -> 时刻矛盾。
            last_resolve = cutover_time - rng.randint(40, 55)
            cached_version = "new"
            cache_status = "fresh"
        else:
            if role == "normal" and index <= 2:
                # 前两个正常终端的缓存明确跨过快照与切换点，便于注入长请求
                # 复用旧连接，构造活跃滞留样本。
                last_resolve = snapshot_time
            else:
                last_resolve = snapshot_time - rng.randint(0, 40)
            cached_version = "old"
            cache_status = "fresh"

        ttl = int(p["new_ttl"]) if cached_version == "new" else int(p["old_ttl"])
        pool: list[dict] = []
        conn_count = rng.randint(1, 2)
        for conn_index in range(1, conn_count + 1):
            backend = rng.weighted_choice(old_backends, [b["weight"] for b in old_backends])
            max_concurrency = rng.weighted_choice([1, 2], [3, 7])
            active = rng.randint(0, max_concurrency)
            conn = {
                "connection_id": f"{tid}-c{conn_index}",
                "backend_id": backend["backend_id"],
                "remote_ip": backend["ip"],
                "protocol": backend["protocol"],
                "active_requests": active,
                "state": "active" if active > 0 else "idle",
                "idle_timeout": int(p["idle_timeout"]),
                "max_concurrency": max_concurrency,
                "last_used_time": snapshot_time - rng.randint(0, 25),
            }
            pool.append(conn)

        terminal = {
            "terminal_id": tid,
            "cache_status": cache_status,
            "last_resolve_time": last_resolve,
            "effective_time": last_resolve,
            "cached_ttl": ttl,
            "cached_version": cached_version,
            "pool": pool,
        }
        terminals.append(terminal)
        if role == "contradiction":
            terminal_protocol_hint[tid] = "new"
        else:
            terminal_protocol_hint[tid] = "old"

        if role == "normal" and index <= 2 and pool:
            # 前两个正常终端固定注入一条跨排空超时点的长 TCP 请求，
            # 复用其旧连接，保证样本中存在“活跃滞留 + 未完成请求”场景。
            requests.append(
                {
                    "request_id": "",
                    "terminal_id": tid,
                    "arrival_time": cutover_time,
                    "protocol": "TCP",
                    "duration": 120,
                }
            )

    # 请求序列：到达时刻与时长均由各终端独立随机流派生，再全局排序。
    for terminal in terminals:
        tid = terminal["terminal_id"]
        rng = FixedRNG(seed, stream=f"requests:{tid}")
        role_hint = terminal_protocol_hint[tid]
        expiry = None
        if terminal["last_resolve_time"] is not None and terminal["cached_ttl"] is not None:
            expiry = terminal["last_resolve_time"] + terminal["cached_ttl"]
        for _ in range(int(p["requests_per_terminal"])):
            arrival = request_start + rng.randint(0, int(p["arrival_span"]))
            duration = rng.randint(5, 25)
            if role_hint == "new":
                protocol = "QUIC" if arrival >= cutover_time else "TCP"
            else:
                still_old = expiry is not None and arrival < expiry and arrival >= cutover_time
                protocol = "TCP" if (arrival < cutover_time or still_old) else "QUIC"
            requests.append(
                {
                    "request_id": "",  # 排序后统一编号，保证编号与到达顺序一致。
                    "terminal_id": tid,
                    "arrival_time": arrival,
                    "protocol": protocol,
                    "duration": duration,
                }
            )
    requests.sort(key=lambda item: (item["arrival_time"], item["terminal_id"]))
    for seq, request in enumerate(requests, start=1):
        request["request_id"] = f"r-{seq:04d}"

    drain = {
        "start_time": cutover_time,
        "step_seconds": int(p["drain_step"]),
        "timeout_seconds": int(p["drain_timeout"]),
        "max_idle_hold": int(p["max_idle_hold"]),
        "weight_schedule": _weight_schedule(old_ids, [b["weight"] for b in old_backends]),
        "rollback_thresholds": {
            "stranded_ratio": float(p["rollback_stranded_ratio"]),
            "max_unfinished": int(p["rollback_max_unfinished"]),
        },
    }

    project = {
        "project_id": f"proj-{seed}",
        "domain": domain,
        "meta": {
            "snapshot_time": snapshot_time,
            "cutover_time": cutover_time,
            "request_start": request_start,
            "time_unit": "logical_tick",
        },
        "resolution_events": events,
        "backends": backends,
        "terminals": terminals,
        "requests": requests,
        "drain": drain,
        "generator": {
            "tool": "dns_cutover.generator",
            "seed": int(seed),
            "params": copy.deepcopy(merged),
        },
    }
    return project
