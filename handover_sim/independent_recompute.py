"""独立调度模拟器（验收用参考实现）。

本模块与 ``scheduler.py`` / ``visibility.py`` 完全独立：不导入引擎任何模块，
使用“事件列表 + 线性选取最早事件”的另一种实现路径重算等待关系、死锁环、
回滚集合与隔离级别可见性差异，供 unittest 与 CLI ``check`` 逐项比对。

两者遵循同一份书面调度规范（见 README“模拟语义”）：
同一时刻事件顺序 锁请求 -> 死锁扫描 -> 完成；阻塞边时长只取事件时间差；
扫描时刻取 ``deadlock_detect_at_ms`` 或缺省最晚锁时刻+延迟；
受害者为环内 priority 最小（同优先级 txn_id 最小）者，回滚集合限定环上事务。
"""

from __future__ import annotations

from typing import Any

RANK_REQUEST = 0
RANK_SCAN = 1
RANK_DONE = 2


def resource_of(entry: dict[str, Any]) -> str:
    return f"{entry['table']}:{entry['row']}"


def canonical_wait_edges(edges: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return sorted(
        (
            e["from_txn"],
            e["to_txn"],
            e["resource"],
            e["since_ms"],
            e["until_ms"],
            e["wait_ms"],
            e["outcome"],
        )
        for e in edges
    )


def canonical_cycles(cycles: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    normalized = []
    for cycle in cycles:
        edge_set = sorted(
            (edge["from_txn"], edge["to_txn"], edge["resource"])
            for edge in cycle["edges"]
        )
        normalized.append(
            (
                tuple(sorted(cycle["txns"])),
                tuple(sorted(cycle["resources"])),
                tuple(edge_set),
            )
        )
    return sorted(normalized)


class IndependentScheduler:
    """事件列表版离散调度器（与堆实现互为独立重算）。"""

    def __init__(self, manifest: dict[str, Any], config: dict[str, Any]) -> None:
        self.manifest = manifest
        self.config = config
        self.txns: dict[str, dict[str, Any]] = {
            str(txn["txn_id"]): txn for txn in manifest.get("transactions") or []
        }
        self.priorities = {
            tid: int(txn.get("priority", 0)) for tid, txn in self.txns.items()
        }
        self.holders: dict[str, list[list[str]]] = {}
        self.queues: dict[str, list[dict[str, Any]]] = {}
        self.events: list[dict[str, Any]] = []
        self.event_order = 0
        self.edges: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.edge_order: list[tuple[str, str, str]] = []
        self.runtime: dict[str, dict[str, Any]] = {
            tid: {
                "index": 0,
                "state": "READY",
                "blocked_resource": None,
                "granted": [],
                "finish_time": None,
                "outcome": None,
                "reason": None,
            }
            for tid in self.txns
        }
        self.cycles: list[dict[str, Any]] = []
        self.rollback_plan: list[dict[str, Any]] = []
        self.rollback_set: list[str] = []
        self.detection_at: int | None = None

    # ---- 事件与边 ----
    def emit_event(
        self, time_ms: int, rank: int, kind: str, tid: str | None, payload: Any = None
    ) -> None:
        self.events.append(
            {
                "time": int(time_ms),
                "rank": rank,
                "order": self.event_order,
                "kind": kind,
                "tid": tid,
                "payload": payload,
            }
        )
        self.event_order += 1

    def add_edge(self, waiter: str, blocker: str, resource: str, since: int) -> None:
        key = (waiter, blocker, resource)
        if key not in self.edges:
            self.edges[key] = {
                "from_txn": waiter,
                "to_txn": blocker,
                "resource": resource,
                "since_ms": int(since),
                "until_ms": None,
                "wait_ms": None,
                "outcome": "OPEN",
            }
            self.edge_order.append(key)

    def settle_edges(
        self, waiter: str, resource: str, until: int, outcome: str
    ) -> None:
        for key in self.edge_order:
            edge = self.edges[key]
            if (
                edge["from_txn"] == waiter
                and edge["resource"] == resource
                and edge["until_ms"] is None
            ):
                edge["until_ms"] = int(until)
                edge["wait_ms"] = int(until) - int(edge["since_ms"])
                edge["outcome"] = outcome

    # ---- 锁原语（独立写法） ----
    def _holder_list(self, resource: str) -> list[list[str]]:
        return self.holders.setdefault(resource, [])

    def _queue(self, resource: str) -> list[dict[str, Any]]:
        return self.queues.setdefault(resource, [])

    def conflicts(self, request_mode: str, holder_mode: str) -> bool:
        return request_mode == "X" or holder_mode == "X"

    def blocking_holders(self, resource: str, mode: str, tid: str) -> list[str]:
        return [
            holder_tid
            for holder_tid, holder_mode in self._holder_list(resource)
            if holder_tid != tid and self.conflicts(mode, holder_mode)
        ]

    def acquire(self, resource: str, tid: str, mode: str, now: int) -> tuple[str, list[str]]:
        holders = self._holder_list(resource)
        for position, (holder_tid, holder_mode) in enumerate(holders):
            if holder_tid != tid:
                continue
            if holder_mode == "X" or mode == "S":
                return "GRANTED", []
            holders[position] = [tid, "X"]
            return "GRANTED", []
        blockers = self.blocking_holders(resource, mode, tid)
        if blockers:
            queue = self._queue(resource)
            if not any(item["tid"] == tid for item in queue):
                queue.append({"tid": tid, "mode": mode, "since": int(now)})
            return "BLOCKED", blockers
        holders.append([tid, mode])
        return "GRANTED", []

    def drain_queue(self, resource: str, now: int) -> list[dict[str, Any]]:
        granted: list[dict[str, Any]] = []
        queue = self._queue(resource)
        while queue:
            head = queue[0]
            if self.blocking_holders(resource, head["mode"], head["tid"]):
                break
            queue.pop(0)
            self._holder_list(resource).append([head["tid"], head["mode"]])
            granted.append(head)
        return granted

    def release_all(self, tid: str) -> list[str]:
        released = []
        for resource, holders in self.holders.items():
            kept = [holder for holder in holders if holder[0] != tid]
            if len(kept) != len(holders):
                self.holders[resource] = kept
                released.append(resource)
        return released

    def remove_from_queues(self, tid: str) -> None:
        for queue in self.queues.values():
            queue[:] = [item for item in queue if item["tid"] != tid]

    # ---- 调度动作 ----
    def schedule_next(self, tid: str, now: int) -> None:
        runtime = self.runtime[tid]
        requests = self.txns[tid].get("lock_order") or []
        if runtime["index"] < len(requests):
            entry = requests[runtime["index"]]
            issue_at = max(int(entry["at_ms"]), int(now))
            self.emit_event(issue_at, RANK_REQUEST, "LOCK_REQUEST", tid,
                           {"index": runtime["index"]})
        else:
            completion = self.txns[tid].get("completion") or {}
            finish_at = max(int(completion.get("at_ms", now)), int(now))
            self.emit_event(finish_at, RANK_DONE, "COMPLETION", tid)

    def grant_advance(self, tid: str, now: int, resource: str, mode: str, wait_ms: int) -> None:
        runtime = self.runtime[tid]
        runtime["granted"].append(resource)
        runtime["index"] += 1
        runtime["state"] = "RUNNING"
        runtime["blocked_resource"] = None
        self.schedule_next(tid, now)

    def abort(self, tid: str, now: int, reason: str, cycle_id: str | None = None) -> None:
        runtime = self.runtime[tid]
        if runtime["state"] == "BLOCKED" and runtime["blocked_resource"]:
            request = (self.txns[tid].get("lock_order") or [])[runtime["index"]]
            resource = runtime["blocked_resource"]
            blockers = self.blocking_holders(resource, request["mode"], tid)
            self.remove_from_queues(tid)
            outcome = "VICTIM_ABORTED" if reason == "DEADLOCK_VICTIM" else "TXN_ABORTED"
            self.settle_edges(tid, resource, now, outcome)
        released = self.release_all(tid)
        runtime["state"] = "ABORTED"
        runtime["outcome"] = "aborted"
        runtime["finish_time"] = now
        runtime["reason"] = reason
        for resource in released:
            for waiter in self.drain_queue(resource, now):
                waiter_tid = waiter["tid"]
                wait_ms = int(now) - int(waiter["since"])
                self.settle_edges(waiter_tid, resource, now, "GRANTED_AFTER_WAIT")
                self.grant_advance(waiter_tid, now, resource, waiter["mode"], wait_ms)

    def complete(self, tid: str, now: int) -> None:
        runtime = self.runtime[tid]
        if runtime["state"] in ("COMMITTED", "ABORTED"):
            return
        declared = (self.txns[tid].get("completion") or {}).get("status", "committed")
        if declared == "aborted":
            self.abort(tid, now, "DECLARED_ABORT")
            return
        released = self.release_all(tid)
        runtime["state"] = "COMMITTED"
        runtime["outcome"] = "committed"
        runtime["finish_time"] = now
        for resource in released:
            for waiter in self.drain_queue(resource, now):
                waiter_tid = waiter["tid"]
                wait_ms = int(now) - int(waiter["since"])
                self.settle_edges(waiter_tid, resource, now, "GRANTED_AFTER_WAIT")
                self.grant_advance(waiter_tid, now, resource, waiter["mode"], wait_ms)

    def scan(self, now: int) -> None:
        open_edges = [edge for edge in self.edges.values() if edge["until_ms"] is None]
        adjacency: dict[str, list[tuple[str, str]]] = {}
        for edge in open_edges:
            adjacency.setdefault(edge["from_txn"], []).append(
                (edge["to_txn"], edge["resource"])
            )
        for node in adjacency:
            adjacency[node].sort()

        found: list[dict[str, Any]] = []
        seen = set()

        def dfs(start: str, node: str, path: list[str], resources: list[str]) -> None:
            for nxt, resource in adjacency.get(node, []):
                if nxt == start and len(path) >= 2:
                    edge_records = [
                        {"from_txn": path[i], "to_txn": path[i + 1],
                         "resource": resources[i]}
                        for i in range(len(path) - 1)
                    ]
                    edge_records.append(
                        {"from_txn": node, "to_txn": start, "resource": resource}
                    )
                    key = frozenset(
                        (e["from_txn"], e["to_txn"], e["resource"]) for e in edge_records
                    )
                    if key not in seen:
                        seen.add(key)
                        found.append(
                            {
                                "txns": list(path),
                                "resources": [e["resource"] for e in edge_records],
                                "edges": edge_records,
                                "detected_at_ms": now,
                            }
                        )
                    continue
                if nxt in path or nxt < start:
                    continue
                path.append(nxt)
                resources.append(resource)
                dfs(start, nxt, path, resources)
                path.pop()
                resources.pop()

        for start in sorted(adjacency):
            dfs(start, start, [start], [])
        found.sort(key=lambda c: (c["txns"][0], len(c["txns"]), c["resources"]))
        for index, cycle in enumerate(found, start=1):
            cycle["cycle_id"] = f"C{index}"
        self.cycles.extend(found)

        for cycle in found:
            victim = min(
                cycle["txns"],
                key=lambda tid: (self.priorities.get(tid, 0), tid),
            )
            if self.runtime[victim]["state"] == "ABORTED":
                continue
            self.abort(victim, now, "DEADLOCK_VICTIM", cycle["cycle_id"])
            self.rollback_plan.append(
                {"cycle_id": cycle["cycle_id"], "txn_id": victim,
                 "priority": self.priorities.get(victim, 0)}
            )
            self.rollback_set.append(victim)

    def run(self) -> dict[str, Any]:
        for tid, txn in self.txns.items():
            requests = txn.get("lock_order") or []
            if requests:
                self.emit_event(int(requests[0]["at_ms"]), RANK_REQUEST,
                                "LOCK_REQUEST", tid, {"index": 0})
            else:
                completion = txn.get("completion") or {}
                self.emit_event(int(completion.get("at_ms", 0)), RANK_DONE,
                                "COMPLETION", tid)

        lock_times = [
            int(entry["at_ms"])
            for txn in self.txns.values()
            for entry in (txn.get("lock_order") or [])
        ]
        if lock_times:
            if self.manifest.get("deadlock_detect_at_ms") is not None:
                self.detection_at = int(self.manifest["deadlock_detect_at_ms"])
            else:
                self.detection_at = max(lock_times) + int(
                    self.config.get("deadlock_detect_delay_ms", 10)
                )
            self.emit_event(self.detection_at, RANK_SCAN, "DEADLOCK_SCAN", None)

        while self.events:
            index = min(
                range(len(self.events)),
                key=lambda i: (
                    self.events[i]["time"],
                    self.events[i]["rank"],
                    self.events[i]["order"],
                ),
            )
            event = self.events.pop(index)
            now = event["time"]
            kind = event["kind"]
            tid = event["tid"]

            if kind == "LOCK_REQUEST":
                runtime = self.runtime[tid]
                if runtime["state"] in ("COMMITTED", "ABORTED"):
                    continue
                index_request = int(event["payload"]["index"])
                request = (self.txns[tid].get("lock_order") or [])[index_request]
                resource = resource_of(request)
                verdict, blockers = self.acquire(resource, tid, request["mode"], now)
                if verdict == "GRANTED":
                    runtime["granted"].append(resource)
                    runtime["index"] += 1
                    runtime["state"] = "RUNNING"
                    self.schedule_next(tid, now)
                else:
                    runtime["state"] = "BLOCKED"
                    runtime["blocked_resource"] = resource
                    for blocker in blockers:
                        self.add_edge(tid, blocker, resource, now)
            elif kind == "DEADLOCK_SCAN":
                self.scan(now)
            elif kind == "COMPLETION":
                self.complete(tid, now)

        edges = [dict(self.edges[key]) for key in sorted(
            self.edge_order, key=lambda k: (k[0], k[1], k[2])
        )]
        outcomes = []
        for tid, txn in self.txns.items():
            runtime = self.runtime[tid]
            outcomes.append(
                {
                    "txn_id": tid,
                    "declared_status": (txn.get("completion") or {}).get("status", "committed"),
                    "simulated_status": runtime["outcome"] or runtime["state"].lower(),
                    "committed_at_ms": runtime["finish_time"]
                    if runtime["outcome"] == "committed" else None,
                    "aborted_at_ms": runtime["finish_time"]
                    if runtime["outcome"] == "aborted" else None,
                }
            )
        return {
            "wait_edges": edges,
            "cycles": self.cycles,
            "rollback_plan": self.rollback_plan,
            "rollback_set": sorted(set(self.rollback_set)),
            "txn_outcomes": outcomes,
            "detection_at_ms": self.detection_at,
        }


def ref_visibility(
    manifest: dict[str, Any],
    sim: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """独立实现的版本可见性重算（显式过滤，不使用 visibility 模块）。"""
    outcome_map = {item["txn_id"]: item for item in sim["txn_outcomes"]}
    versions: dict[str, list[dict[str, Any]]] = {}

    for table_name, table in (manifest.get("tables") or {}).items():
        for row in table.get("rows", []) or []:
            resource = f"{table_name}:{row['row_id']}"
            base_at = int(row.get("initial_committed_at_ms", 0))
            versions[resource] = [
                {"version": int(row.get("initial_version", 1)), "writer": "BASE",
                 "write_at": base_at, "status": "committed",
                 "committed_at": base_at}
            ]

    for txn in manifest.get("transactions") or []:
        tid = str(txn["txn_id"])
        outcome = outcome_map.get(tid, {})
        status = outcome.get("simulated_status", "committed")
        for write in txn.get("writes") or []:
            resource = f"{write['table']}:{write['row']}"
            if status == "committed":
                v_status, committed_at = "committed", outcome.get("committed_at_ms")
            elif status == "aborted":
                v_status, committed_at = "aborted", None
            else:
                v_status, committed_at = "active", None
            versions.setdefault(resource, []).append(
                {"version": int(write["version"]), "writer": tid,
                 "write_at": int(write["at_ms"]), "status": v_status,
                 "committed_at": committed_at}
            )

    levels = config.get("isolation_levels", {})
    observations = []
    for txn in manifest.get("transactions") or []:
        tid = str(txn["txn_id"])
        txn_start = int(txn.get("start_at_ms", 0))
        for read in txn.get("reads") or []:
            read_at = int(read["at_ms"])
            iso = read.get("isolation") or txn.get("isolation") or manifest.get("isolation") \
                or config.get("default_isolation", "RC")
            policy = levels.get(iso, {})
            boundary = read_at if policy.get("snapshot_boundary", "read_time") == "read_time" else txn_start
            dirty_allowed = bool(policy.get("allow_dirty_read", False))
            resource = f"{read['table']}:{read['row']}"
            row_versions = sorted(versions.get(resource, []), key=lambda v: v["version"], reverse=True)

            def judge(mode_boundary: int, allow_dirty: bool) -> tuple[Any, list[dict[str, Any]]]:
                visible = None
                skipped: list[dict[str, Any]] = []
                for version in row_versions:
                    reason = None
                    if version["write_at"] > read_at:
                        reason = "WRITTEN_AFTER_READ"
                    elif version["writer"] == tid:
                        reason = None
                    elif version["status"] == "aborted":
                        reason = "WRITER_ABORTED"
                    elif allow_dirty:
                        reason = None
                    elif version["status"] != "committed" or version["committed_at"] is None:
                        reason = "UNCOMMITTED_AT_READ"
                    elif int(version["committed_at"]) > mode_boundary:
                        reason = "COMMIT_AFTER_SNAPSHOT"
                    if reason is None and visible is None:
                        visible = version["version"]
                        break
                    if visible is None:
                        skipped.append({"version": version["version"], "reason": reason})
                return visible, skipped

            snap_version, snap_skipped = judge(boundary, dirty_allowed)
            cur_version, cur_skipped = judge(read_at, False)
            if snap_version == cur_version:
                diff_kind = "NO_DIFF"
                changed = False
            elif snap_version is None:
                diff_kind, changed = "SNAPSHOT_EMPTY", True
            elif cur_version is None:
                diff_kind, changed = "CURRENT_EMPTY", True
            elif snap_version < cur_version:
                diff_kind, changed = "SNAPSHOT_OLDER_COMMITTED", True
            else:
                diff_kind, changed = "SNAPSHOT_DIRTY_UNCOMMITTED", True

            observations.append(
                {
                    "read_id": str(read.get("id", f"{tid}-read")),
                    "txn_id": tid,
                    "terminal": txn.get("terminal"),
                    "table": read["table"],
                    "row": str(read["row"]),
                    "resource": resource,
                    "at_ms": read_at,
                    "isolation": iso,
                    "intended_read_kind": read.get("intended", "snapshot"),
                    "snapshot_boundary_ms": boundary,
                    "snapshot_allow_dirty": dirty_allowed,
                    "snapshot_version": snap_version,
                    "snapshot_skipped": snap_skipped,
                    "current_version": cur_version,
                    "current_skipped": cur_skipped,
                    "changed": changed,
                    "diff_kind": diff_kind,
                }
            )

    observations.sort(key=lambda item: item["read_id"])
    differences = [
        {
            "read_id": item["read_id"],
            "txn_id": item["txn_id"],
            "isolation": item["isolation"],
            "resource": item["resource"],
            "at_ms": item["at_ms"],
            "snapshot_boundary_ms": item["snapshot_boundary_ms"],
            "snapshot_version": item["snapshot_version"],
            "current_version": item["current_version"],
            "diff_kind": item["diff_kind"],
            "snapshot_skipped": item["snapshot_skipped"],
            "current_skipped": item["current_skipped"],
        }
        for item in observations if item["changed"]
    ]
    return observations, differences


def recompute(manifest: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """独立重算入口，返回与引擎报告可逐项比对的规范结果。"""
    scheduler = IndependentScheduler(manifest, config)
    sim = scheduler.run()
    observations, differences = ref_visibility(manifest, sim, config)
    return {
        "wait_edges": sim["wait_edges"],
        "cycles": sim["cycles"],
        "rollback_plan": sim["rollback_plan"],
        "rollback_set": sim["rollback_set"],
        "txn_outcomes": sim["txn_outcomes"],
        "detection_at_ms": sim["detection_at_ms"],
        "read_observations": observations,
        "visibility_differences": differences,
    }


def compare_with_report(report: dict[str, Any], ref: dict[str, Any]) -> list[str]:
    """把主引擎报告与独立重算结果逐项比较，返回不一致描述列表（空列表=一致）。"""
    mismatches: list[str] = []

    engine_edges = canonical_wait_edges(report["wait_graph"]["edges"])
    ref_edges = canonical_wait_edges(ref["wait_edges"])
    if engine_edges != ref_edges:
        mismatches.append(
            f"等待边不一致:\n  engine={engine_edges}\n  ref   ={ref_edges}"
        )

    engine_cycles = canonical_cycles(report["deadlock"]["cycles"])
    ref_cycles = canonical_cycles(ref["cycles"])
    if engine_cycles != ref_cycles:
        mismatches.append(
            f"死锁环不一致:\n  engine={engine_cycles}\n  ref   ={ref_cycles}"
        )

    engine_rb = sorted(report["deadlock"]["rollback_set"])
    ref_rb = sorted(ref["rollback_set"])
    if engine_rb != ref_rb:
        mismatches.append(f"回滚集合不一致: engine={engine_rb} ref={ref_rb}")

    engine_reads = sorted(report["read_observations"], key=lambda item: item["read_id"])
    ref_reads = sorted(ref["read_observations"], key=lambda item: item["read_id"])
    compare_fields = (
        "read_id", "txn_id", "resource", "at_ms", "isolation",
        "snapshot_boundary_ms", "snapshot_allow_dirty", "snapshot_version",
        "snapshot_skipped", "current_version", "current_skipped",
        "changed", "diff_kind",
    )
    if len(engine_reads) != len(ref_reads):
        mismatches.append(
            f"读操作数量不一致: engine={len(engine_reads)} ref={len(ref_reads)}"
        )
    for engine_read, ref_read in zip(engine_reads, ref_reads):
        for field in compare_fields:
            if engine_read.get(field) != ref_read.get(field):
                mismatches.append(
                    f"读观测 {engine_read.get('read_id')} 字段 {field} 不一致: "
                    f"engine={engine_read.get(field)!r} ref={ref_read.get(field)!r}"
                )

    engine_diffs = sorted(
        report["visibility_differences"], key=lambda item: item["read_id"]
    )
    ref_diffs = sorted(ref["visibility_differences"], key=lambda item: item["read_id"])
    engine_diff_ids = [item["read_id"] for item in engine_diffs]
    ref_diff_ids = [item["read_id"] for item in ref_diffs]
    if engine_diff_ids != ref_diff_ids:
        mismatches.append(
            f"可见性差异清单不一致: engine={engine_diff_ids} ref={ref_diff_ids}"
        )
    for engine_diff, ref_diff in zip(engine_diffs, ref_diffs):
        for field in ("read_id", "diff_kind", "snapshot_version", "current_version"):
            if engine_diff.get(field) != ref_diff.get(field):
                mismatches.append(
                    f"差异项 {engine_diff.get('read_id')} 字段 {field} 不一致: "
                    f"engine={engine_diff.get(field)!r} ref={ref_diff.get(field)!r}"
                )

    engine_outcomes = sorted(
        report["txn_outcomes"], key=lambda item: item["txn_id"]
    )
    ref_outcomes = sorted(ref["txn_outcomes"], key=lambda item: item["txn_id"])
    for engine_outcome, ref_outcome in zip(engine_outcomes, ref_outcomes):
        for field in (
            "txn_id", "simulated_status", "committed_at_ms", "aborted_at_ms"
        ):
            if engine_outcome.get(field) != ref_outcome.get(field):
                mismatches.append(
                    f"事务结局 {engine_outcome.get('txn_id')} 字段 {field} 不一致: "
                    f"engine={engine_outcome.get(field)!r} ref={ref_outcome.get(field)!r}"
                )

    return mismatches
