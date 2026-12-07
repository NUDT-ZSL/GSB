"""逐请求连接仿真（业务要求 2 与要求 8 的共用内核）。

两种模式共用同一状态机：
* ``cutover``：按解析版本映射与连接池字段决定复用旧连接/新连接/新建新连接；
* ``baseline``：不插入任何切换，所有请求一律沿用旧解析与旧后端，仅由
  原有空闲超时与请求序列驱动连接存活。
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import NEW, OLD, backends_by_id
from .resolution import effective_version
from .rng import fnv1a_64


@dataclass
class Connection:
    connection_id: str
    terminal_id: str
    backend_id: str
    remote_ip: str
    protocol: str
    active_requests: int
    idle_timeout: int
    max_concurrency: int
    last_used_time: int
    origin: str  # snapshot | created
    request_ends: list[int]
    completed_ends: list[int]
    all_request_ends: list[int]

    def is_idle_dead(self, now: int) -> bool:
        return self.active_requests == 0 and now - self.last_used_time >= self.idle_timeout

    def as_snapshot(self) -> dict:
        return {
            "connection_id": self.connection_id,
            "terminal_id": self.terminal_id,
            "backend_id": self.backend_id,
            "remote_ip": self.remote_ip,
            "protocol": self.protocol,
            "active_requests": self.active_requests,
            "state": "active" if self.active_requests > 0 else "idle",
            "idle_timeout": self.idle_timeout,
            "max_concurrency": self.max_concurrency,
            "last_used_time": self.last_used_time,
            "origin": self.origin,
        }


@dataclass
class SimResult:
    mode: str
    decisions: list[dict]
    lifecycle_events: list[dict]
    pools: dict[str, list[Connection]]
    terminal_states: dict[str, dict]


def _terminal_idle_timeout(project: dict) -> dict[str, int]:
    """新建连接沿用终端自身的空闲超时；无快照连接时回退到排空保持约束。"""
    fallback = project["drain"]["max_idle_hold"]
    table = {}
    for terminal in project["terminals"]:
        table[terminal["terminal_id"]] = terminal["pool"][0]["idle_timeout"] if terminal["pool"] else fallback
    return table


def _load_pools(project: dict) -> dict[str, list[Connection]]:
    pools: dict[str, list[Connection]] = {}
    snapshot_time = project["meta"]["snapshot_time"]
    for terminal in project["terminals"]:
        conns = []
        for conn in terminal["pool"]:
            # 快照在途请求不属于 requests 序列：按连接标识派生确定性结束
            # 时刻并接入状态机；其释放不更新 last_used_time（见
            # _complete_requests），保证两模式窗口前轨迹一致。
            seeded_ends = [
                snapshot_time + 5 + (fnv1a_64(f"{conn['connection_id']}:snap:{idx}") % 10)
                for idx in range(conn["active_requests"])
            ]
            conns.append(
                Connection(
                    connection_id=conn["connection_id"],
                    terminal_id=terminal["terminal_id"],
                    backend_id=conn["backend_id"],
                    remote_ip=conn["remote_ip"],
                    protocol=conn["protocol"],
                    active_requests=conn["active_requests"],
                    idle_timeout=conn["idle_timeout"],
                    max_concurrency=conn["max_concurrency"],
                    last_used_time=conn["last_used_time"],
                    origin="snapshot",
                    request_ends=list(seeded_ends),
                    completed_ends=[],
                    all_request_ends=list(seeded_ends),
                )
            )
        pools[terminal["terminal_id"]] = conns
    return pools


def _reap(pools: dict[str, list[Connection]], tid: str, now: int, events: list[dict], mode: str) -> None:
    survivors = []
    for conn in pools[tid]:
        if conn.is_idle_dead(now):
            events.append(
                {
                    "time": now,
                    "terminal_id": tid,
                    "connection_id": conn.connection_id,
                    "event": "idle_timeout_closed",
                    "mode": mode,
                    "detail": {
                        "idle_timeout": conn.idle_timeout,
                        "last_used_time": conn.last_used_time,
                        "idle_span": now - conn.last_used_time,
                    },
                }
            )
        else:
            survivors.append(conn)
    pools[tid] = survivors


def _complete_requests(pools: dict[str, list[Connection]], tid: str, now: int,
                       events: list[dict], mode: str) -> None:
    """惰性清理已完成请求：结束时刻 <= 当前到达时刻的请求先释放。"""
    for conn in pools[tid]:
        finished = [end for end in conn.request_ends if end <= now]
        if finished:
            conn.request_ends = [end for end in conn.request_ends if end > now]
            conn.completed_ends.extend(finished)
            conn.active_requests = len(conn.request_ends)
            # 快照在途请求由工程快照派生，其释放不更新 last_used_time，
            # 保证“无切换基准”与“切换推演”在窗口前的快照轨迹一致。
            if conn.origin != "snapshot":
                conn.last_used_time = max(finished)
            for end_time in finished:
                events.append(
                    {
                        "time": end_time,
                        "terminal_id": tid,
                        "connection_id": conn.connection_id,
                        "event": "request_completed",
                        "mode": mode,
                    }
                )


def _pick_backend(candidates: list[dict], project: dict, request_id: str) -> dict:
    total = sum(b["weight"] for b in candidates)
    point = fnv1a_64(f"{request_id}:{candidates[0]['version']}") % total
    cumulative = 0
    for backend in candidates:
        cumulative += backend["weight"]
        if point < cumulative:
            return backend
    return candidates[-1]


def simulate(project: dict, mode: str, cache_rows: dict[str, dict]) -> SimResult:
    if mode not in ("cutover", "baseline"):
        raise ValueError("mode 只能是 cutover 或 baseline")
    backend_map = backends_by_id(project)
    old_backends = [b for b in project["backends"] if b["version"] == OLD]
    new_backends = [b for b in project["backends"] if b["version"] == NEW]
    pools = _load_pools(project)
    lifecycle: list[dict] = []
    decisions: list[dict] = []
    terminal_version_seen: dict[str, dict] = {}
    idle_timeout_by_terminal = _terminal_idle_timeout(project)

    for request in sorted(project["requests"], key=lambda r: (r["arrival_time"], r["request_id"])):
        tid = request["terminal_id"]
        now = request["arrival_time"]
        _complete_requests(pools, tid, now, lifecycle, mode)
        _reap(pools, tid, now, lifecycle, mode)

        if mode == "baseline":
            version = OLD
            version_reason = "baseline: 不插入切换，固定沿用旧解析"
        else:
            version = effective_version(project, now, cache_rows.get(tid))
            row = cache_rows.get(tid) or {}
            reason_bits = [f"at={now}", f"cached={row.get('cached_version')}"]
            if row.get("cache_expire_time") is not None:
                reason_bits.append(f"expire={row['cache_expire_time']}")
            if row.get("issues"):
                reason_bits.append("issues=" + "|".join(row["issues"]))
            version_reason = "cutover: " + ",".join(reason_bits)

        terminal_version_seen[tid] = {"time": now, "version": version}
        candidates = old_backends if version == OLD else new_backends

        reusable: list[Connection] = []
        for conn in pools[tid]:
            backend = backend_map[conn.backend_id]
            same_side = backend["version"] == version
            protocol_match = conn.protocol == request["protocol"]
            capacity = conn.active_requests < conn.max_concurrency
            if same_side and protocol_match and capacity:
                reusable.append(conn)

        evidence_pool = [
            {
                "connection_id": conn.connection_id,
                "backend_id": conn.backend_id,
                "remote_ip": conn.remote_ip,
                "protocol": conn.protocol,
                "active_requests": conn.active_requests,
                "max_concurrency": conn.max_concurrency,
                "idle_timeout": conn.idle_timeout,
                "last_used_time": conn.last_used_time,
                "backend_version": backend_map[conn.backend_id]["version"],
            }
            for conn in pools[tid]
        ]

        if reusable:
            # 确定性选择：优先活跃连接（保活聚簇），再按连接标识排序。
            chosen = sorted(reusable, key=lambda c: (c.active_requests == 0, c.connection_id))[0]
            decision = "reuse_old" if version == OLD else "reuse_new"
            target_backend = chosen.backend_id
            chosen.active_requests += 1
            chosen.last_used_time = now
            chosen.request_ends.append(now + request["duration"])
            chosen.all_request_ends.append(now + request["duration"])
            basis = {
                "rule": "reusable_connection",
                "matched_connection": chosen.connection_id,
                "protocol_match": True,
                "active_requests_before": chosen.active_requests - 1,
                "max_concurrency": chosen.max_concurrency,
            }
        else:
            mismatch = {
                "same_side": False,
                "protocol_match": False,
                "capacity_available": False,
            }
            if pools[tid]:
                same_side = [c for c in pools[tid] if backend_map[c.backend_id]["version"] == version]
                proto_ok = [c for c in same_side if c.protocol == request["protocol"]]
                mismatch = {
                    "same_side": bool(same_side),
                    "protocol_match": bool(proto_ok),
                    "capacity_available": any(c.active_requests < c.max_concurrency for c in proto_ok),
                }
            if version == OLD and pools[tid] and not reusable:
                # 旧解析侧但协议/容量不匹配：仍在旧后端新建连接。
                backend = _pick_backend(old_backends, project, request["request_id"])
                decision = "new_connection_old"
            else:
                backend = _pick_backend(candidates, project, request["request_id"])
                decision = "new_connection_old" if version == OLD else "new_connection_new"
            target_backend = backend["backend_id"]
            conn_id = f"{tid}-n{fnv1a_64(request['request_id']) % 100000:05d}"
            chosen = Connection(
                connection_id=conn_id,
                terminal_id=tid,
                backend_id=backend["backend_id"],
                remote_ip=backend["ip"],
                protocol=request["protocol"],
                active_requests=1,
                idle_timeout=idle_timeout_by_terminal[tid],
                max_concurrency=2,
                last_used_time=now,
                origin="created",
                request_ends=[now + request["duration"]],
                completed_ends=[],
                all_request_ends=[now + request["duration"]],
            )
            pools[tid].append(chosen)
            lifecycle.append(
                {
                    "time": now,
                    "terminal_id": tid,
                    "connection_id": conn_id,
                    "request_id": request["request_id"],
                    "event": "connection_created",
                    "mode": mode,
                    "detail": {"backend_id": backend["backend_id"], "protocol": request["protocol"]},
                }
            )
            basis = {"rule": "create_connection", "no_reusable_reason": mismatch,
                     "weight_pick_backend": backend["backend_id"], "weight": backend["weight"]}

        decisions.append(
            {
                "request_id": request["request_id"],
                "mode": mode,
                "terminal_id": tid,
                "arrival_time": now,
                "protocol": request["protocol"],
                "effective_version": version,
                "version_basis": version_reason,
                "decision": decision,
                "target_backend_id": target_backend,
                "target_ip": backend_map[target_backend]["ip"],
                "chosen_connection_id": chosen.connection_id,
                "active_requests_after": chosen.active_requests,
                "max_concurrency": chosen.max_concurrency,
                "idle_timeout": chosen.idle_timeout,
                "basis": basis,
                "pool_snapshot_before_decision": evidence_pool,
            }
        )

    # 推进到所有请求结束，记录最终仍被保持的连接与未完成请求。
    final_end = max((r["arrival_time"] + r["duration"] for r in project["requests"]), default=0)
    # 先冻结一份带完整 request_ends 的连接状态，供排空/基准轨迹做解析式
    # 统计；下面的完成事件只用于 lifecycle，不影响冻结结果。
    frozen_pools = {
        tid: [
            Connection(
                connection_id=conn.connection_id,
                terminal_id=conn.terminal_id,
                backend_id=conn.backend_id,
                remote_ip=conn.remote_ip,
                protocol=conn.protocol,
                active_requests=conn.active_requests,
                idle_timeout=conn.idle_timeout,
                max_concurrency=conn.max_concurrency,
                last_used_time=conn.last_used_time,
                origin=conn.origin,
                request_ends=list(conn.request_ends),
                completed_ends=list(conn.completed_ends),
                all_request_ends=list(conn.all_request_ends),
            )
            for conn in pool
        ]
        for tid, pool in pools.items()
    }
    for tid in list(pools):
        _complete_requests(pools, tid, final_end, lifecycle, mode)

    return SimResult(
        mode=mode,
        decisions=decisions,
        lifecycle_events=sorted(lifecycle, key=lambda e: (e["time"], e.get("connection_id", ""))),
        pools=frozen_pools,
        terminal_states=terminal_version_seen,
    )
